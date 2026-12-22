/*
 * src/surveillance/server/web/static/js/status.js
 *
 * SVCS dashboard - status module. Carved verbatim from the former single
 * inline <script> in index.html (TASK 1.5). Loaded as a classic script in
 * original execution order, so behavior is identical; all functions stay
 * global (reachable from inline on* handlers and the other modules).
 * Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - JS split).
 */
// Hidden tabs skip their poll: no network, and no row rebuild that would
// drop a keyboard user's focus every few seconds.
function _whenVisible(fn) {
  return () => { if (!document.hidden) fn(); };
}

document.addEventListener('visibilitychange', () => {
  if (!document.hidden && typeof pollStatus === 'function') pollStatus();
});

function startPolling() {
  if (statusInterval) clearInterval(statusInterval);
  if (storageInterval) clearInterval(storageInterval);
  if (segmentsInterval) clearInterval(segmentsInterval);
  if (jobsInterval) clearInterval(jobsInterval);
  if (savingsInterval) clearInterval(savingsInterval);
  statusInterval  = setInterval(_whenVisible(pollStatus), 1200);
  storageInterval = setInterval(_whenVisible(pollStorage), 5000);
  segmentsInterval = setInterval(_whenVisible(loadSegments), 8000);
  // Recent-jobs panel (R4 Phase 1): cheap read of a small JSON; a slow
  // refresh also picks up auto-compress batches finished by the daemon.
  jobsInterval = setInterval(_whenVisible(loadRecentJobs), 15000);
  loadRecentJobs();
  // Measured savings from savings_bp.py (RESEARCH-DESKTOP-DEEPDIVE-2026-09.md B3).
  savingsInterval = setInterval(_whenVisible(pollMeasuredSavings), 15000);
  pollMeasuredSavings();
}

let _statusPollInFlight = false;

