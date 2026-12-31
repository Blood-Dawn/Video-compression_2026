// Deep search: scan a chosen video again, then look for a particular car or
// person in it. Server side: surveillance/server/services/deep_search.py.

let _dsTimer = null;
let _dsLike = null;

const _DS_FIELDS = {
  q: 'ds-q', kind: 'ds-kind', body: 'ds-body', top: 'ds-top', legs: 'ds-legs',
  movement: 'ds-movement', plate: 'ds-plate', from: 'ds-from', to: 'ds-to', video: 'ds-video',
};

function _dsEl(id) { return document.getElementById(id); }

async function _dsJson(url, options) {
  const res = await fetch(url, options);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

function _dsPost(url, body) {
  return _dsJson(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}),
  });
}

function _dsSay(text) { _dsEl('ds-status').textContent = text; }

function _dsClock(sec) {
  const t = Math.max(0, Math.round(Number(sec) || 0));
  const s = String(t % 60).padStart(2, '0');
  if (t < 3600) return Math.floor(t / 60) + ':' + s;
  return Math.floor(t / 3600) + ':' + String(Math.floor(t / 60) % 60).padStart(2, '0') + ':' + s;
}

// Only show the colour boxes that make sense for what is being looked for.
function dsKindChanged() {
  const kind = _dsEl('ds-kind').value;
  const person = kind === 'person';
  _dsEl('ds-body-field').hidden = person;
  _dsEl('ds-top-field').hidden = !person && kind !== '';
  _dsEl('ds-legs-field').hidden = !person && kind !== '';
  _dsEl('ds-plate-field').hidden = person || kind === 'animal' || kind === 'bicycle';
  if (person) { _dsEl('ds-body').value = ''; _dsEl('ds-plate').value = ''; }
  if (!person && kind !== '') { _dsEl('ds-top').value = ''; _dsEl('ds-legs').value = ''; }
}

function _dsJobLine(job) {
  const pct = job.total ? Math.min(100, Math.floor(100 * job.done / job.total)) : 0;
  if (job.kind === 'download') return 'Downloading the models: ' + pct + '%';
  if (job.total && job.done >= job.total) return 'Saving what was found in ' + job.name;
  return 'Scanning ' + job.name + ': ' + _dsClock(job.done)
    + (job.total ? ' of ' + _dsClock(job.total) : '');
}

function _dsShowState(state) {
  const running = state.job.running;
  _dsEl('ds-setup').hidden = (state.installed && !state.upgrade) || running;
  _dsEl('ds-scan').disabled = !state.installed || running;
  _dsEl('ds-cancel').hidden = !(running && state.job.kind === 'scan');
  const list = _dsEl('ds-video');
  const chosen = list.value;
  list.innerHTML = '<option value="">All scanned videos</option>' + state.videos.map((v) =>
    '<option value="' + Number(v.id) + '">' + escHtml(v.file) + ' (' + Number(v.objects) + ' found)</option>').join('');
  list.value = state.videos.some((v) => String(v.id) === chosen) ? chosen : '';
  _dsEl('ds-search-card').hidden = !state.videos.length;
  _dsShowAuto(state.auto);
  if (running) _dsSay(_dsJobLine(state.job));
  else if (state.job.error) _dsSay(state.job.error);
  else if (!state.installed) {
    _dsSay('Deep search needs a one time download of about ' + state.download_mb
      + ' MB. It then runs on this computer and your footage is not sent anywhere.');
  } else if (state.upgrade) {
    _dsSay('A model that finds more far away vehicles is available (' + state.download_mb
      + ' MB). Scans take about twice as long with it.');
  } else _dsSay('');
}

// The automatic indexing switch and what it is doing.
function _dsShowAuto(auto) {
  const box = _dsEl('ds-auto');
  box.checked = auto.enabled;
  box.disabled = auto.locked;
  let line = '';
  if (auto.error) line = auto.error;
  else if (auto.running) line = 'Indexing ' + auto.name + (auto.waiting > 1 ? ', ' + (auto.waiting - 1) + ' more waiting' : '');
  if (auto.enabled && !auto.gpu) {
    line += (line ? '. ' : '') + 'No graphics card in use: a scan takes several times the length of the video, newest first.';
  }
  _dsEl('ds-auto-status').textContent = line;
}

