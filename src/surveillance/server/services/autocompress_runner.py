"""
Auto-compress background daemon (R3.1b).

An opt-in service that watches a folder and compresses any video that lands in
it (the live-surveillance "save -> compress" use case), plus a one-shot batch
pass over a folder of existing clips. It is the live-save engine for the
AUTO-COMPRESS tab and NEVER starts on app launch - the user toggles it on.

It deliberately REUSES the hardened watch-folder engine in
``surveillance.engine.watchfolder`` for the hard parts (candidate discovery, partial-write
stability, the ``.ingested`` / ``.processing`` sentinels and crash-resume,
the export-layout profiles, camera-id derivation, preset resolution). It does
NOT reimplement file watching. On top of that it adds the auto-compress
behaviour the watch-folder CLI does not have:

  * skip anything already compressed (``compressed_index.is_compressed``) or
    that is itself a compressed output (``compressed_index.classify``), so it
    never recompresses a clip twice and never recompresses its own outputs;
  * write outputs into ``<output_dir>/compressed/`` (kept out of the watched
    source set) and record the source -> output mapping in the index so the
    Library "Compressed" view can find them;
  * verify each output is a valid container (ffprobe) before trusting it;
  * an OPT-IN ``delete_original_after_compress`` flag (default OFF) that deletes
    the source ONLY AFTER a verified, recorded output exists - never before,
    never if the output is missing/zero-bytes, never anything outside the
    watched source folder, and never anything inside ``compressed/``.

Threading mirrors ``pipeline_runner``: a single daemon thread plus a stop
event, both rebindable module globals.

Author: Bloodawn (KheivenD), 2026-06-06 (R3.1b - auto-compress service).
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

from surveillance.server.logging_setup import log

from surveillance.engine import watchfolder as wf
from surveillance.storage import box_track, compressed_index as cidx
from surveillance.media.ffmpeg import ffprobe_path, LOCAL_INPUT_PROTOCOLS

from surveillance.engine.pipeline.pipeline import run_pipeline
from surveillance.engine import gpu_use


# The default mode auto-compress uses when no preset is chosen (owner decision:
# mode0 = record every frame, the safest default for surveillance footage).
DEFAULT_MODE = "mode0"
# One output per source file: a large segment window means a normal clip lands
# as a single compressed file rather than being split.
_SEGMENT_SECONDS = 3600
# Keep the whole clip - do not drop a warm-up window from a saved recording.
_WARMUP_FRAMES = 0
# How many recent compressions to surface in the status panel.
_RECENT_CAP = 25

# Rebindable handles (mirror pipeline_runner)
_ac_thread: threading.Thread | None = None
_ac_stop: threading.Event | None = None

# Monotonic pass id: the newest scan_once pass owns the shared batch-progress
# fields in _ac_status (guarded by _ac_lock).
_batch_token = 0

# Live status, guarded by its own lock so /status never blocks the scan loop.
_ac_lock = threading.Lock()
_start_lock = threading.Lock()

# Files some pass is compressing right now. The daemon and Scan Now can run
# scan_once at the same time and both list the same clip before either writes
# its .ingested sentinel, so each pass claims a file before encoding it.
_in_flight: set[str] = set()
_in_flight_lock = threading.Lock()


# Files whose encode raised, as (resolved path, mtime_ns). A clip that cannot be
# encoded (corrupt, unsupported codec) fails the same way every poll, so it is
# skipped until it changes or the daemon restarts, instead of re-running and
# re-notifying every few seconds.
_failed: set[tuple[str, int]] = set()


def _failed_key(path: Path) -> tuple[str, int]:
    try:
        return str(path.resolve()), path.stat().st_mtime_ns
    except OSError:
        return str(path), 0


def _remember_failure(src, comp_dir, camera_id, before, stop_event) -> None:
    """After a real encode failure (not a stop): drop partial outputs, skip the file."""
    if stop_event is not None and stop_event.is_set():
        return
    for partial in _new_outputs(comp_dir, camera_id, before):
        try:
            partial.unlink()
        except OSError:
            pass
    _failed.add(_failed_key(src))


def _claim(path: Path) -> bool:
    key = str(path.resolve())
    with _in_flight_lock:
        if key in _in_flight:
            return False
        _in_flight.add(key)
        return True


def _release(path: Path) -> None:
    with _in_flight_lock:
        _in_flight.discard(str(path.resolve()))
_ac_status = {
    "running": False,
    "folder": "",
    "output_dir": "",
    "mode": DEFAULT_MODE,
    "preset": None,
    "profile": None,
    "delete_original": False,
    "queue": 0,
    "recent": [],          # list of {source, output, when, preset, mode}
    "last_error": None,
    "scans": 0,
    "compressed_total": 0,
    # Batch progress for the current scan pass (R4 Phase 1 - "file N of M").
    # NN/g: waits >= 10s need determinate progress; a batch pass is exactly
    # that, so the UI shows "file <batch_done+1> of <batch_total>: <name>".
    "batch_total": 0,
    "batch_done": 0,
    "current_file": "",
}


def _is_within(child: Path, parent: Path, parent_resolved: bool = False) -> bool:
    """True if ``child`` is the same as or nested under ``parent`` (resolved).

    Pass ``parent_resolved=True`` when ``parent`` is already resolved, which
    saves one filesystem round trip per call in a scan loop.
    """
    try:
        child.resolve().relative_to(parent if parent_resolved else parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def _verify_output(path: Path) -> bool:
    """True only if ``path`` is a non-empty file with a decodable video stream.

    Used as the safety gate before recording an output (and before any optional
    delete of the original). A best-effort ffprobe failure means "not verified".
    """
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
    except OSError:
        return False
    try:
        proc = subprocess.run(
            [ffprobe_path(), *LOCAL_INPUT_PROTOCOLS, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30,
        )
        return proc.returncode == 0 and "video" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


def _camera_outputs(comp_dir: Path, camera_id: str) -> set:
    """Resolved files in ``comp_dir`` whose name starts with ``camera_id``.

    Globbing on the prefix keeps the before/after snapshot proportional to this
    camera's outputs instead of the whole (unbounded, 24/7) compressed folder.
    camera_id comes from watchfolder._build_camera_id, which strips everything
    but [A-Za-z0-9_-], so it carries no glob metacharacters.
    """
    return {p.resolve() for p in comp_dir.glob(f"{camera_id}*") if p.is_file()}


def _record_recent(entry: dict) -> None:
    with _ac_lock:
        _ac_status["recent"].insert(0, entry)
        del _ac_status["recent"][_RECENT_CAP:]
        _ac_status["compressed_total"] += 1


def _encode_kwargs_for(video_path: Path, mode: str, preset: str | None) -> dict:
    """Resolve the run_pipeline encode kwargs for one file.

    An explicit preset wins (resolved via the watch-folder helper, which returns
    mode/crf/background_crf/codec/object_filter). Otherwise we pass the chosen
    default mode and let the pipeline pick that mode's default codec.
    """
    if preset:
        kwargs, chosen = wf._resolve_encode_config(video_path, auto_preset=False, preset=preset)
        if chosen:
            return kwargs
    return {"mode": mode or DEFAULT_MODE}


def _security_cam_alert(record: dict) -> None:
    """Clips from a paired phone raise an alert that says what was seen."""
    try:
        from surveillance.server.routes.files_bp import _upload_dir
        from surveillance.server.services import security_alerts
        security_alerts.maybe_alert(record, _upload_dir())
    except Exception as exc:  # noqa: BLE001 - an alert problem must not fail a compress
        log.debug("Security cam alert skipped: %s", exc)


def _note_error(message: str, errors, shared: bool = True) -> None:
    """Record a failure for the status display and this pass's own error list.

    last_error is a shared display field that a concurrent pass can also
    write, so a pass builds its job-history entry from its own ``errors``
    list, never from a before/after diff of last_error.
    """
    if shared:
        with _ac_lock:
            _ac_status["last_error"] = message
    if errors is not None:
        errors.append(message)


def _new_outputs(comp_dir, camera_id: str, before) -> list:
    """Files this run wrote for this source.

    SEC-012: only NEW files whose name carries THIS source's camera_id count,
    so a concurrent or leftover file in compressed/ can never be
    mis-attributed as this source's output. The glob is case-insensitive on
    Windows, so startswith stays the real test.
    """
    after = _camera_outputs(comp_dir, camera_id)
    return [
        p for p in (after - before)
        if p.suffix.lower() in wf.SUPPORTED_EXTENSIONS and p.name.startswith(camera_id)
    ]


def _size_or_zero(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _discard_if_not_smaller(src: Path, src_bytes: int, new_files) -> bool:
    """Delete this run's outputs when they are not smaller than the source.

    True means the outputs were discarded and the caller should stop.
    """
    try:
        out_total = sum(p.stat().st_size for p in new_files if p.exists())
    except OSError:
        out_total = 0
    if not (src_bytes > 0 and out_total >= src_bytes):
        return False
    log.warning("Auto-compress output for %s is not smaller than the source "
                "(%d >= %d bytes); keeping the original and discarding the "
                "output.", src.name, out_total, src_bytes)
    for p in new_files:
        box_track.remove(p)
        try:
            p.unlink()
        except OSError as exc:
            log.warning("Could not remove oversized output %s: %s", p.name, exc)
    return True


def _append_integrity_entry(comp_dir, output: Path) -> None:
    """Best effort: a manifest failure must never fail a finished compress."""
    try:
        from surveillance.storage.integrity import append_manifest
        if append_manifest(comp_dir, output) is None:
            log.warning("Integrity manifest entry could not be written for %s", output.name)
    except Exception as exc:  # noqa: BLE001
        log.warning("Integrity manifest skipped for %s: %s", output.name, exc)


def _process_one(
    src: Path,
    output_dir: str,
    mode: str,
    preset: str | None,
    delete_original: bool,
    watch_root: Path,
    stop_event: threading.Event | None = None,
    errors: list[str] | None = None,
) -> dict | None:
    """Compress one already-stable source file. Returns the recorded entry or None.

    Skips (returns None) if the file is already compressed or is itself a
    compressed output. On a successful, ffprobe-verified output it records the
    source -> output mapping and, only then and only if opted in, safely deletes
    the original.
    """
    src = src.resolve()
    comp_dir = cidx.compressed_subdir(output_dir)

    # Never recompress our own outputs or a clip we already did.
    if _is_within(src, comp_dir) or cidx.classify(src, root=watch_root) == "compressed":
        return None
    if cidx.is_compressed(src):
        return None

    encode_kwargs = _encode_kwargs_for(src, mode, preset)
    camera_id = wf._build_camera_id(src, "auto")

    # Source size before anything happens (the original may be deleted later),
    # so the batch job-history entry can report real space savings.
    src_bytes = _size_or_zero(src)

    # Snapshot the output folder so we can identify exactly what this run wrote.
    before = _camera_outputs(comp_dir, camera_id)

    wf._mark_processing(src)
    try:
        run_pipeline(
            input_source=str(src),
            camera_id=camera_id,
            output_dir=str(comp_dir),
            segment_seconds=_SEGMENT_SECONDS,
            bg_method="MOG2",
            warmup_frames=_WARMUP_FRAMES,
            stop_event=stop_event,
            overlays=_overlays,
            **encode_kwargs,
        )
    except Exception as exc:  # noqa: BLE001
        log.error("Auto-compress failed for %s: %s", src.name, exc)
        _note_error(f"{src.name}: {exc}", errors, shared=True)
        _remember_failure(src, comp_dir, camera_id, before, stop_event)
        return None

    # SEC-011: if the run was interrupted (daemon stop / shutdown), the output
    # may be a partial-but-still-decodable clip. NEVER record it or delete the
    # original on an interrupted run - leave the .processing marker so a later
    # scan re-encodes the full clip. This is the footage-loss guard.
    if stop_event is not None and stop_event.is_set():
        log.info("Auto-compress interrupted mid-encode for %s; not recording or "
                 "deleting (will retry).", src.name)
        return None

    # Identify the produced output. SEC-012: only count NEW files this run wrote
    # whose name carries THIS source's camera_id, so a concurrent/leftover file
    # in compressed/ can never be mis-attributed as this source's output (and
    # then gate its deletion).
    # The glob is case-insensitive on Windows, so startswith stays the real test.
    new_files = _new_outputs(comp_dir, camera_id, before)

    # This file has now been attempted; mark it ingested so it is not retried in
    # a loop regardless of whether it produced output (e.g. an ROI mode on a
    # motionless clip can legitimately produce nothing).
    wf._mark_ingested(src, comp_dir)
    wf._clear_processing(src)

    if not new_files:
        log.info("Auto-compress produced no output for %s (nothing to compress).", src.name)
        return None

    output = max(new_files, key=lambda p: p.stat().st_mtime if p.exists() else 0)
    if not _verify_output(output):
        log.warning("Auto-compress output failed verification: %s", output.name)
        _note_error(f"unverified output for {src.name}", errors, shared=True)
        return None

    # Never keep a "compressed" copy that is not smaller than its source. Mode 0
    # skips the encoder's bitrate cap (its Archive preset favours quality), so a
    # low-bitrate source can be re-encoded LARGER. Recording that would waste
    # disk and, with delete_original on, would swap the original for a bigger
    # file. Drop this run's own outputs and leave the source untouched. The
    # file stays marked ingested, so it is not retried in a loop.
    if _discard_if_not_smaller(src, src_bytes, new_files):
        return None

    entry = cidx.record(src, output, preset=preset, mode=encode_kwargs.get("mode", mode),
                        outputs=new_files)
    log.info("Auto-compressed %s -> %s", src.name, output.name)

    # R5 TASK 5.8: tamper-evident manifest. Recorded only AFTER ffprobe
    # verification so the manifest never vouches for a broken file. Best-effort:
    # a hash/write failure must never fail a compress that already succeeded.
    # Author: Bloodawn (KheivenD), 2026-08-16 (R5 TASK 5.8).
    _append_integrity_entry(comp_dir, output)

    if delete_original:
        _safe_delete_original(src, output, comp_dir, watch_root)

    out_bytes = _size_or_zero(output)
    record = {
        "source": str(src), "output": str(output.resolve()),
        "when": entry.get("when"), "preset": preset,
        "mode": encode_kwargs.get("mode", mode),
        "src_bytes": src_bytes, "out_bytes": out_bytes,
    }
    _record_recent(record)
    _security_cam_alert(record)
    return record


# The one-file compress step, shared with the Frigate import.
compress_file = _process_one


def _safe_delete_original(src: Path, output: Path, comp_dir: Path, watch_root: Path) -> bool:
    """Delete the source ONLY when every safety condition holds. Returns success.

    Guards (all must pass): a verified, non-empty output exists; the source is
    under the watched folder; the source is NOT inside ``compressed/``. This is
    the last line before an irreversible delete - it re-checks the output on disk
    rather than trusting the caller.
    """
    try:
        if not output.is_file() or output.stat().st_size == 0:
            return False
        if _is_within(src, comp_dir):
            return False
        if not _is_within(src, watch_root):
            return False
        src.unlink()
        # Tidy the sentinels the now-deleted original left behind.
        for suffix in (wf.INGESTED_SUFFIX, wf.PROCESSING_SUFFIX):
            try:
                src.with_suffix(src.suffix + suffix).unlink()
            except OSError:
                pass
        log.info("Deleted original after verified compress: %s", src.name)
        return True
    except OSError as exc:
        log.warning("Could not delete original %s: %s", src.name, exc)
        return False


def _scan_settings(profile, settle_seconds, stable_checks):
    """(recursive, settle_seconds, stable_checks) for a scan pass.

    A named watch-folder profile supplies the layout and stability tuning;
    explicit settle_seconds or stable_checks arguments win over the profile.
    """
    prof = wf.WATCHFOLDER_PROFILES.get(profile) if profile else None
    recursive = prof.recursive if prof else False
    if settle_seconds is None:
        settle_seconds = prof.settle_seconds if prof else 1.0
    if stable_checks is None:
        stable_checks = prof.stable_checks if prof else 2
    return recursive, settle_seconds, stable_checks


def _find_candidates(watch_root: Path, recursive: bool, comp_resolved: Path) -> list:
    """Supported video files under watch_root that still need compressing.

    Skips anything already ingested, anything inside the compressed folder,
    and anything that is itself a compressed output.
    """
    walker = watch_root.rglob("*") if recursive else watch_root.iterdir()
    candidates = []
    for f in walker:
        try:
            if not (f.is_file() and f.suffix.lower() in wf.SUPPORTED_EXTENSIONS):
                continue
        except OSError:
            continue
        if wf._already_ingested(f, comp_resolved):
            continue
        if _is_within(f, comp_resolved, parent_resolved=True) or cidx.classify(f, root=watch_root) == "compressed":
            continue
        if cidx.is_compressed(f):
            continue
        candidates.append(f)
    return candidates


def scan_once(
    folder: str,
    output_dir: str,
    mode: str = DEFAULT_MODE,
    preset: str | None = None,
    profile: str | None = None,
    delete_original: bool = False,
    settle_seconds: float | None = None,
    stable_checks: int | None = None,
    stop_event: threading.Event | None = None,
) -> list[dict]:
    """Scan ``folder`` once and compress every new, stable, uncompressed clip.

    Returns the list of entries compressed in this pass. Reuses the watch-folder
    engine for discovery + stability; layout (recursive scan, stability tuning)
    comes from the named ``profile`` when given.
    """
    watch_root = Path(folder).resolve()
    if not watch_root.is_dir():
        return []

    recursive, settle_seconds, stable_checks = _scan_settings(profile, settle_seconds, stable_checks)

    comp_dir = cidx.compressed_subdir(output_dir)
    comp_resolved = comp_dir.resolve()
    candidates = _find_candidates(watch_root, recursive, comp_resolved)

    # The most recent pass OWNS the shared batch display. The daemon loop and
    # POST /api/autocompress/scan_now (a Flask request thread) can both run
    # scan_once concurrently; without ownership their increments interleave and
    # whichever finishes first zeroes the other's live "file N of M" display.
    # Per-pass counters stay local; only the owner publishes them.
    global _batch_token
    with _ac_lock:
        _ac_status["scans"] += 1
        _batch_token += 1
        my_token = _batch_token
        _ac_status["queue"] = len(candidates)
        _ac_status["batch_total"] = len(candidates)
        _ac_status["batch_done"] = 0
        _ac_status["current_file"] = ""

    def _publish(**fields):
        with _ac_lock:
            if _batch_token == my_token:
                _ac_status.update(fields)

    pass_started = time.time()
    gpu_use.start()
    attempted = 0
    batch_done = 0
    errors: list[str] = []
    done: list[dict] = []
    try:
        for f in candidates:
            if stop_event is not None and stop_event.is_set():
                break
            # Size cap: when the compressed folder is full and the policy says
            # "stop", do not start another file. Notify once per full period.
            if _cap_blocks(output_dir):
                break
            if not wf._is_fully_written(f, settle_seconds, stable_checks):
                log.info("Auto-compress skipping (still writing): %s", f.name)
                batch_done += 1
                _publish(batch_done=batch_done)
                continue
            # Another pass may own this file, or may have finished it since
            # this pass listed its candidates.
            if not _claim(f):
                batch_done += 1
                _publish(batch_done=batch_done)
                continue
            try:
                if wf._already_ingested(f) or _failed_key(f) in _failed:
                    batch_done += 1
                    _publish(batch_done=batch_done)
                    continue
                _publish(current_file=f.name)
                attempted += 1
                entry = _process_one(f, output_dir, mode, preset, delete_original,
                                     watch_root, stop_event=stop_event, errors=errors)
            finally:
                _release(f)
            if entry:
                done.append(entry)
            batch_done += 1
            _publish(batch_done=batch_done,
                     queue=max(0, len(candidates) - batch_done))
    except Exception as exc:  # noqa: BLE001 - re-raised after cleanup
        # An unexpected escape (e.g. OSError from a sentinel touch on a
        # yanked drive) must not strand the "Compressing file N of M" display
        # or drop the pass from the history; record it, then propagate.
        errors.append(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        # Reset the display (owner only) and persist the pass even on error.
        _publish(queue=0, batch_total=0, batch_done=0, current_file="")
        interrupted = stop_event is not None and stop_event.is_set()
        # One job-history entry per pass that actually attempted work (idle
        # polls of an empty/settled folder do not spam the history).
        if attempted > 0:
            _record_batch_job(watch_root, pass_started, attempted, done,
                              interrupted, errors, mode=mode, preset=preset)
    return done


def _cap_blocks(output_dir) -> bool:
    """True when the size cap is reached and compressing must pause.

    Publishes ``cap_reached`` in the status (the UI shows a banner), and
    records one job-history entry (which also triggers the push and webhook
    notifications) when the cap is first hit. Clears the flag once there is
    room again, so compressing resumes by itself after space is freed or the
    cap is raised.
    """
    try:
        from surveillance.server.services import retention as _retention
        cs = _retention.cap_status(output_dir)
    except Exception:  # noqa: BLE001 - a cap check must never break a scan
        return False
    with _ac_lock:
        was = bool(_ac_status.get("cap_reached"))
        _ac_status["cap_reached"] = bool(cs["stop"])
        _ac_status["cap_used_bytes"] = cs["used_bytes"]
        _ac_status["cap_bytes"] = cs["cap_bytes"]
    if cs["stop"] and not was:
        def _sz(n):
            return "%.1f GB" % (n / 1e9) if n >= 1e9 else "%.0f MB" % (n / 1e6)
        msg = ("Storage cap reached (%s of %s). Auto-compress is paused "
               "until space is freed or the cap is raised."
               % (_sz(cs["used_bytes"]), _sz(cs["cap_bytes"])))
        log.warning("Auto-compress: %s", msg)
        try:
            from surveillance.server.services import job_history
            job_history.record_job("cap", label=msg, status="stopped",
                                   bytes_in=cs["used_bytes"], bytes_out=0)
        except Exception:  # noqa: BLE001
            pass
    return bool(cs["stop"])


def _record_batch_job(watch_root, pass_started, attempted, done,
                      interrupted, errors, mode=None, preset=None) -> None:
    """Persist one batch pass to the job history. Best effort, never raises.

    ``errors`` is this pass's own collection (never a diff of the shared
    last_error field), so repeated identical failures across passes and
    concurrent passes are both attributed correctly. A pass where every
    attempted file failed is recorded as status="error", not "completed".
    """
    try:
        from surveillance.server.services import job_history
        failed = attempted - len(done)
        if interrupted:
            status = "stopped"
        elif errors and not done:
            status = "error"
        else:
            status = "completed"
        job_history.record_job(
            "autocompress",
            label=str(watch_root),
            started_at=pass_started,
            ended_at=time.time(),
            status=status,
            counts={"files": attempted, "compressed": len(done),
                    "skipped": failed,
                    # Mode and preset let the Recent Jobs list filter
                    # auto-compress passes the same way as manual runs.
                    "mode": mode or DEFAULT_MODE,
                    **({"preset": str(preset)} if preset else {}),
                    **gpu_use.job_counts()},
            bytes_in=sum(int(e.get("src_bytes", 0) or 0) for e in done),
            bytes_out=sum(int(e.get("out_bytes", 0) or 0) for e in done),
            error="; ".join(errors[-3:]) if errors else None,
            outputs=[e.get("output") for e in done if e.get("output")],
        )
    except Exception:  # noqa: BLE001 - history must never break the daemon
        pass


def _run_autocompress_thread(config: dict, stop_event: threading.Event) -> None:
    """Daemon target: scan the watched folder on a poll loop until stopped."""
    folder = config.get("folder", "")
    output_dir = config.get("output_dir", "")
    mode = config.get("mode", DEFAULT_MODE)
    preset = config.get("preset")
    profile = config.get("profile")
    delete_original = bool(config.get("delete_original", False))
    poll_interval = max(2, int(config.get("poll_interval", 10)))

    with _ac_lock:
        _ac_status.update({
            "running": True, "folder": folder, "output_dir": output_dir,
            "mode": mode, "preset": preset, "profile": profile,
            "delete_original": delete_original, "last_error": None,
        })

    log.info("Auto-compress started. Watching %s -> %s/compressed (mode=%s, delete_original=%s)",
             folder, output_dir, mode, delete_original)
    try:
        while not stop_event.is_set():
            try:
                scan_once(folder, output_dir, mode=mode, preset=preset,
                          profile=profile, delete_original=delete_original,
                          stop_event=stop_event)
            except Exception as exc:  # noqa: BLE001 - a bad scan must not kill the daemon
                log.error("Auto-compress scan error: %s", exc, exc_info=True)
                with _ac_lock:
                    _ac_status["last_error"] = str(exc)
            # R4 Phase 3: after each pass, enforce the retention policy so the
            # 24/7 compressed footage stays bounded on disk. Best effort - a
            # retention error never stops the daemon (purge_once never raises).
            _enforce_retention(output_dir)
            _cap_blocks(output_dir)  # refresh the cap flag and notify on first hit
            # Sleep in short slices so a stop is honoured promptly.
            for _ in range(poll_interval * 2):
                if stop_event.is_set():
                    break
                time.sleep(0.5)
    finally:
        with _ac_lock:
            _ac_status["running"] = False
            _ac_status["queue"] = 0
        log.info("Auto-compress stopped.")


def _enforce_retention(output_dir: str) -> None:
    """Run one retention purge over the compressed output (best effort)."""
    try:
        from surveillance.server.services import retention as _retention
        _retention.purge_once(output_dir)
    except Exception:  # noqa: BLE001 - retention must never stop the daemon
        pass


def is_running() -> bool:
    return bool(_ac_thread and _ac_thread.is_alive())


#: Boxes, mode name and time burned into auto-compressed clips (Home toggle).
_overlays = False


def is_watching(path: Path) -> bool:
    """True when the running daemon will pick up the video at ``path``."""
    if not is_running():
        return False
    with _ac_lock:
        folder, profile = _ac_status["folder"], _ac_status["profile"]
    if not folder:
        return False
    recursive = _scan_settings(profile, None, None)[0]
    watched, parent = Path(folder).resolve(), Path(path).resolve().parent
    return _is_within(parent, watched, parent_resolved=True) if recursive else parent == watched


def start_autocompress(config: dict) -> bool:
    """Start the daemon with ``config``. Returns False if already running.

    Persists the auto-compress config (folder/mode/on-intent/delete flag) via
    gui_state_persist so it survives a restart - but the daemon is only ever
    started here, on an explicit user toggle, never on app launch.
    """
    global _ac_thread, _ac_stop, _overlays
    with _start_lock:
        # Check and claim together: the Auto compress tab and Security cam can
        # both start the daemon, and a lost handle could never be stopped.
        if is_running():
            return False
        _overlays = bool(config.get("overlays", False))

        _persist_config(config, enabled=True)

        _ac_stop = threading.Event()
        _ac_thread = threading.Thread(
            target=_run_autocompress_thread, args=(config, _ac_stop),
            name="autocompress", daemon=True,
        )
        _ac_thread.start()
    return True


def stop_autocompress() -> bool:
    """Signal the daemon to stop. Returns False if it was not running."""
    global _ac_thread, _ac_stop
    if not is_running():
        return False
    if _ac_stop is not None:
        _ac_stop.set()
    _persist_config(get_status(), enabled=False)
    return True


def get_status() -> dict:
    """Return a snapshot of the current auto-compress status.

    Includes ``saved`` - the persisted config (folder / mode / preset / profile /
    delete-original / enabled intent) - so the UI can restore the form on load
    without a separate endpoint, even when the daemon is not running.
    """
    with _ac_lock:
        snap = dict(_ac_status)
        snap["recent"] = list(_ac_status["recent"])
        snap["running"] = is_running()
    try:
        from surveillance.server.services.gui_state_persist import get_autocompress_config
        snap["saved"] = get_autocompress_config()
    except Exception:  # noqa: BLE001
        snap["saved"] = {}
    return snap


def _persist_config(config: dict, enabled: bool) -> None:
    """Best-effort persist of the auto-compress config (never raises)."""
    try:
        from surveillance.server.services.gui_state_persist import set_autocompress_config
        set_autocompress_config({
            "folder": config.get("folder", ""),
            "output_dir": config.get("output_dir", ""),
            "mode": config.get("mode", DEFAULT_MODE),
            "preset": config.get("preset"),
            "profile": config.get("profile"),
            "delete_original": bool(config.get("delete_original", False)),
            "enabled": bool(enabled),
        })
    except Exception:  # noqa: BLE001 - persistence is best effort
        pass
