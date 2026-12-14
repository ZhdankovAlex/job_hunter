"""Gamification of the job search: rank and XP, a streak of workdays, the next step of the week (for "Today"), wins,
a badge collection.

Only data that is already there: application events (letters from the cache + applications_manual.toml), CVs built
in cv_out/ and vacancies of the latest report (state/jobs/). No network. Rewards are only for your own actions
(an application, a tailored application, a ping to a recruiter); employer decisions (a stage, an offer, a rejection)
are memorable events in "Recent wins", without points and without "the goal is an offer". There is no daily quota,
weekends don't break the streak.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlencode

from . import (
    applications_report as ar,
    config,
    interviews as iv,
    mail,
    progress_charts as pc,
    search_insights as si,
    settings,
)
from .cvgen import slug
from .html_report import _CSS, THEME_JS, WEB_URL, _e, plural, short, short_location
from .keys import company_key

CV_DIR = config.ROOT / "cv_out"  # tailored CVs: cv_out/<date>/<Company>_<Role>/<Name>_<Role>_CV.md
JOBS_DIR = config.JOBS_ARCHIVE_DIR  # vacancies of every report: state/jobs/<date>.json
SOON_DAYS = 7  # an interview within this many days is "soon"
PING_AFTER_DAYS = 7  # waiting for an answer longer than this — worth a follow-up
LEAD_FIT = 80  # report vacancies with this Fit or higher, where you haven't applied — leads to look at
WINS_DAYS = 30  # "Recent wins" — within this period
WINS_LIMIT = 5
SHOWCASE = 8  # badges on the main screen; the rest are under "All badges"

# XP only for your own actions. Interview prep (/prep) is not saved to disk — nothing to award it for.
XP = {"apply": 10, "apply_tailored": 20, "ping": 5}
XP_LABELS = {"apply": "Application", "apply_tailored": "Tailored application", "ping": "Follow-up"}
# thresholds: a few months of steady search land in the middle of the scale
RANKS = [(0, "Scout"), (400, "Organizer"), (1200, "Active candidate"), (3000, "Strategist"),
         (6000, "Search expert")]


def local_day(when: datetime) -> date:
    """The day by this computer's clock. A typo date (0001-01-01) — as is: Windows can't convert it to a zone before 1970."""
    try:
        return when.astimezone().date() if when.tzinfo else when.date()
    except (OSError, OverflowError, ValueError):
        return when.date()


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def tailored_stems(cv_dir: Path) -> set[str]:
    """Names of tailored CVs in lower case: "acme_python_developer". The company is in the name of the vacancy folder
    (cv_out/<date>/Acme_Python_Developer/<Name>_…_CV.pdf) or, for older CVs, in the file name."""
    if not cv_dir.exists():
        return set()
    files = [p for p in cv_dir.rglob("*") if p.suffix in (".md", ".html", ".pdf")]
    return {p.stem.lower() for p in files} | {p.parent.name.lower() for p in files if p.parent != cv_dir}


def has_tailored_cv(company: str, stems: set[str]) -> bool:
    prefix = slug(company).lower() + "_"
    return prefix != "cv_" and any(s.startswith(prefix) for s in stems)


@dataclass
class Ledger:
    """Events by day: one company on one day counts once, however many letters came."""
    applies: dict[date, set[str]] = field(default_factory=lambda: defaultdict(set))
    pings: dict[date, set[str]] = field(default_factory=lambda: defaultdict(set))
    stages: dict[date, set[str]] = field(default_factory=lambda: defaultdict(set))
    rejects: dict[date, set[str]] = field(default_factory=lambda: defaultdict(set))
    messages: dict[date, set[str]] = field(default_factory=lambda: defaultdict(set))  # correspondence: letters and pings

    def action_days(self) -> set[date]:
        return {d for book in (self.applies, self.pings, self.stages) for d, names in book.items() if names}


def _trend_days(led: Ledger, today: date) -> int:
    """Days in "Trends": two of the longest periods (the difference from the previous one), or the whole history if longer."""
    first = pc.first_day(led)
    return max(2 * max(pc.PERIODS), (today - first).days + 1 if first else 0)


def ledger(apps: list[mail.Application]) -> Ledger:
    led = Ledger()
    for app in apps:
        cancelled = ar._cancelled_series(app.events)
        for e in app.events:
            d = local_day(e.when)
            if d.year < 2000:  # a typo date: otherwise the streak and weeks would count from year 1
                continue
            if e.kind == mail.APPLIED:
                led.applies[d].add(app.company)
            elif e.kind == mail.OTHER:
                led.messages[d].add(app.company)
                if not e.thread:  # a ping or a letter to a recruiter — written by hand
                    led.pings[d].add(app.company)
            elif e.kind in (mail.INTERVIEW, mail.OFFER) and e not in cancelled and not ar._CANCELLED_RX.search(e.subject):
                led.stages[d].add(app.company)
            elif e.kind == mail.REJECTED:
                led.rejects[d].add(app.company)
    return led


def is_workday(d: date) -> bool:
    return d.weekday() < 5


def _streak_walk(action_days: set[date], today: date) -> tuple[int, list[date]]:
    """(current streak, record days: [i] — the day the best streak first reached i + 1)."""
    records: list[date] = []
    if not action_days:
        return 0, records
    run = 0
    d = min(action_days)
    while d <= today:
        if is_workday(d):
            if d in action_days:
                run += 1
                if run > len(records):
                    records.append(d)
            elif d != today:
                run = 0
        d += timedelta(days=1)
    return run, records


def week_counts(led: Ledger) -> dict[date, int]:
    """Monday of the week -> applications that week (companies per day)."""
    weeks: dict[date, int] = defaultdict(int)
    for d, names in led.applies.items():
        weeks[monday(d)] += len(names)
    return weeks


def goal_weeks(weeks: dict[date, int], goal: int, today: date) -> tuple[int, int, int]:
    """(weeks with the goal met, the best and the current run of such weeks in a row) — over the whole history."""
    if not weeks:
        return 0, 0, 0
    total = run = best = 0
    w, last = min(weeks), monday(today)
    while w <= last:
        if weeks.get(w, 0) >= goal:
            total, run = total + 1, run + 1
            best = max(best, run)
        elif w != last:  # the current week is still going — falling short does not break the run
            run = 0
        w += timedelta(days=7)
    return total, best, run


def _goal_run_records(led: Ledger, goal: int, today: date) -> list[date]:
    """[i] — the day the run of goal weeks first reached i + 1 (the day the week reached the goal)."""
    reached: dict[date, date] = {}  # Monday -> the day the goal was reached
    count: dict[date, int] = defaultdict(int)
    for d in sorted(led.applies):
        w = monday(d)
        count[w] += len(led.applies[d])
        if count[w] >= goal and w not in reached:
            reached[w] = d
    records: list[date] = []
    if not count:
        return records
    run, w, last = 0, min(count), monday(today)
    while w <= last:
        if w in reached:
            run += 1
            if run > len(records):
                records.append(reached[w])
        elif w != last:
            run = 0
        w += timedelta(days=7)
    return records


def xp_breakdown(led: Ledger, staged: list[tuple[mail.Application, str]], stems: set[str]) -> dict[str, int]:
    """How many times each XP rule fired (keys as in XP): only your own actions.
    A tailored application is one to a company that has a CV in cv_out."""
    tailored = {app.company for app, _ in staged if has_tailored_cv(app.company, stems)}
    applies = [n in tailored for names in led.applies.values() for n in names]
    return {"apply": applies.count(False), "apply_tailored": applies.count(True),
            "ping": sum(len(n) for n in led.pings.values())}


def rank(xp: int) -> tuple[str, str | None, int]:
    """-> (rank, the next rank or None, XP left to it)."""
    current = RANKS[0][1]
    for threshold, name in RANKS:
        if xp >= threshold:
            current = name
        else:
            return current, name, threshold - xp
    return current, None, 0


def rank_progress(xp: int) -> float:
    lows = [t for t, _ in RANKS if t <= xp]
    highs = [t for t, _ in RANKS if t > xp]
    if not highs:
        return 1.0
    low = lows[-1]
    return (xp - low) / (highs[0] - low)


def _first_reply_after_ping(app: mail.Application) -> date | None:
    pings = [e.when for e in app.events if e.kind == mail.OTHER and not e.thread]
    if not pings:
        return None
    replies = [e.when for e in app.events if e.when > min(pings)
               and (e.thread or e.kind in (mail.INTERVIEW, mail.OFFER, mail.REJECTED))]
    return local_day(min(replies)) if replies else None


_DATE_DMY_RX = re.compile(r"(?<![\d.])(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?(?![\d.])")  # 25.11, 25.11.2026
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
# "@ Wed Nov 25, 2026 2pm" — the subject of a calendar invitation
_DATE_EN_RX = re.compile(rf"\b({'|'.join(_MONTHS)})[a-z]*\.? (\d{{1,2}})(?:, (\d{{4}}))?\b", re.I)
RECENT_STAGE_DAYS = 30  # interview dates are looked for in letters and stage notes of this period


def _dates_in(text: str, base: date) -> list[date]:
    """Dates from a text; the year, if not given, is the nearest one forward from the letter date."""
    raw = [(int(m[1]), int(m[2]), m[3]) for m in _DATE_DMY_RX.finditer(text)]
    raw += [(int(m[2]), _MONTHS.index(m[1][:3].lower()) + 1, m[3]) for m in _DATE_EN_RX.finditer(text)]
    out = []
    for dd, mm, yy in raw:
        year = (int(yy) + 2000 if len(yy) == 2 else int(yy)) if yy else base.year + (mm < base.month)
        try:
            out.append(date(year, mm, dd))
        except ValueError:
            continue
    return out


class Soon(NamedTuple):
    """The nearest interview: company, day, stage (stage_label: technical / live coding / system design…), vacancy link."""
    company: str
    day: date
    stage: str = "technical"
    url: str = ""


def vacancy_url(company: str, jobs_dir: Path) -> str:
    """The company's vacancy link for prep, '' if not found.

    First the latest event with a url in applications_manual.toml; none — the report archive, if the company has
    exactly one vacancy there (several — we don't guess which one the interview is for)."""
    from . import manual_apps
    key = company_key(company)
    found = [(e["date"], e["url"]) for b in manual_apps.read_manual()["blocks"]
             if _same_company(company_key(b["company"]), key) for e in b["events"] if e["url"]]
    if found:
        return str(max(found)[1])
    found_jobs = company_vacancies(company, jobs_dir)
    return found_jobs[0]["url"] if len(found_jobs) == 1 else ""


def company_vacancies(company: str, jobs_dir: Path) -> list[dict[str, Any]]:
    """The company's vacancies from the report archive — no repeats by link, fresh first: {url, title, day, fit}."""
    key = company_key(company)
    out: dict[str, dict[str, Any]] = {}
    for f in sorted(jobs_dir.glob("????-??-??.json"), reverse=True) if jobs_dir.exists() else []:
        try:
            jobs = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for j in jobs if isinstance(jobs, list) else []:
            if (isinstance(j, dict) and j.get("url") and str(j["url"]) not in out
                    and _same_company(company_key(str(j.get("company") or "")), key)):
                fit = j.get("fit")
                out[str(j["url"])] = {"url": str(j["url"]), "title": str(j.get("title") or ""), "day": f.stem,
                                      "fit": int(fit) if isinstance(fit, int | float) else None}
    return list(out.values())


def upcoming_interview(apps: list[mail.Application], today: date) -> Soon | None:
    """The nearest interview within SOON_DAYS: a stage dated in the future or a date in a letter subject / stage note.

    "Tech round moved from 16.11 to 25.11", "Invitation: … @ Wed Nov 25, 2026" -> Nov 25.
    Companies whose last event is a rejection (by letter or by you) are skipped.
    """
    found: list[tuple[date, str, str]] = []
    for app in apps:
        meaningful = [e for e in app.ordered if e.kind != mail.OTHER]
        if not meaningful or meaningful[-1].kind in (mail.REJECTED, mail.DECLINED, mail.PAUSED):
            continue
        for e in meaningful:
            base = local_day(e.when)
            if e.kind != mail.INTERVIEW or ar._CANCELLED_RX.search(e.subject) or (today - base).days > RECENT_STAGE_DAYS:
                continue
            days = [base, *_dates_in(e.subject, base)]
            found += [(d, app.company, e.subject) for d in days if today <= d <= today + timedelta(days=SOON_DAYS)]
    if not found:
        return None
    d, company, subject = min(found)
    return Soon(company, d, ar.stage_label(subject))


def waiting_days(apps: list[mail.Application], today: date) -> list[tuple[str, int]]:
    """(company, days of silence) with the "waiting for an answer" status and silence longer than PING_AFTER_DAYS — the longest first.

    The status is as on the Applications page, but without the applied-index marks (they are not passed here)."""
    now = datetime.combine(today, time(12), tzinfo=UTC)
    out = []
    for app in apps:
        status, _ = ar.effective_status(app, "", now)
        silent = (now - app.last.when).days
        if status == ar.WAITING and silent > PING_AFTER_DAYS:
            out.append((app.company, silent))
    return sorted(out, key=lambda x: (-x[1], x[0]))


class ReplyDue(NamedTuple):
    company: str
    days: int  # days of silence since the last event
    kind: str  # ar.WAITING or ar.ACTIVE
    why: str


def reply_due(apps: list[mail.Application], today: date) -> list[ReplyDue]:
    """"Reply due" on Today: where the ball is in our court — "waiting for an answer" longer than PING_AFTER_DAYS
    (follow up) and stages without movement for StatusIndex.NUDGE_AFTER_DAYS (ask about the next step); longest first.

    Our own replies are not visible in mail (the cache holds incoming only), so a "Remind" note from the application
    card takes the company off the list: an event in the future means no silence."""
    now = datetime.combine(today, time(12), tzinfo=UTC)
    out = []
    for app in apps:
        status, _ = ar.effective_status(app, "", now)
        silent = (now - app.last.when).days
        if status == ar.WAITING and silent > PING_AFTER_DAYS:
            out.append(ReplyDue(app.company, silent, status, "follow up"))
        elif status == ar.ACTIVE and silent >= ar.StatusIndex.NUDGE_AFTER_DAYS:
            out.append(ReplyDue(app.company, silent, status, "ask about the next step"))
    return sorted(out, key=lambda x: (-x.days, x.company))


def waiting_long(apps: list[mail.Application], today: date) -> list[str]:
    """Companies from waiting_days — names only."""
    return [c for c, _ in waiting_days(apps, today)]


def _same_company(a: str, b: str) -> bool:
    """Like the "already applied" mark in the report: the company key or a common prefix of 4+ letters."""
    return a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))


