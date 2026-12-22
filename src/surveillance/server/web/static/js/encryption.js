/*
 * src/surveillance/server/web/static/js/encryption.js
 *
 * SVCS dashboard - encryption module. Carved verbatim from the former single
 * inline <script> in index.html (TASK 1.5). Loaded as a classic script in
 * original execution order, so behavior is identical; all functions stay
 * global (reachable from inline on* handlers and the other modules).
 * Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - JS split).
 */
function toggleEncPanel() {
  switchTab('encrypt');
}

function encMethodChanged() {
  const pw = document.querySelector('input[name="enc-method"]:checked').value === 'password';
  document.getElementById('enc-password-group').style.display = pw ? '' : 'none';
  document.getElementById('enc-keyfile-group').style.display  = pw ? 'none' : '';
}

function decMethodChanged() {
  const pw = document.querySelector('input[name="dec-method"]:checked').value === 'password';
  document.getElementById('dec-password-group').style.display = pw ? '' : 'none';
  document.getElementById('dec-keyfile-group').style.display  = pw ? 'none' : '';
}

async function _browseInto(inputId, kind, statusId) {
  const input = document.getElementById(inputId);
  const status = statusId ? document.getElementById(statusId) : null;
  if (status) status.textContent = 'A file dialog is open on this PC. It may be behind this window.';
  try {
    const res = await fetch('/api/browse?kind=' + encodeURIComponent(kind));
    const data = await res.json();
    if (data.path) {
      input.value = data.path;
      input.dispatchEvent(new Event('input', { bubbles: true }));
      if (status) status.textContent = 'Selected ' + data.path.split(/[\\/]/).pop();
    } else if (status) {
      status.textContent = 'No file selected.';
    }
  } catch (e) {
    if (status) status.textContent = 'Could not open the file dialog: ' + e;
  }
}

function browseEncFile() { return _browseInto('enc-src-path', 'video', 'enc-encrypt-status'); }
function browseDecFile() { return _browseInto('dec-src-path', 'enc', 'enc-decrypt-status'); }
function browseEncKey()  { return _browseInto('enc-keyfile-path', 'key', 'enc-encrypt-status'); }
function browseDecKey()  { return _browseInto('dec-keyfile-path', 'key', 'enc-decrypt-status'); }

// Called by per-row decrypt button - pre-fills the encrypt tab and switches to it
function promptEncryptSegment(filePath) {
  document.getElementById('enc-src-path').value = filePath;
  const pwRadio = document.querySelector('input[name="enc-method"][value="password"]');
  if (pwRadio) { pwRadio.checked = true; encMethodChanged(); }
  document.getElementById('enc-password').value = '';
  document.getElementById('enc-encrypt-status').textContent = '';
  switchTab('encrypt');
  setTimeout(() => document.getElementById('enc-password').focus(), 120);
}

async function doEncryptFile() {
  const filePath = document.getElementById('enc-src-path').value.trim();
  const method   = document.querySelector('input[name="enc-method"]:checked').value;
  const password = method === 'password' ? (document.getElementById('enc-password').value || null) : null;
  const keyFile  = method === 'keyfile'  ? (document.getElementById('enc-keyfile-path').value.trim() || null) : null;
  const statusEl = document.getElementById('enc-encrypt-status');

  if (!filePath) { statusEl.textContent = 'No file selected.'; statusEl.style.color = 'var(--red)'; return; }
  if (!password && !keyFile) { statusEl.textContent = 'Enter a password or key file path.'; statusEl.style.color = 'var(--red)'; return; }

  statusEl.textContent = 'Encrypting…';
  statusEl.style.color = 'var(--text-dim)';

  try {
    const res = await fetch('/api/encrypt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file_path: filePath, password, key_file: keyFile }),
    });
    const data = await res.json();
    if (!res.ok) {
      statusEl.textContent = '[!] ' + (data.error || 'Failed');
      statusEl.style.color = 'var(--red)';
      return;
    }
    // Encrypt writes a copy to <src_dir>/Encrypted/<name>.enc and leaves the
    // original untouched; show where the copy landed.
    // Author: Bloodawn (KheivenD).
    statusEl.textContent = `Encrypted (${data.size_kb} KB) → ${(data.enc_path || '').split(/[\\/]/).pop()}`;
    statusEl.style.color = 'var(--green)';
    pushNotif('ENCRYPTED', `File locked (${data.size_kb} KB).`, 'success', null, 5000);
    document.getElementById('enc-password').value = '';
    // Refresh segments so the new .enc row appears in the table
    loadSegments();
  } catch(e) {
    statusEl.textContent = '[!] Network error: ' + e.message;
    statusEl.style.color = 'var(--red)';
  }
}

