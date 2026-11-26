"""Test d'intégration dbt : déclarations d'exemple -> chargement -> `dbt build` -> vérifications.

`dbt build` exécute les modèles ET tous les tests qualité déclarés dans dbt/models/schema.yml.
"""
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

import pytest

from pharmasignal.db import connect, migrate
from pharmasignal.load.postgres import load_faers
from pharmasignal.storage.lake import LocalLake, to_jsonl_gz

DSN = os.getenv("TEST_DATABASE_URL")
DBT_DIR = Path(__file__).resolve().parents[1] / "dbt"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL non défini"),
    pytest.mark.skipif(shutil.which("dbt") is None, reason="dbt non installé"),
]


def drug(name, role="1", generic=None, rechallenge=None):
    d = {"medicinalproduct": name, "drugcharacterization": role}
    if generic:
        d["openfda"] = {"generic_name": [generic]}
    if rechallenge:
        d["drugrecurreadministration"] = rechallenge
    return d


def report(rid, drugs, reactions, serious="1", death=None, age="67", unit="801", sex="2"):
    effets = [{"reactionmeddrapt": x, "reactionoutcome": "1"} for x in reactions]
    r = {"safetyreportid": rid, "safetyreportversion": "1", "receivedate": "20230115",
         "serious": serious, "occurcountry": "FR", "primarysource": {"qualification": "1"},
         "patient": {"patientsex": sex, "patientonsetage": age, "patientonsetageunit": unit,
                     "drug": drugs, "reaction": effets}}
    if death:
        r["seriousnessdeath"] = "1"
    return r


REPORTS = [
    # metformine suspecte -> acidose lactique (2 fois la même réaction : doit être dédoublonnée)
    report("R1", [drug("GLUCOPHAGE", "1", "METFORMIN HYDROCHLORIDE", rechallenge="1")],
           ["Lactic acidosis", "Lactic Acidosis ", "Nausea"], death=True),
    # association sitagliptine + metformine, suspecte
    report("R2", [drug("JANUMET", "1", "SITAGLIPTIN AND METFORMIN HYDROCHLORIDE")], ["Lactic acidosis"]),
    # metformine seulement CONCOMITANTE : ne doit pas compter ; atorvastatine suspecte
    report("R3", [drug("LIPITOR", "1", "ATORVASTATIN CALCIUM"), drug("GLUCOPHAGE", "2", "METFORMIN")],
           ["Myalgia"], serious="2", age="45", unit="800"),  # 45 décennies = 450 ans -> âge NULL
    # dexibuprofène : ne doit PAS être rattaché à l'ibuprofène
    report("R4", [drug("SERACTIL", "1", "DEXIBUPROFEN")], ["Rash"], sex="1", age="6", unit="802"),
]


@pytest.fixture
def built(tmp_path):
    with connect(DSN) as conn:
        conn.execute("DROP SCHEMA IF EXISTS bronze, silver, gold, ops, ref, ia CASCADE")
        migrate(conn)
        conn.execute("INSERT INTO ref.portfolio VALUES ('METFORMIN','METFORMINE','x'),"
                     "('ATORVASTATIN','ATORVASTATINE','x'), ('IBUPROFEN','IBUPROFENE','x')")
        lake = LocalLake(tmp_path)
        lake.put_bytes("bronze/openfda/generic_name=METFORMIN/year=2023/month=01/x.jsonl.gz",
                       to_jsonl_gz(REPORTS))
        load_faers(conn, lake)
        # Comptages openFDA (cf. test_signals_match_hand_computation)
        rows = [("ALL", "__total__", 100000), ("ALL", "lactic acidosis", 500), ("ALL", "nausea", 20000),
                ("METFORMIN", "__total__", 2000), ("METFORMIN", "lactic acidosis", 60),
                ("METFORMIN", "nausea", 400), ("METFORMIN", "rare effect", 2), ("ALL", "rare effect", 10)]
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO bronze.openfda_counts (scope, reaction_pt, n, period_start, "
                            "period_end) VALUES (%s, %s, %s, '2021-01-01', '2025-12-31')", rows)
        conn.execute("INSERT INTO ia.signal_rcp_check (faers_name, reaction_pt, statut, similarite, modele) "
                     "VALUES ('METFORMIN', 'lactic acidosis', 'connu', 0.91, 'test')")
        # Un RCP de référence pour la metformine (rubriques 4.8 et 4.4)
        conn.execute("INSERT INTO bronze.rcp_documents (cis, faers_name, source, url, object_key, nb_sections, "
                     "has_4_8) VALUES ('61052830', 'METFORMIN', 'bdpm', 'https://bdpm/61052830', 'k', 2, true)")
        conn.execute("INSERT INTO silver.rcp_sections VALUES "
                     "('61052830', '4.8', 'Effets indésirables', 'Très rare :\n• Acidose lactique (voir 4.4)', 40),"
                     "('61052830', '4.4', 'Mises en garde', 'Acidose lactique : complication grave.', 38)")

        u = urlparse(DSN)
        env = {**os.environ, "POSTGRES_HOST": u.hostname, "POSTGRES_PORT": str(u.port or 5432),
               "POSTGRES_USER": u.username, "POSTGRES_PASSWORD": u.password or "",
               "POSTGRES_DB": u.path.lstrip("/")}
        cmd = ["dbt", "build", "--project-dir", str(DBT_DIR), "--profiles-dir", str(DBT_DIR),
               "--target-path", str(tmp_path / "target"), "--log-path", str(tmp_path / "logs")]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True)
        assert res.returncode == 0, res.stdout[-3000:]
        yield conn


