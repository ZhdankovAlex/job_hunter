// Prep: the "Build" tab (materials for a vacancy, a server form) and "Stories", a bank of STAR stories
// [[stories]] -> PUT /api/cv-base/stories. "Draft from an item" splits an experience or project item into Action
// (what was done) and Result (phrases with numbers); a person writes the Situation, nothing is invented.
const data = JSON.parse(document.getElementById('prep-data').textContent);
const state = { stories: data.stories.stories };
const $ = id => document.getElementById(id);

// --- tabs ---------------------------------------------------------------------------------------------
function showTab(name) {
  document.querySelectorAll('[data-pane]').forEach(p => { p.hidden = p.dataset.pane !== name; });
  document.querySelectorAll('.pf-tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === name));
  document.querySelectorAll('.pf-save[data-for]').forEach(n => { n.hidden = n.dataset.for !== name; });
  history.replaceState(null, '', location.search + '#' + name);
}
document.querySelectorAll('.pf-tabs button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
showTab(location.hash === '#stories' ? 'stories' : 'build');

// --- state -------------------------------------------------------------------------------------------
let dirty = false;
const changed = () => { dirty = true; $('stories-status').textContent = '● not saved'; };
window.addEventListener('beforeunload', e => { if (dirty) e.preventDefault(); });
let open = null;  // the story open for editing

const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(c => c !== null && c !== undefined && c !== false));
  return node;
};
const input = (obj, key, props = {}) => {
  const node = el(props.rows ? 'textarea' : 'input', props);
  node.value = Array.isArray(obj[key]) ? obj[key].join(', ') : obj[key];
  node.addEventListener('input', () => {
    obj[key] = Array.isArray(obj[key]) ? node.value.split(',').map(s => s.trim()).filter(Boolean) : node.value;
    changed();
  });
  return node;
};
const plain = text => text.replace(/\*\*/g, '').trim();

// --- draft from an item ----------------------------------------------------------------------------------
// "**Built X:** did A; did B. Raised hit@1 from 46% to 79%." -> title "Built X", Action is what was done,
// Result is phrases with a measurable outcome. Merely "has a number" does not work: numbers appear in names too (BM25, Python 3.8).
// The first phrase of an item is always Action; with no outcome Result stays empty and a person writes it.
const METRIC_RX = /\d+(?:[.,]\d+)?\s*(?:%|ms\b|s\b|sec|min|hours?\b|days?\b|weeks?\b|x\b|×|times\b)|\bfrom\b[^.;]*\d[^.;]*\bto\b\s*~?\d|\b(?:by|to)\s+~?\d+(?:[.,]\d+)?\s*%/i;
function fromBullet(story, bullet) {
  const text = plain(bullet.text);
  const parts = text.split(/(?<=[.;])\s+/).map(s => s.trim()).filter(Boolean);
  const results = parts.filter((p, k) => k > 0 && METRIC_RX.test(p));
  if ((story.action || story.result) && !confirm('Replace Action and Result with the item text?')) return false;
  const bold = bullet.text.match(/\*\*(.+?)\*\*/);
  if (!story.title.trim() && bold) story.title = bold[1].replace(/[:.]\s*$/, '');
  // the parts were separated by ";": after splitting each becomes a phrase: capitalised and with a period
  const sentence = p => (p[0].toUpperCase() + p.slice(1)).replace(/;$/, '.');
  story.action = parts.filter(p => !results.includes(p)).map(sentence).join(' ');
  story.result = results.map(sentence).join(' ');
  story.topics = [...new Set([...story.topics, ...bullet.topics])];
  story.draft = true;
  return true;
}

// --- story list --------------------------------------------------------------------------------------
function render() {
  $('story-list').replaceChildren(...state.stories.map((story, i) => {
    const head = el('div', { className: 'pf-job-info', title: 'click to edit' },
      el('div', { className: 'pf-job-title' }, el('b', { textContent: story.title || 'Untitled' }),
        story.draft ? el('span', { className: 'tag warn', textContent: 'draft' }) : null,
        el('span', { className: 'pf-caret', textContent: open === story ? ' ▴' : ' ▾' })),
      el('div', { className: 'muted small', textContent: [
        story.source ? 'from experience: ' + story.source : '',
        story.questions.map(q => data.labels[q] || q).join(', '),
      ].filter(Boolean).join(' · ') || 'not tied to any question' }));
    head.addEventListener('click', () => { open = open === story ? null : story; render(); });
    const del = el('button', { type: 'button', className: 'pf-icon', textContent: '✕', title: 'delete the story' });
    del.addEventListener('click', () => {
      if (confirm(`Delete the story “${story.title}”?`)) { state.stories.splice(i, 1); changed(); render(); }
    });
    const card = el('section', { className: 'card pf-job' },
      el('div', { className: 'pf-job-head' }, head, el('span', { className: 'pf-actions' }, del)));
    if (open === story) card.append(editor(story));
    return card;
  }));
  $('stories-count').textContent = state.stories.length;
}

