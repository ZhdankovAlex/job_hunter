"""Local job-hunter web UI: the run pipeline, the report archive, applications, sources.

Listens on 127.0.0.1 only: reports contain mail, applications and contacts, and they must not leave the machine.
Run: .venv\\Scripts\\python.exe -m web  (opens the browser; API docs — /docs).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from starlette.responses import Response

from jobhunter import (
    batch,
    config,
    cover_letter,
    coverage,
    cv_base,
    cv_profile,
    cvgen,
    gcal,
    industry,
    interview_prep,
    mail,
    manual_apps,
    market_check,
    progress,
    relevance,
    search_config,
    settings,
    vacancy_lookup,
)
from jobhunter.applications_report import STATUS
from jobhunter.html_report import plural
from jobhunter.http import PrivateAddress, check_public_url
from jobhunter.models import norm_name
from web import cache
from web.models import (
    Agenda,
    ApplicationEvent,
    ApplicationEventChange,
    BaseCvBuilt,
    BatchItem,
    BatchList,
    BatchRequest,
    BuiltCv,
    CalendarCreated,
    CalendarDraft,
    CalendarRequest,
    CalendarStatus,
    CompaniesConfig,
    CompaniesReport,
    CompanyConfigRow,
    CompanyIn,
    CoverRequest,
    CvCover,
    CvCoverUpdate,
    CvExperience,
    CvExperienceUpdate,
    CvOther,
    CvOtherUpdate,
    CvProjects,
    CvProjectsUpdate,
    CvRequest,
    CvResult,
    CvSkills,
    CvSkillsUpdate,
    CvStories,
    CvStoriesUpdate,
    CvSummary,
    CvSummaryUpdate,
    LinkedinCheck,
    LinkedinRequest,
    ManualEventOut,
    MarketReport,
    NewSkill,
    Profile,
    ProfileUpdate,
    Report,
    RunRequest,
    RunStarted,
    SearchSettings,
    SettingsFieldsUpdate,
    SettingsSectionUpdate,
    SkillChange,
    SkillsReport,
    SkipRequest,
    SourcesReport,
    StaffingList,
    StaffingUpdate,
    TopicsRequest,
    TopicsSuggestion,
    Upcoming,
    errors,
)
from web.runner import Runner, daily_scheduler

ROOT = config.ROOT
WEB = Path(__file__).parent
REPORTS = config.REPORTS_DIR
SOURCES_FILE = ROOT / "state" / "sources_latest.json"
FREEHIRE_FILE = ROOT / "state" / "freehire_latest.json"
RUN_LOG = ROOT / "last_run.log"
_REPORT_RX = re.compile(r"^jobs_(\d{4}-\d{2}-\d{2})\.html$")

app = FastAPI(
    title="job-hunter",
    description="Local UI for the job search script: run progress, reports, applications, sources. "
                "The script sends nothing out; the server listens on 127.0.0.1 only.",
    version="1.0",
)
templates = Jinja2Templates(directory=WEB / "templates")
_ISO_DATE_RX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def ddmm(value: str | None) -> str:
    """A date for the UI as DD.MM: "2026-12-07" -> "07.12", "2026-12-07 16:20" -> "07.12 16:20"; anything else as is."""
    if not value:
        return ""
    return _ISO_DATE_RX.sub(lambda m: f"{m.group(3)}.{m.group(2)}", str(value), count=1)


def status_pill(value: str | None) -> Markup:
    """An application status for a company ("🔴 Rejected — rejection by mail, 24.11", StatusIndex.lookup) — one pill
    for all pages: a dot in the status colour and the name, the details in grey after it. Unknown text — as is."""
    text = value or ""
    for key, (label, _cls) in STATUS.items():
        if text.startswith(label):
            name = label.split(" ", 1)[1]
            rest = text[len(label):].lstrip(" —,")
            return Markup('<span class="pill s-{}">{}</span>{}').format(
                key, name, Markup(' <span class="muted">{}</span>').format(rest) if rest else "")
    return Markup("{}").format(text)


templates.env.filters["ddmm"] = ddmm
templates.env.filters["status_pill"] = status_pill
templates.env.filters["plural"] = plural  # {{ n|plural("vacancy", "vacancies") }}


class SafeJSONResponse(JSONResponse):
    """JSON that does not fail on lone surrogates: a normal response goes as is (readable non-ASCII text),
    and if a string cannot be encoded to UTF-8 — the same data with \\uXXXX escaping."""

    def render(self, content: Any) -> bytes:
        try:
            return super().render(content)
        except UnicodeEncodeError:
            return json.dumps(content, ensure_ascii=True, separators=(",", ":")).encode("ascii")


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 like FastAPI's, but the errors echo the input: "\\ud800" in the body gave a 500 on serializing the response."""
    return SafeJSONResponse({"detail": jsonable_encoder(exc.errors())}, status_code=422)


@app.exception_handler(405)
async def method_not_allowed(request: Request, exc: Exception) -> JSONResponse:
    """405 with the full Allow. Starlette takes Allow from the first route with this path, and on /api/cv and
    /api/skills GET and POST are different routes: OPTIONS /api/cv answered "Allow: POST" though GET exists
    (found by schemathesis)."""
    from starlette.routing import Match, Route

    methods = sorted({m for r in app.routes if isinstance(r, Route) and r.methods
                      and r.matches(request.scope)[0] != Match.NONE for m in r.methods})
    return JSONResponse({"detail": "Method Not Allowed"}, status_code=405, headers={"Allow": ", ".join(methods)})


app.mount("/static", StaticFiles(directory=WEB / "static"), name="static")
REPORTS.mkdir(exist_ok=True)
(ROOT / "cv_out").mkdir(exist_ok=True)
# reports refer to CVs as ../cv_out/…, so both folders sit side by side under /files
app.mount("/files/reports", StaticFiles(directory=REPORTS), name="reports")
app.mount("/files/cv_out", StaticFiles(directory=ROOT / "cv_out"), name="cv_out")


# testserver is the Host TestClient sends (tests and schemathesis); no such name exists outside
_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _host_name(host: str) -> str:
    """'127.0.0.1:8765' -> '127.0.0.1', '[::1]:8765' -> '::1'; a malformed Host -> ''."""
    try:
        return (urlsplit("//" + host).hostname or "").lower()
    except ValueError:
        return ""


