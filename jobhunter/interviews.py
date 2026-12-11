"""Meetings and hiring processes: a batch of letters about one meeting (invitation, reminder, reschedule, your own note)
is one meeting with a kind and a round number; a process with a company is its meetings, the wait after the application,
the duration and the outcome.

The kind of a meeting is `applications_report.stage_label` by the subject; the meeting dates are `gamification._dates_in`.
"""
from __future__ import annotations

import re
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import applications_report as ar, mail
from .html_report import _e, plural

SCREENING, TECH, QUESTIONNAIRE = "screening", "technical", "questionnaire"
# order in the summary; the further right in SPECIFIC, the more precise the label when a letter and a note about one
# meeting are labelled differently
KINDS = (SCREENING, QUESTIONNAIRE, "take-home", TECH, "live coding", "code review", "system design", "final")
_SPECIFIC = {SCREENING: 0, TECH: 1}  # the rest — 2: more specific than the general ones
OUTCOMES = ("offer", "rejected", "declined", "on hold", "silent", "ongoing")
_OUTCOME_OF = {mail.OFFER: "offer", mail.REJECTED: "rejected", mail.DECLINED: "declined", mail.PAUSED: "on hold"}
SILENCE_DAYS = 30  # this many days without events and future meetings — the process went quiet
DATE_BEFORE, DATE_AFTER = 30, 60  # a meeting date from the subject — within this window from the letter, else it is not a meeting date
SAME_MEETING_DAYS = 3  # the same label within — the same event (a reminder, a "done" note a day later)
RESCHEDULE_DAYS = 14  # "rescheduled" / "Updated invitation" within this of the previous letter — the same meeting
ROUND_BUCKETS = ("1", "2", "3", "4+")

_QUESTIONNAIRE_RX = re.compile(r"анкет|опросник|questionnaire", re.I)
_RESCHEDULE_RX = re.compile(r"updated invitation|reschedul|перенес|перенос", re.I)
# "rescheduled from 18.08" — an old date, the meeting is not on that day
_MOVED_FROM_RX = re.compile(
    r"(?:перенес\w*|reschedul\w*|moved)\s+(?:с|from)\s+\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?", re.I)
# calendar and mail prefixes: without them "Meeting invite: …", "Time confirmed: …", "Re: …" are one topic
_TOPIC_PREFIX_RX = re.compile(
    r"^(?:re|fwd?|meeting (?:invite|cancell?ed|reminder|updated)|time confirmed|(?:updated )?invitation|reminder|"
    r"canceled event|cancell?ed|confirmation)\s*:\s*", re.I)


@dataclass
class Meeting:
    day: date
    kind: str
    round: int = 0
    explicit: bool = True  # the kind is named in the subject; False — "screening" by default (no words about the kind)
    last_letter: date = field(default=date.min)
    letters: bool = False  # there is a letter from mail; False — only your own notes
    cancelled: bool = False  # a cancellation for this day came and nothing after it — the next booking moves it
    topic: str = ""  # subject of the meeting's letters while there are only undated letters: the day is unknown, the topic glues them


@dataclass
class Process:
    company: str
    meetings: list[Meeting]
    outcome: str
    days: int  # with an outcome — from the first meeting to it; "ongoing" — from the first meeting to today; "silent" — how long it has been quiet
    wait_days: int | None  # from the last application to the first meeting; None — no application in the history


@dataclass
class Summary:
    companies: int
    processes: int  # more than companies if there was a new application after an outcome
    meetings: int
    by_kind: dict[str, int]
    by_rounds: dict[str, int]
    by_outcome: dict[str, int]
    median_days: dict[str, int]  # outcome -> median of Process.days
    median_wait: int | None


def _local(e: mail.Event) -> date:
    from .gamification import local_day  # gamification imports this module — a cycle
    return local_day(e.when)


def _meeting_day(subject: str, letter: date) -> tuple[date, bool]:
    """(the meeting day, whether it is in the subject): the last date in the subject within the window from the letter
    ("moved from 16.11 to 25.11" -> 25.11), else the letter's day."""
    from .gamification import _dates_in
    near = [d for d in _dates_in(_MOVED_FROM_RX.sub(" ", subject), letter)
            if letter - timedelta(days=DATE_BEFORE) <= d <= letter + timedelta(days=DATE_AFTER)]
    return (max(near), True) if near else (letter, False)


