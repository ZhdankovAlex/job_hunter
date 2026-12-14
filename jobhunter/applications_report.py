"""HTML page with application statuses from mail correspondence (in the style of the vacancy report)."""
from __future__ import annotations

import calendar
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode

from . import mail, settings
from .html_report import _CSS, _JS, THEME_JS, _e, _table

# Final statuses and row colours
OFFER, ACTIVE, WAITING, PAUSED, DECLINED, REJECTED = "offer", "active", "waiting", "paused", "declined", "rejected"
STATUS = {  # status -> (label, row CSS class)
    OFFER: ("🎉 Offer", "c-green"),
    ACTIVE: ("🟢 In stages", "c-green"),
    WAITING: ("🟡 Waiting for an answer", "c-yellow"),
    PAUSED: ("⏸️ On hold", "c-blue"),
    DECLINED: ("🟠 Declined by you", "c-orange"),
    REJECTED: ("🔴 Rejected", "c-red"),
}

# Order of the groups in the table: in progress → waiting → on hold → rejected (your own decline goes with company rejections)
STATUS_ORDER = [OFFER, ACTIVE, WAITING, PAUSED, DECLINED, REJECTED]
STATUS_GROUP = {OFFER: 0, ACTIVE: 0, WAITING: 1, PAUSED: 2, DECLINED: 3, REJECTED: 3}


def status_name(status: str) -> str:
    """"Waiting for an answer" — the status label without the emoji (the pill gives the colour)."""
    return STATUS[status][0].split(" ", 1)[1]


def pill(status: str) -> str:
    """A status pill — the same markup as the status_pill filter of the web UI (web/app.py)."""
    return f'<span class="pill s-{status}">{_e(status_name(status))}</span>'


def timeout_days() -> int:
    """No answer for longer than this — a rejection ([mail] timeout_days): two weeks of silence is no longer waiting."""
    return settings.get().mail.timeout_days


# statuses from applications_manual.toml (a company can have several rows: "Applied, Rejected"); Russian words are for older files
_SHEET_STAGE_RX = re.compile(r"interview|offer|stage|собес|интервью|тестов|оффер|этап", re.I)
_SHEET_DECLINED_RX = re.compile(r"declin|отказался|отказалась", re.I)
_SHEET_REJECTED_RX = re.compile(r"^(?:reject|отказ\b)", re.I)
_SHEET_IGNORED_RX = re.compile(r"ignor|игнор", re.I)
KIND_NAMES = {
    mail.OFFER: "offer", mail.INTERVIEW: "stage", mail.APPLIED: "applied", mail.REJECTED: "rejected",
    mail.DECLINED: "declined by you", mail.PAUSED: "on hold", mail.OTHER: "letter",
}
# Funnel: how far you got with a company. The stage of a letter/note is taken from words in the subject; one stage brings
# a batch of letters (invitation, confirmation, reminder), so we count the furthest stage, not the letters.
SCREEN, TECH, FINAL = "screen", "tech", "final"
FUNNEL = [("applied", "Applied"), (SCREEN, "screening"), (TECH, "technical"), (FINAL, "final"), (OFFER, "offer")]
_FUNNEL_RANK = {k: i for i, (k, _) in enumerate(FUNNEL)}
_CANCELLED_RX = re.compile(r"cancel|отмен", re.I)
_PLAN_RX = re.compile(r"дальше|далее|\bnext\b|потом|→", re.I)
# "HR director" is screening, not final
_FINAL_RX = re.compile(
    r"финал|\bfinal\b|\bcto\b|\bceo\b|\bvp\b|(?<!hr-)(?<!hr )(?:директор|\bdirector\b)|founder|основател|offer call|"
    r"последн\w* (?:этап|раунд)|\blast (?:round|stage)\b", re.I)
_TECH_RX = re.compile(
    r"\btech(?:nical)?\b|техни|техинтерв|техсобес|техскрин|live[\s-]?cod|лайв[\s-]?код|coding|system design|алгоритм|algorithm|тестов|take[\s-]?home|"
    r"home ?task|assignment|разбор тз|(?<![а-яё])тз(?![а-яё])|code review|engineering interview|"
    r"\b2nd\b|\bsecond\b|\b3rd\b|\bthird\b|1-?й раунд|2-?й раунд",
    re.I,
)
# a meeting with the team or a manager is a technical stage, but in a note about a screening these words describe the team
_TEAM_RX = re.compile(r"with (?:the )?team|с командой|проджект|руководител|team ?lead|тимлид|hiring manager", re.I)
_SCREEN_RX = re.compile(r"скрининг|screening|screen call|(?<![а-яё])hr[\s-]", re.I)


def _interview_stage(subject: str) -> str:
    """The stage of a letter or a meeting note: screen / tech / final."""
    done = _PLAN_RX.split(subject, 1)[0]  # "…; next: take-home task" is a plan, not a stage passed
    if _FINAL_RX.search(done):
        return FINAL
    if _TECH_RX.search(done) or (_TEAM_RX.search(done) and not _SCREEN_RX.search(done)):
        return TECH
    return SCREEN


_SYSTEM_DESIGN_RX = re.compile(r"system design", re.I)
_CODE_REVIEW_RX = re.compile(r"code review", re.I)
_LIVE_CODING_RX = re.compile(r"live[\s-]?cod|лайв[\s-]?код|coding|алгоритм|algorithm", re.I)
_HOME_TASK_RX = re.compile(r"тестов|take[\s-]?home|home ?task|assignment|разбор тз|(?<![а-яё])тз(?![а-яё])", re.I)


def stage_label(subject: str) -> str:
    """The kind of meeting for the timeline: screening / live coding / system design / code review / take-home / final / technical.

    The words are the same as for the funnel stage (_interview_stage): the label refines a technical stage, never contradicts it.
    """
    stage = _interview_stage(subject)
    if stage == FINAL:
        return "final"
    if stage == SCREEN:
        return "screening"
    done = _PLAN_RX.split(subject, 1)[0]
    for rx, label in ((_SYSTEM_DESIGN_RX, "system design"), (_CODE_REVIEW_RX, "code review"),
                      (_LIVE_CODING_RX, "live coding"), (_HOME_TASK_RX, "take-home")):
        if rx.search(done):
            return label
    return "technical"