async function doDecryptPanel() {
  const filePath = document.getElementById('dec-src-path').value.trim();
  const method   = document.querySelector('input[name="dec-method"]:checked').value;
  const password = method === 'password' ? (document.getElementById('dec-password').value || null) : null;
  const keyFile  = method === 'keyfile'  ? (document.getElementById('dec-keyfile-path').value.trim() || null) : null;
  const statusEl = document.getElementById('enc-decrypt-status');

  if (!filePath) { statusEl.textContent = 'No file selected.'; statusEl.style.color = 'var(--red)'; return; }
  if (!password && !keyFile) { statusEl.textContent = 'Enter a password or key file path.'; statusEl.style.color = 'var(--red)'; return; }

  statusEl.textContent = 'Decrypting…';
  statusEl.style.color = 'var(--text-dim)';

  try {
    const res = await fetch('/api/decrypt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file_path: filePath, password, key_file: keyFile }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({ error: res.statusText }));
      statusEl.textContent = '[!] ' + (err.error || 'Failed');
      statusEl.style.color = 'var(--red)';
      return;
    }

    // The server deletes its plaintext copy once the download finishes, so
    // the clip only exists as this in-browser blob (planner 11.8).
    const blob   = await res.blob();
    const blobUrl = URL.createObjectURL(blob);
    statusEl.textContent = 'Decrypted (playing, not saved to disk)';
    statusEl.style.color = 'var(--green)';
    // Switch to Metrics tab and play in the preview
    switchTab('metrics');
    playSegment(blobUrl, filePath + ' (decrypted)');

  } catch(e) {
    statusEl.textContent = '[!] Network error: ' + e.message;
    statusEl.style.color = 'var(--red)';
  }
}

function toggleArchivePanel() {
  switchTab('search');
}

function clearArchiveFilters() {
  ['arc-object-type','arc-color','arc-scene','arc-tod'].forEach(id => {
    document.getElementById(id).value = '';
  });
  ['arc-camera-id','arc-date-from','arc-date-to','arc-min-rois'].forEach(id => {
    document.getElementById(id).value = '';
  });
  document.getElementById('arc-enc-only').checked = false;
  document.getElementById('arc-pose-only').checked = false;
  _showArchiveStatus('Filters cleared. Press SEARCH to run a new query.');
}

function _showArchiveStatus(msg, isError) {
  const status = document.getElementById('archive-status');
  const table  = document.getElementById('archive-results-table');
  status.textContent = msg;
  status.style.color = isError ? 'var(--red)' : 'var(--text-dim)';
  status.style.display = 'block';
  table.style.display = 'none';
  document.getElementById('archive-result-count').textContent = '';
}

const _ARCHIVE_SCENE_TAGS = { highway:'HWY', intersection:'INT', parking:'PKG', street:'STR' };
const _ARCHIVE_TOD_TAGS = { day:'DAY', night:'NGT', dusk_dawn:'DWN' };

