import gzip
import json
from datetime import date

from pharmasignal.ingestion import faers
from pharmasignal.ingestion.faers import Window, build_search, ingest_molecule, month_windows, object_key
from pharmasignal.storage.lake import LocalLake


class FakeClient:
    """Simule openFDA : `totals` donne le nombre de déclarations par fenêtre."""

    def __init__(self, total_for):
        self.total_for = total_for
        self.calls = []

    def total(self, search):
        return self.total_for(search)

    def get(self, search, limit, skip):
        self.calls.append((search, limit, skip))
        n = max(0, min(limit, self.total_for(search) - skip))
        return {"results": [{"safetyreportid": f"{skip + i}"} for i in range(n)]}


def test_month_windows_cover_period_without_overlap():
    ws = month_windows(date(2024, 1, 1), date(2024, 3, 15))
    assert ws[0].start == date(2024, 1, 1)
    assert ws[-1].end == date(2024, 3, 15)
    for a, b in zip(ws, ws[1:], strict=False):
        assert (b.start - a.end).days == 1


def test_month_windows_are_calendar_months():
    ws = month_windows(date(2021, 11, 1), date(2022, 2, 28))
    assert [(w.start, w.end) for w in ws] == [
        (date(2021, 11, 1), date(2021, 11, 30)),
        (date(2021, 12, 1), date(2021, 12, 31)),
        (date(2022, 1, 1), date(2022, 1, 31)),
        (date(2022, 2, 1), date(2022, 2, 28)),
    ]


def test_build_search_uses_exact_name_and_date_range():
    s = build_search("METFORMIN", Window(date(2024, 1, 1), date(2024, 1, 31)))
    assert 'generic_name.exact:"METFORMIN"' in s
    assert "receivedate:[20240101 TO 20240131]" in s


def test_object_key_is_partitioned():
    key = object_key("METFORMIN", Window(date(2024, 2, 1), date(2024, 2, 29)))
    assert key == "bronze/openfda/generic_name=METFORMIN/year=2024/month=02/20240201_20240229.jsonl.gz"


def test_fetch_window_paginates():
    client = FakeClient(lambda s: 2500)
    pages = list(faers.fetch_window(client, "X", Window(date(2024, 1, 1), date(2024, 1, 31))))
    assert [len(p) for p in pages] == [1000, 1000, 500]


def test_fetch_window_splits_when_over_skip_limit():
    # Une fenêtre de 31 jours trop volumineuse ; chaque moitié repasse sous la limite.
    def total_for(search):
        return 40_000 if "20240101 TO 20240131" in search else 15_000

    client = FakeClient(total_for)
    pages = list(faers.fetch_window(client, "X", Window(date(2024, 1, 1), date(2024, 1, 31))))
    assert sum(len(p) for p in pages) == 30_000
    assert all("20240101 TO 20240131" not in s for s, _, _ in client.calls)


def test_ingest_molecule_writes_and_is_idempotent(tmp_path):
    lake = LocalLake(tmp_path)
    client = FakeClient(lambda s: 3)
    n1 = ingest_molecule(client, lake, "METFORMIN", date(2024, 1, 1), date(2024, 1, 31))
    n2 = ingest_molecule(client, lake, "METFORMIN", date(2024, 1, 1), date(2024, 1, 31))
    assert (n1, n2) == (3, 0)
    path = tmp_path / object_key("METFORMIN", Window(date(2024, 1, 1), date(2024, 1, 31)))
    lines = gzip.decompress(path.read_bytes()).decode().splitlines()
    assert [json.loads(line)["safetyreportid"] for line in lines] == ["0", "1", "2"]


def test_recent_months_are_refreshed(tmp_path):
    """Les mois passés ne sont pas retéléchargés ; le mois en cours (récent) l'est à chaque exécution."""
    lake = LocalLake(tmp_path)
    client = FakeClient(lambda s: 2)
    ingest_molecule(client, lake, "M", date(2026, 9, 1), date(2026, 11, 30))
    calls_before = len(client.calls)
    ingest_molecule(client, lake, "M", date(2026, 9, 1), date(2026, 11, 30), refresh_since=date(2026, 11, 1))
    refreshed = {s for s, _, _ in client.calls[calls_before:]}
    assert refreshed == {build_search("M", Window(date(2026, 11, 1), date(2026, 11, 30)))}