def q(conn, sql):
    return conn.execute(sql).fetchall()


def test_reports_decoded(built):
    rows = dict((r[0], r[1:]) for r in q(built, """
        SELECT safetyreportid, is_death, patient_sex, patient_age_years, reporter_type
        FROM silver.faers_reports"""))
    assert rows["R1"] == (True, "F", 67, "medecin")
    assert rows["R3"][2] is None          # âge aberrant écarté
    assert float(rows["R4"][2]) == 0.5    # 6 mois -> 0,5 an


def test_reactions_deduplicated_and_normalised(built):
    assert q(built, "SELECT reaction_pt FROM silver.faers_reactions WHERE safetyreportid='R1' ORDER BY 1") \
        == [("lactic acidosis",), ("nausea",)]


def test_molecule_matching_rules(built):
    rows = set(q(built, "SELECT safetyreportid, faers_name, drug_role, is_combination "
                        "FROM silver.faers_drug_molecules"))
    assert ("R2", "METFORMIN", "suspect", True) in rows          # association repérée
    assert ("R3", "METFORMIN", "concomitant", False) in rows
    assert not any(r[0] == "R4" for r in rows)                   # DEXIBUPROFEN != IBUPROFEN


def test_counts_only_suspect_molecules(built):
    counts = {(r[0], r[1]): r[2:] for r in q(built, """
        SELECT faers_name, reaction_pt, n_cases, n_serious, n_deaths, n_rechallenge_positive, n_cases_mono
        FROM gold.molecule_event_counts""")}
    # R1 + R2 ; R2 est une association -> 1 seul cas « mono »
    assert counts[("METFORMIN", "lactic acidosis")] == (2, 2, 1, 1, 1)
    assert ("METFORMIN", "myalgia") not in counts                # metformine seulement concomitante en R3
    assert counts[("ATORVASTATIN", "myalgia")][0] == 1


def test_signals_match_hand_computation(built):
    import math
    s = {r[0]: r[1:] for r in q(built, """
        SELECT reaction_pt, n_cas, prr, ror, ror_ic95_bas, ror_ic95_haut, chi2, est_signal
        FROM gold.signals WHERE faers_name = 'METFORMIN'""")}
    # Acidose lactique : a=60, b=1940, c=440, d=97560
    a, b, c, d = 60, 1940, 440, 97560
    prr = (a / (a + b)) / (c / (c + d))
    ror = (a * d) / (b * c)
    se = math.sqrt(1 / a + 1 / b + 1 / c + 1 / d)
    n_cas, prr_db, ror_db, low, high, chi2, signal = s["lactic acidosis"]
    assert n_cas == 60 and float(prr_db) == round(prr, 2) and float(ror_db) == round(ror, 2)
    assert float(low) == round(math.exp(math.log(ror) - 1.96 * se), 2)
    assert float(high) == round(math.exp(math.log(ror) + 1.96 * se), 2)
    assert signal is True and float(chi2) > 4
    # Nausées : 400/2000 = 20 % contre 19 600/98 000 = 20 % -> PRR = 1, pas de signal
    assert float(s["nausea"][1]) == 1.0 and s["nausea"][6] is False
    # Effet rare : seulement 2 cas -> jamais un signal (critère d'Evans : a >= 3)
    assert s["rare effect"][6] is False


def test_strong_signal_requires_5_cases_and_robust_ror(built):
    rows = dict(q(built, "SELECT reaction_pt, est_signal_fort FROM gold.signals"))
    assert rows["lactic acidosis"] is True      # 60 cas, IC du ROR entièrement au-dessus de 2
    assert rows["nausea"] is False and rows["rare effect"] is False


def test_signals_view_is_prioritised(built):
    rows = q(built, "SELECT reaction_pt, statut_rcp, priorite FROM gold.signals_qualifies")
    assert rows == [("lactic acidosis", "connu", 3)]   # seul signal ; connu dans le RCP -> priorité 3


def test_ai_chain_on_real_database(built):
    """RCP en base -> Qdrant (en mémoire) -> qualification -> vue finale du pharmacologue."""
    from pharmasignal.ia.index_rcp import build_index
    from pharmasignal.ia.qualify import qualify_signals
    from pharmasignal.ia.vectorstore import VectorStore
    from tests.fake_models import FakeEmbedder

    built.execute("TRUNCATE ia.signal_rcp_check")
    store, emb = VectorStore.in_memory(), FakeEmbedder()
    stats = build_index(built, store, emb)
    assert stats["passages"] == 2 and stats["lignes"] >= 2   # énumérations découpées : plus de candidats
    assert qualify_signals(built, store, emb) == {"connu": 1}
    assert q(built, "SELECT reaction_pt, statut_rcp, rubrique_rcp, priorite FROM gold.signals_qualifies") == \
        [("lactic acidosis", "connu", "4.8", 3)]