@app.middleware("http")
async def local_only(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Protects the local server from DNS rebinding and CSRF.

    A foreign Host (evil.test resolving to 127.0.0.1) — 400. A state-changing request from another site's
    page — 403: Origin differs from our Host, or Sec-Fetch-Site is not same-origin/none. Requests without
    these headers (curl, tests) pass: a browser always sends them, so this is not a browser.
    """
    host = request.headers.get("host", "")
    if _host_name(host) not in _ALLOWED_HOSTS:
        return JSONResponse({"detail": "Foreign Host: the server is for local access only"}, status_code=400)
    if request.method in _UNSAFE_METHODS:
        origin = request.headers.get("origin")
        if origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            return JSONResponse({"detail": "Cross-site request rejected"}, status_code=403)
        if request.headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}:
            return JSONResponse({"detail": "Cross-site request rejected"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def no_cache_reports(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Reports are rebuilt under the same name (applications.html after every letter).

    Without Cache-Control the browser decides how long to keep a copy, and the "Applications" iframe
    showed a stale page. no-cache means an ETag check every time: an unchanged file is a short 304.
    """
    response = await call_next(request)
    if request.url.path.startswith("/files/reports/"):
        response.headers["Cache-Control"] = "no-cache"
    return response

# The side panel — sections by the day's flow: "Today" -> "Vacancies" -> "Applications" -> "Documents";
# "Settings" — at the bottom of the panel, by the theme. A section is an expandable item, its pages are sub-items
# (the section of the open page is expanded). Page icons are visible in the collapsed panel too.
# (section key, label, icon, pages [(key, label, icon)]); an icon is the name of a line SVG icon from
# web/templates/_icons.html. Page addresses are unchanged (/reports, /cv…) — bookmarks and links from reports keep working.
Section = tuple[str, str, str, list[tuple[str, str, str]]]
NAV: list[Section] = [
    ("today", "Today", "home", [("today", "Today", "home")]),
    ("vacancies", "Vacancies", "briefcase", [("reports", "Reports", "list"), ("companies", "Companies", "building"),
                                             ("batch", "Package", "layers")]),
    ("responses", "Applications", "mail", [("applications", "Applications", "mail"), ("calendar", "Calendar", "calendar"),
                                           ("progress", "Progress", "chart")]),
    ("documents", "Documents", "folder", [("cv", "CV", "file"), ("cover", "Cover letter", "pen"),
                                          ("prep", "Interview prep", "mic"), ("market", "CV vs market", "scale"),
                                          ("profile", "Profile", "user")]),
]
SETTINGS: Section = ("settings", "Settings", "gear", [("search", "Search", "sliders"), ("sources", "Sources", "globe"),
                                                      ("pipeline", "Pipeline", "flow")])


def section_of(name: str) -> Section | None:
    """The section a page belongs to: it is expanded in the panel."""
    return next((s for s in [*NAV, SETTINGS] if any(key == name for key, _, _ in s[3])), None)


# --- starting a run ---------------------------------------------------------------------------

# after the queue — warm_caches: a new report, recompute "Market" and "Skills" before anyone opens them
runner = Runner(ROOT, RUN_LOG, on_finish=lambda: warm_caches())

SCHEDULER_FILE = ROOT / "state" / "scheduler.json"  # date of the last scheduled run

if os.environ.get("JOBHUNTER_DAILY_AT"):
    threading.Thread(target=daily_scheduler, args=(runner, os.environ["JOBHUNTER_DAILY_AT"], SCHEDULER_FILE),
                     daemon=True).start()


# --- data for the pages ------------------------------------------------------------------------

def run_state(data: dict[str, Any], queue: list[str]) -> dict[str, Any]:
    """The status and the overall % of a run for the bar, the badge and the tab — one number for all of them.

    Between the queue scripts (mail -> main.py) progress.json holds the first one's done: that is not the end of the
    run but the start of the next (status running, stage "", next_script). percent is by time if there is an ETA from
    past runs, otherwise the share of closed stages; done — 100."""
    nxt = queue[-1].split()[0] if queue else ""
    if data["status"] == progress.DONE and nxt and nxt != f"{data['script']}.py":
        data |= {"status": progress.RUNNING, "stage": "", "next_script": nxt, "eta_total": None, "percent": 0}
        return data
    stages = data["stages"]
    closed = sum(s["status"] in (progress.DONE, progress.SKIPPED) for s in stages)
    pct = 100 * closed / len(stages) if stages else 0
    if data["status"] == progress.RUNNING and data.get("eta_total") is not None:
        pct = 100 * data["elapsed"] / max(data["elapsed"] + data["eta_total"], 1)
    data["percent"] = 100 if data["status"] == progress.DONE else round(pct)
    return data


def progress_payload() -> dict[str, Any] | None:
    """progress.json + whether the process is alive + ETA of the whole run + the script queue + the overall status and %."""
    data = progress.read()
    if data is None:
        return None
    if data["status"] == progress.RUNNING and not progress.is_alive(data):
        data["status"] = "interrupted"
    data["eta_total"] = progress.eta_total(data)
    data["queue"] = list(runner.queue)
    data["busy"] = runner.busy()
    return run_state(data, data["queue"])


def report_list() -> list[dict[str, Any]]:
    """Reports by date, newest first: date, file, size, whether there is a Markdown version."""
    rows: list[dict[str, Any]] = []
    for path in REPORTS.glob("jobs_*.html"):
        m = _REPORT_RX.match(path.name)
        if m:
            stat = path.stat()
            rows.append({"date": m.group(1), "file": path.name, "size_kb": stat.st_size // 1024,
                         "built": datetime.fromtimestamp(stat.st_mtime).strftime("%H:%M"),
                         "md": (REPORTS / path.name.replace(".html", ".md")).exists()})
    return sorted(rows, key=lambda r: r["date"], reverse=True)


def sources_payload() -> dict[str, Any]:
    """Sources of the last run + Telegram channels + freehire queries from the settings."""
    try:
        sources = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        sources = {}
    built = datetime.fromtimestamp(SOURCES_FILE.stat().st_mtime) if SOURCES_FILE.exists() else None
    gaps = coverage.gaps(sources)
    why = {g["name"]: g for g in gaps["rows"]}  # why a source gave no vacancies to the report
    rows = [{"name": k, **v, **{f: why.get(k, {}).get(f, "") for f in ("reason", "detail", "checked")}}
            for k, v in sources.items()]
    rows.sort(key=lambda r: (-r["jobs"], r["name"].lower()))
    kinds: dict[str, dict[str, Any]] = {}
    for r in rows:
        k = kinds.setdefault(r["kind"], {"sources": 0, "jobs": 0, "empty": 0, "errors": 0})
        k["sources"] += 1
        k["jobs"] += r["jobs"]
        k["empty"] += r["jobs"] == 0 and not r.get("error")
        k["errors"] += bool(r.get("error"))
    return {
        "built": built.strftime("%d.%m %H:%M") if built else "",
        "rows": rows, "kinds": kinds,
        "telegram": list(settings.get().telegram.channels) if settings.get().telegram.enabled else [],
        "freehire": freehire_queries(settings.get().freehire.model_dump()),
        "gaps": gaps,
    }


def freehire_queries(settings: dict[str, Any]) -> list[dict[str, Any]]:
    """freehire queries: from state/freehire_latest.json, and before the first run — from settings.toml without results."""
    try:
        queries: list[dict[str, Any]] = json.loads(FREEHIRE_FILE.read_text(encoding="utf-8"))
        return queries
    except (OSError, ValueError):
        skip = ("name", "title")
        return [{"name": q["name"], "title": q.get("title", q["name"]), "total": None, "fetched": None,
                 "params": {k: v for k, v in q.items() if k not in skip}, "skipped": False}
                for q in settings.get("queries", [])]


def recent_cvs(limit: int = 40) -> list[dict[str, Any]]:
    """Built CVs (PDFs in cv_out/), newest first."""
    rows: list[dict[str, Any]] = []
    for pdf in (ROOT / "cv_out").rglob("*.pdf"):
        stat = pdf.stat()
        rel = pdf.relative_to(ROOT).as_posix()
        md = pdf.with_suffix(".md")
        # the first line of the .md: "<!-- vacancy: Company — Role — https://…" (cvgen.build_markdown)
        head = md.read_text(encoding="utf-8")[:600] if md.exists() else ""
        m = re.search(r"<!-- vacancy: (.+?) — (.+?)(?: — (https?://\S+))?\s*$", head, re.M)
        rows.append({"name": f"{m.group(1)} — {m.group(2)}" if m else pdf.stem.replace("_", " "),
                     "vacancy": (m.group(3) or "") if m else "", "pdf": f"/files/{rel}",
                     "md": f"/files/{md.relative_to(ROOT).as_posix()}" if md.exists() else "",
                     "one_page": pdf.stem.endswith("_1p"), "mtime": stat.st_mtime,
                     "built": datetime.fromtimestamp(stat.st_mtime).strftime("%d.%m %H:%M")})
    return sorted(rows, key=lambda r: -r["mtime"])[:limit]


def _static_version() -> str:
    """A ?v= mark for CSS / JS: the time of the last edit in web/static — the browser does not keep old styles cached."""
    return str(int(max((f.stat().st_mtime for f in (WEB / "static").rglob("*.*")), default=0)))


def nav_counts() -> dict[str, int]:
    """Counters by the menu items: "Applications" — companies with stages going or an offer. From the letter cache
    and applications_manual.toml; recomputed in the background when they change, the page does not wait."""
    from jobhunter import applications_report as ar
    key = [cache.mtime(config.MAIL_CACHE_FILE), cache.mtime(config.MANUAL_APPLICATIONS_FILE)]

    def compute() -> dict[str, int]:
        try:
            items = ar.StatusIndex().items
        except Exception:  # a broken letter cache — the menu without a counter
            return {}
        return {"applications": len({k for k, _, status, _ in items if status in (ar.ACTIVE, ar.OFFER)}),
                "apps_total": len(items)}  # the "Applications · N companies" header
    counts: dict[str, int] = cache.cached("nav_counts", key, compute, stale_ok=True)
    return counts


def page(request: Request, name: str, **context: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, f"{name}.html",
                                      {"nav": NAV, "settings_nav": SETTINGS, "section": section_of(name),
                                       "nav_counts": nav_counts(), "active": name, "v": _static_version(), **context})


# --- pages -------------------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
def index() -> RedirectResponse:
    return RedirectResponse("/today")


@app.get("/today", response_class=HTMLResponse, include_in_schema=False)
def today_page(request: Request) -> HTMLResponse:
    """The start page: the next step, the week / streak / rank, strong vacancies of the latest report, calls and who is
    due a reply; a run — by the header button and the progress bar while it goes (details — on "Pipeline")."""
    reports = report_list()
    return page(request, "today", report=reports[0] if reports else None, now=date.today(), **today_summary())


def today_summary() -> dict[str, Any]:
    """Gamification and strong vacancies for "Today" — from the letter cache, applications and the latest report (~1 s),
    recomputed when they change and once a day."""
    files = sorted(config.JOBS_ARCHIVE_DIR.glob("????-??-??.json")) if config.JOBS_ARCHIVE_DIR.exists() else []
    from jobhunter import gamification
    key = [date.today().isoformat(), cache.mtime(config.MAIL_CACHE_FILE), cache.mtime(config.MANUAL_APPLICATIONS_FILE),
           files[-1].name if files else "", cache.mtime(files[-1]) if files else 0,
           cache.mtime(cvgen.OUT_DIR), cache.mtime(Path(gamification.__file__))]  # the step rules changed — recompute

    def compute() -> dict[str, Any]:
        from jobhunter import applications_report as ar, applied, gamification as gm
        apps, _ = mail.summarize(mail.cached_messages())
        today = date.today()
        index = applied.load_applications()
        staged = [(a, ar.funnel_stage(a, index.company_statuses(a.company) if index else "")) for a in apps]
        g = gm.build(today, staged, jobs_dir=config.JOBS_ARCHIVE_DIR)
        leads = gm.report_leads(apps, config.JOBS_ARCHIVE_DIR)
        step = g.step
        return {
            "step": {"kind": step.kind, "title": step.title, "detail": step.detail,
                     "link": step.link.removeprefix(gm.WEB_URL), "link_text": step.link_text},
            "week": {"n": g.week_n, "goal": g.goal}, "streak": {"now": g.streak, "best": g.best_streak},
            "rank": {"name": g.rank, "next": g.next_rank, "need": g.need_xp, "progress": g.progress},
            "reply_due": [d._asdict() for d in gm.reply_due(apps, today)], "lead_fit": gm.LEAD_FIT,
            "leads": leads and {"day": leads.day, "total": leads.total, "strong": leads.strong, "jobs": leads.jobs[:6],
                                "more": len(leads.jobs)},
        }
    data: dict[str, Any] = cache.cached("today", key, compute)
    return data


@app.get("/pipeline", response_class=HTMLResponse, include_in_schema=False)
def pipeline_page(request: Request) -> HTMLResponse:
    return page(request, "pipeline", started=str((progress.read() or {}).get("started") or ""))


@app.get("/reports", response_class=HTMLResponse, include_in_schema=False)
def reports_page(request: Request, file: str = "", mode: str = "") -> HTMLResponse:
    """mode — the "Show" mode in the report (new, top…): "Review new" on "Today" opens "New" at once."""
    reports = report_list()
    if file and not any(r["file"] == file for r in reports):
        raise HTTPException(404, "No such report")
    current = file or (reports[0]["file"] if reports else "")
    return page(request, "reports", reports=reports, current=current,
                mode=mode if mode.isascii() and mode.isalpha() and len(mode) <= 12 else "")


@app.get("/applications", response_class=HTMLResponse, include_in_schema=False)
def applications_page(request: Request, company: str = "", title: str = "", url: str = "", kind: str = "") -> HTMLResponse:
    exists = (REPORTS / "applications.html").exists()
    prefill = {"company": company, "title": title, "url": url, "kind": kind or ("applied" if url else "")}
    from jobhunter import applications_report as ar
    return page(request, "applications", exists=exists, prefill=prefill, kinds=manual_apps.KINDS,
                companies=application_companies(), timeout=ar.timeout_days())


@app.get("/calendar", response_class=HTMLResponse, include_in_schema=False)
def calendar_page(request: Request) -> HTMLResponse:
    """A copy of the main Google Calendar: week / month / list; the data — /api/calendar/agenda."""
    return page(request, "calendar")


@app.get("/progress", response_class=HTMLResponse, include_in_schema=False)
def progress_page(request: Request) -> HTMLResponse:
    """Rank, badges and activity — reports/progress.html, built together with the Applications page."""
    return page(request, "progress", exists=(REPORTS / "progress.html").exists())


@app.get("/cv", response_class=HTMLResponse, include_in_schema=False)
def cv_page(request: Request) -> HTMLResponse:
    return page(request, "cv", cvs=recent_cvs(), bases=base_cvs())


def base_cvs() -> list[dict[str, Any]]:
    """PDFs from [cv].files: the label, the variant (cvgen.base_variant; "" — not a base one), when it was built."""
    cv = settings.get().cv
    rows = []
    for i, raw in enumerate(cv.files):
        path = Path(raw) if Path(raw).is_absolute() else ROOT / raw
        label = cv.names[i] if i < len(cv.names) else path.stem
        built = datetime.fromtimestamp(path.stat().st_mtime).strftime("%d.%m %H:%M") if path.exists() else ""
        rows.append({"label": label, "file": raw, "variant": cvgen.base_variant(raw, label) or "", "built": built,
                     "path": path})
    return rows


@app.get("/cover", response_class=HTMLResponse, include_in_schema=False)
def cover_page(request: Request) -> HTMLResponse:
    return page(request, "cover", tpl=cv_base.read_cover(), labels=cv_base.COVER_LABELS)


def market_report(day: str = "", cv: str = "") -> dict[str, Any]:
    """market_check.analyze + conclusions; recomputed (~10 s) only if the day's vacancies or the CV changed.

    cv — which PDF to compare with (a value from market_check.cv_choices); empty — with all of [cv].files.
    """
    files = sorted(config.JOBS_ARCHIVE_DIR.glob("*.json"))
    path = next((f for f in files if f.stem == day), files[-1] if files else None)
    cv_files = [config.CV_BASE_FILE, *(market_check.cv_path(p) for p in market_check.cv_settings(cv)["files"])]
    # the first item is the report-shape version: after it changes, the earlier value from state/web_cache.json does not fit
    key = [2, path and path.name, path and path.stat().st_mtime, cv, *(cache.mtime(f) for f in cv_files)]

    def compute() -> dict[str, Any]:
        report: dict[str, Any] = market_check.analyze(path.stem if path else "", cv)
        report["advice"] = market_check.advice_items(report)
        return report

    # a report for another day or another CV is opened less often — it replaces the previous such one; the main has "market"
    main = path == (files[-1] if files else None) and not cv
    report: dict[str, Any] = cache.cached("market" if main else "market:other", key, compute)
    return {**report, "cvs": market_check.cv_choices()}  # cv_out/ grows — the list is not cached


def companies_report() -> dict[str, Any]:
    """Companies by industry (industry.companies_overview) over all archive days; vacancies without repeats.

    Recomputed only when the archive files, companies.txt, applications (the mail cache,
    applications_manual.toml) or the industry rules change; board links from ats_mapping.json — on every request.
    The recompute runs in the background (cache.cached(stale_ok=True)); until it ends the page shows the previous summary.
    """
    files = sorted(config.JOBS_ARCHIVE_DIR.glob("*.json"))
    # a run rewrites ats_mapping.json all the time — board links are added per request, not cached
    deps = [config.COMPANIES_FILE, config.SETTINGS_FILE, config.MAIL_CACHE_FILE, config.MANUAL_APPLICATIONS_FILE,
            Path(industry.__file__)]
    key = [[f.name, f.stat().st_mtime] for f in files] + [cache.mtime(f) for f in deps]

    def compute() -> dict[str, Any]:
        from jobhunter.applications_report import StatusIndex

        unique: dict[str, dict[str, Any]] = {}
        for f in files:
            for job in json.loads(f.read_text(encoding="utf-8")):
                job["day"] = f.stem
                unique[job.get("url") or f"{job.get('company')}|{job.get('title')}"] = job
        for job in unique.values():
            job["industries"] = job.get("industries") or industry.classify(
                job.get("company", ""), job.get("title", ""), job.get("text", ""))
        try:
            index: StatusIndex | None = StatusIndex()
        except Exception:  # a broken mail cache — the summary is useful without statuses too
            index = None

        def status(name: str) -> str:
            return index.lookup(name) if index else ""
        companies = industry.companies_overview(unique.values(), status, {})
        counts = {ind: 0 for ind in [*industry.INDUSTRIES, "other"]}
        for c in companies:
            for ind in c["industries"]:
                counts[ind] += 1
        return {"companies": companies, "counts": counts, "labels": industry.LABELS, "vacancies": len(unique),
                "market": industry.market_by_industry(unique.values())}

    # a run rewrites the mail cache and the archive, and a cold recompute takes long: serve the previous summary meanwhile
    data: dict[str, Any] = cache.cached("companies_by_industry", key, compute, stale_ok=True)
    try:
        mapping = json.loads(config.MAPPING_FILE.read_text(encoding="utf-8")) if config.MAPPING_FILE.exists() else {}
    except ValueError:  # a run is writing the file right now
        mapping = {}
    boards = industry.board_links(mapping)
    for c in data["companies"]:
        c["board"] = boards.get(norm_name(c["name"]), "")
    return data


def application_companies() -> list[str]:
    """Company hints in the Applications form (parsing all letters takes ~1 s) — until letters or applications change."""
    key = [cache.mtime(config.MANUAL_APPLICATIONS_FILE), cache.mtime(config.MAIL_CACHE_FILE)]
    companies: list[str] = cache.cached("companies", key, manual_apps.companies)
    return companies


def warm_caches() -> None:
    """Computes "Market", "Skills" and the Applications hints in advance — in the background at server start and after a run."""
    for fn in (application_companies, today_summary, market_report, companies_report, skills_payload):
        try:
            fn()
        except Exception as e:  # warming up is not essential: the page computes it itself and shows the error
            print(f"cache warm-up {fn.__name__}: {e}", file=sys.stderr)


@app.get("/market", response_class=HTMLResponse, include_in_schema=False)
def market_page(request: Request, day: str = "", cv: str = "") -> HTMLResponse:
    return page(request, "market", r=market_report(day, cv))


@app.post("/api/market/linkedin", response_model=LinkedinCheck, responses=errors(400, 409, 422),
          summary="LinkedIn profile vs the market",
          description="The same check as for the CV, over the headline and About text pasted by the user (LinkedIn is "
                      "not read): frequent market technologies in the text, role titles in the headline (the first "
                      "line). Saves nothing. 409 — no vacancies for the day.")
def api_market_linkedin(body: LinkedinRequest) -> dict[str, Any]:
    report = market_report(body.day)
    if not report.get("relevant"):
        raise HTTPException(409, "No matching vacancies: at least one run is needed")
    return market_check.linkedin_check(report, body.text)


@app.get("/api/market", response_model=MarketReport, summary="CV vs market",
         description="A local ATS checker: over the fitting vacancies of a report (state/jobs/<date>.json) — which "
                     "technologies are required and where they are in the CV (pdf / base only / nowhere), what the "
                     "vacancies are called and whether the CV headline matches, experience bullet hygiene and conclusions.")
def api_market(day: str = "", cv: str = Query("", description="Which PDF to compare with: a value from cvs; "
                                               "empty or not from the list — with all of [cv].files")) -> dict[str, Any]:
    return market_report(day, cv)


@app.get("/companies", response_class=HTMLResponse, include_in_schema=False)
def companies_page(request: Request, industry: str = "", empty: bool = True) -> HTMLResponse:
    data = companies_report()
    rows = [c for c in data["companies"] if (not industry or industry in c["industries"]) and (c["vacancies"] or empty)]
    return page(request, "companies", d=data, rows=rows, industry=industry, empty=empty,
                refreshing=cache.refreshing("companies_by_industry"))


@app.get("/api/companies", response_model=CompaniesReport, summary="Companies by industry",
         description="Companies from the vacancy archive and the industry lists: industries, vacancies over all days, "
                     "the last day, application status, board link; companies without vacancies — to search by hand; "
                     "and the market by industry (vacancies, remote share, median salary, top technologies).")
def api_companies() -> dict[str, Any]:
    return companies_report()


@app.get("/sources", response_class=HTMLResponse, include_in_schema=False)
def sources_page(request: Request) -> HTMLResponse:
    return page(request, "sources", **sources_payload())


# --- API ---------------------------------------------------------------------------------------
# Without response_model, FastAPI turns the return annotation into the response model. Endpoints without a model
# of their own set response_model=None: the annotation is for mypy only, the response is not validated, the schema stays.

@app.get("/api/progress", response_model=None, summary="Run state",
         description="Contents of state/progress.json: stages, current source, counters, event feed, "
                     "errors; plus eta_total (seconds to the end based on past runs), busy, percent (the overall % of the run — "
                     "one for the bar, the badge and the tab) and next_script (the next queue script is starting). "
                     "If there were no runs yet — null.")
def api_progress() -> dict[str, Any] | None:
    # no response_model: progress.json is written by another process (the run), its fields change together with
    # the stages — a strict schema would give false failures (in schemathesis, and a 500 instead of data)
    return progress_payload()


@app.get("/api/progress/stream", summary="Run state stream (SSE)",
         description="Server-Sent Events: every change of progress.json is sent as a `progress` event "
                     "(at most once a second). The pipeline page listens to this stream.")
async def api_progress_stream(request: Request) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        last = None
        while not await request.is_disconnected():
            data = progress_payload()
            text = json.dumps(data, ensure_ascii=False)
            if text != last:
                last = text
                yield f"event: progress\ndata: {text}\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.post("/api/runs", responses=errors(400, 409, 422), response_model=RunStarted, status_code=202, summary="Start a run",
          description="Starts the scripts in the background (output goes to last_run.log). 409 if a run is already going on, "
                      "including one started from a terminal or the Task Scheduler.")
