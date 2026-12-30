/*
 * src/surveillance/server/web/static/js/analysis.js
 *
 * Video analysis on the Metrics tab: pick a clip, run the measurements, read
 * the report. Charts share one time axis; clicking one seeks the player.
 * Author: Bloodawn (KheivenD), 2026-12-30 (advanced metrics).
 */
let _anReport = null;
let _anCharts = [];
let _anPoll = null;
let _anPath = '';  // the file the running or shown report is about

const _anEl = (id) => document.getElementById(id);

function _anNum(v, digits) {
  return v === null || v === undefined ? '-' : Number(v).toFixed(digits === undefined ? 1 : digits);
}
function _anRate(bps) {
  if (bps === null || bps === undefined) return '-';
  return bps >= 1e6 ? (bps / 1e6).toFixed(2) + ' Mb/s' : (bps / 1e3).toFixed(0) + ' kb/s';
}
function _anTime(t) {
  const m = Math.floor(t / 60);
  return m + ':' + (t - m * 60).toFixed(1).padStart(4, '0');
}

// The file path behind a segment row: the player URL carries the absolute one.
function _anSegPath(s) {
  if (s.playable_url) {
    try { return new URL(s.playable_url, location.origin).searchParams.get('path') || s.file_path; }
    catch (e) { return s.file_path; }
  }
  return s.file_path;
}

function _anFillClips() {
  const select = _anEl('an-clip');
  if (!select) return;
  const keep = select.value;
  const clips = (typeof _segmentData !== 'undefined' ? _segmentData : [])
    .filter((s) => s.playable_url);
  select.innerHTML = '<option value="">Pick a recorded clip</option>' + clips.map((s) =>
    `<option value="${escHtml(_anSegPath(s))}">${escHtml(formatTimestamp(s.timestamp) + '  ' + _segDisplayName(s))}</option>`
  ).join('');
  select.value = keep;
}

function metricsView(which) {
  const on = which === 'analysis';
  _anEl('tab-metrics').classList.toggle('an-on', on);
  _anEl('an-view').hidden = !on;
  _anEl('an-tab-overview').setAttribute('aria-pressed', String(!on));
  _anEl('an-tab-analysis').setAttribute('aria-pressed', String(on));
  if (on) { _anFillClips(); _anResize(); }
}

function anPickClip() {
  const v = _anEl('an-clip').value;
  if (v) _anEl('an-path').value = v;
}

// The "Full analysis" button in the clip details panel.
function anAnalyzeSelected() {
  const video = _anEl('metrics-video');
  const src = video && video.getAttribute('src');
  if (!src) return;
  const path = new URL(src, location.origin).searchParams.get('path');
  if (!path) return;
  xMetricsClose();
  metricsView('analysis');
  _anEl('an-path').value = path;
  anStart();
}

function _anStatus(text, fraction) {
  _anEl('an-status').textContent = text;
  const bar = _anEl('an-bar');
  bar.hidden = fraction === null || fraction === undefined;
  bar.firstElementChild.style.width = Math.round((fraction || 0) * 100) + '%';
}

async function anStart() {
  const path = _anEl('an-path').value.trim();
  if (!path) { _anStatus('Choose a video first.'); return; }
  clearTimeout(_anPoll);
  _anPath = path;
  _anEl('an-run').disabled = true;
  _anStatus('Starting', 0);
  try {
    const res = await fetch('/api/analysis/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path, compare: _anEl('an-compare').checked,
                             source: _anEl('an-source').value.trim() }),
    });
    const job = await res.json();
    if (!res.ok) throw new Error(job.error || 'The analysis could not start.');
    await _anFollow(job.id);
  } catch (e) {
    _anStatus(e.message);
    _anEl('an-run').disabled = false;
  }
}

