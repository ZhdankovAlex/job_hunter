"""Application events from the web UI -> applications_manual.toml: new ones, editing and deleting recorded ones.

The same file you keep by hand: a new event is appended at the end as a separate [[application]] block
(several blocks of one company are merged on reading — mail.manual_events). Existing
lines and comments are not touched. The new text is checked with tomllib and encoded before writing: if
something is wrong, the file is left alone.
"""
from __future__ import annotations

import functools
import json
import threading
import tomllib
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, ParamSpec, TypeVar

import tomlkit

from . import config
from .fsutil import atomic_write_bytes, atomic_write_text

_LOCK = threading.RLock()  # adding and editing go one at a time: otherwise an edit would return the file without a just-added event
_P = ParamSpec("_P")
_R = TypeVar("_R")


def _locked(fn: Callable[_P, _R]) -> Callable[_P, _R]:
    @functools.wraps(fn)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        with _LOCK:
            return fn(*args, **kwargs)
    return wrapper


KINDS = {"applied": "Applied", "interview": "Stage / interview", "rejected": "Rejected", "declined": "Declined",
         "paused": "On hold (come back later)", "offer": "Offer", "other": "Note"}


def _toml_str(value: str) -> str:
    """A TOML string: JSON escaping fits (\\", \\\\, \\n, \\uXXXX) — except DEL: JSON leaves \\x7f as is,
    TOML forbids it, and an event with that character was not written (found by schemathesis)."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


@_locked
def add_event(company: str, kind: str, note: str = "", url: str = "", source: str = "",
              when: datetime | None = None, title: str = "") -> dict:
    """Appends an application event.

    Args:
        company: company (as in the report — the event is merged with letters by it).
        kind: applied / interview / rejected / declined / paused / offer / other.
        note: what happened, in your own words.
        url: link to the vacancy — reports will mark it "🔁 already applied".
        source: where the application went (company site, LinkedIn, Telegram…).
        when: event time; now by default.
        title: the position — one company may have several vacancies.

    Returns:
        The written event.

    Raises:
        ValueError: unknown kind or empty company.
    """
    company = company.strip()
    if not company:
        raise ValueError("A company is required")
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    when = (when or datetime.now()).replace(microsecond=0, tzinfo=None)
    fields = [f"date = {when.isoformat()}", f"kind = {_toml_str(kind)}", f"note = {_toml_str(note.strip())}"]
    if title.strip():
        fields.append(f"title = {_toml_str(title.strip())}")
    if url.strip():
        fields.append(f"url = {_toml_str(url.strip())}")
    block = (f"\n[[application]]\ncompany = {_toml_str(company)}\n"
             f"source = {_toml_str(source.strip() or 'web UI')}\n"
             f"events = [\n  {{ {', '.join(fields)} }},\n]\n")
    path = config.MANUAL_APPLICATIONS_FILE
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    text = before.rstrip("\n") + "\n" + block
    # everything is checked BEFORE writing: write_text truncates the file first and encodes after — a lone
    # surrogate (\ud800 from JSON) failed on encoding after the truncation and wiped every application
    # (found by schemathesis)
    tomllib.loads(text)
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as e:
        raise ValueError("the text has broken characters (lone UTF-16 surrogates)") from e
    atomic_write_text(path, text)
    return {"company": company, "kind": kind, "note": note.strip(), "title": title.strip(),
            "url": url.strip(), "date": when.isoformat()}


def companies() -> list[str]:
    """Companies from applications_manual.toml and the mail cache — hints in the form (the web UI caches them)."""
    from . import mail

    names = set()
    if config.MANUAL_APPLICATIONS_FILE.exists():
        data = tomllib.loads(config.MANUAL_APPLICATIONS_FILE.read_text(encoding="utf-8"))
        names |= {e["company"] for e in data.get("application", [])}
    try:
        apps, _ = mail.summarize(mail.cached_messages())
        names |= {a.company for a in apps}
    except Exception:  # no mail cache — hints come only from the file
        pass
    return sorted(names, key=str.lower)


# --- editing and deleting recorded events ----------------------------------------------------------------------
# The file is also kept by hand, so edits go through tomlkit (like the CV base in cv_base): [[application]] blocks and
# their events are matched by position, only what changed is changed, comments stay in place.

BLOCK_KEYS = ("company", "source", "events")
EVENT_KEYS = ("date", "kind", "note", "title", "url")


def _date_out(value: Any) -> str:
    """A date without time (happens in a hand-filled file) — noon, as mail.manual_events reads it."""
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return f"{value.isoformat()}T12:00:00"
    return str(value)


def _date_in(value: datetime | str) -> datetime:
    when = datetime.fromisoformat(value.strip()) if isinstance(value, str) else value
    return when.replace(microsecond=0)


def read_manual() -> dict[str, Any]:
    """[[application]] blocks of applications_manual.toml with their events — in file order."""
    path = config.MANUAL_APPLICATIONS_FILE
    data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    blocks = []
    for entry in data.get("application", []):
        events = []
        for e in entry.get("events", []):
            known = {k: v for k, v in e.items() if k in EVENT_KEYS}
            events.append({"date": _date_out(known.get("date", "")), "kind": known.get("kind", "other"),
                           "note": known.get("note", ""), "title": known.get("title", ""), "url": known.get("url", ""),
                           "extra": {k: _plain_json(v) for k, v in e.items() if k not in EVENT_KEYS}})
        blocks.append({"company": entry.get("company", ""), "source": entry.get("source", ""), "events": events,
                       "extra": {k: _plain_json(v) for k, v in entry.items() if k not in BLOCK_KEYS}})
    return {"blocks": blocks, "kinds": KINDS}


def _plain_json(value: Any) -> Any:
    """Your own keys in the file (the form does not show them) -> JSON: dates as strings."""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return [_plain_json(v) for v in value]
    return value


def _event_in(e: dict) -> dict[str, Any]:
    if e["kind"] not in KINDS:
        raise ValueError(f"kind must be one of {', '.join(KINDS)}")
    out: dict[str, Any] = {"date": _date_in(e["date"]), "kind": e["kind"], "note": e.get("note", "").strip()}
    for key in ("title", "url"):
        if value := e.get(key, "").strip():
            out[key] = value
    return {**out, **{k: v for k, v in e.get("extra", {}).items() if k not in EVENT_KEYS}}


def _events_array(events: list[dict[str, Any]]) -> Any:
    """events as a multi-line array of inline tables, as add_event writes it and as it is filled by hand."""
    rows = "".join("  { " + ", ".join(f"{tomlkit.key(k).as_string()} = {tomlkit.item(v).as_string()}"
                                     for k, v in e.items()) + " },\n" for e in events)
    return tomlkit.parse(f"x = [\n{rows}]\n")["x"]


@_locked
def save_manual(blocks: list[dict]) -> dict[str, Any]:
    """Writes the blocks as a whole: editing, deleting an event (a block without events is removed), order as in the list.

    Raises:
        ValueError: empty company, unknown kind, bad date, the file reads differently after the edit.
    """
    from .cv_base import _sync_aot

    items = []
    for b in blocks:
        events = [_event_in(e) for e in b["events"]]
        if not events:
            continue
        if not (company := b["company"].strip()):
            raise ValueError("A company is required")
        block: dict[str, Any] = {"company": company}
        if source := b.get("source", "").strip():
            block["source"] = source
        items.append({**block, **{k: v for k, v in b.get("extra", {}).items() if k not in BLOCK_KEYS},
                      "events": _events_array(events)})
    path = config.MANUAL_APPLICATIONS_FILE
    raw = path.read_bytes() if path.exists() else b""
    newline = "\r\n" if b"\r\n" in raw else "\n"
    doc = tomlkit.parse(raw.decode("utf-8").replace("\r\n", "\n"))
    if items:
        _sync_aot(doc, "application", items)
    elif "application" in doc:
        del doc["application"]
    text = tomlkit.dumps(doc)
    if tomllib.loads(text).get("application", []) != items:
        raise ValueError("after the edit the file reads differently than intended — not written")
    try:
        data = text.replace("\n", newline).encode("utf-8")
    except UnicodeEncodeError as e:
        raise ValueError("the text has broken characters (lone UTF-16 surrogates)") from e
    atomic_write_bytes(path, data)
    return read_manual()


# --- one event: find, change, delete (buttons in "History" on the applications page) ---------------------------


def _find(blocks: list[dict[str, Any]], company: str, when: str, kind: str) -> tuple[int, int]:
    """An event by its address from the report: the block's company, the date as in the file, the kind.

    Raises:
        LookupError: no such event (the file was edited by hand or the event is already deleted).
    """
    for bi, block in enumerate(blocks):
        if block["company"] != company:
            continue
        for ei, event in enumerate(block["events"]):
            if event["date"] == when and event["kind"] == kind:
                return bi, ei
    raise LookupError(f"Event {company}, {kind}, {when} not found — refresh the page")


def get_event(company: str, when: str, kind: str) -> dict[str, Any]:
    """An event with the company and "source" of its block — for the edit form.

    Raises:
        LookupError: no such event.
    """
    blocks = read_manual()["blocks"]
    bi, ei = _find(blocks, company, when, kind)
    event = blocks[bi]["events"][ei]
    return {"company": company, "source": blocks[bi]["source"],
            **{k: event[k] for k in ("date", "kind", "note", "title", "url")}}


@_locked
def update_event(company: str, when: str, kind: str, new: dict[str, Any]) -> dict[str, Any]:
    """Changes an event. A different company — the event moves to its block (the last one with that name) or to a
    new one; "source" is a block property and changes for all its events.

    Args:
        new: company, source, date (datetime or ISO; None — the old one), kind, note, title, url.

    Raises:
        LookupError: no such event.
        ValueError: empty company, unknown kind, the file reads differently after the edit.
    """
    blocks = read_manual()["blocks"]
    bi, ei = _find(blocks, company, when, kind)
    old = blocks[bi]["events"][ei]
    date_new = new.get("date")
    event = {**old, "date": _date_out(_date_in(date_new)) if date_new else old["date"], "kind": new["kind"],
             "note": new.get("note", ""), "title": new.get("title", ""), "url": new.get("url", "")}
    target = new["company"].strip()
    if not target:
        raise ValueError("A company is required")
    source = new.get("source", "").strip()
    if target == company:
        blocks[bi]["events"][ei] = event
        blocks[bi]["source"] = source or blocks[bi]["source"]
    else:
        del blocks[bi]["events"][ei]
        same = [b for b in blocks if b["company"] == target]
        if same:
            same[-1]["events"].append(event)
        else:
            blocks.append({"company": target, "source": source or blocks[bi]["source"], "events": [event], "extra": {}})
    save_manual(blocks)
    return get_event(target, event["date"], event["kind"])


@_locked
def delete_event(company: str, when: str, kind: str) -> None:
    """Deletes an event; a block without events is removed entirely.

    Raises:
        LookupError: no such event.
    """
    blocks = read_manual()["blocks"]
    bi, ei = _find(blocks, company, when, kind)
    del blocks[bi]["events"][ei]
    save_manual(blocks)
