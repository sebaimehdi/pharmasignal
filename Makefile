.PHONY: setup up down ps llm ingest-faers ingest-bdpm test lint

setup:            ## Environnement Python + fichier .env
	python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
	@test -f .env || cp .env.example .env

up:               ## Démarre Postgres, MinIO, Qdrant, Ollama
	docker compose up -d

down:
	docker compose down

ps:
	docker compose ps

llm:              ## Télécharge le LLM et le modèle d'embeddings open source
	docker exec ps-ollama ollama pull mistral
	docker exec ps-ollama ollama pull bge-m3

ingest-faers:     ## Ex. : make ingest-faers MOL=METFORMIN
	python -m pharmasignal.ingestion.faers $(if $(MOL),--molecule $(MOL),)

ingest-bdpm:
	python -m pharmasignal.ingestion.bdpm

test:
	pytest -q --cov=pharmasignal --cov-report=term-missing

lint:
	ruff check src tests
