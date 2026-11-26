"""Étapes du pipeline PharmaSignal, sous forme de fonctions simples.

Les DAGs Airflow appellent ces fonctions (une tâche = une fonction). Elles peuvent aussi être
lancées sans Airflow :
    python -m pharmasignal.pipeline quotidien      # FAERS -> PostgreSQL -> dbt
    python -m pharmasignal.pipeline referentiels   # BDPM -> PostgreSQL -> RCP -> dbt
    python -m pharmasignal.pipeline signaux        # comptages openFDA -> dbt -> Qdrant -> qualification -> évaluation

Garder la logique ici (et pas dans les DAGs) permet de la tester sans Airflow, et garde les
DAGs courts et lisibles.
"""
from __future__ import annotations

import logging
import os
import sys
from datetime import date, timedelta

log = logging.getLogger("pharmasignal.pipeline")

# Nombre de jours « récents » rafraîchis à chaque exécution quotidienne (le mois en cours se remplit)
REFRESH_DAYS = 35


def _lake():
    from pharmasignal.config import load_settings
    from pharmasignal.storage.lake import LocalLake, MinioLake

    local = os.getenv("PHARMASIGNAL_LOCAL_LAKE")  # tests / développement sans MinIO
    if local:
        return LocalLake(local)
    s = load_settings()
    return MinioLake(s.minio_endpoint, s.minio_user, s.minio_password, s.minio_bucket)


def molecules() -> list[str]:
    from pharmasignal.config import load_settings

    return [m.faers_name for m in load_settings().molecules]


def ingest_faers(molecule: str, refresh_days: int = REFRESH_DAYS) -> int:
    from pharmasignal.config import load_settings
    from pharmasignal.ingestion.faers import OpenFDAClient, ingest_molecule

    s = load_settings()
    client = OpenFDAClient(api_key=s.openfda_api_key, base_url=s.sources["openfda"]["base_url"])
    refresh_since = date.today() - timedelta(days=refresh_days) if refresh_days else None
    n = ingest_molecule(client, _lake(), molecule, s.period_start, s.period_end,
                        s.sources["openfda"]["window_days"], refresh_since=refresh_since)
    log.info("FAERS %s : %d déclarations téléchargées", molecule, n)
    return n


def ingest_bdpm() -> dict[str, int]:
    from pharmasignal.config import load_settings
    from pharmasignal.ingestion.bdpm import ingest_file

    s = load_settings()
    cfg = s.sources["bdpm"]
    lake = _lake()
    return {f: ingest_file(lake, cfg["base_url"], f, date.today(), cfg["encoding"]) for f in cfg["files"]}


def load_postgres() -> dict:
    from pharmasignal.config import load_settings
    from pharmasignal.db import connect, migrate
    from pharmasignal.load.postgres import load_bdpm, load_faers, load_portfolio

    s, lake = load_settings(), _lake()
    with connect() as conn:
        migrate(conn)
        load_portfolio(conn, s.molecules)
        bdpm = load_bdpm(conn, lake)
        faers = load_faers(conn, lake)
    result = {"bdpm": bdpm, "faers": faers}
    log.info("Chargement PostgreSQL : %s", result)
    return result


def collect_rcp(max_per_molecule: int = 5) -> dict[str, int]:
    import requests

    from pharmasignal.db import connect
    from pharmasignal.ingestion.rcp import collect_one, select_targets

    lake, session, stats = _lake(), requests.Session(), {}
    with connect() as conn:
        for t in select_targets(conn, max_per_molecule):
            try:
                src = collect_one(conn, lake, session, t, date.today())
            except requests.RequestException as exc:
                log.error("RCP CIS %s : %s", t["cis"], exc)
                src = "erreur"
            stats[src] = stats.get(src, 0) + 1
    log.info("Collecte RCP : %s", stats)
    return stats


def run_dbt() -> None:
    from pharmasignal.transform import dbt

    code = dbt("build")
    if code != 0:
        raise RuntimeError(f"dbt build a échoué (code {code}) : voir les logs de la tâche")