def _kind(subject: str) -> tuple[str, bool]:
    if _QUESTIONNAIRE_RX.search(subject):
        return QUESTIONNAIRE, True
    label = ar.stage_label(subject)
    return label, label != SCREENING or bool(ar._SCREEN_RX.search(subject))


def _distinct(a: str, a_explicit: bool, b: str, b_explicit: bool) -> bool:
    """Two explicitly named meetings of different kinds are different, even on one day (an HR screening and a take-home).
    The general "technical" does not count: the letter "Technical Interview" and the note "final tech interview" are
    one meeting."""
    return a != b and a_explicit and b_explicit and TECH not in (a, b)


@dataclass
class _Letter:
    """A letter or a note about a meeting: the meeting day, the kind and where it came from."""
    day: date
    dated: bool  # the day comes from the subject, not the letter's day
    kind: str
    explicit: bool
    letter: date  # the day of the letter (of the note)
    subject: str
    note: bool  # your own note from applications_manual.toml

    @property
    def topic(self) -> str:
        """The subject without prefixes — for a mail letter with no date; otherwise empty."""
        if self.dated or self.note:
            return ""
        subject = self.subject.strip()
        while (stripped := _TOPIC_PREFIX_RX.sub("", subject, count=1)) != subject:
            subject = stripped
        return subject.casefold()


def _same(m: Meeting, e: _Letter) -> bool:
    if m.topic and m.topic == e.topic:  # an invitation, a cancellation, a new invitation and "Time confirmed" without a date
        return True
    if m.day == e.day:
        return not _distinct(m.kind, m.explicit, e.kind, e.explicit)
    # a new booking before the planned meeting is a reschedule (cancelled on 12.11 and booked 16.11 the same day)
    if e.dated and e.letter <= min(m.day, e.day) and (
            (e.letter < m.day and m.kind == e.kind)
            or (m.cancelled and not _distinct(m.kind, m.explicit, e.kind, e.explicit))):
        return True
    if m.kind != e.kind:
        return False
    # your own notes for different days are different meetings: the window is for letters (a reminder, an invitation, a "done" note)
    window = m.letters or not e.note
    if not e.dated:  # "Details and Setup Instructions" without a date — about the nearest meeting of the same kind
        return window and -SAME_MEETING_DAYS <= (m.day - e.letter).days <= RESCHEDULE_DAYS
    near = window and abs((m.day - e.day).days) <= SAME_MEETING_DAYS
    return near or (bool(_RESCHEDULE_RX.search(e.subject)) and (e.letter - m.last_letter).days <= RESCHEDULE_DAYS)


def _merge(into: Meeting, m: Meeting) -> None:
    if _SPECIFIC.get(m.kind, 2) > _SPECIFIC.get(into.kind, 2):
        into.kind = m.kind
    into.explicit = into.explicit or m.explicit
    into.letters = into.letters or m.letters


