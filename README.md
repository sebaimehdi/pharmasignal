# PharmaSignal

Détection de signaux de pharmacovigilance et assistant RAG open source sur les RCP.
Projet fil rouge — Titre Data Engineer RNCP 38919.

## État : sprint 0 — fondations

- [x] Infrastructure Docker : PostgreSQL, MinIO, Qdrant, Ollama
- [x] Ingestion openFDA FAERS -> bronze (pagination, bissection au-delà de 25 000, idempotence)
- [x] Ingestion BDPM -> bronze (brut + JSONL)
- [x] Tests unitaires (pytest, hors ligne) + CI GitLab (lint + tests)

## Sprint 1A — chargement PostgreSQL

- [x] Migrations SQL rejouables (`sql/migrations/`)
- [x] Chargement incrémental FAERS -> `bronze.faers_raw` (JSONB, dédoublonnage par version)
- [x] Chargement du dernier snapshot BDPM -> `bronze.bdpm_specialites`, `bronze.bdpm_compositions`
- [x] Correspondance FAERS <-> BDPM <-> CIS : vue `silver.molecule_cis` (accents, mot entier, commercialisés)
- [x] Tests d'intégration sur PostgreSQL réel + service Postgres dans la CI

## Sprint 1B — collecte des RCP (donnée non structurée)

- [x] Fiche BDPM `/medicament/{CIS}/extrait` (HTML) -> `bronze/rcp/bdpm/...`
- [x] Repli PDF EMA « product information » pour les médicaments centralisés -> `bronze/rcp/ema/...`
- [x] Découpage en rubriques officielles (4.3, 4.4, 4.8…) -> `silver.rcp_sections`
- [x] Vue de contrôle `ops.rcp_coverage`

```bash
python -m pharmasignal.ingestion.rcp --molecule METFORMIN   # test sur une molécule
python -m pharmasignal.ingestion.rcp                         # 5 médicaments par molécule
```

## Sprint 2A — transformations dbt (bronze -> silver -> gold)

```bash
python -m pharmasignal.transform        # dbt build : 7 modèles + 20 tests qualité
python -m pharmasignal.transform docs   # documentation et lignage sur http://localhost:8081
```

| Couche | Modèle | Contenu |
|---|---|---|
| silver | `faers_reports` | 1 ligne par déclaration : gravité, âge (en années), sexe, déclarant |
| silver | `faers_drugs` | 1 ligne par médicament cité : rôle (suspect / concomitant / interaction), réintroduction |
| silver | `faers_reactions` | 1 ligne par effet (terme MedDRA), dédoublonné |
| silver | `faers_drug_molecules` | médicaments rattachés au portefeuille (mot entier, associations repérées) |
| gold | `molecule_event_cases` | cas (déclaration, molécule **suspectée**, effet) |
| gold | `molecule_event_counts` | nombre de cas par couple molécule-effet : entrée des calculs PRR/ROR |
| gold | `rcp_adverse_effects` | rubrique 4.8 de référence par molécule |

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

Chargement dans PostgreSQL :

```bash
python -m pharmasignal.load.postgres
```

Tests d'intégration en local (base de test dédiée) :

```bash
docker exec ps-postgres createdb -U pharmasignal pharmasignal_test
# PowerShell : $env:TEST_DATABASE_URL="postgresql://pharmasignal:<mdp>@localhost:5432/pharmasignal_test"
pytest -q
```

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
src/pharmasignal/storage/    lecture / écriture data lake (MinIO ou local)
src/pharmasignal/load/       chargement bronze -> PostgreSQL
sql/migrations/              schéma PostgreSQL versionné
tests/                       tests unitaires
```
