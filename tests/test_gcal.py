"""Google Calendar: preview, creation without guests and duplicates, upcoming calls. No network: RouteHttp."""
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import web.app as web
from jobhunter import config, gcal, mail, manual_apps
from tests.conftest import RouteHttp


@pytest.fixture(autouse=True)
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "MANUAL_APPLICATIONS_FILE", tmp_path / "applications_manual.toml")
    monkeypatch.setattr(config, "GCAL_TOKEN_FILE", tmp_path / "gcal_token.json")
    monkeypatch.setattr(config, "GCAL_CACHE_FILE", tmp_path / "gcal_events.json")
    monkeypatch.setattr(config, "MAIL_CACHE_FILE", tmp_path / "mail_cache.json")
    monkeypatch.setattr(config, "MIN_INTERVAL", 0)
    monkeypatch.setattr(web, "application_companies", lambda: ["Acme", "Globex"])


def _soon(hours: int = 48) -> datetime:
    return (datetime.now() + timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)


def _add(company: str = "Acme", hours: int = 48) -> dict:
    return manual_apps.add_event(company, "interview", "tech screen", "https://example.com/job", when=_soon(hours),
                                 title="Python Developer")


def _ref(event: dict) -> dict:
    return {"company": event["company"], "date": event["date"], "kind": event["kind"]}


def test_draft_shows_local_and_utc_time():
    d = gcal.draft("Acme", "2026-12-10T14:00:00+01:00", "interview", "tech screen", "https://example.com/job", 45)
    assert d["summary"] == "Acme: tech screen"
    assert d["local"] == "10.12 14:00–14:45" and d["utc"] == "10.12 13:00–13:45"
    summer = gcal.draft("Acme", "2026-07-10T09:00:00+00:00", "other", "")
    assert summer["utc"] == "10.07 09:00–10:00" and summer["summary"] == "Acme: call"
    assert d["key"] == "Acme|2026-12-10T14:00:00+01:00|interview"
    assert "https://example.com/job" in d["description"]
    assert not d["past"] or d["start"] < datetime.now(UTC).isoformat()


def test_create_has_no_attendees_and_is_marked():
    """No guests: otherwise Google would send invitations itself. The mark prevents creating it twice."""
    http = RouteHttp(lambda method, url, data: json.dumps({"id": "e1", "htmlLink": "https://calendar/e1"}))
    cal = gcal.Calendar(http)
    cal.create(gcal.draft("Acme", "2026-12-10T14:00:00+01:00", "interview", "tech screen"))
    method, url, body = http.calls[0]
    assert method == "POST" and url == gcal.API
    assert "attendees" not in body
    assert body["extendedProperties"]["private"][gcal.PROP] == "Acme|2026-12-10T14:00:00+01:00|interview"


def test_find_asks_for_the_private_mark():
    http = RouteHttp(lambda *a: json.dumps({"items": [{"id": "e1"}]}))
    found = gcal.Calendar(http).find("Acme|2026-12-10T14:00:00|interview", datetime(2026, 12, 10, 14, tzinfo=UTC))
    assert found == {"id": "e1"}
    assert http.calls[0][2]["privateExtendedProperty"] == "jobhunter=Acme|2026-12-10T14:00:00|interview"


def test_api_errors_become_messages():
    cal = gcal.Calendar(RouteHttp(lambda *a: (401, "{}")))
    with pytest.raises(gcal.NotConnected):
        cal.events(datetime.now(UTC), datetime.now(UTC))
    cal = gcal.Calendar(RouteHttp(lambda *a: (403, '{"error": {"errors": [{"reason": "accessNotConfigured"}]}}')))
    with pytest.raises(gcal.CalendarError, match="Calendar API"):
        cal.events(datetime.now(UTC), datetime.now(UTC))
    cal = gcal.Calendar(RouteHttp(lambda *a: (500, "")))
    with pytest.raises(gcal.CalendarError, match="500"):
        cal.events(datetime.now(UTC), datetime.now(UTC))


