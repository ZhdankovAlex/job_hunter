"""HTML version of the report: one self-contained page with a table, filters and sorting."""
from __future__ import annotations

import re
from datetime import date
from html import escape
from urllib.parse import quote

from . import config, cv_match, industry, outreach, relevance, report, salary, tiers

# The shared style base (colors, fonts, the size scale) — the same as the web UI's: the file is embedded into the page
# in full, so the report also opens without the server
TOKENS_CSS = (config.ROOT / "web" / "static" / "tokens.css").read_text(encoding="utf-8")

# Theme — the choice from the web UI toggle (localStorage "theme", see base.html). A page in a frame is served from the
# same origin and reads it before rendering, and the storage event switches it together with the UI; a page opened from
# disk (file:) follows the system. Goes into <head> of every page in reports/
THEME_JS = (
    "<script>(function(){var r=document.documentElement;"
    "if(location.protocol==='file:'){r.dataset.theme='system';return;}"
    "function a(t){if(t==='light'||t==='system')r.dataset.theme=t;else delete r.dataset.theme;}"
    "try{a(localStorage.getItem('theme'));}catch(e){}"
    "addEventListener('storage',function(e){if(e.key==='theme'||e.key===null)a(e.newValue);});})();</script>"
)

_CSS = TOKENS_CSS + """
* { box-sizing: border-box; }
body { margin: 0; padding: var(--sp-5) var(--sp-5) calc(2 * var(--sp-6)); background: var(--bg); color: var(--fg);
       font: var(--fs-md)/var(--lh) var(--font-sans); }
h1 { font-size: var(--fs-xl); margin: 0 0 var(--sp-2); } h2 { font-size: var(--fs-lg); margin: 0; display: inline; }
.sub { color: var(--muted); margin-bottom: var(--sp-4); }
.warning { border: 1px solid var(--bad); background: var(--bad-soft); border-radius: var(--r-md); padding: var(--sp-2) var(--sp-3);
           margin-bottom: var(--sp-4); font-weight: var(--fw-medium); }
/* filters and search — the same pills and field as in the UI (web/static/app.css: .toggles, input) */
.bar { position: sticky; top: 0; z-index: 2; background: var(--bg); padding: var(--sp-2) 0; display: flex; gap: var(--sp-1);
       flex-wrap: wrap; align-items: center; border-bottom: 1px solid var(--line); }
.bar button { display: inline-flex; align-items: center; height: var(--ctl-h-sm); padding: 0 var(--sp-3); border: 1px solid var(--line);
              background: var(--chip); color: var(--fg); border-radius: var(--r-pill); cursor: pointer; font: inherit;
              font-size: var(--fs-sm); white-space: nowrap; }
.bar button:hover { border-color: var(--accent); }
.bar button.on { background: var(--accent); border-color: var(--accent); color: var(--on-accent); }
.bar input { flex: 1; min-width: 220px; height: var(--ctl-h); margin-left: var(--sp-1); padding: 0 var(--sp-3); border: 1px solid var(--line);
             border-radius: var(--r-md); background: var(--card); color: var(--fg); font: inherit; }
.bar input:focus { outline: none; border-color: var(--accent); box-shadow: var(--focus); }
.count { color: var(--muted); white-space: nowrap; }
.wrap { overflow-x: auto; }
/* the main table has its own scroll, one screen high: the horizontal bar is always at the bottom of the window,
   the column header sticks; long cells wrap so the table is narrower */
.wrap.main-wrap { overflow: auto; max-height: calc(100vh - 64px); border-bottom: 1px solid var(--line); }
.main-wrap table { margin-top: 0; }
/* a floating horizontal bar at the bottom of the window — moves the table while the table is on screen */
.hscroll { position: fixed; bottom: 0; height: 16px; overflow-x: auto; overflow-y: hidden; z-index: 5;
           background: var(--bg); border-top: 1px solid var(--line); }
.hscroll div { height: 1px; }
/* the table's own horizontal bar is hidden — the floating .hscroll replaces it; the vertical one stays */
.main-wrap::-webkit-scrollbar { height: 0; width: 10px; } .main-wrap::-webkit-scrollbar-thumb { background: var(--line); border-radius: var(--r-sm); }
.main-wrap thead th { position: sticky; top: 0; z-index: 1; background: var(--bg); }
.main-wrap td.small { min-width: 140px; max-width: 280px; }
table { border-collapse: collapse; width: 100%; margin-top: var(--sp-2); }
th, td { text-align: left; padding: var(--sp-2) var(--sp-3); border-bottom: 1px solid var(--line); vertical-align: top; }
th { cursor: pointer; user-select: none; white-space: nowrap; color: var(--muted); font-weight: var(--fw-medium); }
th:hover { color: var(--fg); }
tbody tr:hover { background: var(--row); }
td.n { font-variant-numeric: tabular-nums; font-weight: var(--fw-bold); text-align: right; }
th.n { text-align: right; }
td.why { cursor: help; text-decoration: underline dotted; text-underline-offset: 3px; }
td.small, .small { color: var(--muted); font-size: var(--fs-sm); }
a { color: var(--accent); text-decoration: none; } a:hover { text-decoration: underline; }
.tag { display: inline-block; padding: 1px var(--sp-2); border-radius: var(--r-pill); background: var(--chip); font-size: var(--fs-xs);
       margin-right: var(--sp-1); white-space: nowrap; }
.tag.ind { color: var(--accent); } .tag.ind.hot { background: var(--ok-soft); color: var(--ok); } .tag.new { background: var(--accent); color: var(--on-accent); }
.tag.top { background: var(--warn-soft); color: var(--warn); }
.ok { color: var(--ok); } .warn { color: var(--warn); }
details { margin-top: var(--sp-5); border-top: 1px solid var(--line); padding-top: var(--sp-4); }
.fit { position: relative; min-width: 74px; height: 20px; border-radius: var(--r-sm); background: var(--chip); overflow: hidden; }
.fit i { position: absolute; inset: 0 auto 0 0; display: block; }
.fit b { position: relative; display: block; text-align: center; line-height: 20px; font-size: var(--fs-sm); }
summary { cursor: pointer; }
.reach { margin-top: var(--sp-1); font-size: var(--fs-sm); }
button.copy { border: 1px solid var(--line); background: var(--chip); color: var(--fg); cursor: pointer; font: inherit; }
button.copy:hover { border-color: var(--accent); }
/* a hover hint: data-tip="…" (like the tip component in web/static/app.css). The native title does not pop up
   in embedded browsers or waits a second — this one shows at once; with tabindex="0" — also on keyboard focus */
[data-tip] { position: relative; cursor: help; }
[data-tip]:hover::after, [data-tip]:focus-visible::after { content: attr(data-tip); position: absolute; left: 0;
  top: calc(100% + 6px); z-index: 10; width: max-content; max-width: 320px; padding: var(--sp-2) var(--sp-3);
  background: var(--fg); color: var(--bg); font-size: var(--fs-sm); font-weight: normal; line-height: 1.4;
  white-space: normal; border-radius: var(--r-md); box-shadow: var(--sh-2); pointer-events: none; }
"""

