from pharmasignal.ingestion import rcp


class Resp:
    def __init__(self, status, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class Flaky:
    """Répond 429 deux fois, puis 200 (cas réel observé sur le serveur de l'EMA)."""

    def __init__(self, headers=None):
        self.n, self.headers = 0, headers

    def get(self, url, headers, timeout):
        self.n += 1
        return Resp(429, headers=self.headers) if self.n < 3 else Resp(200, b"ok")


def test_429_is_retried_with_backoff(monkeypatch):
    waits = []
    monkeypatch.setattr("pharmasignal.ingestion.rcp.time.sleep", waits.append)
    s = Flaky()
    assert rcp._get(s, "http://x").content == b"ok"
    assert s.n == 3 and waits == [5, 10]


def test_retry_after_header_is_respected(monkeypatch):
    waits = []
    monkeypatch.setattr("pharmasignal.ingestion.rcp.time.sleep", waits.append)
    rcp._get(Flaky(headers={"Retry-After": "30"}), "http://x")
    assert waits == [30, 30]


def test_404_returns_none():
    class NotFound:
        def get(self, url, headers, timeout):
            return Resp(404)

    assert rcp._get(NotFound(), "http://x") is None