def test_upcoming_without_calendar_shows_own_events():
    _add("Acme", 48)
    _add("Globex", 24 * 30)  # further than 14 days
    manual_apps.add_event("Acme", "applied", "applied")  # now — already past
    result = gcal.upcoming(mail.manual_events(), [], None)
    assert not result["connected"]
    assert [(r["company"], r["in_calendar"]) for r in result["items"]] == [("Acme", False)]
    assert result["items"][0]["title"] == "Python Developer — tech screen"
    assert result["items"][0]["stage"] == "technical"  # the "Upcoming calls" strip: "Acme — technical"


def test_upcoming_merges_calendar_and_filters_personal():
    event = _add("Acme", 48)
    key = gcal.event_key("Acme", event["date"], "interview")
    start = gcal.local(event["date"]).isoformat()
    items = [
        {"id": "1", "summary": "Acme: tech screen", "htmlLink": "https://calendar/1", "start": {"dateTime": start},
         "extendedProperties": {"private": {gcal.PROP: key}}},
        {"id": "2", "summary": "Dentist", "start": {"dateTime": start}},
        {"id": "3", "summary": "Call", "location": "https://zoom.us/j/1", "start": {"dateTime": start}},
        {"id": "4", "summary": "Globex final round", "start": {"dateTime": start}},
        {"id": "5", "summary": "Vacation interview", "start": {"date": "2026-12-20"}},  # all day — not a call
    ]
    cal = gcal.Calendar(RouteHttp(lambda *a: json.dumps({"items": items})))
    result = gcal.upcoming(mail.manual_events(), ["Acme", "Globex"], cal)
    rows = {r["title"]: r for r in result["items"]}
    assert set(rows) == {"Python Developer — tech screen", "Call", "Globex final round"}
    assert rows["Python Developer — tech screen"]["link"] == "https://calendar/1"  # one row, with a link
    assert rows["Globex final round"]["company"] == "Globex"
    assert rows["Globex final round"]["stage"] == "final"


def test_upcoming_reports_calendar_error():
    _add()
    cal = gcal.Calendar(RouteHttp(lambda *a: (500, "")))
    result = gcal.upcoming(mail.manual_events(), [], cal)
    assert "500" in result["error"] and len(result["items"]) == 1


def test_token_state(tmp_path, monkeypatch):
    assert not gcal.connected()
    with pytest.raises(gcal.NotConnected):
        gcal.session()
    config.GCAL_TOKEN_FILE.write_text("not a token", encoding="utf-8")
    assert gcal.connected()
    assert gcal._stored() is None  # a broken file is the same as no token
    monkeypatch.setattr(config, "GMAIL_CLIENT_FILE", tmp_path / "nope.json")
    assert not gcal.can_login()
    with pytest.raises(FileNotFoundError):
        gcal.login()


# --- the Calendar page: a copy of the primary calendar ---------------------------------------------------------

def _item(i: int, **extra) -> dict:
    return {"id": f"e{i}", "summary": f"event {i}", "htmlLink": f"https://calendar/e{i}",
            "start": {"dateTime": "2026-12-08T10:00:00+01:00"}, "end": {"dateTime": "2026-12-08T11:00:00+01:00"},
            **extra}


def test_video_link_from_conference_meet_or_text():
    zoom = {"conferenceData": {"entryPoints": [{"entryPointType": "phone", "uri": "tel:+1"},
                                               {"entryPointType": "video", "uri": "https://acme.zoom.us/j/1"}]}}
    assert gcal.video_link(zoom) == "https://acme.zoom.us/j/1"
    assert gcal.video_link({"hangoutLink": "https://meet.google.com/abc"}) == "https://meet.google.com/abc"
    teams = {"description": "Join: https://teams.microsoft.com/l/meetup-join/x?y=1 \nThanks"}
    assert gcal.video_link(teams) == "https://teams.microsoft.com/l/meetup-join/x?y=1"
    assert gcal.video_link({"location": "Main office"}) == ""


