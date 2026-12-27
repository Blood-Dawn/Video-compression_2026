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
    modelNotes();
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

  // What each model is for, and whether this install has it.
  var SR_USE = {
    bicubic: "Built in, no AI. It only smooths the enlarged picture.",
    espcn: "Fastest AI model. For long or live footage.",
    fsrcnn: "Fast. A good default for most cameras.",
    edsr: "Sharper and much slower. For short clips you need to read closely.",
    lapsrn: "Medium speed. For 2x or 4x enlargement.",
    realesrgan_onnx: "For small or noisy objects, such as distant cars. Moderate speed.",
    realesrgan: "Highest quality and slow. For short clips.",
    realesrnet: "High quality with a smoother look, and slow. For short clips."
  };
  var SIZE_USE = {
    320: "For close, clear scenes and live cameras.",
    416: "A little more reach than 320, still quick.",
    512: "For medium distances.",
    640: "For parking lots and other distant people and cars.",
    960: "For recorded footage with very small targets. Slow.",
    1280: "For recorded footage only. Very slow."
  };
  var models = null;
  function find(list, key, value) {
    return (list || []).filter(function (m) { return String(m[key]) === value; })[0];
  }
  function note(id, text) {
    var el = $(id);
    if (el && el.textContent !== text) el.textContent = text;
  }
  function modelNotes() {
    var sr = $("enhance-model"), size = $("detector-size");
    if (sr) {
      var m = models && find(models.enhancement, "key", sr.value);
      var state = sr.value === "bicubic" ? "" : !m ? "" :
        m.present ? "Installed. " : "Not installed, so Bicubic is used. ";
      note("enhance-model-note", state + (SR_USE[sr.value] || ""));
    }
    if (size) {
      var d = models && find(models.detector_sizes, "size", size.value);
      var has = !d ? "" : d.installed ? "Installed. " : "Not installed, so 320 is used. ";
      note("detector-size-note", has + (SIZE_USE[size.value] || ""));
    }
  }
  function loadModels() {
    fetch("/api/setup/dependencies").then(function (r) { return r.json(); })
      .then(function (d) { models = d.models; modelNotes(); })
      .catch(function () { /* the note then says what the model is for, without a status */ });
  }

  // The data-folder list is only worth showing when it has something in it.
  function watchLocalVideos() {
    var box = $("library-on-machine"), list = $("video-list");
    if (!box || !list) return;
    function show() { box.hidden = !list.querySelector("[title]"); }
    new MutationObserver(show).observe(list, { childList: true });
    if (typeof window.scanVideos === "function") window.scanVideos();
  }

  function explainSwitch() {
    var box = $("adv-explain");
    if (!box) return;
    try { box.checked = localStorage.getItem("svcs.explain") === "1"; } catch (e) { /* stays off */ }
    function apply() { document.body.classList.toggle("svcs-explain", box.checked); }
    box.addEventListener("change", function () {
      apply();
      try { localStorage.setItem("svcs.explain", box.checked ? "1" : "0"); } catch (e) { /* not saved */ }
    });
    apply();
  }

  // Presets and profiles set fields from code without firing events, so look again shortly after.
  function later() { setTimeout(refresh, 0); setTimeout(refresh, 600); }
  function init() {
    ["input", "change", "click"].forEach(function (type) { document.addEventListener(type, later); });
    later();
    setTimeout(refresh, 2000);
    watchRun();
    explainSwitch();
    watchLocalVideos();
    loadModels();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
