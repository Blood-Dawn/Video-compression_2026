/*
 * src/surveillance/server/web/static/js/metrics.js
 *
 * SVCS dashboard - metrics module. A classic script: its functions stay global so
 * the other modules and the data-on-* dispatcher can call them.
 * Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - JS split).
 */
// System-load history chart (uPlot)
// /api/system_metrics reports cpu_pct/ram_pct every 2s; this keeps a capped
// client-side history of them and plots it (RESEARCH-DESKTOP-DEEPDIVE-2026-09 B1).
let _mHistT = [];
let _mHistCpu = [];
let _mHistRam = [];
let _mHistChart = null;

// Chart colors follow the theme. They are read when the chart is built, so a theme change
// shows on the next rebuild (the chart is rebuilt whenever the METRICS tab opens).
function _chartInk() {
  const light = document.documentElement.getAttribute('data-theme') === 'light';
  return light
    ? { axis: 'rgba(71,90,115,0.9)', cpu: '#8f5400', ram: '#08706a' }
    : { axis: 'rgba(200,200,210,0.5)', cpu: '#ffb84d', ram: '#4ecdc4' };
}
const _M_HIST_MAX = 300; // ~10 minutes at one sample per 2s

function _pushHistoryPoint(cpuPct, ramPct) {
  _mHistT.push(Date.now() / 1000);
  _mHistCpu.push(cpuPct);
  _mHistRam.push(ramPct);
  if (_mHistT.length > _M_HIST_MAX) {
    _mHistT.shift(); _mHistCpu.shift(); _mHistRam.shift();
  }
  _renderHistoryChart();
}

function _renderHistoryChart() {
  const el = document.getElementById('metrics-history-chart');
  // typeof guard: uPlot is a vendored script loaded before this file, but
  // fail soft rather than throw if it's ever missing (e.g. a stripped build).
  if (!el || typeof uPlot === 'undefined' || el.offsetWidth === 0) return;
  const data = [_mHistT, _mHistCpu, _mHistRam];
  if (_mHistChart) {
    _mHistChart.setData(data);
    return;
  }
  const opts = {
    width: el.offsetWidth,
    height: 100,
    padding: [8, 8, 0, 0],
    cursor: { show: false },
    legend: { show: false },
    axes: [
      { show: false },
      { stroke: _chartInk().axis, font: '10px monospace', size: 28,
        values: (u, vals) => vals.map((v) => v + '%') },
    ],
    scales: { y: { range: [0, 100] } },
    series: [
      {},
      { label: 'CPU', stroke: _chartInk().cpu, width: 1.5, points: { show: false } },
      { label: 'RAM', stroke: _chartInk().ram, width: 1.5, points: { show: false } },
    ],
  };
  el.innerHTML = '';
  try {
    _mHistChart = new uPlot(opts, data, el);
  } catch (e) {
    // Never let a chart-library failure take down the METRICS tab.
  }
}

function _resizeHistoryChart() {
  const el = document.getElementById('metrics-history-chart');
  if (!el) return;
  if (!_mHistChart && el.offsetWidth > 0) { _renderHistoryChart(); return; }
  if (_mHistChart && el.offsetWidth > 0) {
    _mHistChart.setSize({ width: el.offsetWidth, height: 100 });
  }
}

function openHelp() {
  document.getElementById('help-overlay').classList.add('open');
  document.body.style.overflow = 'hidden';
}
function closeHelp() {
  document.getElementById('help-overlay').classList.remove('open');
  document.body.style.overflow = '';
}
function _helpOverlayClick(evt) {
  if (evt.target === document.getElementById('help-overlay')) closeHelp();
}
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') closeHelp();
});

// What the card is called, or null when nothing runs on it.
function _gpuName(data) {
  if (data.model_gpu) return data.gpu_name || 'Graphics card';
  return data.available ? data.device_name : null;
}