def test_sync_pages_skips_cancelled_and_saves_copy():
    """All pages of the answer, cancelled ones skipped; an all-day event keeps its date; the copy goes to state/."""
    def route(method, url, params):
        if params.get("pageToken") == "p2":
            return json.dumps({"items": [_item(3, status="cancelled"),
                                         {"id": "d", "summary": "Vacation", "start": {"date": "2026-12-20"},
                                          "end": {"date": "2026-12-22"}}]})
        return json.dumps({"items": [_item(1), _item(2, hangoutLink="https://meet.google.com/x")],
                           "nextPageToken": "p2"})
    http = RouteHttp(route)
    data = gcal.sync(gcal.Calendar(http), date(2026, 11, 1), date(2027, 3, 1))
    assert len(http.calls) == 2 and http.calls[0][2]["singleEvents"] == "true"
    assert [i["id"] for i in data["items"]] == ["e1", "e2", "d"]
    assert data["items"][1]["video"] == "https://meet.google.com/x"
    day = data["items"][2]
    assert day["all_day"] and day["start"] == "2026-12-20" and day["end"] == "2026-12-22"
    assert gcal.read_cache() == data
    assert gcal.covers(data, date(2026, 12, 1), date(2027, 1, 1))
    assert not gcal.covers(data, date(2026, 10, 1), None)


def test_read_cache_without_file():
    assert gcal.read_cache() == {"fetched": "", "start": "", "end": "", "items": []}
    assert not gcal.covers(gcal.read_cache(), None, None)


def test_window_extends_default_to_requested():
    today = date(2026, 12, 4)
    assert gcal.window(None, None, today) == (date(2026, 11, 3), date(2027, 3, 6))
    assert gcal.window(date(2026, 6, 1), date(2026, 7, 1), today) == (date(2026, 6, 1), date(2027, 3, 6))


def test_links_open_in_calendar_account():
    """Two Google accounts in the browser: a bare htmlLink opens in the default account (u/0), not in the calendar's.
    In the event list reply the summary of the primary calendar is the account address: it goes into authuser."""
    def route(method, url, params):
        if method == "POST":
            return json.dumps({"id": "n", "htmlLink": "https://www.google.com/calendar/event?eid=n"})
        return json.dumps({"summary": "work@example.com", "items": [
            _item(1, summary="Acme interview", htmlLink="https://www.google.com/calendar/event?eid=e1")]})
    cal = gcal.Calendar(RouteHttp(route))
    data = gcal.sync(cal, date(2026, 12, 1), date(2027, 1, 1))
    want = "https://www.google.com/calendar/event?eid=e1&authuser=work%40example.com"
    assert data["items"][0]["link"] == want
    soon = datetime(2026, 12, 8, 8, tzinfo=UTC)
    assert gcal.upcoming([], ["Acme"], cal, now=soon - timedelta(days=1))["items"][0]["link"] == want
    assert cal.link(cal.create(gcal.draft("Acme", "2026-12-10T14:00:00+01:00", "interview", ""))).endswith(
        "eid=n&authuser=work%40example.com")
    assert gcal.event_link("https://www.google.com/calendar/event?eid=x", "") == "https://www.google.com/calendar/event?eid=x"


def _agenda_item(title: str, **extra) -> dict:
    return {"id": title, "title": title, "start": "2026-12-14T12:00:00+01:00", "end": "2026-12-14T13:00:00+01:00",
            "all_day": False, "location": "", "description": "", "link": "", "video": "", "status": "", "key": "", **extra}


