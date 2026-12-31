/*
 * src/surveillance/server/web/static/js/plates.js
 *
 * SVCS dashboard - plates module. A classic script: its functions stay global so
 * the other modules and the data-on-* dispatcher can call them.
 * Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - JS split).
 */
function _platePathFromUrl(url) {
  if (!url) return '';
  if (url.startsWith('/api/media?path=')) {
    return decodeURIComponent(url.slice('/api/media?path='.length));
  }
  return url;
}

function readPlatesFromCurrentPreview(which) {
  // Map the calling tab to its <video> element so we can grab the loaded src.
  const videoIds = { home: 'home-preview-video', search: 'search-preview-video', metrics: 'metrics-video' };
  const v = document.getElementById(videoIds[which] || 'home-preview-video');
  if (!v || !v.src) {
    pushNotif('PLATE READER', 'Load a clip first.', 'warning', null, 4000);
    return;
  }
  // The src attribute keeps the relative "/api/media?path=..." form; the src
  // property reads back as an absolute http://host/... URL that
  // _platePathFromUrl would pass through untouched.
  const path = _platePathFromUrl(v.getAttribute('src') || v.src);
  if (!path) {
    pushNotif('PLATE READER', 'Could not resolve clip path.', 'error', null, 4000);
    return;
  }
  runPlateReader(path);
}

async function runPlateReader(file_path, options) {
  const opts = options || {};
  _showPlateModal();
  _setPlateStatus('Running AI super-resolution + plate OCR…');
  _renderPlateResults({ candidate_plates: [], best_read: null, frames_examined: 0, frames_total: 0, warnings: [] }, true);

  try {
    const res = await fetch('/api/enhance/plates', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        file_path: file_path,
        sample_every_n_frames: opts.sample_every_n_frames || 5,
        max_frames:            opts.max_frames || 60,
        min_consensus_votes:   opts.min_consensus_votes || 1,
        min_ocr_confidence:    opts.min_ocr_confidence || 0.4,
        device:                opts.device || null,
        ocr_backend:           opts.ocr_backend || 'auto',
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      _setPlateStatus('Error: ' + (data.error || ('HTTP ' + res.status)));
      return;
    }
    _renderPlateResults(data, false);
    if (data.best_read) {
      pushNotif('PLATE READ', 'Best read: ' + data.best_read, 'success', null, 6000);
    } else {
      pushNotif('PLATE READER', 'No high-confidence reads. See the results panel for details.', 'warning', null, 6000);
    }
  } catch (e) {
    _setPlateStatus('Request failed: ' + e.message);
  }
}

function _showPlateModal() {
  const m = document.getElementById('plate-modal');
  if (m) m.style.display = 'flex';
}
function closePlateModal() {
  const m = document.getElementById('plate-modal');
  if (m) m.style.display = 'none';
}
function _setPlateStatus(msg) {
  const el = document.getElementById('plate-status');
  if (el) el.textContent = msg || '';
}

function _verdictColor(v) {
  if (v === 'high')   return 'var(--green)';
  if (v === 'medium') return 'var(--teal)';
  if (v === 'low')    return 'var(--yellow)';
  return 'var(--text-dim)';  // uncertain
}

