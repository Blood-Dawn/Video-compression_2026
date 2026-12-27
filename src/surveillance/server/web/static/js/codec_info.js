/* What each codec is good for, its recommended CRF range, and what will really
 * be sent to the encoder for the mode picked right now.
 *
 * Size and speed notes come from encoding two 1080p parking-lot clips with the
 * FFmpeg that ships in SVCS 4.1.0 on an RTX 5060 Ti (compared at equal VMAF),
 * not from each format's reputation. The Mode 2 and 3 AV1 note was measured on
 * SVCS's own still-background output (equal SSIM: AV1 2.4 to 2.7 times smaller). */
(function () {
  "use strict";

  // good/top are the recommended CRF range on the number the box takes.
  var CODECS = {
    libx264: { name: "H.264 (libx264, processor)", good: 18, top: 28,
      use: "Everyday recording and anything you will share. Plays on every phone, browser and player.",
      size: "A strong all-rounder: at good quality it gave some of the smallest files in our test.",
      speed: "Fast." },
    libx265: { name: "H.265 (libx265, processor)", good: 18, top: 30,
      use: "Archives you will play in VLC or on newer devices. Many browsers cannot play it.",
      size: "No smaller than H.264 at good quality with SVCS's fast settings. Saves some space only at lower quality.",
      speed: "2 to 5 times slower than H.264." },
    libsvtav1: { name: "AV1 (SVT-AV1, processor)", good: 18, top: 38,
      use: "Making the smallest files when some softness is fine. Plays in current browsers, not on older devices.",
      size: "In Modes 2 and 3 it was less than half the size of H.264. On ordinary video (Modes 0 and 1) it only wins at low quality.",
      speed: "About as fast as H.264." },
    "libaom-av1": { name: "AV1 (libaom reference, processor)", good: 18, top: 40,
      use: "One-off archiving when time does not matter.",
      size: "Similar to or slightly smaller than H.264 at good quality.",
      speed: "About 10 times slower than H.264." },
    h264_nvenc: { name: "H.264 on the NVIDIA card", good: 20, top: 32,
      use: "Live cameras and big batches. Plays everywhere and leaves the processor free.",
      size: "Close to processor H.264 at the same quality.",
      speed: "Fastest, with H.265 and AV1 on the card." },
    hevc_nvenc: { name: "H.265 on the NVIDIA card", good: 20, top: 32,
      use: "Fast archiving for VLC or newer devices. Many browsers cannot play it.",
      size: "Close to or a little smaller than H.264 at the same quality.",
      speed: "Fastest." },
    av1_nvenc: { name: "AV1 on the NVIDIA card (RTX 40 or newer)", good: 18, top: 36,
      use: "Fast, small files for current browsers and players.",
      size: "A little smaller than H.264 at the same quality.",
      speed: "Fastest." }
  };
  var AV1 = { libsvtav1: 1, "libaom-av1": 1, av1_nvenc: 1 };
  var MODE_DEFAULT = { mode0: 26, mode1: 18, mode2: 23, mode3: 38 };

  var server = null;   // /api/codecs: what this PC can use, and the auto rule

  function $(id) { return document.getElementById(id); }

  function describe(choice, mode, typed, vmaf, info) {
    var auto = !choice || choice === "auto";
    var rule = (info && info.auto) || { mode0: "libx264", mode1: "libx264", mode2: "libsvtav1", mode3: "libsvtav1" };
    var key = auto ? rule[mode] : choice;
    var missing = !!(info && info.usable && info.usable[key] === false);
    if (missing) key = "libx264";
    var c = CODECS[key] || CODECS.libx264;
    var n = mode.replace("mode", "");
    var lines = [];
    if (auto) {
      lines.push("Auto picks " + c.name + " for Mode " + n + ". It follows a fixed rule (H.264 for Modes 0 and 1, AV1 for Modes 2 and 3) and does not look at your video.");
    } else if (missing) {
      lines.push("This PC cannot use that codec, so " + c.name + " will be used instead.");
    } else {
      lines.push(c.name + ". Works on this PC.");
    }
    lines.push("Good for: " + c.use);
    lines.push("Size: " + c.size + " Speed: " + c.speed);

    var value = typed === "" ? MODE_DEFAULT[mode] : Number(typed);
    var crf = "Recommended CRF: " + c.good + " to " + c.top + " (max " + c.top + "). ";
    var warn = "";
    if (vmaf) {
      crf += "Target quality (VMAF) is on, so SVCS picks the number itself.";
    } else if (!(value >= 1 && value <= 51) || value !== Math.floor(value)) {
      warn = "CRF must be a whole number from 1 to 51.";
    } else {
      crf += (typed === "" ? "Mode " + n + " uses its default, " : "This run uses ") + value +
        (AV1[key] ? ", sent to AV1 as " + (value + 5) + "." : ".");
      if (value > c.top) warn = "Above " + c.top + " this codec gets visibly blurry.";
      else if (value < 18) warn = "Very low numbers are held by the size limit (never a higher bitrate than your source), so 1 and 18 can look alike. A max bitrate cap under Storage and quality replaces that limit.";
    }
    return { lines: lines, crf: crf, warn: warn };
  }

  function render() {
    var box = $("codec-info"), hint = $("crf-hint");
    if (!box || !hint) return;
    var vmaf = $("targetvmaf-toggle");
    var d = describe($("codec-select").value, $("mode-select").value || "mode0",
                     $("crf-input").value.trim(), !!(vmaf && vmaf.checked), server);
    box.textContent = "";
    d.lines.forEach(function (text) {
      var p = document.createElement("p");
      p.textContent = text;
      box.appendChild(p);
    });
    hint.textContent = d.crf;
    var warn = $("crf-warn");
    warn.textContent = d.warn;
    warn.hidden = !d.warn;
    $("crf-input").placeholder = "Mode default: " + MODE_DEFAULT[$("mode-select").value || "mode0"];
  }

  window.svcsDescribeCodec = describe;   // for tests
  if (!$("codec-select")) return;
  ["change", "input", "click"].forEach(function (type) {
    document.addEventListener(type, function () { setTimeout(render, 0); });
  });
  render();
  fetch("/api/codecs").then(function (r) { return r.ok ? r.json() : null; })
    .then(function (info) { if (info) { server = info; render(); } })
    .catch(function () { /* the built-in rule above still applies */ });
})();