def test_event_label_is_company_and_stage():
    """The block shows "Company — stage", not the whole Google title; the type (stage / task / personal) is for colour."""
    items = [_agenda_item("👥 Acme_Interview  Kim / Python Developer", description="Acme"),
             _agenda_item("System Design Round | Software Engineer | Kim", video="https://meet.google.com/x"),
             _agenda_item("Interview - Backend Engineer @ Initech"),
             _agenda_item("Remind Globex"),
             _agenda_item("Globex: follow up", key="Globex|2026-12-14T12:00|note"),
             _agenda_item("🦷 Dentist"),
             _agenda_item("Vacation Acme", all_day=True, start="2026-12-14", end="2026-12-15")]
    got = [(i["label"], i["type"], i["stage"]) for i in gcal.with_companies(items, ["Acme", "Globex"])]
    assert got == [("Acme — screening", "stage", "screening"),
                   ("System Design Round", "stage", "system design"),
                   ("Initech — screening", "stage", "screening"),
                   ("Remind Globex", "task", ""),
                   ("Globex: follow up", "task", ""),
                   ("Dentist", "", ""),
                   ("Vacation Acme", "", "")]


def test_next_call_is_first_unfinished_stage():
    items = gcal.with_companies([
        _agenda_item("Acme interview", start="2026-12-10T12:00:00+01:00", end="2026-12-10T13:00:00+01:00"),
        _agenda_item("Dentist"),
        _agenda_item("Globex tech interview", start="2026-12-15T12:00:00+01:00", end="2026-12-15T13:00:00+01:00"),
        _agenda_item("Acme: system design interview", start="2026-12-16T12:00:00+01:00",
                     end="2026-12-16T13:00:00+01:00")], ["Acme", "Globex"])
    now = datetime(2026, 12, 11, 9, tzinfo=UTC)
    call = gcal.next_call(items, now)
    assert call is not None and (call["company"], call["stage"]) == ("Globex", "technical")
    assert gcal.next_call(items, datetime(2026, 12, 17, tzinfo=UTC)) is None


def test_revoked_token_is_not_a_crash():
    """The token is revoked while the access token is still "alive": google-auth raises RefreshError from the request —
    this is "connect again", not a 500."""
    from google.auth.exceptions import RefreshError, TransportError

    class Revoked(RouteHttp):
        def get(self, *a, **kw):
            raise RefreshError("invalid_grant")

    class Offline(RouteHttp):
        def get(self, *a, **kw):
            raise TransportError("no network")

    now = datetime.now(UTC)
    with pytest.raises(gcal.NotConnected):
        gcal.Calendar(Revoked(lambda *a: "{}")).events(now, now + timedelta(days=1))
    with pytest.raises(gcal.CalendarError, match="did not answer"):
        gcal.Calendar(Offline(lambda *a: "{}")).events(now, now + timedelta(days=1))


def test_web_preview_then_create(monkeypatch):
    """Preview changes nothing; creation writes to the calendar, a second time is 409; without access 409."""
    event = _add()
    client = TestClient(web.app)
    r = client.post("/api/calendar/preview", json={**_ref(event), "minutes": 30})
    assert r.status_code == 200, r.text
    assert r.json()["summary"] == "Acme: tech screen (Python Developer)" or r.json()["summary"].startswith("Acme")
    assert r.json()["existing"] == ""
    assert client.post("/api/calendar/events", json=_ref(event)).status_code == 409  # not connected

    created: list = []

    def route(method, url, data):
        if method == "POST":
            created.append(data)
            return json.dumps({"id": "e1", "htmlLink": "https://calendar/e1"})
        return json.dumps({"items": [{"id": "e1", "htmlLink": "https://calendar/e1"}] if created else []})
    config.GCAL_TOKEN_FILE.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(gcal, "session", lambda: RouteHttp(route))
    r = client.post("/api/calendar/events", json={**_ref(event), "summary": "Acme call", "minutes": 90})
    assert r.status_code == 201, r.text
    assert r.json() == {"id": "e1", "link": "https://calendar/e1"}
    assert created[0]["summary"] == "Acme call"
    assert client.post("/api/calendar/events", json=_ref(event)).status_code == 409  # already created
    assert client.post("/api/calendar/preview", json=_ref(event)).json()["existing"] == "https://calendar/e1"
    assert len(created) == 1


