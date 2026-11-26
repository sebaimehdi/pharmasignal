"""Collecte des RCP (donnée non structurée) -> bronze MinIO + rubriques dans PostgreSQL.

Pour chaque molécule du portefeuille, on prend quelques médicaments commercialisés
(vue silver.molecule_cis) :
1. on télécharge la fiche BDPM, qui contient le RCP en HTML ;
2. si la fiche ne contient pas le RCP et que le médicament est autorisé par l'EMA
   (procédure centralisée), on télécharge le PDF « product information » de l'EMA ;
3. le document brut est déposé dans MinIO, puis découpé en rubriques (4.3, 4.4, 4.8…)
   stockées dans silver.rcp_sections.

Usage : python -m pharmasignal.ingestion.rcp [--max-par-molecule 5] [--molecule METFORMIN]
"""
from __future__ import annotations

import argparse
import logging
import re
import time
from datetime import date

import psycopg
import requests

from pharmasignal.parsing.rcp import (
    Section,
    extract_bdpm_rcp,
    extract_smpc,
    find_ema_slug,
    has_adverse_effects_section,
    html_to_text,
    parse_sections,
    pdf_to_text,
)
from pharmasignal.storage.lake import Lake

log = logging.getLogger("pharmasignal.rcp")

BDPM_FICHE = "https://base-donnees-publique.medicaments.gouv.fr/medicament/{cis}/extrait"
EMA_PI = "https://www.ema.europa.eu/fr/documents/product-information/{product}-epar-product-information_fr.pdf"
HEADERS = {"User-Agent": "PharmaSignal/0.1 (projet de certification RNCP 38919)"}


def select_targets(conn: psycopg.Connection, max_per_molecule: int,
                   molecule: str | None = None) -> list[dict]:
    """Médicaments à collecter : d'abord les mono-substances, au plus N par molécule."""
    rows = conn.execute("""
        SELECT faers_name, cis, denomination, procedure_centralisee
        FROM (
            SELECT m.*, row_number() OVER (
                PARTITION BY faers_name ORDER BY association, procedure_centralisee DESC, cis
            ) AS rang
            FROM silver.molecule_cis m
        ) t
        WHERE rang <= %s AND (%s::text IS NULL OR faers_name = %s)
        ORDER BY faers_name, rang
    """, (max_per_molecule, molecule, molecule)).fetchall()
    cols = ["faers_name", "cis", "denomination", "procedure_centralisee"]
    return [dict(zip(cols, r, strict=True)) for r in rows]


def ema_product_name(denomination: str) -> str:
    """'OZEMPIC 0,25 mg, solution injectable' -> 'ozempic' (nom utilisé dans les URL EMA)."""
    first = re.split(r"[\s,]+", denomination.strip())[0]
    return re.sub(r"[^a-z0-9-]", "", first.lower())


def ema_candidates(denomination: str, html: bytes) -> list[str]:
    """Noms de produit EMA à essayer, du plus fiable au moins fiable :
    1. le lien vers l'EMA présent dans la fiche BDPM ;
    2. le premier mot (OZEMPIC -> ozempic) ;
    3. les deux premiers mots, pour les génériques européens (RIVAROXABAN VIATRIS -> rivaroxaban-viatris).
    """
    words = []
    for token in re.split(r"[\s,]+", denomination.strip()):
        w = re.sub(r"[^a-z0-9-]", "", token.lower())
        if not w or w[0].isdigit():  # le nom s'arrête au dosage (« 5 mg »)
            break
        words.append(w)
    cands = [find_ema_slug(html), words[0] if words else None,
             "-".join(words[:2]) if len(words) > 1 else None]
    return list(dict.fromkeys(c for c in cands if c))


def _get(session: requests.Session, url: str, max_retries: int = 4) -> requests.Response | None:
    """GET avec réessais : 429 (trop de requêtes) et 5xx -> attente croissante (5 s, 10 s, 20 s…).

    Si le serveur indique un délai (en-tête Retry-After), on le respecte.
    """
    for attempt in range(max_retries + 1):
        resp = session.get(url, headers=HEADERS, timeout=60)
        if resp.status_code == 404:
            return None
        if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
            retry_after = getattr(resp, "headers", {}).get("Retry-After", "")
            wait = int(retry_after) if retry_after.isdigit() else 5 * 2 ** attempt
            log.warning("HTTP %s sur %s, nouvel essai dans %ss", resp.status_code, url, wait)
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp
    return None