async function _anFollow(id) {
  try {
    const res = await fetch('/api/analysis/' + encodeURIComponent(id));
    const job = await res.json();
    if (!res.ok || job.state === 'error') throw new Error(job.error || 'The analysis failed.');
    if (job.state === 'done' && job.report) {
      _anStatus('');
      _anEl('an-run').disabled = false;
      _anRender(job.report);
      return;
    }
    const part = job.stage === 'Measure the picture' ? job.progress : 0;
    _anStatus(job.stage + (part ? ' ' + Math.round(part * 100) + '%' : ''), part);
    _anPoll = setTimeout(() => _anFollow(id), 700);
  } catch (e) {
    _anStatus(e.message);
    _anEl('an-run').disabled = false;
  }
}

function _anRows(pairs) {
  return pairs.filter((p) => p[1] !== null && p[1] !== undefined && p[1] !== '')
    .map(([k, v]) => `<tr><th scope="row">${escHtml(k)}</th><td>${escHtml(String(v))}</td></tr>`).join('');
}

function _anStatRows(entries) {
  const head = '<tr><th></th><th>Lowest</th><th>5th %</th><th>Average</th><th>95th %</th><th>Highest</th></tr>';
  return head + entries.filter((e) => e[1]).map(([name, s, digits]) =>
    `<tr><th scope="row">${escHtml(name)}</th>` + ['min', 'p5', 'mean', 'p95', 'max']
      .map((k) => `<td>${_anNum(s[k], digits)}</td>`).join('') + '</tr>').join('');
}

function _anSizeWords(before, after) {
  if (after >= before) return `Larger than the original (${fmtBytes(after)} from ${fmtBytes(before)})`;
  return `Smaller than the original by ${_anNum(before / after, 1)}x`;
}

function _anTiles(r) {
  const s = r.stream;
  const q = r.quality;
  const tiles = [
    ['Picture', `${s.width} x ${s.height}`, `${_anNum(s.fps, 2)} fps, ${s.bit_depth}-bit ${s.pix_fmt || ''}`],
    ['Average bitrate', _anRate(r.bitrate.mean), `Peak second ${_anRate(r.bitrate.peak)}`],
    ['Bits per pixel', _anNum(r.bits_per_pixel, 3), `${(s.codec || '').toUpperCase()} ${s.profile || ''}`],
    ['SI / TI', `${_anNum(r.si)} / ${_anNum(r.ti)}`, 'Detail and motion of the scene'],
  ];
  if (q) {
    const main = q.vmaf ? ['VMAF', _anNum(q.vmaf.mean)] : ['SSIM', _anNum(q.ssim.mean, 4)];
    tiles.push([main[0] + ' vs original', main[1],
      _anSizeWords(q.source.size_bytes, s.size_bytes)]);
  }
  _anEl('an-tiles').innerHTML = tiles.map(([k, v, d]) =>
    `<div class="x-tile"><div class="x-k">${escHtml(k)}</div><div class="x-v">${escHtml(v)}</div><div class="x-d">${escHtml(d)}</div></div>`).join('');
}

