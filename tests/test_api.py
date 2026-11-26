"""Tests de l'API : sans base (assistant simulé, erreurs, métriques) puis sur une vraie base dbt."""
import json

import psycopg
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from pharmasignal.api.main import create_app  # noqa: E402
from pharmasignal.ia.rag import RagAssistant  # noqa: E402
from pharmasignal.ia.vectorstore import VectorStore  # noqa: E402
from tests.fake_models import FakeEmbedder, FakeLLM  # noqa: E402
from tests.test_dbt import DSN, built  # noqa: E402,F401  (fixture partagée : base construite par dbt)


def no_db():
    raise psycopg.OperationalError("base arrêtée")


def fake_assistant():
    store, emb = VectorStore.in_memory(), FakeEmbedder()
    store.recreate("rcp_passages", len(emb.embed(["x"])[0]))
    text = "Acidose lactique : effet très rare mais grave."
    store.upsert("rcp_passages", [(1, emb.embed([text])[0],
                 {"faers_name": "METFORMIN", "denomination": "GLUCOPHAGE 1000 mg", "rubrique": "4.8",
                  "text": text, "url": "https://bdpm/61052830"})])
    return RagAssistant(store, emb, FakeLLM(), {"METFORMINE": "METFORMIN"})


@pytest.fixture
def client_sans_base():
    return TestClient(create_app(connect=no_db, assistant_factory=fake_assistant))


def test_health_reports_database_down(client_sans_base):
    r = client_sans_base.get("/health")
    assert r.status_code == 503 and r.json()["database"] == "indisponible"
    assert client_sans_base.get("/signals").status_code == 503        # erreur propre, pas un crash 500


def test_ask_returns_answer_with_sources(client_sans_base):
    r = client_sans_base.post("/ask", json={"question": "La metformine provoque-t-elle une acidose ?"})
    body = r.json()
    assert r.status_code == 200 and body["molecule"] == "METFORMIN"
    assert "[1]" in body["reponse"] and body["sources"][0]["medicament"] == "GLUCOPHAGE 1000 mg"


def test_ask_stream_sends_sources_then_text_then_end(client_sans_base):
    with client_sans_base.stream("POST", "/ask/stream", json={"question": "Metformine et acidose ?"}) as r:
        events = [json.loads(line) for line in r.iter_lines() if line]
    assert events[0]["type"] == "sources" and events[-1]["type"] == "fin"
    assert "".join(e["texte"] for e in events if e["type"] == "texte")


def test_question_is_validated(client_sans_base):
    assert client_sans_base.post("/ask", json={"question": "?"}).status_code == 422
    assert client_sans_base.get("/signals", params={"statut": "n'importe quoi"}).status_code == 422


def test_assistant_down_gives_503():
    def broken():
        raise ConnectionError("Ollama arrêté")
    client = TestClient(create_app(connect=no_db, assistant_factory=broken))
    assert client.post("/ask", json={"question": "Metformine et acidose ?"}).status_code == 503


def test_metrics_count_requests_by_route(client_sans_base):
    client_sans_base.get("/health")
    text = client_sans_base.get("/metrics").text
    assert 'pharmasignal_http_requests_total{method="GET",route="/health",status="503"} 1.0' in text
    assert "pharmasignal_http_request_duration_seconds_bucket" in text


@pytest.mark.integration
@pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL non défini")
def test_endpoints_on_real_database(built):  # noqa: F811
    from pharmasignal.db import connect
    client = TestClient(create_app(connect=lambda: connect(DSN), assistant_factory=fake_assistant))

    assert client.get("/health").json() == {"status": "ok", "database": "ok"}
    stats = client.get("/stats").json()
    assert stats["signaux"] == 1 and stats["par_statut"]["connu"] == 1 and stats["molecules"] == 3

    page = client.get("/signals", params={"molecule": "metformin"}).json()   # insensible à la casse
    assert page["total"] == 1
    sig = page["items"][0]
    assert sig["reaction_pt"] == "lactic acidosis" and sig["statut_rcp"] == "connu" and sig["priorite"] == 3
    assert client.get("/signals", params={"statut": "non_retrouve"}).json()["total"] == 0
    # Tentative d'injection SQL : traitée comme une simple valeur
    assert client.get("/signals", params={"molecule": "X' OR '1'='1"}).json()["total"] == 0

    mols = {m["faers_name"]: m for m in client.get("/molecules").json()}
    assert mols["METFORMIN"]["n_signaux"] == 1
    assert client.get("/molecules/NOPE/drugs").status_code == 404