def test_web_upcoming_and_status(monkeypatch):
    _add()
    client = TestClient(web.app)
    assert client.get("/api/calendar").json() == {"connected": False, "can_login": config.GMAIL_CLIENT_FILE.exists()}
    r = client.get("/api/calendar/upcoming")
    assert r.status_code == 200 and len(r.json()["items"]) == 1 and not r.json()["connected"]
    config.GCAL_TOKEN_FILE.write_text("{}", encoding="utf-8")

    def revoked():
        raise gcal.NotConnected("calendar access was revoked")
    monkeypatch.setattr(gcal, "session", revoked)
    r = client.get("/api/calendar/upcoming")
    assert "revoked" in r.json()["error"] and len(r.json()["items"]) == 1


def test_web_connect_without_client(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "GMAIL_CLIENT_FILE", tmp_path / "nope.json")
    assert TestClient(web.app).post("/api/calendar/connect").status_code == 409


def test_web_agenda_copy_refresh_and_errors(monkeypatch):
    """GET reads the local copy; POST without a connection answers with the reason; with one it downloads and saves;
    a Google error shows next to the old copy. A period before today or longer than a year is rejected."""
    client = TestClient(web.app)
    assert client.get("/calendar").status_code == 200
    r = client.get("/api/calendar/agenda")
    assert r.status_code == 200 and r.json()["items"] == [] and r.json()["fetched"] == ""
    r = client.post("/api/calendar/agenda")
    assert r.status_code == 200 and "not connected" in r.json()["error"]

    config.GCAL_TOKEN_FILE.write_text("{}", encoding="utf-8")
    items = [_item(1, summary="Call with Globex"), _item(2, summary="Dentist"),
             _item(3, summary="Interview", extendedProperties={"private": {gcal.PROP: "Acme|2026-12-08T10:00|interview"}})]
    monkeypatch.setattr(gcal, "session", lambda: RouteHttp(lambda *a: json.dumps({"items": items})))
    r = client.post("/api/calendar/agenda", params={"start": "2026-12-01", "end": "2026-12-08"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["connected"] and body["error"] == "" and body["fetched"]
    assert [i["company"] for i in body["items"]] == ["Globex", "", "Acme"]
    assert body["start"] <= "2026-12-01"
    assert client.get("/api/calendar/agenda").json()["items"] == body["items"]  # the same from disk

    monkeypatch.setattr(gcal, "session", lambda: RouteHttp(lambda *a: (500, "{}")))
    r = client.post("/api/calendar/agenda")
    assert "HTTP 500" in r.json()["error"] and len(r.json()["items"]) == 3
    assert client.post("/api/calendar/agenda", params={"start": "2026-12-08", "end": "2026-12-01"}).status_code == 422
    assert client.post("/api/calendar/agenda", params={"start": "2020-01-01"}).status_code == 422
    assert client.post("/api/calendar/agenda", params={"end": "2026-13-45"}).status_code == 422
    assert client.post("/api/calendar/agenda", params={"end": "0"}).status_code == 422  # not unix time


def test_calendar_in_nav_between_applications_and_progress():
    pages = [key for key, _, _ in dict((s[0], s[3]) for s in web.NAV)["responses"]]
    assert pages == ["applications", "calendar", "progress"]


def test_web_agenda_prep_link(monkeypatch):
    """A link to the preparation for the nearest call comes with the agenda: company, stage and vacancy link from the event."""
    event = _add("Acme")
    start = _soon().astimezone()
    config.GCAL_CACHE_FILE.write_text(json.dumps({"fetched": "", "start": "", "end": "", "items": [
        _agenda_item("Acme interview", start=start.isoformat(), end=(start + timedelta(hours=1)).isoformat())]}),
        encoding="utf-8")
    prep = TestClient(web.app).get("/api/calendar/agenda").json()["prep"]
    assert prep["company"] == "Acme" and prep["stage"] == "screening" and event["company"] == "Acme"
    assert prep["link"].startswith("/prep?company=Acme&stage=") and "url=https%3A%2F%2Fexample.com%2Fjob" in prep["link"]
