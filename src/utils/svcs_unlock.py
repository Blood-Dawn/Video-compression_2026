"""
SVCS Unlock: a tiny standalone viewer for SVCS-encrypted videos (.enc).

Double-click an .enc file (or run `SVCS-Unlock.exe file.enc`). It asks for the
password or key file, unlocks the video to a private temporary folder, plays it
in your default video player, and deletes the unlocked copy when you close the
window. It needs nothing else from SVCS, so it can be sent along with a clip.

Only this file, utils/encryption.py and the `cryptography` package are required.
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

try:
    from utils.encryption import decrypt_file
except ModuleNotFoundError:  # pragma: no cover - source or bundled layouts
    from src.utils.encryption import decrypt_file


def unlock(enc_path, password: str | None = None, keyfile: str | None = None) -> Path:
    """Decrypt ``enc_path`` into a fresh private temp folder; return the video path.

    Raises ValueError for a missing credential, RuntimeError for a wrong
    password or key (authentication fails), FileNotFoundError for a bad path.
    The temp folder is removed again if decryption fails.
    """
    enc = Path(enc_path)
    if not enc.is_file():
        raise FileNotFoundError(f"File not found: {enc}")
    key = None
    if keyfile:
        key = Path(keyfile).read_bytes()
        password = None
    elif not password:
        raise ValueError("Enter the password or choose a key file.")
    work = Path(tempfile.mkdtemp(prefix="svcs_unlock_"))
    name = enc.name[:-4] if enc.name.lower().endswith(".enc") else enc.name + ".mp4"
    try:
        return decrypt_file(enc, password=password, key=key, output_path=work / name)
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def cleanup(video_path) -> bool:
    """Delete the unlocked copy and its temp folder. True when it is gone."""
    folder = Path(video_path).parent
    if not folder.name.startswith("svcs_unlock_"):
        return False          # never remove anything we did not create
    shutil.rmtree(folder, ignore_errors=True)
    return not folder.exists()


def cleanup_all(video_paths) -> list:
    """Delete every unlocked copy in ``video_paths``; return the folders left."""
    left = []
    for video in list(video_paths):
        if not cleanup(video):
            folder = Path(video).parent
            if folder.name.startswith("svcs_unlock_") and folder.exists():
                left.append(folder)
    return left


STALE_AFTER_S = 24 * 3600


def remove_stale(tmp_root=None, max_age_s: float = STALE_AFTER_S) -> int:
    """Remove svcs_unlock_* folders older than ``max_age_s`` left by a crash.

    Returns how many were removed. Only folders this tool names are touched.
    """
    root = Path(tmp_root or tempfile.gettempdir())
    cutoff = time.time() - max_age_s
    removed = 0
    try:
        entries = list(root.glob("svcs_unlock_*"))
    except OSError:
        return 0
    for folder in entries:
        try:
            if folder.is_symlink() or not folder.is_dir():
                continue
            if folder.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            removed += 1
    return removed


def open_video(video) -> None:
    """Open ``video`` in the system's default player.

    Windows uses the shell association, macOS uses ``open``, and other
    systems use ``xdg-open``. Raises OSError when the opener is not available.
    """
    import subprocess
    if sys.platform.startswith("win"):
        os.startfile(str(video))              # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(video)])
    else:
        subprocess.Popen(["xdg-open", str(video)])


def _run_gui(initial: str | None) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox

    root = tk.Tk()
    try:
        import os as _os, sys as _sys
        _base = getattr(_sys, "_MEIPASS", None) or _os.path.join(_os.path.dirname(__file__), "..", "..", "installer")
        _ico = _os.path.join(_base, "svcs_unlock.ico")
        if _os.path.exists(_ico):
            root.iconbitmap(_ico)
    except Exception:
        pass
    root.title("SVCS Unlock")
    root.resizable(False, False)
    remove_stale()
    # Every unlocked copy is tracked, not only the latest, and removed again
    # at exit even when the window is not closed normally.
    state = {"videos": []}
    atexit.register(cleanup_all, state["videos"])
    pad = {"padx": 14, "pady": 6}

    file_var = tk.StringVar(value=initial or "")
    pw_var = tk.StringVar()
    key_var = tk.StringVar()
    msg_var = tk.StringVar(value="Pick the locked video, then enter its password or key file.")

    tk.Label(root, text="Locked video (.enc)").grid(row=0, column=0, sticky="w", **pad)
    tk.Entry(root, textvariable=file_var, width=48).grid(row=1, column=0, **pad)
    tk.Button(root, text="Browse...", command=lambda: file_var.set(
        filedialog.askopenfilename(filetypes=[("Locked video", "*.enc"), ("All files", "*.*")])
        or file_var.get())).grid(row=1, column=1, **pad)
    tk.Label(root, text="Password").grid(row=2, column=0, sticky="w", **pad)
    pw = tk.Entry(root, textvariable=pw_var, show="*", width=48)
    pw.grid(row=3, column=0, columnspan=2, sticky="w", **pad)
    tk.Label(root, text="or key file").grid(row=4, column=0, sticky="w", **pad)
    tk.Entry(root, textvariable=key_var, width=48).grid(row=5, column=0, **pad)
    tk.Button(root, text="Choose...", command=lambda: key_var.set(
        filedialog.askopenfilename(filetypes=[("Key file", "*.key"), ("All files", "*.*")])
        or key_var.get())).grid(row=5, column=1, **pad)
    tk.Label(root, textvariable=msg_var, wraplength=420, justify="left").grid(
        row=6, column=0, columnspan=2, sticky="w", **pad)

    def go(_evt=None):
        try:
            video = unlock(file_var.get().strip(), pw_var.get(), key_var.get().strip() or None)
        except (ValueError, FileNotFoundError) as e:
            msg_var.set(str(e))
            return
        except Exception:
            msg_var.set("That password or key did not unlock this video.")
            return
        state["videos"].append(video)
        pw_var.set("")
        try:
            open_video(video)
        except OSError as e:
            msg_var.set(f"Unlocked, but no video player could be opened ({e}). "
                        f"The file is at {video}. Close this window to delete it.")
            return
        msg_var.set("Playing now. Close this window when you are done. "
                    "The unlocked copy is deleted when you close it.")

    def done():
        left = cleanup_all(state["videos"])
        # Keep what is still locked by the player so the exit hook retries it.
        state["videos"][:] = [v for v in state["videos"] if Path(v).parent in left]
        if left:
            messagebox.showwarning(
                "SVCS Unlock",
                "An unlocked copy is still in use by your video player, so it could not be "
                "deleted yet. Close the player, then delete:\n"
                + "\n".join(str(f) for f in left))
        root.destroy()

    tk.Button(root, text="Unlock and play", command=go, default="active").grid(
        row=7, column=0, columnspan=2, **pad)
    root.bind("<Return>", go)
    root.protocol("WM_DELETE_WINDOW", done)
    pw.focus_set()
    root.mainloop()
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    return _run_gui(argv[0] if argv else None)


if __name__ == "__main__":
    raise SystemExit(main())