// A mini run window above all windows (Document Picture-in-Picture: Chrome and Edge) and a system notification when the
// run ends. It has no polling of its own: pill.js hands out the /api/progress response via the jobhunter:progress event.
// The window opens only on a click (a browser requirement) and closes when the hunter tab goes to another page.
// One notification per run: a mark (the start time) in localStorage, key jobhunter.run-notified.
const NOTIFY_FRESH_MS = 10 * 60 * 1000;

// the end of the whole queue, not of one script: after applications.py main.py still runs. A manual stop is not news
function runEnded(d) {
  if (!d || !['done', 'failed', 'interrupted'].includes(d.status)) return false;
  const queue = d.queue || [];
  return !queue.length || queue[queue.length - 1].split(' ')[0] === `${d.script}.py`;
}

function failReason(d) {
  const stage = (d.stages || []).find(s => s.status === 'failed' || s.key === d.stage);
  const where = stage ? `at “${stage.title}”` : '';
  if (d.status === 'interrupted') return ['process interrupted', where].filter(Boolean).join(' ');
  const error = [...(d.errors || [])].reverse().find(e => e.level === 'ERROR' || e.level === 'CRITICAL');
  // log.exception has a generic message ("Run interrupted"); the point is in the last line of the traceback
  const what = error ? (error.trace ? error.trace.trim().split('\n').pop() : error.message) : '';
  return [where, what].filter(Boolean).join(': ') || 'details on Pipeline';
}

function runResult(d) {
  if (d.status !== 'done') return `Failed: ${failReason(d)}`;
  const c = d.counters || {};
  if (c.new == null) return d.script === 'applications' ? 'Done: mail processed' : 'Done';
  return `Done: ${c.new + (c.telegram || 0)} vacancies, ${c.new_today || 0} new`;
}

