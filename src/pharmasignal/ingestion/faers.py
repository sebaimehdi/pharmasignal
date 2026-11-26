"""Ingestion des déclarations d'effets indésirables openFDA FAERS -> couche bronze.

Principe :
1. Pour chaque molécule, on découpe la période en fenêtres (par défaut ~1 mois).
2. On interroge l'API avec limit=1000 et skip croissant.
3. openFDA refuse skip > 25 000 : si une fenêtre contient trop de déclarations,
   on la coupe en deux récursivement (bissection) jusqu'à passer sous la limite.
4. Chaque fenêtre est écrite en JSONL gzippé, partitionné par molécule / année / mois.
   Une fenêtre déjà présente n'est pas retéléchargée (ingestion idempotente).

Usage : python -m pharmasignal.ingestion.faers [--molecule METFORMIN] [--local data/lake]
"""
from __future__ import annotations

import argparse
import logging
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta

import requests

from pharmasignal.storage.lake import Lake, LocalLake, MinioLake, to_jsonl_gz

log = logging.getLogger("pharmasignal.faers")

BASE_URL = "https://api.fda.gov/drug/event.json"
PAGE_SIZE = 1000
MAX_SKIP = 25_000


@dataclass(frozen=True)
class Window:
    start: date
    end: date  # inclus

    def split(self) -> tuple[Window, Window]:
        mid = self.start + timedelta(days=(self.end - self.start).days // 2)
        return Window(self.start, mid), Window(mid + timedelta(days=1), self.end)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1


def month_windows(start: date, end: date, window_days: int | None = None) -> list[Window]:
    """Découpe la période en mois calendaires (1er -> dernier jour du mois).

    `window_days` est conservé pour compatibilité mais ignoré : des fenêtres de 31 jours glissantes
    décalaient les partitions (ex. 2021-12-08 -> 2022-01-07 rangé dans month=12).
    """
    windows, cur = [], start
    while cur <= end:
        next_month = date(cur.year + cur.month // 12, cur.month % 12 + 1, 1)
        w_end = min(next_month - timedelta(days=1), end)
        windows.append(Window(cur, w_end))
        cur = w_end + timedelta(days=1)
    return windows


def build_search(generic_name: str, window: Window) -> str:
    d1, d2 = window.start.strftime("%Y%m%d"), window.end.strftime("%Y%m%d")
    return f'patient.drug.openfda.generic_name.exact:"{generic_name}" AND receivedate:[{d1} TO {d2}]'


def object_key(generic_name: str, window: Window) -> str:
    return (
        f"bronze/openfda/generic_name={generic_name}/year={window.start.year}/"
        f"month={window.start.month:02d}/{window.start:%Y%m%d}_{window.end:%Y%m%d}.jsonl.gz"
    )


class OpenFDAClient:
    def __init__(self, api_key: str | None = None, session: requests.Session | None = None,
                 base_url: str = BASE_URL, max_retries: int = 5, pause_s: float = 0.3):
        self.api_key = api_key
        self.session = session or requests.Session()
        self.base_url = base_url
        self.max_retries = max_retries
        self.pause_s = pause_s

    def get(self, search: str, limit: int, skip: int) -> dict:
        params = {"search": search, "limit": limit, "skip": skip}
        if self.api_key:
            params["api_key"] = self.api_key
        for attempt in range(1, self.max_retries + 1):
            resp = self.session.get(self.base_url, params=params, timeout=60)
            if resp.status_code == 404:  # openFDA renvoie 404 quand aucun résultat
                return {"meta": {"results": {"total": 0}}, "results": []}
            if resp.status_code in (429, 500, 502, 503, 504):
                wait = 2 ** attempt
                log.warning("HTTP %s, nouvelle tentative dans %ss", resp.status_code, wait)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            time.sleep(self.pause_s)  # respect des quotas
            return resp.json()
        raise RuntimeError(f"Échec après {self.max_retries} tentatives : {search}")

    def total(self, search: str) -> int:
        return self.get(search, limit=1, skip=0)["meta"]["results"]["total"]

    def count(self, search: str | None, field: str, limit: int = 1000) -> list[dict]:
        """Comptage agrégé côté openFDA (paramètre `count`) : [{"term": ..., "count": ...}, ...]."""
        params = {"count": field, "limit": limit}
        if search:
            params["search"] = search
        if self.api_key:
            params["api_key"] = self.api_key
        for attempt in range(1, self.max_retries + 1):
            resp = self.session.get(self.base_url, params=params, timeout=60)
            if resp.status_code == 404:
                return []
            if resp.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            resp.raise_for_status()
            time.sleep(self.pause_s)
            return resp.json().get("results", [])
        raise RuntimeError(f"Échec du comptage après {self.max_retries} tentatives : {search}")


def fetch_window(client: OpenFDAClient, generic_name: str, window: Window) -> Iterator[list[dict]]:
    """Renvoie les pages de résultats d'une fenêtre, en la redécoupant si elle dépasse MAX_SKIP."""
    search = build_search(generic_name, window)
    total = client.total(search)
    if total == 0:
        return
    if total > MAX_SKIP + PAGE_SIZE and window.days > 1:
        left, right = window.split()
        log.info("%s %s->%s : %d déclarations, découpage", generic_name, window.start, window.end, total)
        yield from fetch_window(client, generic_name, left)
        yield from fetch_window(client, generic_name, right)
        return
    for skip in range(0, min(total, MAX_SKIP + PAGE_SIZE), PAGE_SIZE):
        page = client.get(search, limit=PAGE_SIZE, skip=skip)["results"]
        if not page:
            break
        yield page


def ingest_molecule(client: OpenFDAClient, lake: Lake, generic_name: str,
                    start: date, end: date, window_days: int = 31,
                    on_written: Callable[[str, int], None] | None = None,
                    refresh_since: date | None = None) -> int:
    """Ingère une molécule mois par mois.

    Un mois déjà présent dans le data lake n'est pas retéléchargé (idempotence), SAUF s'il se
    termine après `refresh_since` : le mois en cours se remplit jour après jour, il faut donc
    le rafraîchir à chaque exécution quotidienne.
    """
    written = 0
    for window in month_windows(start, end, window_days):
        key = object_key(generic_name, window)
        is_recent = refresh_since is not None and window.end >= refresh_since
        if lake.exists(key) and not is_recent:
            log.info("Déjà ingéré : %s", key)
            continue
        records = [rec for page in fetch_window(client, generic_name, window) for rec in page]
        lake.put_bytes(key, to_jsonl_gz(records), content_type="application/gzip")
        written += len(records)
        log.info("%s : %d déclarations -> %s", generic_name, len(records), key)
        if on_written:
            on_written(key, len(records))
    return written


def main() -> None:
    from pharmasignal.config import load_settings

    parser = argparse.ArgumentParser(description="Ingestion openFDA FAERS -> bronze")
    parser.add_argument("--molecule", help="Une seule molécule (nom FAERS)")
    parser.add_argument("--local", help="Écrire dans un dossier local au lieu de MinIO")
    parser.add_argument("--refresh-days", type=int, default=0,
                        help="Retélécharger les mois qui se terminent dans les N derniers jours")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from datetime import timedelta

    s = load_settings()
    lake: Lake = LocalLake(args.local) if args.local else MinioLake(
        s.minio_endpoint, s.minio_user, s.minio_password, s.minio_bucket)
    client = OpenFDAClient(api_key=s.openfda_api_key, base_url=s.sources["openfda"]["base_url"])
    refresh_since = date.today() - timedelta(days=args.refresh_days) if args.refresh_days else None
    molecules = [m for m in s.molecules if not args.molecule or m.faers_name == args.molecule.upper()]

    for m in molecules:
        n = ingest_molecule(client, lake, m.faers_name, s.period_start, s.period_end,
                            s.sources["openfda"]["window_days"], refresh_since=refresh_since)
        log.info("Terminé %s : %d déclarations", m.faers_name, n)


if __name__ == "__main__":
    main()
