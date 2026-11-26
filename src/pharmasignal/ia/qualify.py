"""Qualification des signaux : l'effet déclaré est-il déjà décrit dans le RCP ?

Pour chaque signal (molécule, effet MedDRA en anglais), on cherche dans les lignes des
rubriques 4.8 et 4.4 du RCP de la molécule (en français) celle dont le SENS est le plus proche.
La similarité cosinus (de 0 à 1) donne trois statuts :

    similarité >= SEUIL_CONNU        -> « connu »         (l'effet figure dans le RCP)
    SEUIL_A_VERIFIER <= sim < CONNU  -> « à vérifier »    (proche, mais pas certain)
    sim < SEUIL_A_VERIFIER           -> « non retrouvé »  (potentiellement NOUVEAU : priorité 1)

La ligne la plus proche est conservée comme PREUVE : l'expert voit pourquoi l'outil a conclu.
Les seuils sont réglés sur un jeu d'effets de référence (eval/effets_connus.yaml).

Usage : python -m pharmasignal.ia.qualify
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import psycopg

from pharmasignal.ia.index_rcp import LINE_SECTIONS, LINES, is_excipient
from pharmasignal.ia.models import Embedder
from pharmasignal.ia.vectorstore import VectorStore

log = logging.getLogger("pharmasignal.ia")

# Seuils : ils dépendent du modèle d'embeddings ET du découpage du RCP, donc on ne les fixe pas
# « à la main » : `python -m pharmasignal.ia.evaluate --calibrer` les mesure sur le jeu de référence
# et les écrit dans eval/seuils.json. Ordre de priorité : variable d'environnement > seuils.json > défaut.
SEUILS_FILE = Path(__file__).resolve().parents[3] / "eval" / "seuils.json"


def _load_thresholds() -> tuple[float, float]:
    connu, verif = 0.72, 0.60
    try:
        data = json.loads(SEUILS_FILE.read_text(encoding="utf-8"))
        connu, verif = float(data["connu"]), float(data["a_verifier"])
    except (OSError, ValueError, KeyError):
        pass
    return float(os.getenv("SEUIL_CONNU", connu)), float(os.getenv("SEUIL_A_VERIFIER", verif))


SEUIL_CONNU, SEUIL_A_VERIFIER = _load_thresholds()


def statut(similarite: float, seuil_connu: float = SEUIL_CONNU, seuil_verif: float = SEUIL_A_VERIFIER) -> str:
    if similarite >= seuil_connu:
        return "connu"
    if similarite >= seuil_verif:
        return "a_verifier"
    return "non_retrouve"


def check_effects(store: VectorStore, embedder: Embedder, pairs: list[tuple[str, str]]) -> list[dict]:
    """pairs = [(molécule, effet), ...] -> meilleure ligne du RCP de la molécule pour chaque effet."""
    if not pairs:
        return []
    vectors = embedder.embed([pt for _, pt in pairs])
    results = []
    for (molecule, pt), vec in zip(pairs, vectors, strict=True):
        hits = store.search(LINES, vec, limit=5, faers_name=molecule, section_code=list(LINE_SECTIONS))
        hits = [h for h in hits if not is_excipient(h.get("text"))]   # index construit avant le filtre
        best = hits[0] if hits else {"score": 0.0}
        results.append({"faers_name": molecule, "reaction_pt": pt, "similarite": float(best["score"]),
                        "statut": statut(float(best["score"])), "section_code": best.get("section_code"),
                        "passage": best.get("text"), "cis": best.get("cis")})
    return results


def qualify_signals(conn: psycopg.Connection, store: VectorStore, embedder: Embedder) -> dict:
    pairs = [tuple(r) for r in conn.execute(
        "SELECT faers_name, reaction_pt FROM gold.signals WHERE est_signal ORDER BY faers_name, reaction_pt")]
    results = check_effects(store, embedder, pairs)
    with conn.transaction():
        conn.execute("TRUNCATE ia.signal_rcp_check")
        with conn.cursor() as cur:
            cur.executemany("""
                INSERT INTO ia.signal_rcp_check
                    (faers_name, reaction_pt, statut, similarite, section_code, passage, cis, modele)
                VALUES (%(faers_name)s, %(reaction_pt)s, %(statut)s, %(similarite)s, %(section_code)s,
                        %(passage)s, %(cis)s, %(modele)s)
            """, [{**r, "modele": embedder.name} for r in results])
    stats: dict[str, int] = {}
    for r in results:
        stats[r["statut"]] = stats.get(r["statut"], 0) + 1
    log.info("Signaux qualifiés : %d (%s)", len(results), stats)
    return stats


def main() -> None:
    from pharmasignal.config import load_settings
    from pharmasignal.db import connect
    from pharmasignal.ia.models import default_models

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # sinon une ligne par requête Qdrant
    embedder, _ = default_models()
    store = VectorStore.from_url(load_settings().qdrant_url)
    with connect() as conn:
        qualify_signals(conn, store, embedder)


if __name__ == "__main__":
    main()