function _renderArchiveSegments(segments, showToast) {
  const status = document.getElementById('archive-status');
  const table  = document.getElementById('archive-results-table');
  const tbody  = document.getElementById('archive-tbody');
  const count  = document.getElementById('archive-result-count');

  if (!segments || !segments.length) {
    _showArchiveStatus('No segments match these filters.');
    if (showToast) pushNotif('SEARCH', 'No segments matched the current filters.', 'info', null, 4000);
    return;
  }
  const n = segments.length;
  count.textContent = n + ' result' + (n !== 1 ? 's' : '');
  status.style.display = 'none';
  table.style.display = 'table';
  if (showToast) pushNotif('SEARCH RESULTS', n + ' segment' + (n !== 1 ? 's' : '') + ' found.', 'success', null, 3500);

  // Mirror search results into a global so the hover-tooltip handler
  // (_onArchiveRowEnter) can look up the row's full record by index.
  // Same pattern as _segmentData on the metrics tab.
  // Author: Bloodawn (KheivenD), 2026-05-03 (search hover + mode col).
  _archiveSegmentData = segments;

  tbody.innerHTML = segments.map((s, idx) => {
    const isEnc = s.file_path && s.file_path.endsWith('.enc');
    const playBtn = isEnc
      ? `<button class="btn-play-sm btn-enc" ${svcsOn('click', 'promptDecrypt', [s.file_path], { stop: true })}>[ENC]</button>`
      : s.playable_url
        ? `<button class="btn-play-sm" ${svcsOn('click', 'playSegment', [s.playable_url, s.file_path], { stop: true })}>▶</button>`
        : ' - ';

    // Type badge
    const typeLower = (s.object_type || 'unknown').toLowerCase();
    const typeCls = typeLower.includes('vehicle') && typeLower.includes('person') ? 'arc-badge-mixed'
      : typeLower.includes('vehicle') ? 'arc-badge-vehicle'
      : typeLower.includes('person')  ? 'arc-badge-person'
      : 'arc-badge-unknown';

    // Color dot
    const colorVal = s.dominant_color || '';
    const dotHex = Object.hasOwn(_COLOR_HEX, colorVal) ? _COLOR_HEX[colorVal] : '';
    const colorCell = colorVal
      ? `<span class="color-dot" style="background:${dotHex};"></span>${escHtml(colorVal)}`
      : '<span style="color:var(--text-dim)"> - </span>';

    const sceneIcon = _ARCHIVE_SCENE_TAGS[s.scene_type] || '';
    const sceneCell = s.scene_type && s.scene_type !== 'unknown'
      ? `${sceneIcon} ${escHtml(s.scene_type)}`
      : '<span style="color:var(--text-dim)"> - </span>';

    const todCell = s.time_of_day
      ? `${Object.hasOwn(_ARCHIVE_TOD_TAGS, s.time_of_day) ? _ARCHIVE_TOD_TAGS[s.time_of_day] : ''} ${escHtml(s.time_of_day)}`
      : '<span style="color:var(--text-dim)"> - </span>';

    const sizeMb = (s.file_size_kb / 1024).toFixed(1);

    const camDisplay = _segCamLabel(s);
    const mode = _segMode(s);
    const modeColor = _segModeColor(mode);

    return `<tr class="seg-row" data-seg-idx="${idx}"
      ${svcsOn('mouseenter', '_onArchiveRowEnter', ['$event', idx])}
      ${svcsOn('mousemove', '_moveTooltip', ['$event'])}
      ${svcsOn('mouseleave', '_hideTooltip')}
      style="cursor:default;">
      <td style="color:var(--text-dim)">${escHtml(formatTimestamp(s.timestamp))}</td>
      <td title="${escHtml(s.camera_id)}">${escHtml(camDisplay)}</td>
      <td style="color:${modeColor};font-weight:bold;letter-spacing:0.04em;">${escHtml(mode)}</td>
      <td><span class="arc-badge ${typeCls}">${escHtml(s.object_type || 'unknown')}</span></td>
      <td style="font-size:0.75rem">${colorCell}</td>
      <td style="font-size:0.75rem">${sceneCell}</td>
      <td style="font-size:0.75rem">${todCell}</td>
      <td style="color:var(--amber);text-align:center">${numText(s.roi_count)}</td>
      <td style="color:var(--text-dim)">${numText(s.duration_s)}s</td>
      <td style="color:var(--text-dim)">${sizeMb} MB</td>
      <td style="color:var(--teal);text-align:center">${(s.vehicle_count > 0) ? numText(s.vehicle_count) : (typeLower.includes('vehicle') ? '<span title="Detected (legacy segment)" style="opacity:0.6">+</span>' : '<span style="color:var(--text-dim)"> - </span>')}</td>
      <td style="color:var(--yellow);text-align:center">${(s.person_count > 0) ? numText(s.person_count) : (typeLower.includes('person') ? '<span title="Detected (legacy segment)" style="opacity:0.6">+</span>' : '<span style="color:var(--text-dim)"> - </span>')}${(s.pose_verified_person_count > 0) ? `<span title="${numText(s.pose_verified_person_count)} pose-verified (YOLO keypoints confirmed a human skeleton)" style="color:var(--teal);margin-left:0.25rem;">[P]</span>` : ''}</td>
      <td>${playBtn}</td>
    </tr>`;
  }).join('');
}

