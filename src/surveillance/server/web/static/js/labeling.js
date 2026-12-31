// Labeling: fix the boxes on a video frame by frame, then export them.
// Server side: surveillance/server/services/labeling.py. The key format and the
// sliding between keys match surveillance/engine/labeling/tracks.py.

const _lb = { path: '', video: null, tracks: [], t: 0, sel: null, adding: false, drag: null, dirty: false };
const _LB_NAMES = ['person', 'car', 'truck', 'bus', 'motorcycle', 'bicycle', 'dog', 'cat'];
const _SVG = 'http://www.w3.org/2000/svg';

function _lbEl(id) { return document.getElementById(id); }
function _lbSay(text) { _lbEl('lb-status').textContent = text; }
function _lbFrame() { return 1 / _lb.video.fps; }
function _lbLast() { return (_lb.video.frames - 1) / _lb.video.fps; }

async function _lbJson(url, body) {
  const res = await fetch(url, body && {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

// The box of one track at time t, or null when it is not there.
function _lbBoxAt(track, t) {
  let before = null;
  let after = null;
  for (const key of track.keys) {
    if (key[0] <= t + 0.001) before = key;
    else { after = key; break; }
  }
  if (!before || before[5]) return null;
  if (!after || after[5] || Math.abs(before[0] - t) < 0.002) return before.slice(1, 5);
  const share = (t - before[0]) / (after[0] - before[0]);
  return [1, 2, 3, 4].map((i) => before[i] + (after[i] - before[i]) * share);
}

function _lbSetKey(track, t, box, out) {
  const key = [Math.round(t * 1000) / 1000, ...box, out ? 1 : 0];
  track.keys = track.keys.filter((k) => Math.abs(k[0] - key[0]) >= _lbFrame() / 2);
  track.keys.push(key);
  track.keys.sort((a, b) => a[0] - b[0]);
  _lb.dirty = true;
}

function _lbSelected() { return _lb.tracks.find((tr) => tr.id === _lb.sel) || null; }

function _lbShape(tag, attrs) {
  const node = document.createElementNS(_SVG, tag);
  Object.entries(attrs).forEach(([name, value]) => node.setAttribute(name, value));
  return node;
}

// Draw in video pixels; the viewBox scales it to whatever size the picture is.
function _lbDraw() {
  const svg = _lbEl('lb-boxes');
  const { width, height } = _lb.video;
  const unit = width / 640;
  svg.replaceChildren();
  _lb.tracks.forEach((track) => {
    const box = _lbBoxAt(track, _lb.t);
    if (!box) return;
    const [x, y, w, h] = [box[0] * width, box[1] * height, box[2] * width, box[3] * height];
    const picked = track.id === _lb.sel;
    const colour = picked ? '#ffd400' : '#22d3ee';
    svg.append(_lbShape('rect', { x, y, width: w, height: h, fill: 'transparent', stroke: colour,
      'stroke-width': (picked ? 2.5 : 1.5) * unit, 'data-id': track.id }));
    const name = _lbShape('text', { x: x + 2 * unit, y: Math.max(y - 3 * unit, 11 * unit), fill: colour,
      'font-size': 11 * unit, 'data-id': track.id });
    name.textContent = track.label + ' ' + track.id;
    svg.append(name);
    if (picked) {
      svg.append(_lbShape('rect', { x: x + w - 6 * unit, y: y + h - 6 * unit, width: 12 * unit,
        height: 12 * unit, fill: colour, 'data-id': track.id, 'data-corner': '1' }));
    }
  });
}

function _lbList() {
  const here = _lb.tracks.filter((tr) => _lbBoxAt(tr, _lb.t));
  _lbEl('lb-count').textContent = here.length + ' boxes on this frame, ' + _lb.tracks.length + ' objects in all'
    + (_lb.dirty ? '. Not saved yet.' : '.');
  const picked = _lbSelected();
  _lbEl('lb-picked').hidden = !picked;
  if (picked) {
    _lbEl('lb-name').value = picked.label;
    _lbEl('lb-picked-title').textContent = 'Object ' + picked.id;
  }
}

function _lbClock(t) {
  return Math.floor(t / 60) + ':' + (t % 60).toFixed(2).padStart(5, '0');
}

function _lbShow() {
  _lbDraw();
  _lbList();
  _lbEl('lb-time').textContent = _lbClock(_lb.t) + ' of ' + _lbClock(_lbLast())
    + ', frame ' + Math.round(_lb.t * _lb.video.fps);
  _lbEl('lb-slider').value = String(Math.round(_lb.t * _lb.video.fps));
}

function _lbGo(t) {
  _lb.t = Math.round(Math.min(Math.max(t, 0), _lbLast()) * _lb.video.fps) / _lb.video.fps;
  _lbEl('lb-image').src = '/api/labels/frame?path=' + encodeURIComponent(_lb.path) + '&t=' + _lb.t.toFixed(4);
  _lbShow();
}

async function _lbOpen(path, t, fresh) {
  _lbEl('lb-card').hidden = false;
  _lbSay('Opening the video');
  try {
    const data = await _lbJson('/api/labels?path=' + encodeURIComponent(path) + (fresh ? '&fresh=1' : ''));
    Object.assign(_lb, { path, video: data.video, tracks: data.tracks, sel: null, adding: false, dirty: !!fresh });
    _lbEl('lb-boxes').setAttribute('viewBox', '0 0 ' + data.video.width + ' ' + data.video.height);
    _lbEl('lb-slider').max = String(data.video.frames - 1);
    _lbEl('lb-title').textContent = 'Labeling ' + data.video.name;
    let line = 'Starting from your saved labels.';
    if (!data.saved_at) {
      line = data.tracks.length ? 'Starting from what Deep search found. Fix what is wrong and add what it missed.'
        : 'No boxes yet. Scan the video first to start from what Deep search finds, or add your own.';
    }
    _lbSay(line);
    _lbGo(t || 0);
    _lbEl('lb-card').scrollIntoView({ block: 'start' });
  } catch (e) {
    _lbSay(e.message);
  }
}

function _lbMayLeave() {
  return !_lb.dirty || window.confirm('Discard the label changes you have not saved?');
}

function lbOpenPicked() {
  const path = _lbEl('ds-library').value;
  if (!path) { _lbEl('ds-status').textContent = 'Pick a video to label.'; return; }
  if (_lbMayLeave()) _lbOpen(path, 0);
}

function lbOpenAt(path, seconds) {
  if (_lbMayLeave()) _lbOpen(path, seconds);
}

// "back" and "next" move one frame; a number moves that many seconds.
function lbStep(amount) {
  const frames = { back: -_lbFrame(), next: _lbFrame() };
  _lbGo(_lb.t + (frames[amount] || Number(amount)));
}

function lbSeek(slider) { _lbGo(Number(slider.value) / _lb.video.fps); }

function lbAdd() {
  _lb.adding = true;
  _lb.sel = null;
  _lbSay('Drag on the picture to draw the new box.');
  _lbShow();
}

function lbRename(input) {
  const track = _lbSelected();
  if (!track) return;
  track.label = input.value.trim() || 'object';
  _lb.dirty = true;
  _lbShow();
}

// "Gone from here": the box ends at this moment and earlier frames keep it.
function lbHide() {
  const track = _lbSelected();
  const box = track && _lbBoxAt(track, _lb.t);
  if (!box) return;
  track.keys = track.keys.filter((k) => k[0] < _lb.t + _lbFrame() / 2);
  _lbSetKey(track, _lb.t, box, true);
  if (track.keys.every((k) => k[5])) _lb.tracks = _lb.tracks.filter((tr) => tr !== track);
  _lb.sel = null;
  _lbShow();
}

function lbRemove() {
  _lb.tracks = _lb.tracks.filter((tr) => tr.id !== _lb.sel);
  _lb.sel = null;
  _lb.dirty = true;
  _lbShow();
}

async function lbSave() {
  try {
    const data = await _lbJson('/api/labels', { path: _lb.path, tracks: _lb.tracks });
    _lb.dirty = false;
    _lbShow();
    _lbSay('Saved ' + data.saved + ' objects.');
    return true;
  } catch (e) {
    _lbSay('Not saved: ' + e.message);
    return false;
  }
}

async function lbExport() {
  const password = _lbEl('lb-password').value;
  if (password !== _lbEl('lb-password2').value) { _lbSay('The two passwords are not the same.'); return; }
  if (!await lbSave()) return;
  _lbSay('Writing the export');
  try {
    const data = await _lbJson('/api/labels/export',
      { path: _lb.path, include_video: _lbEl('lb-video').checked, password });
    _lbEl('lb-password').value = '';
    _lbEl('lb-password2').value = '';
    _lbSay('Exported to ' + data.file + (password ? '. Open it again with the Encrypt tab and this password.' : ''));
  } catch (e) {
    _lbSay('Export failed: ' + e.message);
  }
}

function lbRestart() {
  if (window.confirm('Replace the boxes with what Deep search found? Your changes go away once you save.')) {
    _lbOpen(_lb.path, _lb.t, true);
  }
}

function lbClose() {
  if (!_lbMayLeave()) return;
  _lb.dirty = false;
  _lbEl('lb-card').hidden = true;
}

// Where the pointer is, as fractions of the frame.
function _lbPoint(ev) {
  const r = _lbEl('lb-boxes').getBoundingClientRect();
  return [Math.min(Math.max((ev.clientX - r.left) / r.width, 0), 1),
    Math.min(Math.max((ev.clientY - r.top) / r.height, 0), 1)];
}

function _lbDown(ev) {
  if (!_lb.video) return;
  const [px, py] = _lbPoint(ev);
  if (_lb.adding) {
    const track = { id: _lb.tracks.reduce((n, tr) => Math.max(n, tr.id), 0) + 1,
      label: _lbEl('lb-new-name').value.trim() || 'object', keys: [] };
    _lb.tracks.push(track);
    _lb.sel = track.id;
    _lb.drag = { track, start: [px, py], mode: 'draw' };
  } else {
    _lb.sel = Number(ev.target.getAttribute('data-id')) || null;
    const track = _lbSelected();
    if (track) {
      const box = _lbBoxAt(track, _lb.t);
      _lb.drag = { track, box, start: [px, py], mode: ev.target.getAttribute('data-corner') ? 'size' : 'move' };
    }
  }
  if (_lb.drag) _lbEl('lb-boxes').setPointerCapture(ev.pointerId);
  ev.preventDefault();
  _lbShow();
}

function _lbMove(ev) {
  const drag = _lb.drag;
  if (!drag) return;
  const [px, py] = _lbPoint(ev);
  const [sx, sy] = drag.start;
  // A plain click picks a box without changing it.
  if (px === sx && py === sy) return;
  let box;
  if (drag.mode === 'draw') {
    box = [Math.min(px, sx), Math.min(py, sy), Math.abs(px - sx), Math.abs(py - sy)];
  } else {
    const [x, y, w, h] = drag.box;
    if (drag.mode === 'size') {
      box = [x, y, Math.min(Math.max(w + px - sx, 0.005), 1 - x), Math.min(Math.max(h + py - sy, 0.005), 1 - y)];
    } else {
      box = [Math.min(Math.max(x + px - sx, 0), 1 - w), Math.min(Math.max(y + py - sy, 0), 1 - h), w, h];
    }
  }
  _lbSetKey(drag.track, _lb.t, box, false);
  _lbShow();
}

function _lbUp() {
  const drag = _lb.drag;
  _lb.drag = null;
  if (drag && drag.mode === 'draw') {
    _lb.adding = false;
    const box = _lbBoxAt(drag.track, _lb.t);
    if (!box || box[2] < 0.005 || box[3] < 0.005) {
      _lb.tracks = _lb.tracks.filter((tr) => tr !== drag.track);
      _lb.sel = null;
      _lbSay('That box was too small. Press Add box and drag again.');
    } else {
      _lbSay('Added. Step forward and move it to where the object goes. The frames between follow along.');
    }
    _lbShow();
  }
}

function _lbInit() {
  const svg = _lbEl('lb-boxes');
  if (!svg) return;
  svg.addEventListener('pointerdown', _lbDown);
  svg.addEventListener('pointermove', _lbMove);
  svg.addEventListener('pointerup', _lbUp);
  svg.addEventListener('pointercancel', _lbUp);
  _lbEl('lb-names').innerHTML = _LB_NAMES.map((n) => '<option value="' + n + '"></option>').join('');
  window.addEventListener('beforeunload', (ev) => { if (_lb.dirty) ev.preventDefault(); });
}

_lbInit();

Object.assign(window, {
  lbOpenPicked, lbOpenAt, lbStep, lbSeek, lbAdd, lbRename, lbHide, lbRemove, lbSave, lbExport, lbRestart, lbClose,
});
