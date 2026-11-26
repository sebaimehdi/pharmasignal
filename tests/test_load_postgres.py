"""Tests d'intégration : nécessitent une base PostgreSQL vide (variable TEST_DATABASE_URL).

En local : TEST_DATABASE_URL=postgresql://pharmasignal:<mdp>@localhost:5432/pharmasignal_test
En CI    : fournie par le service postgres de GitLab.
"""
import os
from datetime import date

import pytest

from pharmasignal.config import Molecule
from pharmasignal.db import connect, migrate
from pharmasignal.load.postgres import latest_snapshot, load_bdpm, load_faers, load_portfolio
from pharmasignal.storage.lake import LocalLake, to_jsonl_gz

DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL non défini"),
]


@pytest.fixture
def conn():
    with connect(DSN) as c:
        c.execute("DROP SCHEMA IF EXISTS bronze, silver, gold, ops, ref, ia CASCADE")
        migrate(c)
        yield c


def report(rid, version="1", date_="20210114"):
    return {"safetyreportid": rid, "safetyreportversion": version, "receivedate": date_,
            "patient": {"reaction": [{"reactionmeddrapt": "Lactic acidosis"}]}}


FAERS_KEY = "bronze/openfda/generic_name=METFORMIN/year=2021/month=01/20210101_20210131.jsonl.gz"


def test_migrations_are_rerunnable(conn):
    assert migrate(conn) == ["001_bronze_tables.sql", "002_molecule_mapping.sql", "003_rcp.sql",
                             "004_loaded_objects_etag.sql", "005_signals_ia.sql"]


def test_load_faers_dedup_keeps_latest_version_and_is_incremental(conn, tmp_path):
    lake = LocalLake(tmp_path)
    lake.put_bytes(FAERS_KEY, to_jsonl_gz([report("A", "1"), report("A", "3"), report("B")]))
    assert load_faers(conn, lake) == {"objects": 1, "records": 3}
    rows = dict(conn.execute("SELECT safetyreportid, safetyreportversion FROM bronze.faers_raw").fetchall())
    assert rows == {"A": 3, "B": 1}

    # Deuxième passage : rien de nouveau
    assert load_faers(conn, lake) == {"objects": 0, "records": 0}

    # Nouveau fichier (autre molécule) contenant A en version plus ancienne : pas d'écrasement
    other = FAERS_KEY.replace("METFORMIN", "ATORVASTATIN")
    lake.put_bytes(other, to_jsonl_gz([report("A", "2"), report("C")]))
    load_faers(conn, lake)
    rows = dict(conn.execute("SELECT safetyreportid, safetyreportversion FROM bronze.faers_raw").fetchall())
    assert rows == {"A": 3, "B": 1, "C": 1}
    assert conn.execute("SELECT receivedate FROM bronze.faers_raw WHERE safetyreportid='B'").fetchone()[0] \
        == date(2021, 1, 14)


