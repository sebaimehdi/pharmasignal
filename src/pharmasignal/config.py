"""Chargement de la configuration : portfolio.yaml + variables d'environnement (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Molecule:
    faers_name: str
    dci_fr: str
    classe: str


@dataclass(frozen=True)
class Settings:
    molecules: list[Molecule]
    period_start: date
    period_end: date
    sources: dict
    openfda_api_key: str | None
    minio_endpoint: str
    minio_user: str
    minio_password: str
    minio_bucket: str
    qdrant_url: str = "http://localhost:6333"
    ollama_url: str = "http://localhost:11434"
    llm_model: str = "mistral"
    embedding_model: str = "bge-m3"


def load_settings(config_path: Path | None = None) -> Settings:
    load_dotenv(ROOT / ".env")
    path = config_path or ROOT / "config" / "portfolio.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return Settings(
        molecules=[Molecule(**m) for m in raw["molecules"]],
        period_start=date.fromisoformat(raw["period"]["start"]),
        period_end=date.fromisoformat(raw["period"]["end"]),
        sources=raw["sources"],
        openfda_api_key=os.getenv("OPENFDA_API_KEY") or None,
        minio_endpoint=os.getenv("MINIO_ENDPOINT", "localhost:9000"),
        minio_user=os.getenv("MINIO_ROOT_USER", "minioadmin"),
        minio_password=os.getenv("MINIO_ROOT_PASSWORD", ""),
        minio_bucket=os.getenv("MINIO_BUCKET", "pharmasignal-lake"),
        qdrant_url=os.getenv("QDRANT_URL", "http://localhost:6333"),
        ollama_url=os.getenv("OLLAMA_URL", "http://localhost:11434"),
        llm_model=os.getenv("LLM_MODEL", "mistral"),
        embedding_model=os.getenv("EMBEDDING_MODEL", "bge-m3"),
    )