REAPPLY_MONTHS = 6  # after a real rejection people usually apply to the company again in about half a year


def add_months(day: date, months: int) -> date:
    """31.08 + 6 months = 28.02: the day is clamped to the end of a short month."""
    year, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, month + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


def reapply_from(app, status: str, why: str) -> date | None:
    """From which day you can apply to the company again; None — the process is still going (waiting, stages, on hold, offer).

    A rejection by silence (why "no answer …") and "declined by you" — at once. A real rejection (a letter, "Rejected"
    in the log) — REAPPLY_MONTHS after the application it belongs to (the last application before the last rejection).
    """
    if status == DECLINED or (status == REJECTED and why.startswith("no answer")):
        return app.last.when.date()
    if status != REJECTED:
        return None
    return add_months(_rejected_application(app), REAPPLY_MONTHS)


def _rejected_application(app) -> date:
    """The application a rejection belongs to: the last application before the last rejection (or the first event)."""
    rejects = [e.when for e in app.events if e.kind == mail.REJECTED]
    applied = [e.when for e in app.events if e.kind == mail.APPLIED and (not rejects or e.when <= max(rejects))]
    return (max(applied) if applied else app.first).date()


def reapply_note(app, status: str, why: str, today: date) -> str:
    """A line for the company card: whether you can apply again and why; '' — the process is going, no line."""
    day = reapply_from(app, status, why)
    if day is None:
        return ""
    if status == DECLINED:
        return "You can apply again: you declined yourself"
    if why.startswith("no answer"):
        return f"You can apply again right away: this is not a company rejection, it is {why}"
    applied = _rejected_application(app)
    if day <= today:
        return f"You can apply again: {REAPPLY_MONTHS} months have passed since the application of {applied:%d.%m.%Y}"
    return (f"Apply again from {day:%d.%m.%Y}: a {REAPPLY_MONTHS}-month pause after the rejection "
            f"counted from the application of {applied:%d.%m.%Y}")


def reapply_label(day: date | None, today: date) -> str:
    """"yes" / "from DD.MM" / "—" for the "Can reapply" filter and column."""
    if day is None:
        return "—"
    return "yes" if day <= today else f"from {day:%d.%m}"


SERIES_GAP_DAYS = 14  # letters about one stage (picking a slot, confirmation, reminder) come in a tight series


def _cancelled_series(events) -> list:
    """Stage letters that never happened: a series of letters about a stage whose last one is a cancellation.

    Example: "Select availability for Screen Call" → "Confirmation" → "Reminder" → "Interview cancelled".
    Series are separated by a gap of more than SERIES_GAP_DAYS days. Events written by hand (applications_manual.toml,
    they have no letter) are never dropped: this is what the owner knows for sure.
    """
    series, current, last = [], [], None
    for e in sorted((e for e in events if e.kind == mail.INTERVIEW), key=lambda e: e.when):
        if last and (e.when - last).days > SERIES_GAP_DAYS:
            series.append(current)
            current = []
        current.append(e)
        last = e.when
    if current:
        series.append(current)
    return [e for s in series if _CANCELLED_RX.search(s[-1].subject) for e in s if e.thread]


def _base_status(app) -> str:
    """The last meaningful event, without meeting cancellation letters: "Meeting cancelled" after a rejection is not a new stage.

    An "application" right after a stage (LinkedIn "Message replied: …" in the same thread) is not a new process:
    the stages go on.
    """
    meaningful: list = []
    for e in app.ordered:
        if e.kind == mail.OTHER or (e.kind == mail.INTERVIEW and _CANCELLED_RX.search(e.subject)):
            continue
        if e.kind == mail.APPLIED and meaningful and meaningful[-1].kind == mail.INTERVIEW:
            continue
        meaningful.append(e)
    return meaningful[-1].kind if meaningful else app.status


def funnel_stage(app, in_sheet: str = "") -> str:
    """The furthest stage with a company: applied / screen / tech / final / offer."""
    best = "applied"
    cancelled = _cancelled_series(app.events)

    def bump(stage):
        nonlocal best
        if _FUNNEL_RANK[stage] > _FUNNEL_RANK[best]:
            best = stage

    for e in app.events:
        if e.kind == mail.OFFER:
            bump(OFFER)
        elif e.kind == mail.INTERVIEW and e not in cancelled:
            bump(_interview_stage(e.subject))
    for s in (in_sheet or "").split(","):
        s = s.strip()
        if re.search(r"offer|оффер", s, re.I):
            bump(OFFER)
        elif re.search(r"тестов|техни", s, re.I):
            bump(TECH)
        elif _SHEET_STAGE_RX.search(s):
            bump(SCREEN)
    return best


def funnel_tiles(stages: list[str]) -> str:
    """Five funnel tiles: how many companies got at least to a stage; % — of the applications."""
    total = len(stages)
    tiles = []
    for key, label in FUNNEL:
        n = sum(_FUNNEL_RANK[s] >= _FUNNEL_RANK[key] for s in stages)
        pct = "" if key == "applied" else f"<small>{(n / total if total else 0):.0%}</small>"
        tiles.append(f'<div class="kpi"><small>{_e(label.capitalize())}</small><b>{n}</b>{pct}</div>')
    hint = ("How many companies got at least to a stage. The stage comes from words in the letter subject or note: tech / "
            "technical / live coding / take-home / with the team (not in a screening note) — technical; final / CTO / "
            "founder — final; the rest — screening")
    return f'<div class="tiles" title="{_e(hint)}">{"".join(tiles)}</div>'


