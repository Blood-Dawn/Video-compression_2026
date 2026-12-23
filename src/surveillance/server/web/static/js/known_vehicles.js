// Known vehicles by license plate. Server side:
// surveillance/server/services/known_vehicles.py. A classic script like the
// other modules; reuses escHtml and _vsClock.

let _kvTimer = null;

async function _kvFetch(url, options) {
  const res = await fetch(url, options);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}

function _kvKnownRow(k) {
  const plate = escHtml(String(k.plate));
  return '<div class="x-row x-between"><span><span class="x-mono">' + plate + '</span>  '
    + escHtml(String(k.name || '')) + '</span>'
    + '<button type="button" class="btn btn-ghost" data-on-click="kvRemove" data-args-click=\'["'
    + plate + '"]\'>Remove</button></div>';
}

function _kvSightingRow(s) {
  const path = String(s.file_path || '');
  const who = s.name ? String(s.name) + ' (' + s.plate + ')' : String(s.plate);
  const label = { unknown: 'Unknown', 'new camera': 'Known, new camera', known: 'Known' }[s.status] || '';
  let text = escHtml(String(s.timestamp)) + '  ' + escHtml(String(s.camera_id)) + '  <strong>'
    + escHtml(label) + '</strong>  ' + escHtml(who) + '  at ' + _vsClock(s.seconds);
  if (/\.(mp4|webm|mov)$/i.test(path)) {
    const url = '/api/media?path=' + encodeURIComponent(path) + '#t=' + Number(s.seconds);
    text = '<a href="' + escHtml(url) + '" target="_blank" rel="noopener">' + text + '</a>';
  }
  return '<p class="x-hint x-mono">' + text + '</p>';
}

function _kvStatus(data) {
  if (data.job.running) return 'Reading plates: ' + data.job.done + ' of ' + data.job.total + ' clips';
  if (data.job.error) return data.job.error;
  if (!data.reader_ready) return 'The plate reader is not installed. See scripts/dev/install_plates.ps1.';
  return data.to_scan + ' clips not yet read';
}

async function kvLoad() {
  clearTimeout(_kvTimer);
  try {
    const data = await _kvFetch('/api/vehicles');
    document.getElementById('kv-status').textContent = _kvStatus(data);
    document.getElementById('kv-scan').disabled = !data.reader_ready || data.job.running;
    document.getElementById('kv-known').innerHTML = data.known.map(_kvKnownRow).join('');
    document.getElementById('kv-sightings').innerHTML = data.sightings.slice().reverse()
      .map(_kvSightingRow).join('');
    if (data.job.running) _kvTimer = setTimeout(kvLoad, 1500);
  } catch (e) {
    document.getElementById('kv-status').textContent = 'Could not load known vehicles: ' + e.message;
  }
}

async function _kvChange(url, options) {
  try {
    await _kvFetch(url, options);
    await kvLoad();
    return true;
  } catch (e) {
    document.getElementById('kv-status').textContent = e.message;
    return false;
  }
}

async function kvAdd() {
  const plate = document.getElementById('kv-plate');
  const name = document.getElementById('kv-name');
  const added = await _kvChange('/api/vehicles/known', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ plate: plate.value, name: name.value }),
  });
  if (added) { plate.value = ''; name.value = ''; }
}

function kvRemove(plate) {
  return _kvChange('/api/vehicles/known/' + encodeURIComponent(plate), { method: 'DELETE' });
}

function kvScan() {
  return _kvChange('/api/vehicles/scan', { method: 'POST' });
}

document.getElementById('kv-panel').addEventListener('toggle', (e) => {
  if (e.target.open) kvLoad(); else clearTimeout(_kvTimer);
});
window.kvAdd = kvAdd;
window.kvRemove = kvRemove;
window.kvScan = kvScan;