def api_run(body: RunRequest) -> RunStarted:
    return RunStarted(scripts=runner.start(body.kind, body.skip))


@app.post("/api/runs/current/skip", response_model=None, responses=errors(400, 409), status_code=202, summary="Skip a stage of the running run",
          description="Asks the run to stop the current stage: its loop checks the request between steps "
                      "(usually within a second or two), what was collected so far goes on. 409 — no run, "
                      "the stage is no longer running or cannot be skipped.")
def api_skip(body: SkipRequest) -> dict[str, str]:
    data = progress.read()
    if not data or not progress.is_alive(data):
        raise HTTPException(409, "No run is going on")
    stage = next((s for s in data["stages"] if s["key"] == body.stage), None)
    if not stage or stage["status"] != progress.RUNNING:
        raise HTTPException(409, "This stage is not running now")
    if not stage.get("skippable"):
        raise HTTPException(409, "This stage cannot be skipped on the fly")
    progress.request_skip(body.stage, data["pid"])
    return {"stage": body.stage}


@app.post("/api/runs/current/stop", response_model=None, responses=errors(409), status_code=202, summary="Stop the whole run",
          description="Ends the running script and does not start the next ones in the queue (the \"everything\" run: mail, then "
                      "vacancies). What this run collected is lost — the reports stay from the previous one. 409 — no run.")