# The vacancies page (render): a header with filters, a narrow table and a preview of the selected vacancy on the right —
# like the "Reports" screen of the redesign prototype. On top of the shared _CSS: its .bar / .main-wrap / .fit are not used here
_JOBS_CSS = """
html, body.jobs { height: 100%; }
body.jobs { padding: 0; display: flex; flex-direction: column; overflow: hidden; }
.topbar { display: flex; align-items: center; flex-wrap: wrap; gap: var(--sp-2) var(--sp-3); padding: var(--sp-3) var(--sp-5);
       border-bottom: 1px solid var(--line); }
.topbar h1 { margin: 0; font-size: var(--fs-xl); font-weight: var(--fw-bold); }
.topbar .sp { flex: 1; }
.topbar .filters { display: flex; flex-wrap: wrap; align-items: center; gap: var(--sp-2); }
.topbar .ctl { height: var(--ctl-h); padding: 0 var(--sp-3); border: 1px solid var(--line); border-radius: var(--r-sm);
            background: var(--card); color: var(--fg); font: inherit; font-size: var(--fs-sm); }
.topbar input.ctl { min-width: 240px; background: var(--bg); }
.topbar .ctl:focus { outline: none; border-color: var(--accent); box-shadow: var(--focus); }
.content { flex: 1; min-height: 0; overflow: auto; padding: var(--sp-4) var(--sp-5) var(--sp-6); }
.content > .warning, .content > .sub { margin-bottom: var(--sp-3); }
.split { display: grid; grid-template-columns: minmax(0, 1fr) var(--sp-3) var(--pv-w, 460px); height: 100%; }
/* the table | preview border: drag it with the mouse or ←/→ in focus, the preview width is in localStorage, a double click resets it */
.gutter { position: relative; cursor: col-resize; touch-action: none; }
.gutter::after { content: ""; position: absolute; top: 0; bottom: 0; left: 50%; width: 2px; transform: translateX(-50%);
                 border-radius: var(--r-pill); background: transparent; }
.gutter:hover::after, .gutter:focus-visible::after, .gutter.drag::after { background: var(--accent); }
.gutter:focus-visible { outline: none; }
body.resizing { cursor: col-resize; user-select: none; }
.panel { background: var(--panel); border: 1px solid var(--line); border-radius: var(--r-md); min-height: 0; overflow: auto; }
#jobs { margin: 0; font-size: var(--fs-sm); }
#jobs th { position: sticky; top: 0; z-index: 1; background: var(--panel); font-size: var(--fs-xs); padding: var(--sp-2); }
#jobs td { padding: var(--sp-2); vertical-align: middle; }
#jobs td.n { font-weight: normal; color: var(--muted); white-space: nowrap; }
#jobs td.role b { font-weight: var(--fw-medium); }
#jobs td.warn { color: var(--warn); }
#jobs tbody tr { cursor: pointer; }
#jobs tbody tr.sel { background: var(--accent-soft); }
.empty { padding: var(--sp-4); color: var(--muted); }
.fitb { display: inline-block; min-width: 28px; text-align: center; padding: 1px var(--sp-1); border-radius: var(--r-xs);
        background: var(--chip); color: var(--muted); font: var(--fw-bold) var(--fs-xs) var(--font-mono); }
.fitb.hi { background: var(--ok-soft); color: var(--ok); } .fitb.mid { background: var(--warn-soft); color: var(--warn); }
.tag.dot { margin: 0 0 0 var(--sp-1); }
/* the preview */
.pv { padding: var(--sp-3) var(--sp-4); }
.pv-head { display: flex; align-items: center; gap: var(--sp-2); }
.pv-head h2 { display: block; font-size: var(--fs-lg); font-weight: var(--fw-bold); }
.pv-head h2 a { color: var(--fg); } .pv-head h2 a:hover { color: var(--accent); }
.pv-marks { margin-top: var(--sp-2); color: var(--warn); font-size: var(--fs-sm); }
.pv details.more { margin-top: var(--sp-4); }
.pv details.more > summary { cursor: pointer; color: var(--muted); font-size: var(--fs-sm); }
.pv details.more > .kv { margin-top: var(--sp-2); }
.pv p { margin: var(--sp-1) 0 0; }
.pv h3 { font-size: var(--fs-xs); text-transform: uppercase; letter-spacing: .04em; color: var(--muted);
         font-weight: var(--fw-bold); margin: var(--sp-4) 0 var(--sp-2); }
.pv-tags { margin-top: var(--sp-2); }
.pv-actions { display: flex; flex-wrap: wrap; gap: var(--sp-2); margin: var(--sp-3) 0 0; }
.btn { display: inline-flex; align-items: center; height: var(--ctl-h); padding: 0 var(--sp-3); border: 1px solid var(--line);
       border-radius: var(--r-sm); background: var(--card); color: var(--fg); font-size: var(--fs-sm); white-space: nowrap; }
.btn:hover { border-color: var(--muted); text-decoration: none; }
button.btn { font-family: inherit; cursor: pointer; }
.btn:disabled { color: var(--muted); background: transparent; border-style: dashed; cursor: help; }  /* the reason is in the title */
.btn:disabled:hover { border-color: var(--line); }
.pill { display: inline-flex; align-items: center; gap: var(--sp-1); margin: 0 var(--sp-1) var(--sp-1) 0; padding: 1px var(--sp-2);
        border-radius: var(--r-pill); background: var(--chip); color: var(--muted); font-size: var(--fs-xs); white-space: nowrap; }
.pill::before { content: ""; width: 6px; height: 6px; border-radius: 50%; background: currentColor; }
.pill.ok { background: var(--ok-soft); color: var(--ok); } .pill.warn { background: var(--warn-soft); color: var(--warn); }
.why-row { display: flex; flex-wrap: wrap; align-items: baseline; gap: 0 var(--sp-2); font-size: var(--fs-sm); }
.why-row > span:first-child { color: var(--muted); }
.kv { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: var(--sp-1) var(--sp-3); margin: 0; font-size: var(--fs-sm); }
.kv dt { color: var(--muted); } .kv dd { margin: 0; overflow-wrap: anywhere; }
.keys { margin-top: var(--sp-4); color: var(--muted); font-size: var(--fs-xs); }
kbd { font: var(--fs-xs) var(--font-mono); border: 1px solid var(--line); border-radius: var(--r-xs); padding: 0 var(--sp-1); }
@media (max-width: 900px) {
  body.jobs { overflow: auto; height: auto; } .content { overflow: visible; }
  .split { grid-template-columns: minmax(0, 1fr); gap: var(--sp-3); height: auto; } .split > .panel { max-height: 70vh; }
  .gutter { display: none; }
}
"""

