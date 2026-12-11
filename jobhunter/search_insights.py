"""'Search analytics' on the Progress page: conclusions for the candidate from their own applications — like 'CV vs market'.

Three questions: how fast rejections come (an auto-filter or a person), whether high-Fit vacancies get more invitations
and at which funnel step applications are lost. Each conclusion is what you see, what it most likely means and what to
do, with a link. The thresholds are guidelines, not statistics: with few applications there are no conclusions. The
data is the applications book (stages from the Applications funnel) and the vacancies' Fit from the report archive
state/jobs/ (company -> best Fit).
"""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from . import applications_report as ar, mail
from .html_report import _e
from .keys import company_key

MIN_REJECTS = 10  # rejections with an application date — fewer, and we don't talk about rejection speed
MIN_APPLIED = 20  # companies with an application — for funnel conclusions
MIN_BUCKET = 5  # companies in a Fit group — to compare groups
FAST_DAYS = 1  # a rejection on the application day or the next one is most likely automatic
FAST_SHARE = 0.3  # this share of fast rejections is already a pattern
GOOD_FIT = 75  # the Fit of fast rejections is higher — the skills match, it isn't the CV that filters
HIGH_FIT = 80  # the "high" Fit boundary, like LEAD_FIT in "Next step"
SILENT_DAYS = 14  # no answer for longer — "silent"
SCREEN_RATE = 0.10  # fewer than this reach screening — a problem at the entrance
STEP_RATE = 0.40  # the next stage after screening / technical — less than this share
FIT_BUCKETS = (("under 60%", 0, 59), ("60–79%", 60, 79), ("80%+", 80, 100))
NO_FIT = "not in reports"
_RANK = {s: i for i, (s, _) in enumerate(ar.FUNNEL)}


def _day(when: datetime) -> date:
    """The day by this computer's clock — like gamification.local_day."""
    try:
        return when.astimezone().date() if when.tzinfo else when.date()
    except (OSError, OverflowError, ValueError):
        return when.date()


def fit_by_company(jobs_dir: Path) -> dict[str, int]:
    """Company key (company_key) -> the best Fit of its vacancies over the whole report archive; broken files are skipped."""
    out: dict[str, int] = {}
    for f in sorted(jobs_dir.glob("????-??-??.json")) if jobs_dir.exists() else []:
        try:
            jobs = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for j in jobs if isinstance(jobs, list) else []:
            if not isinstance(j, dict) or not isinstance(j.get("fit"), int | float) or not j.get("company"):
                continue
            key = company_key(str(j["company"]))
            if key:
                out[key] = max(out.get(key, 0), int(j["fit"]))
    return out


def _fit_of(name: str, fits: dict[str, int]) -> int | None:
    """The company's Fit: the same key or a common prefix of 4+ letters — like the "already applied" mark in the report."""
    key = company_key(name)
    if key in fits:
        return fits[key]
    near = [v for k, v in fits.items() if min(len(k), len(key)) >= 4 and (k.startswith(key) or key.startswith(k))]
    return max(near) if near else None


@dataclass
class Outcome:
    company: str
    stage: str  # the furthest funnel stage (ar.FUNNEL)
    fit: int | None
    rejected: bool
    lag: int | None  # days from the last application to the rejection
    silent: bool  # no stage and no rejection, the last event was more than SILENT_DAYS ago

    @property
    def reached(self) -> bool:
        """Got at least to screening."""
        return _RANK.get(self.stage, 0) >= _RANK[ar.SCREEN]


def outcomes(staged: list[tuple[mail.Application, str]], fits: dict[str, int], today: date) -> list[Outcome]:
    """The outcome for each company with an application."""
    out = []
    for app, stage in staged:
        applies = sorted(_day(e.when) for e in app.events if e.kind == mail.APPLIED)
        if not applies:
            continue
        rejects = sorted(_day(e.when) for e in app.events if e.kind == mail.REJECTED)
        lag = None
        if rejects:
            before = [a for a in applies if a <= rejects[-1]]
            lag = (rejects[-1] - before[-1]).days if before else None
        last = max(_day(e.when) for e in app.events)
        reached = _RANK.get(stage, 0) >= _RANK[ar.SCREEN]
        out.append(Outcome(app.company, stage, _fit_of(app.company, fits), bool(rejects), lag,
                           not rejects and not reached and (today - last).days > SILENT_DAYS))
    return out


@dataclass
class FitRow:
    label: str
    applied: int
    reached: int
    rejected: int
    silent: int


