// Search by picture: ranks clips by what they look like with a local model on
// this computer. Server side: surveillance/server/services/visual_search.py.
// The first use downloads the model (only when asked), then builds an index
// of the clips that have none; both show progress here and then search.

let _vsTimer = null;

function _vsShow(message, offerSetup) {
  document.getElementById('vs-card').hidden = false;
  document.getElementById('vs-status').textContent = message;
  document.getElementById('vs-setup').hidden = !offerSetup;
}

async function _vsFetch(url, options) {
  const res = await fetch(url, options);
  const data = await res.json();
  // 409 from a POST means a job is already running, which is fine to wait on.
  if (!res.ok && !(options && res.status === 409 && !data.error)) {
    throw new Error(data.error || ('HTTP ' + res.status));
  }
  return data;
}

function _vsProgress(state) {
  const job = state.job;
  if (job.kind === 'download') {
    const pct = job.total ? Math.floor(100 * job.done / job.total) : 0;
    return 'Downloading the model: ' + pct + '%';
  }
  return 'Looking through your clips: ' + job.done + ' of ' + job.total;
}

// Poll until the running job ends, then search again.
function _vsWait() {
  clearTimeout(_vsTimer);
  _vsTimer = setTimeout(async () => {
    try {
      const state = await _vsFetch('/api/visual_search/status');
      if (state.job.running) {
        _vsShow(_vsProgress(state), false);
        _vsWait();
      } else if (state.job.error) {
        _vsShow(state.job.error, false);
      } else {
        // Only a finished index run skips indexing: after a download there is
        // still nothing to search.
        _vsAgain(state.job.kind === 'index');
      }
    } catch (e) {
      _vsShow('Could not check progress: ' + e.message, false);
    }
  }, 1000);
}

async function vsSetup() {
  try {
    await _vsFetch('/api/visual_search/setup', { method: 'POST' });
    _vsShow('Downloading the model: 0%', false);
    _vsWait();
  } catch (e) {
    _vsShow(e.message, true);
  }
}

function _vsClock(sec) {
  const t = Math.max(0, Math.round(Number(sec) || 0));
  return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0');
}

function _vsTile(s) {
  const path = String(s.file_path || '');
  const img = '<img loading="lazy" alt="Matching moment" src="/api/visual_search/thumb?id='
    + Number(s.moment_id) + '">';
  const text = '<span>' + escHtml(String(s.camera_id || '')) + '  ' + escHtml(String(s.timestamp || ''))
    + '  at ' + _vsClock(s.seek_seconds) + '</span>';
  if (!/\.(mp4|webm|mov)$/i.test(path)) return '<div class="x-shot">' + img + text + '</div>';
  const url = '/api/media?path=' + encodeURIComponent(path) + '#t=' + Number(s.seek_seconds);
  return '<a class="x-shot" href="' + escHtml(url) + '" target="_blank" rel="noopener">' + img + text + '</a>';
}

// Start indexing when there are clips without one. Returns true while it runs.
async function _vsCatchUp(state) {
  if (state.job.running) return true;
  if (state.indexed >= state.clips) return false;
  const started = await _vsFetch('/api/visual_search/index', { method: 'POST' });
  return started.started !== false;
}

// True when the model is installed and the clips are indexed. Otherwise it
// shows what is happening, and the search runs again when that ends.
async function _vsReady(afterJob) {
  const state = await _vsFetch('/api/visual_search/status');
  if (!state.installed && !state.job.running) {
    _vsShow('Search by picture needs a one time download of about ' + state.download_mb
      + ' MB. It then runs on this computer and your footage is not sent anywhere.', true);
    return false;
  }
  // After a job, clips that still have no index (a missing drive) are left alone.
  if (afterJob !== true && await _vsCatchUp(state)) {
    _vsShow('Getting ready...', false);
    _vsWait();
    return false;
  }
  return true;
}

let _vsPictureFile = null;
let _vsAgain = runVisualSearch;

// A button rather than a <label>, so the keyboard can reach it.
function vsChoose() { document.getElementById('vs-file').click(); }

async function vsPicture(input) {
  if (!input.files.length) return;
  _vsPictureFile = input.files[0];
  input.value = '';
  await runPictureSearch();
}

async function runPictureSearch(afterJob) {
  const box = document.getElementById('vs-results');
  _vsAgain = runPictureSearch;
  box.innerHTML = '';
  _vsShow('Looking for ' + _vsPictureFile.name + '...', false);
  try {
    if (!await _vsReady(afterJob)) return;
    const form = new FormData();
    form.append('picture', _vsPictureFile);
    const data = await _vsFetch('/api/visual_search/image', { method: 'POST', body: form });
    _vsShow(data.count
      ? data.count + ' closest matches for ' + _vsPictureFile.name
        + ', best first. Looking alike does not prove it is the same one.'
      : 'No clips to compare.', false);
    box.innerHTML = data.segments.map(_vsTile).join('');
  } catch (e) {
    _vsShow('Search failed: ' + e.message, false);
  }
}

async function runVisualSearch(afterJob) {
  const q = (document.getElementById('nl-search-q').value || '').trim();
  const box = document.getElementById('vs-results');
  _vsAgain = runVisualSearch;
  if (!q) {
    _vsShow('Type what it looks like, for example "red truck at night".', false);
    return;
  }
  box.innerHTML = '';
  try {
    if (!await _vsReady(afterJob)) return;
    const data = await _vsFetch('/api/visual_search?q=' + encodeURIComponent(q));
    _vsShow(data.count
      ? data.count + ' closest matches for "' + data.looked_for + '", best first. The last ones may not show it.'
      : 'No clips to compare.', false);
    box.innerHTML = data.segments.map(_vsTile).join('');
  } catch (e) {
    _vsShow('Search failed: ' + e.message, false);
  }
}
window.runVisualSearch = runVisualSearch;
window.vsSetup = vsSetup;
window.vsChoose = vsChoose;
window.vsPicture = vsPicture;
