// Recent jobs panel on HOME. Loaded after ui.js.

// Recent jobs panel (HOME)
// One merged list: every finished job, with the video files it produced.
// Each file has Play (or Unlock when encrypted) and Encrypt, like Metrics.
const _JOB_FILES_SHOWN = 6;
let _jobFileIndex = [];   // flat list so onclick handlers need no escaped paths

function _jobFileButtons(f) {
  const i = _jobFileIndex.push(f) - 1;
  if (!f.exists) return '<span class="jf-missing" title="The file is no longer on disk">missing</span>';
  if (f.encrypted) {
    return '<button class="btn-play-sm btn-enc x-act" title="Encrypted. Click to unlock and play" ' +
      'aria-label="Unlock and play ' + escHtml(f.name) + '"' + svcsOn('click', '_jobUnlock', [i]) + '>Unlock</button>' +
      '<span class="x-badge is-on" title="Already encrypted">Locked</span>';
  }
  return (f.url
      ? '<button class="btn-play-sm x-act" aria-label="Play ' + escHtml(f.name) + '"' + svcsOn('click', '_jobPlay', [i]) + '>Play</button>'
      : '') +
    '<button class="btn-play-sm x-act" title="Encrypt this video" aria-label="Encrypt ' + escHtml(f.name) +
    '"' + svcsOn('click', '_jobEncrypt', [i]) + '>Encrypt</button>';
}
function _jobPlay(i)    { const f = _jobFileIndex[i]; if (f) playSegment(f.url, f.path); }
function _jobUnlock(i)  { const f = _jobFileIndex[i]; if (f) promptDecrypt(f.path); }
function _jobEncrypt(i) { const f = _jobFileIndex[i]; if (f) promptEncryptSegment(f.path); }
function _clearJobFilters() {
  _setJobView(window.JobFilters.clearFilters(_jobView));
}

function _jobShowAll(el, i) {
  const box = document.getElementById('job-files-' + i);
  if (!box) return;
  box.querySelectorAll('.job-file.is-extra').forEach(n => n.style.display = '');
  el.remove();
}

// "Today: 12 clips, 1.4 GB saved". Counts runs that ended since local
// midnight; space saved only from jobs that recorded both sizes.
function _renderJobsSummary(jobs) {
  let box = document.getElementById('jobs-summary');
  const list = document.getElementById('jobs-list');
  if (!box && list && list.parentNode) {
    box = document.createElement('div');
    box.id = 'jobs-summary';
    box.className = 'jobs-summary';
    list.parentNode.insertBefore(box, list);
  }
  if (!box) return;
  const midnight = new Date(); midnight.setHours(0, 0, 0, 0);
  const since = midnight.getTime() / 1000;
  let clips = 0, saved = 0, runs = 0;
  (jobs || []).forEach((j) => {
    if (j.kind === 'retention' || !(j.ended_at >= since)) return;
    if (String(j.status || 'completed') === 'error') return;
    const c = j.counts || {};
    runs++;
    clips += j.kind === 'autocompress' ? (c.compressed || 0) : 1;
    if (j.bytes_in > 0 && j.bytes_out > 0) saved += Math.max(0, j.bytes_in - j.bytes_out);
  });
  if (!runs) { box.hidden = true; box.textContent = ''; return; }
  box.hidden = false;
  box.innerHTML = 'Today: <b>' + clips + (clips === 1 ? ' clip' : ' clips') + '</b>' +
    (saved > 0 ? ', <b>' + fmtBytes(saved) + '</b> saved' : '');
}

// Recent jobs: filter and sort (pure logic lives in job_filters.js)
// The full fetched list stays in _allJobs; the toolbar edits _jobView and
// only the list below it re-renders, so typing in the search box never loses
// focus when the status poll reloads the jobs.
const _JOB_VIEW_KEY = 'svcs.jobs.view.v1';
const _JF = () => (typeof window !== 'undefined' && window.JobFilters) || null;
let _allJobs = [];
let _jobView = _loadJobView();
let _jobToolbarBuilt = false;

function _loadJobView() {
  const jf = _JF();
  if (!jf) return null;
  try { return jf.normalizeState(JSON.parse(localStorage.getItem(_JOB_VIEW_KEY) || 'null')); }
  catch (e) { return jf.defaultState(); }
}
function _saveJobView() {
  try { localStorage.setItem(_JOB_VIEW_KEY, JSON.stringify(_jobView)); } catch (e) { /* private mode */ }
}
function _setJobView(patch) {
  const jf = _JF();
  if (!jf) return;
  _jobView = jf.normalizeState(Object.assign({}, _jobView, patch));
  _saveJobView();
  _syncJobToolbar();
  _renderJobList();
}