# Sorting by a header and "copy" are shared by the reports/ pages (vacancies, applications). Copying is delegated:
# the buttons of the vacancy preview appear after the page has loaded
_JS_TABLES = """
document.querySelectorAll('table').forEach(table => {
  table.querySelectorAll('th').forEach((th, i) => th.addEventListener('click', () => {
    const body = table.tBodies[0], dir = th.dataset.dir === 'asc' ? 'desc' : 'asc';
    th.dataset.dir = dir;
    const key = tr => tr.children[i].dataset.sort ?? tr.children[i].textContent.trim().toLowerCase();
    [...body.rows].sort((a, b) => {
      const x = key(a), y = key(b), nx = parseFloat(x), ny = parseFloat(y);
      const cmp = (!isNaN(nx) && !isNaN(ny)) ? nx - ny : String(x).localeCompare(String(y), 'en');
      return dir === 'asc' ? cmp : -cmp;
    }).forEach(tr => body.appendChild(tr));
  }));
});
document.addEventListener('click', async e => {
  const b = e.target.closest('button.copy');
  if (!b) return;
  const text = b.dataset.msg;
  try { await navigator.clipboard.writeText(text); }
  catch (err) {
    const t = document.createElement('textarea'); t.value = text; document.body.appendChild(t);
    t.select(); document.execCommand('copy'); t.remove();
  }
  const label = b.textContent; b.textContent = '✔ copied'; setTimeout(() => b.textContent = label, 1500);
});
"""