def meetings(app: mail.Application) -> list[Meeting]:
    """Meetings with the company in order, with the round number; cancelled series of letters do not count."""
    cancelled = ar._cancelled_series(app.events)
    out: list[Meeting] = []
    for ev in app.ordered:
        if ev in cancelled:
            continue
        if not (ev.kind == mail.INTERVIEW or (ev.kind == mail.OTHER and _QUESTIONNAIRE_RX.search(ev.subject))):
            continue
        letter = _local(ev)
        e = _Letter(*_meeting_day(ev.subject, letter), *_kind(ev.subject), letter, ev.subject, not ev.thread)
        if ar._CANCELLED_RX.search(ev.subject):  # a cancellation is not a meeting, but the next booking moves the cancelled one
            for planned in out:
                planned.cancelled = planned.cancelled or (planned.day == e.day and e.letter <= planned.day) or (
                    bool(planned.topic) and planned.topic == e.topic)
            continue
        m = next((m for m in out if _same(m, e)), None)
        if m is None:
            # a letter with no meeting date and no kind ("Business Opportunity", "Shortlisted") is not a meeting itself
            if e.note or e.dated or e.explicit:
                out.append(Meeting(e.day, e.kind, explicit=e.explicit, last_letter=letter, letters=not e.note,
                                   topic=e.topic))
            continue
        if e.dated:  # letters come in order: the date from the last one is the meeting (a reschedule)
            m.day = e.day
        if not e.topic:  # a date or a note — the meeting day is known, the topic no longer glues
            m.topic = ""
        elif m.topic:  # only undated letters about the meeting — its day is the closest to the last one
            m.day = e.letter
        _merge(m, Meeting(e.day, e.kind, explicit=e.explicit, letters=not e.note))
        m.cancelled = False
        m.last_letter = letter
    out.sort(key=lambda m: m.day)
    folded: list[Meeting] = []  # a reschedule may have brought two meetings onto one day
    for m in out:
        prev = next((p for p in folded if p.day == m.day and not _distinct(p.kind, p.explicit, m.kind, m.explicit)),
                    None)
        if prev is None:
            folded.append(m)
        else:
            _merge(prev, m)
    out = folded
    for i, m in enumerate(out):
        if i and m.kind == SCREENING and not m.explicit:  # "Invitation: Alex and Bob" after a screening is no longer a screening
            m.kind = TECH
        m.round = i + 1
    return out


def processes(app: mail.Application, today: date) -> list[Process]:
    """Processes with a company: an outcome (rejected, declined, on hold, offer), and a new application after it is a new
    process with its own rounds, wait and outcome."""
    parts: list[list[mail.Event]] = [[]]
    ended = False
    for e in app.ordered:
        if e.kind == mail.APPLIED and ended:
            parts.append([])
            ended = False
        parts[-1].append(e)
        ended = ended or e.kind in _OUTCOME_OF
    return [p for part in parts if (p := process(mail.Application(app.company, part), today))]


def process(app: mail.Application, today: date) -> Process | None:
    """A process with the company by meetings (all events are one process; `processes` splits them); None — no meetings."""
    found = meetings(app)
    if not found:
        return None
    first, last_meeting = found[0].day, found[-1].day
    applied = [_local(e) for e in app.events if e.kind == mail.APPLIED and _local(e) <= first]
    wait = (first - max(applied)).days if applied else None
    final = [e for e in app.ordered if e.kind in _OUTCOME_OF]
    if final and _local(final[-1]) >= first:
        end, outcome = _local(final[-1]), _OUTCOME_OF[final[-1].kind]
    else:
        end = max(last_meeting, _local(app.last))
        quiet = (today - end).days
        outcome = "silent" if quiet > SILENCE_DAYS else "ongoing"
        return Process(app.company, found, outcome, quiet if outcome == "silent" else max((today - first).days, 0), wait)
    return Process(app.company, found, outcome, (end - first).days, wait)


def _rounds_bucket(n: int) -> str:
    return ROUND_BUCKETS[min(n, len(ROUND_BUCKETS)) - 1]


def summary(processes: list[Process]) -> Summary:
    by_kind: dict[str, int] = {}
    for k in KINDS:
        n = sum(m.kind == k for p in processes for m in p.meetings)
        if n:
            by_kind[k] = n
    by_rounds = dict.fromkeys(ROUND_BUCKETS, 0)
    for p in processes:
        by_rounds[_rounds_bucket(len(p.meetings))] += 1
    by_outcome = {o: n for o in OUTCOMES if (n := sum(p.outcome == o for p in processes))}
    median_days = {o: round(statistics.median(p.days for p in processes if p.outcome == o)) for o in by_outcome}
    waits = [p.wait_days for p in processes if p.wait_days is not None]
    return Summary(len({p.company for p in processes}), len(processes), sum(len(p.meetings) for p in processes), by_kind, by_rounds, by_outcome,
                   median_days, round(statistics.median(waits)) if waits else None)