function _jfCheckGroup(name, legend, items) {
  return '<fieldset class="jf-group"><legend>' + escHtml(legend) + '</legend>' +
    items.map(([value, label]) =>
      '<label class="jf-check"><input type="checkbox" data-jf-list="' + name + '" value="' + escHtml(value) + '"> ' +
      escHtml(label) + '</label>').join('') + '</fieldset>';
}

// Builds the controls once from the constants in job_filters.js, so labels
// live in one place, then wires every input to _setJobView.
function _buildJobToolbar() {
  const jf = _JF();
  const bar = document.getElementById('jobs-toolbar');
  const panel = document.getElementById('jf-panel');
  if (!jf || !bar || !panel || _jobToolbarBuilt) return;
  _jobToolbarBuilt = true;
  bar.hidden = false;
  const sortSel = document.getElementById('jf-sort');
  sortSel.innerHTML = Object.entries(jf.SORTS).map(([k, v]) =>
    '<option value="' + k + '">' + escHtml(v.label) + '</option>').join('');
  panel.innerHTML =
    _jfCheckGroup('status', 'Status', jf.STATUSES.map(s => [s, s.charAt(0).toUpperCase() + s.slice(1)])) +
    _jfCheckGroup('mode', 'Mode', jf.MODES.map(m => [m, 'Mode ' + m + ', ' + jf.MODE_NAMES[m]])) +
    _jfCheckGroup('kind', 'Type', Object.entries(jf.KINDS)) +
    '<fieldset class="jf-group"><legend>When</legend>' +
      '<select id="jf-range" aria-label="Date range"><option value="">Any time</option>' +
      Object.entries(jf.RANGES).map(([k, v]) => '<option value="' + k + '">' + escHtml(v) + '</option>').join('') +
      '</select>' +
      '<span id="jf-dates" class="jf-dates" hidden>' +
        '<label>From <input type="date" id="jf-from"></label>' +
        '<label>To <input type="date" id="jf-to"></label></span></fieldset>' +
    '<fieldset class="jf-group"><legend>Preset</legend>' +
      '<select id="jf-preset" aria-label="Preset"><option value="">Any preset</option></select></fieldset>' +
    '<fieldset class="jf-group"><legend>Input size (MB)</legend>' +
      '<input type="number" min="0" step="any" id="jf-in-min" placeholder="min" aria-label="Minimum input size in MB">' +
      '<input type="number" min="0" step="any" id="jf-in-max" placeholder="max" aria-label="Maximum input size in MB"></fieldset>' +
    '<fieldset class="jf-group"><legend>Output size (MB)</legend>' +
      '<input type="number" min="0" step="any" id="jf-out-min" placeholder="min" aria-label="Minimum output size in MB">' +
      '<input type="number" min="0" step="any" id="jf-out-max" placeholder="max" aria-label="Maximum output size in MB"></fieldset>' +
    '<fieldset class="jf-group"><legend>Space saved</legend>' +
      '<label>At least <input type="number" min="0" max="100" step="1" id="jf-savings" aria-label="Minimum percent saved"> %</label>' +
      '<label class="jf-check"><input type="checkbox" id="jf-has-files"> Only jobs with files on disk</label></fieldset>';

  const on = (id, ev, fn) => { const el = document.getElementById(id); if (el) el.addEventListener(ev, fn); };
  on('jf-q', 'input', e => _setJobView({ q: e.target.value }));
  on('jf-sort', 'change', e => _setJobView({ sort: e.target.value }));
  on('jf-range', 'change', e => _setJobView({ range: e.target.value }));
  on('jf-from', 'change', e => _setJobView({ dateFrom: e.target.value }));
  on('jf-to', 'change', e => _setJobView({ dateTo: e.target.value }));
  on('jf-preset', 'change', e => _setJobView({ preset: e.target.value }));
  on('jf-in-min', 'input', e => _setJobView({ inMinMB: e.target.value }));
  on('jf-in-max', 'input', e => _setJobView({ inMaxMB: e.target.value }));
  on('jf-out-min', 'input', e => _setJobView({ outMinMB: e.target.value }));
  on('jf-out-max', 'input', e => _setJobView({ outMaxMB: e.target.value }));
  on('jf-savings', 'input', e => _setJobView({ savingsMin: e.target.value }));
  on('jf-has-files', 'change', e => _setJobView({ hasFiles: e.target.checked }));
  panel.addEventListener('change', (e) => {
    const name = e.target && e.target.getAttribute('data-jf-list');
    if (!name) return;
    const picked = Array.from(panel.querySelectorAll('input[data-jf-list="' + name + '"]:checked')).map(x => x.value);
    _setJobView({ [name]: picked });
  });
  on('jf-toggle', 'click', () => {
    const open = panel.hidden;
    panel.hidden = !open;
    document.getElementById('jf-toggle').setAttribute('aria-expanded', String(open));
  });
  const chips = document.getElementById('jf-chips');
  if (chips) chips.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-jf-chip]');
    if (!btn) return;
    const id = btn.getAttribute('data-jf-chip');
    if (id === '*') { _setJobView(jf.clearFilters(_jobView)); return; }
    const chip = jf.activeFilterChips(_jobView).find(c => c.id === id);
    if (chip) _setJobView(chip.patch);
  });
  _syncJobToolbar();
}