# The vacancies page: a filter (text, mode, Fit), a row is selected by a click and ↑/↓, the preview comes from <template id="pv-N">
_JOBS_JS = """
const tbody = document.querySelector('#jobs tbody'), pv = document.getElementById('pv');
const q = document.getElementById('q'), modeSel = document.getElementById('mode'), fitSel = document.getElementById('fit');
const count = document.getElementById('count'), all = tbody ? [...tbody.rows] : [];
let cur = null;
const visible = () => [...(tbody ? tbody.rows : [])].filter(r => !r.hidden);
function select(tr, scroll) {
  if (cur) cur.classList.remove('sel');
  cur = tr || null;
  if (!cur) { pv.innerHTML = '<p class="empty">Nothing found</p>'; return; }
  cur.classList.add('sel');
  pv.replaceChildren(document.getElementById('pv-' + cur.dataset.i).content.cloneNode(true));
  pv.scrollTop = 0;
  if (scroll) cur.scrollIntoView({block: 'nearest'});
}
// counts-start — numbers in the "Show" and "Fit" options, with the other filters applied (the test runs this in node)
const matches = (d, s, mode, min) => (mode === 'all' || d[mode] === '1') && (!min || +d.fit >= min)
  && (!s || d.q.includes(s));
function optionCounts(ds, s, mode, min, modes, fits) {
  const n = f => ds.filter(f).length;
  return {modes: Object.fromEntries(modes.map(m => [m, n(d => matches(d, s, m, min))])),
          fits: Object.fromEntries(fits.map(f => [f, n(d => matches(d, s, mode, +f))]))};
}
// counts-end
function relabel(s, mode, min) {
  const opts = sel => [...sel.options].filter(o => o.dataset.label);
  const c = optionCounts(all.map(r => r.dataset), s, mode, min,
    opts(modeSel).map(o => o.value), opts(fitSel).map(o => o.value));
  opts(modeSel).forEach(o => { o.textContent = o.dataset.label + ' (' + c.modes[o.value] + ')'; });
  opts(fitSel).forEach(o => { o.textContent = o.dataset.label + ' (' + c.fits[o.value] + ')'; });
}
function apply() {
  const s = q.value.trim().toLowerCase(), mode = modeSel.value, min = +fitSel.value;
  let n = 0;
  for (const r of all) {
    const ok = matches(r.dataset, s, mode, min);
    r.hidden = !ok; if (ok) n++;
  }
  count.textContent = n + ' of ' + all.length;
  relabel(s, mode, min);
  if (!cur || cur.hidden) select(visible()[0], true);
}
[q, modeSel, fitSel].forEach(el => el.addEventListener('input', apply));
if (tbody) tbody.addEventListener('click', e => {
  const tr = e.target.closest('tr');
  if (tr) select(tr, false);
});
document.addEventListener('keydown', e => {
  if ((e.target.closest && e.target.closest('input, select, textarea')) || e.ctrlKey || e.metaKey || e.altKey) return;
  const list = visible(), i = list.indexOf(cur);
  if (e.key === 'ArrowDown') { e.preventDefault(); select(list[Math.min(i + 1, list.length - 1)], true); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); select(list[Math.max(i - 1, 0)], true); }
  else if (e.key === 'Enter' && cur && cur.dataset.url) window.open(cur.dataset.url, '_blank', 'noopener');
  else if (e.key === '/') { e.preventDefault(); q.focus(); }
});
// the preview width: the #gutter border is dragged with the mouse or ←/→; the table keeps at least TABLE_MIN
const split = document.querySelector('.split'), gutter = document.getElementById('gutter');
const PV_MIN = 320, TABLE_MIN = 360, PV_KEY = 'report-pv-w';
let pvW = 0;
function setPv(w) {
  pvW = Math.round(Math.max(PV_MIN, Math.min(w, split.clientWidth - TABLE_MIN)));
  split.style.setProperty('--pv-w', pvW + 'px');
}
function savePv() { try { localStorage.setItem(PV_KEY, String(pvW)); } catch (e) {} }
if (gutter) {
  try { const w = +localStorage.getItem(PV_KEY); if (w) setPv(w); } catch (e) {}
  gutter.addEventListener('pointerdown', e => {
    e.preventDefault(); gutter.setPointerCapture(e.pointerId);
    gutter.classList.add('drag'); document.body.classList.add('resizing');
  });
  gutter.addEventListener('pointermove', e => {
    if (gutter.classList.contains('drag')) setPv(split.getBoundingClientRect().right - e.clientX);
  });
  const end = () => {
    if (!gutter.classList.contains('drag')) return;
    gutter.classList.remove('drag'); document.body.classList.remove('resizing'); savePv();
  };
  gutter.addEventListener('pointerup', end); gutter.addEventListener('pointercancel', end);
  gutter.addEventListener('dblclick', () => {
    split.style.removeProperty('--pv-w'); pvW = 0;
    try { localStorage.removeItem(PV_KEY); } catch (e) {}
  });
  gutter.addEventListener('keydown', e => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    e.preventDefault();
    setPv((pvW || document.getElementById('pv').offsetWidth) + (e.key === 'ArrowLeft' ? 40 : -40)); savePv();
  });
}
apply();
"""

# The applications page (applications_report): "pill" filters, the #main table with a floating horizontal bar
_JS = """
const rows = [...document.querySelectorAll('#main tbody tr')];
const search = document.getElementById('q'), count = document.getElementById('count');
let mode = 'all';
function apply() {
  const q = search.value.trim().toLowerCase(); let shown = 0;
  for (const r of rows) {
    const okMode = mode === 'all' || r.dataset[mode] === '1';
    const ok = okMode && (!q || r.textContent.toLowerCase().includes(q));
    r.hidden = !ok; if (ok) shown++;
  }
  count.textContent = shown + ' of ' + rows.length;
}
document.querySelectorAll('.bar button').forEach(b => b.addEventListener('click', () => {
  mode = b.dataset.mode;
  document.querySelectorAll('.bar button').forEach(x => x.classList.toggle('on', x === b));
  apply();
}));
search.addEventListener('input', apply);
""" + _JS_TABLES + """
// floating horizontal bar: the table's native bar is often below the edge of the screen
(function () {
  const wrap = document.querySelector('.main-wrap');
  if (!wrap) return;
  const bar = document.createElement('div'); bar.className = 'hscroll';
  const inner = document.createElement('div'); bar.appendChild(inner); document.body.appendChild(bar);
  let lock = false;
  bar.addEventListener('scroll', () => { if (lock) { lock = false; return; } lock = true; wrap.scrollLeft = bar.scrollLeft; });
  wrap.addEventListener('scroll', () => { if (lock) { lock = false; return; } lock = true; bar.scrollLeft = wrap.scrollLeft; });
  function place() {
    const r = wrap.getBoundingClientRect();
    const visible = r.top < innerHeight - 20 && r.bottom > 40 && wrap.scrollWidth > wrap.clientWidth;
    bar.style.display = visible ? 'block' : 'none';
    bar.style.left = r.left + 'px'; bar.style.width = wrap.clientWidth + 'px';
    inner.style.width = wrap.scrollWidth + 'px'; bar.scrollLeft = wrap.scrollLeft;
  }
  addEventListener('scroll', place, { passive: true }); addEventListener('resize', place);
  new ResizeObserver(place).observe(wrap); place();
})();
apply();
"""


def _e(text) -> str:
    return escape(str(text or ""))


def plural(n: int, one: str, many: str | None = None) -> str:
    """plural(3, "application") -> "3 applications"; plural(1, "day") -> "1 day"."""
    return f"{n} {one if n == 1 else many or one + 's'}"


MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def short(d: date) -> str:
    """Nov 25 — independent of the locale."""
    return f"{MONTH_NAMES[d.month - 1]} {d.day}"


def _link(job) -> str:
    return job.url or getattr(job, "post_url", "")