function _anTables(r) {
  const s = r.stream;
  _anEl('an-stream').innerHTML = _anRows([
    ['File', s.file_name], ['Size', fmtBytes(s.size_bytes)], ['Container', s.container],
    ['Length', s.duration_s ? _anTime(s.duration_s) : null], ['Frames', r.frames_analyzed],
    ['Codec', [s.codec, s.profile, s.level > 0 ? 'level ' + s.level : ''].filter(Boolean).join(', ')],
    ['Color', [s.color_space, s.color_primaries, s.color_transfer, s.color_range].filter(Boolean).join(', ') || 'not tagged'],
    ['Declared frame rate', s.nominal_fps], ['Scan', s.field_order], ['Encoder', s.encoder_tag],
    ['Comment', s.comment], ['Created', s.created],
    ['Audio', s.audio.map((a) => `${a.codec}, ${a.channels} ch, ${a.sample_rate} Hz`).join('; ') || 'none'],
  ]);
  const g = r.gop;
  _anEl('an-gop').innerHTML = _anRows([
    ['Keyframes', g.keyframes],
    ['Seconds between keyframes', g.interval_s ? `${_anNum(g.interval_s.mean, 2)} average, ${_anNum(g.interval_s.max, 2)} longest` : 'one keyframe only'],
    ['GOP length (frames)', g.length ? `${_anNum(g.length.mean, 0)} average, ${_anNum(g.length.max, 0)} longest` : null],
    ...Object.entries(g.types).map(([k, v]) =>
      [k + ' frames', `${v.count}, ${fmtBytes(v.mean_bytes)} each, ${v.share_pct}% of the bits`]),
  ]);
  const q = r.quality;
  _anEl('an-stats').innerHTML = _anStatRows([
    ...(q ? [['VMAF', q.vmaf, 1], ['PSNR (dB)', q.psnr, 2], ['SSIM', q.ssim, 4]] : []),
    ['Spatial information', r.picture.si, 1], ['Temporal information', r.picture.ti, 1],
    ['Brightness (0 to 255)', r.picture.luma, 1], ['Contrast', r.picture.contrast, 1],
    ['Sharpness', r.picture.sharpness, 0],
  ]);
  let note = 'Quality against the original was not measured: no original is linked to this file.';
  if (q) {
    note = `Compared with ${q.source.file_name} (${fmtBytes(q.source.size_bytes)}). Weakest ${q.worst.metric.toUpperCase()} ${_anNum(q.worst.value, q.worst.metric === 'ssim' ? 4 : 1)} at ${_anTime(q.worst.t)}.`;
    if (q.vmaf) note += ` VMAF harmonic mean ${_anNum(q.vmaf.harmonic_mean)}.`;
    note += ' Boxes drawn on the video, or a background that a mode replaced on purpose, lower these scores.';
  } else if (r.quality_skipped) {
    note = 'Quality against the original was not measured. ' + r.quality_skipped;
  } else if (!_anEl('an-compare').checked) {
    note = 'Quality against the original was not measured because comparison was off.';
  }
  _anEl('an-quality-note').textContent = note;
}

function _anTrace(r) {
  const rec = r.record;
  const found = rec ? Object.entries(rec.detection_times || {}) : [];
  _anEl('an-record').innerHTML = rec ? _anRows([
    ['Recorded (UTC)', formatTimestamp(rec.timestamp)], ['Camera', rec.camera_id], ['Mode', rec.mode],
    ['Codec asked for', rec.codec_requested], ['Encoder used', rec.codec], ['CRF / CQ', rec.crf],
    ['Motion regions', rec.roi_count], ['Most vehicles at once', rec.vehicle_count], ['Most people at once', rec.person_count],
    ['First seen', found.map(([k, t]) => `${k} at ${_anTime(t)}`).join(', ')],
  ]) : '<tr><td>SVCS has no record of this file.</td></tr>';
  const ev = r.events;
  const jump = (t, text) => `<button type="button" class="x-link" data-on-click="anSeek" data-args-click='[${Number(t)}]'>${escHtml(text)}</button>`;
  const marks = [
    ...ev.scene_cuts.map((t) => [t, 'Scene cut']),
    ...ev.black.map(([a, b]) => [a, `Black for ${_anNum(b - a)} s`]),
    ...ev.frozen.map(([a, b]) => [a, `Still for ${_anNum(b - a)} s`]),
    ...found.map(([k, t]) => [t, `First ${k}`]),
  ].sort((a, b) => a[0] - b[0]);
  _anEl('an-events').innerHTML = marks.length ? marks.slice(0, 200).map(([t, what]) =>
    `<tr><td>${jump(t, _anTime(t))}</td><td>${escHtml(what)}</td></tr>`).join('')
    : '<tr><td>No scene cuts, black or still stretches.</td></tr>';
  _anEl('an-trace').innerHTML = '<tr><th>Step</th><th>How</th><th>Seconds</th></tr>' +
    r.trace.stages.map((s) => `<tr><td>${escHtml(s.stage)}</td><td>${escHtml(s.how)}</td><td>${_anNum(s.seconds, 2)}</td></tr>`).join('');
  _anEl('an-ffmpeg').textContent = 'FFmpeg ' + r.trace.ffmpeg;
}

