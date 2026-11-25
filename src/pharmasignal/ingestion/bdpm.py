"""Ingestion de la Base de données publique des médicaments (BDPM, ANSM) -> couche bronze.

Les fichiers sont en texte tabulé, sans en-tête, avec des encodages variables (UTF-8 ou latin-1).
On conserve le fichier brut (traçabilité) et une version JSONL avec colonnes nommées.

Usage : python -m pharmasignal.ingestion.bdpm [--local data/lake]
"""
from __future__ import annotations

import argparse
import csv
import io
import logging
from datetime import date

import requests

from pharmasignal.storage.lake import Lake, LocalLake, MinioLake, to_jsonl_gz

log = logging.getLogger("pharmasignal.bdpm")

# Colonnes documentées par la BDPM (fichiers sans en-tête)
COLUMNS: dict[str, list[str]] = {
    "CIS_bdpm.txt": [
        "cis", "denomination", "forme_pharmaceutique", "voies_administration",
        "statut_amm", "type_procedure_amm", "etat_commercialisation", "date_amm",
        "statut_bdm", "numero_autorisation_europeenne", "titulaires", "surveillance_renforcee",
    ],
    "CIS_COMPO_bdpm.txt": [
        "cis", "designation_element", "code_substance", "denomination_substance",
        "dosage", "reference_dosage", "nature_composant", "numero_liaison",
    ],
}


def decode_bdpm(raw: bytes, encoding: str = "auto") -> str:
    """Décode un fichier BDPM. En mode auto : UTF-8 d'abord, latin-1 en repli."""
    if encoding != "auto":
        return raw.decode(encoding)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse_bdpm(raw: bytes, filename: str, encoding: str = "auto") -> list[dict]:
    cols = COLUMNS[filename]
    text = decode_bdpm(raw, encoding)
    rows = []
    for line in csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE):
        if not line or all(not c.strip() for c in line):
            continue
        values = [c.strip() for c in line] + [""] * (len(cols) - len(line))
        rows.append(dict(zip(cols, values[: len(cols)], strict=True)))
    return rows


def ingest_file(lake: Lake, base_url: str, filename: str, snapshot: date,
                encoding: str = "auto", session: requests.Session | None = None) -> int:
    session = session or requests.Session()
    resp = session.get(base_url + filename, timeout=120)
    resp.raise_for_status()
    raw = resp.content
    rows = parse_bdpm(raw, filename, encoding)
    stem = filename.removesuffix(".txt")
    prefix = f"bronze/bdpm/{stem}/snapshot={snapshot.isoformat()}"
    lake.put_bytes(f"{prefix}/{filename}", raw, content_type="text/plain")
    lake.put_bytes(f"{prefix}/{stem}.jsonl.gz", to_jsonl_gz(rows), content_type="application/gzip")
    log.info("%s : %d lignes -> %s", filename, len(rows), prefix)
    return len(rows)


def main() -> None:
    from pharmasignal.config import load_settings

    parser = argparse.ArgumentParser(description="Ingestion BDPM -> bronze")
    parser.add_argument("--local", help="Écrire dans un dossier local au lieu de MinIO")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    s = load_settings()
    cfg = s.sources["bdpm"]
    lake: Lake = LocalLake(args.local) if args.local else MinioLake(
        s.minio_endpoint, s.minio_user, s.minio_password, s.minio_bucket)
    for f in cfg["files"]:
        ingest_file(lake, cfg["base_url"], f, date.today(), cfg["encoding"])


if __name__ == "__main__":
    main()
