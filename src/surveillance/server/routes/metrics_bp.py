"""
Host metrics for the dashboard strip: CPU/RAM/battery, GPU and network.
Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - blueprints).
"""

import socket

from flask import Blueprint, jsonify, request

from surveillance.server.services import live_metrics
from surveillance.server.state import _power_lock, _power_state
from surveillance.server.services.cpu_sampler import _PSUTIL_OK
metrics_bp = Blueprint("metrics", __name__)


@metrics_bp.route("/api/system_metrics")
def api_system_metrics():
    """Return live CPU/RAM/battery stats plus per-mode CPU averages."""
    with _power_lock:
        snap = dict(_power_state)
        snap["mode_avgs"] = {k: dict(v) for k, v in _power_state["mode_avgs"].items()}

    if not _PSUTIL_OK:
        return jsonify({"available": False})

    # The background sampler keeps _power_state fresh every ~2 s, so no
    # blocking cpu_percent() call is needed here.

    # Battery runtime: only the figure the operating system reports. There is no
    # fallback guess; without an OS estimate the dashboard shows none.
    estimated_hrs = None
    if snap["battery_pct"] is not None and not snap["battery_plugged"]:
        if snap["battery_mins_left"] is not None:
            estimated_hrs = round(snap["battery_mins_left"] / 60, 2)

    snap["available"] = True
    snap["estimated_hrs"] = estimated_hrs
    # TODO: storage rate (MB/hr) needs a decision on which segment rows count
    # as "this session". The key stays in the payload for metrics.js.
    snap["storage_mb_hr"] = None
    return jsonify(snap)


@metrics_bp.route("/api/live_metrics")
def api_live_metrics():
    """Numbers and history for the run that is going on, or the last one."""
    return jsonify(live_metrics.report())


@metrics_bp.route("/api/gpu_info")
def api_gpu_info():
    """Return GPU detection results for the SR enhancement device selector."""
    try:
        from surveillance.engine.enhancement.enhancer import detect_gpu  # type: ignore
        info = detect_gpu()
    except Exception:  # noqa: BLE001 - torch/CUDA probing can raise anything
        info = {
            "available": False,
            "backend": "cpu",
            "device_name": "CPU only",
            "cuda_available": False,
            "mps_available": False,
            "will_work": False,
            "note": "GPU detection failed",
            "mobile_note": "",
        }
    info = _with_model_gpu(info)
    # "Check GPU" asks for proof: a real model run on the card, timed.
    if request.args.get("test") and info.get("model_gpu"):
        from surveillance.engine import gpu_test
        info["test"] = gpu_test.self_test()
    return jsonify(info)


def _with_model_gpu(info: dict) -> dict:
    """Add whether the ONNX models (search, detection, SR) run on the GPU.

    That does not depend on PyTorch, so the installed app can say yes here
    while the PyTorch check above finds nothing.
    """
    try:
        from surveillance.engine.onnx_runtime import gpu_provider
        provider = gpu_provider()
    except Exception:  # noqa: BLE001 - a status line must never fail the request
        provider = None
    if not provider:
        return info
    name = "DirectML" if provider == "DmlExecutionProvider" else "CUDA"
    note = f"Search, detection and Real-ESRGAN General run on the graphics card ({name})."
    if info.get("available"):
        note = f"{note} {info['note']}"
    else:
        note = f"{note} The PyTorch models need CUDA or Apple Silicon."
    from surveillance.engine import gpu_use
    return {**info, "model_gpu": name, "gpu_name": gpu_use.card_name(), "note": note}


@metrics_bp.route("/api/network_info")
def api_network_info():
    """Return the server's LAN IP so teammates can connect."""
    lan_ip = "127.0.0.1"
    try:
        # A UDP connect sends nothing; it only picks the default-route
        # interface, whose address is the LAN IP.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            lan_ip = s.getsockname()[0]
    except OSError:
        pass
    try:
        port = int(request.environ.get("SERVER_PORT") or 5000)
    except (TypeError, ValueError):
        port = 5000
    return jsonify({
        "lan_ip": lan_ip,
        "port": port,
        "url": f"http://{lan_ip}:{port}",
        "localhost_url": f"http://localhost:{port}",
    })
