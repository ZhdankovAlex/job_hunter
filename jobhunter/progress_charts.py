"""Charts of the Progress page: events by day (applications, stages, correspondence, rejections), the activity map
(squares) and the "from application to rejection" histogram.

The data (daily, hex_grid, hex_summary) is kept apart from the markup, so tests can check it. The browser draws the
daily chart (SVG + a little JS) from JSON embedded in the page — that is how the 30/90-day switch, the filters and
the tooltip work; the map is ready-made SVG. Colors are tokens.css variables only, no external libraries:
a page from reports/ opens without the server too.
"""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from .html_report import _e, plural, short

if TYPE_CHECKING:
    from .gamification import Ledger

# chart series: Ledger book, label, color — the semantic UI colors from tokens.css, like the statuses on
# Applications. The order is bottom to top in a stack
SERIES = (
    ("applies", "Applications", "--accent"),
    ("stages", "Stages and calls", "--ok"),
    ("messages", "Correspondence", "--warn"),
    ("rejects", "Rejections", "--bad"),
)
PERIODS = (30, 90)
YEAR_WEEKS = 53  # the activity map covers a year
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def daily(led: Ledger, today: date, days: int) -> list[dict[str, Any]]:
    """Events by day over `days` days up to today inclusive: {"d": "2026-11-25", "applies": 2, …}.

    One company on one day counts once in each series (as in Ledger).
    """
    start = today - timedelta(days=days - 1)
    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        out.append({"d": d.isoformat(), **{k: len(getattr(led, k).get(d, ())) for k, _, _ in SERIES}})
    return out


LAG_BUCKETS = ((0, 3), (4, 7), (8, 14), (15, 21), (22, None))  # days from application to rejection; None — no upper bound


def reject_lags(led: Ledger) -> list[int]:
    """Days from application to rejection — one per rejection in the book.

    Counted from the last application to the same company no later than the rejection day (a repeat application after
    a rejection is another story); a rejection without an application in the book is skipped.
    """
    applied: dict[str, list[date]] = {}
    for d, names in led.applies.items():
        for n in names:
            applied.setdefault(n, []).append(d)
    out = []
    for d, names in led.rejects.items():
        for n in names:
            before = [a for a in applied.get(n, ()) if a <= d]
            if before:
                out.append((d - max(before)).days)
    return out


def lag_buckets(lags: list[int]) -> list[tuple[str, int]]:
    """The reject_lags histogram: (bucket label, how many rejections) by LAG_BUCKETS."""
    return [(f"{lo}+" if hi is None else f"{lo}–{hi}", sum(lo <= x and (hi is None or x <= hi) for x in lags))
            for lo, hi in LAG_BUCKETS]


def first_day(led: Ledger) -> date | None:
    """The first day with any event — the start of "all time" in "Trends"."""
    days = [d for k, _, _ in SERIES for d, names in getattr(led, k).items() if names]
    return min(days) if days else None


def all_time(rows: list[dict[str, Any]]) -> int:
    """How many of the last days of rows the history takes from the first event (0 — no events)."""
    for i, r in enumerate(rows):
        if any(r[k] for k, _, _ in SERIES):
            return len(rows) - i
    return 0


def trend_periods(rows: list[dict[str, Any]]) -> list[int]:
    """The period buttons: PERIODS and, if the search is longer than the longest one, "all time" (from the first event)."""
    span = all_time(rows)
    return [*PERIODS, span] if span > max(PERIODS) else list(PERIODS)


def applied_companies(led: Ledger, today: date, periods: list[int]) -> dict[str, int]:
    """Period -> how many distinct companies got an application: on Applications one company on different days is several units."""
    return {str(p): len({n for d, names in led.applies.items() if (today - d).days < p for n in names})
            for p in periods}


def period_totals(rows: list[dict[str, Any]], period: int) -> dict[str, tuple[int, int]]:
    """Series -> (sum over the last `period` days, sum over the `period` days before them)."""
    now, before = rows[-period:], rows[-2 * period:-period]
    return {k: (sum(r[k] for r in now), sum(r[k] for r in before)) for k, _, _ in SERIES}


@dataclass
class HexDay:
    day: date
    applies: int = 0
    stages: int = 0
    pings: int = 0

    @property
    def n(self) -> int:
        """Actions per day — as in the streak: applications, stages, own pings (a rejection or someone else's letter isn't our action)."""
        return self.applies + self.stages + self.pings