// Writes _jobView back into the inputs (after a chip is removed, Clear all,
// or a restore from localStorage). Skips the focused field so typing is
// never interrupted.
function _syncJobToolbar() {
  const jf = _JF();
  if (!jf || !_jobToolbarBuilt) return;
  const v = _jobView;
  const set = (id, val) => {
    const el = document.getElementById(id);
    if (!el || el === document.activeElement) return;
    if (el.type === 'checkbox') el.checked = !!val; else el.value = val;
  };
  set('jf-q', v.q); set('jf-sort', v.sort); set('jf-range', v.range);
  set('jf-from', v.dateFrom); set('jf-to', v.dateTo);
  set('jf-in-min', v.inMinMB); set('jf-in-max', v.inMaxMB);
  set('jf-out-min', v.outMinMB); set('jf-out-max', v.outMaxMB);
  set('jf-savings', v.savingsMin); set('jf-has-files', v.hasFiles);
  document.querySelectorAll('#jf-panel input[data-jf-list]').forEach((el) => {
    el.checked = (v[el.getAttribute('data-jf-list')] || []).includes(el.value);
  });
  const dates = document.getElementById('jf-dates');
  if (dates) dates.hidden = v.range !== 'custom';
  // Preset options come from the jobs themselves; keep a chosen preset
  // listed even if the jobs that used it have scrolled out of history.
  const presetSel = document.getElementById('jf-preset');
  if (presetSel) {
    const opts = jf.presetOptions(_allJobs);
    if (v.preset && !opts.includes(v.preset)) opts.push(v.preset);
    presetSel.innerHTML = '<option value="">Any preset</option>' +
      opts.map(p => '<option value="' + escHtml(p) + '">' + escHtml(p) + '</option>').join('');
    presetSel.value = v.preset;
  }
  const n = jf.activeFilterChips(v).length;
  const badge = document.getElementById('jf-badge');
  if (badge) badge.textContent = n ? '(' + n + ')' : '';
}

function _renderJobChips() {
  const jf = _JF();
  const box = document.getElementById('jf-chips');
  if (!jf || !box) return;
  const chips = jf.activeFilterChips(_jobView);
  box.hidden = !chips.length;
  box.innerHTML = chips.map(c =>
    '<button type="button" class="jf-chip" data-jf-chip="' + escHtml(c.id) + '" aria-label="Remove filter ' +
    escHtml(c.label) + '">' + escHtml(c.label) + ' <span aria-hidden="true">×</span></button>').join('') +
    (chips.length > 1 ? '<button type="button" class="jf-chip jf-clear" data-jf-chip="*">Clear all</button>' : '');
}

// Only for jobs where the graphics card did work, not for what was selected.
function _jobGpuBadge(c) {
  if (!Array.isArray(c.gpu) || !c.gpu.length) return '';
  const card = c.gpu_name ? ' (' + c.gpu_name + ')' : '';
  return '<span class="job-mode job-gpu" title="' +
    escHtml('The graphics card' + card + ' did the ' + c.gpu.join(' and ')) + '">GPU</span>';
}

// What a run did to the size, including when it did not help. "saved 0 B" hid
// that the output came out larger than the source.
function _sizeChangeText(before, after) {
  if (!(before > 0 && after > 0)) return '';
  if (after < before) return ', saved ' + fmtBytes(before - after);
  if (after === before) return ', same size as the original';
  return ', ' + fmtBytes(after - before) + ' larger than the original (try another mode)';
}