async function dsAuto(box) {
  try {
    await _dsPost('/api/deep_search/auto', { enabled: box.checked });
  } catch (e) {
    _dsSay(e.message);
  }
  await dsRefresh();
}

// Refresh the card; while a job runs keep polling, then show what it found.
async function dsRefresh(wasRunning) {
  clearTimeout(_dsTimer);
  try {
    const state = await _dsJson('/api/deep_search/status');
    _dsShowState(state);
    if (state.job.running) {
      _dsTimer = setTimeout(() => dsRefresh(true), 1000);
    } else if (wasRunning === true && state.job.video_id) {
      _dsEl('ds-video').value = String(state.job.video_id);
      await dsSearch();
    } else if (state.auto.running && _dsEl('tab-deep').offsetParent) {
      _dsTimer = setTimeout(dsRefresh, 5000);
    }
  } catch (e) {
    _dsSay('Could not check Deep search: ' + e.message);
  }
}

// Every library video, newest first. The library answers 200 at a time.
async function _dsLibraryVideos() {
  const videos = [];
  for (let page = 1; ; page += 1) {
    const data = await _dsJson('/api/library/videos?sort=date&page_size=200&page=' + page);
    videos.push(...data.videos);
    if (!data.videos.length || videos.length >= data.total) return videos;
  }
}

async function _dsLoadLibrary() {
  const list = _dsEl('ds-library');
  const chosen = list.value;
  try {
    const videos = await _dsLibraryVideos();
    list.innerHTML = '<option value="">Pick a video</option>' + videos.map((v) =>
      '<option value="' + escHtml(v.path) + '">' + escHtml(v.name) + '</option>').join('');
    list.value = chosen;
  } catch (e) {
    list.innerHTML = '<option value="">Library not available</option>';
  }
}

function dsOnTabShow() {
  dsKindChanged();
  _dsLoadLibrary();
  dsRefresh();
}

async function dsSetup() {
  try {
    await _dsPost('/api/deep_search/setup');
    await dsRefresh(true);
  } catch (e) {
    _dsSay(e.message);
  }
}

async function _dsScanPath(path) {
  try {
    await _dsPost('/api/deep_search/scan', { path });
    await dsRefresh(true);
  } catch (e) {
    _dsSay(e.message);
  }
}

function dsScan() {
  const path = _dsEl('ds-library').value;
  if (!path) { _dsSay('Pick a video from the list, or upload one.'); return; }
  _dsScanPath(path);
}

async function dsUpload(input) {
  if (!input.files.length) return;
  const form = new FormData();
  form.append('file', input.files[0]);
  input.value = '';
  _dsSay('Uploading...');
  try {
    const data = await _dsJson('/api/upload', { method: 'POST', body: form });
    await _dsScanPath(data.path);
  } catch (e) {
    _dsSay('Upload failed: ' + e.message);
  }
}

async function dsCancel() {
  try {
    await _dsPost('/api/deep_search/cancel');
  } catch (e) {
    _dsSay(e.message);
  }
}

async function dsForget() {
  const video = Number(_dsEl('ds-video').value);
  if (!video) { _dsEl('ds-count').textContent = 'Choose one scanned video first.'; return; }
  try {
    await _dsPost('/api/deep_search/forget', { video });
    _dsEl('ds-results').innerHTML = '';
    _dsEl('ds-count').textContent = '';
    await dsRefresh();
  } catch (e) {
    _dsSay(e.message);
  }
}

function _dsColors(item) {
  const best = (shares) => Object.keys(shares || {}).sort((a, b) => shares[b] - shares[a])[0];
  if (item.name === 'person') {
    const top = best(item.colors.top);
    const legs = best(item.colors.legs);
    return [top && top + ' top', legs && legs + ' legs'].filter(Boolean).join(', ');
  }
  return best(item.colors.body) || '';
}