// Global mirror of /api/segments/search results so the hover-tooltip
// handler can look up full records by row index. Same pattern the
// metrics tab uses with `_segmentData`.
let _archiveSegmentData = [];

// Hover handler for archive rows - feeds the same tooltip element the
// metrics table uses so the experience is identical across tabs.
// Author: Bloodawn (KheivenD), 2026-05-03 (search hover).
function _onArchiveRowEnter(evt, idx) {
  const s = _archiveSegmentData[idx];
  if (s) _showSegTooltip(evt, s);
}

function _renderArchiveDaily(rows) {
  const status = document.getElementById('archive-status');
  const table  = document.getElementById('archive-results-table');
  const tbody  = document.getElementById('archive-tbody');
  const count  = document.getElementById('archive-result-count');

  if (!rows || !rows.length) {
    _showArchiveStatus('No daily data yet.');
    return;
  }
  count.textContent = `${rows.length} day${rows.length !== 1 ? 's' : ''}`;
  status.style.display = 'none';

  // Override thead for daily view (now 13 cols total - added Mode)
  table.querySelector('thead tr').innerHTML = `
    <th>Date</th><th>Camera</th><th>Total Size</th><th>Total Duration</th>
    <th colspan="9"></th>`;
  tbody.innerHTML = rows.map(r =>
    `<tr>
      <td style="color:var(--text-dim)">${escHtml(r.date)}</td>
      <td>${escHtml(r.camera_id)}</td>
      <td style="color:var(--teal)">${Number(r.total_mb) || 0} MB</td>
      <td style="color:var(--text-dim)">${r.total_hours}h</td>
      <td colspan="9"></td>
    </tr>`
  ).join('');
  table.style.display = 'table';
}