def _date(job) -> str:
    return job.posted.date().isoformat() if job.posted else ""


def _linkify(text: str) -> str:
    """Makes links in the already escaped text of the marks clickable."""
    return re.sub(r"https://t\.me/[\w/]+", lambda m: f'<a href="{m.group(0)}" target="_blank" rel="noopener">{m.group(0)}</a>', text)


WEB_URL = "http://127.0.0.1:8765"  # web UI (python -m web): builds a CV on a button click


_CLOSED_APP_RX = re.compile(r"^🔴|^🟠|reject|declin|ignor", re.I)  # the application is closed: a rejection, ignored, declined by you


def _applied_already(job) -> str:
    """The application to the company is still in progress (waiting, stages, on hold, offer) — why "Applied" isn't needed; '' — no.

    By the company: the correspondence status (📬, app_status). Closed applications (a rejection, ignored,
    declined by you) don't stop you from applying again.
    """
    app = getattr(job, "app_status", "") or ""
    return app if app and not _CLOSED_APP_RX.search(app) else ""


def _actions(job) -> str:
    """Under the preview — one "Applied" button: record an application (the vacancy opens with a click on the title or Enter).

    The web UI link is absolute — it works from a report opened as a file too, if python -m web is running.
    If the company already has an application in progress, the button is inactive and the reason is in the hint.
    """
    link = _link(job)
    if not link:
        contact = getattr(job, "contact", "")
        return f'<p class="small">Contact: {_e(contact)}</p>' if contact else ""
    if why := _applied_already(job):
        return ('<div class="pv-actions"><button class="btn" type="button" disabled title="'
                + _e(f"Already applied to this company — {why}. Another vacancy of the company can be recorded on the Applications page")
                + '">Applied</button></div>')
    applied = f"company={quote(job.company or '', safe='')}&title={quote(job.title or '', safe='')}&url={quote(link, safe='')}"
    return ('<div class="pv-actions"><a class="btn" href="' + _e(f"{WEB_URL}/applications?{applied}")
            + '" target="_blank" rel="noopener" title="Record the application in applications_manual.toml '
            '(form on the Applications page)">Applied</a></div>')


def _outreach_html(job) -> str:
    """A line in the preview: a LinkedIn search for the company's recruiter and the author of the Telegram post, if any.

    The script does not visit LinkedIn — the user opens the link.
    """
    links = [(label, url) for label, url in outreach.search_links(job.company) if label == "recruiter"]
    if outreach.telegram_contact(job):
        links.insert(0, ("author in Telegram", outreach.telegram_contact(job)))
    parts = [f'<a href="{_e(url)}" target="_blank" rel="noopener">🔎 {_e(label)}</a>' for label, url in links]
    return f'<div class="reach">{" · ".join(parts)}</div>' if parts else ""


def _contacts_html(job) -> str:
    """Direct contacts from the vacancy text (email, Telegram, LinkedIn) — for any vacancy that has them."""
    text = getattr(job, "description", "") or getattr(job, "text", "")
    found = outreach.contacts(text, getattr(job, "channel", ""))
    if not found:
        return ""
    icons = {"email": "✉", "telegram": "✈", "linkedin": "in"}
    links = [f'<a href="{_e(href)}" target="_blank" rel="noopener">{icons[kind]} {_e(label)}</a>'
             for kind, label, href in found[:4]]
    return f'<div class="reach" title="contacts from the vacancy text">📇 {" · ".join(links)}</div>'


def _levels(job) -> str:
    """Second line in the salary column: the country median from levels.fyi, linked to the source."""
    note = getattr(job, "levels_note", "")
    if not note:
        return ""
    return (f'<div class="small"><a href="{_e(job.levels_url)}" target="_blank" rel="noopener" '
            f'title="Software Engineer, all grades, total compensation (base + bonuses + stock)">📊 {_e(note)}</a></div>')


def _industry_tags(job) -> str:
    """Industries of the vacancy as tags (industry.py); a target industry (priority_industries) is highlighted."""
    hot = tiers.priority_industries()
    return "".join(
        f' <span class="tag ind{" hot" if ind in hot else ""}" title="industry">'
        f'{_e(industry.LABELS.get(ind, ind))}</span>'
        for ind in (getattr(job, "industries", None) or []) if ind != "other")


FIT_HI, FIT_MID = 80, 60  # the Fit badge: green from 80 (= gamification.LEAD_FIT, strong ones), yellow from 60


def _fit_badge(job) -> str:
    """Fit % as a badge: green from FIT_HI, yellow from FIT_MID; the CV wasn't compared — "—"."""
    fit = getattr(job, "cv_fit", -1)
    if fit < 0:
        return '<span class="fitb">—</span>'
    cls = " hi" if fit >= FIT_HI else " mid" if fit >= FIT_MID else ""
    return f'<span class="fitb{cls}">{fit}</span>'


def _when(job, day: date) -> tuple[str, str]:
    """The "Date" column: (sort key, "today" / "yesterday" / "N d."); no date — to the end.

    The key is a day number (toordinal), not an ISO string: the sort in _JS_TABLES compares parseFloat, and it
    takes only the year from "2026-12-03".
    """
    if not job.posted:
        return "0", "—"
    days = (day - job.posted.date()).days
    text = "today" if days <= 0 else "yesterday" if days == 1 else f"{days} d."
    return str(job.posted.date().toordinal()), text


_LIST_MIN = 5  # a location part with this many comma-separated items or more is a list of countries, not "city, country"
_WORLDWIDE_MIN = 50
_REMOTE_SUFFIX_RX = re.compile(r"\s*\((remote|hybrid|on-?site)\)\s*$", re.I)