async function pollStatus() {
  // One poll at a time: a slow response arriving after a newer one would
  // replay a stale running=true snapshot and re-fire the stopped transition
  // (reopening the completion modal the user already dismissed).
  if (_statusPollInFlight) return;
  _statusPollInFlight = true;
  try {
    const res  = await fetch('/api/status');
    const data = await res.json();

    document.getElementById('stat-frames').textContent   = fmtNum(data.frame_count || 0);
    document.getElementById('stat-segments').textContent = fmtNum(data.segment_count || 0);
    document.getElementById('stat-fps').textContent      = data.fps != null ? data.fps : ' - ';

    // Notify when a new segment is saved
    const curSeg = data.segment_count || 0;
    if (data.running && _lastSegmentCount > 0 && curSeg > _lastSegmentCount) {
      const delta = curSeg - _lastSegmentCount;
      pushNotif('SEGMENT SAVED', `${delta} new compressed clip${delta > 1 ? 's' : ''} written - ${curSeg} total`, 'success', null, 4000);
    }
    _lastSegmentCount = curSeg;
    renderLiveClips(data.segment_files || []);

    const fill  = document.getElementById('progress-fill');
    const pctEl = document.getElementById('progress-pct');

    if (data.running) {
      const pct = data.progress_pct;   // null for live/unknown-length sources
      if (pct != null) {
        // Known-length file: show real percentage
        fill.classList.remove('running');
        fill.style.width = pct + '%';
        pctEl.textContent = pct.toFixed(1) + '%';
      } else {
        // Live stream / unknown length: animated shimmer
        fill.classList.add('running');
        fill.style.width = '100%';
        pctEl.textContent = '';
      }
    } else {
      fill.classList.remove('running');
      fill.style.width = '0%';
      pctEl.textContent = '';
    }

    // Human-readable status message
    const statusEl = document.getElementById('status-message');
    if (statusEl) {
      const friendly = _friendlyStatus(data);
      statusEl.textContent = friendly.text;
      statusEl.className = 'status-message' + (friendly.cls ? ' ' + friendly.cls : '');
    }

    if (data.running !== lastRunning) {
      setPipelineRunning(data.running);
      const wasRunning = lastRunning;
      lastRunning = data.running;
      if (!data.running && data.error) {
        showError('Pipeline error: ' + data.error);
      }
      if (!data.running && wasRunning) {
        // R4 Phase 1 (NN/g): a long run just ended - show the explicit,
        // user-dismissed completion summary and refresh the job record.
        maybeShowLatestJobSummary('pipeline');
        loadRecentJobs();
        if (typeof refreshRunSummary === 'function') setTimeout(refreshRunSummary, 1500);
        // The index records the output just after the run ends.
        pollMeasuredSavings();
        setTimeout(pollMeasuredSavings, 3000);
      }
    }

    // sync mode chips from last running config
    if (data.config && data.config.mode) {
      document.querySelectorAll('.mode-chip[data-mode]').forEach(c => {
        c.classList.toggle('active', c.dataset.mode === data.config.mode);
      });
      const _enhChip = document.getElementById('chip-enhance');
      _enhChip.classList.toggle('active', !!data.config.enhance);
      // Show the REAL resolved backend, not just "enhance was requested" -
      // enhancer_backend comes from surveillance.server.state._status, set once Enhancer()
      // actually constructs, so a silent fallback to bicubic (missing the
      // optional Real-ESRGAN install) is visible here instead of hidden.
      if (data.config.enhance && data.enhancer_backend) {
        const isAi = !data.enhancer_backend.startsWith('bicubic');
        const askedForAi = !!data.config.enhance_model && data.config.enhance_model !== 'bicubic';
        _enhChip.textContent = isAi
          ? 'SR ENHANCE \u00b7 AI (' + data.config.enhance_model.toUpperCase() + ')'
          : 'SR ENHANCE \u00b7 BICUBIC (no AI)';
        // Only flag it red when AI was requested but didn't actually run
        // (missing install extra/weights) - picking bicubic on purpose is
        // not a warning, just an honest label.
        _enhChip.classList.toggle('chip-warn', askedForAi && !isAi);
      } else {
        _enhChip.textContent = 'SR ENHANCE';
        _enhChip.classList.remove('chip-warn');
      }
      // config.encrypt is only what was REQUESTED. A run with no password or
      // key file, a missing cryptography package or an unreadable key writes
      // plaintext, so the chip also checks encryption_failures, which comes
      // from the live ROIEncoder (pipeline_runner's finish_segment patch).
      const _encChip = document.getElementById('chip-encrypt');
      const encRequested = !!data.config.encrypt;
      const encFailures = data.encryption_failures || 0;
      if (encRequested) {
        const encHealthy = encFailures === 0;
        _encChip.classList.toggle('active', encHealthy);
        _encChip.classList.toggle('chip-warn', !encHealthy);
        _encChip.textContent = encHealthy
          ? 'AES-256'
          : 'AES-256 · ' + encFailures + ' UNENCRYPTED!';
      } else {
        _encChip.classList.remove('active', 'chip-warn');
        _encChip.textContent = 'AES-256';
      }
    }

    // ── HOME hero strip ────────────────────────────────────────
    _updateHeroStrip(data);
    // Global activity drawer (visible on every tab).
    _updateGlobalStatus(data);

  } catch(e) { /* ignore network errors during poll */ }
  finally { _statusPollInFlight = false; }
}