def api_stop() -> dict[str, int]:
    return {"pid": runner.stop()}


@app.get("/api/reports", response_model=list[Report], summary="Report list",
         description="Reports reports/jobs_YYYY-MM-DD.html, newest first. Open: /files/reports/<file>.")
def api_reports() -> list[dict[str, Any]]:
    return report_list()


@app.get("/api/sources", response_model=SourcesReport, summary="Sources of the last run",
         description="For every source: kind (ats / aggregator / site / career_page), how many vacancies "
                     "it gave, error; for ATS — platform and slug. Plus Telegram channels, freehire queries "
                     "and `gaps` — companies without vacancies in the report, with the reason (board not found, empty, none matching…).")
def api_sources() -> dict[str, Any]:
    return sources_payload()


# --- a CV for a vacancy -------------------------------------------------------------------------


def resolve_job(body: CvRequest) -> dict[str, Any]:
    """The vacancy from the request: pasted text, otherwise by link — from the reports, otherwise from the page."""
    if body.text.strip():
        return {"url": body.url, "company": body.company, "title": body.title, "text": body.text, "found_in": "text"}
    if not body.url.strip():
        raise HTTPException(422, "A link to the vacancy or its text is required")
    try:
        parts = urlsplit(body.url.strip())
        ok = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:  # 'http://[bad' — urlsplit raises by itself
        ok = False
    if not ok:
        raise HTTPException(422, "The vacancy link must start with http:// or https://")
    job = vacancy_lookup.archived(body.url, body.date)
    if job is None:
        try:  # a page from this computer or the LAN is not read (Http checks redirects)
            check_public_url(body.url.strip())
        except PrivateAddress:
            raise HTTPException(422, "The link points to this computer or the local network — such links are not read")
        try:
            job = vacancy_lookup.fetch(body.url)
        except vacancy_lookup.VacancyNotFound as e:
            raise HTTPException(404, f"Vacancy not found: {e}")
    return job