# Role in the table: the position from your own event, else from the letter subject if it looks like a job title
_ROLE_WORD_RX = re.compile(
    r"engineer|developer|разработчик|программист|инженер|\blead\b|тимлид|architect|архитектор|devops|\bsre\b|"
    r"analyst|аналитик|scientist|python|backend|бэкенд|fullstack|full-stack", re.I)
_ROLE_SPLIT_RX = re.compile(r"\s+[|/@–—]\s+|\s*\|\s*")
_ROLE_PREFIX_RX = re.compile(
    r"^.*?\b(?:applying|application|applied|apply(?:\s+now)?)\s+(?:for|to)\s+(?:the\s+)?(?:(?:position|role)\s+(?:of\s+)?)?", re.I)
_ROLE_SUFFIX_RX = re.compile(r"\s+(?:at|in|в|has|have|was|is)\s.*$|[.!]\s.*$|[.!]$", re.I)
_ROLE_NOISE_RX = re.compile(r"thank|application|applying|invitation|interview|собеседован|приглаш", re.I)
ROLE_MAX = 60


def subject_role(subject: str) -> str:
    """A job title from a letter subject, or '' ("Thank you for applying for Data Engineer at Acme" -> "Data Engineer")."""
    for part in _ROLE_SPLIT_RX.split(subject):
        # "Senior Python Developer: a note" — the role is before the colon; "Message replied: Data Engineer" — after it
        head, colon, tail = part.partition(": ")
        if colon:
            part = head if _ROLE_WORD_RX.search(head) else tail
        part = _ROLE_SUFFIX_RX.sub("", _ROLE_PREFIX_RX.sub("", part.strip()))
        if part.count("(") > part.count(")"):  # the subject is cut inside brackets: "Data Engineer (Python"
            part = part[:part.rindex("(")]
        part = part.strip(" -–—,:'\"‘’“”«»")
        if part and len(part) <= ROLE_MAX and _ROLE_WORD_RX.search(part) and not _ROLE_NOISE_RX.search(part):
            return part
    return ""


def role_of(app) -> str:
    """The role for a row: the position from the freshest hand-written event, else from a letter subject or an application note."""
    events = sorted(app.events, key=lambda e: e.when, reverse=True)
    for e in events:
        if getattr(e, "title", ""):
            return str(e.title)
    for e in events:  # a letter or your own application without a "Position" field: the role is at the start of the note
        if (e.thread or e.kind == mail.APPLIED) and (role := subject_role(e.subject)):
            return role
    return ""