def fit_rows(items: list[Outcome]) -> list[FitRow]:
    """Fit groups (FIT_BUCKETS and "not in reports"): applications, reached a stage, rejected, silent."""
    def row(label: str, group: list[Outcome]) -> FitRow:
        return FitRow(label, len(group), sum(o.reached for o in group), sum(o.rejected for o in group),
                      sum(o.silent for o in group))
    rows = [row(label, [o for o in items if o.fit is not None and lo <= o.fit <= hi]) for label, lo, hi in FIT_BUCKETS]
    return [*rows, row(NO_FIT, [o for o in items if o.fit is None])]


@dataclass
class Insight:
    key: str  # fast / fit / funnel / data
    icon: str
    title: str
    why: str  # what the numbers show
    action: str  # what to do
    link: str = ""
    link_text: str = ""
    tone: str = "warn"  # warn — something to fix, ok — all even


def _pct(a: int, b: int) -> str:
    return f"{round(100 * a / b)}%" if b else "—"


def _fast(items: list[Outcome]) -> Insight | None:
    lagged = [o for o in items if o.lag is not None]
    if len(lagged) < MIN_REJECTS:
        return None
    fast = [o for o in lagged if o.lag is not None and o.lag <= FAST_DAYS]
    seen = (f"{len(fast)} of {len(lagged)} rejections ({_pct(len(fast), len(lagged))}) "
            "came on the application day or the next one")
    if len(fast) < FAST_SHARE * len(lagged):
        return Insight(
            "fast", "📄", "Rejections come after a review: the CV is read, but no invitation",
            f"Few fast rejections: {seen}. The rest come after several days — a person looked at the CV.",
            "Strengthen the CV for the vacancy: a headline for the role, an About section for the requirements, "
            "numbers in the bullets.",
            "/cv", "CV")
    fits = [o.fit for o in fast if o.fit is not None]
    if len(fits) >= 3 and statistics.median(fits) >= GOOD_FIT:
        return Insight(
            "fast", "⚡", "Fast rejections with a good Fit — looks like the application form filters",
            f"{seen}, and the Fit of these vacancies is about {round(statistics.median(fits))}%: the skills match, "
            "something else cuts you off.",
            "Before applying, check the location and work-permit requirements (\"EU only\", \"must be based in\"), "
            "answer forms honestly about location, format and salary. Filter out vacancies with a hard location in the search.",
            "/search", "Search settings")
    return Insight(
        "fast", "⚡", "Fast rejections — the CV doesn't pass the first screening",
        f"{seen}: that's how an ATS or a pre-human filter usually answers."
        + (f" The Fit of these vacancies is about {round(statistics.median(fits))}%." if fits else ""),
        "Compare the CV with the market: keywords from vacancies, a headline for the role. Apply first of all "
        f"to vacancies with Fit from {HIGH_FIT}%.",
        "/market", "CV vs market")


def _fit(items: list[Outcome]) -> Insight | None:
    high = [o for o in items if o.fit is not None and o.fit >= HIGH_FIT]
    low = [o for o in items if o.fit is not None and o.fit < HIGH_FIT]
    if len(high) < MIN_BUCKET or len(low) < MIN_BUCKET:
        return None
    hr, lr = sum(o.reached for o in high), sum(o.reached for o in low)
    why = (f"With Fit {HIGH_FIT}%+, {_pct(hr, len(high))} of applications reached a stage ({hr} of {len(high)}), "
           f"below {HIGH_FIT}% — {_pct(lr, len(low))} ({lr} of {len(low)}).")
    if hr / len(high) >= max(1.5 * lr / len(low), lr / len(low) + 0.1):
        return Insight("fit", "🎯", f"With Fit {HIGH_FIT}%+ you get invited more often — apply to them first", why,
                       f"Start the day with vacancies with Fit from {HIGH_FIT}%; below 60% — only if the company is very interesting.",
                       "/reports", "Reports", "ok")
    if hr / len(high) <= lr / len(low):
        return Insight("fit", "🎯", "Fit doesn't predict invitations", why,
                       "The match score doesn't reflect what employers value: check the skill weights in the search "
                       "settings and compare the CV with the market.", "/search", "Search settings")
    return None