function _jobBlockHtml(j, ji) {
  const c = j.counts || {};
  const what = j.kind === 'autocompress' ? (c.compressed ?? 0) + ' file(s)'
             : j.kind === 'retention'    ? (c.deleted ?? 0) + ' purged'
             : (c.segments ?? 0) + ' segment(s)';
  // For retention, bytes_in is the space freed (no bytes_out).
  const saved = j.kind === 'retention'
    ? (j.bytes_in > 0 ? ', freed ' + fmtBytes(j.bytes_in) : '')
    : _sizeChangeText(j.bytes_in, j.bytes_out);
  const jf = _JF();
  const mode = jf ? jf.jobMode(j) : null;
  const status = String(j.status || 'completed');
  const files = j.files || [];
  const fileRows = files.map((f, fi) =>
    '<div class="job-file' + (fi >= _JOB_FILES_SHOWN ? ' is-extra' : '') + '"' +
      (fi >= _JOB_FILES_SHOWN ? ' style="display:none"' : '') + '>' +
      '<span class="jf-name" title="' + escHtml(f.path) + '">' + escHtml(f.name) + '</span>' +
      '<span class="jf-size">' + (f.exists ? fmtBytes(f.size) : '') + '</span>' +
      _jobFileButtons(f) + '</div>').join('');
  const more = files.length > _JOB_FILES_SHOWN
    ? '<div class="job-files-more"><a href="#"' + svcsOn('click', '_jobShowAll', ['$this', ji], { prevent: true }) + '>+ ' +
      (files.length - _JOB_FILES_SHOWN) + ' more</a></div>' : '';
  return '<div class="job-block"><div class="job-row">' +
    '<span class="job-status ' + escHtml(status) + '">' + escHtml(status.toUpperCase()) + '</span>' +
    (mode !== null ? '<span class="job-mode" title="' + escHtml(jf.MODE_NAMES[mode] || '') + '">M' + mode + '</span>' : '') +
    _jobGpuBadge(c) +
    '<span class="job-label" title="' + escHtml(j.label || '') + '">' + escHtml(j.label || ' - ') + '</span>' +
    '<span class="job-meta">' + escHtml(what + saved +
      (j.kind === 'pipeline' && _speedText(c) ? _speedText(c) : (j.elapsed_s != null ? ', ' + fmtDuration(j.elapsed_s) : ''))) + '</span></div>' +
    (files.length ? '<div class="job-files" id="job-files-' + ji + '">' + fileRows + more + '</div>' : '') +
    '</div>';
}

function _renderJobList() {
  const list = document.getElementById('jobs-list');
  if (!list) return;
  const jf = _JF();
  const jobs = _allJobs;
  const view = jf && _jobView ? jf.applyJobView(jobs, _jobView) : jobs;
  const count = document.getElementById('jobs-count');
  if (count) {
    count.textContent = !jobs.length ? ''
      : view.length === jobs.length ? jobs.length + ' job' + (jobs.length === 1 ? '' : 's')
      : 'Showing ' + view.length + ' of ' + jobs.length;
  }
  _renderJobChips();
  if (!jobs.length) {
    list.innerHTML = '<div class="jobs-empty">No jobs yet. Finished compressions (manual runs and auto-compress batches) will be listed here, each with Play and Encrypt.</div>';
    return;
  }
  if (!view.length) {
    list.innerHTML = '<div class="jobs-empty">No jobs match these filters. ' +
      '<button type="button" class="btn btn-ghost jf-clear-inline" data-jf-chip="*" ' +
      'data-on-click="_clearJobFilters">Clear filters</button></div>';
    return;
  }
  _jobFileIndex = [];
  list.innerHTML = view.map(_jobBlockHtml).join('');
}

async function loadRecentJobs() {
  const list = document.getElementById('jobs-list');
  if (!list) return;
  try {
    // 100 is the history cap (job_history._MAX_JOBS): filters see everything kept.
    const data = await (await fetch('/api/jobs/recent?limit=100')).json();
    _allJobs = data.jobs || [];
    if (!_jobView) _jobView = _loadJobView();
    if (_allJobs.length) _renderJobsSummary(_allJobs);
    _buildJobToolbar();
    _syncJobToolbar();
    _renderJobList();
  } catch (e) { /* panel keeps its previous contents */ }
}