async function runArchiveSearch() {
  const spin = document.getElementById('arc-searching');
  spin.style.display = 'inline';

  // Restore standard thead in case DAILY view changed it (13 cols now - Mode added)
  document.getElementById('archive-results-table').querySelector('thead tr').innerHTML = `
    <th>Timestamp</th><th>Camera</th>
    <th title="SVCS encoding mode: 0=all frames, 1=event-gated, 2=BG+patches, 3=object-only blackout">Mode</th>
    <th>Type</th><th>Color</th>
    <th>Scene</th><th>Time</th><th title="Total motion regions across all frames">Motion</th><th title="Clip length">Length</th><th>Size</th>
    <th>Vehicles</th><th>People</th><th>Play</th>`;

  const params = new URLSearchParams();
  const ot  = document.getElementById('arc-object-type').value;
  const col = document.getElementById('arc-color').value;
  const sc  = document.getElementById('arc-scene').value;
  const tod = document.getElementById('arc-tod').value;
  const cam = document.getElementById('arc-camera-id').value.trim();
  const df  = document.getElementById('arc-date-from').value;
  const dt  = document.getElementById('arc-date-to').value;
  const mr  = document.getElementById('arc-min-rois').value;
  const enc = document.getElementById('arc-enc-only').checked;
  const poseOnly = document.getElementById('arc-pose-only').checked;

  if (ot)  params.set('object_type', ot);
  if (col) params.set('color', col);
  if (sc)  params.set('scene_type', sc);
  if (tod) params.set('time_of_day', tod);
  if (cam) params.set('camera_id', cam);
  if (df)  params.set('start_time', df.replace(/-/g,'') + 'T000000Z');
  if (dt)  params.set('end_time',   dt.replace(/-/g,'') + 'T235959Z');
  if (mr)  params.set('min_roi_count', mr);
  if (enc) params.set('encrypted_only', '1');
  if (poseOnly) params.set('pose_verified_only', '1');

  try {
    const res  = await fetch('/api/segments?' + params);
    const data = await res.json();
    _renderArchiveSegments(data.segments, true);  // true = show toast
  } catch(e) {
    _showArchiveStatus('Error: ' + String(e), true);
  } finally {
    spin.style.display = 'none';
  }
}

async function loadArchiveBusiest() {
  const spin = document.getElementById('arc-searching');
  spin.style.display = 'inline';
  document.getElementById('archive-results-table').querySelector('thead tr').innerHTML = `
    <th>Timestamp</th><th>Camera</th><th>Type</th><th>Color</th>
    <th>Scene</th><th>Time</th><th title="Total motion regions across all frames">Motion</th><th title="Clip length">Length</th><th>Size</th>
    <th>Vehicles</th><th>People</th><th>Play</th>`;
  try {
    const res  = await fetch('/api/busiest?limit=50');
    const data = await res.json();
    _renderArchiveSegments(data.segments);
  } catch(e) {
    _showArchiveStatus('Error: ' + String(e), true);
  } finally {
    spin.style.display = 'none';
  }
}

async function loadArchiveDaily() {
  const spin = document.getElementById('arc-searching');
  spin.style.display = 'inline';
  try {
    const res  = await fetch('/api/daily_summary');
    const data = await res.json();
    _renderArchiveDaily(data.rows);
  } catch(e) {
    _showArchiveStatus('Error: ' + String(e), true);
  } finally {
    spin.style.display = 'none';
  }
}

// Keep old names alive so any inline onclick references still work
function runQuery()         { toggleArchivePanel(); setTimeout(runArchiveSearch, 100); }
function loadBusiest()      { toggleArchivePanel(); setTimeout(loadArchiveBusiest, 100); }
function loadDailySummary() { toggleArchivePanel(); setTimeout(loadArchiveDaily, 100); }

// ── UI state helpers ──────────────────────────────────────────

// ── R5 TASK 5.4: natural-language search over the segments metadata ─────────
// One phrase -> GET /api/nl_search -> parsed-filter echo + results table.
// The parser is deterministic and server-side (surveillance/server/services/nl_query.py);
// this renderer only escapes and displays. Author: Bloodawn (KheivenD),
// 2026-08-16 (R5 TASK 5.4 UI).
// "0:12" style label for a second count.
function _nlClock(sec) {
  const t = Math.max(0, Math.round(Number(sec) || 0));
  return Math.floor(t / 60) + ':' + String(t % 60).padStart(2, '0');
}

// The moment in the clip where the searched thing first shows up. A link that
// opens the clip at that second (browser media fragment) when the file is a
// plain mp4; just the time when it is encrypted or missing.
function _nlMomentCell(s) {
  if (s.seek_seconds === null || s.seek_seconds === undefined) return '';
  const label = 'at ' + _nlClock(s.seek_seconds);
  const path = String(s.file_path || '');
  if (!/\.(mp4|webm|mov)$/i.test(path)) return escHtml(label);
  const url = '/api/media?path=' + encodeURIComponent(path) + '#t=' + Number(s.seek_seconds);
  return '<a href="' + escHtml(url) + '" target="_blank" rel="noopener">' + escHtml(label) + '</a>';
}