def short_location(loc: str) -> str:
    """A short location for the table: long lists of countries — "Worldwide" or "N countries".

    The location parts are separated by ";". A list of _WORLDWIDE_MIN or more countries — "Worldwide", fewer — "N countries";
    the "(remote)" tail is kept. If there is a remote part next to it, the list is dropped: it only spells it out.
    The full location stays in the hint and in the preview's "Details".
    """
    parts = [p.strip() for p in (loc or "").split(";") if p.strip()]
    if not parts:
        return "Remote"
    plain, lists = [], []
    for p in parts:
        m = _REMOTE_SUFFIX_RX.search(p)
        body, suffix = (p[:m.start()], f" ({m.group(1)})") if m else (p, "")
        n = len([x for x in body.split(",") if x.strip()])
        if n < _LIST_MIN:
            plain.append(p)
        else:
            lists.append(("Worldwide" if n >= _WORLDWIDE_MIN else plural(n, "country", "countries")) + suffix)
    if any("remote" in p.lower() for p in plain):
        lists = []
    return "; ".join(dict.fromkeys([*plain, *lists]))


def _pills(names, cls: str = "") -> str:
    return "".join(f'<span class="pill{" " + cls if cls else ""}">{_e(n)}</span>' for n in names)


def _why_fit(job) -> str:
    """"Why this Fit": matched and missing skills (cv_match: key and nice-to-have), caveats, the CV."""
    have = [*getattr(job, "cv_core_have", []), *getattr(job, "cv_nice_have", [])]
    core_missing, nice_missing = getattr(job, "cv_core_missing", []), getattr(job, "cv_nice_missing", [])
    if not have and not core_missing and not nice_missing and not getattr(job, "cv_missing", None):
        return '<p class="small muted">The CV was not compared with the vacancy (no vacancy text).</p>'
    rows = [("Matched", _pills(have, "ok") or "—")]
    rows.append(("Not in the CV", _pills(core_missing, "warn") or "—"))
    if nice_missing:
        rows.append(("Nice to have", _pills(nice_missing)))
    notes = [*(getattr(job, "cv_mismatch", None) or []), *(getattr(job, "cv_partial", None) or [])]
    if notes:
        rows.append(("Caveats", f'<span>{_e("; ".join(notes))}</span>'))
    if getattr(job, "cv_full", False):
        rows.append(("", '<span class="ok">full match with the CV</span>'))
    if getattr(job, "cv_pick", ""):
        rows.append(("CV", f"<span>{_e(job.cv_pick)}</span>"))
    return "".join(f'<div class="why-row"><span>{_e(label)}</span><span>{value}</span></div>' for label, value in rows)


def _table(headers: list[str], rows: list[str], table_id: str = "", num: tuple[int, ...] = ()) -> str:
    """num — indexes of numeric columns (td.n): their header is right-aligned, like the numbers."""
    head = "".join(f'<th class="n">{_e(h)}</th>' if i in num else f"<th>{_e(h)}</th>" for i, h in enumerate(headers))
    attr = f' id="{table_id}"' if table_id else ""
    wrap = "wrap main-wrap" if table_id == "main" else "wrap"
    return f'<div class="{wrap}"><table{attr}><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def _applications_html(stats: dict) -> str:
    """The "📬 Applications" block above the table: counters and who to follow up with (full history — on the Applications page)."""
    digest = stats.get("applications")
    if not digest:
        return ""
    c = digest["counts"]
    parts = [f'<div class="warning">⚠️ {_e(digest["warning"])}</div>'] if digest.get("warning") else []
    parts += [
        '<div class="sub"><b>📬 Applications:</b> '
        f"🟢 in stages {c.get('active', 0) + c.get('offer', 0)} · 🟡 waiting for an answer {c.get('waiting', 0)} · "
        f"⏸️ on hold {c.get('paused', 0)} · 🟠 declined by you {c.get('declined', 0)} · 🔴 rejected {c.get('rejected', 0)} — "
        '<a href="applications.html">all applications</a></div>'
    ]
    return "".join(parts)


_APP_MARKS = ("📬", "ℹ️", "↓")  # the application and its status, the company is already in the applications table, rejected before


def _marks_text(j) -> str:
    """The vacancy's marks for the table search — all except what is visible anyway (🆕, the range 💰, the CV 🧩)."""
    marks = "; ".join(j.marks) if hasattr(j, "channel") else report._marks(j)
    return "; ".join(m for m in marks.split("; ") if m and m != "🆕" and not m.startswith(("💰", "🧩")))


def _app_marks(j) -> str:
    """The marks for the preview — only about applications: applied, rejected, stages in progress. No penalties or caveats."""
    return "; ".join(m for m in _marks_text(j).split("; ") if m.startswith(_APP_MARKS))


def _score_td(job) -> str:
    """Score cell; "what the score is made of" (relevance.parts_text) as a tooltip on hover."""
    why = relevance.parts_text(getattr(job, "score_parts", []))
    if not why:
        return f'<td class="n">{job.relevance}</td>'
    return f'<td class="n why" title="{_e(why).replace(chr(10), "&#10;")}">{job.relevance}</td>'


