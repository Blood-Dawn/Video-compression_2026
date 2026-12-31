/*
 * The Dev tab: the terminal output and log files, shown only once switched on.
 *
 * Reads /api/dev/output by byte offset once a second while the tab is open.
 *
 * Author: Bloodawn (KheivenD), 2026-12-30.
 */
"use strict";

(function () {
  const KEY = "svcs.dev.on";
  const MAX_LINES = 2000;
  let source = "terminal";
  let after = null;
  let timer = null;
  let visible = false;
  let paused = false;
  let lines = [];
  let generation = 0; // a reply for an earlier source is dropped

  const $ = (id) => document.getElementById(id);

  function isOn() {
    try { return localStorage.getItem(KEY) === "1"; } catch (e) { return false; }
  }

  function save(on) {
    try { localStorage.setItem(KEY, on ? "1" : "0"); } catch (e) { /* not saved */ }
  }

  function draw() {
    const box = $("dev-output");
    const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    box.textContent = lines.length ? lines.join("\n") : "Nothing has been written yet.";
    if (atEnd) box.scrollTop = box.scrollHeight;
  }

  async function poll() {
    const mine = generation;
    let data = null;
    try {
      const res = await fetch("/api/dev/output?source=" + source +
        (after === null ? "" : "&after=" + after));
      if (res.ok) data = await res.json();
    } catch (e) { /* server restarting; try again */ }
    if (mine !== generation) return;
    if (data) {
      $("dev-state").textContent = "";
      $("dev-path-terminal").textContent = data.paths.terminal;
      $("dev-path-detailed").textContent = data.paths.detailed;
      after = data.next;
      if (isOn()) {
        const fresh = data.text ? data.text.replace(/\n$/, "").split("\n") : [];
        if (data.reset || fresh.length) {
          lines = (data.reset ? fresh : lines.concat(fresh)).slice(-MAX_LINES);
          draw();
        }
      }
    } else {
      $("dev-state").textContent = "Could not read the log. Trying again.";
    }
    if (visible && isOn() && !paused) timer = setTimeout(poll, 1000);
  }

  function restart() {
    clearTimeout(timer);
    generation += 1;
    poll();
  }

  function reload() {
    after = null;
    lines = [];
    $("dev-output").textContent = "";
    restart();
  }

  function apply() {
    const on = isOn();
    $("dev-switch").checked = on;
    $("dev-viewer").hidden = !on;
    reload(); // also fills in the log file paths while switched off
  }

  window.devOnTabShow = function () {
    if (visible) return;
    visible = true;
    paused = false;
    $("dev-pause").textContent = "Pause";
    $("dev-pause").setAttribute("aria-pressed", "false");
    apply();
  };

  window.devOnTabHide = function () {
    visible = false;
    generation += 1;
    clearTimeout(timer);
  };

  window.devToggle = function (on) {
    save(on);
    paused = false;
    apply();
  };

  window.devSource = function (name) {
    source = name;
    for (const key of ["terminal", "detailed"]) {
      $("dev-src-" + key).setAttribute("aria-pressed", String(key === name));
    }
    reload();
  };

  window.devPause = function (btn) {
    paused = !paused;
    btn.textContent = paused ? "Resume" : "Pause";
    btn.setAttribute("aria-pressed", String(paused));
    if (paused) { clearTimeout(timer); generation += 1; } else restart();
  };

  window.devCopy = async function (id, btn) {
    const label = btn.textContent;
    try {
      await navigator.clipboard.writeText($(id).textContent);
      btn.textContent = "Copied";
    } catch (e) {
      btn.textContent = "Copy failed";
    }
    setTimeout(() => { btn.textContent = label; }, 1500);
  };

  window.devOpenFolder = async function () {
    let ok = false;
    try { ok = (await fetch("/api/dev/open_logs", { method: "POST" })).ok; } catch (e) { /* shown below */ }
    $("dev-state").textContent = ok ? "" : "Could not open the folder. Use the paths above.";
  };
})();
