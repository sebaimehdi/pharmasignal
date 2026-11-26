"""Les DAGs doivent se charger sans erreur dans Airflow et avoir la structure attendue.
(Ignoré si Airflow n'est pas installé : il tourne dans son conteneur, pas dans l'environnement de dev.)"""
from pathlib import Path

import pytest

# Le dossier du projet s'appelle aussi « airflow/ » : on teste donc le vrai module d'Airflow
DagBag = pytest.importorskip("airflow.models.dagbag").DagBag

DAGS = Path(__file__).resolve().parents[1] / "airflow" / "dags"


@pytest.fixture(scope="module")
def bag():
    return DagBag(dag_folder=str(DAGS), include_examples=False)


def test_no_import_errors(bag):
    assert bag.import_errors == {}


def chain(dag):
    return [(t.task_id, sorted(t.downstream_task_ids)) for t in dag.topological_sort()]


def test_daily_dag(bag):
    d = bag.get_dag("pharmasignal_quotidien")
    assert str(d.schedule) == "0 2 * * *" and d.catchup is False and d.max_active_runs == 1
    assert chain(d) == [("lister_molecules", ["ingerer_faers"]), ("ingerer_faers", ["charger_postgres"]),
                        ("charger_postgres", ["transformer_dbt"]), ("transformer_dbt", ["controler_qualite"]),
                        ("controler_qualite", [])]
    assert d.get_task("ingerer_faers").max_active_tis_per_dag == 2   # quota openFDA
    assert all(t.retries == 2 for t in d.tasks)


def test_weekly_dag_loads_bdpm_before_rcp(bag):
    d = bag.get_dag("pharmasignal_referentiels")
    order = [t for t, _ in chain(d)]
    assert order.index("charger_postgres") < order.index("collecter_rcp") < order.index("transformer_dbt")


def test_signals_dag(bag):
    d = bag.get_dag("pharmasignal_signaux")
    assert [t for t, _ in chain(d)] == ["compter_openfda", "transformer_dbt", "indexer_rcp",
                                        "qualifier_signaux", "evaluer_ia"]