def _main_row(j, day: date, is_top: bool, idx: int = 0) -> str:
    """A table row: Fit, role, company, format, date. The rest is in the preview (_preview, the same idx).

    data-* are for the filters in the header (the "Show" select, the Fit threshold), data-q is the search text,
    data-url — Enter opens the vacancy.
    """
    status = report._status(j)
    is_new = j.is_new_today and not report._blocked(j)
    sort_when, when = _when(j, day)
    loc = j.location or "Remote"
    short_loc = short_location(loc)
    loc_attr = f' title="{_e(loc)}"' if short_loc != loc else ""
    new_tag = '<span class="tag new dot">new</span>' if is_new else ""
    score = getattr(j, "score", 0)  # company priority from companies.txt
    search = " ".join([
        j.title, j.company, j.location or "Remote", status, j.salary_note or "", report._source(j),
        industry.labels_text(getattr(j, "industries", None) or []), cv_match.summary(j), _marks_text(j),
    ]).lower()
    return (
        f'<tr data-i="{idx}" data-new="{int(is_new)}" data-top="{int(is_top)}" data-ok="{int(status.startswith("✅"))}" '
        f'data-check="{int(status.startswith("❓"))}" data-reloc="{int(status.startswith("🌍"))}" '
        f'data-full="{int(bool(j.cv_full))}" data-prio="{int(score > 0)}" data-fit="{j.cv_fit}" '
        f'data-pay="{int(salary.meets_min(j))}" '
        f'data-url="{_e(_link(j))}" data-q="{_e(search)}">'
        f'<td data-sort="{j.cv_fit}">{_fit_badge(j)}</td>'
        f'<td class="role"><b>{_e(j.title)}</b>{new_tag}</td>'
        f"<td>{_e(j.company)}</td>"
        f'<td class="small"{loc_attr}>{_e(short_loc)}</td>'
        f'<td class="n" data-sort="{sort_when}">{_e(when)}</td></tr>'
    )


def _preview(j, day: date, is_top: bool) -> str:
    """The vacancy preview on the right: a title link, applying, "why this Fit", details — collapsed."""
    status = report._status(j)
    is_new = j.is_new_today and not report._blocked(j)
    loc = j.location or "Remote"
    meta = " · ".join(filter(None, [j.company, short_location(loc), j.salary_note, _date(j)]))
    tags = ('<span class="tag new">new</span>' if is_new else "") + ('<span class="tag top">top</span>' if is_top else "")
    score = getattr(j, "score", 0)  # company priority from companies.txt
    tags += f'<span class="tag" title="company priority (companies.txt)">{"★" * score}</span>' if score else ""
    tags += _industry_tags(j)
    marks = _app_marks(j)
    link = _link(j)
    title = (f'<a href="{_e(link)}" target="_blank" rel="noopener" title="Open the vacancy (Enter)">{_e(j.title)}</a>'
             if link else _e(j.title))
    pay = _e(j.salary_note or "—") + (' <span class="warn">below the threshold</span>' if salary.below_min(j) else "")
    geo = f'<span class="{"ok" if status.startswith("✅") else "warn"}">{_e(status)}</span>'
    if short_location(loc) != loc:
        geo += f'<div class="small muted">{_e(loc)}</div>'
    details = [
        ("Geo", geo),
        ("Salary", pay + _levels(j)),
        ("Grade", _e(salary.GRADE_NAMES.get(j.grade, "—"))),
        ("Source", _e(report._source(j))),
        ("Score", str(j.relevance)),
    ]
    return (
        f'<div class="pv-head">{_fit_badge(j)}<h2>{title}</h2></div>'
        f'<p class="small">{_e(meta)}</p>'
        + (f'<div class="pv-tags">{tags}</div>' if tags.strip() else "")
        + (f'<p class="pv-marks">{_linkify(_e(marks))}</p>' if marks else "")
        + _actions(j) + _contacts_html(j) + _outreach_html(j)
        + "<h3>Why this Fit</h3>" + _why_fit(j)
        + '<details class="more"><summary>Details</summary><dl class="kv">'
        + "".join(f"<dt>{label}</dt><dd>{value}</dd>" for label, value in details if value)
        + "</dl></details>"
        + '<p class="keys"><kbd>↑</kbd> <kbd>↓</kbd> — through the list · '
          "<kbd>Enter</kbd> — open the vacancy · <kbd>/</kbd> — filter</p>"
    )


def _vacancy_link(j) -> str:
    return f'<a href="{_e(_link(j))}" target="_blank" rel="noopener">{_e(j.title)}</a>'


def _refused_rows(refused: list) -> list[str]:
    return [
        f"<tr><td>{_e(j.company)}</td><td>{_vacancy_link(j)}</td>"
        f"<td>{_e(j.location)}</td><td>{_e(_date(j))}</td>"
        f'<td class="small">{_e("; ".join(filter(None, [j.applied_status, *j.history_marks])))}</td></tr>'
        for j in sorted(refused, key=lambda j: j.company.lower())
    ]


def _rejected_rows(rejected: list) -> list[str]:
    return [
        f'<tr>{_score_td(j)}<td>{_e(j.company)}</td><td>{_vacancy_link(j)}</td>'
        f"<td>{_e(j.reject)}</td><td class=\"small\">{_e(j.reject_quote)}</td>"
        f'<td class="small">{_e(report._source(j))}</td></tr>'
        for j in report.pick_rejected(rejected)
    ]


def _staffing_rows(staffing: list) -> list[str]:
    return [
        f"<tr><td>{_e(j.company)}</td><td>{_vacancy_link(j)}</td>"
        f"<td>{_e(j.location)}</td><td class=\"small\">{_e(j.staffing)}</td></tr>"
        for j in sorted(staffing, key=lambda j: j.company.lower())
    ]


def _skill_gaps_html(main: list, tg: list) -> list[str]:
    gaps = report.skill_gaps(main, tg)
    if not gaps["total"]:
        return []
    nice, total = dict(gaps["nice"]), gaps["total"]
    gap_rows = []
    for name, n in gaps["core"]:
        extra = nice.pop(name, 0)
        extra_cell = f"{extra} ({round(100 * extra / total)}%)" if extra else "—"
        gap_rows.append(f'<tr><td>{_e(name)}</td><td class="n">{n} ({round(100 * n / total)}%)</td>'
                        f'<td class="n">{extra_cell}</td></tr>')
    return [f"<details><summary><h2>📊 Skills missing most often — over {gaps['total']} fitting "
            "vacancies (Backend, ML / AI)</h2></summary>",
            _table(["Skill", "Key (not in the CV)", "Nice-to-have"], gap_rows, num=(1, 2)), "</details>"]


