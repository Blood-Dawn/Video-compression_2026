/*
 * src/surveillance/server/web/static/js/ux.js
 *
 * Interaction patterns layered on the dashboard: command menu and shortcuts,
 * view transitions with browser Back between tabs, skeleton and BlurHash
 * placeholders, the undo toast, swipe to dismiss, prefetch on intent and
 * idempotency keys. Loaded last. Everything here is an enhancement: a browser
 * without a feature keeps the plain behavior.
 *
 * Author: Bloodawn (KheivenD), 2026-12-26.
 */
"use strict";

(function () {
  const reduced = () => window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const tabButtons = () => Array.from(document.querySelectorAll(".tab-nav .tab-btn"));
  const tabButton = (name) => tabButtons().find((b) => b.dataset.tab === name);
  const typingIn = (el) => !!el && (el.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName));

  // Idempotency keys. The same POST sent twice while the first is in flight is
  // sent once; a retry after a dropped connection reuses the key, so the server
  // answers from memory instead of starting a second job.
  const KEYED = ["/api/start", "/api/autocompress/start", "/api/library/delete", "/api/library/trash/restore"];
  const inflight = new Map();
  const retryKeys = new Map();
  const realFetch = window.fetch.bind(window);

  function newKey() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    // Plain http on a LAN address has no randomUUID.
    return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
  }

  window.fetch = function (input, init) {
    const method = String((init && init.method) || "GET").toUpperCase();
    if (method !== "POST" || typeof input !== "string" || !KEYED.includes(input)) return realFetch(input, init);
    const signature = input + "\n" + String((init && init.body) || "");
    let running = inflight.get(signature);
    if (!running) {
      const key = retryKeys.get(signature) || newKey();
      const headers = Object.assign({}, init.headers, { "Idempotency-Key": key });
      running = realFetch(input, Object.assign({}, init, { headers })).then(
        (resp) => { inflight.delete(signature); retryKeys.delete(signature); return resp; },
        (err) => { inflight.delete(signature); retryKeys.set(signature, key); throw err; });
      inflight.set(signature, running);
    }
    return running.then((resp) => resp.clone());
  };

  // Skeleton loaders
  function skeletonCards(box, count) {
    if (!box) return;
    box.setAttribute("aria-busy", "true");
    box.textContent = "";
    for (let i = 0; i < count; i++) {
      const card = document.createElement("div");
      card.className = "x-vcard ux-skel";
      card.setAttribute("aria-hidden", "true");
      card.innerHTML = '<div class="x-thumb ux-bone"></div><div class="x-vbody"><div class="ux-bone ux-line"></div>' +
        '<div class="ux-bone ux-line short"></div></div>';
      box.appendChild(card);
    }
    // Whatever replaces the cards ends the busy state.
    new MutationObserver((_, obs) => {
      if (!box.querySelector(".ux-skel")) { box.removeAttribute("aria-busy"); obs.disconnect(); }
    }).observe(box, { childList: true });
  }

  function skeletonRows(tbody, rows, cols) {
    if (!tbody) return;
    tbody.innerHTML = ('<tr class="ux-skel" aria-hidden="true">' +
      '<td><div class="ux-bone ux-line"></div></td>'.repeat(cols) + "</tr>").repeat(rows);
  }

  // BlurHash placeholders (https://blurha.sh)
  const B83 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz#$%*+,-.:;=?@[]^_{|}~";
  const d83 = (s) => Array.from(s).reduce((v, c) => v * 83 + B83.indexOf(c), 0);
  const toLinear = (v) => { const x = v / 255; return x <= 0.04045 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
  const toSrgb = (v) => {
    const x = Math.max(0, Math.min(1, v));
    return Math.round((x <= 0.0031308 ? x * 12.92 : 1.055 * Math.pow(x, 1 / 2.4) - 0.055) * 255);
  };

  function decodeBlurHash(hash, width, height) {
    if (!hash || hash.length < 6) return null;
    const size = d83(hash[0]);
    const nx = (size % 9) + 1, ny = Math.floor(size / 9) + 1;
    if (hash.length !== 4 + 2 * nx * ny) return null;
    const peak = (d83(hash[1]) + 1) / 166;
    const dc = d83(hash.slice(2, 6));
    const colors = [[toLinear(dc >> 16), toLinear((dc >> 8) & 255), toLinear(dc & 255)]];
    const signSq = (v) => Math.sign(v) * v * v;
    for (let i = 1; i < nx * ny; i++) {
      const v = d83(hash.slice(4 + i * 2, 6 + i * 2));
      colors.push([Math.floor(v / 361), Math.floor(v / 19) % 19, v % 19].map((q) => signSq((q - 9) / 9) * peak));
    }
    const out = new Uint8ClampedArray(width * height * 4);
    for (let y = 0; y < height; y++) {
      for (let x = 0; x < width; x++) {
        let r = 0, g = 0, b = 0;
        for (let j = 0; j < ny; j++) {
          for (let i = 0; i < nx; i++) {
            const basis = Math.cos((Math.PI * x * i) / width) * Math.cos((Math.PI * y * j) / height);
            const c = colors[i + j * nx];
            r += c[0] * basis; g += c[1] * basis; b += c[2] * basis;
          }
        }
        out.set([toSrgb(r), toSrgb(g), toSrgb(b), 255], 4 * (x + y * width));
      }
    }
    return out;
  }

  function blurPlaceholder(box, img, hash) {
    const pixels = decodeBlurHash(hash, 32, 18);
    if (!pixels) return;
    const canvas = document.createElement("canvas");
    canvas.width = 32; canvas.height = 18;
    canvas.className = "ux-blur";
    canvas.setAttribute("aria-hidden", "true");
    canvas.getContext("2d").putImageData(new ImageData(pixels, 32, 18), 0, 0);
    box.appendChild(canvas);
    img.addEventListener("load", () => canvas.remove(), { once: true });
  }

  // Undo toast. Ctrl+Z (Cmd+Z) runs the newest one while it is on screen.
  let undoNewest = null;
  function undoToast(message, undo) {
    if (typeof pushNotif !== "function") return;
    let used = false;
    const run = () => {
      if (used) return;
      used = true;
      if (card) card.remove();
      undo();
    };
    const card = pushNotif("Done", message, "success", [{ label: "Undo (" + modKey + "+Z)", fn: run }], 10000);
    if (card) card.setAttribute("role", "status");
    undoNewest = () => { if (card && card.isConnected) { run(); return true; } return false; };
  }

  // View transitions, and browser Back between tabs
  let fromHistory = false;
  function go(name) {
    const change = () => window.switchTab(name);
    if (document.startViewTransition && !reduced()) document.startViewTransition(change);
    else change();
    if (!fromHistory && (history.state || {}).tab !== name) history.pushState({ tab: name }, "", "#" + name);
  }

  function showFromHistory(name) {
    const btn = tabButton(name);
    if (!btn || btn.classList.contains("active")) return;
    fromHistory = true;
    btn.click();
    fromHistory = false;
  }

  // Swipe to dismiss. Grabbing a sheet that is still sliding picks it up where
  // it is, so the animation never has to finish before the finger takes over.
  function swipeable(sheet, handle, axis, dismiss) {
    let start = null;
    const offset = () => {
      const t = getComputedStyle(sheet).transform;
      if (!t || t === "none") return 0;
      const m = new DOMMatrixReadOnly(t);
      return axis === "x" ? m.m41 : m.m42;
    };
    const move = (px) => { sheet.style.transform = (axis === "x" ? "translateX(" : "translateY(") + px + "px)"; };
    handle.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse" || e.target.closest("button, a, input, select, video")) return;
      const at = offset();
      start = { p: axis === "x" ? e.clientX : e.clientY, at, t: e.timeStamp, d: at };
      sheet.style.transition = "none";
      move(at);
      handle.setPointerCapture(e.pointerId);
    });
    handle.addEventListener("pointermove", (e) => {
      if (!start) return;
      start.d = Math.max(0, start.at + (axis === "x" ? e.clientX : e.clientY) - start.p);
      move(start.d);
    });
    const end = (e) => {
      if (!start) return;
      const size = axis === "x" ? sheet.offsetWidth : sheet.offsetHeight;
      const speed = (start.d - start.at) / Math.max(1, e.timeStamp - start.t);
      const gone = e.type === "pointerup" && (start.d > size / 3 || (speed > 0.5 && start.d > 24));
      start = null;
      sheet.style.transition = "";
      sheet.style.transform = "";
      if (gone) dismiss();
    };
    handle.addEventListener("pointerup", end);
    handle.addEventListener("pointercancel", end);
  }

  // Command menu
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform || "");
  const modKey = isMac ? "⌘" : "Ctrl";
  let dialog = null, input = null, list = null, matches = [], cursor = 0;

  const titleCase = (s) => s.trim().toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
  const click = (id) => () => { const el = document.getElementById(id); if (el) el.click(); };
  const usable = (id) => { const el = document.getElementById(id); return !!el && !el.disabled; };

  function commands() {
    const out = tabButtons().map((b, i) => ({
      label: "Go to " + titleCase(b.textContent), hint: i < 9 ? "Alt " + (i + 1) : "", run: () => b.click(),
    }));
    const onHome = (id) => () => { const h = tabButton("home"); if (h) h.click(); click(id)(); };
    if (usable("btn-start")) out.push({ label: "Start compression", run: onHome("btn-start") });
    if (usable("btn-stop")) out.push({ label: "Stop compression", run: onHome("btn-stop") });
    out.push(
      { label: "Open the Library trash", run: () => {
        const b = tabButton("library"); if (b) b.click();
        const panel = document.getElementById("library-trash");
        if (panel && panel.hidden) window.libToggleTrash();
      } },
      { label: "Show or hide server activity", run: click("global-activity-toggle") },
      { label: "Switch light or dark theme", run: click("theme-toggle") },
      { label: "Show or hide advanced settings", run: click("adv-toggle") },
      { label: "Help", run: () => window.openHelp() },
      { label: "Send feedback", run: () => window.sendFeedback() });
    return out;
  }

  function paint() {
    const words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    matches = commands().filter((c) => words.every((w) => c.label.toLowerCase().includes(w)));
    cursor = Math.max(0, Math.min(cursor, matches.length - 1));
    list.textContent = "";
    matches.forEach((c, i) => {
      const li = document.createElement("li");
      li.id = "cmdk-" + i;
      li.setAttribute("role", "option");
      li.setAttribute("aria-selected", String(i === cursor));
      const label = document.createElement("span");
      label.textContent = c.label;
      li.appendChild(label);
      if (c.hint) { const k = document.createElement("kbd"); k.textContent = c.hint; li.appendChild(k); }
      li.addEventListener("click", () => choose(i));
      list.appendChild(li);
    });
    if (!matches.length) list.innerHTML = '<li class="ux-cmdk-none">No command matches.</li>';
    if (matches.length) input.setAttribute("aria-activedescendant", "cmdk-" + cursor);
    else input.removeAttribute("aria-activedescendant");
    const active = document.getElementById("cmdk-" + cursor);
    if (active) active.scrollIntoView({ block: "nearest" });
  }

  function choose(i) {
    const c = matches[i];
    if (!c) return;
    dialog.close();
    c.run();
  }

  function build() {
    dialog = document.createElement("dialog");
    dialog.id = "cmdk";
    dialog.className = "ux-cmdk";
    dialog.setAttribute("aria-label", "Command menu");
    dialog.innerHTML = '<input type="text" role="combobox" aria-expanded="true" aria-controls="cmdk-list" ' +
      'aria-label="Type a command" placeholder="Type a command" autocomplete="off" spellcheck="false">' +
      '<ul id="cmdk-list" role="listbox" aria-label="Commands"></ul>' +
      '<p class="ux-cmdk-foot"><kbd>↑</kbd><kbd>↓</kbd> move <kbd>Enter</kbd> run <kbd>Esc</kbd> close</p>';
    document.body.appendChild(dialog);
    input = dialog.querySelector("input");
    list = dialog.querySelector("ul");
    input.addEventListener("input", () => { cursor = 0; paint(); });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        cursor = (cursor + (e.key === "ArrowDown" ? 1 : matches.length - 1)) % Math.max(1, matches.length);
        paint();
      } else if (e.key === "Enter") { e.preventDefault(); choose(cursor); }
    });
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
  }

  function openPalette() {
    if (!dialog) build();
    if (dialog.open) { dialog.close(); return; }
    // Not over another dialog: the page behind those is meant to be untouchable.
    if (document.querySelector(".page[inert]")) return;
    input.value = "";
    cursor = 0;
    dialog.showModal();
    paint();
    input.focus();
  }

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openPalette();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "z" && !typingIn(e.target)) {
      if (undoNewest && undoNewest()) e.preventDefault();
      return;
    }
    // AltGr arrives as Ctrl+Alt, so only a lone Alt counts.
    if (e.altKey && !e.ctrlKey && !e.metaKey && /^Digit[1-9]$/.test(e.code)) {
      const btn = tabButtons()[Number(e.code.slice(5)) - 1];
      if (btn) { e.preventDefault(); btn.click(); }
    }
  });

  document.addEventListener("DOMContentLoaded", () => {
    const hint = document.getElementById("cmdk-hint");
    if (hint) hint.textContent = modKey + " K";

    tabButtons().forEach((btn, i) => {
      btn.setAttribute("data-on-click", "SvcsUx.go");
      if (i < 9) {
        btn.title = titleCase(btn.textContent) + " (Alt+" + (i + 1) + ")";
        btn.setAttribute("aria-keyshortcuts", "Alt+" + (i + 1));
      }
    });
    window.addEventListener("popstate", (e) => { if (e.state && e.state.tab) showFromHistory(e.state.tab); });
    const wanted = location.hash.slice(1);
    if (tabButton(wanted)) {
      history.replaceState({ tab: wanted }, "", "#" + wanted);
      // After the other DOMContentLoaded handlers have wired their tabs.
      setTimeout(() => showFromHistory(wanted), 0);
    } else {
      history.replaceState({ tab: "home" }, "");
    }

    // Prefetch on intent: start loading the Library when the pointer or focus
    // reaches its tab, a few hundred ms before the click.
    const lib = tabButton("library");
    if (lib) {
      let started = false;
      const warm = () => {
        if (started || window._svcsLibrary.loaded) return;
        started = true;
        window.loadLibrary();
      };
      lib.addEventListener("pointerenter", warm);
      lib.addEventListener("focus", warm);
    }

    const slide = document.getElementById("metrics-right");
    if (slide) swipeable(slide, slide, "x", () => window.xMetricsClose());
    const drawer = document.getElementById("global-drawer");
    const head = drawer && drawer.querySelector(".global-drawer-head");
    if (head) swipeable(drawer, head, "y", () => window.toggleGlobalStatus());
  });

  window.SvcsUx = { openPalette, go, skeletonCards, skeletonRows, blurPlaceholder, decodeBlurHash, undoToast, swipeable };
})();
