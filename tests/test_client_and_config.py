from pharmasignal.config import ROOT, load_settings
from pharmasignal.ingestion.faers import OpenFDAClient


class Resp:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.params = []

    def get(self, url, params, timeout):
        self.params.append(params)
        return self.responses.pop(0)


def test_client_returns_empty_on_404():
    c = OpenFDAClient(session=Session([Resp(404)]), pause_s=0)
    assert c.total("x") == 0


def test_client_retries_on_429_then_succeeds(monkeypatch):
    monkeypatch.setattr("pharmasignal.ingestion.faers.time.sleep", lambda s: None)
    ok = Resp(200, {"meta": {"results": {"total": 7}}, "results": []})
    session = Session([Resp(429), ok])
    c = OpenFDAClient(api_key="k", session=session, pause_s=0)
    assert c.total("x") == 7
    assert session.params[0]["api_key"] == "k"


def test_portfolio_config_is_valid():
    s = load_settings(ROOT / "config" / "portfolio.yaml")
    names = [m.faers_name for m in s.molecules]
    assert len(names) == len(set(names)) >= 10
    assert s.period_start < s.period_end
    assert s.sources["openfda"]["page_size"] <= 1000
