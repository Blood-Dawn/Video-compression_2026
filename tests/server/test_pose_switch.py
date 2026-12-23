"""The pose check can be switched on from the app and reaches the pipeline."""

import inspect

from surveillance.server.routes import pipeline_bp
from surveillance.server.services import pipeline_runner


def test_start_config_carries_the_pose_switch():
    off = pipeline_bp._build_start_config({}, "cam_00", "clip.mp4", "out", None)
    on = pipeline_bp._build_start_config(
        {"use_pose_classification": True}, "cam_00", "clip.mp4", "out", None)
    assert off["use_pose_classification"] is False
    assert on["use_pose_classification"] is True


def test_runner_hands_the_switch_to_run_pipeline():
    src = inspect.getsource(pipeline_runner._run_pipeline_thread)
    assert 'use_pose_classification=bool(config.get("use_pose_classification", False))' in src


def test_an_imported_config_keeps_the_switch():
    from surveillance.server.app import app

    client = app.test_client()
    body = client.post("/api/config/import", json={
        "svcs_config_version": "1.0", "use_pose_classification": True}).get_json()
    assert body["config"]["use_pose_classification"] is True
    exported = client.get("/api/config/export").get_json()
    assert "use_pose_classification" in exported