def _filters(rows: list[str], top: int) -> list[str]:
    """Header filters: the search field, the "Show" select (modes by the rows' data-*, the number is how many rows there are)
    and the Fit threshold. Fit ≥ 80 is in the second select, so it isn't in "Show"."""
    n = {key: sum(f'data-{key}="1"' in r for r in rows) for key in
         ("new", "ok", "check", "reloc", "full", "prio", "pay")}
    fit = {m: sum(int(f) >= m for f in re.findall(r'data-fit="(-?\d+)"', "".join(rows))) for m in (FIT_HI, FIT_MID)}
    pay_min = salary.min_monthly()
    modes = [("all", "All", len(rows)), ("new", "New", n["new"]), ("top", "Top", top)]
    if n["prio"]:
        modes.append(("prio", "Priority companies", n["prio"]))
    modes += [("ok", "Confirmed", n["ok"]), ("full", "Full match", n["full"])]
    if pay_min:
        modes.append(("pay", f"Range ≥ {pay_min / 1000:g}k", n["pay"]))
    modes += [("reloc", "Relocation", n["reloc"]), ("check", "Check", n["check"])]
    return [
        '<input id="q" class="ctl" type="search" placeholder="Filter: role, company, stack…" aria-label="Filter vacancies">',
        '<select id="mode" class="ctl" aria-label="Which vacancies to show" title="Range — only one stated in the vacancy '
        'text; priority companies — the mark in companies.txt">',
        *(f'<option value="{m}" data-label="{_e(label)}">{_e(label)} ({k})</option>' for m, label, k in modes),
        "</select>",
        '<select id="fit" class="ctl" aria-label="Minimum Fit"><option value="0">Fit: all</option>',
        *(f'<option value="{m}" data-label="Fit ≥ {m}">Fit ≥ {m} ({fit[m]})</option>' for m in (FIT_HI, FIT_MID)),
        "</select>",
        '<span class="count small" id="count"></span>',
    ]


def _listed(j) -> bool:
    """In the main table: not "local language required" and not outsourcing (they have their own sections)."""
    return not j.lang_required and not j.staffing


def render(day: date, jobs: list, stats: dict, tg_jobs: list | None = None) -> str:
    """HTML report page. The sections are the same as in the Markdown report."""
    tg_jobs = tg_jobs or []
    staffing = [j for j in [*jobs, *tg_jobs] if j.staffing and not j.lang_required]
    refused, main = report._partition([j for j in jobs if _listed(j)], report._was_rejected)
    refused_tg, tg = report._partition([j for j in tg_jobs if _listed(j)], report._was_rejected)
    refused += refused_tg
    top_ids = {id(j) for j, _ in report.pick_review(main, tg)}
    listed = sorted([*main, *tg], key=tiers.sort_key)
    flags = [id(j) in top_ids for j in listed]
    rows = [_main_row(j, day, top, i) for i, (j, top) in enumerate(zip(listed, flags, strict=True))]
    # the preview of each row is ready markup in a <template>: the page works opened from disk too, no requests
    previews = [f'<template id="pv-{i}">{_preview(j, day, top)}</template>'
                for i, (j, top) in enumerate(zip(listed, flags, strict=True))]
    rejected = [j for j in stats.get("rejected", []) if not report._was_rejected(j)]
    refused_rows, rejected_rows, staffing_rows = _refused_rows(refused), _rejected_rows(rejected), _staffing_rows(staffing)

    def count(key: str) -> int:
        return sum(f'data-{key}="1"' in r for r in rows)

    summary = " · ".join([plural(len(rows), "vacancy", "vacancies"), f"new {count('new')}", f"in the top {len(top_ids)}"])
    head = "".join(f"<th>{h}</th>" for h in ("Fit", "Role", "Company", "Format")) + '<th class="n">Date</th>'
    table = (f'<table id="jobs"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>' if rows
             else '<p class="empty">No vacancies in the report.</p>')
    parts = [
        "<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>Vacancies {day.isoformat()}</title>{THEME_JS}<style>{_CSS}{_JOBS_CSS}</style></head><body class=\"jobs\">",
        f'<header class="topbar"><h1>Report for {short(day)}</h1><span class="muted small">{_e(summary)}</span>'
        '<span class="sp"></span><div class="filters">', *_filters(rows, len(top_ids)), "</div></header>",
        '<div class="content">', _applications_html(stats),
        f'<div class="split"><div class="panel">{table}</div>'
        '<div class="gutter" id="gutter" role="separator" aria-orientation="vertical" tabindex="0" '
        'title="Drag to change the preview width; double click — reset"></div>'
        '<aside class="panel pv" id="pv" aria-live="polite"></aside></div>',
        *previews,
    ]
    if refused_rows:
        parts += [f"<details><summary><h2>Rejected before — {len(refused_rows)}</h2></summary>",
                  _table(["Company", "Vacancy", "Location", "Date", "Applications"], refused_rows), "</details>"]
    if rejected_rows:
        parts += [f"<details><summary><h2>Rejected by filters — {len(rejected)} (shown {len(rejected_rows)})</h2></summary>",
                  '<div class="small">Full list — state/rejected_latest.tsv</div>',
                  _table(["Raw score", "Company", "Vacancy", "Reason", "Quote", "Source"], rejected_rows, num=(0,)), "</details>"]
    parts += _skill_gaps_html(main, tg)
    if staffing_rows:
        parts += [f"<details><summary><h2>Staffing / outsourcing — {len(staffing_rows)}</h2></summary>",
                  _table(["Company", "Vacancy", "Location", "Reason"], staffing_rows), "</details>"]
    parts += [f"</div><script>{_JS_TABLES}{_JOBS_JS}</script></body></html>"]
    return "\n".join(parts)
