// Search settings, the "Companies" and "Filters and sources" tabs: companies.txt, staffing_blacklist.txt, settings.toml
(() => {
  const call = (url, method, body) => fetch(url, { method, headers: { 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined }).then(async r => {
    if (r.status === 204) return null;
    const data = await r.json();
    if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail
      : (data.detail || []).map(d => `${(d.loc || []).slice(1).join('.')}: ${d.msg}`).join('; '));
    return data;
  });
  const lines = text => text.split('\n').map(s => s.trim()).filter(Boolean);
  const status = (el, text, bad) => { el.textContent = text; el.classList.toggle('bad', !!bad); };

  // --- company: the form on top, the table is a view, "edit" fills the form ---
  const form = document.getElementById('company-form');
  if (form) {
    const st = document.getElementById('company-status');
    const del = document.getElementById('company-delete');
    const fill = c => {
      form.old.value = c ? c.name : '';
      form.name.value = c ? c.name : '';
      form.score.value = c ? c.score : 0;
      form.note.value = c ? c.note : '';
      form.brands.value = c ? c.brands.join(', ') : '';
      form.staffing.checked = c ? c.staffing : false;
      form.querySelectorAll('[name=ind]').forEach(b => { b.checked = !!c && c.industries.includes(b.value); });
      del.hidden = !c;
      status(st, c ? `Editing: ${c.name}` : 'New company');
    };
    const rows = [...document.querySelectorAll('#company-table tbody tr')];
    rows.forEach(tr => tr.querySelector('.edit').addEventListener('click', () => {
      fill(JSON.parse(tr.dataset.company));
      document.getElementById('company-card').scrollIntoView({ behavior: 'smooth' });
      form.name.focus();
    }));
    document.getElementById('company-new').addEventListener('click', () => { fill(null); form.name.focus(); });
    form.addEventListener('submit', e => {
      e.preventDefault();
      const body = { name: form.name.value.trim(), score: Number(form.score.value), note: form.note.value.trim(),
        brands: form.brands.value.split(',').map(s => s.trim()).filter(Boolean), staffing: form.staffing.checked,
        industries: [...form.querySelectorAll('[name=ind]:checked')].map(b => b.value) };
      const old = form.old.value;
      call(old ? `/api/search/companies/${encodeURIComponent(old)}` : '/api/search/companies', old ? 'PUT' : 'POST', body)
        .then(() => { history.replaceState(null, "", `?edit=${encodeURIComponent(body.name)}#companies`); location.reload(); })
        .catch(err => status(st, '⚠️ ' + err.message, true));
    });
    del.addEventListener('click', () => {
      const old = form.old.value;
      if (!old || !confirm(`Remove “${old}” from companies.txt?`)) return;
      call(`/api/search/companies/${encodeURIComponent(old)}`, 'DELETE')
        .then(() => { location.href = '/search#companies'; }).catch(err => status(st, '⚠️ ' + err.message, true));
    });
    const q = document.getElementById('cq');
    q.addEventListener('input', () => {
      const s = q.value.trim().toLowerCase();
      rows.forEach(tr => { tr.hidden = !!s && !tr.textContent.toLowerCase().includes(s); });
    });
    // the "edit" link from other pages: /search?edit=<company>#companies
    const want = new URLSearchParams(location.search).get('edit');
    if (want) {
      const tr = rows.find(r => JSON.parse(r.dataset.company).name.toLowerCase() === want.toLowerCase());
      if (tr) fill(JSON.parse(tr.dataset.company));
      else { fill(null); form.name.value = want; }
    }
  }

  // --- ban list and staffing companies ---
  const banned = document.getElementById('banned-form');
  if (banned) banned.addEventListener('submit', e => {
    e.preventDefault();
    const st = document.getElementById('banned-status');
    call('/api/search/settings', 'PUT', { values: { banned_companies: lines(banned.banned.value) } })
      .then(() => status(st, 'Saved')).catch(err => status(st, '⚠️ ' + err.message, true));
  });
  const staffing = document.getElementById('staffing-form');
  if (staffing) staffing.addEventListener('submit', e => {
    e.preventDefault();
    const st = document.getElementById('staffing-status');
    call('/api/search/staffing', 'PUT', { text: staffing.text.value })
      .then(r => status(st, `Saved: ${r.names} names, ${r.patterns} patterns`))
      .catch(err => status(st, '⚠️ ' + err.message, true));
  });

  // --- filters: the simple keys of settings.toml ---
  const fields = document.getElementById('fields-form');
  if (fields) fields.addEventListener('submit', e => {
    e.preventDefault();
    const st = document.getElementById('fields-status');
    const values = {};
    fields.querySelectorAll('[data-kind]').forEach(el => {
      const kind = el.dataset.kind;
      values[el.name] = kind === 'bool' ? el.checked : kind === 'list' ? lines(el.value)
        : kind === 'int' ? parseInt(el.value, 10) : kind === 'float' ? Number(el.value) : el.value;
    });
    call('/api/search/settings', 'PUT', { values })
      .then(() => status(st, 'Saved: applies from the next run'))
      .catch(err => status(st, '⚠️ ' + err.message, true));
  });

  // --- source sections: a TOML fragment ---
  document.querySelectorAll('.section-form').forEach(f => f.addEventListener('submit', e => {
    e.preventDefault();
    const st = f.querySelector('.status');
    call(`/api/search/settings/${f.dataset.key}`, 'PUT', { toml: f.toml.value })
      .then(() => status(st, 'Saved')).catch(err => status(st, '⚠️ ' + err.message, true));
  }));
})();