def _funnel(staged: list[tuple[mail.Application, str]]) -> Insight | None:
    ranks = [_RANK.get(stage, 0) for _, stage in staged]
    applied = len(ranks)
    if applied < MIN_APPLIED:
        return None
    screen, tech, final = (sum(r >= _RANK[s] for r in ranks) for s in (ar.SCREEN, ar.TECH, ar.FINAL))
    line = f"Of {applied} companies: screening — {screen}, technical — {tech}, final — {final}."
    if screen < SCREEN_RATE * applied:
        return Insight("funnel", "🚪", "Few applications reach screening — a problem at the entrance",
                       f"{line} To screening — {screen} of {applied} ({_pct(screen, applied)}).",
                       "It's the CV and the choice of vacancies, not the interviews: compare the CV with the market, "
                       "apply to vacancies with a high Fit, write to the recruiter directly.", "/market", "CV vs market")
    if screen >= MIN_BUCKET and tech < STEP_RATE * screen:
        return Insight("funnel", "🗣️", "Few get from screening to the technical round",
                       f"{line} Past screening — {tech} of {screen} ({_pct(tech, screen)}).",
                       "You lose on the HR call: prepare short answers about salary expectations, location and format, "
                       "English, why you are looking.", "/prep", "Prep")
    if tech >= 3 and final < STEP_RATE * tech:
        return Insight("funnel", "🧠", "Technical rounds rarely reach the final",
                       f"{line} From technical to final — {final} of {tech} ({_pct(final, tech)}).",
                       "Prepare for the technical stages: questions about the vacancy, live coding, system design.",
                       "/prep", "Prep")
    return Insight("funnel", "✅", "The funnel has no obvious failure", line,
                   "Keep the application pace: the drop-off at every step is ordinary.", "/applications",
                   "Applications", "ok")


def insights(items: list[Outcome], staged: list[tuple[mail.Application, str]]) -> list[Insight]:
    """Conclusions in order: rejection speed, Fit, funnel; too little data — one card about that."""
    cards = [c for c in (_fast(items), _fit(items), _funnel(staged)) if c]
    if cards:
        return cards
    lagged = sum(o.lag is not None for o in items)
    return [Insight("data", "⏳", "Too little data for conclusions yet",
                    f"Rejections with an application date — {lagged} (need {MIN_REJECTS}), companies with an application — "
                    f"{len(items)} (need {MIN_APPLIED}).", "Conclusions appear on their own once there are more applications.",
                    tone="ok")]


def insights_html(cards: list[Insight]) -> str:
    items = "".join(
        f'<div class="insight tone-{c.tone}"><div class="ins-title">{c.icon} {_e(c.title)}</div>'
        f'<div class="small">{_e(c.why)}</div><div>{_e(c.action)}'
        + (f' <a href="{_e(c.link)}" target="_top">{_e(c.link_text)} →</a>' if c.link else "")
        + "</div></div>"
        for c in cards)
    return f'<h2>Conclusions</h2><div class="insights">{items}</div>'


def fit_table_html(rows: list[FitRow]) -> str:
    """The "Vacancy Fit and outcome" table: where invitations come from and where rejections are."""
    body = "".join(
        f"<tr><td>{_e(r.label)}</td><td class='n'>{r.applied}</td><td class='n'>{_pct(r.reached, r.applied)}</td>"
        f"<td class='n'>{_pct(r.rejected, r.applied)}</td><td class='n'>{_pct(r.silent, r.applied)}</td></tr>"
        for r in rows if r.applied)
    if not body:
        return ""
    return ("<h2>Vacancy Fit and outcome</h2><table class='fit-out'><thead><tr><th>Fit</th>"
            "<th class='n'>applications</th><th class='n'>reached a stage</th><th class='n'>rejected</th>"
            "<th class='n'>silent</th></tr></thead>"
            f"<tbody>{body}</tbody></table>"
            f"<div class='small'>Fit is the best one among the company's vacancies in the report archive; "
            f"\"silent\" — no answer for more than {SILENT_DAYS} days.</div>")


CSS = """
/* "Search analytics": conclusion cards — a stripe on the left in the color of the meaning, like the hints of "CV vs market" */
.insights { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: var(--sp-3);
            margin-bottom: var(--sp-4); }
.insight { border: 1px solid var(--line); border-left: 3px solid var(--warn); border-radius: var(--r-md);
           padding: var(--sp-3); display: flex; flex-direction: column; gap: var(--sp-1); }
.insight.tone-ok { border-left-color: var(--ok); }
.insight .ins-title { font-weight: var(--fw-medium); }
.insight a { color: var(--accent); white-space: nowrap; }
table.fit-out { width: auto; border-collapse: collapse; margin-bottom: var(--sp-1); font-size: var(--fs-sm); }
table.fit-out th, table.fit-out td { padding: var(--sp-1) var(--sp-3); border-bottom: 1px solid var(--line); text-align: left; }
table.fit-out th { color: var(--muted); font-weight: var(--fw-medium); }
table.fit-out .n { text-align: right; font-variant-numeric: tabular-nums; }
details.game.more h2 { margin-top: var(--sp-4); }
details.game.more h2:first-of-type { margin-top: 0; }
"""
