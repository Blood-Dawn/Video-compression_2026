"""Regression tests for the S17 correctness findings in src/surveillance.

Author: Bloodawn (KheivenD)
"""

import threading
import time

from surveillance.crypto.encryption import decrypt_file, encrypt_file
from surveillance.media.frame_source import FrameSource


# S17-027 -------------------------------------------------------------------

def test_in_place_encrypt_keeps_the_ciphertext(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"footage" * 1000)
    out = encrypt_file(clip, password="pw", output_path=clip)
    assert out == clip
    assert clip.exists(), "delete_original removed the only copy"
    plain = decrypt_file(clip, password="pw", output_path=tmp_path / "back.mp4")
    assert plain.read_bytes() == b"footage" * 1000


def test_encrypt_still_deletes_the_original_beside_a_new_file(tmp_path):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x" * 100)
    out = encrypt_file(clip, password="pw")
    assert out.exists() and not clip.exists()


# S17-050 -------------------------------------------------------------------

class _StuckPipe:
    """A stdout whose close() blocks while a read is in flight, like
    BufferedReader does, until the process ends."""

    def __init__(self, ended):
        self._ended = ended

    def close(self):
        if not self._ended.wait(3):
            raise AssertionError("close() ran before FFmpeg was ended")


class _WedgedProc:
    def __init__(self):
        self.ended = threading.Event()
        self.stdout = _StuckPipe(self.ended)

    def terminate(self):
        self.ended.set()

    def kill(self):
        self.ended.set()

    def wait(self, timeout=None):
        return 0


def test_release_ends_ffmpeg_before_closing_its_pipe():
    src = FrameSource.__new__(FrameSource)
    src._cap = None
    src._ff_proc = _WedgedProc()
    src._ff_stop = threading.Event()
    src._ff_reader = None
    src._ff_queue = None
    started = time.monotonic()
    src.release()
    assert time.monotonic() - started < 2
    assert src._ff_proc is None
