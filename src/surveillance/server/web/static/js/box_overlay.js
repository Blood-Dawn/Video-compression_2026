/*
 * Show boxes: draws the boxes SVCS kept beside a clip over the player.
 *
 * The saved video stays clean (see storage/box_track.py). For each player this
 * adds a button under it, shown only when the loaded clip has boxes. Off until
 * the user turns it on; the choice is remembered.
 */
(function () {
  'use strict';

  var PLAYERS = ['library-player', 'live-clips-player', 'home-preview-video',
    'search-preview-video', 'ds-player', 'metrics-video'];
  var KEY = 'svcs.showBoxes';
  var players = [];
  var on = false;
  try { on = localStorage.getItem(KEY) === '1'; } catch (e) { /* storage blocked */ }

  // The clip path inside a player URL, or '' for anything without saved boxes
  // (blob: URLs of unlocked clips, live streams).
  function clipPath(src) {
    try {
      var u = new URL(src, window.location.href);
      if (u.pathname !== '/api/media' && u.pathname !== '/api/library/file') return '';
      return u.searchParams.get('path') || '';
    } catch (e) { return ''; }
  }

  // Header line, then [frame, boxes] each time the boxes change.
  function parseTrack(text) {
    var lines = text.split('\n').filter(Boolean);
    if (lines.length < 2) return null;
    var head = JSON.parse(lines[0]);
    return {
      width: head.width, height: head.height, fps: head.fps,
      changes: lines.slice(1).map(function (l) { return JSON.parse(l); })
    };
  }

  function boxesAt(track, seconds) {
    var frame = Math.floor(seconds * track.fps + 0.001);
    var lo = 0, hi = track.changes.length - 1, found = [];
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      if (track.changes[mid][0] <= frame) { found = track.changes[mid][1]; lo = mid + 1; }
      else hi = mid - 1;
    }
    return found;
  }

  function draw(p) {
    var v = p.video, c = p.canvas;
    var show = on && p.track && v.clientWidth > 0;
    c.hidden = !show;
    if (!show) return;
    var w = v.clientWidth, h = v.clientHeight, ratio = window.devicePixelRatio || 1;
    c.style.left = v.offsetLeft + 'px';
    c.style.top = v.offsetTop + 'px';
    c.style.width = w + 'px';
    c.style.height = h + 'px';
    c.width = Math.round(w * ratio);
    c.height = Math.round(h * ratio);
    var g = c.getContext('2d');
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    // The picture is letterboxed inside the element.
    var scale = Math.min(w / p.track.width, h / p.track.height);
    var dx = (w - p.track.width * scale) / 2, dy = (h - p.track.height * scale) / 2;
    g.lineWidth = 2;
    g.font = '12px sans-serif';
    g.textBaseline = 'bottom';
    boxesAt(p.track, v.currentTime).forEach(function (b) {
      var x = dx + b[0] * scale, y = dy + b[1] * scale;
      g.strokeStyle = '#00ff66';
      g.strokeRect(x, y, b[2] * scale, b[3] * scale);
      if (!b[4]) return;
      var ty = y < 16 ? y + 16 : y;
      g.fillStyle = 'rgba(0,0,0,0.65)';
      g.fillRect(x - 1, ty - 15, g.measureText(b[4]).width + 8, 15);
      g.fillStyle = '#00ff66';
      g.fillText(b[4], x + 3, ty - 2);
    });
  }

  function tick(p) {
    if (p.running) return;
    p.running = true;
    (function step() {
      draw(p);
      if (on && p.track && !p.video.paused && !p.video.ended) window.requestAnimationFrame(step);
      else p.running = false;
    })();
  }

  function refresh(p) {
    p.bar.hidden = !p.track;
    p.button.setAttribute('aria-pressed', String(on));
    p.button.textContent = on ? 'Hide boxes' : 'Show boxes';
    draw(p);
    tick(p);
  }

  async function load(p) {
    var path = clipPath(p.video.currentSrc || p.video.src);
    if (path === p.path && p.track) { refresh(p); return; }
    p.path = path;
    p.track = null;
    refresh(p);
    if (!path) return;
    try {
      var r = await fetch('/api/library/boxes?path=' + encodeURIComponent(path));
      if (r.status !== 200) return;
      var track = parseTrack(await r.text());
      if (p.path !== path) return; // another clip was picked meanwhile
      p.track = track;
      refresh(p);
    } catch (e) {
      console.warn('Could not load boxes', e);
    }
  }

  function toggle() {
    on = !on;
    try { localStorage.setItem(KEY, on ? '1' : '0'); } catch (e) { /* storage blocked */ }
    players.forEach(refresh);
  }

  function attach(video) {
    var wrap = document.createElement('div');
    wrap.className = 'bx-wrap';
    video.parentNode.insertBefore(wrap, video);
    wrap.appendChild(video);
    var canvas = document.createElement('canvas');
    canvas.className = 'bx-canvas';
    canvas.setAttribute('aria-hidden', 'true');
    canvas.hidden = true;
    var bar = document.createElement('div');
    bar.className = 'bx-bar';
    bar.hidden = true;
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn btn-ghost';
    button.addEventListener('click', toggle);
    var hint = document.createElement('span');
    hint.className = 'bx-hint';
    hint.textContent = 'Boxes are drawn while you watch. The saved video stays clean. '
      + 'They do not show in full screen.';
    bar.appendChild(button);
    bar.appendChild(hint);
    wrap.appendChild(canvas);
    wrap.appendChild(bar);

    var p = { video: video, canvas: canvas, bar: bar, button: button, track: null, path: '', running: false };
    players.push(p);
    video.addEventListener('loadedmetadata', function () { load(p); });
    video.addEventListener('emptied', function () { p.path = ''; p.track = null; refresh(p); });
    ['play', 'seeked', 'timeupdate'].forEach(function (name) {
      video.addEventListener(name, function () { draw(p); tick(p); });
    });
    if (window.ResizeObserver) new ResizeObserver(function () { draw(p); }).observe(video);
  }

  PLAYERS.forEach(function (id) {
    var video = document.getElementById(id);
    if (video) attach(video);
  });
})();