// The GPU cell on Home, and device choices named after the real card.
function _showGpu(data) {
  const name = _gpuName(data);
  const cell = document.getElementById('hw-gpu-cell');
  if (cell) {
    cell.style.display = '';
    _hwSet('hw-gpu-val', 'text', name || 'none, using CPU');
  }
  // The installed app reaches the card through DirectML, so "CUDA" and
  // "Apple Silicon" would be the wrong names for the same choice.
  const select = document.getElementById('enhance-device');
  if (!select || !data.model_gpu || data.cuda_available || data.mps_available) return;
  const cuda = select.querySelector('option[value="cuda"]');
  const mps = select.querySelector('option[value="mps"]');
  if (cuda) cuda.textContent = 'Graphics card (' + name + ')';
  if (mps) mps.hidden = true;
}

async function loadGpuInfo() {
  try {
    _showGpu(await (await fetch('/api/gpu_info')).json());
  } catch (_) { /* the cell stays hidden; Check GPU reports errors */ }
}

function _gpuReport(data) {
  const name = _gpuName(data);
  const test = data.test;
  if (data.model_gpu && test && test.ok) {
    return { color: 'var(--green)', text: name + ' is detected and working. Test run: the detection model took ' +
      test.gpu_ms + ' ms on it and ' + test.cpu_ms + ' ms on the CPU. Search, detection and Real-ESRGAN General ' +
      'use it, and jobs that do get a GPU badge.' };
  }
  if (data.model_gpu && test) {
    return { color: 'var(--amber)', text: name + ' is detected, but the test failed: ' + test.reason + '.' };
  }
  let text = data.note || 'No GPU detected. CPU will be used.';
  if (data.mobile_note) text += ' ' + data.mobile_note;
  return { color: data.will_work ? 'var(--green)' : data.available ? 'var(--amber)' : 'var(--text-dim)', text };
}

async function checkGpu() {
  const msgEl = document.getElementById('gpu-status-msg');
  msgEl.textContent = 'Testing the GPU…';
  msgEl.style.color = 'var(--text-dim)';
  try {
    const res  = await fetch('/api/gpu_info?test=1');
    const data = await res.json();
    const report = _gpuReport(data);
    msgEl.style.color = report.color;
    msgEl.textContent = report.text + ' Checked at ' + new Date().toLocaleTimeString() + '.';
    _showGpu(data);
  } catch(e) {
    msgEl.textContent = 'GPU check failed: ' + e;
    msgEl.style.color = 'var(--red)';
  }
}

window.addEventListener('DOMContentLoaded', loadGpuInfo);

// Hardware / power metrics
let _hwInterval = null;

async function pollHardware() {
  try {
    const res  = await fetch('/api/system_metrics');
    const d    = await res.json();
    if (!d.available) return;
    _applyHardwareMetrics(d);
  } catch(_) {}
}

