/*
 * src/surveillance/server/web/static/js/live_metrics.js
 *
 * The "Compressing now" card on the Metrics tab. It asks for numbers once a
 * second while the tab is on screen and keeps the last run's after it ends.
 * Author: Bloodawn (KheivenD), 2026-12-31 (live metrics).
 */
let _lmCharts = {};
let _lmWasRunning = false;
let _lmBusy = false;

const _LM_CHARTS = [
  ['output_mb', 'Output written (MB)', '#4ecdc4'],
  ['fps', 'Speed (frames per second)', '#7aa2f7'],
  ['cpu', 'CPU (%)', '#ffb84d'],
  ['motion', 'Motion regions per frame', '#f7768e'],
  ['si', 'Detail in the picture (SI)', '#c0a8ff'],
  ['ti', 'Movement in the picture (TI)', '#c0a8ff'],
];

function _lmClock(s) {
  if (s === null || s === undefined) return '-';
  const t = Math.round(s);
  const h = Math.floor(t / 3600);
  const m = Math.floor(t / 60) % 60;
  return (h ? h + ':' + String(m).padStart(2, '0') : String(m)) + ':' + String(t % 60).padStart(2, '0');
}

function _lmTiles(data) {
  const n = data.now;
  const has = (v) => v !== null && v !== undefined;
  const tiles = [
    ['Progress', n.total_frames ? Math.min(100, n.frames / n.total_frames * 100).toFixed(1) + '%' : fmtNum(n.frames || 0),
      n.total_frames ? `${fmtNum(n.frames)} of ${fmtNum(n.total_frames)} frames` : 'frames read'],
    data.running
      ? ['Speed', has(n.fps) ? n.fps + ' fps' : '-', has(n.realtime) ? `${n.realtime}x the video's own speed` : '']
      : ['Average speed', n.elapsed_s ? (n.frames / n.elapsed_s).toFixed(1) + ' fps' : '-', 'over the whole run'],
    [data.running ? 'Time left' : 'Took', _lmClock(data.running ? n.eta_s : n.elapsed_s),
      data.running ? `${_lmClock(n.elapsed_s)} so far` : ''],
    ['Output so far', n.output_bytes ? fmtBytes(n.output_bytes) : '-',
      `${n.segments || 0} clip${n.segments === 1 ? '' : 's'} finished`],
    ['Output bitrate', has(n.kbps) ? (n.kbps / 1000).toFixed(2) + ' Mb/s' : '-', 'average over the video so far'],
    ['Against the source', has(n.smaller_by) ? (n.smaller_by >= 1 ? n.smaller_by.toFixed(1) + 'x smaller'
      : (1 / n.smaller_by).toFixed(2) + 'x larger') : '-', 'estimate for the part read so far'],
  ];
  document.getElementById('lm-tiles').innerHTML = tiles.map(([k, v, d]) =>
    `<div class="x-tile"><div class="x-k">${escHtml(k)}</div><div class="x-v">${escHtml(String(v))}</div><div class="x-d">${escHtml(d)}</div></div>`).join('');
}

function _lmDraw(history) {
  if (typeof uPlot === 'undefined') return;
  const host = document.getElementById('lm-charts');
  const light = document.documentElement.getAttribute('data-theme') === 'light';
  const axis = light ? 'rgba(71,90,115,0.9)' : 'rgba(200,200,210,0.6)';
  // Every box goes in before any chart is sized.
  _LM_CHARTS.forEach(([key, title]) => {
    if (document.getElementById('lm-' + key)) return;
    host.insertAdjacentHTML('beforeend',
      `<figure class="an-live"><figcaption class="x-d">${escHtml(title)}</figcaption><div id="lm-${key}" role="img" aria-label="${escHtml(title)} over the run"></div></figure>`);
  });
  _LM_CHARTS.forEach(([key, title, color]) => {
    const el = document.getElementById('lm-' + key);
    const width = el.parentElement.clientWidth;
    if (!width) return;
    const data = [history.t, history[key]];
    let chart = _lmCharts[key];
    if (!chart) {
      chart = _lmCharts[key] = new uPlot({
        width, height: 100, legend: { show: false }, cursor: { show: false },
        scales: { x: { time: false } },
        axes: [
          { stroke: axis, font: '10px monospace', size: 24, space: 60, values: (u, v) => v.map(_lmClock) },
          { stroke: axis, font: '10px monospace', size: 44 },
        ],
        series: [{}, { label: title, stroke: color, width: 1.4, spanGaps: true, points: { show: false } }],
      }, data, el);
    } else {
      if (chart.width !== width) chart.setSize({ width, height: 100 });
      chart.setData(data);
    }
  });
}

async function lmPoll() {
  const tab = document.getElementById('tab-metrics');
  if (_lmBusy || document.hidden || !tab || !tab.classList.contains('active')) return;
  _lmBusy = true;
  try {
    const data = await (await fetch('/api/live_metrics')).json();
    const card = document.getElementById('lm-card');
    const has = data.now && data.now.elapsed_s !== undefined;
    card.hidden = !(data.running || has);
    if (!card.hidden && has) {
      document.getElementById('lm-title').textContent = data.running ? 'Compressing now' : 'Last compression';
      _lmTiles(data);
      _lmDraw(data.history);
    }
    // A finished clip belongs in the table and the charts below right away.
    const finished = has ? data.now.segments : 0;
    if (lmPoll.segments !== undefined && (finished !== lmPoll.segments || data.running !== _lmWasRunning)) {
      loadSegments();
    }
    lmPoll.segments = finished;
    _lmWasRunning = data.running;
  } catch (e) { /* the next tick tries again */ }
  finally { _lmBusy = false; }
}

window.addEventListener('DOMContentLoaded', () => setInterval(lmPoll, 1000));
