"""
Turns per-frame records into the numbers, chart series and plain sentences the
Metrics page shows. Pure functions: no files, no processes.
Author: Bloodawn (KheivenD), 2026-12-30 (advanced metrics).
"""

# A chart is a few hundred pixels wide; more points than this cannot be seen.
MAX_POINTS = 900


def percentile(values: list, pct: float) -> float:
    ordered = sorted(values)
    pos = (len(ordered) - 1) * pct / 100.0
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def stats(values: list, digits: int = 2) -> "dict | None":
    values = [v for v in values if v is not None]
    if not values:
        return None
    return {k: round(v, digits) for k, v in (
        ("min", min(values)), ("p5", percentile(values, 5)),
        ("mean", sum(values) / len(values)), ("median", percentile(values, 50)),
        ("p95", percentile(values, 95)), ("max", max(values)))}


def harmonic_mean(values: list) -> float:
    """Netflix's offset harmonic mean: a few bad frames pull it down."""
    return len(values) / sum(1.0 / (v + 1.0) for v in values) - 1.0


def per_second(frames: list, fps: float) -> list:
    """Bits per second for each whole second. A short last second is scaled up."""
    if not frames:
        return []
    frame_s = 1.0 / fps if fps else 0.04
    end = frames[-1]["t"] + frame_s
    totals = [0] * max(1, int(end - 1e-6) + 1)
    for f in frames:
        totals[min(int(f["t"]), len(totals) - 1)] += f["bytes"] * 8
    last = end - (len(totals) - 1)
    if len(totals) > 1 and last < 0.5:
        tail = totals.pop()
        totals[-1] += tail
        last += 1.0
    spans = [1.0] * (len(totals) - 1) + [max(last, frame_s)]
    return [round(bits / span) for bits, span in zip(totals, spans)]


def bitrate(frames: list, fps: float) -> dict:
    series = per_second(frames, fps)
    duration = (frames[-1]["t"] + (1.0 / fps if fps else 0.04)) if frames else 0.0
    mean = sum(f["bytes"] for f in frames) * 8 / duration if duration else 0.0
    peak = max(series, default=0)
    return {"mean": round(mean), "peak": peak, "low": min(series, default=0),
            "peak_to_mean": round(peak / mean, 2) if mean else None, "per_second": series}


def gop(frames: list) -> dict:
    """Keyframe spacing and what each frame type costs."""
    keys = [i for i, f in enumerate(frames) if f["key"]]
    lengths = [b - a for a, b in zip(keys, [*keys[1:], len(frames)])]
    gaps = [frames[b]["t"] - frames[a]["t"] for a, b in zip(keys, keys[1:])]
    total = sum(f["bytes"] for f in frames) or 1
    types = {}
    for kind in sorted({f["type"] for f in frames}):
        sizes = [f["bytes"] for f in frames if f["type"] == kind]
        types[kind] = {"count": len(sizes), "mean_bytes": round(sum(sizes) / len(sizes)),
                       "share_pct": round(100 * sum(sizes) / total, 1)}
    return {"keyframes": len(keys), "length": stats(lengths, 1),
            "interval_s": stats(gaps, 2), "types": types}


def downsample(series: dict, limit: int = MAX_POINTS) -> dict:
    """Thin ``{"t": [...], name: [...]}`` for charts, keeping each bucket's worst.

    "Worst" is the highest value for every series except the quality scores,
    where a dip is what matters.
    """
    count = len(series["t"])
    if count <= limit:
        return series
    step = count / limit
    edges = [(int(i * step), max(int(i * step) + 1, int((i + 1) * step))) for i in range(limit)]
    out = {"t": [series["t"][a] for a, _ in edges]}
    for name, values in series.items():
        if name == "t":
            continue
        pick = min if name in ("vmaf", "psnr", "ssim") else max
        out[name] = [pick((v for v in values[a:b] if v is not None), default=None)
                     for a, b in edges]
    return out


def quality_summary(scores: list, times: list) -> dict:
    out = {name: stats([s[name] for s in scores], 4 if name == "ssim" else 2)
           for name in ("vmaf", "psnr", "ssim")}
    key = "vmaf" if out["vmaf"] else "ssim"
    values = [s[key] for s in scores]
    worst = min(range(len(values)), key=values.__getitem__)
    out["worst"] = {"metric": key, "value": round(values[worst], 4), "frame": worst,
                    "t": times[min(worst, len(times) - 1)]}
    if out["vmaf"]:
        out["vmaf"]["harmonic_mean"] = round(harmonic_mean(values), 2)
    out["frames"] = len(scores)
    return out


def _vmaf_words(mean: float) -> str:
    # About 6 VMAF points is one just-noticeable difference (Netflix, 2017).
    if mean >= 94:
        return "Within one just-noticeable step of the original."
    if mean >= 88:
        return "A viewer comparing side by side may see a small difference."
    if mean >= 70:
        return "The loss is visible next to the original."
    return "The picture is clearly worse than the original."


def _quality_finding(quality: "dict | None") -> list:
    if not quality or not quality.get("vmaf"):
        return []
    mean = quality["vmaf"]["mean"]
    return [("ok" if mean >= 88 else "warn", f"VMAF {mean:.1f}. {_vmaf_words(mean)}")]


def _stream_findings(info: dict, rates: dict, groups: dict) -> list:
    out = []
    ratio = rates.get("peak_to_mean")
    if ratio and ratio > 2 and len(rates["per_second"]) > 2:
        out.append(("note", f"The busiest second uses {ratio:.1f} times the average bitrate. "
                            "Apple's streaming guidance keeps the peak under 2 times."))
    spacing = groups.get("interval_s")
    if spacing and spacing["max"] > 10:
        out.append(("note", f"Keyframes are up to {spacing['max']:.0f} seconds apart, "
                            "so jumping to a moment in this file can be slow."))
    nominal, real = info.get("nominal_fps"), info.get("fps")
    if nominal and real and abs(nominal - real) / nominal > 0.02:
        out.append(("note", f"The frame rate varies: {real} fps on average, "
                            f"{nominal} fps declared."))
    return out


def _picture_findings(info: dict, events: dict) -> list:
    out = []
    for key, level, word in (("frozen", "note", "does not change"), ("black", "warn", "is black")):
        total = sum(end - start for start, end in events[key])
        if total:
            out.append((level, f"The picture {word} for {total:.1f} seconds in total."))
    if info.get("color_transfer") in ("smpte2084", "arib-std-b67"):
        out.append(("note", "This is HDR video. Brightness and quality numbers assume "
                            "ordinary (SDR) video."))
    return out


def findings(info: dict, rates: dict, groups: dict, events: dict,
             quality: "dict | None") -> list:
    """[{"level": "ok"|"note"|"warn", "text": str}] worth saying out loud."""
    found = [*_quality_finding(quality), *_stream_findings(info, rates, groups),
             *_picture_findings(info, events)]
    return [{"level": level, "text": text} for level, text in found]