function _applyHardwareMetrics(d) {
  // HOME strip
  const cpuPct = d.cpu_pct ?? 0;
  const ramPct = d.ram_pct ?? 0;
  const batPct = d.battery_pct;

  _hwSet('hw-cpu-fill',  'width', cpuPct + '%');
  _hwSet('hw-ram-fill',  'width', ramPct + '%');
  _hwSet('hw-cpu-val',   'text',  cpuPct.toFixed(0) + '%');
  _hwSet('hw-ram-val',   'text',  (d.ram_used_mb ?? 0) >= 1024
    ? ((d.ram_used_mb / 1024).toFixed(1) + ' GB')
    : ((d.ram_used_mb ?? 0) + ' MB'));

  const cpuFill = document.getElementById('hw-cpu-fill');
  if (cpuFill) cpuFill.style.background = cpuPct > 80 ? 'var(--red)' : cpuPct > 50 ? 'var(--amber)' : 'var(--green)';

  _pushHistoryPoint(cpuPct, ramPct);

  if (batPct !== null && batPct !== undefined) {
    const batCell = document.getElementById('hw-battery-cell');
    if (batCell) batCell.style.display = '';
    _hwSet('hw-bat-fill', 'width', batPct + '%');
    const plugged = d.battery_plugged;
    _hwSet('hw-bat-val', 'text', batPct.toFixed(0) + '%' + (plugged ? ' CHG' : ''));
    const batFill = document.getElementById('hw-bat-fill');
    if (batFill) batFill.style.background = batPct < 20 ? 'var(--red)' : batPct < 50 ? 'var(--amber)' : 'var(--green)';
  }

  if (d.storage_mb_hr !== null && d.storage_mb_hr !== undefined) {
    _hwSet('hw-rate-val', 'text', d.storage_mb_hr.toFixed(1) + ' MB/hr');
  }

  if (d.estimated_hrs !== null && d.estimated_hrs !== undefined) {
    const etaCell = document.getElementById('hw-eta-cell');
    if (etaCell) etaCell.style.display = '';
    const hrs = d.estimated_hrs;
    const hStr = hrs >= 1 ? hrs.toFixed(1) + ' hr' : Math.round(hrs * 60) + ' min';
    _hwSet('hw-eta-val', 'text', hStr + ' left');
  }

  // METRICS per-mode bars
  const avgs = d.mode_avgs || {};
  const modeLabels = _MODE_CPU_LABELS;
  const rows = document.getElementById('mode-cpu-rows');
  // If a row is currently selected in the metrics table, leave the
  // CPU card alone - it's showing per-clip stats for that recording
  // and the global poller would clobber them on every tick.
  // Author: Bloodawn (KheivenD), 2026-05-03 (per-clip CPU stats).
  if (rows && !_cpuCardLockedToSelection) {
    const keys = Object.keys(modeLabels);
    const anyData = keys.some(k => avgs[k]);
    if (anyData) {
      const maxAvg = Math.max(1, ...keys.map(k => avgs[k]?.avg || 0));
      rows.innerHTML = keys.map(k => {
        const a = avgs[k];
        if (!a) return `<div class="metrics-library-row"><span>${modeLabels[k]}</span><span style="font-size:0.75rem;color:var(--text-dim);">no data yet</span></div>`;
        const pct = (a.avg / Math.max(maxAvg, 100)) * 100;
        const color = a.avg > 70 ? 'var(--red)' : a.avg > 40 ? 'var(--amber)' : 'var(--green)';
        // FIX 2: samples loaded from a prior install are flagged historical so
        // they are not mistaken for this install's measurements.
        const histTag = a.historical
          ? ` <span style="color:var(--text-dim);font-style:italic;">(previous runs)</span>` : '';
        return `<div style="margin:0.25rem 0;">
          <div style="display:flex;justify-content:space-between;font-size:0.75rem;margin-bottom:2px;">
            <span style="color:var(--text-dim);">${modeLabels[k]}</span>
            <span style="font-family:var(--mono);color:${color};">${numText(a.avg)}% avg · ${numText(a.n)} samples${histTag}</span>
          </div>
          <div style="height:5px;background:var(--surface3);border-radius:2px;overflow:hidden;">
            <div style="height:100%;width:${pct.toFixed(1)}%;background:${color};border-radius:2px;transition:width 0.6s;"></div>
          </div>
        </div>`;
      }).join('');
    }
  }

  // Storage rate in metrics card
  if (d.storage_mb_hr !== null && d.storage_mb_hr !== undefined) {
    _hwSet('mode-cpu-rate', 'text', d.storage_mb_hr.toFixed(1) + ' MB / hr');
  }

  // Battery in metrics card
  if (batPct !== null && batPct !== undefined && !d.battery_plugged) {
    const brow = document.getElementById('mode-cpu-battery-row');
    if (brow) brow.style.display = '';
    if (d.estimated_hrs !== null && d.estimated_hrs !== undefined) {
      const hrs = d.estimated_hrs;
      const hStr = hrs >= 1 ? hrs.toFixed(1) + ' hr remaining' : Math.round(hrs * 60) + ' min remaining';
      _hwSet('mode-cpu-battery', 'text', hStr);
    }
  }
}

const _MODE_CPU_LABELS = {
  mode0: 'Mode 0 · Live Surveillance',
  mode1: 'Mode 1 · Event Recording',
  mode2: 'Mode 2 · Smart Compress',
  mode3: 'Mode 3 · Object Only',
};