def _bdpm_lake(tmp_path):
    lake = LocalLake(tmp_path)
    spec = [
        {"cis": "1", "denomination": "GLUCOPHAGE 850 mg", "etat_commercialisation": "Commercialisée",
         "type_procedure_amm": "Procédure nationale", "surveillance_renforcee": "Non"},
        {"cis": "2", "denomination": "JANUMET", "etat_commercialisation": "Commercialisée",
         "type_procedure_amm": "Procédure centralisée", "surveillance_renforcee": "Non"},
        {"cis": "3", "denomination": "METFORMINE ARRÊTÉE", "etat_commercialisation": "Non commercialisée"},
        {"cis": "4", "denomination": "LEVOTHYROX", "etat_commercialisation": "Commercialisée"},
        {"cis": "5", "denomination": "DEXIBUPROFENE X", "etat_commercialisation": "Commercialisée"},
        {"cis": "6", "denomination": "ADVIL", "etat_commercialisation": "Commercialisée"},
        {"cis": "7", "denomination": "METFORMINE GENERIQUE", "etat_commercialisation": "Commercialisée",
         "type_procedure_amm": "Procédure décentralisée"},
        {"cis": "8", "denomination": "XARELTO KIT INITIATION", "etat_commercialisation": "Commercialisée",
         "type_procedure_amm": "Procédure centralisée"},
    ]
    sa = {"nature_composant": "SA"}
    compo = [
        {"cis": "1", "denomination_substance": "CHLORHYDRATE DE METFORMINE", "numero_liaison": "1", **sa},
        {"cis": "2", "denomination_substance": "SITAGLIPTINE", "numero_liaison": "1", **sa},
        {"cis": "2", "denomination_substance": "CHLORHYDRATE DE METFORMINE", "numero_liaison": "2", **sa},
        {"cis": "3", "denomination_substance": "METFORMINE", "numero_liaison": "1", **sa},
        {"cis": "4", "denomination_substance": "LÉVOTHYROXINE SODIQUE", "numero_liaison": "1", **sa},
        {"cis": "5", "denomination_substance": "DEXIBUPROFÈNE", "numero_liaison": "1", **sa},
        {"cis": "6", "denomination_substance": "IBUPROFÈNE", "numero_liaison": "1", **sa},
        {"cis": "7", "denomination_substance": "METFORMINE", "numero_liaison": "1", **sa},
        # kit : deux éléments (15 mg et 20 mg) de la même substance
        {"cis": "8", "denomination_substance": "RIVAROXABAN", "code_substance": "42",
         "numero_liaison": "1", **sa},
        {"cis": "8", "denomination_substance": "RIVAROXABAN", "code_substance": "42",
         "numero_liaison": "2", **sa},
    ]
    for snap in ("2026-10-01", "2026-11-25"):
        lake.put_bytes(f"bronze/bdpm/CIS_bdpm/snapshot={snap}/CIS_bdpm.jsonl.gz", to_jsonl_gz(spec))
        compo_key = f"bronze/bdpm/CIS_COMPO_bdpm/snapshot={snap}/CIS_COMPO_bdpm.jsonl.gz"
        lake.put_bytes(compo_key, to_jsonl_gz(compo))
    return lake


def test_latest_snapshot_is_selected(tmp_path):
    key, snap = latest_snapshot(_bdpm_lake(tmp_path), "CIS_bdpm")
    assert snap == date(2026, 11, 25) and "2026-11-25" in key


def test_molecule_mapping_rules(conn, tmp_path):
    load_bdpm(conn, _bdpm_lake(tmp_path))
    load_portfolio(conn, [
        Molecule("METFORMIN", "METFORMINE", "antidiabetique"),
        Molecule("LEVOTHYROXINE", "LEVOTHYROXINE", "hormone"),
        Molecule("IBUPROFEN", "IBUPROFENE", "ains"),
        Molecule("RIVAROXABAN", "RIVAROXABAN", "anticoagulant"),
    ])
    rows = conn.execute(
        "SELECT faers_name, cis, procedure_centralisee, association FROM silver.molecule_cis ORDER BY 1, 2"
    ).fetchall()
    assert rows == [
        ("IBUPROFEN", "6", False, False),      # DEXIBUPROFÈNE (cis 5) exclu : mot entier
        ("LEVOTHYROXINE", "4", False, False),  # LÉVOTHYROXINE trouvée malgré l'accent
        ("METFORMIN", "1", False, False),
        ("METFORMIN", "2", True, True),        # JANUMET : association, procédure centralisée
        ("METFORMIN", "7", False, False),      # procédure DÉcentralisée : pas centralisée
        ("RIVAROXABAN", "8", True, False),     # kit 2 dosages : pas une association
    ]                                          # cis 3 exclu : non commercialisé
    cov = {r[0]: r[2] for r in conn.execute("SELECT * FROM ops.portfolio_coverage")}
    assert cov == {"IBUPROFEN": 1, "LEVOTHYROXINE": 1, "METFORMIN": 3, "RIVAROXABAN": 1}


def test_modified_file_is_reloaded(conn, tmp_path):
    """Le mois en cours est réécrit chaque jour : le chargeur doit le recharger (empreinte différente)."""
    lake = LocalLake(tmp_path)
    lake.put_bytes(FAERS_KEY, to_jsonl_gz([report("A")]))
    assert load_faers(conn, lake)["objects"] == 1
    assert load_faers(conn, lake)["objects"] == 0                # inchangé : ignoré
    lake.put_bytes(FAERS_KEY, to_jsonl_gz([report("A"), report("NEW")]))
    assert load_faers(conn, lake) == {"objects": 1, "records": 2}  # modifié : rechargé
    ids = {r[0] for r in conn.execute("SELECT safetyreportid FROM bronze.faers_raw")}
    assert ids == {"A", "NEW"}