_CSS_COLORS = """
/* the page inside the "Applications" frame: a full-height column — funnel tiles, a row with the view and filters, the table
   or board down to the bottom of the screen (.fill, own scrolling); the header with search and buttons is on the page
   around the frame */
html, body { height: 100%; }
body { display: flex; flex-direction: column; gap: var(--sp-3); padding: var(--sp-3) var(--sp-5); }
body > * { flex: none; margin-top: 0; margin-bottom: 0; }
.fill, .wrap.main-wrap { flex: 1 1 0; min-height: 240px; max-height: none; }
/* status pill — like .pill in web/static/app.css (the status_pill filter) */
.pill { display: inline-flex; align-items: center; gap: var(--sp-1); padding: 1px var(--sp-2); border-radius: var(--r-pill);
        background: var(--chip); color: var(--muted); font-size: var(--fs-xs); white-space: nowrap; }
.pill::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.pill.s-offer, .pill.s-active { background: var(--ok-soft); color: var(--ok); }
.pill.s-waiting { background: var(--warn-soft); color: var(--warn); }
.pill.s-paused { background: var(--info-soft); color: var(--info); }
.pill.s-rejected { background: var(--bad-soft); color: var(--bad); }
.pill.s-declined { color: var(--muted); }
/* funnel — five tiles in a row */
.tiles { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: var(--sp-3); }
.kpi { display: flex; flex-direction: column; gap: 2px; background: var(--panel); border: 1px solid var(--line);
       border-radius: var(--r-md); padding: var(--sp-2) var(--sp-3); }
.kpi small { color: var(--muted); font-size: var(--fs-xs); }
.kpi b { font-size: var(--fs-xl); font-variant-numeric: tabular-nums; }
/* the row above the table: view, filters; search is in the page header (hidden in the frame) */
.tools { display: flex; align-items: center; gap: var(--sp-3); }
.tools .bar { position: static; flex: 1; padding: 0; border: 0; background: none; }
html.in-app #q { display: none; }
.late { color: var(--warn); }
/* editing from the web UI: events written by hand — only inside the frame of the Applications page
   (html.in-app is set by _EDIT_JS); a report opened from disk is read-only */
html.in-app .ev-edit { cursor: pointer; text-decoration: underline dotted; text-underline-offset: 3px; }
html.in-app .ev-edit:hover { color: var(--accent); }
/* the table is one row per company: a long role is cut with an ellipsis (in full — in the tooltip and the card) */
#main td { vertical-align: middle; white-space: nowrap; }
#main td.role { max-width: 320px; overflow: hidden; text-overflow: ellipsis; color: var(--fg-2); }
#main td.muted { color: var(--muted); }
/* company card: a click on a row opens a panel on the right (Esc / × close it) */
#main tbody tr { cursor: pointer; } #main tbody tr.sel { outline: 2px solid var(--accent); outline-offset: -2px; }
.drawer { position: fixed; top: 0; right: 0; width: 440px; max-width: 100%; height: 100vh; overflow: auto; z-index: 20;
          background: var(--panel); border-left: 1px solid var(--line); padding: var(--sp-4) var(--sp-5);
          transform: translateX(100%); transition: transform .18s ease; }
.drawer.open { transform: none; }
.drawer .x { float: right; border: 1px solid var(--line); background: none; color: var(--fg); border-radius: var(--r-sm);
             width: var(--ctl-h-sm); height: var(--ctl-h-sm); cursor: pointer; font-size: var(--fs-lg); }
.drawer h2 { display: block; margin: 0 0 var(--sp-2); font-size: var(--fs-xl); } .drawer h3 { margin: var(--sp-4) 0 var(--sp-2); font-size: var(--fs-md); }
.drawer p { margin: 0 0 var(--sp-2); }
body.kb-on .bar button.st { display: none; }
/* "Note / Stage / Remind" in the card — the page's "＋ Event" form; not shown from disk (nothing to save with) */
.acts { display: none; } html.in-app .acts { display: flex; gap: var(--sp-2); margin: 0 0 var(--sp-2); }
.acts .act { border: 1px solid var(--line); background: none; color: var(--fg); border-radius: var(--r-sm);
             height: var(--ctl-h-sm); padding: 0 var(--sp-3); cursor: pointer; font-size: var(--fs-sm); }
.acts .act:hover { border-color: var(--accent); color: var(--accent); }
.drawer .again { padding: var(--sp-2) var(--sp-3); border-radius: var(--r-sm); background: var(--accent-soft); }
.chip { padding: 0 var(--sp-2); border-radius: var(--r-pill); background: var(--accent-soft); font-size: var(--fs-xs); }
.tl { list-style: none; padding: 0; margin: 0; border-left: 2px solid var(--line); }
.tl li { position: relative; padding: 0 0 var(--sp-3) var(--sp-4); font-size: var(--fs-sm); overflow-wrap: anywhere; }
.tl li::before { content: ""; position: absolute; left: -6px; top: 4px; width: 10px; height: 10px; border-radius: 50%;
                 background: var(--panel); border: 2px solid var(--accent); }
.tl time { display: block; color: var(--muted); font-size: var(--fs-xs); }
.files { margin: 0; padding-left: var(--sp-4); font-size: var(--fs-sm); overflow-wrap: anywhere; }
/* the "Table / Board" view (the choice is kept in localStorage); the board is built in JS from the table rows */
.views { display: inline-flex; gap: 2px; padding: 2px; border: 1px solid var(--line);
         border-radius: var(--r-sm); background: var(--bg); }
.views button { height: var(--ctl-h-sm); padding: 0 var(--sp-3); border: 0; border-radius: var(--r-xs); background: none;
                color: var(--muted); font: inherit; font-size: var(--fs-sm); cursor: pointer; }
.views button.on { background: var(--chip); color: var(--fg); }
body.kb-on .main-wrap, body.kb-on .hscroll { display: none; }
.kanban[hidden] { display: none; }
.kanban { display: flex; gap: var(--sp-2); align-items: stretch; overflow: auto; }
.kanban .col { flex: 1 1 0; min-width: 170px; overflow-y: auto; background: var(--panel); border: 1px solid var(--line);
               border-radius: var(--r-md); padding: var(--sp-2); }
.kanban .col.empty { flex: 0 0 140px; min-width: 0; }
.kanban .col h3 { display: flex; align-items: center; gap: var(--sp-1); margin: 0 0 var(--sp-2); font-size: var(--fs-sm); }
.kanban .col h3 .num { margin-left: auto; color: var(--muted); font-weight: normal; }
/* "‹" in the header folds the column into a strip (a click on the strip brings it back) */
.kanban .col h3 .fold { height: auto; padding: 0 var(--sp-1); border: 0; background: none; color: var(--muted); cursor: pointer;
                        font: inherit; line-height: 1; }
.kanban .col h3 .fold:hover { color: var(--fg); }
.kanban .col.off { flex: none; min-width: 0; width: var(--ctl-h); padding: var(--sp-2) 0; cursor: pointer; color: var(--muted);
                   display: flex; flex-direction: column; align-items: center; gap: var(--sp-2); font: inherit; font-size: var(--fs-xs); }
.kanban .col.off b { color: var(--fg); font-size: var(--fs-sm); }
.kanban .col.off span { writing-mode: vertical-rl; white-space: nowrap; }
.kanban .col.off:hover { border-color: var(--accent); color: var(--fg); }
.cardk { background: var(--card); border: 1px solid var(--line); border-radius: var(--r-sm); padding: var(--sp-2);
         margin-bottom: var(--sp-2); font-size: var(--fs-sm); cursor: pointer; overflow-wrap: anywhere; }
.cardk:hover, .cardk.sel { border-color: var(--accent); }
.cardk .small { color: var(--muted); }
html.in-app .cardk { cursor: grab; } .cardk.dragging { opacity: .4; }
.kanban .over { border-color: var(--accent); background: var(--accent-soft); }
"""

# Drawer: the card from the row's hidden .card is copied into the panel; links and manual events inside the row stay clickable
_DRAWER_JS = """
(function () {
  const dr = document.getElementById('dr'), body = dr.querySelector('.body');
  let sel = null, back = null;  // back — where to return focus (a board card; otherwise the row)
  function close() {
    dr.classList.remove('open');
    if (sel) { sel.classList.remove('sel'); (back || sel).focus(); }
    document.querySelectorAll('.cardk.sel').forEach(c => c.classList.remove('sel'));
    sel = null; back = null;
  }
  function open(tr, from) {
    if (sel) sel.classList.remove('sel');
    sel = tr; back = from || null; tr.classList.add('sel');
    body.innerHTML = tr.querySelector('.card').innerHTML;
    dr.classList.add('open'); dr.querySelector('.x').focus();
  }
  window.openCard = open;  // the board opens the same card
  document.querySelector('#main tbody').addEventListener('click', e => {
    if (e.target.closest('a, .ev-edit')) return;
    const tr = e.target.closest('tr'); if (tr) open(tr);
  });
  document.querySelector('#main tbody').addEventListener('keydown', e => {
    if (e.key === 'Enter' && e.target.matches('tr')) open(e.target);
  });
  dr.querySelector('.x').addEventListener('click', close);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && dr.classList.contains('open')) close(); });
})();
"""

