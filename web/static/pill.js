// Status of a long action on every page: a badge at the bottom of the left sidebar (click goes to Pipeline) and the browser tab:
// a crosshair icon with a dot (blinks in the accent while running; green when done; red with a mark when failed) and a title
// prefix "● 42% Fit —" (the run's overall %), "✓ Done: Run —", "✕ Failed: Run —". /api/progress is polled every 3 s.
// "Done" fades 10 s after the tab was seen (the mark is the run's start time in localStorage),
// an old run (longer than DONE_FRESH_MS) is not news; an error stays until the next start.
// If the server did not answer the poll: "⚠ No connection" (the response is marked offline) until it is back.
// Others also get the poll response (mini.js: the mini window and the notification) via the jobhunter:progress event; clock(win) hands the
// poll over to another window's timer so it does not slow down with a background tab.
// A page can show its own action (window.jobhunterTab.local, "Build all" in Package): it outranks the run.
const DONE_FRESH_MS = 6 * 3600 * 1000;

function tabStatus(d, seen, now) {
  const idle = { state: 'idle', prefix: '', pill: '' };
  if (!d) return idle;
  // the poll did not arrive: the server died, and a run started from the web died with it, so a frozen "84%" lies
  if (d.offline) return { state: 'failed', prefix: '⚠ No connection — ', pill: 'no connection to the server' };
  const stage = (d.stages || []).find(s => s.key === d.stage);
  const title = stage ? stage.title : '';
  if (d.status === 'running') {
    // % is the run's overall one (percent from the server, as in the strip on Today), not the current stage's progress
    const pct = d.percent != null ? `${d.percent}%` : '';
    // between the queue's scripts (mail -> main.py): there is no stage yet, the next script is starting
    const what = d.next_script ? `Starting ${d.next_script}` : title;
    const script = d.next_script || `${d.script}.py`;
    return { state: 'running', prefix: `● ${pct ? pct + ' ' : ''}${what} — `,
             pill: `${script}: ${d.next_script ? 'starting' : title}${pct ? ' ' + pct : ''}` };
  }
  if (d.status === 'failed' || d.status === 'interrupted') {
    return { state: 'failed', prefix: '✕ Failed: Run — ', pill: `${d.script}.py: failed${title ? ` at “${title}”` : ''}` };
  }
  if (d.status === 'done' && seen !== d.started && now - new Date(d.updated).getTime() < DONE_FRESH_MS) {
    return { state: 'done', prefix: '✓ Done: Run — ', pill: `${d.script}.py: done` };
  }
  return idle;
}

if (typeof module !== 'undefined') module.exports = { tabStatus };

if (typeof document !== 'undefined') (function pill() {
  const el = document.getElementById('run-pill');
  const text = document.getElementById('run-pill-text');
  const fav = document.getElementById('favicon');
  const baseTitle = document.title;
  const SEEN_KEY = 'jobhunter.run-seen';
  const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  let last = null, blink = false, seenSince = 0, lastFav = '';

  // the icon as in base.html: a grey crosshair + a dot; ring is a bigger dot and a mark in the corner (the action's result)
  function drawFav(dot, ring) {
    const d = dot ? `<circle cx='12' cy='12' r='${ring ? 3.2 : 2.4}' fill='${dot}' stroke='none'/>` : '';
    const halo = ring ? `<circle cx='18.5' cy='5.5' r='5' fill='${dot}' stroke='none'/>` : '';
    const svg = `<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='${css('--muted')}' stroke-width='2' stroke-linecap='round'><circle cx='12' cy='12' r='7.5'/><path d='M12 2v3.5M12 18.5V22M2 12h3.5M18.5 12H22'/>${d}${halo}</svg>`;
    const href = 'data:image/svg+xml,' + encodeURIComponent(svg);
    if (fav && href !== lastFav) { fav.href = href; lastFav = href; }
  }
  const getSeen = () => { try { return localStorage.getItem(SEEN_KEY) || ''; } catch (e) { return ''; } };
  const setSeen = v => { try { localStorage.setItem(SEEN_KEY, v); } catch (e) { } };

  function show() {
    const local = window.jobhunterTab.local;
    const s = local || tabStatus(last, getSeen(), Date.now());
    if (s.state === 'running') { blink = !blink; drawFav(blink ? css('--accent') : '', false); }
    else if (s.state === 'done') drawFav(css('--ok'), true);
    else if (s.state === 'failed') drawFav(css('--bad'), true);
    else drawFav(css('--accent'), false);
    document.title = s.prefix + baseTitle;
    // "done" was seen for 10 s: fade it (for a run by the mark, for a page action by itself)
    if (s.state === 'done' && document.visibilityState === 'visible' && document.hasFocus()) {
      if (!seenSince) seenSince = Date.now();
      else if (Date.now() - seenSince > 10000) {
        seenSince = 0;
        if (local) window.jobhunterTab.local = null; else if (last) setSeen(last.started);
      }
    } else if (s.state !== 'done') seenSince = 0;
    // the badge is only for the run: other tabs don't see a page's action
    const p = tabStatus(last, getSeen(), Date.now());
    if (!el || document.body.classList.contains('no-pill')) return;
    el.hidden = p.state === 'idle';
    el.classList.toggle('done', p.state === 'done');
    el.classList.toggle('failed', p.state === 'failed');
    if (!el.hidden) { text.textContent = p.pill; el.title = p.pill + ' — open the pipeline'; }
  }

  async function poll() {
    // the server did not answer (restart or crash): mark the last response, the next successful poll clears the mark
    try { last = await (await fetch('/api/progress')).json(); } catch (e) { if (last) last = { ...last, offline: true }; }
    show();
    document.dispatchEvent(new CustomEvent('jobhunter:progress', { detail: last }));
  }
  let timer = 0, timerWindow = window;
  window.jobhunterRun = { clock(win) {
    try { timerWindow.clearInterval(timer); } catch (e) { /* the window is already closed, the timer died with it */ }
    timerWindow = win;
    timer = win.setInterval(poll, 3000);
  } };
  // state: running / done / failed / idle; prefix is what to prepend to the title
  window.jobhunterTab = { local: null, set(state) { this.local = state; seenSince = 0; show(); } };
  if (el) el.addEventListener('click', () => location.href = '/pipeline');
  poll(); window.jobhunterRun.clock(window); setInterval(show, 1000);
  window.addEventListener('storage', e => { if (e.key === SEEN_KEY) show(); });
})();
