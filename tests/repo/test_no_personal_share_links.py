"""
tests/repo/test_no_personal_share_links.py

No tracked file may hold a link to a person's own SharePoint, OneDrive or
Google Drive folder. The repository is public; those links opened course
folders with student work in them. Generic product pages (onedrive.live.com,
drive.google.com/drive/download) are fine. The patterns are built from parts
so this file does not match itself.
"""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

_PATTERNS = [
    re.compile(r"[a-z0-9-]+-my\." + r"sharepoint\.com/", re.I),     # personal OneDrive for Business
    re.compile(r"sharepoint\.com/:[a-z]:/", re.I),                    # SharePoint share links
    re.compile(r"drive\.google\.com/(drive/folders|file/d|open\?id)/?", re.I),
    re.compile(r"docs\.google\.com/(document|spreadsheets|presentation|forms)/d/", re.I),
    re.compile(r"1drv\." + r"ms/", re.I),
]


def _tracked_text_files():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True)
    for rel in out.stdout.decode("utf-8", "replace").split("\0"):
        if not rel:
            continue
        p = ROOT / rel
        try:
            data = p.read_bytes()
        except OSError:
            continue
        if b"\0" in data[:4096]:
            continue  # binary
        yield rel, data.decode("utf-8", "replace")


def test_no_personal_share_links():
    hits = []
    for rel, text in _tracked_text_files():
        for n, line in enumerate(text.splitlines(), 1):
            if any(p.search(line) for p in _PATTERNS):
                hits.append(f"{rel}:{n}")
    assert not hits, "personal share links found:\n" + "\n".join(hits[:50])


def test_the_patterns_catch_the_shapes_that_were_removed():
    samples = [
        "https://school-my." + "sharepoint.com/:" + "f:/g/personal/someone_school_edu/abc",
        "https://drive.google.com/drive/" + "folders/1AbCdEf",
        "https://docs.google.com/document/" + "d/1AbC/edit",
        "https://1drv." + "ms/f/s!abc",
    ]
    for s in samples:
        assert any(p.search(s) for p in _PATTERNS), s
    for ok in ("https://onedrive.live.com", "https://drive.google.com/drive/download",
               "https://drive.google.com/drive/my-drive", "https://www.microsoft365.com/onedrive"):
        assert not any(p.search(ok) for p in _PATTERNS), ok