# Board: columns by status — best to worst; "Rejected" is hidden by default (it is the majority)
KANBAN = [(s, status_name(s)) for s in STATUS_ORDER]
KANBAN_COLLAPSED = [REJECTED]
# a card dropped into a column opens the "＋ Event" form with this kind; "Waiting" is a computed status, not an event
KANBAN_DROP = {ACTIVE: "interview", PAUSED: "paused", OFFER: "offer", DECLINED: "declined", REJECTED: "rejected"}
REMIND_DAYS = 7  # "Remind" in the card: a note a week ahead (shown in "Upcoming calls", has "📅")

# Cards come from the table rows (company, role, "stage · date"); filters and search hide rows, the board is redrawn
# after them. A folded column is a narrow strip with a counter (a click unfolds it), "‹" in the header of a visible one
# folds it; the set is kept in localStorage, an empty visible one is narrow. A click / Enter opens the same drawer.
# Dragging works only inside the frame (host exists): it opens the event form, the status itself does not change
# (it comes from mail and the log). KB — the columns from Python.
_KANBAN_JS = """
(function () {
  const kb = document.getElementById('kb'), rows = [...document.querySelectorAll('#main tbody tr')];
  const views = [...document.querySelectorAll('.views button')];
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
    set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* private mode */ } },
  };
  let folded = store.get('apps-kanban-folded', KB.collapsed), drag = null;
  if (!Array.isArray(folded)) folded = KB.collapsed;
  const esc = s => s.replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
  const cell = (tr, i) => tr.children[i].textContent.trim();
  const pill = (s, label) => `<span class="pill s-${s}">${esc(label)}</span>`;
  function card(tr) {
    const role = tr.children[1].title;
    return `<div class="cardk${tr.classList.contains('sel') ? ' sel' : ''}" tabindex="0" data-i="${rows.indexOf(tr)}"`
      + `${host ? ' draggable="true"' : ''}><b>${esc(tr.dataset.company)}</b>`
      + (role ? `<div class="small">${esc(role)}</div>` : '')
      + `<div class="small">${esc(cell(tr, 3))} · ${esc(cell(tr, 4))}</div></div>`;
  }
  function draw() {
    if (kb.hidden) return;
    const shown = rows.filter(r => !r.hidden);
    kb.innerHTML = KB.columns.map(([s, label]) => {
      const list = shown.filter(r => r.dataset.st === s), drop = KB.drop[s] ? ` data-drop="${s}"` : '';
      if (folded.includes(s)) {
        return `<button class="col off" data-unfold="${s}"${drop} title="${esc(label)}: ${list.length} — show the column">`
          + `<b>${list.length}</b><span>${esc(label)}</span></button>`;
      }
      return `<div class="col${list.length ? '' : ' empty'}"${drop}><h3>${pill(s, label)}<span class="num">${list.length}</span>`
        + `<button type="button" class="fold" data-fold="${s}" title="Fold the column" aria-label="Fold the column ${esc(label)}">‹</button></h3>`
        + list.map(card).join('') + '</div>';
    }).join('');
  }
  function setView(v) {
    // on the board the status is a column: reset a chosen status filter to "All" (its button is hidden there)
    if (v === 'board' && document.querySelector('.bar button.st.on')) document.querySelector('.bar button[data-mode="all"]').click();
    kb.hidden = v !== 'board';
    document.body.classList.toggle('kb-on', !kb.hidden);
    views.forEach(b => b.classList.toggle('on', b.dataset.view === v));
    store.set('apps-view', v);
    draw();
  }
  views.forEach(b => b.addEventListener('click', () => setView(b.dataset.view)));
  // the filters and search from _JS have already hidden the rows (their handlers are earlier)
  document.querySelectorAll('.bar button').forEach(b => b.addEventListener('click', draw));
  document.getElementById('q').addEventListener('input', draw);
  function fold(s, on) {
    folded = on ? [...folded.filter(x => x !== s), s] : folded.filter(x => x !== s);
    store.set('apps-kanban-folded', folded); draw();
  }
  kb.addEventListener('click', e => {
    const u = e.target.closest('[data-unfold]'), f = e.target.closest('[data-fold]'), c = e.target.closest('.cardk');
    if (u) fold(u.dataset.unfold, false);
    else if (f) fold(f.dataset.fold, true);
    else if (c) { openCard(rows[c.dataset.i], c); kb.querySelectorAll('.cardk.sel').forEach(x => x.classList.remove('sel')); c.classList.add('sel'); }
  });
  kb.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('.cardk')) e.target.click(); });
  if (host && host.add) {
    const clear = () => kb.querySelectorAll('.over, .dragging').forEach(x => x.classList.remove('over', 'dragging'));
    kb.addEventListener('dragstart', e => {
      const c = e.target.closest('.cardk'); if (!c) return;
      drag = rows[c.dataset.i]; c.classList.add('dragging'); e.dataTransfer.effectAllowed = 'copy';
      e.dataTransfer.setData('text/plain', drag.dataset.company);
    });
    kb.addEventListener('dragend', () => { drag = null; clear(); });
    kb.addEventListener('dragover', e => {
      const col = e.target.closest('[data-drop]');
      kb.querySelectorAll('.over').forEach(x => x !== col && x.classList.remove('over'));
      if (!col || !drag || col.dataset.drop === drag.dataset.st) return;
      e.preventDefault(); col.classList.add('over');
    });
    kb.addEventListener('drop', e => {
      const col = e.target.closest('[data-drop]');
      if (!col || !drag || col.dataset.drop === drag.dataset.st) return;
      e.preventDefault();
      host.add({ company: drag.dataset.company, kind: KB.drop[col.dataset.drop] });
      drag = null; clear();
    });
  }
  setView(store.get('apps-view', 'table') === 'board' ? 'board' : 'table');
})();
"""

