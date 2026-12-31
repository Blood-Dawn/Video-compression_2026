"""Where uploaded videos are saved.

One reason to change: the upload folder policy.
"""

from pathlib import Path

from surveillance.server.state import _state_lock, _status
# _detect_cloud_root is deliberately in scope but never called here: M0.7 says
# uploads must not fall into a detected OneDrive/Drive root on the app's own
# initiative. tests/server/test_upload_dir_policy.py patches this name to a fake cloud
# root and proves _upload_dir() still picks the local folder.
from surveillance.server.services.cloud_detection import _default_output_dir, _detect_cloud_root  # noqa: F401


#: Path fragments that mean "this is inside a third-party sync root". Used only
#: to TELL the user where their upload landed, never to choose the destination.
_CLOUD_MARKERS = ("onedrive", "google drive", "my drive", "googledrive",
                  "icloud", "dropbox", "box sync")


def _is_cloud_path(p: Path) -> bool:
    """True if the path sits inside a recognizable cloud sync root."""
    s = str(p).replace("\\", "/").lower()
    return any(m in s for m in _CLOUD_MARKERS)


def _upload_dir() -> Path:
    """Return the upload directory, never auto-selecting a cloud folder.

    Resolution order, mirroring _default_output_dir():
      1. ``<the user's explicitly chosen output_dir>/uploads``. A cloud
         destination is only ever used when the user chose it in Setup.
      2. ``<_default_output_dir()>/uploads``.

    Policy: the app never falls through to a OneDrive / Google Drive / iCloud
    root on its own. Uploads are footage of real people, and the product
    promises nothing goes to a cloud unless the user picks a cloud folder.
    """
    with _state_lock:
        cfg = _status.get("config", {}) or {}
        persisted = (cfg.get("output_dir") or "").strip()
    if persisted and Path(persisted).is_absolute():
        d = Path(persisted) / "uploads"
    else:
        # Same default as every other route: the per-user folder, never the
        # app bundle, which an installed build cannot write to.
        d = Path(_default_output_dir()) / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d
