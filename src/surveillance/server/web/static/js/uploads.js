// Uploading videos from this device. Loaded after pipeline.js.

// File upload from remote device
function _fmtUpBytes(n) {
  if (n >= 1073741824) return (n / 1073741824).toFixed(2) + ' GB';
  return (n / 1048576).toFixed(1) + ' MB';
}

function _upCard(cls, name, line, extra) {
  const status = document.getElementById('upload-status');
  if (!status) return;
  status.innerHTML = '<div class="x-up ' + cls + '"><div class="x-up-name">' + escHtml(name) + '</div>' +
    '<div class="x-up-line">' + line + '</div>' + (extra || '') + '</div>';
}

function uploadCancel() {
  if (window._uploadXhr) window._uploadXhr.abort();
}
window.uploadCancel = uploadCancel;

// Upload with real progress (XMLHttpRequest, because fetch cannot report
// upload progress) and a Cancel button.
function _uploadVideoFile(file) {
  return new Promise((resolve) => {
    const status = document.getElementById('upload-status');
    if (!status) { resolve(); return; }
    const total = file.size || 0;
    _upCard('', file.name, 'Starting upload...',
      '<div class="x-bar"><span id="up-fill"></span></div>' +
      '<button class="btn btn-ghost" data-on-click="uploadCancel">Cancel upload</button>');
    const form = new FormData();
    form.append('file', file);
    const xhr = new XMLHttpRequest();
    window._uploadXhr = xhr;
    xhr.open('POST', '/api/upload');
    xhr.upload.onprogress = (e) => {
      const done = e.loaded;
      const t = e.lengthComputable ? e.total : total;
      const pct = t ? Math.min(100, Math.round(done / t * 100)) : 0;
      const fill = document.getElementById('up-fill');
      if (fill) fill.style.width = pct + '%';
      const line = status.querySelector('.x-up-line');
      if (line) line.textContent = 'Uploading ' + pct + '% (' + _fmtUpBytes(done) + ' of ' + _fmtUpBytes(t) + ')';
    };
    xhr.onload = () => {
      window._uploadXhr = null;
      let data = {};
      try { data = JSON.parse(xhr.responseText || '{}'); } catch (e) { /* keep {} */ }
      if (xhr.status < 200 || xhr.status >= 300) {
        _upCard('is-err', file.name, 'Upload failed: ' + escHtml(data.error || ('server said ' + xhr.status)) +
          '. Pick the file again to retry.');
        resolve(); return;
      }
      document.getElementById('input-source').value = data.path;
      _onInputSourceChange(data.path);
      _upCard('is-done', data.filename || file.name, 'Uploaded and ready (' + _fmtUpBytes(total) + ').',
        '<div class="x-row"><button class="btn btn-primary" data-on-click="startPipeline">Compress this video</button>' +
        '<button class="btn btn-ghost" data-on-click="switchTab" data-args-click=\'["library"]\'>Open in Library</button></div>');
      resolve();
    };
    xhr.onerror = () => {
      window._uploadXhr = null;
      _upCard('is-err', file.name, 'Upload failed: the connection dropped. Pick the file again to retry.');
      resolve();
    };
    xhr.onabort = () => {
      window._uploadXhr = null;
      _upCard('', file.name, 'Upload cancelled. Nothing was added.');
      resolve();
    };
    xhr.send(form);
  });
}

async function _uploadVideo(input) {
  if (!input.files.length) return;
  await _uploadVideoFile(input.files[0]);
  input.value = '';  // reset so same file can be re-selected
}

// Drag-and-drop on upload zone
(function _initUploadZoneDnD() {
  document.addEventListener('DOMContentLoaded', () => {
    const zone = document.getElementById('upload-zone');
    if (!zone) return;
    zone.addEventListener('dragover', (e) => {
      e.preventDefault();
      zone.classList.add('drag-over');
    });
    zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
    zone.addEventListener('drop', async (e) => {
      e.preventDefault();
      zone.classList.remove('drag-over');
      const file = e.dataTransfer.files[0];
      if (file) await _uploadVideoFile(file);
    });
  });
})();

// Drop a video anywhere on the page
// The upload box is small, and a file dropped anywhere else would make the
// browser open it and leave the dashboard. So the whole page takes the drop:
// a video is uploaded like one dropped on the box; anything else is ignored
// with a short message instead of navigating away.
(function _initPageDropZone() {
  const VIDEO_EXT = /\.(mp4|avi|mov|mkv|m4v|h264|webm)$/i;
  let depth = 0;
  const hasFiles = (e) => e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], 'Files') !== -1;
  const isVideo = (f) => (f.type && f.type.indexOf('video/') === 0) || VIDEO_EXT.test(f.name || '');
  document.addEventListener('dragenter', (e) => {
    if (!hasFiles(e)) return;
    depth += 1;
    document.body.classList.add('page-drop');
  });
  document.addEventListener('dragleave', (e) => {
    if (!hasFiles(e)) return;
    depth = Math.max(0, depth - 1);
    if (!depth) document.body.classList.remove('page-drop');
  });
  document.addEventListener('dragover', (e) => {
    if (hasFiles(e)) e.preventDefault();
  });
  document.addEventListener('drop', async (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    depth = 0;
    document.body.classList.remove('page-drop');
    const zone = document.getElementById('upload-zone');
    if (zone && zone.contains(e.target)) return;          // the box handles its own drop
    const file = Array.prototype.find.call(e.dataTransfer.files || [], isVideo);
    if (!file) {
      if (typeof pushNotif === 'function') pushNotif('Not a video', 'Drop an MP4, AVI, MOV or MKV file.', 'error', null, 3500);
      return;
    }
    if (typeof switchTab === 'function') switchTab('home');
    await _uploadVideoFile(file);
  });
})();