@app.post("/api/cv", responses=errors(400, 404, 422), response_model=CvResult, summary="Build a CV for a vacancy",
          description="Picks achievements, experience bullets and skills from cv/base.toml for the vacancy text "
                      "(technologies, topics, text similarity) and builds a PDF in cv_out/<date>/. "
                      "Invents nothing — only selects and reorders. 404 — the vacancy was not found.")
def api_cv(body: CvRequest) -> CvResult:
    job = resolve_job(body)
    company = body.company or job.get("company") or "Company"
    title = body.title or job.get("title") or "Vacancy"
    result = cvgen.build_cv(company, title, job["text"], job.get("url", ""), one_page=body.one_page)
    return CvResult(
        company=company, title=title, source=job.get("found_in", ""),
        pdf=f"/files/{result['pdf']}", md=f"/files/{result['md']}", pages=result["pages"],
        one_page=body.one_page, fit=result["fit"], missing=result["missing"], techs=result["techs"],
        topics=result["topics"], picks=result["picks"],
    )


@app.post("/api/cv/rebuild-base", response_model=list[BaseCvBuilt], responses=errors(409),
          summary="Rebuild the base CVs",
          description="Backend and Backend + AI from the current cv/base.toml -> PDFs in cv_out/ and in place of the "
                      "[cv].files files (the variant — by file name or label; other PDFs are not touched). "
                      "\"CV vs market\" compares with them. 409 — nothing to rebuild or a PDF was not built.")
def api_cv_rebuild_base() -> list[dict[str, Any]]:
    try:
        built = cvgen.rebuild_base_cvs()
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:  # PDF open, no Chrome, Chrome crashed
        raise HTTPException(409, f"PDF not built: {e}")
    if not built:
        raise HTTPException(409, "[cv].files has no base CVs (Backend / Backend + AI) — nothing to rebuild")
    return [{**b, "pdf": f"/files/{b['pdf']}"} for b in built]


@app.post("/api/cover", response_model=None, responses=errors(400, 404, 422), summary="Cover letter for a vacancy",
          description="From cv/base.toml ([summary] — achievements, [cover] — template and soft skills) for the vacancy text; "
                      "invents nothing. Saved to cv_out/<date>/<Company>_<Title>/…_cover_<style>.txt. "
                      "The vacancy is given as for /api/cv (link or text).")
def api_cover(body: CoverRequest) -> dict[str, Any]:
    job = resolve_job(body)
    result = cover_letter.build(body.company or job.get("company") or "Company",
                                body.title or job.get("title") or "Vacancy", job["text"], body.style)
    path = cover_letter.save(result)
    return {**result, "source": job.get("found_in", ""), "file": f"/files/{path.relative_to(ROOT).as_posix()}"}


@app.get("/api/cv", response_model=list[BuiltCv], summary="Built CVs", description="PDFs from cv_out/, newest first (up to 40).")
def api_cv_list() -> list[dict[str, Any]]:
    return recent_cvs()


# --- profile skills (relevance score) ---------------------------------------------------------

def skills_payload() -> dict[str, Any]:
    """Skills with edits + in how many fitting vacancies of the last report each one appears."""
    import re as _re

    rows = relevance.skill_table()
    files = sorted(config.JOBS_ARCHIVE_DIR.glob("*.json"))
    texts: list[str] | None = None

    def load_texts() -> list[str]:
        nonlocal texts
        if texts is None:
            jobs = json.loads(files[-1].read_text(encoding="utf-8")) if files else []
            texts = [f"{j['title']}\n{j.get('text', '')}" for j in jobs
                     if market_check.RELEVANT_TITLE_RX.search(j["title"])]
        return texts

    def count(pattern: str) -> int | None:
        try:
            rx = _re.compile(pattern, _re.I)
        except _re.error:
            return None
        return sum(bool(rx.search(t)) for t in load_texts())

    # vacancy counts per pattern are cached for the last report: changing a weight or turning a skill off
    # does not change the pattern and does not trigger a recount; a new skill is counted alone (~0.2 s), the rest come from the cache
    key = [files[-1].name if files else "", cache.mtime(files[-1]) if files else 0]
    counts = dict(cache.cached("skills", key, lambda: {"relevant": len(load_texts()), "matches": {}}))
    matches = dict(counts["matches"])
    missing = [r["pattern"] for r in rows if r["pattern"] not in matches]
    if missing:
        matches.update({p: count(p) for p in missing})
        counts = {**counts, "matches": matches}
        cache.put("skills", key, counts)
    relevant = counts["relevant"]
    for row in rows:
        n = matches.get(row["pattern"])
        row["matches"] = n or 0
        if n is None:
            row["invalid"] = True
        row["share"] = round(100 * row["matches"] / relevant) if relevant else 0
    return {"skills": rows, "relevant": relevant, "day": files[-1].stem if files else ""}


@app.get("/search", response_class=HTMLResponse, include_in_schema=False)
def search_page(request: Request) -> HTMLResponse:
    """"Search settings": what affects vacancy selection — in tabs: skill weights, companies and agencies,
    filters and sources from settings.toml."""
    try:
        conf: dict[str, Any] = search_config.read_settings()
    except settings.SettingsError as e:  # a broken settings.toml — the other tabs work
        conf = {"error": str(e), "fields": [], "sections": [], "file": config.SETTINGS_FILE.name}
    return page(request, "search", **skills_payload(), companies=search_config.read_companies(),
                staffing=search_config.read_staffing(), conf=conf)


@app.get("/skills", include_in_schema=False)
def skills_page() -> RedirectResponse:
    """The old address of the skills page — now a tab of "Search settings"."""
    return RedirectResponse("/search#skills", status_code=301)


@app.get("/api/skills", response_model=SkillsReport, summary="Profile skills",
         description="Skills from profile.toml with edits from profile_overrides.json and the share of fitting vacancies "
                     "of the last report where the skill appears.")
def api_skills() -> dict[str, Any]:
    return skills_payload()


@app.put("/api/skills/{name}", response_model=None, responses=errors(400, 404), summary="Change a skill",
         description="Weight and / or turning off. Written to profile_overrides.json (profile.toml does not change); "
                     "vacancy scores are recomputed on the next run.")
def api_skill_change(name: str, body: SkillChange) -> dict[str, Any]:
    if not any(r["name"] == name for r in relevance.skill_table()):
        raise HTTPException(404, "No such skill")
    over = relevance.read_overrides()
    change = over["skills"].setdefault(name, {})
    if body.weight is not None:
        change["weight"] = body.weight
    if body.disabled is not None:
        change["disabled"] = body.disabled
    relevance.write_overrides(over)
    return next(r for r in relevance.skill_table() if r["name"] == name)


@app.post("/api/skills", response_model=None, responses=errors(400, 409, 422), status_code=201, summary="Add your own skill",
          description="A new skill with a regular expression and a weight (in profile_overrides.json). 422 — an invalid "
                      "regex, 409 — the name already exists.")
def api_skill_add(body: NewSkill) -> NewSkill:
    import re as _re
    try:
        _re.compile(body.pattern, _re.I)
    except _re.error as e:
        raise HTTPException(422, f"Invalid regular expression: {e}")
    if any(r["name"].lower() == body.name.lower() for r in relevance.skill_table()):
        raise HTTPException(409, "A skill with this name already exists")
    over = relevance.read_overrides()
    over["added"].append(body.model_dump())
    relevance.write_overrides(over)
    return body


@app.delete("/api/skills/{name}", response_model=None, summary="Reset an edit or delete your own skill",
            description="Your own skill is deleted; a skill from profile.toml gets its weight and on/off state reset.")
def api_skill_reset(name: str) -> dict[str, str]:
    over = relevance.read_overrides()
    over["skills"].pop(name, None)
    over["added"] = [a for a in over["added"] if a["name"] != name]
    relevance.write_overrides(over)
    return {"name": name}


# --- search settings: companies, agencies, settings.toml ----------------------------------------

@app.get("/api/search/companies", response_model=CompaniesConfig, summary="Companies for the search",
         description="companies.txt (duplicates merged) with the \"agency\" flag from staffing_blacklist.txt.")
def api_search_companies() -> dict[str, Any]:
    return search_config.read_companies()


def _company_saved(body: CompanyIn, old: str = "") -> dict[str, Any]:
    try:
        return search_config.save_company(body.model_dump(), old)
    except KeyError:
        raise HTTPException(404, "No such company in companies.txt")
    except FileExistsError:
        raise HTTPException(409, "A company with this name already exists")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/search/companies", response_model=CompanyConfigRow, responses=errors(400, 409, 422), status_code=201,
          summary="Add a company", description="Appends a line to the end of companies.txt; staffing — "
                                               "also to staffing_blacklist.txt. 409 — the name already exists.")
