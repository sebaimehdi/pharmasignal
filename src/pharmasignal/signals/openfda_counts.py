"""Comptages openFDA nécessaires au calcul des signaux (PRR / ROR).

Pourquoi des comptages plutôt que les déclarations complètes ?
Pour savoir si un effet est « anormalement fréquent » avec une molécule, il faut le comparer
à TOUTE la base FAERS. Télécharger des millions de déclarations prendrait des jours ; l'API
openFDA sait compter côté serveur (paramètre `count`) : quelques requêtes suffisent.

Pour chaque molécule m et chaque effet e, on récupère :
    a + b = nombre de déclarations citant m (avec un médicament suspect)
    a     = nombre de ces déclarations qui mentionnent e
et pour toute la base :
    N     = nombre total de déclarations sur la période
    n_e   = nombre de déclarations qui mentionnent e
Le tableau 2x2 (a, b, c, d) et les indicateurs sont ensuite calculés par dbt (gold.signals).

Limite assumée : l'API ne permet pas d'exiger que CE médicament soit le suspect (le filtre
« suspect » porte sur l'un des médicaments de la déclaration). C'est la pratique standard
des analyses sur l'API publique ; elle est documentée dans le dossier.

Usage : python -m pharmasignal.signals.openfda_counts
"""
from __future__ import annotations

import logging
import re
from datetime import date

import psycopg
import requests

from pharmasignal.ingestion.faers import OpenFDAClient

log = logging.getLogger("pharmasignal.signals")

FIELD = "patient.reaction.reactionmeddrapt.exact"
TOTAL = "__total__"
MIN_CASES = 3          # en dessous, pas de signal possible (critère d'Evans) : inutile de compter le fond


# Caractères spéciaux du langage de requête d'openFDA (syntaxe Lucene). Ex. réel :
# « Bell's palsy » est stocké « BELL^S PALSY », et un ^ non échappé rend la requête invalide (HTTP 400).
_SPECIAL = re.compile(r'([+\-!(){}\[\]^"~*?:\\/]|&&|\|\|)')


def escape_term(term: str) -> str:
    return _SPECIAL.sub(r"\\\1", term)


def period_clause(start: date, end: date) -> str:
    return f"receivedate:[{start:%Y%m%d} TO {end:%Y%m%d}]"


def molecule_clause(faers_name: str) -> str:
    # Champ analysé (non .exact) : « METFORMIN » trouve aussi « METFORMIN HYDROCHLORIDE »
    # et les associations (« SITAGLIPTIN AND METFORMIN HYDROCHLORIDE »).
    return f'patient.drug.openfda.generic_name:"{faers_name.lower()}" AND patient.drug.drugcharacterization:1'


def _rows(scope: str, counts: dict[str, int], start: date, end: date) -> list[tuple]:
    return [(scope, pt, n, start, end) for pt, n in counts.items()]


def save(conn: psycopg.Connection, rows: list[tuple]) -> None:
    with conn.transaction():
        with conn.cursor() as cur:
            cur.executemany("""
                INSERT INTO bronze.openfda_counts (scope, reaction_pt, n, period_start, period_end)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (scope, reaction_pt) DO UPDATE SET
                    n = EXCLUDED.n, period_start = EXCLUDED.period_start,
                    period_end = EXCLUDED.period_end, fetched_at = now()
            """, rows)


def collect(conn: psycopg.Connection, client: OpenFDAClient, molecules: list[str],
            start: date, end: date) -> dict:
    period = period_clause(start, end)

    # 1. Bruit de fond : total de la base + les 1000 effets les plus déclarés
    n_total = client.total(period)
    background = {r["term"].lower(): r["count"] for r in client.count(period, FIELD)}
    save(conn, _rows("ALL", {TOTAL: n_total, **background}, start, end))
    log.info("Fond FAERS : %d déclarations, %d effets les plus fréquents", n_total, len(background))

    # 2. Pour chaque molécule : total + effets déclarés
    needed: set[str] = set()
    for m in molecules:
        search = f"{molecule_clause(m)} AND {period}"
        n_drug = client.total(search)
        counts = {r["term"].lower(): r["count"] for r in client.count(search, FIELD)}
        save(conn, _rows(m, {TOTAL: n_drug, **counts}, start, end))
        needed |= {pt for pt, n in counts.items() if n >= MIN_CASES}
        log.info("%-14s %7d déclarations, %4d effets", m, n_drug, len(counts))

    # 3. Effets rares : absents du top 1000 global -> une requête chacun (mise en cache en base)
    cached = {r[0] for r in conn.execute(
        "SELECT reaction_pt FROM bronze.openfda_counts WHERE scope = 'ALL' AND period_end = %s", (end,))}
    missing = sorted(needed - cached)
    log.info("%d effets rares à compter individuellement", len(missing))
    failed = []
    for i, pt in enumerate(missing, 1):
        try:
            n = client.total(f'{FIELD}:"{escape_term(pt.upper())}" AND {period}')
        except requests.HTTPError as exc:
            # Un effet au libellé atypique ne doit pas arrêter toute la chaîne : on le note et on continue.
            # Sans comptage de fond, aucun signal n'est calculé pour cet effet (choix prudent).
            status = exc.response.status_code if exc.response is not None else "?"
            log.warning("Effet ignoré (HTTP %s) : %s", status, pt)
            failed.append(pt)
            continue
        save(conn, _rows("ALL", {pt: n}, start, end))
        if i % 100 == 0:
            log.info("  %d / %d", i, len(missing))
    if failed:
        log.warning("%d effets n'ont pas pu être comptés : %s", len(failed), failed[:10])
    return {"n_total": n_total, "molecules": len(molecules), "effets_rares": len(missing),
            "effets_ignores": len(failed)}


def main() -> None:
    from pharmasignal.config import load_settings
    from pharmasignal.db import connect, migrate

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # sinon une ligne par requête Qdrant
    s = load_settings()
    client = OpenFDAClient(api_key=s.openfda_api_key, base_url=s.sources["openfda"]["base_url"], pause_s=0.26)
    with connect() as conn:
        migrate(conn)
        result = collect(conn, client, [m.faers_name for m in s.molecules], s.period_start, s.period_end)
    log.info("Terminé : %s", result)


if __name__ == "__main__":
    main()