function _hwSet(id, prop, val) {
  const el = document.getElementById(id);
  if (!el) return;
  if (prop === 'text') el.textContent = val;
  else if (prop === 'width') el.style.width = val;
}

function switchTab(name) {
  document.querySelectorAll('.tab-btn').forEach(btn => {
    const current = btn.dataset.tab === name;
    btn.classList.toggle('active', current);
    if (current) btn.setAttribute('aria-current', 'page');
    else btn.removeAttribute('aria-current');
  });
  document.querySelectorAll('.tab-page').forEach(page => {
    page.classList.toggle('active', page.id === 'tab-' + name);
  });
  // When switching to metrics, ensure library summary is current
  if (name === 'deep' && typeof dsOnTabShow === 'function') dsOnTabShow();
  if (name === 'metrics') { _updateLibrarySummary(_segmentData); _resizeHistoryChart(); }
  // Auto-compress tab: start/stop its status poll + log stream on show/hide.
  if (name === 'autocompress' && typeof acOnTabShow === 'function') acOnTabShow();
  if (name !== 'autocompress' && typeof acOnTabHide === 'function') acOnTabHide();
  // Security cam tab: refresh while it is open, stop when it is hidden.
  if (name === 'security' && typeof scOnTabShow === 'function') scOnTabShow();
  if (name !== 'security' && typeof scOnTabHide === 'function') scOnTabHide();
  // Dev tab: its log poll runs only while it is open.
  if (name === 'dev' && typeof devOnTabShow === 'function') devOnTabShow();
  if (name !== 'dev' && typeof devOnTabHide === 'function') devOnTabHide();
}

// Metrics table filter
// Lowercased JSON of each segment row, built once per row object instead of on
// every keystroke. loadSegments replaces the row objects, so a WeakMap entry
// never outlives the data it was built from.
const _segSearchText = new WeakMap();

function _segHaystack(s) {
  let text = _segSearchText.get(s);
  if (text === undefined) {
    text = JSON.stringify(s).toLowerCase();
    _segSearchText.set(s, text);
  }
  return text;
}

function filterMetricsTable() {
  const query   = (document.getElementById('met-filter-cam')?.value || '').toLowerCase();
  const typeSel = document.getElementById('met-filter-type')?.value || '';
  const encOnly = document.getElementById('met-filter-enc')?.checked || false;

  document.querySelectorAll('#segments-tbody tr.seg-row').forEach((row, idx) => {
    const s = _segmentData[idx];
    if (!s) { row.style.display = ''; return; }
    let show = true;
    if (query && !_segHaystack(s).includes(query)) show = false;
    if (typeSel && s.object_type !== typeSel) show = false;
    if (encOnly && !(s.file_path && s.file_path.endsWith('.enc'))) show = false;
    row.style.display = show ? '' : 'none';
  });
}

window.addEventListener('DOMContentLoaded', () => {
  startSSE();
  startPolling();
  // Sweep dangling rows (file gone from disk) BEFORE first table
  // render so old test recordings don't flash up and then disappear.
  // Author: Bloodawn (KheivenD), 2026-05-03 (cleanup of dead rows).
  _cleanupMissingSegments().then(() => loadSegments());
  pollStorage();
  pollStatus();
  pollHardware();
  if (_hwInterval) clearInterval(_hwInterval);
  _hwInterval = setInterval(pollHardware, 2000);
  // Evaluate initial input source so Camera ID field visibility is correct
  const initSrc = document.getElementById('input-source').value;
  _onInputSourceChange(initSrc);
  _onSensitivityChange(document.getElementById('sensitivity-slider').value);
  // Initialize segment length slider display
  // Segment length is set by SegPlan.refresh() through _onInputSourceChange above.
});

// AI Plate Reader - post-process SR + ALPR on a saved segment
//
// Wires the inline preview "READ PLATES" button (and any future caller)
// to /api/enhance/plates. Pulls the absolute file path back out of the
// player's /api/media?path=... URL, fires the request, and renders the
// candidate-plate list inside #plate-modal so the operator can see
// confidence, vote count, and verdict for each read.
//
// Author: Bloodawn (KheivenD), 2026-05-02