@dataclass
class ReportLeads:
    """The latest report for "Today": all vacancies, strong ones (Fit ≥ LEAD_FIT) and strong ones without an application to the company."""
    day: str
    total: int
    strong: int
    jobs: list[dict]  # fit, title, company, where, url — best Fit first


def _latest_jobs(jobs_dir: Path) -> tuple[str, list[dict]] | None:
    files = sorted(jobs_dir.glob("????-??-??.json")) if jobs_dir.exists() else []
    if not files:
        return None
    try:
        jobs = json.loads(files[-1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return files[-1].stem, [j for j in jobs if isinstance(j, dict)] if isinstance(jobs, list) else []


def _applied_keys(apps: list[mail.Application]) -> list[str]:
    return [k for k in (company_key(a.company) for a in apps) if len(k) >= 3]


def report_leads(apps: list[mail.Application], jobs_dir: Path) -> ReportLeads | None:
    """Strong vacancies of the latest report where you haven't applied — the "Today" list; None — no reports."""
    latest = _latest_jobs(jobs_dir)
    if latest is None:
        return None
    day, jobs = latest
    applied = _applied_keys(apps)
    strong = sorted((j for j in jobs if (j.get("fit") or 0) >= LEAD_FIT), key=lambda j: -(j.get("fit") or 0))
    out = [{"fit": j.get("fit") or 0, "title": j.get("title") or "", "company": (j.get("company") or "").strip(),
            "where": short_location(j.get("location") or ""), "url": j.get("url") or ""}
           for j in strong
           if not any(_same_company(company_key(j.get("company") or ""), k) for k in applied)]
    return ReportLeads(day, len(jobs), len(strong), out)


def fit_leads(apps: list[mail.Application], jobs_dir: Path) -> tuple[str, list[str]] | None:
    """(the day of the latest report, companies with Fit ≥ LEAD_FIT where you haven't applied — best Fit first) or None."""
    latest = _latest_jobs(jobs_dir)
    if latest is None:
        return None
    day, jobs = latest
    applied = _applied_keys(apps)
    seen: set[str] = set()
    out = []
    for j in sorted(jobs, key=lambda j: -(j.get("fit") or 0)):
        name = (j.get("company") or "").strip()
        key = company_key(name)
        if (j.get("fit") or 0) < LEAD_FIT or not name or key in seen or any(_same_company(key, k) for k in applied):
            continue
        seen.add(key)
        out.append(name)
    return (day, out) if out else None


# --- The next step of the week ----------------------------------------------------------------


@dataclass
class NextStep:
    """One challenge for the current situation: what to do and where to click."""
    kind: str  # interview / ping / leads / goal
    icon: str
    title: str
    detail: str = ""
    link: str = ""
    link_text: str = ""


def _names(items: list[str], n: int = 3) -> str:
    return ", ".join(items[:n]) + (f" and {len(items) - n} more" if len(items) > n else "")


# stage -> "what for" and what to review; keys are ar.stage_label labels
STAGE_PREP: dict[str, tuple[str, str]] = {
    "screening": ("the screening", "Your pitch, motivation, salary and timing — and questions for the company."),
    "live coding": ("the live coding", "Warm up on 1–2 tasks out loud: data structures, Python, tests."),
    "system design": ("the system design round", "Requirements and load, components, storage, bottlenecks — "
                                                 "and stories about architecture from your own projects."),
    "code review": ("the code review", "Readability, bugs, tests, security — what you'd tell the author and how."),
    "take-home": ("the take-home task", "Reread the requirements and agree on deadlines and the submission format."),
    "final": ("the final round", "Stories about projects and decisions, questions for the team and manager, offer expectations."),
}
TECH_PREP = ("the technical round", "Questions about the vacancy, stories about your projects and questions for the team.")
# the checklist on the prep page for a stage; keys are ar.stage_label labels
STAGE_CHECKS: dict[str, list[str]] = {
    "screening": ["A 1–2 minute pitch about yourself for this vacancy", "Why you are looking and why this company",
                  "Salary expectations and work format", "Notice period", "2–3 questions about the team and the hiring process"],
    "live coding": ["Think out loud: clarify the task and examples before code", "A simple solution first, then optimize",
                    "Time and memory complexity", "Edge cases and a couple of tests",
                    "Warm-up: 1–2 tasks on arrays, dicts, strings"],
    "system design": ["Clarify functional and non-functional requirements", "Estimate the load: RPS, data volume",
                      "API and data model", "Components: storage, cache, queues, scaling",
                      "Bottlenecks, fault tolerance, monitoring", "Your own project as an example: what you chose and why"],
    "code review": ["Understand what the code is for first, then comment", "Correctness and edge cases",
                    "Readability, names, structure", "Tests, security, performance",
                    "Phrase it as suggestions to the author"],
    "take-home": ["Reread the requirements, write down assumptions", "Agree on deadlines and the submission format",
                  "README: how to run it and what you didn't finish", "Tests for the main path"],
    "final": ["Stories about projects and decisions: role, choice, result", "Questions for the manager: goals, team, growth",
              "Offer and timing expectations", "Why this company — in your own words"],
}
TECH_CHECKS = ["The vacancy requirements — what you have and how to prove it (the block below)",
               "Stories about projects for the vacancy's stack", "Questions for the team: tasks, processes, stack"]


def next_step(today: date, soon: Soon | None, waiting: list[str], leads: tuple[str, list[str]] | None,
              goal: int, week_n: int) -> NextStep:
    """Rules by priority, the first that fits: an interview soon -> waiting long for an answer -> strong vacancies
    in the report -> the weekly application goal."""
    if soon:
        left = (soon.day - today).days
        on = "today" if left == 0 else "tomorrow" if left == 1 else f"on {short(soon.day)}"
        to, tip = STAGE_PREP.get(soon.stage, TECH_PREP)
        query = {"company": soon.company, "stage": soon.stage} | ({"url": soon.url} if soon.url else {})
        link = f"{WEB_URL}/prep?{urlencode(query)}"
        if not soon.url:
            tip += " There is no vacancy link in the application — pick a vacancy from the reports on the prep page."
        return NextStep("interview", "🎤", f"Prepare for {to} with {soon.company} {on}", tip, link,
                        "Open interview prep")
    if waiting:
        k = min(3, len(waiting))
        return NextStep("ping", "📨", f"Follow up: {plural(k, 'company', 'companies')} silent "
                        f"for more than {PING_AFTER_DAYS} days",
                        _names(waiting, k) + ". A short letter to the recruiter — then log the ping on Applications.",
                        f"{WEB_URL}/applications", "Open Applications")
    if leads:
        day, companies = leads
        return NextStep("leads", "🔎", f"Look at 3 strong vacancies from the {short(date.fromisoformat(day))} report",
                        f"Fit ≥ {LEAD_FIT}%, no applications there yet: {_names(companies)}. "
                        f"In the report — the \"Fit ≥ {LEAD_FIT}%\" button.",
                        f"{WEB_URL}/reports?file=jobs_{day}.html", "Open the report")
    left = max(0, goal - week_n)
    if left == 0:
        return NextStep("goal", "⭐", f"Weekly goal met: {week_n} of {goal}",
                        "Now quality: a tailored application where the match is the strongest.")
    return NextStep("goal", "🎯", f"{plural(left, 'application')} left to the weekly goal",
                    f"{week_n} of {goal} so far. A tailored application with a CV from cv_out gives twice the XP.",
                    f"{WEB_URL}/reports", "Open reports")


# --- Badges ---------------------------------------------------------------------------------

RARITIES = ["common", "rare", "legendary"]  # the 1st, 2nd and 3rd tier of a track
MIN_APPLIES_FOR_RATE = 20  # conversion is counted once there are enough applications for a percentage


@dataclass
class Badge:
    """A collection badge: value of target; met — earned (earned_on — when, if it can be computed)."""
    rarity: int  # index in RARITIES
    icon: str
    name: str
    about: str  # what is needed, with the target value
    value: int
    target: int
    unit: str = ""  # "%" for the conversion
    earned_on: date | None = None

    @property
    def earned(self) -> bool:
        return self.value >= self.target

    @property
    def ratio(self) -> float:
        return min(1.0, self.value / self.target) if self.target else 1.0


# A track: icon, what is counted (about N), and three tiers (name, target) — common, rare, legendary
TRACKS: list[tuple[str, str, str, list[tuple[str, int]]]] = [
    # tailored CVs — how precisely we hit the role: a match -> a bullseye -> product–market fit
    ("tailored", "🧩", "applications with a tailored CV: {n}",
     [("Match", 5), ("Bullseye", 20), ("Product–market fit", 50)]),
    ("screens", "📞", "companies where you got to screening: {n}",
     [("First contact", 3), ("Wanted candidate", 10), ("In demand", 30)]),
    ("techs", "🎯", "companies where you got to a technical round: {n}",
     [("Sniper", 1), ("Sharpshooter", 5), ("Techie", 12)]),
    ("best_streak", "🔥", "workdays in a row with actions: {n}", [("On fire", 5), ("Rhythm", 10), ("Marathoner", 20)]),
    ("goal_run", "⭐", "weeks in a row with the goal met: {n}",
     [("Two stars", 2), ("Three stars", 3), ("Five stars", 5)]),
    ("rejections", "💪", "rejections survived: {n}", [("Unbreakable", 10), ("Armor", 40), ("Titan", 100)]),
]
# One-off badges: (rarity, what is counted, icon, name, what is needed, target, unit)
SINGLES: list[tuple[int, str, str, str, str, int, str]] = [
    (0, "icebreakers", "🧊", "Icebreaker", "you wrote to a recruiter first and they answered", 1, ""),
    (1, "rate", "📈", "On target",
     f"application → screening conversion of {{n}}% or more (with {MIN_APPLIES_FOR_RATE}+ applications)", 15, "%"),
    (2, "finals", "🏁", "Finalist", "got to a final stage", 1, ""),
]


def _stage_days(led: Ledger) -> dict[str, list[date]]:
    """Company -> stage days in order."""
    out: dict[str, list[date]] = defaultdict(list)
    for d in sorted(led.stages):
        for n in led.stages[d]:
            out[n].append(d)
    return out


def goal_stats(led: Ledger, staged: list[tuple[mail.Application, str]], stems: set[str], today: date,
               goal: int) -> tuple[dict[str, int], dict[str, list[date]]]:
    """(badge counters over the whole history, days: [i] — when the counter reached i + 1).

    Stage days are approximate: screening — the first stage with a company, technical — the second, final — the last;
    a stage known only from the applied index (no letter or note) has no date. The conversion has no days."""
    rank_of = {s: i for i, (s, _) in enumerate(ar.FUNNEL)}
    tailored = {app.company for app, _ in staged if has_tailored_cv(app.company, stems)}
    applied = {n for names in led.applies.values() for n in names}
    days_of = _stage_days(led)
    reached: dict[str, list[date]] = {"screens": [], "techs": [], "finals": []}
    counts = {"screens": 0, "techs": 0, "finals": 0}
    for app, stage in staged:
        r, days = rank_of[stage], days_of.get(app.company, [])
        for key, need, pick in (("screens", ar.SCREEN, 0), ("techs", ar.TECH, 1), ("finals", ar.FINAL, -1)):
            if r >= rank_of[need]:
                counts[key] += 1
                if days:
                    reached[key].append(days[min(pick, len(days) - 1)] if pick >= 0 else days[-1])
    # rejections as in "Trends": one company per day is one (rejections for different vacancies on different days count separately)
    reject_days = sorted(d for d, names in led.rejects.items() for _ in names)
    ice = [d for d in (_first_reply_after_ping(a) for a, _ in staged) if d]
    _, streak_records = _streak_walk(led.action_days(), today)
    run_records = _goal_run_records(led, goal, today)
    stats = {
        "tailored": sum(n in tailored for names in led.applies.values() for n in names),
        **counts,
        "best_streak": len(streak_records),
        "goal_run": len(run_records),
        "rejections": len(reject_days),
        "icebreakers": len(ice),
        "rate": round(100 * counts["screens"] / len(applied)) if len(applied) >= MIN_APPLIES_FOR_RATE else 0,
    }
    dates = {
        "tailored": [d for d in sorted(led.applies) for n in led.applies[d] if n in tailored],
        **{k: sorted(v) for k, v in reached.items()},
        "best_streak": streak_records, "goal_run": run_records,
        "rejections": reject_days, "icebreakers": sorted(ice), "rate": [],
    }
    return stats, dates


def badges(stats: dict[str, int], dates: dict[str, list[date]] | None = None) -> list[Badge]:
    """The collection: three tiers in every track (common, rare, legendary), plus one-off badges."""
    dates = dates or {}

    def on(key: str, target: int) -> date | None:
        got = dates.get(key, [])
        return got[target - 1] if stats[key] >= target and len(got) >= target else None

    out = [Badge(i, icon, name, about.format(n=target), stats[key], target, earned_on=on(key, target))
           for key, icon, about, levels in TRACKS for i, (name, target) in enumerate(levels)]
    out += [Badge(r, icon, name, about.format(n=target), stats[key], target, unit, on(key, target))
            for r, key, icon, name, about, target, unit in SINGLES]
    return out


def showcase(all_badges: list[Badge], limit: int = SHOWCASE) -> list[Badge]:
    """Badges on the main screen: recently earned and the closest to earning — half and half, the shortfall is topped up."""
    earned = sorted((b for b in all_badges if b.earned),
                    key=lambda b: (b.earned_on or date.min, b.rarity), reverse=True)
    near = sorted((b for b in all_badges if not b.earned), key=lambda b: (-b.ratio, b.rarity, b.target))
    half = limit // 2
    take_e = min(len(earned), max(half, limit - len(near)))
    take_n = min(len(near), limit - take_e)
    return earned[:take_e] + near[:take_n]


# --- Recent wins --------------------------------------------------------------------------------


@dataclass
class Win:
    weight: int  # lower — more important
    day: date
    icon: str
    text: str


def recent_wins(today: date, led: Ledger, staged: list[tuple[mail.Application, str]], got: list[Badge],
                weeks: dict[date, int], streak_records: list[date], limit: int = WINS_LIMIT) -> list[Win]:
    """Events within WINS_DAYS by significance: an offer, a final, a technical round, screening, a new badge, a weekly
    and a streak record. One of each kind (up to two badges), so that five screenings don't hide the rest."""
    since = today - timedelta(days=WINS_DAYS)
    days_of = _stage_days(led)
    wins: list[Win] = []
    stage_win = {ar.OFFER: (0, "🏆", "Offer from {}"), ar.FINAL: (1, "🏁", "Final with {}"),
                 ar.TECH: (2, "🎯", "Technical round with {}"), ar.SCREEN: (3, "📞", "Screening with {}")}
    for app, stage in staged:
        days = days_of.get(app.company, [])
        if stage in stage_win and days and since <= days[-1] <= today:
            w, icon, text = stage_win[stage]
            wins.append(Win(w, days[-1], icon, text.format(app.company)))
    wins += [Win(4, b.earned_on, b.icon, f"Badge \"{b.name}\" ({RARITIES[b.rarity]})")
             for b in got if b.earned_on and since <= b.earned_on <= today]
    if weeks:
        best = max(weeks.values())
        start = min(x for x in weeks if weeks[x] == best)  # the first week with this record
        if best > 0 and since <= start <= today:
            wins.append(Win(5, min(start + timedelta(days=6), today), "📈",
                            f"Weekly record: {plural(best, 'application')}"))
    if len(streak_records) >= 2 and since <= streak_records[-1] <= today:
        n = len(streak_records)
        wins.append(Win(6, streak_records[-1], "🔥", f"Streak record: {plural(n, 'workday')}"))
    wins.sort(key=lambda x: (x.weight, -x.day.toordinal()))
    out: list[Win] = []
    for x in wins:
        if sum(y.weight == x.weight for y in out) < (2 if x.weight == 4 else 1):
            out.append(x)
    return out[:limit]


# --- Assembly --------------------------------------------------------------------------------


@dataclass
class Game:
    today: date
    goal: int
    week_n: int
    best_week: int
    best_week_start: date | None
    stars: int
    goal_run: int  # weeks in a row with the goal met (the current week doesn't break the run)
    best_goal_run: int
    streak: int
    best_streak: int
    xp: int
    xp_counts: dict[str, int]  # XP rule -> how many times it fired
    rank: str
    next_rank: str | None
    need_xp: int
    progress: float
    heat: list[list[pc.HexDay | None]]  # weeks (columns) × days Mon–Sun; None — the day hasn't come yet
    daily: list[dict]  # events by day over 2 × the longest chart period (to compare with the previous one)
    applied_companies: dict[str, int]  # a "Trends" period -> distinct companies applied to
    reject_lags: list[int]  # days from application to rejection — one per rejection (the histogram)
    insights: list[si.Insight]  # conclusions of "Search analytics"
    fit_rows: list[si.FitRow]  # vacancy Fit -> outcome
    weeks: dict[date, int]  # Monday -> applications that week (goal weeks by period)
    badges: list[Badge]
    step: NextStep
    wins: list[Win]
    processes: list[iv.Process] = field(default_factory=list)  # hiring processes by meeting


def build(today: date, staged: list[tuple[mail.Application, str]], goal: int | None = None,
          cv_dir: Path | None = None, jobs_dir: Path | None = None) -> Game:
    """staged — companies and the furthest stage with each (as in the funnel of the Applications page).
    goal — the weekly goal; None — [gamification] weekly_goal from settings.toml."""
    if goal is None:
        goal = settings.get().gamification.weekly_goal
    apps = [a for a, _ in staged]
    led = ledger(apps)
    days = led.action_days()
    streak, streak_records = _streak_walk(days, today)
    best_streak = len(streak_records)
    weeks = week_counts(led)
    this_week = monday(today)
    week_n = weeks.get(this_week, 0)
    best_week = max(weeks.values(), default=0)
    stars, best_goal_run, goal_run = goal_weeks(weeks, goal, today)
    stems = tailored_stems(cv_dir or CV_DIR)
    counts = xp_breakdown(led, staged, stems)
    xp = sum(XP[k] * n for k, n in counts.items())
    rank_name, next_rank, need = rank(xp)
    stats, dates = goal_stats(led, staged, stems, today, goal)
    got = badges(stats, dates)

    soon = upcoming_interview(apps, today)
    if soon:
        soon = soon._replace(url=vacancy_url(soon.company, jobs_dir or JOBS_DIR))
    step = next_step(today, soon, waiting_long(apps, today), fit_leads(apps, jobs_dir or JOBS_DIR), goal, week_n)
    outs = si.outcomes(staged, si.fit_by_company(jobs_dir or JOBS_DIR), today)

    daily = pc.daily(led, today, _trend_days(led, today))
    periods = pc.trend_periods(daily)
    return Game(
        today=today, goal=goal, week_n=week_n, best_week=best_week,
        best_week_start=max(weeks, key=lambda w: (weeks[w], w)) if weeks else None, stars=stars,
        goal_run=goal_run, best_goal_run=best_goal_run,
        streak=streak, best_streak=best_streak, xp=xp, xp_counts=counts, rank=rank_name, next_rank=next_rank,
        need_xp=need, progress=rank_progress(xp), heat=pc.hex_grid(led, today), weeks=dict(weeks),
        daily=daily, applied_companies=pc.applied_companies(led, today, periods), reject_lags=pc.reject_lags(led),
        insights=si.insights(outs, staged), fit_rows=si.fit_rows(outs), badges=got, step=step,
        processes=[p for a, _ in staged for p in iv.processes(a, today)],
        wins=recent_wins(today, led, staged, got, weeks, streak_records),
    )


# --- HTML ----------------------------------------------------------------------------------


CSS = """
/* blocks — like .card of the UI (web/static/app.css): card background, border, radius, spacing from the scale */
.game { background: var(--card); border: 1px solid var(--line); border-radius: var(--r-lg); box-shadow: var(--sh-1);
        padding: var(--sp-4); margin: 0 0 var(--sp-4); }
/* the block caption — like h2 of the UI (web/static/app.css): small, caps, muted */
.game h2 { font-size: var(--fs-sm); font-weight: var(--fw-medium); margin: 0 0 var(--sp-3); text-transform: uppercase;
           letter-spacing: .04em; color: var(--muted); }
.game h2 .small { margin-left: var(--sp-2); text-transform: none; letter-spacing: normal; font-weight: normal; }  /* a counter in the heading — not in caps */
.game .meter { height: 6px; background: var(--track); border-radius: var(--r-pill); overflow: hidden;
               margin-top: var(--sp-1); }
.game .meter > div { height: 100%; background: var(--accent); }
/* the header as a strip, like "Reports": the body without padding, blocks inside .page */
body.prog { padding: 0; }
.prog .topbar { display: flex; align-items: center; gap: var(--sp-3); padding: var(--sp-3) var(--sp-5);
                border-bottom: 1px solid var(--line); }
.prog .topbar h1 { margin: 0; font-size: var(--fs-xl); font-weight: var(--fw-bold); }
.prog .topbar .sp { flex: 1; }
.prog .page { padding: var(--sp-4) var(--sp-5) var(--sp-6); }
/* four tiles on top: rank, streak, week, goal weeks */
.stats4 { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: var(--sp-3); margin: 0 0 var(--sp-4); }
.stats4 .game { margin: 0; display: flex; flex-direction: column; gap: var(--sp-1); }
.stats4 .lbl { font-size: var(--fs-xs); color: var(--muted); }
.stats4 .v { font-size: var(--fs-xl); font-weight: var(--fw-bold); font-variant-numeric: tabular-nums; }
.stats4 .v.name { font-size: var(--fs-lg); }
.stats4 .meter { margin: var(--sp-1) 0; }
@media (max-width: 640px) { .stats4 { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
/* "Where XP comes from" and wins — side by side, the same height */
.pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--sp-4); margin: 0 0 var(--sp-4); }
.pair > .game { margin: 0; }
@media (max-width: 800px) { .pair { grid-template-columns: 1fr; } }
.game table.xp { width: 100%; margin: 0; }
.game table.xp .n { text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }
.game table.xp tfoot td { font-weight: var(--fw-bold); border-bottom: 0; }
/* wins */
.game .wins { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--sp-2); }
.game .wins li { display: flex; gap: var(--sp-2); align-items: baseline; }
.game .wins .when { margin-left: auto; white-space: nowrap; }
.pair summary b { font-size: var(--fs-sm); font-weight: var(--fw-medium); text-transform: uppercase;
                  letter-spacing: .04em; color: var(--muted); }
/* badge collection */
.game .badges { list-style: none; margin: 0; padding: 0; display: grid; gap: var(--sp-2);
                grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); }
.game .badge { border: 1px solid var(--line); border-radius: var(--r-md); padding: var(--sp-2) var(--sp-3); }
.game .badge .icon { font-size: var(--fs-lg); }
.game .badge.off .icon { filter: grayscale(1); opacity: .5; }
.game .badge .meter { height: 4px; }
.game .badge .tag.r1 { background: var(--accent-soft); color: var(--accent); }
.game .badge .tag.r2 { background: var(--warn-soft); color: var(--warn); }
.game .badge .tag.new { display: none; }
.game .badge.fresh { border-color: var(--accent); box-shadow: var(--focus); }
.game .badge.fresh .tag.new { display: inline-block; }
.game details { margin-top: var(--sp-3); }
.game details > summary { cursor: pointer; color: var(--accent); }
.game details > .badges { margin-top: var(--sp-3); }
/* badges: one showcase row is visible, "All badges" expands the other rows */
.game.ach > .badges { grid-auto-rows: 0; grid-template-rows: auto; row-gap: 0; overflow: hidden; }
.game.ach:has(> details[open]) > .badges { grid-auto-rows: auto; row-gap: var(--sp-2); overflow: visible; }
.game.ach > .badges > .badge { min-height: 0; }
.game.ach { display: grid; grid-template-columns: 1fr auto; align-items: baseline; }
.game.ach > .badges { grid-column: 1 / -1; }
.game.ach > details { margin: 0; }
.game.ach > details > summary { list-style: none; font-size: var(--fs-sm); }
.game.ach > details > summary::-webkit-details-marker { display: none; }
.game.ach > details[open] .more, .game.ach > details:not([open]) .less { display: none; }
details.game.folding > summary { display: flex; gap: var(--sp-2); align-items: baseline; }
details.game.folding[open] > summary { margin-bottom: var(--sp-3); }
details.game > summary { font-weight: var(--fw-medium); }
@media (max-width: 600px) {
  .game .badges { grid-template-columns: 1fr; }
}
"""

# "new" on badges earned since the page was last opened: the list of earned ones is in the browser's localStorage.
# The first visit marks nothing. The page from reports/ in the /progress frame has the same origin as the UI.
SCRIPT = """<script>
try {
  const KEY = 'jobhunter.progress.badges';
  const got = [...document.querySelectorAll('.badge[data-badge]:not(.off)')];
  const seen = JSON.parse(localStorage.getItem(KEY) || 'null');
  if (Array.isArray(seen)) got.forEach(el => { if (!seen.includes(el.dataset.badge)) el.classList.add('fresh'); });
  localStorage.setItem(KEY, JSON.stringify(got.map(el => el.dataset.badge)));
} catch (e) { /* no localStorage — just no "new" mark */ }
// collapsed blocks with data-fold ("All badges") remember whether they are open
document.querySelectorAll('details[data-fold]').forEach(d => {
  const key = 'jobhunter.progress.open.' + d.dataset.fold;
  try { const v = localStorage.getItem(key); if (v === '1' || v === '0') d.open = v === '1'; } catch (e) { /* no storage */ }
  d.addEventListener('toggle', () => { try { localStorage.setItem(key, d.open ? '1' : '0'); } catch (e) { /* no storage */ } });
});
</script>"""

def _stat(label: str, value: str, sub: str, tip: str, meter: str = "", cls: str = "v") -> str:
    return (f'<div class="game" data-tip="{_e(tip)}" tabindex="0"><div class="lbl">{_e(label)}</div>'
            f'<div class="{cls}">{value}</div>{meter}<div class="small">{sub}</div></div>')


def stats_html(g: Game) -> str:
    """Four tiles on top: rank with XP, streak of workdays, week vs the goal, goal weeks in a row."""
    xp_title = ("Experience over the whole search — only for your own actions, by the rules in \"Where XP comes from\". "
                "Stages, offers and rejections are employer decisions: they are in Recent wins, not in XP")
    next_line = f"{g.need_xp} to \"{_e(g.next_rank)}\"" if g.next_rank else "the highest rank"
    streak_title = ("Workdays in a row with at least one action: an application, a stage or a ping to a recruiter. "
                    "Saturday and Sunday don't break the streak.")
    goal_pct = min(100, round(100 * g.week_n / g.goal)) if g.goal else 100
    goal_title = (f"Applications this week (one company per day — one application). "
                  f"Reach {g.goal} and the week counts.")
    run_title = (f"Weeks in a row with {g.goal}+ applications; the current week doesn't break the run. "
                 f"Weeks like that in total — {g.stars}.")
    best_week = f" · record — {g.best_week}" if g.best_week else ""
    return (
        '<div class="stats4">'
        + _stat("Rank", _e(g.rank), f"{g.xp} XP · {next_line}", xp_title,
                f'<div class="meter"><div style="width:{round(100 * g.progress)}%"></div></div>', "v name")
        + _stat("Workday streak", str(g.streak), f"best — {g.best_streak} · weekends don't break it", streak_title)
        + _stat("Week", f"{g.week_n} / {g.goal}", f"applications{best_week}", goal_title,
                f'<div class="meter"><div style="width:{goal_pct}%"></div></div>')
        + _stat("Goal weeks in a row", str(g.goal_run), f"record — {g.best_goal_run}", run_title)
        + "</div>"
    )


def xp_html(g: Game) -> str:
    """"Where XP comes from": the rule, weight × times, points; at the bottom — the same total as in the rank tile."""
    rows = "".join(f'<tr><td>{XP_LABELS[k]}</td><td class="n">{XP[k]} × {n}</td><td class="n">{XP[k] * n}</td></tr>'
                   for k, n in g.xp_counts.items())
    return ('<section class="game"><h2>Where XP comes from</h2><table class="xp">'
            f'<tbody>{rows}</tbody><tfoot><tr><td colspan="2">Total</td><td class="n">{g.xp}</td></tr></tfoot>'
            "</table></section>")


def wins_html(g: Game) -> str:
    if g.wins:
        items = "".join(f'<li><span>{w.icon}</span><span>{_e(w.text)}</span>'
                        f'<span class="when small">{short(w.day)}</span></li>' for w in g.wins)
        body = f'<ul class="wins">{items}</ul>'
    else:
        body = f'<div class="small">No events in {WINS_DAYS} days yet — the next application may be the first.</div>'
    count = f"{len(g.wins)} in {WINS_DAYS} days" if g.wins else f"empty in {WINS_DAYS} days"
    # a plain block, like "Where XP comes from" next to it: it doesn't collapse (once collapsed it stayed hidden)
    return (f'<section class="game"><h2>Recent wins <span class="small">{_e(count)}</span></h2>'
            f'{body}</section>')


def _badge_html(b: Badge) -> str:
    pct = round(100 * b.ratio)
    state = (f"✅ {short(b.earned_on)}" if b.earned_on else "✅ earned") if b.earned else \
        f"{b.value}{b.unit} of {b.target}{b.unit}"
    meter = "" if b.earned else f'<div class="meter"><div style="width:{pct}%"></div></div>'
    return (f'<li class="badge{"" if b.earned else " off"}" data-badge="{_e(b.name)}" data-tip="{_e(b.about)}" tabindex="0">'
            f'<span class="icon">{b.icon}</span> <b>{_e(b.name)}</b> '
            f'<span class="tag r{b.rarity}">{RARITIES[b.rarity]}</span> <span class="tag new">new</span>'
            f'<div class="small">{_e(b.about)}</div><div class="small">{state}</div>{meter}</li>')


def badges_html(g: Game) -> str:
    """The collection as one list: the showcase first, one row visible; "All badges" expands the rest (CSS)."""
    shown = showcase(g.badges)
    rest = [b for b in g.badges if b not in shown]
    rest.sort(key=lambda b: (not b.earned, b.rarity, -b.ratio))
    done = sum(b.earned for b in g.badges)
    # the toggle is in the heading row, on the right: an expanded list grows down while "Collapse ▴" stays on top
    return (f'<section class="game ach"><h2>Badges · {done} of {len(g.badges)}</h2>'
            f'<details data-fold="badges"><summary><span class="more">All badges ({done} of {len(g.badges)}) ▾</span>'
            f'<span class="less">Collapse ▴</span></summary></details>'
            f'<ul class="badges">{"".join(_badge_html(b) for b in shown + rest)}</ul></section>')


def analytics_html(g: Game) -> str:
    """"Search analytics" at the bottom of the page, collapsed: conclusions, interviews, Fit vs outcome, days to rejection — as cards."""
    todo = sum(c.tone == "warn" for c in g.insights)
    hint = f"{plural(todo, 'conclusion')} — something to fix" if todo else "conclusions and charts"
    parts = (si.insights_html(g.insights), iv.html(g.processes), si.fit_table_html(g.fit_rows),
             pc.lags_html(g.reject_lags))
    body = "".join(f"<section class='an-card'>{x}</section>" for x in parts if x)  # each section — its own card
    return ('<details class="game more analytics"><summary><b>Search analytics</b>'
            f'<span class="small">{_e(hint)}</span></summary>'
            f"{body}</details>")


def page(today: date, staged: list[tuple[mail.Application, str]]) -> str:
    """reports/progress.html — the Progress page (in the web UI — an item of the left panel)."""
    g = build(today, staged)
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>Progress — {today.isoformat()}</title>{THEME_JS}<style>{_CSS}{CSS}{pc.CSS}{si.CSS}{iv.CSS}</style></head>"
        "<body class='prog'>"
        f'<header class="topbar"><h1>Progress</h1><span class="sp"></span><span class="muted small">as of {short(today)}</span></header>'
        f'<div class="page">{stats_html(g)}{pc.year_html(g.heat, g.today)}{pc.trend_html(g.daily, g.applied_companies)}'
        f'<div class="pair">{xp_html(g)}{wins_html(g)}</div>{badges_html(g)}{analytics_html(g)}</div>'
        f"{SCRIPT}{pc.SCRIPT}</body></html>"
    )