async function runNlSearch() {
  const q = (document.getElementById('nl-search-q').value || '').trim();
  const explainEl = document.getElementById('nl-search-explain');
  const countEl = document.getElementById('archive-result-count');
  const table = document.getElementById('archive-results-table');
  if (!q) {
    explainEl.textContent = 'Type a phrase like "red car after 9pm on cam2".';
    return;
  }
  // Same status-vs-table toggle the classic archive search does: the results
  // table is display:none behind the "Configure filters" status div until a
  // search actually runs.
  const statusEl = document.getElementById('archive-status');
  statusEl.style.display = 'none';
  table.style.display = 'table';
  table.querySelector('thead tr').innerHTML = `
    <th>Timestamp</th><th>Camera</th><th>Type</th><th>Classes</th>
    <th>Color</th><th>Scene</th><th>Time of day</th><th>Vehicles</th><th>People</th><th>File</th><th>Moment</th>`;
  const body = table.querySelector('tbody');
  body.innerHTML = '<tr><td colspan="11" style="color:var(--text-dim);">Searching...</td></tr>';
  try {
    const r = await fetch('/api/nl_search?q=' + encodeURIComponent(q));
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || ('HTTP ' + r.status));
    const ex = data.explain || {};
    const bits = [];
    if (ex.classes) bits.push('class: ' + ex.classes.join(', '));
    if (ex.colors) bits.push('color: ' + ex.colors.join(', '));
    if (ex.scenes) bits.push('scene: ' + ex.scenes.join(', '));
    if (ex.time_of_day) bits.push('time: ' + ex.time_of_day.join(', '));
    if (ex.after_hour !== undefined) bits.push('after ' + ex.after_hour + ':00');
    if (ex.before_hour !== undefined) bits.push('before ' + ex.before_hour + ':00');
    if (ex.hours) bits.push('between ' + ex.hours[0] + ':00 and ' + ex.hours[1] + ':00');
    if (ex.date) bits.push('date: ' + ex.date);
    if (ex.camera) bits.push('camera: ' + ex.camera);
    if (ex.count) bits.push('count: ' + JSON.stringify(ex.count));
    if (ex.free_text) bits.push('free text: ' + ex.free_text.join(', '));
    explainEl.textContent = bits.length
      ? ('Understood: ' + bits.join('  |  '))
      : 'No structured filters recognized; matched as free text.';
    countEl.textContent = data.count + (data.count === 1 ? ' result' : ' results');
    if (!data.segments.length) {
      body.innerHTML = '<tr><td colspan="11" style="color:var(--text-dim);">No matches.</td></tr>';
      return;
    }
    body.innerHTML = data.segments.map(s => `
      <tr>
        <td>${escHtml(s.timestamp || '')}</td>
        <td>${escHtml(s.camera_id || '')}</td>
        <td>${escHtml(s.object_type || '')}</td>
        <td>${escHtml(s.object_classes || '')}</td>
        <td>${escHtml(s.dominant_color || '')}</td>
        <td>${escHtml(s.scene_type || '')}</td>
        <td>${escHtml(s.time_of_day || '')}</td>
        <td>${Number(s.vehicle_count) || 0}</td>
        <td>${Number(s.person_count) || 0}</td>
        <td title="${escHtml(s.file_path || '')}">${escHtml(String(s.file_path || '').split(/[\\/]/).pop())}</td>
        <td>${_nlMomentCell(s)}</td>
      </tr>`).join('');
  } catch (e) {
    explainEl.textContent = '';
    body.innerHTML = '<tr><td colspan="11" style="color:#f66;">Search failed: '
      + escHtml(String(e && e.message ? e.message : e)) + '</td></tr>';
  }
}
