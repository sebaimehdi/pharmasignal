"""Chargement du data lake (MinIO, bronze) vers PostgreSQL.

- FAERS : chaque fichier mensuel est chargé une seule fois (suivi dans ops.loaded_objects).
          Les déclarations sont stockées en JSONB ; en cas de doublon, on garde la version la plus récente.
- BDPM  : on recharge entièrement le dernier snapshot disponible.
- Portefeuille : copié depuis config/portfolio.yaml dans ref.portfolio.

Usage : python -m pharmasignal.load.postgres [--local data/lake]
"""
from __future__ import annotations

import argparse
import json
import logging
import re
from datetime import date

import psycopg

from pharmasignal.config import Molecule
from pharmasignal.storage.lake import Lake, read_jsonl_gz

log = logging.getLogger("pharmasignal.load")

FAERS_PREFIX = "bronze/openfda/"
SPEC_COLS = [
    "cis", "denomination", "forme_pharmaceutique", "voies_administration", "statut_amm",
    "type_procedure_amm", "etat_commercialisation", "date_amm", "statut_bdm",
    "numero_autorisation_europeenne", "titulaires", "surveillance_renforcee",
]
COMPO_COLS = [
    "cis", "designation_element", "code_substance", "denomination_substance",
    "dosage", "reference_dosage", "nature_composant", "numero_liaison",
]


def _to_date(yyyymmdd: str | None) -> date | None:
    if not yyyymmdd or len(yyyymmdd) != 8:
        return None
    return date(int(yyyymmdd[:4]), int(yyyymmdd[4:6]), int(yyyymmdd[6:]))


def _already_loaded(conn: psycopg.Connection) -> dict[str, str | None]:
    return dict(conn.execute("SELECT object_key, etag FROM ops.loaded_objects").fetchall())


def load_faers(conn: psycopg.Connection, lake: Lake) -> dict:
    """Charge les fichiers FAERS nouveaux OU modifiés (empreinte différente de celle déjà chargée)."""
    done = _already_loaded(conn)
    keys, etags = [], {}
    for k in lake.list_keys(FAERS_PREFIX):
        if not k.endswith(".jsonl.gz"):
            continue
        etags[k] = lake.etag(k)
        if k not in done or (done[k] is not None and done[k] != etags[k]):
            keys.append(k)
    total = 0
    for key in keys:
        records = read_jsonl_gz(lake.get_bytes(key))
        with conn.transaction():
            conn.execute(
                "CREATE TEMP TABLE tmp_faers (LIKE bronze.faers_raw INCLUDING DEFAULTS) ON COMMIT DROP"
            )
            with conn.cursor().copy(
                "COPY tmp_faers (safetyreportid, safetyreportversion, receivedate, source_object, payload) "
                "FROM STDIN"
            ) as copy:
                for r in records:
                    copy.write_row((
                        r.get("safetyreportid"),
                        int(r["safetyreportversion"]) if r.get("safetyreportversion") else None,
                        _to_date(r.get("receivedate")),
                        key,
                        json.dumps(r, ensure_ascii=False),
                    ))
            conn.execute("""
                INSERT INTO bronze.faers_raw
                    (safetyreportid, safetyreportversion, receivedate, source_object, payload)
                SELECT DISTINCT ON (safetyreportid)
                       safetyreportid, safetyreportversion, receivedate, source_object, payload
                FROM tmp_faers
                WHERE safetyreportid IS NOT NULL
                ORDER BY safetyreportid, safetyreportversion DESC NULLS LAST
                ON CONFLICT (safetyreportid) DO UPDATE SET
                    safetyreportversion = EXCLUDED.safetyreportversion,
                    receivedate         = EXCLUDED.receivedate,
                    source_object       = EXCLUDED.source_object,
                    payload             = EXCLUDED.payload,
                    loaded_at           = now()
                WHERE coalesce(EXCLUDED.safetyreportversion, 0)
                      >= coalesce(bronze.faers_raw.safetyreportversion, 0)
            """)
            conn.execute("""
                INSERT INTO ops.loaded_objects (object_key, records, etag) VALUES (%s, %s, %s)
                ON CONFLICT (object_key) DO UPDATE SET
                    records = EXCLUDED.records, etag = EXCLUDED.etag, loaded_at = now()
            """, (key, len(records), etags[key]))
        total += len(records)
        log.info("FAERS chargé : %s (%d déclarations)", key, len(records))
    return {"objects": len(keys), "records": total}


