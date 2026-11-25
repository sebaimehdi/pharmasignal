import gzip
import json
from datetime import date

from pharmasignal.ingestion.bdpm import ingest_file, parse_bdpm
from pharmasignal.storage.lake import LocalLake

SAMPLE_CIS = (
    "60002283\tMÉTFORMINE EXEMPLE 850 mg, comprimé pelliculé\tcomprimé pelliculé\torale\t"
    "Autorisation active\tProcédure nationale\tCommercialisée\t12/03/2001\t\t\t LABO EXEMPLE\tNon\n"
    "\n"
).encode("latin-1")

SAMPLE_COMPO = (
    "60002283\tcomprimé\t02202\tCHLORHYDRATE DE METFORMINE\t850 mg\tun comprimé\tSA\t1\n"
).encode("latin-1")


def test_parse_cis_names_columns_and_decodes_latin1():
    rows = parse_bdpm(SAMPLE_CIS, "CIS_bdpm.txt")
    assert len(rows) == 1
    assert rows[0]["cis"] == "60002283"
    assert rows[0]["denomination"].startswith("MÉTFORMINE")
    assert rows[0]["titulaires"] == "LABO EXEMPLE"
    assert rows[0]["surveillance_renforcee"] == "Non"


def test_parse_compo_active_substance():
    rows = parse_bdpm(SAMPLE_COMPO, "CIS_COMPO_bdpm.txt")
    assert rows[0]["denomination_substance"] == "CHLORHYDRATE DE METFORMINE"
    assert rows[0]["nature_composant"] == "SA"


class FakeResp:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass


class FakeSession:
    def get(self, url, timeout):
        return FakeResp(SAMPLE_CIS)


def test_ingest_file_writes_raw_and_jsonl(tmp_path):
    lake = LocalLake(tmp_path)
    n = ingest_file(lake, "http://fake/", "CIS_bdpm.txt", date(2026, 11, 25), session=FakeSession())
    assert n == 1
    base = tmp_path / "bronze/bdpm/CIS_bdpm/snapshot=2026-11-25"
    assert (base / "CIS_bdpm.txt").read_bytes() == SAMPLE_CIS
    raw = gzip.decompress((base / "CIS_bdpm.jsonl.gz").read_bytes())
    rows = [json.loads(line) for line in raw.splitlines()]
    assert rows[0]["cis"] == "60002283"


def test_parse_utf8_file():
    raw = SAMPLE_COMPO.decode("latin-1").encode("utf-8")
    rows = parse_bdpm(raw, "CIS_COMPO_bdpm.txt")
    assert rows[0]["designation_element"] == "comprimé"