function clock(sec) {
  sec = Math.max(0, Math.round(sec));
  const m = Math.floor(sec / 60);
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m}:${String(sec % 60).padStart(2, '0')}`;
}

// what to show in the window: state is idle / running / done / failed; title is the big line; percent and eta only while running
function miniView(d) {
  const view = { state: 'idle', status: 'job-hunter', title: 'No runs yet', percent: null, eta: '' };
  if (!d) return view;
  if (d.offline) return { ...view, state: 'offline', status: 'no connection to the server',
                          title: 'The server is not responding, the run stopped with it. Start python -m web' };
  const status = `${d.next_script || `${d.script}.py`} · `;
  if (d.status === 'running') {
    const stage = (d.stages || []).find(s => s.key === d.stage);
    return { state: 'running', status: status + 'running', percent: d.percent || 0,
             title: d.next_script ? `Starting ${d.next_script}…` : stage ? stage.title : 'Run in progress',
             eta: d.eta_total != null ? `until the end ≈ ${clock(d.eta_total)}` : '' };
  }
  if (d.status === 'stopped') return { ...view, status: status + 'stopped', title: 'Run stopped' };
  const ok = d.status === 'done';
  return { ...view, state: ok ? 'done' : 'failed', status: status + (ok ? 'done' : 'failed'), title: runResult(d) };
}

function shouldNotify(d, notified, now) {
  return runEnded(d) && notified !== d.started && now - new Date(d.updated).getTime() < NOTIFY_FRESH_MS;
}

if (typeof module !== 'undefined') module.exports = { runEnded, runResult, miniView, shouldNotify };

if (typeof document !== 'undefined') (function mini() {
  const NOTIFIED_KEY = 'jobhunter.run-notified';
  const pipButtons = document.querySelectorAll('[data-mini]');
  const askLinks = document.querySelectorAll('[data-notify]');
  const canNotify = 'Notification' in window;
  let last = null, pip = null;

  const getNotified = () => { try { return localStorage.getItem(NOTIFIED_KEY) || ''; } catch (e) { return ''; } };
  const setNotified = v => { try { localStorage.setItem(NOTIFIED_KEY, v); } catch (e) { } };

  // the fresh report, like "Review new" on Today
  async function reportUrl() {
    try {
      const [newest] = await (await fetch('/api/reports')).json();
      if (newest) return `/reports?file=${encodeURIComponent(newest.file)}&mode=new`;
    } catch (e) { /* the server is off: the reports page opens */ }
    return '/reports';
  }

  // from the mini window: raise the hunter tab and navigate in it; if the browser refuses, a new tab
  function goTo(url) {
    window.focus();
    setTimeout(async () => {
      const target = typeof url === 'function' ? await url() : url;
      if (!document.hasFocus() && window.open(target, '_blank')) return;
      if (target !== location.pathname + location.search) location.assign(target);
    }, 300);
  }

  function draw() {
    if (!pip) return;
    const v = miniView(last), $ = id => pip.document.getElementById(id);
    pip.document.body.className = `mini ${v.state}`;
    $('mini-status').textContent = v.status;
    $('mini-title').textContent = v.title;
    $('mini-title').title = v.title;
    $('mini-run').hidden = v.state !== 'running';
    $('mini-fill').style.width = `${v.percent || 0}%`;
    $('mini-pct').textContent = v.percent != null ? `${v.percent}%` : '';
    $('mini-eta').textContent = v.eta;
    $('mini-report').hidden = v.state !== 'done' && v.state !== 'failed';
    // the browser's own button brings the tab back anyway; Pipeline is needed only for the details of a failure
    $('mini-pipeline').hidden = v.state !== 'failed';
  }

  function syncTheme() {
    if (!pip) return;
    const theme = document.documentElement.dataset.theme;
    if (theme) pip.document.documentElement.dataset.theme = theme; else delete pip.document.documentElement.dataset.theme;
  }
  new MutationObserver(syncTheme).observe(document.documentElement, { attributeFilter: ['data-theme'] });

  async function open() {
    if (pip) return;
    const win = await window.documentPictureInPicture.requestWindow({ width: 320, height: 130 });
    pip = win;
    win.document.title = 'job-hunter';
    // the same tokens as in the UI, and the window's styles
    for (const name of ['tokens.css', 'mini.css']) {
      const link = win.document.createElement('link');
      link.rel = 'stylesheet';
      link.href = new URL(`/static/${name}${new URL(document.querySelector('link[href*="tokens.css"]').href).search}`, location.href).href;
      win.document.head.append(link);
    }
    win.document.body.innerHTML = `
      <div class="mini-head"><i class="mini-dot"></i><span id="mini-status"></span></div>
      <div id="mini-title"></div>
      <div id="mini-run">
        <div class="mini-bar"><i id="mini-fill"></i></div>
        <div class="mini-meta"><b id="mini-pct"></b><span id="mini-eta"></span></div>
      </div>
      <div class="mini-actions">
        <button type="button" class="primary" id="mini-report">Open report</button>
        <button type="button" id="mini-pipeline">Pipeline</button>
      </div>`;
    win.document.getElementById('mini-report').addEventListener('click', () => goTo(reportUrl));
    win.document.getElementById('mini-pipeline').addEventListener('click', () => goTo('/pipeline'));
    // polling ticks on the mini window's timer: the browser stretches a background tab's timers to a minute, but the window is always visible
    window.jobhunterRun.clock(win);
    win.addEventListener('pagehide', () => { pip = null; window.jobhunterRun.clock(window); });
    syncTheme();
    draw();
  }

  function notify() {
    if (!canNotify || Notification.permission !== 'granted' || !shouldNotify(last, getNotified(), Date.now())) return;
    setNotified(last.started);  // before showing: neighbouring tabs see the mark and stay quiet
    try {
      const note = new Notification(last.status === 'done' ? 'job-hunter: run finished' : 'job-hunter: run failed',
                                    { body: runResult(last), tag: `jobhunter-run-${last.started}` });
      note.onclick = async () => { window.focus(); note.close(); location.assign(await reportUrl()); };
    } catch (e) { /* a browser without notifications from a page */ }
  }

  function showAsk() {
    askLinks.forEach(a => { a.hidden = !canNotify || Notification.permission !== 'default'; });
  }

  if ('documentPictureInPicture' in window) {
    pipButtons.forEach(b => { b.hidden = false; b.addEventListener('click', () => open().catch(e => alert(`The mini window did not open: ${e.message}`))); });
  }
  // permission only on a click on the link; a run that has already ended is not news
  askLinks.forEach(a => a.addEventListener('click', async () => {
    if (await Notification.requestPermission() === 'granted' && runEnded(last)) setNotified(last.started);
    showAsk();
  }));
  showAsk();
  document.addEventListener('jobhunter:progress', e => { last = e.detail; draw(); notify(); });
})();
