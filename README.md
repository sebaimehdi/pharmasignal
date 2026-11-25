# PharmaSignal

Détection de signaux de pharmacovigilance et assistant RAG open source sur les RCP.
Projet fil rouge — Titre Data Engineer RNCP 38919.

## État : sprint 0 — fondations

- [x] Infrastructure Docker : PostgreSQL, MinIO, Qdrant, Ollama
- [x] Ingestion openFDA FAERS -> bronze (pagination, bissection au-delà de 25 000, idempotence)
- [x] Ingestion BDPM -> bronze (brut + JSONL)
- [x] Tests unitaires (pytest, hors ligne) + CI GitLab (lint + tests)
- [ ] Sprint 1 : RCP (non structuré), chargement Postgres, Airflow

## Prérequis

- Docker Desktop
- Python 3.11+
- Clé API openFDA gratuite : https://open.fda.gov/apis/authentication/

## Démarrage

```bash
make setup              # venv + dépendances + .env
# éditer .env : mots de passe + OPENFDA_API_KEY
make up                 # lance l'infrastructure
make ps                 # vérifier que tout est "healthy"
make test               # 12 tests doivent passer

# Première ingestion, sur une seule molécule pour commencer
make ingest-faers MOL=METFORMIN
make ingest-bdpm
```

Résultat visible dans la console MinIO : http://localhost:9001 (bucket `pharmasignal-lake`).

Sans Docker, pour tester : `python -m pharmasignal.ingestion.faers --molecule METFORMIN --local data/lake`

## Organisation du data lake

```
bronze/
  openfda/generic_name=<MOLECULE>/year=YYYY/month=MM/<debut>_<fin>.jsonl.gz
  bdpm/<FICHIER>/snapshot=YYYY-MM-DD/{fichier brut, .jsonl.gz}
```

## Arborescence

```
config/portfolio.yaml        molécules surveillées + paramètres des sources
docker-compose.yml           infrastructure
sql/init/                    schémas bronze / silver / gold / ops
src/pharmasignal/ingestion/  collecte (faers.py, bdpm.py)
src/pharmasignal/storage/    écriture data lake (MinIO ou local)
tests/                       tests unitaires
```