function _renderPlateResults(data, busy) {
  const body = document.getElementById('plate-modal-body');
  if (!body) return;
  const list = (data && data.candidate_plates) || [];

  const parts = [];
  parts.push('<div style="font-family:var(--mono);font-size:0.75rem;color:var(--text-dim);margin-bottom:0.4rem;">' +
             'OCR backend: <strong style="color:var(--teal);">' + escHtml(data.backend || 'unknown') + '</strong>' +
             '  ·  SR: <strong style="color:var(--teal);">' + escHtml(data.sr_backend || 'unknown') + '</strong>' +
             '  ·  frames: ' + (Number(data.frames_examined) || 0) + (data.frames_total ? (' / ' + (Number(data.frames_total) || 0)) : '') +
             '</div>');

  if (busy) {
    parts.push('<div class="empty-state" style="padding:1rem 0;">analysing…</div>');
  } else if (!list.length) {
    parts.push('<div class="empty-state" style="padding:1rem 0;">No plate candidates above the confidence threshold.</div>');
  } else {
    parts.push('<table class="demo-history-table" style="width:100%;font-family:var(--mono);font-size:0.75rem;">' +
            '<thead><tr><th style="text-align:left;">Plate</th><th>Verdict</th><th>Confidence</th><th>Votes</th><th>Frames</th></tr></thead><tbody>');
    list.forEach(p => {
      const vc = _verdictColor(p.verdict);
      const framesShort = (p.frames || []).slice(0, 6).map(Number).join(', ') + (p.frames && p.frames.length > 6 ? ' …' : '');
      // Every server value is escaped: OCR text comes from whatever is
      // painted in the frame, and warnings carry file paths.
      parts.push('<tr>' +
              '<td style="font-weight:bold;letter-spacing:1px;color:var(--text);">' + escHtml(p.text) + '</td>' +
              '<td><span style="color:' + vc + ';font-weight:bold;">' + escHtml(String(p.verdict || '').toUpperCase()) + '</span></td>' +
              '<td>' + (typeof p.confidence === 'number' ? p.confidence.toFixed(2) : ' - ') + '</td>' +
              '<td>' + (Number(p.votes) || 0) + '</td>' +
              '<td style="color:var(--text-dim);">' + escHtml(framesShort) + '</td>' +
              '</tr>');
    });
    parts.push('</tbody></table>');
  }

  if (data.warnings && data.warnings.length) {
    parts.push('<div style="margin-top:0.5rem;padding:0.4rem 0.6rem;background:var(--yellow-dim);border-left:2px solid var(--yellow);font-family:var(--mono);font-size:0.75rem;color:var(--text-dim);">' +
               data.warnings.map(w => '⚠ ' + escHtml(w)).join('<br>') + '</div>');
  }

  // Super-resolution can hallucinate plate characters, so say how far to trust a read.
  parts.push('<div style="margin-top:0.5rem;font-family:var(--mono);font-size:0.75rem;color:var(--text-dim);font-style:italic;">' +
          'Verdict cap: HIGH ≥ 3 frames + OCR ≥ 0.60 · MEDIUM ≥ 2 frames + OCR ≥ 0.50 · ' +
          'low/uncertain reads should be operator-verified, not actioned.' +
          '</div>');

  body.innerHTML = parts.join('');

  if (!busy) _setPlateStatus('Done. ' + list.length + ' candidate plate' + (list.length === 1 ? '' : 's') + '.');
}

// Plate reader model choice (Tools tab).
function _plateModelApply(data, saved) {
  const select = document.getElementById('plate-model');
  const status = document.getElementById('plate-model-status');
  if (!select || !data) return;
  select.value = data.model;
  select.options[1].disabled = !data.trained_installed;
  if (status) {
    if (!data.trained_installed) status.textContent = 'The Brazilian model is not installed.';
    else status.textContent = saved ? 'Saved. The next plate read uses it.' : '';
  }
}

async function plateModelRefresh() {
  try {
    const res = await fetch('/api/enhance/plates/model');
    if (res.ok) _plateModelApply(await res.json(), false);
  } catch (e) { /* keep what is on screen */ }
}

async function plateModelSave(model) {
  const status = document.getElementById('plate-model-status');
  try {
    const res = await fetch('/api/enhance/plates/model', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model: model }),
    });
    const data = await res.json();
    if (res.ok) { _plateModelApply(data, true); return; }
    if (status) status.textContent = data.error || ('HTTP ' + res.status);
  } catch (e) {
    if (status) status.textContent = 'Not saved: ' + e.message;
  }
  await plateModelRefresh();
}