const _AN_CHARTS = [
  ['bitrate', 'Bitrate, second by second', 'Mb/s', '#4ecdc4'],
  ['frame_kb', 'Size of each frame (peaks are keyframes)', 'KB', '#7aa2f7'],
  ['vmaf', 'VMAF against the original', 'VMAF', '#7bd88f'],
  ['psnr', 'PSNR against the original', 'dB', '#7bd88f'],
  ['ssim', 'SSIM against the original', 'SSIM', '#7bd88f'],
  ['si', 'Spatial information (detail)', 'SI', '#ffb84d'],
  ['ti', 'Temporal information (motion)', 'TI', '#f7768e'],
  ['luma', 'Brightness', 'luma', '#c0a8ff'],
  ['sharpness', 'Sharpness', 'variance', '#c0a8ff'],
];

function _anDrawCharts() {
  const host = _anEl('an-charts');
  _anCharts.forEach((c) => c.destroy());
  _anCharts = [];
  host.innerHTML = '';
  if (!_anReport || typeof uPlot === 'undefined' || !host.offsetWidth) return;
  const series = _anReport.series;
  const light = document.documentElement.getAttribute('data-theme') === 'light';
  const axis = light ? 'rgba(71,90,115,0.9)' : 'rgba(200,200,210,0.6)';
  // Every card goes in before any chart is sized: a lone card would fill the row.
  const drawn = _AN_CHARTS.map(([key, title, unit, color]) => {
    let x = series.t;
    let y = series[key];
    if (key === 'bitrate') {
      y = _anReport.bitrate.per_second.map((v) => v / 1e6);
      x = y.map((_, i) => i);
    }
    if (!y || !y.length) return null;
    const card = document.createElement('div');
    card.className = 'x-card';
    card.innerHTML = `<h3 class="x-h3">${escHtml(title)}</h3><div class="an-chart" role="img" aria-label="${escHtml(title)} over time. The numbers are in the table above and in the CSV export."></div>`;
    host.appendChild(card);
    return { el: card.lastElementChild, x, y, unit, color };
  }).filter(Boolean);
  drawn.forEach(({ el, x, y, unit, color }) => {
    const chart = new uPlot({
      width: el.offsetWidth, height: 130,
      cursor: { sync: { key: 'svcs-analysis' }, y: false },
      scales: { x: { time: false } },
      axes: [
        { stroke: axis, font: '10px monospace', size: 26, space: 60, values: (u, v) => v.map(_anTime) },
        { stroke: axis, font: '10px monospace', size: 48 },
      ],
      series: [{ label: 'Time', value: (u, v) => (v === null || v === undefined ? '-' : _anTime(v)) },
               { label: unit, stroke: color, width: 1.2, points: { show: y.length < 2 } }],
    }, [x, y], el);
    chart.over.addEventListener('click', () => {
      if (chart.cursor.left >= 0) anSeek(chart.posToVal(chart.cursor.left, 'x'));
    });
    _anCharts.push(chart);
  });
}

function anSeek(t) {
  const v = _anEl('an-player');
  if (!v.getAttribute('src')) return;
  v.pause();
  v.currentTime = Math.max(0, t);
  v.scrollIntoView({ block: 'nearest' });
}

function _anResize() {
  if (!_anReport) return;
  if (!_anCharts.length) { _anDrawCharts(); return; }
  _anCharts.forEach((c) => {
    const w = c.root.parentElement.offsetWidth;
    if (w) c.setSize({ width: w, height: 130 });
  });
}

function _anRender(report) {
  _anReport = report;
  _anEl('an-result').hidden = false;
  _anTiles(report);
  _anEl('an-findings').innerHTML = report.findings.length
    ? report.findings.map((f) => `<li class="${escHtml(f.level)}">${escHtml(f.text)}</li>`).join('')
    : '<li class="ok">Nothing unusual in this file.</li>';
  const player = _anEl('an-player');
  player.src = '/api/media?path=' + encodeURIComponent(_anPath);
  _anTables(report);
  _anTrace(report);
  const base = '/api/analysis/' + encodeURIComponent(report.id) + '/export.';
  _anEl('an-csv').href = base + 'csv';
  _anEl('an-json').href = base + 'json';
  _anDrawCharts();
}

window.addEventListener('resize', _anResize);