def html(processes: list[Process]) -> str:
    """The "Interviews" section of the search analytics: three rings (kinds of meetings, rounds, outcomes) and companies by chain."""
    if not processes:
        return ""
    s = summary(processes)
    wait = (f"<div class='iv-stat'><b>{s.median_wait}</b><span>{plural(s.median_wait, 'day').split(' ', 1)[1]}"
            " from application to the first meeting, median</span></div>") if s.median_wait is not None else ""
    head = ("<h2>Interviews</h2><div class='iv-stats'>"
            f"<div class='iv-stat'><b>{s.meetings}</b><span>meetings</span></div>"
            f"<div class='iv-stat'><b>{s.companies}</b><span>companies with at least one meeting</span></div>{wait}</div>")

    kinds = [_Part(k, n, *_KIND_STYLE[k], "") for k, n in s.by_kind.items()]
    rounds = [_Part(f"{b} {'round' if b == '1' else 'rounds'}", n, "var(--accent)", op, "")
              for (b, n), op in zip(s.by_rounds.items(), (0.35, 0.55, 0.78, 1.0), strict=True) if n]
    outcomes = [_Part(o, n, _OUTCOME_COLOR[o], 1.0, _OUTCOME_NOTE.get(o, "in {}").format(
                    plural(s.median_days[o], 'day')))
                for o, n in s.by_outcome.items()]
    charts = (_chart("Meetings by kind", kinds, s.meetings, "meetings")
              + _chart("Rounds per process", rounds, s.processes, "processes")
              + _chart("How it ended", outcomes, s.processes, "processes"))
    rows = "".join(
        f"<tr><td>{_e(p.company)}</td><td>{_e(p.outcome)}</td><td class=n>{p.days}</td>"
        f"<td>{_e(' → '.join(f'{m.kind} {m.day:%d.%m}' for m in p.meetings))}</td></tr>"
        for p in sorted(processes, key=lambda p: (-len(p.meetings), p.company)))
    companies = ("<details class='iv-companies'><summary>By company</summary><table class='fit-out'><thead><tr>"
                 "<th>company</th><th>outcome</th><th class=n>days</th><th>meetings</th></tr></thead>"
                 f"<tbody>{rows}</tbody></table></details>")
    note = ("<div class='small'>Letters about one meeting (an invitation, a reminder, a reschedule, a note) are one meeting; "
            "a letter with no meeting date and no kind is not a meeting itself. A rejection followed by a new application "
            "to the same company is a new process. Under an outcome is the median: \"in N days\" — from the first "
            "meeting to the outcome, \"ongoing for\" — from the first meeting to today, \"silent for\" — since the last "
            f"letter or meeting; \"silent\" means more than {SILENCE_DAYS} days without letters. A meeting with no kind in the "
            "subject after a screening counts as technical; fix the kind with your own note in the log.</div>")
    return f"{head}<div class='iv-charts'>{charts}</div>{companies}{note}"


@dataclass
class _Part:
    label: str
    n: int
    color: str  # a CSS colour from tokens.css
    opacity: float  # a step of one colour for ordinal shares (rounds)
    note: str  # a small line under the label


# kind of meeting -> (colour, step): a family is one colour (technical — accent; selection before the technical stage —
# screening, questionnaire, take-home — warn), the kind is a step, so eight sectors read as four groups and every kind
# is still visible separately
_KIND_STYLE: dict[str, tuple[str, float]] = {
    SCREENING: ("var(--warn)", 1.0), QUESTIONNAIRE: ("var(--warn)", 0.7), "take-home": ("var(--warn)", 0.45),
    TECH: ("var(--accent)", 1.0), "live coding": ("var(--accent)", 0.78), "code review": ("var(--accent)", 0.58),
    "system design": ("var(--accent)", 0.4),
    "final": ("var(--ok)", 1.0),
}
# the note under an outcome in the legend; {} — the median of Process.days in words ("6 days")
_OUTCOME_NOTE = {"ongoing": "ongoing for {}", "silent": "silent for {}"}
_OUTCOME_COLOR = {"offer": "var(--ok)", "rejected": "var(--bad)", "declined": "var(--warn)",
                  "on hold": "var(--info)", "silent": "var(--muted)", "ongoing": "var(--accent)"}
_R, _W, _GAP = 40.0, 14.0, 1.5  # radius, ring thickness, gap between sectors (in viewBox 100×100 units)


