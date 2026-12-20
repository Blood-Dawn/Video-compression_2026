"""
scripts/release/download_enhance_models.py

Fetches the weight files every real SR Model dropdown option needs, straight
from their original upstream sources (no re-hosting - see DEV.md ->
"Enhancement Module Setup" for the full attribution/license table).

Usage:
    uv run python scripts/release/download_enhance_models.py            # all 6 models
    uv run python scripts/release/download_enhance_models.py espcn edsr # just these
    uv run python scripts/release/download_enhance_models.py --dest D:\\models

Safe to re-run: an already-present file whose SHA-256 matches is skipped
unless --force is given. Every download is checked against a pinned SHA-256
before it is kept.

Author: Bloodawn (KheivenD), 2026-09-24 (M0 TASK - real AI-enhance models).
"""

import argparse
import hashlib
import os
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Pinned upstream commits: a "master" URL changes whenever that repo changes
# (or changes hands). To update a model, bump the commit, download the file,
# and replace its SHA-256 below.
_RAW = "https://raw.githubusercontent.com"
_ESPCN = f"{_RAW}/fannymonori/TF-ESPCN/5c628eca82028161a53e1265cc3a5b571ab8625f/export"
_FSRCNN = f"{_RAW}/Saafke/FSRCNN_Tensorflow/6a4812c4ef1c4f5947d79beafa32a05a6eb4a94d/models"
_EDSR = f"{_RAW}/Saafke/EDSR_Tensorflow/06c7bd65b0305c2955328f8f2721ea86c341f660/models"
_LAPSRN = f"{_RAW}/fannymonori/TF-LapSRN/fc51c90af1b5801a357abc919160d7ff4f24b997/export"
_RESRGAN = "https://github.com/xinntao/Real-ESRGAN/releases/download"

# (filename, source URL, SHA-256, approx size for the progress message).
# The .pth files are pickles that torch.load runs as code, so a file whose
# hash does not match is never kept.
_FILES = {
    "espcn": [
        ("ESPCN_x2.pb", f"{_ESPCN}/ESPCN_x2.pb",
         "59f77351e1d7c0057bf6fe088b4a8a07e42c468c8c8aebb674a6b4ea1823221d", "86 KB"),
        ("ESPCN_x3.pb", f"{_ESPCN}/ESPCN_x3.pb",
         "0e667db7a431d14c32568ed79bf21701a64df8b1d162e48ca1f8800affe2c2b3", "92 KB"),
        ("ESPCN_x4.pb", f"{_ESPCN}/ESPCN_x4.pb",
         "e403f06309229cf36009cd8fb0da032ba7643fae9f15cf94fe562e8edf8fef47", "100 KB"),
    ],
    "fsrcnn": [
        ("FSRCNN_x2.pb", f"{_FSRCNN}/FSRCNN_x2.pb",
         "366b33f0084c7b3f2bf6724f0a2c77bca94fcec9d7b6d72389d330073b380d5c", "39 KB"),
        ("FSRCNN_x3.pb", f"{_FSRCNN}/FSRCNN_x3.pb",
         "efd38655a815908c6c8954db6052f128e76a735f1de657894c477d0dc0b64481", "40 KB"),
        ("FSRCNN_x4.pb", f"{_FSRCNN}/FSRCNN_x4.pb",
         "5c68d18db561aed8ead4ffedf1b897ea615baaf60ebf6c35f8e641f8fa4a21bf", "42 KB"),
    ],
    "edsr": [
        ("EDSR_x2.pb", f"{_EDSR}/EDSR_x2.pb",
         "585623221baa070279a0d1e7e113a4c3faba0f318ca7fdd9a65d9afc0763d9b4", "37 MB"),
        ("EDSR_x3.pb", f"{_EDSR}/EDSR_x3.pb",
         "3baa3740fdb8ee9c52f1a41d69fa74cb9feef0fa9bfeec24f0ee58b928068e9a", "37 MB"),
        ("EDSR_x4.pb", f"{_EDSR}/EDSR_x4.pb",
         "dd35ce3cae53ecee2d16045e08a932c3e7242d641bb65cb971d123e06904347f", "37 MB"),
    ],
    "lapsrn": [
        ("LapSRN_x2.pb", f"{_LAPSRN}/LapSRN_x2.pb",
         "f59c86e6835bbca646dbd81588f07820dfe3bd09e3702976ae2d90b5fc0f0b21", "1.3 MB"),
        ("LapSRN_x4.pb", f"{_LAPSRN}/LapSRN_x4.pb",
         "d3e95c93cafae5ce5a8ed57ce9abf07f2de58da8c5d6d656b766774969835ee2", "2.6 MB"),
        ("LapSRN_x8.pb", f"{_LAPSRN}/LapSRN_x8.pb",
         "a00211938b2b4c7d23691525a9267d9d0bbb345cdb9f38a7fc917414a5a1884f", "3.9 MB"),
    ],
    "realesrgan": [
        ("RealESRGAN_x4plus.pth", f"{_RESRGAN}/v0.1.0/RealESRGAN_x4plus.pth",
         "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1", "64 MB"),
    ],
    "realesrnet": [
        ("RealESRNet_x4plus.pth", f"{_RESRGAN}/v0.1.1/RealESRNet_x4plus.pth",
         "a820b9bde89a874d7599d545567308ce6c128fc8754a53208eda016d40aa81df", "64 MB"),
    ],
}


