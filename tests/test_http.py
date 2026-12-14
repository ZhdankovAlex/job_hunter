"""Http: a host that does not respond is skipped until the end of the run."""
import pytest
import requests

from jobhunter import http as http_mod


class _Session:
    """Fake session: an exception or a status code per URL; counts the calls."""

    def __init__(self, plan):
        self.plan, self.calls = plan, []

    def request(self, method, url, **kwargs):
        self.calls.append(url)
        outcome = self.plan(url)
        if isinstance(outcome, Exception):
            raise outcome
        r = requests.Response()
        r.status_code = outcome
        return r


@pytest.fixture
def client(monkeypatch):
    def make(plan):
        h = http_mod.Http(min_interval=0)
        session = _Session(plan)
        monkeypatch.setattr(h, "_session", lambda: session)
        h._robots["api.lever.co"] = http_mod._Robots("", "")
        h._robots["ok.example"] = http_mod._Robots("", "")
        return h, session
    return make


def test_unreachable_host_is_skipped(client):
    h, session = client(lambda url: requests.ReadTimeout("read timed out"))
    for slug in ("a", "b"):
        with pytest.raises(http_mod.FetchError):
            h.get(f"https://api.lever.co/v0/postings/{slug}")
    # the first request makes 3 attempts, the second one (the host already failed) — one
    assert len(session.calls) == 4
    with pytest.raises(http_mod.FetchError, match="skipped until the end of the run"):
        h.get("https://api.lever.co/v0/postings/c")
    assert len(session.calls) == 4  # the host was not called again


def test_success_resets_and_other_hosts_unaffected(client):
    state = {"fail": True}
    h, _session = client(lambda url: requests.ConnectTimeout("x") if "lever" in url and state["fail"] else 200)
    with pytest.raises(http_mod.FetchError):
        h.get("https://api.lever.co/v0/postings/a")
    assert h.get("https://ok.example/jobs").status_code == 200
    state["fail"] = False
    assert h.get("https://api.lever.co/v0/postings/b").status_code == 200  # back up — the counter is reset
    state["fail"] = True
    with pytest.raises(http_mod.FetchError, match=r"timed out|ConnectTimeout|x"):
        h.get("https://api.lever.co/v0/postings/c")  # the first failure in a row again — not turned off yet


def test_network_is_blocked_in_tests():
    """The no_network autouse fixture (conftest): a real outbound connect fails at once, no silent network."""
    import socket

    with pytest.raises(RuntimeError, match="FakeHttp"):
        socket.create_connection(("192.0.2.1", 80), timeout=1)


def test_rate_limited_host_is_disabled_once(client, monkeypatch, caplog):
    """After three requests in a row with 429 the host is turned off: one log line, then HostSkipped
    without a network call (ATS discovery skips the platform quietly on it)."""
    monkeypatch.setattr(http_mod, "cancel", type("C", (), {"wait": lambda self, s: False, "is_set": lambda self: False})())
    h, session = client(lambda url: 429)
    with caplog.at_level("WARNING"):
        for slug in ("a", "b", "c"):
            with pytest.raises(http_mod.FetchError, match="HTTP 429"):
                h.get(f"https://api.lever.co/v0/postings/{slug}")
        calls = len(session.calls)
        with pytest.raises(http_mod.HostSkipped):
            h.get("https://api.lever.co/v0/postings/d")
    assert len(session.calls) == calls
    assert sum("api.lever.co" in r.getMessage() and "429" in r.getMessage() for r in caplog.records) == 1


def test_html_without_charset_is_read_as_utf8(monkeypatch):
    """text/html without a charset: requests takes ISO-8859-1 and breaks Cyrillic and other non-Latin text."""
    def answer(charset):
        r = requests.Response()
        r.status_code, r._content = 200, "<p>Привет, мир</p>".encode()
        r.headers["Content-Type"] = "text/html" + charset
        r.encoding = requests.utils.get_encoding_from_headers(r.headers)  # as in the requests adapter
        return r

    h = http_mod.Http(min_interval=0)
    h._robots["ok.example"] = http_mod._Robots("", "")
    for charset in ("", "; charset=utf-8"):
        monkeypatch.setattr(h, "_session", lambda c=charset: type("S", (), {"request": lambda *a, **k: answer(c)})())
        assert h.get("https://ok.example/job").text == "<p>Привет, мир</p>"


def test_robots_outcome_is_recorded_per_source(monkeypatch):
    """The robots.txt outcome is kept per source: Sources shows it in the robots.txt column."""
    h = http_mod.Http(min_interval=0)

    class Robots(_Session):
        def get(self, url, timeout=20, allow_redirects=True):
            r = requests.Response()
            r.status_code, r._content = {"https://ok.example/robots.txt": (200, b"User-agent: *\nDisallow: /api/"),
                                         "https://down.example/robots.txt": (503, b"")}[url]
            return r

    monkeypatch.setattr(h, "_session", lambda: Robots(lambda url: 200))
    with http_mod.robots_seen() as seen:
        h.get("https://ok.example/jobs")
    assert http_mod.robots_summary(seen) == ("ok", "")
    with http_mod.robots_seen() as seen:
        h.get("https://ok.example/jobs")
        with pytest.raises(http_mod.RobotsDisallowed):
            h.get("https://ok.example/api/jobs")
    assert http_mod.robots_summary(seen) == ("disallowed", "ok.example")
    with http_mod.robots_seen() as seen, pytest.raises(http_mod.RobotsDisallowed):
        h.get("https://down.example/jobs")
    assert http_mod.robots_summary(seen) == ("unavailable", "down.example")
    with http_mod.robots_seen() as seen:
        pass
    assert http_mod.robots_summary(seen) == ("", "")
    h.get("https://ok.example/jobs")  # outside robots_seen nothing is written and nothing fails
