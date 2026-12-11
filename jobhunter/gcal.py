"""Google Calendar: an event from "Applications" goes to the calendar on a button, upcoming calls come from the
calendar, and a copy of the calendar feeds the Calendar page (sync -> state/gcal_events.json, read-only).

OAuth is the same as for mail (the same gmail_client.json client), but with its own scope — only calendar.events
(read and create events; no settings, no calendar list) — and its own token: state/gcal_token.json. Mail does not
lose access if the calendar is disconnected, and vice versa.

Nothing is created without the user: draft() comes first — a preview (what, when — in local time and UTC), and the
event is written only on the "Create" button. Never any guests: Google would send invitations to them itself.
The event is marked with a private property jobhunter=<address of the event in applications_manual.toml> — the
same event is never created twice, and "Upcoming calls" does not duplicate its own event from the file.

The network goes through google-auth (AuthorizedSession), as for mail: it needs the token in the header and token
refresh; 1 request per second is enforced here (Calendar._call).
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import quote

from . import config
from .fsutil import atomic_write_text

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
LOGIN_TIMEOUT_SECONDS = 300  # Google sign-in window from the web UI: the request waits until the user clicks "Allow"
DEFAULT_MINUTES = 60
UPCOMING_DAYS = 14
PROP = "jobhunter"  # private event property: the event's address in applications_manual.toml
# a calendar is full of personal events: "Upcoming calls" keeps only what looks like a call or names a company
# from "Applications"
_CALL_RX = re.compile(r"zoom\.us|meet\.google|teams\.microsoft|calendly|interview|screening|"
                      r"\bhr\b|recruit|собес|созвон|рекрут", re.I)


class CalendarError(Exception):
    """Google did not answer or answered with an error — text for the user."""


class NotConnected(CalendarError):
    """No calendar token (or it was revoked) — sign in with the "Connect calendar" button."""


class Session(Protocol):
    """google-auth AuthorizedSession; in tests — RouteHttp from conftest."""

    def get(self, url: str, *, params: dict | None = None, timeout: float = 40) -> Any: ...

    def post(self, url: str, *, json: Any = None, timeout: float = 40) -> Any: ...


# --- sign-in ----------------------------------------------------------------------------------------------------

def _stored() -> Any:
    from google.auth.exceptions import RefreshError, TransportError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    if not config.GCAL_TOKEN_FILE.exists():
        return None
    try:
        creds = Credentials.from_authorized_user_file(str(config.GCAL_TOKEN_FILE), SCOPES)
    except ValueError as e:  # a broken file is the same as no token
        log.warning("%s is unreadable (%s) — sign in again", config.GCAL_TOKEN_FILE.name, e)
        return None
    if creds.valid:
        return creds
    if creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            log.warning("calendar token expired or revoked (%s) — sign in again", e)
            return None
        except TransportError as e:  # no network — not a sign-in problem
            raise CalendarError(f"Google Calendar did not answer: {e}")
        atomic_write_text(config.GCAL_TOKEN_FILE, creds.to_json())
        return creds
    return None


def connected() -> bool:
    """A calendar token exists — no network: an expired token is refreshed on the first request."""
    return config.GCAL_TOKEN_FILE.exists()


def can_login() -> bool:
    return config.GMAIL_CLIENT_FILE.exists()


def login() -> None:
    """Google sign-in window in the browser (as for mail, a local port). Waits up to LOGIN_TIMEOUT_SECONDS."""
    if not can_login():
        raise FileNotFoundError(f"{config.GMAIL_CLIENT_FILE.name} is missing: create a \"Desktop app\" OAuth client "
                                "in Google Cloud (see README, the mail statuses section) and enable the Calendar API")
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(config.GMAIL_CLIENT_FILE), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=LOGIN_TIMEOUT_SECONDS)
    if not creds or not creds.valid:
        raise CalendarError("Google sign-in was not completed — try again")
    config.GCAL_TOKEN_FILE.parent.mkdir(exist_ok=True)
    atomic_write_text(config.GCAL_TOKEN_FILE, creds.to_json())


def session() -> Session:
    creds = _stored()
    if creds is None:
        raise NotConnected("the calendar is not connected: press \"Connect calendar\"")
    from google.auth.transport.requests import AuthorizedSession

    return AuthorizedSession(creds)


# --- API ----------------------------------------------------------------------------------------------------------

class Calendar:
    """The user's primary calendar, at most 1 request per second."""

    def __init__(self, http: Session):
        self.http = http
        self._next = 0.0
        # the calendar account's address — from the event list reply (summary of the primary calendar); for event links
        self.account = ""

    def _call(self, method: str, params: dict | None = None, body: dict | None = None) -> dict:
        from google.auth.exceptions import RefreshError, TransportError

        delay = self._next - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self._next = time.monotonic() + config.MIN_INTERVAL
        try:
            r = (self.http.post(API, json=body, timeout=40) if method == "POST"
                 else self.http.get(API, params=params, timeout=40))
        except RefreshError:  # AuthorizedSession refreshes the token inside the request
            raise NotConnected("calendar access was revoked: connect the calendar again")
        except (OSError, TransportError) as e:  # requests.ConnectionError and timeouts are OSError subclasses
            raise CalendarError(f"Google Calendar did not answer: {e}")
        if r.status_code in (401, 403):
            text = r.text[:300]
            if "accessNotConfigured" in text or "has not been used" in text:
                raise CalendarError("the Calendar API is not enabled in Google Cloud for this OAuth client")
            raise NotConnected("calendar access was revoked: connect the calendar again")
        if r.status_code >= 400:
            raise CalendarError(f"Google Calendar: HTTP {r.status_code}")
        data: dict = r.json()
        if method == "GET" and "@" in str(data.get("summary", "")):
            self.account = str(data["summary"])
        return data

    def link(self, item: dict) -> str:
        """A link to the event in this calendar's account, not in the browser's default account."""
        return event_link(str(item.get("htmlLink", "")), self.account)

    def events(self, start: datetime, end: datetime, **params: str) -> list[dict]:
        body = self._call("GET", {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                                  "orderBy": "startTime", "maxResults": "100", **params})
        items: list[dict] = body.get("items", [])
        return items

    def find(self, key: str, when: datetime) -> dict | None:
        """The event the hunter created for this file event (± a day from its time)."""
        found = self.events(when - timedelta(days=1), when + timedelta(days=1),
                            privateExtendedProperty=f"{PROP}={key}")
        return found[0] if found else None

    def create(self, draft: dict) -> dict:
        body = {"summary": draft["summary"], "description": draft["description"],
                "start": {"dateTime": draft["start"]}, "end": {"dateTime": draft["end"]},
                "extendedProperties": {"private": {PROP: draft["key"]}}}  # no attendees: no invitations
        return self._call("POST", body=body)