def api_search_company_add(body: CompanyIn) -> dict[str, Any]:
    return _company_saved(body)


@app.put("/api/search/companies/{name}", response_model=CompanyConfigRow, responses=errors(400, 404, 409, 422),
         summary="Change a company", description="The companies.txt line is changed in place (duplicates merge into it), "
                                                 "comments stay; staffing sets or clears the \"agency\" mark.")
def api_search_company_change(name: str, body: CompanyIn) -> dict[str, Any]:
    return _company_saved(body, name)


@app.delete("/api/search/companies/{name}", response_model=None, responses=errors(404), status_code=204,
            summary="Delete a company", description="Removes the company's lines from companies.txt.")
def api_search_company_delete(name: str) -> Response:
    try:
        search_config.delete_company(name)
    except KeyError:
        raise HTTPException(404, "No such company in companies.txt")
    return Response(status_code=204)


@app.get("/api/search/staffing", response_model=StaffingList, summary="Staffing agency blacklist",
         description="The whole staffing_blacklist.txt: names, \"re:\" patterns, comments.")
def api_search_staffing() -> dict[str, Any]:
    return search_config.read_staffing()


@app.put("/api/search/staffing", response_model=StaffingList, responses=errors(400, 422), summary="Save the agencies",
         description="Writes the whole staffing_blacklist.txt; a bad \"re:\" pattern — 422, the file is untouched.")
def api_search_staffing_save(body: StaffingUpdate) -> dict[str, Any]:
    try:
        return search_config.save_staffing(body.text)
    except ValueError as e:
        raise HTTPException(422, str(e))


def _settings_or_400() -> dict[str, Any]:
    try:
        return search_config.read_settings()
    except settings.SettingsError as e:
        raise HTTPException(400, str(e))


@app.get("/api/search/settings", response_model=SearchSettings, responses=errors(400),
         summary="Filters and sources", description="Simple settings.toml keys with values (with defaults) and "
                                                    "the source sections as TOML fragments. 400 — the file cannot be read.")
def api_search_settings() -> dict[str, Any]:
    return _settings_or_400()


@app.put("/api/search/settings", response_model=SearchSettings, responses=errors(400, 422),
         summary="Save the filters", description="Changes simple keys (tomlkit: comments and order stay); "
                                                 "the whole file is checked by the settings model — error 422, the file is untouched.")
def api_search_settings_save(body: SettingsFieldsUpdate) -> dict[str, Any]:
    _settings_or_400()
    try:
        return search_config.save_fields(body.values)
    except KeyError as e:
        raise HTTPException(422, f"These keys cannot be edited this way: {e.args[0]}")
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.put("/api/search/settings/{section}", response_model=SearchSettings, responses=errors(400, 404, 422),
         summary="Save a settings section", description="Replaces a section with a TOML fragment; empty — the section is removed. "
                                                        "The whole file is checked by the settings model — error 422, the file is untouched.")
def api_search_section_save(section: str, body: SettingsSectionUpdate) -> dict[str, Any]:
    _settings_or_400()
    try:
        return search_config.save_section(section, body.toml)
    except KeyError:
        raise HTTPException(404, "No such section")
    except ValueError as e:
        raise HTTPException(422, str(e))


# --- batch applications ------------------------------------------------------------------------


def _batch_links(item: dict[str, Any]) -> dict[str, Any]:
    """The package file paths -> /files/… links for the UI."""
    return {**item, **{k: f"/files/{item[k]}" if item[k] else "" for k in ("cv", "md", "cover")}}


def batch_payload(day: str = "") -> dict[str, Any]:
    day, items = batch.candidates(day)
    return {"day": day, "days": batch.report_days(), "fit_min": settings.get().cv.auto_fit_min,
            "items": [_batch_links(i) for i in items]}


@app.get("/batch", response_class=HTMLResponse, include_in_schema=False)
def batch_page(request: Request, day: str = "") -> HTMLResponse:
    """"Package": CVs and letters at once for the fitting vacancies of a report, the "sent" mark."""
    return page(request, "batch", industry_labels=industry.LABELS,
                **batch_payload(day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else ""))


@app.get("/api/batch", response_model=BatchList, summary="The application package",
         description="Vacancies of a report (state/jobs/<date>.json) with Fit >= [cv] auto_fit_min, a Python / backend role, "
                     "not \"office only\" and not from the ban list, by Fit; each has its industries. "
                     "What is built and sent — from state/batch/.")
def api_batch(day: str = Query("", pattern=r"^(\d{4}-\d{2}-\d{2})?$")) -> dict[str, Any]:
    return batch_payload(day)


@app.post("/api/batch/build", response_model=BatchItem, responses=errors(400, 404, 422),
          summary="Build a CV and a letter for a package vacancy",
          description="A CV PDF and a short letter from cv/base.toml (nothing is invented) in cv_out/batch/<date>/. "
                      "404 — the vacancy is not in the package.")
def api_batch_build(body: BatchRequest) -> dict[str, Any]:
    try:
        return _batch_links(batch.build_item(body.url, body.day))
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.post("/api/batch/sent", response_model=BatchItem, responses=errors(400, 404, 422), summary="Mark an application as sent",
          description="An applied event in applications_manual.toml (not written twice) and a rebuild of the "
                      "applications page. The application itself is not sent — the user does that. "
                      "404 — the vacancy is not in the package.")
def api_batch_sent(body: BatchRequest) -> dict[str, Any]:
    import applications
    try:
        item = batch.mark_sent(body.url, body.day)
    except LookupError as e:
        raise HTTPException(404, str(e))
    applications.build_page()
    return _batch_links(item)


# --- application events ------------------------------------------------------------------------


@app.post("/api/applications/events", response_model=None, responses=errors(400, 422), status_code=201, summary="Add an application event",
          description="Appends a block to applications_manual.toml and "
                      "rebuilds reports/applications.html from the letter cache — without requests to Gmail.")
def api_application_event(body: ApplicationEvent) -> dict[str, Any]:
    import applications
    try:
        event = manual_apps.add_event(body.company, body.kind, body.note, body.url, body.source, body.date, body.title)
    except ValueError as e:
        raise HTTPException(422, str(e))
    applications.build_page()
    return event


@app.get("/api/applications/events", response_model=ManualEventOut, responses=errors(404),
         summary="An application event written by hand",
         description="The address is as for an event in the report \"History\": the applications_manual.toml block company, "
                     "the date as in the file, the kind. For the edit form.")
def api_application_event_get(company: str, date: str, kind: str) -> dict[str, Any]:
    try:
        return manual_apps.get_event(company, date, kind)
    except LookupError as e:
        raise HTTPException(404, str(e))


@app.put("/api/applications/events", response_model=ManualEventOut, responses=errors(400, 404, 422),
         summary="Change an application event",
         description="Changes an event in applications_manual.toml (tomlkit: the rest and comments as they were) and "
                     "rebuilds the applications page. Another company — the event moves to its block.")
def api_application_event_change(body: ApplicationEventChange) -> dict[str, Any]:
    import applications
    e = body.event
    try:
        result = manual_apps.update_event(body.ref.company, body.ref.date, body.ref.kind, {
            "company": e.company, "source": e.source, "date": e.date, "kind": e.kind, "note": e.note,
            "title": e.title, "url": e.url})
    except LookupError as err:
        raise HTTPException(404, str(err))
    except ValueError as err:
        raise HTTPException(422, str(err))
    applications.build_page()
    return result


@app.delete("/api/applications/events", response_model=None, responses=errors(404), status_code=204,
            summary="Delete an application event",
            description="Removes an event from applications_manual.toml (a block without events — whole) and rebuilds the "
                        "applications page.")
def api_application_event_delete(company: str, date: str, kind: str) -> Response:
    import applications
    try:
        manual_apps.delete_event(company, date, kind)
    except LookupError as e:
        raise HTTPException(404, str(e))
    applications.build_page()
    return Response(status_code=204)


# --- Google Calendar -------------------------------------------------------------------------------------------------


def _calendar_status() -> dict[str, bool]:
    return {"connected": gcal.connected(), "can_login": gcal.can_login()}


@app.get("/api/calendar", response_model=CalendarStatus, summary="Is Google Calendar connected")
def api_calendar_status() -> dict[str, bool]:
    return _calendar_status()


@app.post("/api/calendar/connect", response_model=CalendarStatus, responses=errors(409, 502),
          summary="Connect Google Calendar",
          description="Opens the Google sign-in window in the browser (scope calendar.events) and waits up to 5 minutes; "
                      "the token goes to state/gcal_token.json. 409 — no OAuth client gmail_client.json.")