// Mirrors the same status snapshot into the always-mounted global drawer
// (see index.html #global-drawer / global_status.js) so "what is SVCS
// doing right now" - including things that never touch the HOME tab at
// all, like an update check or an auto-compress daemon event logged
// elsewhere - is visible no matter which tab is open.
function _updateGlobalStatus(data) {
  const msgEl = document.getElementById('global-status-msg');
  const fill  = document.getElementById('global-progress-fill');
  const pctEl = document.getElementById('global-progress-pct');
  if (!msgEl || !fill || !pctEl) return;

  const friendly = _friendlyStatus(data);
  msgEl.textContent = friendly.text;
  msgEl.style.color = friendly.cls === 'done' ? 'var(--green)'
                    : data.error ? 'var(--red)' : 'var(--text)';

  if (data.running) {
    const pct = data.progress_pct;
    if (pct != null) {
      fill.classList.remove('running');
      fill.style.width = pct + '%';
      pctEl.textContent = pct.toFixed(1) + '%';
    } else {
      fill.classList.add('running');
      fill.style.width = '100%';
      pctEl.textContent = '';
    }
  } else {
    fill.classList.remove('running');
    fill.style.width = '0%';
    pctEl.textContent = '';
  }
}

function _updateHeroStrip(data) {
  const dot   = document.getElementById('home-hero-dot');
  const label = document.getElementById('home-hero-label');
  const camChip  = document.getElementById('hero-chip-camera');
  const modeChip = document.getElementById('hero-chip-mode');
  const encChip  = document.getElementById('hero-chip-enc');
  const upChip   = document.getElementById('hero-chip-uptime');
  if (!dot) return;

  if (data.running) {
    dot.className   = 'home-hero-dot running';
    label.textContent = 'LIVE';
    label.title = 'Compression pipeline is running.';
    label.style.color = 'var(--green)';
  } else if (data.error) {
    dot.className   = 'home-hero-dot error';
    label.textContent = 'ERROR';
    label.title = 'The last run stopped with an error. See the error banner.';
    label.style.color = 'var(--red)';
  } else {
    dot.className   = 'home-hero-dot';
    label.textContent = 'OFFLINE';
    label.style.color = 'var(--text-dim)';
    label.title = 'Pipeline is idle: nothing is compressing right now. The web server itself is up. Press Start to begin.';
  }

  if (data.config) {
    const src = data.config.input_source || data.config.camera_id || ' - ';
    camChip.textContent = src.split(/[\/]/).pop() || src;
    camChip.classList.toggle('lit', data.running);
    const mode = data.config.mode || ' - ';
    modeChip.textContent = 'Mode: ' + mode;
    const encrypted = !!(data.config.encrypt);
    encChip.style.display = encrypted ? '' : 'none';
  }

  // Uptime from segment count (rough)
  const segs = data.segment_count || 0;
  if (data.running && segs > 0) {
    upChip.textContent = segs + ' seg' + (segs !== 1 ? 's' : '') + ' written';
  } else if (data.running) {
    upChip.textContent = 'Starting…';
  } else {
    upChip.textContent = 'Idle, press Start to begin';
  }
}

let lastRunning = false;
let _lastSegmentCount = 0;

async function pollStorage() {
  try {
    const res  = await fetch('/api/storage');
    const data = await res.json();
    if (data.available) {
      const mb = data.total_mb;
      _lastStorageMb = mb;
      if (mb >= 1000) {
        document.getElementById('stat-storage').textContent = (mb/1024).toFixed(2);
        document.getElementById('stat-storage-unit').textContent = 'GB used';
      } else {
        document.getElementById('stat-storage').textContent = mb > 0 ? mb.toFixed(1) : ' - ';
        document.getElementById('stat-storage-unit').textContent = 'MB used';
      }
      // Compression ratio from segments table
      _updateCompressionRatio();
    }
  } catch(e) {}
}