# Inside the frame of the Applications page (the same address, window.jobhunterEvent exists): an applications_manual.toml
# event in "History" opens in the page's form. From disk nothing happens.
_EDIT_JS = """
const host = (() => { try { return window.parent !== window && window.parent.jobhunterEvent; } catch (e) { return null; } })();
if (host) {
  document.documentElement.classList.add('in-app');
  document.addEventListener('click', e => {
    const cal = e.target.closest('.cal-add');
    if (cal && host.calendar) {  // "📅" — a preview of the event on the page; it is created only on a button
      e.preventDefault();
      host.calendar({ company: cal.dataset.company, date: cal.dataset.date, kind: cal.dataset.kind });
      return;
    }
    const act = e.target.closest('.act');  // card buttons: a new event of the company, "Remind" — in data-days
    if (act) {
      const box = act.parentElement;
      host.add({ company: box.dataset.company, kind: act.dataset.kind, title: box.dataset.title,
                 days: +(act.dataset.days || 0), note: act.dataset.note || '' });
      return;
    }
    const ev = e.target.closest('.ev-edit');
    if (ev) host.edit({ company: ev.dataset.company, date: ev.dataset.date, kind: ev.dataset.kind });
  });
  // focus inside the frame — Esc does not reach the page: close the form through it
  document.addEventListener('keydown', e => { if (e.key === 'Escape') host.close(); });
}
"""


CALENDAR_MINUTES = 60  # default event length in the calendar — change it in Google Calendar itself


def calendar_link(company: str, event) -> str:
    """A Google Calendar template link: the user presses "Save" themselves — no OAuth and no write to the account."""
    start = event.when.astimezone(UTC)
    end = start + timedelta(minutes=CALENDAR_MINUTES)
    params = {"action": "TEMPLATE", "text": f"{company}: {event.subject}",
              "dates": f"{start:%Y%m%dT%H%M%SZ}/{end:%Y%m%dT%H%M%SZ}", "details": "job-hunter, Applications"}
    return "https://calendar.google.com/calendar/render?" + urlencode(params, quote_via=quote)


def _thread_link(address: str, thread: str) -> str:
    return f"https://mail.google.com/mail/?authuser={quote(address)}#all/{thread}"


def effective_status(app, in_applied: str, now: datetime) -> tuple[str, str]:
    """Final company status -> (status, explanation).

    🟢 in stages: a stage invitation by mail, or an interview / take-home task in applications_manual.toml;
    🟡 waiting for an answer: there was an application, no answer yet, but no more than timeout_days() have passed;
    ⏸️ on hold: the last event in applications_manual.toml is paused; silence does not turn it into a rejection;
    🟠 declined by you: the last event in applications_manual.toml is declined;
    🔴 rejected: a rejection letter, "Rejected" in applications_manual.toml, or silence longer than timeout_days().
    A rejection as the very last event outweighs a stage from the file. A new application by mail after a rejection letter is a new attempt: it waits for an answer again.
    """
    sheet = [s.strip() for s in in_applied.split(",") if s.strip()] if in_applied else []
    silent = max(0, (now - app.last.when).days)  # an event in the future (a scheduled meeting) is not silence
    if app.status == mail.OFFER:
        return OFFER, ""
    if app.status == mail.DECLINED:  # a new application or stage after declining makes the process alive again
        return DECLINED, ""
    if app.status == mail.PAUSED:  # like declined: a new application or stage lifts the pause
        return PAUSED, ""
    stage_rows = [s for s in sheet if _SHEET_STAGE_RX.search(s)]
    # company statuses have no dates, so a rejection as the very last event outweighs a stage
    if stage_rows and app.last.kind != mail.REJECTED:
        return ACTIVE, f"by applications: {stage_rows[0]}"
    rejects = [e.when for e in app.events if e.kind == mail.REJECTED]
    reapplied = bool(rejects) and any(e.kind == mail.APPLIED and e.when > max(rejects) for e in app.events)
    base, why = _base_status(app), ""
    if reapplied:
        # a new process starts with the first application after the last rejection; stages before it
        # (for example, a cancelled call about another vacancy) do not belong to it
        restart = min(e.when for e in app.events if e.kind == mail.APPLIED and e.when > max(rejects))
        dropped = _cancelled_series(app.events)
        later = [e for e in app.events if e.when > restart and e.kind == mail.INTERVIEW and e not in dropped]
        base, why = (mail.INTERVIEW if later else mail.APPLIED), "applied again after a rejection"
    elif any(_SHEET_DECLINED_RX.search(s) for s in sheet):
        return DECLINED, ""
    elif any(_SHEET_REJECTED_RX.search(s) for s in sheet):
        return REJECTED, "marked in applications_manual.toml"
    if base == mail.REJECTED:
        return REJECTED, "rejection in the correspondence"
    if silent > timeout_days():
        after = "a stage" if base == mail.INTERVIEW else "the application"
        return REJECTED, f"no answer for {silent} days after {after}"
    if base == mail.INTERVIEW:
        return ACTIVE, why
    if not why and any(_SHEET_IGNORED_RX.search(s) for s in sheet):
        why = "marked \"Ignored\""
    return WAITING, why or f"{silent} days without an answer"