def api_calendar_connect() -> dict[str, bool]:
    try:
        gcal.login()
    except FileNotFoundError as e:
        raise HTTPException(409, str(e))
    except Exception as e:  # sign-in not finished: timeout, a refusal in the Google window, network
        raise HTTPException(502, f"Google sign-in failed: {e}")
    return _calendar_status()


def _calendar_draft(body: CalendarRequest) -> dict[str, Any]:
    try:
        event = manual_apps.get_event(body.company, body.date, body.kind)
        subject = " — ".join(p for p in (event["title"], event["note"]) if p)
        return gcal.draft(event["company"], event["date"], event["kind"], subject, event["url"], body.minutes,
                          body.summary)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:  # a date outside the calendar (0001-01-01 and the like)
        raise HTTPException(422, str(e))


@app.post("/api/calendar/preview", response_model=CalendarDraft, responses=errors(400, 404, 422),
          summary="Preview a calendar event",
          description="What will be created from an applications_manual.toml event: the title, the time by this "
                      "computer's clock and in UTC, the description. Writes nothing; if the calendar is connected — "
                      "checks whether it is already created.")
def api_calendar_preview(body: CalendarRequest) -> dict[str, Any]:
    draft = _calendar_draft(body)
    draft.update(existing="", error="")
    if gcal.connected():
        try:
            cal = gcal.Calendar(gcal.session())
            found = cal.find(draft["key"], datetime.fromisoformat(draft["start"]))
            draft["existing"] = cal.link(found) if found else ""
        except gcal.CalendarError as e:
            draft["error"] = str(e)
    return draft


@app.post("/api/calendar/events", response_model=CalendarCreated, responses=errors(400, 404, 409, 422, 502),
          status_code=201, summary="Create an event in Google Calendar",
          description="Only by the \"Create\" button in the preview. Without guests (Google sends no invitations). "
                      "409 — the calendar is not connected or this event is already created.")
def api_calendar_create(body: CalendarRequest) -> dict[str, str]:
    draft = _calendar_draft(body)
    try:
        cal = gcal.Calendar(gcal.session())
        if cal.find(draft["key"], datetime.fromisoformat(draft["start"])):
            raise HTTPException(409, "This event is already in the calendar")
        created = cal.create(draft)
    except gcal.NotConnected as e:
        raise HTTPException(409, str(e))
    except gcal.CalendarError as e:
        raise HTTPException(502, str(e))
    return {"id": created.get("id", ""), "link": cal.link(created)}


@app.get("/api/calendar/upcoming", response_model=Upcoming, summary="Upcoming calls",
         description="For 14 days: future events from applications_manual.toml and call-like ones (a video link, "
                     "a company from Applications, interview / call in the title) from Google Calendar, if connected.")
def api_calendar_upcoming() -> dict[str, Any]:
    cal = None
    if gcal.connected():
        try:
            cal = gcal.Calendar(gcal.session())
        except gcal.CalendarError as e:
            return {**gcal.upcoming(mail.manual_events(), [], None), "error": str(e)}
    return gcal.upcoming(mail.manual_events(), application_companies(), cal)


def _agenda(error: str = "", data: dict[str, Any] | None = None) -> dict[str, Any]:
    data = data or gcal.read_cache()
    items = gcal.with_companies(data.get("items", []), application_companies())
    return {"connected": gcal.connected(), "error": error, "fetched": data.get("fetched", ""),
            "start": data.get("start", ""), "end": data.get("end", ""), "items": items,
            "prep": _next_prep(gcal.next_call(items, datetime.now(UTC)))}


def _next_prep(call: dict[str, Any] | None) -> dict[str, str] | None:
    """The "Preparation" block: the same link as the "Next step" on "Today"."""
    if call is None:
        return None
    from jobhunter import gamification as gm

    company = call["company"]
    url = gm.vacancy_url(company, config.JOBS_ARCHIVE_DIR) if company else ""
    query = ({"company": company} if company else {}) | {"stage": call["stage"]} | ({"url": url} if url else {})
    return {"company": company, "stage": call["stage"], "label": call["label"], "start": call["start"],
            "link": f"/prep?{urlencode(query)}"}


@app.get("/api/calendar/agenda", response_model=Agenda, summary="Calendar: the saved copy",
         description="Events of the main Google Calendar from state/gcal_events.json — without a request to Google. "
                     "An event has a video link and a company from Applications, if recognised.")
def api_calendar_agenda() -> dict[str, Any]:
    return _agenda()


@app.post("/api/calendar/agenda", response_model=Agenda, responses=errors(422),
          summary="Calendar: refresh the copy from Google",
          description="Downloads events for the window (a month back — three months ahead, widened to start…end) and "
                      "saves them to state/gcal_events.json. The calendar is not connected or Google answered with an "
                      "error — the previous copy and the error text in error. Read only: nothing changes in the calendar.")
def api_calendar_agenda_refresh(
        start_raw: str = Query("", alias="start", pattern=r"^(\d{4}-\d{2}-\d{2})?$", description="YYYY-MM-DD"),
        end_raw: str = Query("", alias="end", pattern=r"^(\d{4}-\d{2}-\d{2})?$",
                             description="YYYY-MM-DD, exclusive")) -> dict[str, Any]:
    # as a string, not date: pydantic would also take a number (end=0 — 1970-01-01 as unix time)
    try:
        start = date.fromisoformat(start_raw) if start_raw else None
        end = date.fromisoformat(end_raw) if end_raw else None
    except ValueError as e:  # 2026-13-45
        raise HTTPException(422, f"Invalid date: {e}")
    if start and end and end <= start:
        raise HTTPException(422, "The end of the window is before its start")
    lo, hi = gcal.window(start, end, date.today())
    if (hi - lo).days > gcal.AGENDA_MAX_DAYS:
        raise HTTPException(422, f"The window is longer than {gcal.AGENDA_MAX_DAYS} days")
    if not gcal.connected():
        return _agenda("The calendar is not connected: press \"Connect calendar\"")
    try:
        return _agenda(data=gcal.sync(gcal.Calendar(gcal.session()), lo, hi))
    except gcal.CalendarError as e:
        return _agenda(str(e))


# --- profile: the CV base ---------------------------------------------------------------------

@app.get("/profile", response_class=HTMLResponse, include_in_schema=False)
def profile_page(request: Request) -> HTMLResponse:
    """Name, contacts, links, Summary, experience and education from cv/base.toml — what every CV is built from."""
    return page(request, "profile", p=cv_profile.read(), summary=cv_base.read_summary(),
                experience=cv_base.read_experience(), projects=cv_base.read_projects(),
                skills=cv_base.read_skills(), other=cv_base.read_other())


@app.get("/api/profile", response_model=Profile, summary="Profile for the CV header",
         description="The name, contacts and links keys from cv/base.toml; contacts is split into email, phone and location, "
                     "role is the part of [headline] before \"|\".")
def api_profile() -> dict[str, Any]:
    return cv_profile.read()


@app.put("/api/profile", response_model=Profile, responses=errors(400, 422), summary="Save the profile",
         description="Replaces only the name, contacts and links lines in cv/base.toml and, if a new role came, the role "
                     "in [headline] — the rest of the file and its comments are untouched. No base.toml of your own — it is created from base.example.toml. "
                     "Visible in the next CV.")
def api_profile_save(body: ProfileUpdate) -> dict[str, Any]:
    try:
        return cv_profile.save(body.name, body.email, body.phone, body.location,
                               [link.model_dump() for link in body.links], role=body.role)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/cv-base/summary", response_model=CvSummary, summary="Summary and achievements from the CV base",
         description="[summary] from cv/base.toml: intro, closing, max_achievements and [[summary.achievements]].")
def api_cv_summary() -> dict[str, Any]:
    return cv_base.read_summary()


@app.put("/api/cv-base/summary", response_model=CvSummary, responses=errors(400, 422), summary="Save the Summary",
         description="Items are matched with the file by position: only changed values are written, comments stay "
                     "(tomlkit). Visible in the next CV, cover letter and interview prep.")
def api_cv_summary_save(body: CvSummaryUpdate) -> dict[str, Any]:
    try:
        return cv_base.save_summary(body.intro, body.closing, body.max_achievements,
                                    [a.model_dump() for a in body.achievements])
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/cv-base/other", response_model=CvOther, summary="Education, languages, publications",
         description="[education], [languages] and [publications] from cv/base.toml — the bottom sections of the CV.")
