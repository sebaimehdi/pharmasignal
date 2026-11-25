"""Connexion PostgreSQL et migrations SQL.

Les migrations sont les fichiers sql/migrations/NNN_*.sql, exécutés dans l'ordre.
Elles sont écrites pour être rejouables (IF NOT EXISTS, CREATE OR REPLACE).
"""
from __future__ import annotations

import os

import psycopg

from pharmasignal.config import ROOT

MIGRATIONS_DIR = ROOT / "sql" / "migrations"


def dsn_from_env() -> str:
    return (
        f"postgresql://{os.getenv('POSTGRES_USER', 'pharmasignal')}:{os.getenv('POSTGRES_PASSWORD', '')}"
        f"@{os.getenv('POSTGRES_HOST', 'localhost')}:{os.getenv('POSTGRES_PORT', '5432')}"
        f"/{os.getenv('POSTGRES_DB', 'pharmasignal')}"
    )


def connect(dsn: str | None = None) -> psycopg.Connection:
    # autocommit : chaque bloc `with conn.transaction()` est une vraie transaction indépendante
    return psycopg.connect(dsn or dsn_from_env(), autocommit=True)


def migrate(conn: psycopg.Connection) -> list[str]:
    applied = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        with conn.transaction():
            conn.execute(path.read_text(encoding="utf-8"))
        applied.append(path.name)
    return applied