def _save_document(conn: psycopg.Connection, target: dict, source: str, url: str, key: str,
                   sections: list[Section]) -> None:
    with conn.transaction():
        conn.execute("""
            INSERT INTO bronze.rcp_documents (cis, faers_name, source, url, object_key, nb_sections, has_4_8)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (cis) DO UPDATE SET
                faers_name = EXCLUDED.faers_name, source = EXCLUDED.source, url = EXCLUDED.url,
                object_key = EXCLUDED.object_key, nb_sections = EXCLUDED.nb_sections,
                has_4_8 = EXCLUDED.has_4_8, fetched_at = now()
        """, (target["cis"], target["faers_name"], source, url, key, len(sections),
              has_adverse_effects_section(sections)))
        conn.execute("DELETE FROM silver.rcp_sections WHERE cis = %s", (target["cis"],))
        with conn.cursor().copy(
            "COPY silver.rcp_sections (cis, section_code, title, content, char_count) FROM STDIN"
        ) as copy:
            for s in sections:
                copy.write_row((target["cis"], s.code, s.title, s.content, len(s.content)))


def collect_one(conn: psycopg.Connection, lake: Lake, session: requests.Session, target: dict,
                snapshot: date, pause_s: float = 1.0) -> str:
    """Collecte le RCP d'un médicament. Renvoie la source utilisée : 'bdpm', 'ema' ou 'absent'."""
    cis = target["cis"]
    url = BDPM_FICHE.format(cis=cis)
    key = f"bronze/rcp/bdpm/cis={cis}/snapshot={snapshot}/extrait.html"
    if lake.exists(key):
        html = lake.get_bytes(key)
    else:
        resp = _get(session, url)
        time.sleep(pause_s)
        if resp is None:
            log.warning("Fiche BDPM introuvable : CIS %s", cis)
            return "absent"
        html = resp.content
        lake.put_bytes(key, html, content_type="text/html")

    rcp_text = extract_bdpm_rcp(html)
    if rcp_text is None:  # ancienne mise en page ou page sans onglet RCP
        rcp_text = extract_smpc(html_to_text(html))
    sections = parse_sections(rcp_text)
    if has_adverse_effects_section(sections):
        _save_document(conn, target, "bdpm", url, key, sections)
        return "bdpm"

    if target["procedure_centralisee"]:
        for product in ema_candidates(target["denomination"], html):
            ema_url = EMA_PI.format(product=product)
            ema_key = f"bronze/rcp/ema/product={product}/snapshot={snapshot}/product-information_fr.pdf"
            if lake.exists(ema_key):
                pdf = lake.get_bytes(ema_key)
            else:
                resp = _get(session, ema_url)
                time.sleep(pause_s)
                if resp is None:
                    log.info("PDF EMA introuvable (404) : %s", ema_url)
                    continue
                pdf = resp.content
                lake.put_bytes(ema_key, pdf, content_type="application/pdf")
            ema_sections = parse_sections(extract_smpc(pdf_to_text(pdf)))
            if has_adverse_effects_section(ema_sections):
                _save_document(conn, target, "ema", ema_url, ema_key, ema_sections)
                return "ema"
            log.warning("PDF EMA trouvé mais rubrique 4.8 non reconnue : %s (rubriques %s)",
                        ema_url, [x.code for x in ema_sections])

    # On garde une trace : document collecté mais rubrique 4.8 introuvable
    _save_document(conn, target, "bdpm", url, key, sections)
    log.warning("Rubrique 4.8 introuvable : CIS %s %s", cis, target["denomination"])
    return "absent"


def main() -> None:
    from pharmasignal.config import load_settings
    from pharmasignal.db import connect, migrate
    from pharmasignal.storage.lake import LocalLake, MinioLake

    parser = argparse.ArgumentParser(description="Collecte des RCP -> bronze + rubriques")
    parser.add_argument("--max-par-molecule", type=int, default=5)
    parser.add_argument("--molecule", help="Une seule molécule (nom FAERS)")
    parser.add_argument("--local", help="Dossier local au lieu de MinIO")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    s = load_settings()
    lake: Lake = LocalLake(args.local) if args.local else MinioLake(
        s.minio_endpoint, s.minio_user, s.minio_password, s.minio_bucket)
    session = requests.Session()
    with connect() as conn:
        migrate(conn)
        targets = select_targets(conn, args.max_par_molecule,
                                 args.molecule.upper() if args.molecule else None)
        log.info("%d médicaments à traiter", len(targets))
        stats: dict[str, int] = {}
        for t in targets:
            try:
                src = collect_one(conn, lake, session, t, date.today())
            except requests.RequestException as exc:
                log.error("Erreur réseau pour CIS %s : %s", t["cis"], exc)
                src = "erreur"
            stats[src] = stats.get(src, 0) + 1
            log.info("%-14s CIS %s %-45s -> %s", t["faers_name"], t["cis"], t["denomination"][:45], src)
        log.info("Bilan : %s", stats)
        rows = conn.execute("SELECT * FROM ops.rcp_coverage").fetchall()
        for name, nb, ok, ema, couverte in rows:
            log.info("Couverture RCP %-14s %d RCP, %d avec rubrique 4.8, %d via EMA -> %s",
                     name, nb, ok, ema, "COUVERTE" if couverte else "NON COUVERTE")
        log.info("Molécules couvertes : %d / %d", sum(r[4] for r in rows), len(rows))


if __name__ == "__main__":
    main()