def api_cv_other() -> dict[str, Any]:
    return cv_base.read_other()


@app.put("/api/cv-base/other", response_model=CvOther, responses=errors(400, 422),
         summary="Save education, languages, publications",
         description="Only these values change (tomlkit), comments and the rest of the base stay. An empty thesis "
                     "removes the thesis_ai key.")
def api_cv_other_save(body: CvOtherUpdate) -> dict[str, Any]:
    try:
        return cv_base.save_other(body.education.model_dump(), body.languages, body.publications)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/cv-base/topics", response_model=TopicsSuggestion, responses=errors(400),
          summary="Topics for an item text",
          description="A hint in the Profile editor: which topics from TOPICS (cvgen.py) the generator would find in "
                      "the text. Writes nothing.")
def api_cv_topics(body: TopicsRequest) -> dict[str, list[str]]:
    return {"topics": cv_base.suggest_topics(body.text)}


@app.get("/api/cv-base/experience", response_model=CvExperience, summary="Experience from the CV base",
         description="[[experience]] from cv/base.toml with [[experience.bullets]].")
def api_cv_experience() -> dict[str, Any]:
    return cv_base.read_experience()


@app.put("/api/cv-base/experience", response_model=CvExperience, responses=errors(400, 422),
         summary="Save the experience",
         description="Workplaces and bullets are matched with the file by position: only changed values are written, "
                     "comments stay (tomlkit). Visible in the next CV, cover letter and interview prep.")
def api_cv_experience_save(body: CvExperienceUpdate) -> dict[str, Any]:
    try:
        return cv_base.save_experience([j.model_dump() for j in body.jobs])
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/cv-base/projects", response_model=CvProjects, summary="Projects from the CV base",
         description="[[projects]] from cv/base.toml with the [[projects.bullets]] bullets.")
def api_cv_projects() -> dict[str, Any]:
    return cv_base.read_projects()


@app.put("/api/cv-base/projects", response_model=CvProjects, responses=errors(400, 422), summary="Save the projects",
         description="Projects and bullets are matched to the file by order, comments stay (tomlkit); an empty list "
                     "removes the section. A project goes to the CV only if the vacancy topic is in its requires.")
def api_cv_projects_save(body: CvProjectsUpdate) -> dict[str, Any]:
    try:
        return cv_base.save_projects([p.model_dump() for p in body.projects])
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/cv-base/skills", response_model=CvSkills, summary="CV skills from the base",
         description="[[skills]] from cv/base.toml — the groups of the CV Skills section. The weights for vacancy "
                     "selection are another thing: /api/skills.")
def api_cv_skills() -> dict[str, Any]:
    return cv_base.read_skills()


@app.put("/api/cv-base/skills", response_model=CvSkills, responses=errors(400, 422), summary="Save the CV skills",
         description="Groups are matched to the file by order, comments stay (tomlkit); empty skills are "
                     "skipped, a group without skills — 422.")
def api_cv_skills_save(body: CvSkillsUpdate) -> dict[str, Any]:
    try:
        return cv_base.save_skills([g.model_dump() for g in body.groups])
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/cv-base/cover", response_model=CvCover, summary="The cover letter template",
         description="[cover] from cv/base.toml — the letter phrases (empty — the default phrase, it is in defaults) and "
                     "[[cover.soft]] — \"how I work\", picked for a vacancy.")
def api_cv_cover() -> dict[str, Any]:
    return cv_base.read_cover()


@app.put("/api/cv-base/cover", response_model=CvCover, responses=errors(400, 422), summary="Save the letter template",
         description="An empty phrase removes the key (the letter takes the default phrase). Placeholders — only {company}, "
                     "{title} and in missing also {missing}: another one or a single brace — 422, the file is untouched. "
                     "Comments stay (tomlkit).")
def api_cv_cover_save(body: CvCoverUpdate) -> dict[str, Any]:
    try:
        return cv_base.save_cover(body.fields.model_dump(), [s.model_dump() for s in body.soft])
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/cv-base/stories", response_model=CvStories, summary="Stories for behavioural questions",
         description="[[stories]] from cv/base.toml — STAR stories and the questions they fit; sources — the jobs "
                     "and projects of the base a story can be based on.")
def api_cv_stories() -> dict[str, Any]:
    return cv_base.read_stories()


@app.put("/api/cv-base/stories", response_model=CvStories, responses=errors(400, 422), summary="Save the stories",
         description="Stories are matched to the file by order, comments stay (tomlkit); an empty list removes the section.")
def api_cv_stories_save(body: CvStoriesUpdate) -> dict[str, Any]:
    try:
        return cv_base.save_stories([s.model_dump() for s in body.stories])
    except ValueError as e:
        raise HTTPException(422, str(e))


# --- interview prep ----------------------------------------------------------------------------

def prep_context() -> dict[str, Any]:
    """The "Stories" tab: the stories, the question labels and the experience and project bullets — for "a draft from a bullet"."""
    def bullets(items: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
        return [{"source": i[name], "bullets": [{"text": b["text"], "topics": b["topics"]} for b in i["bullets"]]}
                for i in items]
    return {"stories": cv_base.read_stories(), "questions": interview_prep.BEHAVIORAL,
            "labels": interview_prep.BEHAVIORAL_LABELS,
            "sources": bullets(cv_base.read_experience()["jobs"], "company") + bullets(cv_base.read_projects()["projects"], "name")}

@app.get("/prep", response_class=HTMLResponse, include_in_schema=False)
def prep_page(request: Request, url: str = "", date: str = "", company: str = "", stage: str = "") -> HTMLResponse:
    """Interview prep: with ?url= (the "🎤" button in the report) the materials are built at once.

    ?company=&stage= — the "Open preparation" button on "Today": a title and a checklist for the stage, without a
    link — the company's vacancies from the report archive to choose from."""
    from jobhunter import gamification as gm
    focus = None
    if company or stage:
        stage = stage if stage in gm.STAGE_CHECKS else "technical"
        focus = {"company": company, "stage": stage, "to": gm.STAGE_PREP.get(stage, gm.TECH_PREP)[0],
                 "tip": gm.STAGE_PREP.get(stage, gm.TECH_PREP)[1],
                 "checks": gm.STAGE_CHECKS.get(stage, gm.TECH_CHECKS),
                 "vacancies": [] if url or not company else gm.company_vacancies(company, config.JOBS_ARCHIVE_DIR)[:6]}
    result, error = None, ""
    if url:
        try:
            job = resolve_job(CvRequest(url=url, date=date))
            result = interview_prep.build(job.get("company") or "Company", job.get("title") or "Vacancy",
                                          job["text"], job.get("location", ""))
            result["url"] = url
        except HTTPException as e:
            error = e.detail
    return page(request, "prep", r=result, error=error, url=url, focus=focus, **prep_context())


@app.post("/prep", response_class=HTMLResponse, include_in_schema=False)
async def prep_page_text(request: Request) -> HTMLResponse:
    """Prep from pasted text — for vacancies without a link (a PDF from a recruiter, correspondence).

    The form is parsed by hand (urlencoded): python-multipart is not needed for it."""
    from urllib.parse import parse_qs

    form = {k: v[0] for k, v in parse_qs((await request.body()).decode("utf-8")).items()}
    text = form.get("text", "").strip()
    result, error = None, ""
    if text:
        result = interview_prep.build(form.get("company", "").strip() or "Company",
                                      form.get("title", "").strip() or "Vacancy", text, form.get("location", "").strip())
        result["url"] = ""
    else:
        error = "Paste the vacancy text"
    return page(request, "prep", r=result, error=error, url="", form=form, **prep_context())


@app.post("/api/prep", response_model=None, responses=errors(400, 404, 422), summary="Interview prep",
          description="From the facts in cv/base.toml for the vacancy: which requirements you meet and how to prove it, what is missing, "
                      "a tell-me-about-yourself draft (EN), stories for behavioural questions, an HR checklist, questions to "
                      "the company, the levels.fyi median. The vacancy is given as for /api/cv (link or text).")
def api_prep(body: CvRequest) -> dict[str, Any]:
    job = resolve_job(body)
    return interview_prep.build(body.company or job.get("company") or "Company", body.title or job.get("title") or "Vacancy",
                                job["text"], job.get("location", ""))


# "Market" and "Skills" are computed in advance so the first open after a restart does not wait ~10 s
# (turned off in tests: a background computation on real data would interfere with the patched paths)
if not os.environ.get("JOBHUNTER_NO_WARM"):
    threading.Thread(target=warm_caches, name="warm-caches", daemon=True).start()
