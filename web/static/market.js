// "CV vs market" → "LinkedIn profile": the pasted text -> POST /api/market/linkedin -> the same bars as for the CV.
// The text is not stored anywhere; LinkedIn is not read.
const liForm = document.getElementById('li-form');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const bar = (name, share, ok, yes, no) =>
  `<div class="hbar kw ${ok ? 'pdf' : 'none'}"><span class="hb-label">${esc(name)}</span>` +
  `<span class="hb-track"><i style="width:${share}%"></i></span><span class="hb-val">${share}% · ${ok ? yes : no}</span></div>`;

liForm?.addEventListener('submit', async e => {
  e.preventDefault();
  const status = document.getElementById('li-status');
  const button = liForm.querySelector('button[type=submit]');
  button.disabled = true;
  status.textContent = 'Comparing…';
  const day = new URLSearchParams(location.search).get('day') || '';
  try {
    const r = await fetch('/api/market/linkedin', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: liForm.text.value, day }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'failed');
    show(d);
    status.textContent = '';
  } catch (err) {
    status.textContent = '⚠️ ' + err.message;
  } finally {
    button.disabled = false;
  }
});

function show(d) {
  document.getElementById('li-result').hidden = false;
  document.getElementById('li-headline').textContent = 'Headline: ' + (d.headline || '—');
  const chips = list => list.map(m => `<span class="chip">${esc(m)}</span>`).join(' ');
  const missing = [];
  if (d.missing_titles.length) missing.push(`Your role is called this, but the headline lacks it: ${chips(d.missing_titles)}`);
  if (d.missing.length) missing.push(`Common market technologies missing from the text: ${chips(d.missing)}`);
  document.getElementById('li-missing').innerHTML = missing.length
    ? missing.map(m => `<div class="missing">${m}</div>`).join('')
    : '<div class="muted small">The common technologies and role titles are in the profile.</div>';
  document.getElementById('li-titles').innerHTML = d.titles.map(t => bar(t.name, t.share, t.in_headline, 'in the headline', 'missing')).join('');
  document.getElementById('li-keywords').innerHTML = d.keywords.map(k => bar(k.name, k.share, k.in_text, 'present', 'missing')).join('');
}