# --- preview and upcoming calls ------------------------------------------------------------------------------------

def event_link(url: str, account: str) -> str:
    """htmlLink + authuser: with two Google accounts a bare link opens in the first one (u/0) — the wrong one."""
    if not url or not account:
        return url
    return f"{url}{'&' if '?' in url else '?'}authuser={quote(account)}"


def event_key(company: str, date: str, kind: str) -> str:
    """The event's address in applications_manual.toml as one string — the private property in the calendar."""
    return f"{company}|{date}|{kind}"


def local(raw: str) -> datetime:
    """A time from the file (no zone — by this computer's clock, like mail.manual_events) — with a zone."""
    when = datetime.fromisoformat(raw)
    return when if when.tzinfo else when.astimezone()


def draft(company: str, date: str, kind: str, subject: str, url: str = "", minutes: int = DEFAULT_MINUTES,
          summary: str = "") -> dict[str, Any]:
    """What will be created in the calendar — for the preview and for create (without user edits — as is)."""
    start = local(date)
    end = start + timedelta(minutes=minutes)
    description = "\n".join(p for p in (subject, url, "Created from job-hunter, the Applications page.") if p)
    return {"key": event_key(company, date, kind), "summary": summary or f"{company}: {subject or 'call'}",
            "description": description, "start": start.isoformat(), "end": end.isoformat(), "minutes": minutes,
            "local": f"{start:%d.%m %H:%M}–{end:%H:%M}",
            "utc": f"{start.astimezone(UTC):%d.%m %H:%M}–{end.astimezone(UTC):%H:%M}",
            "past": start < datetime.now(UTC)}


def _start(item: dict) -> datetime | None:
    start = item.get("start", {})
    if "dateTime" in start:
        return datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00"))
    return None  # an all-day event (vacation, holiday) is not a call


def _company_of(text: str, companies: list[str]) -> str:
    low = text.lower()
    # longer first: "Acme Bank", not "Acme"; shorter than 3 letters — false matches
    return next((c for c in sorted(companies, key=len, reverse=True)
                 if len(c) >= 3 and re.search(rf"(?<!\w){re.escape(c.lower())}(?!\w)", low)), "")


