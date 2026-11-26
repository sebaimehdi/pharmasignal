"""API REST de PharmaSignal (FastAPI).

Elle expose aux applications (dashboard, outils métier) les résultats du pipeline :
    GET  /health                      état de l'API et de la base
    GET  /stats                       chiffres clés (signaux par statut, dernière mise à jour)
    GET  /molecules                   portefeuille surveillé + nombre de signaux / médicaments FR
    GET  /molecules/{nom}/drugs       médicaments commercialisés en France (BDPM) pour une molécule
    GET  /signals                     signaux qualifiés, triés par priorité (filtres + pagination)
    POST /ask                         question à l'assistant RAG -> réponse complète + sources
    POST /ask/stream                  idem, en flux (NDJSON) : la réponse s'affiche au fil de l'eau
    GET  /metrics                     métriques Prometheus (nombre de requêtes, temps de réponse)
La documentation interactive est générée automatiquement : http://localhost:8000/docs

Lancer : uvicorn pharmasignal.api.main:app --port 8000
"""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import lru_cache

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

log = logging.getLogger("pharmasignal.api")

STATUTS = ("non_retrouve", "a_verifier", "non_qualifie", "connu")


class Question(BaseModel):
    question: str = Field(min_length=5, max_length=500,
                          examples=["La metformine peut-elle provoquer une acidose lactique ?"])