def latest_snapshot(lake: Lake, stem: str) -> tuple[str, date] | None:
    keys = [k for k in lake.list_keys(f"bronze/bdpm/{stem}/") if k.endswith(".jsonl.gz")]
    dated = []
    for k in keys:
        m = re.search(r"snapshot=(\d{4}-\d{2}-\d{2})", k)
        if m:
            dated.append((date.fromisoformat(m.group(1)), k))
    if not dated:
        return None
    snap, key = max(dated)
    return key, snap


def _reload_table(conn: psycopg.Connection, table: str, cols: list[str], rows: list[dict], snap: date) -> int:
    with conn.transaction():
        conn.execute(f"TRUNCATE {table}")
        with conn.cursor().copy(f"COPY {table} ({', '.join(cols)}, snapshot_date) FROM STDIN") as copy:
            seen: set[str] = set()
            for r in rows:
                if table.endswith("specialites"):  # clé primaire : une ligne par CIS
                    if r["cis"] in seen:
                        continue
                    seen.add(r["cis"])
                copy.write_row([r.get(c) or None for c in cols] + [snap])
    return len(rows)


def load_bdpm(conn: psycopg.Connection, lake: Lake) -> dict:
    result = {}
    for stem, table, cols in [
        ("CIS_bdpm", "bronze.bdpm_specialites", SPEC_COLS),
        ("CIS_COMPO_bdpm", "bronze.bdpm_compositions", COMPO_COLS),
    ]:
        found = latest_snapshot(lake, stem)
        if not found:
            log.warning("Aucun snapshot BDPM pour %s", stem)
            continue
        key, snap = found
        n = _reload_table(conn, table, cols, read_jsonl_gz(lake.get_bytes(key)), snap)
        result[stem] = n
        log.info("BDPM chargé : %s -> %s (%d lignes, snapshot %s)", key, table, n, snap)
    return result


def load_portfolio(conn: psycopg.Connection, molecules: list[Molecule]) -> int:
    with conn.transaction():
        conn.execute("TRUNCATE ref.portfolio")
        with conn.cursor().copy("COPY ref.portfolio (faers_name, dci_fr, classe) FROM STDIN") as copy:
            for m in molecules:
                copy.write_row((m.faers_name, m.dci_fr, m.classe))
    return len(molecules)


def main() -> None:
    from pharmasignal.config import load_settings
    from pharmasignal.db import connect, migrate
    from pharmasignal.storage.lake import LocalLake, MinioLake

    parser = argparse.ArgumentParser(description="Chargement bronze (MinIO) -> PostgreSQL")
    parser.add_argument("--local", help="Lire depuis un dossier local au lieu de MinIO")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    s = load_settings()
    lake: Lake = LocalLake(args.local) if args.local else MinioLake(
        s.minio_endpoint, s.minio_user, s.minio_password, s.minio_bucket)
    with connect() as conn:
        log.info("Migrations : %s", ", ".join(migrate(conn)))
        load_portfolio(conn, s.molecules)
        bdpm = load_bdpm(conn, lake)
        faers = load_faers(conn, lake)
        log.info("Terminé. BDPM : %s | FAERS : %d fichiers, %d déclarations",
                 bdpm, faers["objects"], faers["records"])
        for row in conn.execute("SELECT * FROM ops.portfolio_coverage"):
            log.info("Couverture %-14s %-14s %3d médicaments FR (%d centralisés, %d associations)", *row)


if __name__ == "__main__":
    main()
