"""Encoder listing is not poisoned by a timeout (audit A03-007)."""

from surveillance.engine.compression import roi_encoder


def test_encoder_listing_failure_is_not_cached(monkeypatch):
    import subprocess
    roi_encoder._ENCODER_CACHE.pop("libsvtav1", None)
    listing = b" V....D libx264rgb  x264 RGB\n V....D libsvtav1     SVT-AV1\n"
    calls = []

    def fake(*a, **k):
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired("ffmpeg", 30)
        return listing

    monkeypatch.setattr(roi_encoder.subprocess, "check_output", fake)
    try:
        assert roi_encoder._ffmpeg_has_encoder("libsvtav1") is False
        assert roi_encoder._ffmpeg_has_encoder("libsvtav1") is True
        assert roi_encoder._ffmpeg_has_encoder("libx264") is False
    finally:
        roi_encoder._ENCODER_CACHE.pop("libsvtav1", None)
        roi_encoder._ENCODER_CACHE.pop("libx264", None)