def hex_grid(led: Ledger, today: date, weeks: int = YEAR_WEEKS) -> list[list[HexDay | None]]:
    """Weeks (columns, oldest on the left) × days Mon–Sun; None — the day hasn't come yet."""
    start = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks - 1)
    grid: list[list[HexDay | None]] = []
    for w in range(weeks):
        col: list[HexDay | None] = []
        for i in range(7):
            d = start + timedelta(days=w * 7 + i)
            col.append(None if d > today else HexDay(d, len(led.applies.get(d, ())), len(led.stages.get(d, ())),
                                                     len(led.pings.get(d, ()))))
        grid.append(col)
    return grid


@dataclass
class HexSummary:
    active: int  # days with at least one action
    elapsed: int  # days in the map up to today inclusive
    busiest: HexDay | None
    per_active: float  # actions per active day on average
    total: int = field(default=0)


def hex_summary(grid: list[list[HexDay | None]], since: date | None = None) -> HexSummary:
    """The map summary; since — count only days from this date (a "Trends" period, not the map's whole weeks)."""
    days = [c for col in grid for c in col if c is not None and (since is None or c.day >= since)]
    active = [c for c in days if c.n]
    total = sum(c.n for c in active)
    busiest = max(active, key=lambda c: (c.n, c.day), default=None)
    return HexSummary(len(active), len(days), busiest, total / len(active) if active else 0.0, total)