class StatusIndex:
    """Application statuses by company — for marks in the vacancy report and the "📬 Applications" block.

    Built from the local mail cache and applications_manual.toml, without requests to Gmail
    (applications.py updates the cache).
    """

    NUDGE_AFTER_DAYS = 5  # longer silence after a stage — time to follow up

    def __init__(self, sheet=None):
        import json

        from . import config
        from .keys import company_key

        self._key = company_key
        messages = []
        if config.MAIL_CACHE_FILE.exists():
            messages = list(json.loads(config.MAIL_CACHE_FILE.read_text(encoding="utf-8")).values())
        apps, _ = mail.summarize(messages)
        self.now = datetime.now(UTC)
        self.items = []  # (company key, app, status, explanation)
        for app in apps:
            in_applied = sheet.company_statuses(app.company) if sheet else ""
            status, why = effective_status(app, in_applied, self.now)
            self.items.append((company_key(app.company), app, status, why))

    def lookup(self, company: str) -> str:
        """"🔴 Rejected — rejection in the correspondence, 03.09", or '' — no applications to this company."""
        key = self._key(company)
        if not key:
            return ""
        # a short name ("42") matches exactly only: by prefix it would stick to other companies
        for k, app, status, why in self.items:
            if k == key or (min(len(k), len(key)) >= 4 and (k.startswith(key) or key.startswith(k))):
                return f"{STATUS[status][0]}{f' — {why}' if why else ''}, {app.last.when:%d.%m}"
        return ""

    def digest(self) -> dict:
        """Counters by status and who it is time to follow up with."""
        nudge = []
        for _, app, status, _why in self.items:
            silent = max(0, (self.now - app.last.when).days)
            if status == ACTIVE and silent >= self.NUDGE_AFTER_DAYS:
                nudge.append((app.company, silent, app.last.subject[:90]))
        counts = {s: sum(1 for *_, st, _w in self.items if st == s) for s in STATUS}
        return {
            "nudge": sorted(nudge, key=lambda x: -x[1]), "counts": counts,
            "warning": mail.stale_warning(),
        }


def _button_class(mode: str) -> str:
    """"All" is selected at once; the status buttons are .st (CSS hides them on the board)."""
    if mode == "all":
        return " class=on"
    return ' class="st"' if mode in STATUS else ""


def _ddmm(when, today: date) -> str:
    """"04.12"; an event of another year — "04.12.25": a card may hold several years of history."""
    return f"{when.day:02}.{when.month:02}" + ("" if when.year == today.year else f".{when.year % 100:02}")


def _cv_files(cv_dir: Path) -> list[str]:
    """CVs and letters in cv_out/ (paths relative to cv_out/), newest first."""
    if not cv_dir.is_dir():
        return []
    files = [p.relative_to(cv_dir).as_posix() for p in cv_dir.rglob("*") if p.suffix in {".pdf", ".md", ".txt"}]
    return sorted(files, reverse=True)


def _company_files(company: str, files: list[str]) -> list[str]:
    """Files with the company name in the file name ("Acme Corp" -> …/Acme_Corp_Backend.pdf); up to 12."""
    key = re.sub(r"\W+", "_", company).strip("_").lower()
    if len(key) < 3:  # "42" would be found in dates and other names
        return []
    rx = re.compile(rf"(?:^|[/_]){re.escape(key)}(?:[_.]|$)")
    return [f for f in files if rx.search(f.lower())][:12]


