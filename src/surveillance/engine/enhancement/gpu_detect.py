"""Which compute device this machine offers.

One reason to change: hardware detection.
"""

import os


def detect_gpu() -> dict:
    """
    Probe the system for GPU acceleration support.

    Returns a dict with keys:
        available      bool  (True if any GPU backend can be used)
        backend        str   ("cuda", "mps", or "cpu")
        device_name    str   (human-readable GPU name, or "CPU only")
        cuda_available bool
        mps_available  bool
        cuda_version   str | None
        vram_mb        int | None   (CUDA VRAM in MB; None if unknown)
        torch_version  str | None
        will_work      bool  (True if SR will run faster than CPU)
        note           str   (human-readable summary)
        mobile_note    str   (warning about mobile / integrated GPU)
    """
    result: dict = {
        "available": False,
        "backend": "cpu",
        "device_name": "CPU only",
        "cuda_available": False,
        "mps_available": False,
        "cuda_version": None,
        "vram_mb": None,
        "torch_version": None,
        "will_work": False,
        "note": "",
        "mobile_note": "",
    }

    try:
        import torch
        result["torch_version"] = torch.__version__

        # CUDA (NVIDIA)
        if torch.cuda.is_available():
            result["cuda_available"] = True
            idx = torch.cuda.current_device()
            name = torch.cuda.get_device_name(idx)
            props = torch.cuda.get_device_properties(idx)
            vram_mb = props.total_memory // (1024 * 1024)

            result["available"]   = True
            result["backend"]     = "cuda"
            result["device_name"] = name
            result["cuda_version"] = torch.version.cuda
            result["vram_mb"]     = vram_mb
            result["will_work"]   = vram_mb >= 2048  # Real-ESRGAN needs ~2 GB VRAM minimum

            name_lower = name.lower()
            is_mobile = any(x in name_lower for x in [
                "mx", "gtx 9", "gtx 10", "rtx 20",  # older low-VRAM cards
                "1050", "1060", "1650", "1660",       # borderline VRAM
                "intel", "amd radeon", "vega",        # ROCm is unsupported here
                "iris", "uhd", "hd graphics",         # integrated
            ])
            if vram_mb < 2048:
                result["will_work"] = False
                result["note"] = (
                    f"{name}: only {vram_mb} MB VRAM detected. "
                    "Real-ESRGAN needs at least 2 GB. Will fall back to CPU."
                )
                result["mobile_note"] = "Low VRAM. GPU acceleration disabled for SR."
            elif is_mobile:
                result["note"] = (
                    f"{name}: mobile/older GPU detected ({vram_mb} MB VRAM). "
                    "SR will run but may be slow. Consider using every-N-frames sampling."
                )
                result["mobile_note"] = "Mobile GPU: SR will work but expect reduced speed."
            else:
                result["note"] = (
                    f"{name}: {vram_mb} MB VRAM. GPU acceleration active. "
                    "Expect 5-20× faster SR than CPU."
                )

        # MPS (Apple Silicon)
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            result["mps_available"] = True
            result["available"]   = True
            result["backend"]     = "mps"
            result["device_name"] = "Apple Silicon (MPS)"
            result["will_work"]   = True
            result["note"] = (
                "Apple Silicon GPU (MPS) detected. Real-ESRGAN will run on the "
                "Neural Engine / GPU cores. Expect 2-5× faster than CPU."
            )
            result["mobile_note"] = (
                "MPS is Apple-only. Not supported on phones or Windows/Linux machines."
            )

        else:
            result["note"] = (
                "No CUDA or MPS GPU found. Real-ESRGAN will run on CPU. "
                "To enable GPU: install CUDA + torch with CUDA, or use Apple Silicon."
            )
            result["will_work"] = False  # GPU won't help, but CPU SR still works

    except ImportError:
        result["note"] = "PyTorch is not installed. GPU detection unavailable."

    return result


def best_device() -> str:
    """Return the best available torch device string: 'cuda', 'mps', or 'cpu'.

    The ``ENHANCER_DEVICE`` environment variable wins when it names a valid device.
    """
    env = os.environ.get("ENHANCER_DEVICE", "").strip().lower()
    if env in ("cuda", "mps", "cpu"):
        return env
    return detect_gpu()["backend"]