def cuts(grid: list[list[HexDay | None]]) -> tuple[int, int, int]:
    """Upper bounds of levels 1–3 — quartiles of the map's active days: everyone has their own pace, so at 20 actions
    a day the map doesn't "burn out" into one bright level, and at 1–2 it doesn't stay pale."""
    vals = sorted(c.n for col in grid for c in col if c is not None and c.n)
    if not vals:
        return 1, 2, 3
    q1, q2, q3 = (vals[min(len(vals) - 1, len(vals) * k // 4)] for k in (1, 2, 3))
    return q1, q2, q3


def level(n: int, bounds: tuple[int, int, int]) -> int:
    """Color level 0–4: 0 — no actions, then by quartiles (cuts)."""
    return 0 if n == 0 else 1 + sum(n > b for b in bounds)


# --- markup ---------------------------------------------------------------------------------

CSS = """
/* daily chart */
.game.trend .head { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-3);
                    flex-wrap: wrap; margin-bottom: var(--sp-3); }
.game.trend .head h2 { margin: 0 auto 0 0; }
.seg { display: inline-flex; padding: 2px; gap: 2px; background: var(--chip); border-radius: var(--r-md); }
.seg button { height: var(--ctl-h-sm); padding: 0 var(--sp-3); border: 0; border-radius: var(--r-sm); background: none;
              color: var(--muted); font: inherit; font-size: var(--fs-sm); cursor: pointer; }
.seg button.on { background: var(--card); color: var(--fg); box-shadow: var(--sh-2); }
.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: var(--sp-2);
        margin-bottom: var(--sp-3); }
.kpi { text-align: left; font: inherit; color: var(--fg); cursor: pointer; padding: var(--sp-2) var(--sp-3);
       border: 1px solid var(--line); border-radius: var(--r-md); background: none; }
.kpi:hover { border-color: var(--c, var(--accent)); }
.kpi[aria-pressed="false"] { opacity: .45; }
.kpi .name { font-size: var(--fs-sm); color: var(--muted); display: flex; align-items: center; gap: var(--sp-2); }
.kpi .dot { width: 8px; height: 8px; border-radius: var(--r-pill); background: var(--c, var(--accent)); }
.kpi .v { font-size: var(--fs-xl); font-weight: var(--fw-bold); font-variant-numeric: tabular-nums; }
.kpi .delta { display: block; font-size: var(--fs-xs); color: var(--muted); }
.kpi .sub { display: block; font-size: var(--fs-xs); color: var(--muted); }
.chart { position: relative; min-height: 240px; }
.chart svg { display: block; overflow: visible; }
.chart .ax { font-size: var(--fs-xs); fill: var(--muted); font-family: var(--font-mono); }
.chart .grid { stroke: var(--line); stroke-dasharray: 2 4; }
.chart .col-hl { fill: var(--chip); }
.chart .empty { font-size: var(--fs-sm); fill: var(--muted); }
.chart-tip { position: absolute; top: 0; pointer-events: none; background: var(--card); border: 1px solid var(--line);
             border-radius: var(--r-md); box-shadow: var(--sh-2); padding: var(--sp-2) var(--sp-3); font-size: var(--fs-sm);
             white-space: nowrap; z-index: 2; }
.chart-tip .row { display: flex; align-items: center; gap: var(--sp-2); }
.chart-tip .row b { margin-left: auto; padding-left: var(--sp-3); font-variant-numeric: tabular-nums; }
.chart-tip .dot { width: 8px; height: 8px; border-radius: var(--r-pill); background: var(--c, var(--accent)); }
/* the year activity map: the full block width, the SVG stretches to the width */
.hexmap { position: relative; }
.hexmap svg { width: 100%; height: auto; display: block; }
.hexmap .ax { font-size: var(--fs-xs); fill: var(--muted); font-family: var(--font-mono); }
.year-foot { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: var(--sp-2);
             margin-top: var(--sp-2); }
/* levels are shades of one --accent and read by saturation, so hover leaves the fill alone and draws only an
   outline; today is a dashed outline */
.sq { fill: var(--chip); }
.sq.h1 { fill: color-mix(in srgb, var(--accent) 25%, var(--chip)); }
.sq.h2 { fill: color-mix(in srgb, var(--accent) 50%, var(--chip)); }
.sq.h3 { fill: color-mix(in srgb, var(--accent) 75%, var(--chip)); }
.sq.h4 { fill: var(--accent); }
.sq.today { stroke: var(--fg); stroke-width: 1.5; stroke-dasharray: 3 2; }
.hexmap rect[data-t]:hover { stroke: var(--fg); stroke-width: 2; stroke-dasharray: none; }
.hex-legend { display: flex; align-items: center; gap: 3px;
              font-size: var(--fs-xs); color: var(--muted); margin-top: var(--sp-1); }
.hex-legend svg { width: 12px; height: 12px; }
/* "Search analytics" is collapsed by default, like in the prototype; inside — "From application to rejection" */
details.game.more > summary { cursor: pointer; list-style: none; display: flex; align-items: center; gap: var(--sp-2);
                              color: var(--fg); }
details.game.more > summary::-webkit-details-marker { display: none; }
details.game.more > summary::before { content: "›"; color: var(--muted); transition: transform .15s; }
details.game.more[open] > summary::before { transform: rotate(90deg); }
details.game.more[open] > summary { margin-bottom: var(--sp-3); }
.lag-kpis { display: flex; flex-wrap: wrap; gap: var(--sp-6); margin-bottom: var(--sp-3); }
.lag-kpis .kpi-l { font-size: var(--fs-xs); color: var(--muted); }
.lag-kpis .kpi-v { font-size: var(--fs-xl); font-weight: var(--fw-bold); font-variant-numeric: tabular-nums; }
.lag-bars { display: grid; grid-template-columns: repeat(5, 1fr); gap: var(--sp-6); align-items: end; height: 150px;
            padding: 0 var(--sp-5); }
.lag-bars .col { display: flex; flex-direction: column; justify-content: flex-end; align-items: center; height: 100%;
                 gap: var(--sp-1); }
.lag-bars .n { font-size: var(--fs-xs); color: var(--fg); font-variant-numeric: tabular-nums; }
.lag-bars .bar { width: 100%; height: calc(var(--n, 0) * 100%); min-height: 2px; border-radius: var(--r-sm);
                 background: var(--muted); opacity: .45; }
.lag-bars .lbl { font-size: var(--fs-xs); color: var(--muted); }
"""

# The daily chart: stacked columns — a day's count is a whole number and there is nothing between days, so no
# smoothing (a curve would draw "half a day" and plateaus where one kind of event gave way to another). The fill is
# a flat series color. Tiles on top are the period sums and the series filter; the tooltip shows the
# numbers of the day under the cursor.
SCRIPT = """<script>
(() => {
const root = document.getElementById('trend'); if (!root) return;
const data = JSON.parse(document.getElementById('trend-data').textContent);
const box = root.querySelector('.chart'), tip = root.querySelector('.chart-tip');
const NS = 'http://www.w3.org/2000/svg', WD = ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
const MON = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const el = (n, a, p) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]);
  if (p) p.appendChild(e); return e; };
const md = iso => MON[+iso.slice(5, 7) - 1] + ' ' + (+iso.slice(8, 10));
let period = data.periods[0], share = false; const on = new Set(data.series.map(s => s.k));
function kpis() {
  const rows = data.days.slice(-period), prev = data.days.slice(-2 * period, -period);
  root.querySelectorAll('.kpi').forEach(b => {
    const k = b.dataset.k, v = rows.reduce((a, r) => a + r[k], 0), p = prev.reduce((a, r) => a + r[k], 0);
    b.querySelector('.v').textContent = v;
    const d = b.querySelector('.delta');
    d.textContent = prev.length < period ? ''
      : (v > p ? '+' + (v - p) : v < p ? '−' + (p - v) : '±0') + ' vs previous ' + period + ' days';
    d.title = prev.length < period ? '' : 'previous ' + period + ' days: ' + p;
    b.setAttribute('aria-pressed', on.has(k));
    const s = b.querySelector('.sub'), c = data.companies[period];  // applications on different days — one company
    if (s) s.textContent = c == null ? '' : 'to ' + c + (c === 1 ? ' company' : ' companies');
  });
}
function draw() {
  const W = Math.max(320, box.clientWidth), H = 240, L = 30, R = 4, T = 12, B = 26;
  const rows = data.days.slice(-period), keys = data.series.filter(s => on.has(s.k));
  const tot = rows.map(r => keys.reduce((a, s) => a + r[s.k], 0));
  const peak = Math.max(0, ...tot);
  // "Shares": every day is 100%, a layer's height is its share among the enabled series
  const part = (i, v) => share ? (tot[i] ? 100 * v / tot[i] : 0) : v;
  const step = share ? 25 : [1, 2, 5, 10, 20, 50, 100].find(x => peak / x <= 4) || 100;
  const top = share ? 100 : Math.max(step, Math.ceil(peak / step) * step);
  const slot = (W - L - R) / rows.length, bw = Math.max(2, Math.min(28, slot * .72));
  const cx = i => L + slot * (i + .5), y = v => T + (H - T - B) * (1 - v / top);
  const svg = box.querySelector('svg'); svg.replaceChildren();
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('width', W); svg.setAttribute('height', H);
  const hl = el('rect', {class: 'col-hl', y: T, height: H - T - B, width: slot, rx: 4, visibility: 'hidden'}, svg);
  for (let v = 0; v <= top; v += step) {
    el('line', {class: 'grid', x1: L, x2: W - R, y1: y(v), y2: y(v)}, svg);
    el('text', {class: 'ax', x: L - 6, y: y(v) + 4, 'text-anchor': 'end'}, svg).textContent = share ? v + '%' : v;
  }
  const every = Math.ceil(rows.length / 6);
  for (let i = rows.length - 1; i >= 0; i -= every)
    el('text', {class: 'ax', x: cx(i), y: H - 6, 'text-anchor': i === rows.length - 1 ? 'end' : 'middle'}, svg)
      .textContent = md(rows[i].d);
  if (!peak) {
    el('text', {class: 'empty', x: (L + W - R) / 2, y: (T + H - B) / 2, 'text-anchor': 'middle'}, svg)
      .textContent = 'No events in ' + period + ' days';
  }
  const gap = bw > 6 ? 1 : 0;  // a thin gap between the layers of a column
  rows.forEach((r, i) => {
    let base = 0;
    for (const s of keys) {
      const v = part(i, r[s.k]); if (!v) continue;
      const y0 = y(base), y1 = y(base + v);
      el('rect', {x: cx(i) - bw / 2, y: y1, width: bw, height: Math.max(1, y0 - y1 - gap), rx: Math.min(3, bw / 4),
                  style: `fill:var(${s.c})`}, svg);
      base += v;
    }
  });
  const hit = el('rect', {x: L, y: 0, width: W - L - R, height: H, fill: 'transparent'}, svg);
  hit.addEventListener('mousemove', ev => {
    const r = svg.getBoundingClientRect();
    const i = Math.max(0, Math.min(rows.length - 1, Math.floor((ev.clientX - r.left - L) / slot))), row = rows[i];
    hl.setAttribute('x', L + slot * i); hl.setAttribute('visibility', 'visible');
    const wd = WD[new Date(row.d + 'T12:00').getDay()];
    tip.innerHTML = `<div><b>${wd} ${md(row.d)}</b> · total ${tot[i]}</div>` + keys.slice().reverse().map(s =>
      `<div class="row"><span class="dot" style="--c:var(${s.c})"></span>${s.name}<b>${row[s.k]}`
      + (share && tot[i] ? ` · ${Math.round(100 * row[s.k] / tot[i])}%` : '') + '</b></div>').join('');
    tip.hidden = false;
    const xi = cx(i), left = xi + 14 + tip.offsetWidth > W ? xi - 14 - tip.offsetWidth : xi + 14;
    tip.style.left = left + 'px'; tip.style.top = T + 'px';
  });
  hit.addEventListener('mouseleave', () => { hl.setAttribute('visibility', 'hidden'); tip.hidden = true; });
}
root.querySelectorAll('.seg button[data-m]').forEach(b => b.addEventListener('click', () => {
  share = b.dataset.m === 'share'; root.querySelectorAll('.seg button[data-m]').forEach(x => x.classList.toggle('on', x === b));
  draw();
}));
root.querySelectorAll('.seg button[data-p]').forEach(b => b.addEventListener('click', () => {
  period = +b.dataset.p; root.querySelectorAll('.seg button[data-p]').forEach(x => x.classList.toggle('on', x === b));
  kpis(); draw();
}));
root.querySelectorAll('.kpi').forEach(b => b.addEventListener('click', () => {
  const k = b.dataset.k; if (on.has(k) && on.size > 1) on.delete(k); else on.add(k);
  kpis(); draw();
}));
kpis(); draw();
let wait; addEventListener('resize', () => { clearTimeout(wait); wait = setTimeout(draw, 100); });
})();
(() => {  // the map tooltip: the same card as the chart's
  document.querySelectorAll('.hexmap').forEach(map => {  // each period has its own map
  const tip = map.querySelector('.chart-tip');
  map.addEventListener('mouseover', ev => {
    const h = ev.target.closest('[data-t]'); if (!h) { tip.hidden = true; return; }
    tip.textContent = h.dataset.t; tip.hidden = false;
    const m = map.getBoundingClientRect(), r = h.getBoundingClientRect();
    tip.style.left = Math.min(r.left - m.left, m.width - tip.offsetWidth) + 'px';
    tip.style.top = (r.top - m.top - tip.offsetHeight - 6) + 'px';
  });
  map.addEventListener('mouseleave', () => { tip.hidden = true; });
  });
})();
</script>"""


def _json(data: Any) -> str:
    """JSON inside <script>: "</" must not close the tag."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def trend_html(rows: list[dict[str, Any]], companies: dict[str, int] | None = None) -> str:
    """The Trends block: filter tiles with sums, the period switch, room for the chart. rows — at least 2 × max(PERIODS), the whole history for a long search."""
    first = PERIODS[0]
    totals = period_totals(rows, first)
    periods = trend_periods(rows)
    sub = '<span class="sub"></span>' if companies else ""  # "to N companies" under the applications number
    seg = "".join(f'<button type="button" data-p="{p}" class="{"on" if p == first else ""}">'
                  f'{"all time" if p not in PERIODS else f"{p} days"}</button>' for p in periods)
    tiles = "".join(
        f'<button type="button" class="kpi" data-k="{k}" aria-pressed="true" style="--c:var({c})">'
        f'<span class="name"><span class="dot"></span>{_e(name)}</span>'
        f'<span class="v">{totals[k][0]}</span><span class="delta"></span>'
        f'{sub if k == "applies" else ""}</button>'
        for k, name, c in SERIES)
    data = {"periods": periods, "days": rows, "companies": companies or {},
            "series": [{"k": k, "name": name, "c": c} for k, name, c in SERIES]}
    return (
        '<section class="game trend" id="trend"><div class="head"><h2>Trends</h2>'
        '<div class="seg" role="group" aria-label="Scale"><button type="button" data-m="count" class="on">Counts</button>'
        '<button type="button" data-m="share">Shares</button></div>'
        f'<div class="seg" role="group" aria-label="Period">{seg}</div></div>'
        f'<div class="kpis">{tiles}</div>'
        '<div class="chart"><svg role="img" aria-label="Events by day"></svg><div class="chart-tip" hidden></div></div>'
        '<div class="small">One company on one day counts once in each series. The tiles turn series on and off; '
        'the number under the count is the difference from the previous period of the same length. '
        '"Shares" is the ratio of the series within a day.</div>'
        f'<script type="application/json" id="trend-data">{_json(data)}</script></section>'
    )


_SQ = 16.0  # the side of a day's square
_STEP = 20.0  # the grid step: a square + a gap
_ROW_LABELS = {0: "Mon", 2: "Wed", 4: "Fri"}


def _hex_tip(c: HexDay) -> str:
    when = f"{WEEKDAYS[c.day.weekday()]} {short(c.day)}"
    if not c.n:
        return f"{when}: no actions"
    parts = [plural(n, word) for n, word in ((c.applies, "application"), (c.stages, "stage"), (c.pings, "ping")) if n]
    return f"{when}: {', '.join(parts)}"


def hexmap_svg(grid: list[list[HexDay | None]], today: date) -> str:
    """The square map: columns are weeks, rows are days Mon–Sun (the data is hex_grid, the name is left from the hexes)."""
    left, top = 28.0, 20.0
    bounds = cuts(grid)
    width = left + len(grid) * _STEP
    height = top + 7 * _STEP
    out = [f'<svg viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="Activity by day">']
    for row, label in _ROW_LABELS.items():
        out.append(f'<text class="ax" x="0" y="{top + row * _STEP + _SQ - 4:.1f}">{label}</text>')
    for w, col in enumerate(grid):
        if w % 4 == 0 and w < len(grid) - 2 and col[0] is not None:  # a label doesn't fit at the right edge
            out.append(f'<text class="ax" x="{left + w * _STEP:.1f}" y="12">{short(col[0].day)}</text>')
        for row, c in enumerate(col):
            if c is None:
                continue
            cls = f"sq h{level(c.n, bounds)}" + (" today" if c.day == today else "")
            tip = _e(_hex_tip(c))
            out.append(f'<rect class="{cls}" x="{left + w * _STEP:.1f}" y="{top + row * _STEP:.1f}" width="{_SQ:.0f}" '
                       f'height="{_SQ:.0f}" rx="3" data-t="{tip}"><title>{tip}</title></rect>')
    out.append("</svg>")
    return "".join(out)


def _legend(bounds: tuple[int, int, int]) -> str:
    one = '<svg viewBox="0 0 12 12"><rect width="12" height="12" rx="2" class="sq h{}"/></svg>'
    b1, b2, b3 = bounds
    ranges = [str(b1) if b1 <= 1 else f"1–{b1}"] + [
        str(hi) if hi == lo + 1 else f"{lo + 1}–{hi}" for lo, hi in ((b1, b2), (b2, b3)) if hi > lo] + [f"{b3 + 1}+"]
    tip = "Actions per day by level: " + ", ".join(ranges) + " — by quartiles of the map's active days"
    return (f'<div class="hex-legend" data-tip="{_e(tip)}" tabindex="0">fewer '
            + "".join(one.format(i) for i in range(5)) + " more</div>")


def year_html(grid: list[list[HexDay | None]], today: date) -> str:
    """The "Activity over a year" block: the square map across the whole width, below it the year summary and the legend."""
    s = hex_summary(grid)
    busiest = (f" · busiest — {WEEKDAYS[s.busiest.day.weekday()]} {short(s.busiest.day)} "
               f"({plural(s.busiest.n, 'action')})") if s.busiest else ""
    line = f"{plural(s.active, 'active day')} of {s.elapsed}, {plural(s.total, 'action')}{busiest}"
    return (
        '<section class="game year"><h2>Activity over a year</h2>'
        f'<div class="hexmap">{hexmap_svg(grid, today)}<div class="chart-tip" hidden></div></div>'
        f'<div class="year-foot"><span class="small">{_e(line)}</span>{_legend(cuts(grid))}</div>'
        '<div class="small">Your own actions: applications, stages and pings to recruiters; one company on one day is one action.</div>'
        "</section>"
    )


def lags_html(lags: list[int]) -> str:
    """"From application to rejection" inside "Search analytics": the median, how many rejections, the share within
    2 weeks and the lag_buckets columns. No rejections — empty."""
    if not lags:
        return ""
    buckets = lag_buckets(lags)
    peak = max(n for _, n in buckets)
    cols = "".join(
        f'<div class="col" title="{_e(label)} days: {_e(plural(n, "rejection"))}">'
        f'<b class="n">{n}</b><div class="bar" style="--n:{n / peak:.3f}"></div><span class="lbl">{_e(label)} days</span></div>'
        for label, n in buckets)
    two_weeks = round(100 * sum(x <= 14 for x in lags) / len(lags))
    kpis = "".join(f'<div><div class="kpi-l">{_e(k)}</div><div class="kpi-v">{_e(v)}</div></div>' for k, v in (
        ("A rejection comes, median", f"{round(statistics.median(lags))} days"),
        ("Rejections with an application date", str(len(lags))),
        ("Rejected within 2 weeks", f"{two_weeks}%")))
    return (
        '<h2>From application to rejection</h2>'
        f'<div class="lag-kpis">{kpis}</div><div class="lag-bars">{cols}</div>'
        '<div class="small">Days from the last application to the company until its rejection; a rejection without an application in the book isn\'t counted.</div>'
    )
