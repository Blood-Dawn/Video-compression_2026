"""Routes behind the video analysis view."""

import time

import pytest

from surveillance.media.ffmpeg import ffmpeg_available, ffmpeg_path
from surveillance.server.routes import analysis_bp
from surveillance.server.services import analysis_jobs


@pytest.fixture()
def api(tmp_path, monkeypatch):
    from flask import Flask
    media = tmp_path / "media"
    media.mkdir()
    monkeypatch.setattr(analysis_bp, "allowed_media_roots", lambda: [media])
    monkeypatch.setattr(analysis_jobs, "cache_dir", lambda: tmp_path / "cache")
    analysis_jobs._job.clear()
    app = Flask(__name__)
    app.register_blueprint(analysis_bp.analysis_bp)
    return app.test_client(), media


def test_refuses_a_file_outside_the_svcs_folders(api, tmp_path):
    client, _ = api
    outside = tmp_path / "private.mp4"
    outside.write_bytes(b"x")
    res = client.post("/api/analysis/start", json={"path": str(outside)})
    assert res.status_code == 400
    assert str(tmp_path) not in res.get_json()["error"]


def test_refuses_an_outside_original(api, tmp_path):
    client, media = api
    (media / "clip.mp4").write_bytes(b"x")
    (tmp_path / "other.mp4").write_bytes(b"x")
    res = client.post("/api/analysis/start", json={
        "path": str(media / "clip.mp4"), "source": str(tmp_path / "other.mp4")})
    assert res.status_code == 400


def test_encrypted_clip_says_why(api):
    client, media = api
    res = client.post("/api/analysis/start", json={"path": str(media / "clip.enc")})
    assert "encrypted" in res.get_json()["error"]


@pytest.mark.parametrize("bad", ["../secrets", "z" * 24, "a" * 23])
def test_a_job_id_cannot_name_another_file(api, bad):
    assert analysis_jobs.load(bad) is None


@pytest.mark.skipif(not ffmpeg_available(), reason="FFmpeg not installed")
def test_start_follow_and_export(api):
    import subprocess
    client, media = api
    clip = media / "clip.mp4"
    subprocess.run([ffmpeg_path(), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=10:d=2",
                    "-c:v", "libx264", str(clip)], check=True, timeout=120)
    job = client.post("/api/analysis/start", json={"path": str(clip)}).get_json()
    for _ in range(300):
        state = client.get(f"/api/analysis/{job['id']}").get_json()
        if state["state"] != "running":
            break
        time.sleep(0.1)
    assert state["state"] == "done", state
    assert state["report"]["frames_analyzed"] == 20
    assert "frame_table" not in state["report"]
    csv = client.get(f"/api/analysis/{job['id']}/export.csv")
    assert csv.status_code == 200
    assert len(csv.get_data(as_text=True).strip().splitlines()) == 21
