"""Batch applications: a CV and a letter for every suitable vacancy of the report at once (the "Package" page).

Candidates are the vacancies of the report (state/jobs/<date>.json) with Fit >= [cv] auto_fit_min, a Python / backend
role in the title, not "office only" and not on the ban list, best Fit first. Each has its industries for the page filters.

The CV and the letter are built one vacancy at a time (POST /api/batch/build) into cv_out/batch/<date>/; what is built
and what is sent lives in state/batch/<date>.json. "Sent" writes an applied event to applications_manual.toml.
Nothing is sent out: the user applies themselves.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from . import config, cover_letter, cvgen, geo, industry, manual_apps, market_check, settings
from .fsutil import atomic_write_text

BATCH_DIR = config.ROOT / "state" / "batch"  # what is built and sent: <date>.json

# neither a level nor a profile: internships, juniors, testing — their stack Fit can be 100%
_SKIP_TITLE_RX = re.compile(r"intern\w*|стаж\w*|trainee|junior|джун\w*|\ba?qa\b|\btest\w*|тестиров\w*", re.I)
NO_COMPANY = "[company]"  # Telegram vacancies often have no company — a visible placeholder to fill in the letter


def report_days() -> list[str]:
    """Dates of reports with saved vacancies, newest first."""
    return [f.stem for f in sorted(config.JOBS_ARCHIVE_DIR.glob("*.json"), reverse=True)]


def _jobs(day: str) -> list[dict[str, Any]]:
    path = config.JOBS_ARCHIVE_DIR / f"{day}.json"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or not path.exists():
        return []
    jobs = json.loads(path.read_text(encoding="utf-8"))
    return jobs if isinstance(jobs, list) else []


def _state_file(day: str) -> Path:
    return BATCH_DIR / f"{day}.json"


def load_state(day: str) -> dict[str, dict[str, str]]:
    """{url: {cv, md, cover, sent}} — what is already built and sent from this day's package."""
    path = _state_file(day)
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def _save_state(day: str, state: dict[str, dict[str, str]]) -> None:
    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_text(_state_file(day), json.dumps(state, ensure_ascii=False, indent=1))


def _status_lookup() -> Any:
    """The status of earlier applications to the company ("🔴 Rejected …") or '' — for the mark in the list."""
    try:
        from .applications_report import StatusIndex
        return StatusIndex().lookup
    except Exception:  # a broken mail cache — the list is useful without statuses
        return lambda company: ""


def _applied_lookup() -> Callable[[str], str]:
    """An application to this vacancy (by link) in the log — applications_manual.toml, like the "🔁 already applied"
    mark in the report: the status ("Rejected", "Applied"…), '' — no applications to it."""
    try:
        from .applied import load_applications
        apps = load_applications()
    except Exception:  # a broken log — the list is useful without marks
        return lambda url: ""

    def lookup(url: str) -> str:
        found = apps.job_status(SimpleNamespace(url=url))
        return "" if found is None else (found or "applied")
    return lookup


def candidates(day: str = "") -> tuple[str, list[dict[str, Any]]]:
    """(report date, the package vacancies in application order). day='' — the latest report."""
    day = day or next(iter(report_days()), "")
    cfg = settings.get().cv
    seen: set[str] = set()
    picked = []
    for j in _jobs(day):
        url = j.get("url") or ""
        if (not url or url in seen or j.get("fit", -1) < cfg.auto_fit_min or j.get("remote") is False
                or not market_check.RELEVANT_TITLE_RX.search(j.get("title", ""))
                or _SKIP_TITLE_RX.search(j.get("title", "")) or config.RELOC_EXCLUDE_TITLE_RX.search(j.get("title", ""))
                or geo.banned(j.get("company", ""))):
            continue
        seen.add(url)
        picked.append(j)
    status = _status_lookup()
    applied = _applied_lookup()
    state = load_state(day)
    items = []
    for j in picked:
        done = state.get(j["url"], {})
        items.append({
            "url": j["url"], "company": j.get("company", "").strip(" -—"), "title": j.get("title", ""),
            "location": j.get("location", ""), "fit": j.get("fit", -1), "remote": j.get("remote"),
            "status": status(j.get("company", "")),
            "cv": done.get("cv", ""), "md": done.get("md", ""), "cover": done.get("cover", ""),
            "sent": done.get("sent", ""), "applied": applied(j["url"]),
            "industries": j.get("industries") or industry.classify(j.get("company", ""), j.get("title", ""),
                                                                   j.get("text", "")),
        })
    # by Fit; narrow further with the page filters (industry, "not applied yet")
    items.sort(key=lambda i: -i["fit"])
    return day, items


def _find(day: str, url: str) -> tuple[str, dict[str, Any]]:
    day, items = candidates(day)
    for item in items:
        if item["url"] == url:
            return day, item
    raise LookupError(f"The package of report {day or '—'} has no vacancy {url}")


def build_item(url: str, day: str = "") -> dict[str, Any]:
    """A CV (PDF) and a short letter for a package vacancy — into cv_out/batch/<date>/. LookupError — not in the package."""
    day, item = _find(day, url)
    job = next(j for j in _jobs(day) if j.get("url") == url)
    out_dir = cvgen.OUT_DIR / "batch" / day
    company = item["company"] or NO_COMPANY
    cv = cvgen.build_cv(company, item["title"], job.get("text", ""), url, out_dir=out_dir)
    letter = cover_letter.build(company, item["title"], job.get("text", ""), "short")
    cover = cover_letter.save(letter, out_dir)
    state = load_state(day)
    entry = state.setdefault(url, {})
    entry.update(cv=cv["pdf"], md=cv["md"], cover=cvgen._rel(cover))
    _save_state(day, state)
    return {**item, "cv": entry["cv"], "md": entry["md"], "cover": entry["cover"]}


def mark_sent(url: str, day: str = "") -> dict[str, Any]:
    """"Sent": an applied event in the applications log and a mark in the package. LookupError — not in the package."""
    day, item = _find(day, url)
    if not item["sent"]:
        manual_apps.add_event(item["company"], "applied", note=f"batch application, Fit {item['fit']}%",
                              url=url, title=item["title"])
        state = load_state(day)
        state.setdefault(url, {})["sent"] = date.today().isoformat()
        _save_state(day, state)
        item["sent"] = state[url]["sent"]
    return item