function _dsTile(item) {
  const when = _dsClock(item.first_s)
    + (item.last_s > item.first_s ? ' to ' + _dsClock(item.last_s) : '');
  const what = [_dsColors(item), item.name, item.plate && 'plate ' + item.plate].filter(Boolean).join(' ');
  const still = item.from_still ? ', did not move (from the original picture)' : '';
  const weak = item.weak ? ', weak match' : '';
  return '<div class="x-shot ds-shot">'
    + '<button type="button" class="ds-play" title="Play from here" data-on-click="dsPlay" data-args-click="'
    + escHtml(JSON.stringify([item.path, item.first_s])) + '">'
    + '<img loading="lazy" alt="' + escHtml(what) + '" src="/api/deep_search/thumb?id=' + Number(item.id) + '"></button>'
    + '<span>' + escHtml(what) + '</span><span>' + escHtml(when + '  ' + item.file + still + weak) + '</span>'
    + '<button type="button" class="btn btn-ghost" data-on-click="dsMoreLike" data-args-click="['
    + Number(item.id) + ']">Find similar</button>'
    + '<button type="button" class="btn btn-ghost" data-on-click="lbOpenAt" data-args-click="'
    + escHtml(JSON.stringify([item.path, item.first_s])) + '">Fix labels</button></div>';
}

function dsPlay(path, seconds) {
  if (!/\.(mp4|webm|mov|m4v|ogv)$/i.test(path)) {
    _dsEl('ds-count').textContent = 'This browser cannot play that file type. Open it in a video player at '
      + _dsClock(seconds) + '.';
    return;
  }
  const player = _dsEl('ds-player');
  player.hidden = false;
  player.src = '/api/media?path=' + encodeURIComponent(path) + '#t=' + Math.max(0, seconds - 0.5);
  player.play().catch(() => {});
  player.scrollIntoView({ block: 'nearest' });
}

async function _dsRun(showWeak) {
  const params = new URLSearchParams();
  Object.entries(_DS_FIELDS).forEach(([name, id]) => {
    const value = _dsEl(id).value.trim();
    if (value) params.set(name, value);
  });
  if (_dsLike) { params.set('like', _dsLike); params.delete('q'); }
  if (showWeak) params.set('weak', '1');
  _dsEl('ds-weak').hidden = true;
  // Old results stay on screen while the new ones load; grey cards the first time.
  if (window.SvcsUx && !_dsEl('ds-results').children.length) window.SvcsUx.skeletonCards(_dsEl('ds-results'), 4);
  try {
    const data = await _dsJson('/api/deep_search?' + params.toString());
    const shown = data.results.length;
    const hidden = showWeak ? 0 : data.weak;
    let line = 'Showing ' + shown + ' of ' + data.total + ' matches';
    if (!data.total) line = hidden ? 'Nothing looks like a good match.' : 'Nothing matches. Try fewer filters.';
    if (shown && data.ranked) line += ', closest first. Check the pictures, a match can still be wrong.';
    if (_dsLike) line += ' Looking alike does not prove it is the same one.';
    _dsEl('ds-weak').hidden = !hidden;
    _dsEl('ds-weak').textContent = 'Show ' + hidden + (hidden === 1 ? ' weaker match' : ' weaker matches');
    _dsEl('ds-count').textContent = line;
    _dsEl('ds-results').innerHTML = data.results.map(_dsTile).join('');
  } catch (e) {
    _dsEl('ds-count').textContent = 'Search failed: ' + e.message;
    _dsEl('ds-results').querySelectorAll('.ux-skel').forEach((el) => el.remove());
  }
}

// A search from the form drops "find similar".
function dsSearch() {
  _dsLike = null;
  return _dsRun();
}

function dsShowWeak() {
  return _dsRun(true);
}

function dsMoreLike(id) {
  _dsLike = id;
  return _dsRun();
}

Object.assign(window, {
  dsAuto, dsKindChanged, dsOnTabShow, dsSetup, dsScan, dsUpload, dsCancel, dsForget, dsSearch, dsPlay, dsMoreLike, dsShowWeak,
});