def _rows(cur: psycopg.Cursor) -> list[dict]:
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def create_app(connect: Callable[[], psycopg.Connection] | None = None,
               assistant_factory: Callable | None = None) -> FastAPI:
    """Fabrique de l'application. Les tests injectent leur base et un assistant simulé."""
    from pharmasignal import db

    connect = connect or db.connect
    if assistant_factory is None:
        from pharmasignal.ia.rag import build_default as assistant_factory

    app = FastAPI(title="PharmaSignal API", version="1.0",
                  description="Signaux de pharmacovigilance (FAERS) qualifiés par les RCP français (BDPM / EMA).")

    # ---- Monitoring : un registre par application (indépendant entre les tests) ----
    registry = CollectorRegistry()
    requests_total = Counter("pharmasignal_http_requests_total", "Requêtes HTTP",
                             ["method", "route", "status"], registry=registry)
    latency = Histogram("pharmasignal_http_request_duration_seconds", "Temps de réponse",
                        ["route"], registry=registry,
                        buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120))
    rag_answers = Counter("pharmasignal_rag_answers_total", "Réponses de l'assistant",
                          ["molecule_detectee"], registry=registry)

    @app.middleware("http")
    async def metrics_middleware(request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        route = getattr(request.scope.get("route"), "path", "inconnue")   # /signals, pas /signals?x=1
        requests_total.labels(request.method, route, str(response.status_code)).inc()
        latency.labels(route).observe(time.perf_counter() - start)
        return response

    @contextmanager
    def conn() -> Iterator[psycopg.Connection]:
        try:
            c = connect()
        except psycopg.OperationalError as exc:
            raise HTTPException(503, "Base de données indisponible") from exc
        try:
            yield c
        finally:
            c.close()

    @lru_cache(maxsize=1)
    def assistant():
        return assistant_factory()          # chargé au 1er appel : l'API démarre même sans Ollama

    # ---- Routes ----
    @app.get("/health", tags=["supervision"])
    def health():
        try:
            with conn() as c:
                c.execute("SELECT 1")
            return {"status": "ok", "database": "ok"}
        except HTTPException:
            return Response(json.dumps({"status": "degrade", "database": "indisponible"}),
                            status_code=503, media_type="application/json")

    @app.get("/metrics", include_in_schema=False)
    def metrics():
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/stats", tags=["signaux"])
    def stats():
        with conn() as c:
            par_statut = dict(c.execute(
                "SELECT statut_rcp, count(*) FROM gold.signals_qualifies GROUP BY 1").fetchall())
            forts, total = c.execute(
                "SELECT count(*) FILTER (WHERE est_signal_fort), count(*) FROM gold.signals_qualifies").fetchone()
            maj = c.execute("SELECT max(fetched_at) FROM bronze.openfda_counts").fetchone()[0]
            n_mol = c.execute("SELECT count(*) FROM ref.portfolio").fetchone()[0]
        return {"molecules": n_mol, "signaux": total, "signaux_forts": forts,
                "par_statut": {s: par_statut.get(s, 0) for s in STATUTS},
                "derniere_mise_a_jour": maj}

    @app.get("/molecules", tags=["référentiel"])
    def molecules():
        with conn() as c, c.cursor() as cur:
            cur.execute("""
                SELECT p.faers_name, p.dci_fr, p.classe,
                       (SELECT count(*) FROM gold.signals_qualifies s WHERE s.faers_name = p.faers_name)
                           AS n_signaux,
                       (SELECT count(*) FROM gold.signals_qualifies s
                         WHERE s.faers_name = p.faers_name AND s.statut_rcp = 'non_retrouve') AS n_non_retrouves,
                       (SELECT count(*) FROM silver.molecule_cis m WHERE m.faers_name = p.faers_name)
                           AS n_medicaments_fr
                FROM ref.portfolio p ORDER BY p.faers_name""")
            return _rows(cur)

    @app.get("/molecules/{faers_name}/drugs", tags=["référentiel"])
    def drugs(faers_name: str):
        with conn() as c, c.cursor() as cur:
            cur.execute("""SELECT cis, denomination, titulaires, type_procedure_amm
                           FROM silver.molecule_cis WHERE faers_name = %s ORDER BY denomination""",
                        (faers_name.upper(),))
            rows = _rows(cur)
        if not rows:
            raise HTTPException(404, f"Aucun médicament français pour {faers_name}")
        return rows

    @app.get("/signals", tags=["signaux"])
    def signals(molecule: str | None = None,
                statut: str | None = Query(None, description="non_retrouve | a_verifier | connu"),
                fort: bool | None = Query(None, description="Uniquement les signaux forts"),
                limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
        if statut and statut not in STATUTS:
            raise HTTPException(422, f"statut doit valoir l'un de {STATUTS}")
        where, params = [], {}
        if molecule:
            where.append("faers_name = %(molecule)s")
            params["molecule"] = molecule.upper()
        if statut:
            where.append("statut_rcp = %(statut)s")
            params["statut"] = statut
        if fort is not None:
            where.append("est_signal_fort = %(fort)s")
            params["fort"] = fort
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        with conn() as c, c.cursor() as cur:
            # Paramètres liés (%(x)s) : jamais de concaténation de valeurs -> pas d'injection SQL
            total = cur.execute(f"SELECT count(*) FROM gold.signals_qualifies {clause}", params).fetchone()[0]
            cur.execute(f"""
                SELECT faers_name, reaction_pt, n_cas, prr, ror, ror_ic95_bas, ror_ic95_haut, chi2,
                       est_signal_fort, statut_rcp, similarite, rubrique_rcp, extrait_rcp, priorite
                FROM gold.signals_qualifies {clause}
                ORDER BY priorite, est_signal_fort DESC, prr DESC, faers_name, reaction_pt
                LIMIT %(limit)s OFFSET %(offset)s""", {**params, "limit": limit, "offset": offset})
            return {"total": total, "limit": limit, "offset": offset, "items": _rows(cur)}

    def _sources(answer) -> list[dict]:
        return [{"rang": i, "medicament": s.get("denomination"), "rubrique": s.get("rubrique"),
                 "similarite": round(float(s.get("score", 0)), 3), "url": s.get("url"),
                 "extrait": (s.get("text") or "")[:400]} for i, s in enumerate(answer.sources, 1)]

    def _assistant():
        try:
            return assistant()
        except Exception as exc:  # Ollama / Qdrant arrêtés
            log.exception("Assistant indisponible")
            raise HTTPException(503, "Assistant indisponible (Ollama ou Qdrant arrêté ?)") from exc

    @app.post("/ask", tags=["assistant"])
    def ask(q: Question):
        answer = _assistant().ask(q.question)
        rag_answers.labels(answer.molecule or "aucune").inc()
        return {"question": q.question, "molecule": answer.molecule, "reponse": answer.text,
                "sources": _sources(answer)}

    @app.post("/ask/stream", tags=["assistant"])
    def ask_stream(q: Question):
        """Une ligne JSON par événement : sources d'abord, puis chaque morceau de texte, puis « fin »."""
        answer, tokens = _assistant().ask_stream(q.question)
        rag_answers.labels(answer.molecule or "aucune").inc()

        def events() -> Iterator[str]:
            yield json.dumps({"type": "sources", "molecule": answer.molecule,
                              "sources": _sources(answer)}, ensure_ascii=False) + "\n"
            for token in tokens:
                yield json.dumps({"type": "texte", "texte": token}, ensure_ascii=False) + "\n"
            yield json.dumps({"type": "fin"}) + "\n"
        return StreamingResponse(events(), media_type="application/x-ndjson")

    return app


def _make_default_app() -> FastAPI:
    from pharmasignal.config import load_settings

    load_settings()                         # charge le .env (identifiants PostgreSQL…)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return create_app()


app = _make_default_app()