def quality_report() -> dict:
    """Contrôle de fin de chaîne : échoue si une molécule n'a plus aucun cas ou plus de RCP."""
    from pharmasignal.db import connect

    with connect() as conn:
        sans_cas = [r[0] for r in conn.execute("""
            SELECT p.faers_name FROM ref.portfolio p
            LEFT JOIN (SELECT DISTINCT faers_name FROM gold.molecule_event_cases) c USING (faers_name)
            WHERE c.faers_name IS NULL""")]
        sans_rcp = [r[0] for r in conn.execute(
            "SELECT faers_name FROM ops.rcp_coverage WHERE NOT molecule_couverte")]
        n_pairs = conn.execute("SELECT count(*) FROM gold.molecule_event_counts").fetchone()[0]
    report = {"couples_molecule_effet": n_pairs, "molecules_sans_cas": sans_cas,
              "molecules_sans_rcp": sans_rcp}
    log.info("Rapport qualité : %s", report)
    if sans_rcp:
        raise RuntimeError(f"Molécules sans RCP exploitable : {sans_rcp}")
    return report


def count_openfda() -> dict:
    """Comptages openFDA (molécules + fond FAERS) pour le calcul des signaux."""
    from pharmasignal.config import load_settings
    from pharmasignal.db import connect, migrate
    from pharmasignal.ingestion.faers import OpenFDAClient
    from pharmasignal.signals.openfda_counts import collect

    s = load_settings()
    client = OpenFDAClient(api_key=s.openfda_api_key, base_url=s.sources["openfda"]["base_url"], pause_s=0.26)
    with connect() as conn:
        migrate(conn)
        return collect(conn, client, [m.faers_name for m in s.molecules], s.period_start, s.period_end)


def _ia():
    from pharmasignal.config import load_settings
    from pharmasignal.ia.models import default_models
    from pharmasignal.ia.vectorstore import VectorStore

    embedder, llm = default_models()
    return VectorStore.from_url(load_settings().qdrant_url), embedder, llm


def index_rcp() -> dict:
    """RCP de référence -> embeddings BGE-M3 -> Qdrant (lignes 4.8/4.4 et passages)."""
    from pharmasignal.db import connect
    from pharmasignal.ia.index_rcp import build_index

    store, embedder, _ = _ia()
    with connect() as conn:
        return build_index(conn, store, embedder)


def qualify() -> dict:
    """Chaque signal est comparé au RCP : connu / à vérifier / non retrouvé."""
    from pharmasignal.db import connect
    from pharmasignal.ia.qualify import qualify_signals

    store, embedder, _ = _ia()
    with connect() as conn:
        return qualify_signals(conn, store, embedder)


def evaluate() -> dict:
    """Évaluation de l'IA (qualification + recherche RAG) ; résultats dans eval/resultats.json."""
    import json

    from pharmasignal.config import ROOT
    from pharmasignal.ia.evaluate import run
    from pharmasignal.ia.rag import build_default

    assistant = build_default()
    results = run(assistant.store, assistant.embedder, assistant)
    (ROOT / "eval" / "resultats.json").write_text(json.dumps(results, ensure_ascii=False, indent=2),
                                                  encoding="utf-8")
    summary = {"rappel_effets_connus": results["qualification"]["rappel_effets_connus"],
               "taux_faux_connus": results["qualification"]["taux_faux_connus"],
               "hit_at_3": results["recherche"]["hit_at_3"]}
    log.info("Évaluation IA : %s", summary)
    return summary


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # sinon une ligne par requête Qdrant
    chaine = sys.argv[1] if len(sys.argv) > 1 else "quotidien"
    if chaine == "quotidien":
        for m in molecules():
            ingest_faers(m)
        load_postgres()
    elif chaine == "referentiels":
        ingest_bdpm()
        load_postgres()
        collect_rcp()
    elif chaine == "signaux":
        count_openfda()
        run_dbt()
        index_rcp()
        qualify()
        evaluate()
        return
    else:
        sys.exit("Usage : python -m pharmasignal.pipeline [quotidien|referentiels|signaux]")
    run_dbt()
    quality_report()


if __name__ == "__main__":
    main()
