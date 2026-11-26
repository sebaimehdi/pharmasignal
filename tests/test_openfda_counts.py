import os
from datetime import date

import pytest

from pharmasignal.db import connect, migrate
from pharmasignal.signals.openfda_counts import TOTAL, collect

DSN = os.getenv("TEST_DATABASE_URL")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL non défini")]


class FakeOpenFDA:
    """Fond FAERS : 1 000 000 déclarations ; le top 1000 global ne contient pas « rare effect »."""

    def __init__(self):
        self.searches = []

    def total(self, search):
        self.searches.append(search)
        if "reactionmeddrapt" in search:
            return 42                       # comptage individuel d'un effet rare
        return 5000 if "METFORMIN" in search.upper() else 1_000_000

    def count(self, search, field, limit=1000):
        if "METFORMIN" in search.upper():
            return [{"term": "LACTIC ACIDOSIS", "count": 80}, {"term": "RARE EFFECT", "count": 5},
                    {"term": "VERY RARE", "count": 2}]
        return [{"term": "LACTIC ACIDOSIS", "count": 900}, {"term": "NAUSEA", "count": 50000}]


def test_collect_counts_and_only_queries_missing_rare_effects():
    with connect(DSN) as conn:
        conn.execute("DROP SCHEMA IF EXISTS bronze, silver, gold, ops, ref, ia CASCADE")
        migrate(conn)
        client = FakeOpenFDA()
        res = collect(conn, client, ["METFORMIN"], date(2021, 1, 1), date(2025, 12, 31))
        assert res == {"n_total": 1_000_000, "molecules": 1, "effets_rares": 1, "effets_ignores": 0}
        rows = dict(((s, pt), n) for s, pt, n in conn.execute(
            "SELECT scope, reaction_pt, n FROM bronze.openfda_counts"))
        assert rows[("ALL", TOTAL)] == 1_000_000 and rows[("METFORMIN", TOTAL)] == 5000
        assert rows[("METFORMIN", "lactic acidosis")] == 80          # termes mis en minuscules
        assert rows[("ALL", "rare effect")] == 42                    # compté individuellement
        assert ("ALL", "very rare") not in rows                      # 2 cas < 3 : inutile de compter
        individual = [s for s in client.searches if "reactionmeddrapt" in s]
        assert individual == ['patient.reaction.reactionmeddrapt.exact:"RARE EFFECT" AND '
                              'receivedate:[20210101 TO 20251231]']


def test_escape_special_characters():
    from pharmasignal.signals.openfda_counts import escape_term

    assert escape_term("BELL^S PALSY") == "BELL\\^S PALSY"          # cas réel qui provoquait un HTTP 400
    assert escape_term("SKIN (DRY)") == "SKIN \\(DRY\\)"
    assert escape_term("NAUSEA") == "NAUSEA"


def test_one_bad_effect_does_not_stop_the_chain():
    import requests

    class Bad400(FakeOpenFDA):
        def total(self, search):
            if "BELL" in search:
                resp = requests.Response()
                resp.status_code = 400
                raise requests.HTTPError("400 Bad Request", response=resp)
            return super().total(search)

        def count(self, search, field, limit=1000):
            if "METFORMIN" in search.upper():
                return [{"term": "BELL^S PALSY", "count": 7}, {"term": "RARE EFFECT", "count": 5}]
            return []

    with connect(DSN) as conn:
        conn.execute("DROP SCHEMA IF EXISTS bronze, silver, gold, ops, ref, ia CASCADE")
        migrate(conn)
        res = collect(conn, Bad400(), ["METFORMIN"], date(2021, 1, 1), date(2025, 12, 31))
        assert res["effets_rares"] == 2 and res["effets_ignores"] == 1   # l'autre effet est bien compté
        assert conn.execute("SELECT n FROM bronze.openfda_counts WHERE scope='ALL' AND reaction_pt='rare effect'"
                            ).fetchone()[0] == 42