// Real before/after bytes for files SVCS actually compressed, kept
// separate from the raw-vs-compressed estimate in _updateCompressionRatio
// below. That estimate compares against theoretical raw RGB frames, which
// answers "does video compression exist" more than "did SVCS help" - see
// savings_bp.py's own docstring. This shows the honest number next to it.
async function pollMeasuredSavings() {
  const el = document.getElementById('stat-measured-savings');
  if (!el) return;
  try {
    const res = await fetch('/api/savings');
    const d = await res.json();
    const m = d.measured || {};
    window._measuredSavings = m;
    const r = m.result;
    if (m.files > 0 && r && r.verdict === 'saved') {
      const savedStr = r.saved_mb >= 1024 ? (r.saved_mb / 1024).toFixed(2) + ' GB' : r.saved_mb.toFixed(1) + ' MB';
      const ratioStr = r.ratio ? `, ${r.ratio.toFixed(1)}\u00d7 smaller` : '';
      el.textContent = `Measured: ${savedStr} saved over ${m.files} file${m.files === 1 ? '' : 's'} (${r.saved_pct}%${ratioStr})`;
    } else if (m.files > 0 && r) {
      el.textContent = `Measured: no space saved over ${m.files} file${m.files === 1 ? '' : 's'}`;
    } else {
      el.textContent = 'Measured: no compressed files with a known source yet';
    }
    _renderLastResult(m.last);
    _applyMeasuredToLibrary();
  } catch (e) {}
}

// The Home page "Last result" card: the newest compressed file, measured from
// real file sizes (shared algorithm, see surveillance/telemetry/result_numbers.py).
function _renderLastResult(last) {
  const card = document.getElementById('last-result');
  if (!card) return;
  if (!last || last.verdict === 'unknown') { card.hidden = true; return; }
  const head = document.getElementById('lr-head');
  head.textContent = last.headline;
  head.classList.toggle('none', last.verdict !== 'saved');
  document.getElementById('lr-detail').textContent = `${last.name}: ${last.detail}`;
  card.hidden = false;
}

function _updateCompressionRatio() {
  const ratioEl = document.getElementById('stat-savings-ratio');
  if (!ratioEl || !_segmentData.length) return;
  // Estimate raw size from segment metadata and compare to actual file sizes
  let totalRawMb = 0;
  let totalCompMb = 0;
  _segmentData.forEach(s => {
    const rawMb = _rawMbOf(s);
    if (rawMb === null) return;              // unknown size: leave this clip out
    const compMb = (s.file_size_kb || 0) / 1024;
    totalRawMb += rawMb;
    totalCompMb += compMb;
  });
  if (totalCompMb > 0 && totalRawMb > 0) {
    const ratio = totalRawMb / totalCompMb;
    _lastCompressionRatio = ratio.toFixed(1);
    ratioEl.textContent = `Against uncompressed frames: ${_lastCompressionRatio}\u00d7`;
    ratioEl.title = 'Computed from each clip real resolution, frame rate and length. This compares with uncompressed frames, not with your source file; the measured figure is under it.';
    ratioEl.style.color = ratio >= 10 ? 'var(--green)' : ratio >= 3 ? 'var(--teal)' : 'var(--text-dim)';
  }
}

// Store segment data for tooltip lookups (keyed by row index)
let _segmentData = [];



// Finished clips of the current run. Each button loads its clip into the
// player; the clip being watched is kept when new ones arrive, so a playing
// video is never reset by a status poll.
let _liveClipsKey = '';
function renderLiveClips(files) {
  const box = document.getElementById('live-clips');
  const list = document.getElementById('live-clips-list');
  const player = document.getElementById('live-clips-player');
  if (!box || !list || !player) return;
  if (!files.length) {
    box.style.display = 'none'; _liveClipsKey = '';
    player.pause(); player.removeAttribute('src'); player.style.display = 'none';
    return;
  }
  const key = files.join('|');
  if (key === _liveClipsKey) return;
  _liveClipsKey = key;
  box.style.display = 'block';
  list.innerHTML = '';
  files.forEach((fp, i) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn btn-ghost';
    b.textContent = 'Clip ' + (i + 1);
    b.addEventListener('click', () => {
      player.src = '/api/media?path=' + encodeURIComponent(fp);
      player.style.display = 'block';
      player.play().catch(() => {});
    });
    list.appendChild(b);
  });
}
window.renderLiveClips = renderLiveClips;
