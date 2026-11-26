"""DAGs Airflow de PharmaSignal.

Deux chaînes, car les sources n'évoluent pas au même rythme :

pharmasignal_quotidien (chaque nuit à 2 h)
    lister_molecules -> ingerer_faers (1 tâche par molécule, 2 en parallèle max)
                     -> charger_postgres -> transformer_dbt -> controler_qualite

pharmasignal_referentiels (chaque dimanche à 4 h)
    ingerer_bdpm -> charger_postgres -> collecter_rcp -> transformer_dbt -> controler_qualite

pharmasignal_signaux (chaque dimanche à 6 h, après les référentiels)
    compter_openfda -> transformer_dbt -> indexer_rcp -> qualifier_signaux -> evaluer_ia

La logique métier est dans le module `pharmasignal.pipeline` : les tâches se contentent de
l'appeler. Les imports sont faits DANS les tâches pour que l'analyse des DAGs par Airflow
(toutes les 30 s) reste rapide.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from airflow.sdk import dag, task

DEFAULT_ARGS = {
    "owner": "pharmasignal",
    "retries": 2,                          # une source indisponible n'arrête pas la chaîne
    "retry_delay": timedelta(minutes=10),
    "retry_exponential_backoff": True,     # 10 min, puis 20 min
    "execution_timeout": timedelta(hours=3),
}

COMMON = {
    "start_date": datetime(2026, 11, 1),
    "catchup": False,          # pas de rattrapage des exécutions passées
    "max_active_runs": 1,      # jamais deux exécutions simultanées de la même chaîne
    "default_args": DEFAULT_ARGS,
}


@task
def charger_postgres(*_amont) -> dict:
    """Data lake (bronze MinIO) -> PostgreSQL. Ne charge que les fichiers nouveaux ou modifiés."""
    from pharmasignal import pipeline

    return pipeline.load_postgres()


@task
def transformer_dbt(*_amont) -> None:
    """dbt build : modèles silver / gold + 20 tests qualité. Échoue si un test échoue."""
    from pharmasignal import pipeline

    pipeline.run_dbt()


@task
def controler_qualite(*_amont) -> dict:
    """Contrôle de fin de chaîne : chaque molécule doit garder des cas et un RCP exploitable."""
    from pharmasignal import pipeline

    return pipeline.quality_report()


@dag(
    dag_id="pharmasignal_quotidien",
    schedule="0 2 * * *",
    tags=["pharmasignal", "faers"],
    doc_md=__doc__,
    **COMMON,
)
def pharmasignal_quotidien():
    @task
    def lister_molecules() -> list[str]:
        from pharmasignal import pipeline

        return pipeline.molecules()

    # Une tâche par molécule (« dynamic task mapping »). Deux en parallèle au maximum,
    # pour rester sous le quota de l'API openFDA (240 requêtes / minute).
    @task(max_active_tis_per_dag=2)
    def ingerer_faers(molecule: str) -> int:
        from pharmasignal import pipeline

        return pipeline.ingest_faers(molecule)

    telecharges = ingerer_faers.expand(molecule=lister_molecules())
    controler_qualite(transformer_dbt(charger_postgres(telecharges)))


@dag(
    dag_id="pharmasignal_referentiels",
    schedule="0 4 * * 0",
    tags=["pharmasignal", "bdpm", "rcp"],
    doc_md=__doc__,
    **COMMON,
)
def pharmasignal_referentiels():
    @task
    def ingerer_bdpm() -> dict:
        from pharmasignal import pipeline

        return pipeline.ingest_bdpm()

    # La collecte des RCP a besoin de la BDPM déjà chargée (choix des médicaments par molécule)
    @task
    def collecter_rcp(*_amont) -> dict:
        from pharmasignal import pipeline

        return pipeline.collect_rcp()

    charge = charger_postgres(ingerer_bdpm())
    controler_qualite(transformer_dbt(collecter_rcp(charge)))


@dag(
    dag_id="pharmasignal_signaux",
    schedule="0 6 * * 0",
    tags=["pharmasignal", "ia", "signaux"],
    doc_md=__doc__,
    **COMMON,
)
def pharmasignal_signaux():
    @task
    def compter_openfda() -> dict:
        """Comptages agrégés openFDA : quelques minutes au lieu de télécharger des millions de déclarations."""
        from pharmasignal import pipeline

        return pipeline.count_openfda()

    @task
    def indexer_rcp(*_amont) -> dict:
        """RCP -> embeddings BGE-M3 (Ollama) -> Qdrant."""
        from pharmasignal import pipeline

        return pipeline.index_rcp()

    @task
    def qualifier_signaux(*_amont) -> dict:
        """Chaque signal comparé au RCP : connu / à vérifier / non retrouvé."""
        from pharmasignal import pipeline

        return pipeline.qualify()

    @task
    def evaluer_ia(*_amont) -> dict:
        """Rappel des effets connus, faux « connu », hit@3 de la recherche RAG."""
        from pharmasignal import pipeline

        return pipeline.evaluate()

    evaluer_ia(qualifier_signaux(indexer_rcp(transformer_dbt(compter_openfda()))))


pharmasignal_quotidien()
pharmasignal_referentiels()
pharmasignal_signaux()