function editor(story) {
  const source = el('select', {}, el('option', { value: '', textContent: '— not linked —' }),
    ...data.sources.map(s => el('option', { value: s.source, textContent: s.source, selected: s.source === story.source })));
  const bullets = el('select', { className: 'grow' });
  const fillBullets = () => {
    const found = data.sources.find(s => s.source === story.source);
    bullets.replaceChildren(el('option', { value: '', textContent: found ? 'draft from an item…' : 'first pick a job or project' }),
      ...(found ? found.bullets.map((b, k) => el('option', { value: k, textContent: plain(b.text).slice(0, 110) })) : []));
    bullets.disabled = !found;
  };
  source.addEventListener('change', () => { story.source = source.value; changed(); fillBullets(); render(); });
  bullets.addEventListener('change', () => {
    const found = data.sources.find(s => s.source === story.source);
    if (found && bullets.value !== '' && fromBullet(story, found.bullets[Number(bullets.value)])) { changed(); render(); }
    else bullets.value = '';
  });
  fillBullets();

  const questions = el('div', { className: 'story-questions' }, el('span', { className: 'muted small', textContent: 'Fits the questions:' }),
    ...Object.entries(data.questions).map(([key, question]) => {
      const box = el('input', { type: 'checkbox', checked: story.questions.includes(key) });
      box.addEventListener('change', () => {
        story.questions = Object.keys(data.questions).filter(k => k === key ? box.checked : story.questions.includes(k));
        changed();
      });
      return el('label', { className: 'inline', title: question }, box, data.labels[key] || key);
    }));
  const draft = el('input', { type: 'checkbox', checked: story.draft });
  draft.addEventListener('change', () => { story.draft = draft.checked; changed(); render(); });

  return el('div', { className: 'pf-job-edit' },
    el('div', { className: 'row2' }, el('label', {}, 'Title', input(story, 'title', { placeholder: 'Latency fix' })),
      el('label', {}, 'From experience', source)),
    el('div', { className: 'pf-row-fields' }, bullets),
    el('label', {}, 'Situation: what was before', input(story, 'situation', { rows: 2,
      placeholder: 'Context and the problem: write it yourself, a CV bullet usually lacks it' })),
    el('label', {}, 'Action: what you did', input(story, 'action', { rows: 3 })),
    el('label', {}, 'Result: what came out, in numbers', input(story, 'result', { rows: 2 })),
    questions,
    el('div', { className: 'pf-row-fields' },
      el('label', { className: 'grow' }, 'Topics', input(story, 'topics', { placeholder: 'performance, sql' })),
      el('label', { className: 'inline', title: 'check the wording before the interview' }, draft, 'draft')));
}

$('add-story').addEventListener('click', () => {
  const story = { title: '', questions: [], topics: [], draft: true, source: '', situation: '', action: '', result: '', extra: {} };
  state.stories.push(story);
  open = story;
  changed();
  render();
});

$('stories-form').addEventListener('submit', async e => {
  e.preventDefault();
  const status = $('stories-status');
  status.textContent = 'Saving…';
  const r = await fetch('/api/cv-base/stories', { method: 'PUT', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ stories: state.stories }) });
  const d = await r.json();
  if (!r.ok) {
    status.textContent = '⚠️ ' + (typeof d.detail === 'string' ? d.detail
      : 'check: ' + d.detail.map(x => {
        const [, n, field] = x.loc;
        return `history ${typeof n === 'number' ? n + 1 : n}${field ? ' → ' + field : ''}`;
      }).join('; '));
    return;
  }
  state.stories = d.stories;
  dirty = false;
  open = null;
  render();
  status.textContent = '✔ saved: shows in the next prep';
});

render();