def call_stage(title: str, kind: str) -> str:
    """The meeting stage for the "Upcoming calls" strip ("Acme — tech screen"): for a calendar meeting (empty kind)
    and for a stage — by words in the title (applications_report.stage_label); for a note, an application and the
    rest — empty, the title is shown."""
    if kind not in ("", "interview"):
        return ""
    from .applications_report import stage_label  # applications_report pulls html_report — only when needed
    return stage_label(title)


def upcoming(manual: list[tuple[str, Any]], companies: list[str], cal: Calendar | None,
             now: datetime | None = None, days: int = UPCOMING_DAYS) -> dict[str, Any]:
    """Calls and reminders for `days` days: own future events from the file + what looks like a call in the calendar.

    manual — mail.manual_events(); cal — None if the calendar is not connected (then only own events).
    """
    now = now or datetime.now(UTC)
    end = now + timedelta(days=days)
    items: dict[str, dict[str, Any]] = {}
    for company, e in manual:
        if not e.manual or not now <= e.when <= end:
            continue
        key = event_key(company, e.manual[1], e.kind)
        items[key] = {"when": e.when.isoformat(), "title": e.subject or "call", "company": company,
                      "stage": call_stage(e.subject, e.kind), "kind": e.kind, "date": e.manual[1], "link": "",
                      "in_calendar": False}
    error = ""
    if cal is not None:
        try:
            found = cal.events(now, end)
        except CalendarError as err:
            error = str(err)
            found = []
        for item in found:
            start = _start(item)
            if start is None:
                continue
            key = item.get("extendedProperties", {}).get("private", {}).get(PROP, "")
            if key in items:  # created by the hunter from this file event — one row, with a link
                items[key].update(link=cal.link(item), in_calendar=True, when=start.isoformat())
                continue
            text = " ".join(str(item.get(f, "")) for f in ("summary", "description", "location", "hangoutLink"))
            company = _company_of(text, companies)
            if not (key or company or _CALL_RX.search(text)):
                continue
            title = item.get("summary", "") or "(untitled)"
            items[key or item.get("id", text)] = {
                "when": start.isoformat(), "title": title, "company": company, "stage": call_stage(title, ""),
                "kind": "", "date": "", "link": cal.link(item), "in_calendar": True}
    rows = sorted(items.values(), key=lambda r: r["when"])
    return {"connected": cal is not None, "error": error, "days": days, "items": rows}


# --- the Calendar page: a copy of the primary calendar -------------------------------------------------------------

AGENDA_BACK_DAYS = 31  # default cache window: a month back and
AGENDA_AHEAD_DAYS = 92  # three months ahead — week and month views page without requests
AGENDA_MAX_DAYS = 400  # we never request more than this at once
_MAX_PAGES = 10  # 250 events each
_VIDEO_RX = re.compile(r"https://[\w.-]*(?:zoom\.us|meet\.google\.com|teams\.microsoft\.com|teams\.live\.com|"
                       r"webex\.com|whereby\.com|meet\.jit\.si)/[^\s\"'<>]*", re.I)


def all_events(cal: Calendar, start: datetime, end: datetime) -> list[dict]:
    """Every event of the primary calendar in [start, end): recurrences expanded, page by page."""
    items: list[dict] = []
    token = ""
    for _ in range(_MAX_PAGES):
        extra = {"pageToken": token} if token else {}
        body = cal._call("GET", {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
                                 "orderBy": "startTime", "maxResults": "250", **extra})
        items += body.get("items", [])
        token = body.get("nextPageToken", "")
        if not token:
            break
    return items


def video_link(item: dict) -> str:
    """A video call link: Meet from the event, a conference (Zoom etc. via an add-on) or a link in the text."""
    for entry in item.get("conferenceData", {}).get("entryPoints", []):
        if entry.get("entryPointType") == "video" and entry.get("uri"):
            return str(entry["uri"])
    if item.get("hangoutLink"):
        return str(item["hangoutLink"])
    for field in ("location", "description"):
        m = _VIDEO_RX.search(str(item.get(field, "")))
        if m:
            return m.group(0)
    return ""


def _when(part: dict) -> tuple[str, bool]:
    """Start or end of an event: ISO with a zone, or a date (YYYY-MM-DD) for an all-day event."""
    if "dateTime" in part:
        return datetime.fromisoformat(part["dateTime"].replace("Z", "+00:00")).isoformat(), False
    return str(part.get("date", "")), True


