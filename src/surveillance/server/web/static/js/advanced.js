/* Advanced view: a one-line value on each settings group and a plain summary above Start,
 * so you can see what a run will do without opening every group. */
(function () {
  "use strict";
  function $(id) { return document.getElementById(id); }
  function on(id) { var el = $(id); return !!(el && el.checked); }
  function choice(id) {
    var el = $(id);
    var opt = el && el.options && el.options[el.selectedIndex];
    return opt ? opt.textContent.split(/ [(·-]/)[0].trim() : "";
  }
  function mode() {
    var card = document.querySelector("#tab-home .preset-card.selected .preset-name");
    return card ? card.textContent.trim() : "";
  }
  function quality() {
    if (on("targetvmaf-toggle")) return "VMAF " + $("targetvmaf-input").value;
    var crf = $("crf-input") && $("crf-input").value;
    return crf ? "CRF " + crf : "quality set by mode";
  }
  function codec() {
    var el = $("codec-select");
    return !el || el.value === "auto" ? "auto codec" : el.value;
  }

  var GROUPS = [
    ["codec-select", function () { return codec() + ", " + quality(); }],
    ["enhance-model", function () { return on("enhance-toggle") ? choice("enhance-model") : "Off"; }],
    ["encrypt-password", function () { return on("encrypt-toggle") ? "On" : "Off"; }],
    ["bg-method", function () {
      return on("object-filter-toggle") ? "Smart filter on, size " + $("detector-size").value : "Motion only";
    }],
  ];
  var NEEDS = [
    ["enhance-extra", "enhance-toggle", "Turn on Sharpen detections above to see its settings."],
    ["encrypt-extra", "encrypt-toggle", "Turn on Encrypt output above to see its settings."],
  ];

  function refresh() {
    GROUPS.forEach(function (g) {
      var field = $(g[0]);
      var details = field && field.closest("#advanced-panel .config-section > details");
      if (!details) return;
      var summary = details.querySelector("summary");
      var value = summary.querySelector(".adv-value");
      if (!value) {
        value = document.createElement("span");
        value.className = "adv-value";
        summary.appendChild(value);
      }
      var text = g[1]();
      if (value.textContent !== text) value.textContent = text;
    });
    NEEDS.forEach(function (n) {
      var box = $(n[0]);
      if (!box) return;
      var note = $(n[0] + "-need");
      if (!note) {
        note = document.createElement("p");
        note.id = n[0] + "-need";
        note.className = "adv-need";
        note.textContent = n[2];
        box.parentNode.insertBefore(note, box);
      }
      note.hidden = on(n[1]);
      box.hidden = !on(n[1]);
    });
    var line = $("run-summary");
    if (line) {
      var parts = [mode(), codec(), quality()];
      if (on("enhance-toggle")) parts.push("sharpening on");
      if (on("overlay-toggle")) parts.push("boxes burned in");
      if (on("encrypt-toggle")) parts.push("encrypted");
      var summaryText = parts.filter(Boolean).join(" · ");
      if (line.textContent !== summaryText) line.textContent = summaryText;
    }
  }

  // While a run is going, say so next to the button that started it (both views).
  function watchRun() {
    var stop = $("btn-stop"), line = $("run-live"), msg = $("status-message");
    if (!stop || !line || !msg) return;
    function show() {
      line.hidden = stop.disabled;
      var text = "Compressing. " + msg.textContent.trim();
      if (!stop.disabled && line.textContent !== text) line.textContent = text;
    }
    var seen = new MutationObserver(show);
    seen.observe(stop, { attributes: true, attributeFilter: ["disabled"] });
    seen.observe(msg, { childList: true, characterData: true, subtree: true });
    show();
  }

  // Presets and profiles set fields from code without firing events, so look again shortly after.
  function later() { setTimeout(refresh, 0); setTimeout(refresh, 600); }
  function init() {
    ["input", "change", "click"].forEach(function (type) { document.addEventListener(type, later); });
    later();
    setTimeout(refresh, 2000);
    watchRun();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