def render(day: date, apps: list, unknown: list, address: str, sheet=None, warning: str = "",
           cv_dir: Path | None = None) -> str:
    """The Applications page; cv_dir — where to take the files for the company card from (default: the project's cv_out/)."""
    from . import config

    now = datetime.now(UTC)
    today = now.date()
    cv_files = _cv_files(cv_dir or config.ROOT / "cv_out")
    items = []
    for app in apps:
        in_applied = sheet.company_statuses(app.company) if sheet else ""
        status, why = effective_status(app, in_applied, now)
        items.append((app, in_applied, status, why))
    # groups by status (in progress → waiting → on hold → rejected), the freshest events on top inside; a click on a column sorts otherwise
    items.sort(key=lambda x: (STATUS_GROUP[x[2]], -x[0].last.when.timestamp()))
    rows, stages = [], []
    counts: dict[str, int] = {}
    again_count = 0
    stage_names = dict(FUNNEL) | {"applied": "applied"}
    late_after = 7  # "waiting for an answer" for more than a week — time to follow up (shown in yellow)
    for app, in_applied, status, why in items:
        stage = funnel_stage(app, in_applied)
        stages.append(stage)
        counts[status] = counts.get(status, 0) + 1
        role = role_of(app)
        # days of silence matter only for live processes: waiting (after timeout_days() — a rejection) and stages (follow up)
        silent = max(0, (now - app.last.when).days) if status in (ACTIVE, WAITING) else None
        # for closed ones (offer, pause, rejection) silence doesn't matter — the process length does: from the last
        # application (a repeat application is a new process; without one — from the first event) to the last event
        start = max((e.when for e in app.events if e.kind == mail.APPLIED and e.when <= app.last.when), default=app.first)
        length = None if silent is not None else max(0, (app.last.when - start).days)
        def kind_name(e):  # "stage", but a meeting cancellation letter is "cancelled"
            return "cancelled" if e.kind == mail.INTERVIEW and _CANCELLED_RX.search(e.subject) else KIND_NAMES[e.kind]
        def step(e, company_name: str = app.company) -> str:
            text = _e(kind_name(e))
            if not e.manual:
                return text
            # written by hand — in the web UI a click opens it in a form (edit, delete); from disk it is plain text
            company, raw = e.manual
            span = (f'<span class="ev-edit" data-company="{_e(company)}" data-date="{_e(raw)}" data-kind="{_e(e.kind)}" '
                    f'title="{_e(e.subject[:200])}">{text}</span>')
            if e.when <= now:
                return span
            # the future (a call, a reminder) — to the calendar with one button; for letters the date is the letter's
            # time, not the meeting's; inside the web frame — a preview and creation through the API (gcal); from disk
            # — a template, the user presses "Save" themselves
            return (f'{span} <a class="cal-add" href="{_e(calendar_link(company_name, e))}" target="_blank" '
                    f'rel="noopener" data-company="{_e(company)}" data-date="{_e(raw)}" data-kind="{_e(e.kind)}" '
                    f'title="add to Google Calendar">📅</a>')
        def entry(e) -> str:  # a timeline row: date, kind of event (meeting label), subject
            chip = (f' <span class="chip">{_e(stage_label(e.subject))}</span>'
                    if e.kind == mail.INTERVIEW and not _CANCELLED_RX.search(e.subject) else "")
            subject = (f'<a href="{_e(_thread_link(address, e.thread))}" target="_blank" rel="noopener">{_e(e.subject[:160])}</a>'
                       if e.thread else f"{_e(e.subject[:200])} <i>({_e(e.sender)})</i>")
            return f"<li><time>{_ddmm(e.when, today)}</time>{step(e)}{chip} · {subject}</li>"
        again = reapply_from(app, status, why)
        again_text = reapply_label(again, today)
        again_attr = ' data-again="1"' if again_text == "yes" else ""
        again_count += again_text == "yes"
        again_note = reapply_note(app, status, why, today)
        # notes from mail are noise in the timeline; your own notes (written by hand) stay visible so they can be fixed
        timeline = "".join(entry(e) for e in reversed(app.ordered) if e.kind != mail.OTHER or e.manual)
        files = "".join(f'<li><a href="/files/cv_out/{_e(quote(rel))}" target="_blank" rel="noopener">{_e(rel)}</a></li>'
                        for rel in _company_files(app.company, cv_files))
        # the card for the drawer: hidden in the row, copied into the right panel on a click (table search sees it)
        card = (
            f'<div class="card" hidden><h2>{_e(app.company)}</h2>'
            f'<p class="small">{f"{_e(role)} · " if role else ""}{pill(status)}{f" {_e(why)}" if why else ""}</p>'
            f'<div class="acts" data-company="{_e(app.company)}" data-title="{_e(role)}">'
            '<button class="act" data-kind="other" type="button">Note</button>'
            '<button class="act" data-kind="interview" type="button">Stage</button>'
            f'<button class="act" data-kind="other" data-days="{REMIND_DAYS}" data-note="Follow up" '
            f'type="button" title="a note {REMIND_DAYS} days ahead">Remind</button></div>'
            f'{f"<p class=again>{_e(again_note)}</p>" if again_note else ""}'
            f'<p class="small">got to: {_e(stage_names[stage])} · first event {_ddmm(app.first, today)}</p>'
            f'<h3>Timeline</h3><ol class="tl">{timeline}</ol>'
            f'<h3>Files</h3>{f"<ul class=files>{files}</ul>" if files else "<p class=small>no files in cv_out/</p>"}</div>'
        )
        late = " late" if status == WAITING and silent is not None and silent > late_after else ""
        days_td = (f'<td class="n{late}" data-sort="{silent}">{silent}</td>' if silent is not None else
                   f'<td class="n muted" data-sort="-1" title="the process took {length} days">{length}</td>')
        rows.append(
            f'<tr data-{status}="1" data-st="{status}" data-company="{_e(app.company)}"{again_attr} tabindex="0">'
            f'<td data-sort="{_e(app.company.lower())}"><b>{_e(app.company)}</b>{card}</td>'
            f'<td class="role" title="{_e(role)}">{_e(role) or "—"}</td>'
            f'<td data-sort="{STATUS_ORDER.index(status)}"{f" title={chr(34)}{_e(why)}{chr(34)}" if why else ""}>{pill(status)}</td>'
            f'<td class="muted" data-sort="{_FUNNEL_RANK[stage]}">{_e(stage_names[stage])}</td>'
            f'<td class="n" data-sort="{app.last.when:%Y%m%d%H%M}">{_ddmm(app.last.when, today)}</td>'
            f"{days_td}"
            "</tr>"
        )
    unknown_rows = [
        f'<tr><td>{_ddmm(datetime.fromtimestamp(m["date"], tz=UTC), day)}</td><td>{_e(KIND_NAMES[m["kind"]])}</td>'
        f'<td class="small">{_e(m["from"])}</td>'
        f'<td><a href="{_e(_thread_link(address, m["thread"]))}" target="_blank" rel="noopener">{_e(m["subject"][:110])}</a></td></tr>'
        for m in sorted(unknown, key=lambda m: -m["date"])
    ]
    buttons = [("all", f"All ({len(rows)})")]
    buttons += [(s, f"{status_name(s)} ({counts[s]})") for s in STATUS_ORDER if counts.get(s)]
    buttons.append(("again", f"Can reapply ({again_count})"))
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width, initial-scale=1'>",
        f"<title>Applications — {day.isoformat()}</title>{THEME_JS}<style>{_CSS}{_CSS_COLORS}</style></head><body>",
        f'<div class="warning">⚠️ {_e(warning)}</div>' if warning else "",
        # on top — conversion: how many companies got to each stage (progress and goals — on the Progress page)
        funnel_tiles(stages),
        '<div class="tools"><div class="views" role="group" aria-label="View"><button data-view="table" class="on">Table</button>'
        '<button data-view="board">Board</button></div>',
        '<div class="bar">',
        # the status buttons (.st) are hidden on the board: there the status is a column
        *(f'<button data-mode="{m}"{_button_class(m)}>{_e(t)}</button>' for m, t in buttons),
        '<input id="q" type="search" placeholder="Company or role…"><span id="count" class="count"></span></div>',
        "</div>",
        _table(["Company", "Role", "Status", "Got to", "Last event", "Days"], rows, "main", num=(4, 5)),
        '<div class="kanban fill" id="kb" hidden></div>',
        '<aside class="drawer" id="dr" aria-label="Application card"><button class="x" aria-label="Close">×</button>'
        '<div class="body"></div></aside>',
    ]
    if unknown_rows:
        parts += [
            f"<details><summary><h2>Company not identified — {len(unknown_rows)}</h2></summary>",
            '<p class="small">The letters look like an application / stage / rejection, but the company is visible neither in the sender nor in the subject. '
            "Set the name in settings.toml → [mail.company_aliases], or open the letter with the link.</p>",
            _table(["Date", "Kind", "Sender", "Subject"], unknown_rows), "</details>",
        ]
    kb = json.dumps({"columns": KANBAN, "collapsed": KANBAN_COLLAPSED, "drop": KANBAN_DROP}, ensure_ascii=False)
    parts += [f"<script>{_JS}{_EDIT_JS}{_DRAWER_JS}const KB = {kb};{_KANBAN_JS}</script></body></html>"]
    return "\n".join(parts)