def agenda_item(item: dict, account: str = "") -> dict[str, Any]:
    """A calendar event as the page shows it (no company: it is found on read, the list changes)."""
    start, all_day = _when(item.get("start", {}))
    end, _ = _when(item.get("end", {}))
    return {"id": str(item.get("id", "")), "title": item.get("summary", "") or "(untitled)",
            "start": start, "end": end or start, "all_day": all_day, "location": str(item.get("location", "")),
            "description": str(item.get("description", ""))[:2000],
            "link": event_link(str(item.get("htmlLink", "")), account),
            "video": video_link(item), "status": str(item.get("status", "")),
            "key": item.get("extendedProperties", {}).get("private", {}).get(PROP, "")}


def read_cache() -> dict[str, Any]:
    try:
        data: dict[str, Any] = json.loads(config.GCAL_CACHE_FILE.read_text(encoding="utf-8"))
        return data
    except (OSError, ValueError):
        return {"fetched": "", "start": "", "end": "", "items": []}


def window(start: date | None, end: date | None, today: date) -> tuple[date, date]:
    """What to request: the default window around today, widened to the requested range."""
    lo = today - timedelta(days=AGENDA_BACK_DAYS)
    hi = today + timedelta(days=AGENDA_AHEAD_DAYS)
    return min(lo, start or lo), max(hi, end or hi)


def sync(cal: Calendar, start: date, end: date) -> dict[str, Any]:
    """Download events in [start, end) and save the copy to state/ (replaces the previous one)."""
    lo = datetime.combine(start, datetime.min.time()).astimezone()
    hi = datetime.combine(end, datetime.min.time()).astimezone()
    items = [agenda_item(i, cal.account) for i in all_events(cal, lo, hi) if i.get("status") != "cancelled"]
    data = {"fetched": datetime.now(UTC).isoformat(timespec="seconds"), "start": start.isoformat(),
            "end": end.isoformat(), "items": items}
    config.GCAL_CACHE_FILE.parent.mkdir(exist_ok=True)
    atomic_write_text(config.GCAL_CACHE_FILE, json.dumps(data, ensure_ascii=False))
    return data


def covers(cache: dict[str, Any], start: date | None, end: date | None) -> bool:
    """The cache already holds the requested range."""
    if not cache.get("start"):
        return False
    return ((start is None or date.fromisoformat(cache["start"]) <= start)
            and (end is None or end <= date.fromisoformat(cache["end"])))


# a reminder to oneself, not a meeting
_TASK_RX = re.compile(r"remind|deadline|follow[ -]?up|напомн|дедлайн|(?<!\w)(?:написать|отправить|дослать)", re.I)
_AT_COMPANY_RX = re.compile(r"\s@\s+([^@|()]{2,40}?)\s*$")  # "Interview - Backend Engineer @ Acme"
_EMOJI_RX = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


def _event_type(item: dict[str, Any], company: str) -> str:
    """stage — a selection stage, task — a reminder, "" — everything else (personal, all-day)."""
    if item["key"]:
        return "stage" if item["key"].rsplit("|", 1)[-1] == "interview" else "task"
    if _TASK_RX.search(item["title"]):
        return "task"
    if item["all_day"]:
        return ""
    text = " ".join(item.get(f, "") for f in ("title", "description", "location", "video"))
    return "stage" if company or _CALL_RX.search(text) or _VIDEO_RX.search(text) else ""


def with_companies(items: list[dict[str, Any]], companies: list[str]) -> list[dict[str, Any]]:
    """What we learn about an event on read: the company from "Applications" (by title, location, description or
    the hunter's mark; none — from "@ Company" at the end of the title), the type, the stage and a short
    "Company — stage" caption for the grid."""
    out = []
    for it in items:
        company = it.get("key", "").split("|", 1)[0] if it.get("key") else ""
        if not company:
            company = _company_of(" ".join((it["title"], it["location"], it["description"])), companies)
        title = " ".join(_EMOJI_RX.sub(" ", it["title"]).split()) or it["title"]
        kind = _event_type(it, company)
        stage, label = "", title
        if kind == "stage":
            at = _AT_COMPANY_RX.search(title)
            company = company or (at.group(1) if at else "")
            stage = call_stage(title, "")
            label = f"{company} — {stage}" if company else title.split(" | ")[0]
        out.append({**it, "company": company, "type": kind, "stage": stage, "label": label})
    return out


def next_call(items: list[dict[str, Any]], now: datetime) -> dict[str, Any] | None:
    """The nearest unfinished stage from with_companies() — for the "Preparation" block."""
    calls = [(datetime.fromisoformat(i["start"]), i) for i in items
             if i["type"] == "stage" and not i["all_day"] and datetime.fromisoformat(i["end"]) > now]
    return min(calls, key=lambda c: c[0])[1] if calls else None