def _ring(parts: list[_Part], total: int, unit: str) -> str:
    import math
    length = 2 * math.pi * _R
    gap = _GAP if len(parts) > 1 else 0.0
    arcs, start = [], 0.0
    for p in parts:
        arc = length * p.n / total
        pct = round(100 * p.n / total)
        arcs.append(
            f"<circle r='{_R}' cx='50' cy='50' fill='none' stroke='{p.color}' stroke-opacity='{p.opacity}' "
            f"stroke-width='{_W}' stroke-dasharray='{max(arc - gap, 0.5):.2f} {length:.2f}' "
            f"stroke-dashoffset='{-start:.2f}'><title>{_e(p.label)}: {p.n} ({pct}%)</title></circle>")
        start += arc
    return (f"<svg viewBox='0 0 100 100' class='iv-ring' role='img' aria-label='{_e(unit)}: {total}'>"
            f"<circle r='{_R}' cx='50' cy='50' fill='none' stroke='var(--line)' stroke-width='{_W}'/>"
            f"<g transform='rotate(-90 50 50)'>{''.join(arcs)}</g>"
            f"<text x='50' y='50' class='iv-total'>{total}</text>"
            f"<text x='50' y='63' class='iv-unit'>{_e(unit)}</text></svg>")


def _chart(title: str, parts: list[_Part], total: int, unit: str) -> str:
    if not parts or not total:
        return ""
    legend = "".join(
        f"<li><i style='background:{p.color};opacity:{p.opacity}'></i><span class='iv-l'>{_e(p.label)}</span>"
        f"<b>{p.n}</b><span class='iv-pct'>{round(100 * p.n / total)}%</span>"
        + (f"<div class='small'>{_e(p.note)}</div>" if p.note else "") + "</li>"
        for p in parts)
    return (f"<figure class='iv-chart'><figcaption>{_e(title)}</figcaption>{_ring(parts, total, unit)}"
            f"<ul class='iv-legend'>{legend}</ul></figure>")


CSS = """
/* "Interviews" in the search analytics: three numbers, three rings with a legend, companies folded */
.iv-stats { display: flex; flex-wrap: wrap; gap: var(--sp-5); margin: var(--sp-2) 0 var(--sp-3); }
.iv-stat { display: flex; align-items: baseline; gap: var(--sp-2); }
.iv-stat b { font-size: 1.6em; font-variant-numeric: tabular-nums; }
.iv-stat span { color: var(--muted); font-size: var(--fs-sm); }
.iv-charts { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: var(--sp-5) var(--sp-6); align-items: start; }
.iv-chart { margin: 0; display: grid; grid-template-columns: 120px minmax(0, 240px); grid-template-rows: auto 1fr; column-gap: var(--sp-4); gap: var(--sp-3); align-items: start; }
.iv-chart figcaption { grid-column: 1 / -1; color: var(--muted); font-size: var(--fs-sm); font-weight: var(--fw-medium); }
.iv-ring { width: 120px; height: 120px; }
.iv-ring circle[stroke-dasharray] { cursor: default; }
.iv-ring circle[stroke-dasharray]:hover { stroke-width: 17; }
.iv-total { text-anchor: middle; fill: var(--fg); font-size: 22px; font-weight: 600; }
.iv-unit { text-anchor: middle; fill: var(--muted); font-size: 9px; }
.iv-legend { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: var(--sp-1);
             font-size: var(--fs-sm); }
.iv-legend li { display: grid; grid-template-columns: 10px 1fr auto 3.2em; gap: var(--sp-2); align-items: baseline; }
.iv-legend i { width: 10px; height: 10px; border-radius: 3px; display: inline-block; }
.iv-legend b { font-variant-numeric: tabular-nums; }
.iv-legend .iv-pct { color: var(--muted); text-align: right; font-variant-numeric: tabular-nums; }
.iv-legend .small { grid-column: 2 / -1; margin-top: -2px; }
details.iv-companies { margin: var(--sp-3) 0 var(--sp-2); }
details.iv-companies summary { cursor: pointer; color: var(--accent); }
/* sections of the search analytics — separate cards, not one strip */
.an-card { border: 1px solid var(--line); border-radius: var(--r-md); padding: var(--sp-4); margin-top: var(--sp-4); }
details.game.more .an-card h2 { margin-top: 0; }
"""