def _sha256_of(path: Path) -> str | None:
    """SHA-256 of a file, or None when it cannot be read."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _size_cap(size_hint: str) -> int:
    """Most bytes worth reading for a model whose size is about ``size_hint``.

    Twice the stated size plus 1 MB, so a response that is far larger than the
    model can fill the disk only up to that point before it is refused.
    """
    number, unit = size_hint.split()
    scale = {"B": 1, "KB": 1 << 10, "MB": 1 << 20}[unit]
    return int(float(number) * scale * 2) + (1 << 20)


def _fetch_to_temp(url: str, dest: Path, limit: int) -> Path:
    """Stream ``url`` into a new private temp file beside ``dest``.

    mkstemp creates the file exclusively with a random name, so a symlink
    planted at a predictable ``.part`` path is never followed and two runs
    cannot write the same file. Raises OSError (the temp file is removed) on a
    network error or when the body is longer than ``limit``.
    """
    fd, name = tempfile.mkstemp(prefix=dest.name + ".", suffix=".part", dir=dest.parent)
    tmp = Path(name)
    # Own the descriptor first, so it is closed on every path. On Windows an
    # open handle stops the cleanup unlink below.
    out = os.fdopen(fd, "wb")
    try:
        with out:
            req = urllib.request.Request(url, headers={"User-Agent": "svcs-enhance-model-fetcher"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                sent = 0
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    sent += len(chunk)
                    if sent > limit:
                        raise OSError(f"response is larger than the {limit:,} byte limit")
                    out.write(chunk)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def _download(url: str, dest: Path, sha256: str, size_hint: str) -> bool:
    """Download to a temp file, check the hash, then move it into place.

    Any file already at ``dest`` that does not match the pinned hash is
    removed, whatever happens next: a .pth is a pickle that torch.load runs as
    code, so a refused or failed replacement must not leave the old file
    loadable.
    """
    print(f"  {dest.name:<24} ({size_hint}) ... ", end="", flush=True)
    if dest.exists() and _sha256_of(dest) != sha256:
        dest.unlink(missing_ok=True)
    try:
        tmp = _fetch_to_temp(url, dest, _size_cap(size_hint))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        print(f"FAILED ({exc})")
        return False
    got = _sha256_of(tmp)
    if got != sha256:
        shown = "unreadable" if got is None else f"{got[:12]}..."
        print(f"REFUSED (SHA-256 {shown} does not match the pinned {sha256[:12]}...)")
        tmp.unlink(missing_ok=True)
        return False
    try:
        os.replace(tmp, dest)
    except OSError as exc:
        print(f"FAILED (could not move the file into place: {exc})")
        tmp.unlink(missing_ok=True)
        return False
    print(f"OK ({dest.stat().st_size:,} bytes, SHA-256 verified)")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "models", nargs="*", choices=list(_FILES) + [[]],
        help="Which models to fetch (default: all 6). "
             f"Choices: {', '.join(_FILES)}",
    )
    parser.add_argument(
        "--dest", default=str(REPO_ROOT / "models"),
        help="Destination directory (default: <repo>/models)",
    )
    parser.add_argument(
        "--force", action="store_true",
        help="Re-download even if a file with the same name already exists",
    )
    args = parser.parse_args()

    wanted = args.models or list(_FILES)
    dest_dir = Path(args.dest)
    dest_dir.mkdir(parents=True, exist_ok=True)

    print(f"Downloading weights for: {', '.join(wanted)}")
    print(f"Destination: {dest_dir}\n")

    ok_count = 0
    fail_count = 0
    skip_count = 0
    for model in wanted:
        for filename, url, sha256, size_hint in _FILES[model]:
            dest = dest_dir / filename
            if dest.exists() and not args.force:
                if _sha256_of(dest) == sha256:
                    print(f"  {filename:<24} already present and verified, skipping")
                    skip_count += 1
                    continue
                print(f"  {filename:<24} present but its SHA-256 does not match; replacing")
            if _download(url, dest, sha256, size_hint):
                ok_count += 1
            else:
                fail_count += 1

    print(f"\nDone: {ok_count} downloaded, {skip_count} already present, {fail_count} failed.")
    if fail_count:
        print("A failed model falls back to bicubic honestly - see the SR ENHANCE chip "
              "in the dashboard - it just won't be the AI you picked. Re-run this script "
              "to retry, or fetch the URL manually and compare its SHA-256 with the one in this "
              "script (see DEV.md -> 'Enhancement Module Setup').")
    return 1 if fail_count else 0


if __name__ == "__main__":
    sys.exit(main())
