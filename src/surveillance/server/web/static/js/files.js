/*
 * src/surveillance/server/web/static/js/files.js
 *
 * SVCS dashboard - files module. Carved verbatim from the former single
 * inline <script> in index.html (TASK 1.5). Loaded as a classic script in
 * original execution order, so behavior is identical; all functions stay
 * global (reachable from inline on* handlers and the other modules).
 * Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - JS split).
 */
// Uncompressed size of a clip in MB, from its real width, height, frame rate and
// length. Returns null when any of them is unknown (for example an encrypted
// clip), so callers show nothing instead of a number built on assumed defaults.
function _rawMbOf(s) {
  if (!s || !(s.width > 0) || !(s.height > 0) || !(s.fps > 0) || !(s.duration_s > 0)) return null;
  return (s.duration_s * s.width * s.height * 3 * s.fps) / 1e6;
}

// encryption.js loads after this file, so keep a local copy of its tags.
const _SEG_TOD_TAGS = { day: 'DAY', night: 'NGT', dusk_dawn: 'DWN' };

async function loadSegments() {
  const tbody = document.getElementById('segments-tbody');
  try {
    const res  = await fetch('/api/segments');
    if (!res.ok) throw new Error('server answered ' + res.status);
    const data = await res.json();
    if (!data.segments || !data.segments.length) {
      // Empty state (R4 Phase 1, NN/g): explain what will appear and how to
      // make it appear, instead of a bare "no data" label.
      tbody.innerHTML = '<tr><td colspan="16" class="empty-state">No compressed segments yet. Choose a video on Home and press Start. Finished segments appear here.</td></tr>';
      _updateLibrarySummary([]);
      _segmentData = [];
      return;
    }
    _segmentData = data.segments;
    _updateCompressionRatio();
    tbody.innerHTML = data.segments.map((s, idx) => {
      const ts = formatTimestamp(s.timestamp);
      const objType = escHtml(s.object_type || 'unknown');
      const isEnc = s.file_path && s.file_path.endsWith('.enc');
      const playBtn = isEnc
        ? `<button class="btn-play-sm btn-enc x-act" title="Encrypted. Click to unlock and play" aria-label="Unlock and play clip from ${escHtml(ts)}" ${svcsOn('click', 'promptDecrypt', [s.file_path])}>Unlock</button>`
        : s.playable_url
          ? `<button class="btn-play-sm x-act" aria-label="Play clip from ${escHtml(ts)}" ${svcsOn('click', 'playSegment', [s.playable_url, s.file_path])}>Play</button>`
          : `<span style="color:var(--text-dim);font-size:0.75rem;"> - </span>`;
      const encBtn = isEnc
        ? `<span class="x-badge is-on" title="Already encrypted">Locked</span>`
        : s.file_path
          ? `<button class="btn-play-sm x-act" title="Encrypt this clip" aria-label="Encrypt clip from ${escHtml(ts)}" ${svcsOn('click', 'promptEncryptSegment', [s.file_path])}>Encrypt</button>`
          : `<span style="color:var(--text-dim);font-size:0.75rem;"> - </span>`;
      const compMb = s.file_size_kb / 1024;
      const sizeStr = compMb >= 1 ? `${compMb.toFixed(1)} MB` : `${numText(s.file_size_kb)} KB`;
      const qualityStr = s.sharpness_label
        ? escHtml(s.sharpness_label.split(' ')[0])
        : '<span style="color:var(--text-dim)"> - </span>';
      const qualityColor = s.sharpness_label
        ? (s.sharpness_label.includes('blurry') || s.sharpness_label.includes('240p') ? 'var(--red)'
          : s.sharpness_label.includes('480p') ? 'var(--yellow)'
          : 'var(--green)')
        : '';
      // Color / Scene / Light / Cars / People: the same data the SEARCH tab shows.
      // Author: Bloodawn (KheivenD).
      const dash = '<span style="color:var(--text-dim)"> - </span>';
      const color = s.dominant_color
        ? `<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${_colorSwatch(s.dominant_color)};margin-right:4px;vertical-align:middle;"></span>${escHtml(s.dominant_color)}`
        : dash;
      const scene = s.scene_type && s.scene_type !== 'unknown'
        ? `<span style="font-size:0.75rem;color:var(--teal);text-transform:uppercase;">${escHtml(s.scene_type.slice(0,3))}</span> ${escHtml(s.scene_type)}`
        : dash;
      // Same text tags as the Search table (_ARCHIVE_TOD_TAGS in encryption.js).
      const tod = s.time_of_day
        ? `${_SEG_TOD_TAGS[s.time_of_day] || ''} ${escHtml(s.time_of_day)}`.trim()
        : dash;
      const carsStr   = s.vehicle_count > 0 ? numText(s.vehicle_count) : (s.target_detected && (s.object_type || '').includes('vehicle') ? '+' : dash);
      const peopleStr = s.person_count  > 0 ? numText(s.person_count)  : (s.target_detected && (s.object_type || '').includes('person')  ? '+' : dash);
      // A legacy "cam_00" camera_id falls back to a name derived from the
      // file path, so recordings are not a wall of identical "cam_00" rows.
      // Author: Bloodawn (KheivenD), 2026-05-03 (UI fix pass).
      const camDisplay = _segCamLabel(s);
      // No playable_url on a non-.enc row means the file is gone from disk.
      // Author: Bloodawn (KheivenD), 2026-05-03 (cleanup of dead rows).
      const isStale = !s.playable_url && !isEnc;
      const rowStyle = isStale
        ? 'opacity:0.55;'
        : '';
      const staleTag = isStale
        ? '<span style="color:var(--red);font-size:0.75rem;margin-left:0.3rem;" title="Source file is missing on disk">[missing]</span>'
        : '';
      // [X] button - hides this row from the dashboard. Files on disk
      // are not deleted; this just sets hidden=1 in the metadata DB.
      const hideBtn = s.file_path
        ? `<button class="btn-row-hide x-act" title="Hide this row from the dashboard (the file on disk is kept)" aria-label="Hide clip from ${escHtml(ts)} from the list" ${svcsOn('click', '_hideSegmentRow', [s.file_path], { stop: true })}>Hide</button>`
        : `<span style="color:var(--text-dim);font-size:0.75rem;"> - </span>`;
      const mode = _segMode(s);
      const modeColor = _segModeColor(mode);
      // Focusable with Enter/Space so keyboard users can open the details
      // panel too; focus shows the same tooltip as hover.
      return `<tr data-seg-idx="${idx}" class="seg-row" style="${rowStyle}" tabindex="0" role="button" aria-label="Show details for clip from ${escHtml(ts)}" ${svcsOn('mouseenter', '_onSegRowEnter', ['$event', idx])}${svcsOn('mousemove', '_moveTooltip', ['$event'])}${svcsOn('mouseleave', '_hideTooltip')}${svcsOn('focus', '_onSegRowFocus', ['$event', idx])}${svcsOn('blur', '_hideTooltip')}${svcsOn('keydown', '_onSegRowKey', ['$event', idx])}${svcsOn('click', '_metricsRowClick', [idx])}>
        <td>${escHtml(ts)}</td>
        <td title="${escHtml(s.camera_id)}">${escHtml(camDisplay)}${staleTag}</td>
        <td style="color:${modeColor};font-size:0.75rem;font-weight:bold;letter-spacing:0.04em;">${escHtml(mode)}</td>
        <td style="color:var(--teal)">${objType}</td>
        <td class="c-color">${color}</td>
        <td class="c-scene" style="font-size:0.75rem">${scene}</td>
        <td class="c-light" style="font-size:0.75rem">${tod}</td>
        <td class="c-motion">${numText(s.roi_count)}</td>
        <td class="c-cars" style="font-weight:bold;color:${s.vehicle_count>0?'var(--teal)':'var(--text-dim)'};">${carsStr}</td>
        <td class="c-people" style="font-weight:bold;color:${s.person_count>0?'var(--yellow)':'var(--text-dim)'};">${peopleStr}</td>
        <td>${numText(s.duration_s)}s</td>
        <td>${sizeStr}</td>
        <td style="color:${qualityColor};font-size:0.75rem">${qualityStr}</td>
        <td>${playBtn}</td>
        <td>${encBtn}</td>
        <td>${hideBtn}</td>
      </tr>`;
    }).join('');
    _updateLibrarySummary(data.segments);
    _updateHomeRecent(data.segments);
  } catch (e) {
    console.error('loadSegments failed:', e);
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="16" class="empty-state">Could not load recordings (${escHtml(e && e.message || String(e))}). They will reload on the next refresh.</td></tr>`;
    }
  }
}

function _updateHomeRecent(segments) {
  const tbody = document.getElementById('home-rec-tbody');
  const count = document.getElementById('home-rec-count');
  if (!tbody) return;
  // /api/segments is already newest-first. Every row is shown so the count
  // in the header matches what can be scrolled to (the parent div has
  // overflow:auto).
  // Author: Bloodawn (KheivenD), 2026-05-03 (home-recent scroll fix).
  if (count) count.textContent = segments.length + ' total';
  if (!segments.length) {
    tbody.innerHTML = '<tr><td colspan="5" style="color:var(--text-dim);text-align:center;padding:0.75rem;font-family:var(--mono);font-size:0.75rem;">No recordings yet</td></tr>';
    return;
  }
  // Same hover tooltip as the Metrics tab: idx indexes `_segmentData`,
  // which holds these same rows in the same order.
  tbody.innerHTML = segments.map((s, idx) => {
    const ts = formatTimestamp(s.timestamp);
    const isEnc = s.file_path && s.file_path.endsWith('.enc');
    const playBtn = isEnc
      ? `<button class="btn-play-sm btn-enc" title="Encrypted" ${svcsOn('click', 'promptDecrypt', [s.file_path])}>[ENC]</button>`
      : s.playable_url
        ? `<button class="btn-play-sm x-act" aria-label="Play clip from ${escHtml(ts)}" ${svcsOn('click', 'playSegment', [s.playable_url, s.file_path])}>Play</button>`
        : ' - ';
    const sizeMb = (s.file_size_kb / 1024);
    const camDisplay = _segCamLabel(s);
    return `<tr class="seg-row" data-seg-idx="${idx}"
      ${svcsOn('mouseenter', '_onSegRowEnter', ['$event', idx])}
      ${svcsOn('mousemove', '_moveTooltip', ['$event'])}
      ${svcsOn('mouseleave', '_hideTooltip')}
      style="border-bottom:1px solid rgba(42,68,102,0.4);cursor:pointer;">
      <td style="padding:0.25rem 0.5rem;color:var(--text-dim);white-space:nowrap;">${escHtml(formatTimestamp(s.timestamp))}</td>
      <td style="padding:0.25rem 0.5rem;font-family:var(--mono);font-size:0.75rem;" title="${escHtml(s.camera_id)}">${escHtml(camDisplay)}</td>
      <td style="padding:0.25rem 0.5rem;"> ${escHtml(s.object_type || ' - ')}</td>
      <td style="padding:0.25rem 0.5rem;text-align:right;font-family:var(--mono);font-size:0.75rem;">${sizeMb >= 1 ? sizeMb.toFixed(1) + ' MB' : numText(s.file_size_kb) + ' KB'}</td>
      <td style="padding:0.25rem 0.5rem;text-align:center;">${playBtn}</td>
    </tr>`;
  }).join('');
}

// Space saved on the Metrics tab: the measured figure (real source and output
// file sizes, from /api/savings) replaces the raw frame estimate when it exists.
function _applyMeasuredToLibrary() {
  const r = (window._measuredSavings || {}).result;
  const val = document.getElementById('mlib-saved');
  const note = document.getElementById('mlib-saved-note');
  if (!val || !r || r.verdict !== 'saved') return;
  val.textContent = r.saved_mb >= 1024 ? (r.saved_mb / 1024).toFixed(2) + ' GB' : r.saved_mb.toFixed(1) + ' MB';
  if (note) note.textContent = `Measured: ${r.saved_pct}% smaller than the source files`;
}

// ── Metrics library summary ────────────────────────────────────
function _updateLibrarySummary(segments) {
  const n = segments.length;
  let totalKb = 0, totalDur = 0, encCount = 0;
  for (const s of segments) {
    totalKb += s.file_size_kb || 0;
    totalDur += s.duration_s || 0;
    if (s.file_path && s.file_path.endsWith('.enc')) encCount++;
  }
  const totalMb = totalKb / 1024;

  const set = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
  set('mlib-segments', n > 0 ? n : ' - ');
  set('mlib-size', totalMb >= 1 ? totalMb.toFixed(1) + ' MB' : (totalKb > 0 ? totalKb.toFixed(0) + ' KB' : ' - '));
  // Space saved is shown only when it was measured from real file sizes (source
  // versus output). It used to be guessed from an assumed 640x480 25 fps raw
  // size, which is not a real number, so it is blank until measured.
  set('mlib-saved', ' - ');
  const savedNote = document.getElementById('mlib-saved-note');
  if (savedNote) savedNote.textContent = 'Shown once measured against the original file';
  _applyMeasuredToLibrary();
  set('mlib-avg-dur', n > 0 ? (totalDur / n).toFixed(1) + 's avg' : ' - ');
  set('mlib-enc', encCount > 0 ? encCount + ' / ' + n : (n > 0 ? 'None' : ' - '));
  if (typeof loadSpeedPanel === 'function') loadSpeedPanel();
}

// ── Metrics row click ──────────────────────────────────────────
let _selectedSegIdx = null;

function _metricsRowClick(idx) {
  const s = _segmentData[idx];
  if (!s) return;
  _selectedSegIdx = idx;
  // Highlight row
  document.querySelectorAll('#segments-tbody tr.seg-row').forEach((r, i) => {
    r.classList.toggle('row-selected', i === idx);
  });
  showMetricsDetail(s);
}

// See-metrics deep link (Library tab, 2026-09-30): jumps to the Metrics
// tab and opens this exact file's row, reusing the same selection path a
// manual table click takes. Falls back to a clear message when the file
// has no segment record yet (a raw clip that has never been compressed or
// analyzed) instead of landing on a tab that looks empty for no obvious
// reason.
async function viewMetricsForFile(path) {
  if (!path) return;
  if (typeof switchTab === 'function') switchTab('metrics');
  if (!_segmentData || !_segmentData.length) {
    try { await loadSegments(); } catch (e) { /* fall through to the not-found case below */ }
  }
  const idx = _segmentData.findIndex((s) => s.file_path === path);
  if (idx === -1) {
    if (typeof pushNotif === 'function') {
      pushNotif(
        'No metrics yet',
        'This file has not been compressed or analyzed, so there is nothing recorded for it yet.',
        'info', null, 4500,
      );
    }
    return;
  }
  _metricsRowClick(idx);
  const row = document.querySelector('#segments-tbody tr[data-seg-idx="' + idx + '"]');
  if (row && row.scrollIntoView) row.scrollIntoView({ behavior: 'smooth', block: 'center' });
}
window.viewMetricsForFile = viewMetricsForFile;

function showMetricsDetail(s) {
  const noSel = document.getElementById('metrics-no-selection');
  const detail = document.getElementById('metrics-detail');
  if (!noSel || !detail) return;

  noSel.style.display = 'none';
  detail.style.display = 'flex';

  const video = document.getElementById('metrics-video');
  if (video) {
    if (s.file_path && s.file_path.endsWith('.enc')) {
      video.poster = '';
      _setVideoSrc(video, null);
      video.load();
    } else if (s.playable_url) {
      _setVideoSrc(video, s.playable_url);
      video.load();
      video.play().catch(() => {});
    } else {
      _setVideoSrc(video, null);
      video.load();
    }
  }

  // Encryption badge
  const encBadge = document.getElementById('metrics-enc-badge');
  if (encBadge) {
    encBadge.style.display = (s.file_path && s.file_path.endsWith('.enc')) ? '' : 'none';
  }

  // Encrypt button
  const encBtn = document.getElementById('metrics-enc-btn');
  if (encBtn) {
    if (s.file_path && s.file_path.endsWith('.enc')) {
      encBtn.textContent = 'Encrypted';
      encBtn.disabled = true;
      encBtn.style.opacity = '0.5';
    } else {
      encBtn.textContent = 'Encrypt this clip';
      encBtn.disabled = !s.file_path;
      encBtn.style.opacity = s.file_path ? '1' : '0.4';
      encBtn.onclick = () => promptEncryptSegment(s.file_path);
    }
  }

  // Timelapse button (2026-10-01 competitive-gap feature, timelapse.js).
  const tlBtn = document.getElementById('metrics-timelapse-btn');
  if (tlBtn) {
    tlBtn.disabled = !s.file_path;
    tlBtn.style.opacity = s.file_path ? '1' : '0.4';
    tlBtn.onclick = () => makeTimelapseForSegment(s.file_path);
  }

  // Meta grid
  const grid = document.getElementById('metrics-meta-grid');
  if (!grid) return;
  const isEnc = s.file_path && s.file_path.endsWith('.enc');
  const compMb = (s.file_size_kb || 0) / 1024;
  const rawMb = _rawMbOf(s);
  const ratio = rawMb && compMb > 0 ? (rawMb / compMb).toFixed(1) + '×' : ' - ';
  // Same camera label as the table cell.
  // Author: Bloodawn (KheivenD), 2026-05-03 (UI fix pass).
  const camDisplay = _segCamLabel(s);
  const rows = [
    ['Camera', camDisplay || ' - '],
    ['Mode', _segMode(s)],
    ['Timestamp', formatTimestamp(s.timestamp)],
    ['Duration', s.duration_s + 's'],
    ['Object Type', s.object_type || 'unknown'],
    ['Target', s.target_detected ? '▲ YES' : '○ no'],
    ['Motion Regions', s.roi_count],
    ['Size', compMb >= 1 ? compMb.toFixed(2) + ' MB' : (s.file_size_kb || 0) + ' KB'],
    ['Resolution', s.width && s.height ? s.width + ' x ' + s.height + (s.fps ? ' at ' + Math.round(s.fps) + ' fps' : '') : ' - '],
    ['Uncompressed size', rawMb ? rawMb.toFixed(1) + ' MB' : ' - '],
    ['Smaller than uncompressed', ratio],
    ['Quality', s.sharpness_label || ' - '],
    ['Encrypted', isEnc ? 'Yes (AES-256)' : 'No'],
  ];
  grid.innerHTML = rows.map(([k, v]) =>
    `<div class="metrics-meta-row"><span class="metrics-meta-key">${k}</span><span class="metrics-meta-val">${escHtml(String(v))}</span></div>`
  ).join('');

  // Per-clip CPU stats - replaces the old global "CPU Usage by Mode"
  // bars with stats for THIS recording only. Reads cpu_avg/max/min/etc
  // off the segment row, which the backend filled in from the run's
  // cpu_stats.json. Sticky across reloads (file-backed on disk).
  // Author: Bloodawn (KheivenD), 2026-05-03 (per-clip CPU stats).
  _renderClipCpuStats(s);
}

function _renderClipCpuStats(s) {
  const rowsEl = document.getElementById('mode-cpu-rows');
  const labelEl = document.getElementById('mode-cpu-clip-label');
  if (!rowsEl) return;
  // Suppress the global hardware poller from overwriting this card
  // while a row is selected.
  _cpuCardLockedToSelection = true;

  const hasStats = s && (s.cpu_avg !== null && s.cpu_avg !== undefined);
  if (!hasStats) {
    if (labelEl) labelEl.textContent = '· no stats for this clip';
    rowsEl.innerHTML = `
      <div style="color:var(--text-dim);font-size:0.75rem;padding:0.4rem 0;line-height:1.5;">
        No CPU sample for this recording. Stats are captured only for
        runs started after the per-clip tracking change (2026-05-03).
        Re-run a demo with this clip's source to populate it.
      </div>`;
    return;
  }

  const mode = _segMode(s);
  const camLabel = _segCamLabel(s);
  if (labelEl) labelEl.textContent = `· ${mode}  ·  ${camLabel}`;

  const avg = s.cpu_avg;
  const max = s.cpu_max != null ? s.cpu_max : avg;
  const mn  = s.cpu_min != null ? s.cpu_min : avg;
  const n   = s.cpu_samples || 0;
  const dur = s.cpu_duration_s != null ? s.cpu_duration_s : 0;
  const color = avg > 70 ? 'var(--red)' : avg > 40 ? 'var(--amber)' : 'var(--green)';
  const pct = Math.max(2, Math.min(100, avg));

  rowsEl.innerHTML = `
    <div style="margin:0.25rem 0;">
      <div style="display:flex;justify-content:space-between;font-size:0.75rem;margin-bottom:4px;">
        <span style="color:var(--text-dim);">Average CPU</span>
        <span style="font-family:var(--mono);color:${color};font-weight:bold;">${avg.toFixed(1)}%</span>
      </div>
      <div style="height:6px;background:var(--surface3);border-radius:2px;overflow:hidden;">
        <div style="height:100%;width:${pct.toFixed(1)}%;background:${color};border-radius:2px;transition:width 0.6s;"></div>
      </div>
    </div>
    <div class="metrics-library-row" style="font-size:0.75rem;padding-top:0.35rem;">
      <span>Peak / Low</span>
      <span style="font-family:var(--mono);">
        <span style="color:var(--red);">${max.toFixed(1)}%</span>
        /
        <span style="color:var(--green);">${mn.toFixed(1)}%</span>
      </span>
    </div>
    <div class="metrics-library-row" style="font-size:0.75rem;">
      <span>Samples · Duration</span>
      <span style="font-family:var(--mono);color:var(--text-dim);">${n} @ 1s · ${dur.toFixed(1)}s</span>
    </div>
  `;
}

// When the selected row is cleared (e.g., on refresh) we want the
// global hardware poller to take over again.
let _cpuCardLockedToSelection = false;

function _metricsEncryptBtn() {
  const s = _segmentData[_selectedSegIdx];
  if (s && s.file_path) promptEncryptSegment(s.file_path);
}

function _onSegRowEnter(evt, idx) {
  const s = _segmentData[idx];
  if (s) _showSegTooltip(evt, s);
}

// Keyboard focus has no pointer position, so anchor the tooltip to the row.
function _onSegRowFocus(evt, idx) {
  const s = _segmentData[idx];
  if (!s || !evt.currentTarget) return;
  const r = evt.currentTarget.getBoundingClientRect();
  _showSegTooltip({ clientX: r.left + 24, clientY: r.bottom }, s);
}

function _onSegRowKey(evt, idx) {
  if (evt.target !== evt.currentTarget) return;  // a button inside the row
  if (evt.key === 'Enter' || evt.key === ' ') {
    evt.preventDefault();
    _metricsRowClick(idx);
  }
}

// ── Segment inline playback ────────────────────────────────────

// Decrypted clips play from blob: URLs, and each one pins the whole decrypted
// video in memory until it is revoked. Revoke the old URL once no <video> on
// the page still shows it, so repeated decrypts do not pile up.
function _setVideoSrc(video, url) {
  const old = video.getAttribute('src') || '';
  if (url == null) video.removeAttribute('src');
  else video.src = url;
  if (old.startsWith('blob:') && old !== url) {
    const stillShown = Array.from(document.querySelectorAll('video'))
      .some((v) => v.getAttribute('src') === old);
    if (!stillShown) URL.revokeObjectURL(old);
  }
}

// Play in the HOME or SEARCH inline preview (prefix 'home' / 'search').
// Returns false when that tab's preview player is not on the page.
function _playInPreview(prefix, url, path) {
  const wrap  = document.getElementById(prefix + '-preview-wrap');
  const video = document.getElementById(prefix + '-preview-video');
  const label = document.getElementById(prefix + '-preview-label');
  if (!wrap || !video) return false;
  _setVideoSrc(video, url);
  video.load();
  video.play().catch(() => {});
  label.textContent = path.split(/[\\/]/).pop() || path;
  wrap.style.display = '';
  wrap.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  return true;
}

function playSegment(url, path) {
  const activeTab = document.querySelector('.tab-page.active');
  const tabId = activeTab ? activeTab.id : '';

  if (tabId === 'tab-home' && _playInPreview('home', url, path)) return;
  if (tabId === 'tab-search' && _playInPreview('search', url, path)) return;

  // Everywhere else: the METRICS detail panel's player (#metrics-video is the
  // only one, so two clips can never play at once).
  // Author: Bloodawn (KheivenD).
  const video = document.getElementById('metrics-video');
  const noSel = document.getElementById('metrics-no-selection');
  const detail = document.getElementById('metrics-detail');
  if (video) {
    _setVideoSrc(video, url);
    video.load();
    video.play().catch(() => {});
  }
  if (noSel)  noSel.style.display  = 'none';
  if (detail) {
    detail.style.display = '';
    detail.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  }
  // The Clip details panel slides in from the right and stays hidden until
  // opened. Row clicks open it through showMetricsDetail; playing a clip from
  // anywhere else (Unlock and play) must open it too, or the player is there
  // but off screen.
  if (typeof window.xMetricsOpen === 'function') window.xMetricsOpen();
}

function closeHomePreview() {
  const wrap  = document.getElementById('home-preview-wrap');
  const video = document.getElementById('home-preview-video');
  if (wrap) wrap.style.display = 'none';
  if (video) { _setVideoSrc(video, ''); video.load(); }
}

function closeSearchPreview() {
  const wrap  = document.getElementById('search-preview-wrap');
  const video = document.getElementById('search-preview-video');
  if (wrap) wrap.style.display = 'none';
  if (video) { _setVideoSrc(video, ''); video.load(); }
}

// ── Decrypt modal ──────────────────────────────────────────────
let _decryptTargetPath = null;

function promptDecrypt(filePath) {
  _decryptTargetPath = filePath;
  document.getElementById('decrypt-file-label').textContent = filePath;
  document.getElementById('decrypt-password').value = '';
  document.getElementById('decrypt-keyfile').value = '';
  document.getElementById('decrypt-error').style.display = 'none';
  document.getElementById('decrypt-btn').textContent = 'DECRYPT & PLAY';
  document.getElementById('decrypt-btn').disabled = false;
  document.getElementById('decrypt-overlay').classList.add('open');
  setTimeout(() => document.getElementById('decrypt-password').focus(), 50);
}

function closeDecryptModal() {
  document.getElementById('decrypt-overlay').classList.remove('open');
  // Do not leave the password in the DOM for autofill or the console.
  document.getElementById('decrypt-password').value = '';
  _decryptTargetPath = null;
}

function _decryptOverlayClick(evt) {
  if (evt.target === document.getElementById('decrypt-overlay')) closeDecryptModal();
}

async function doDecrypt() {
  const targetPath = _decryptTargetPath;
  if (!targetPath) return;
  const password = document.getElementById('decrypt-password').value.trim() || null;
  const keyFile  = document.getElementById('decrypt-keyfile').value.trim() || null;

  if (!password && !keyFile) {
    const errEl = document.getElementById('decrypt-error');
    errEl.textContent = 'Enter a password or key file path.';
    errEl.style.display = 'block';
    return;
  }

  const btn = document.getElementById('decrypt-btn');
  btn.textContent = 'DECRYPTING…';
  btn.disabled = true;
  document.getElementById('decrypt-error').style.display = 'none';

  try {
    const res = await fetch('/api/decrypt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file_path: targetPath, password, key_file: keyFile }),
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({ error: res.statusText }));
      const errEl = document.getElementById('decrypt-error');
      errEl.textContent = err.error || 'Decryption failed.';
      errEl.style.display = 'block';
      btn.textContent = 'DECRYPT & PLAY';
      btn.disabled = false;
      return;
    }

    // Stream the decrypted video into a blob URL for inline playback.
    // Uses targetPath because closeDecryptModal() nulls _decryptTargetPath.
    const blob = await res.blob();
    const blobUrl = URL.createObjectURL(blob);
    closeDecryptModal();
    playSegment(blobUrl, targetPath + ' (decrypted)');

  } catch(e) {
    const errEl = document.getElementById('decrypt-error');
    errEl.textContent = 'Network error: ' + e.message;
    errEl.style.display = 'block';
    btn.textContent = 'DECRYPT & PLAY';
    btn.disabled = false;
  }
}

// ── Browse for video file (native OS dialog, local only) ──────
