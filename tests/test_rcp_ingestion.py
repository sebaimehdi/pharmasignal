import os
from datetime import date

import pytest

from pharmasignal.db import connect, migrate
from pharmasignal.ingestion import rcp
from pharmasignal.storage.lake import LocalLake
from tests.rcp_fixtures import BDPM_HTML, FICHE_SANS_RCP, ema_pdf

DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL non défini")]


class Resp:
    def __init__(self, status, content=b""):
        self.status_code, self.content = status, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class Session:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, headers, timeout):
        self.calls.append(url)
        return self.pages.get(url, Resp(404))


@pytest.fixture
def conn():
    with connect(DSN) as c:
        c.execute("DROP SCHEMA IF EXISTS bronze, silver, gold, ops, ref, ia CASCADE")
        migrate(c)
        c.execute("INSERT INTO ref.portfolio VALUES "
                  "('METFORMIN','METFORMINE','x'), ('SEMAGLUTIDE','SEMAGLUTIDE','x')")
        yield c


GLUCO = {"faers_name": "METFORMIN", "cis": "67547090", "denomination": "GLUCOPHAGE 850 mg",
         "procedure_centralisee": False}
OZEMPIC = {"faers_name": "SEMAGLUTIDE", "cis": "63000001",
           "denomination": "OZEMPIC 0,25 mg, solution injectable", "procedure_centralisee": True}


def test_bdpm_rcp_is_stored_and_split(conn, tmp_path):
    lake = LocalLake(tmp_path)
    session = Session({rcp.BDPM_FICHE.format(cis="67547090"): Resp(200, BDPM_HTML.encode())})
    assert rcp.collect_one(conn, lake, session, GLUCO, date(2026, 11, 25), pause_s=0) == "bdpm"
    assert lake.exists("bronze/rcp/bdpm/cis=67547090/snapshot=2026-11-25/extrait.html")
    codes = [r[0] for r in conn.execute(
        "SELECT section_code FROM silver.rcp_sections WHERE cis='67547090' ORDER BY section_code")]
    assert "4.8" in codes and "4.3" in codes

    # Relance : le document est relu depuis le data lake, pas retéléchargé
    rcp.collect_one(conn, lake, session, GLUCO, date(2026, 11, 25), pause_s=0)
    assert len(session.calls) == 1


def test_centralised_drug_falls_back_to_ema_pdf(conn, tmp_path):
    lake = LocalLake(tmp_path)
    ema_url = rcp.EMA_PI.format(product="ozempic")
    session = Session({
        rcp.BDPM_FICHE.format(cis="63000001"): Resp(200, FICHE_SANS_RCP.encode()),
        ema_url: Resp(200, ema_pdf()),
    })
    assert rcp.collect_one(conn, lake, session, OZEMPIC, date(2026, 11, 25), pause_s=0) == "ema"
    source, has_48 = conn.execute(
        "SELECT source, has_4_8 FROM bronze.rcp_documents WHERE cis='63000001'").fetchone()
    assert (source, has_48) == ("ema", True)
    content = conn.execute(
        "SELECT content FROM silver.rcp_sections WHERE cis='63000001' AND section_code='4.8'").fetchone()[0]
    assert "Pancréatite" in content


def test_missing_rcp_is_traced_not_fatal(conn, tmp_path):
    lake = LocalLake(tmp_path)
    nocentral = {**GLUCO, "cis": "1"}
    session = Session({rcp.BDPM_FICHE.format(cis="1"): Resp(200, FICHE_SANS_RCP.encode())})
    assert rcp.collect_one(conn, lake, session, nocentral, date(2026, 11, 25), pause_s=0) == "absent"
    assert conn.execute("SELECT has_4_8 FROM bronze.rcp_documents WHERE cis='1'").fetchone()[0] is False
    cov = {r[0]: r[1:] for r in conn.execute("SELECT * FROM ops.rcp_coverage")}
    assert cov["METFORMIN"] == (1, 0, 0, False)

