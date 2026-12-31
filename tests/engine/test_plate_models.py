"""The plate reader model choice."""

import pytest

from surveillance.engine.enhancement import plate_models


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(plate_models, "state_file", lambda name: tmp_path / name)
    return tmp_path


def test_general_is_the_default(state):
    assert plate_models.selected() == plate_models.GENERAL
    assert plate_models.chosen_files() is None


def test_the_committed_brazilian_model_is_used_once_chosen(state):
    plate_models.select(plate_models.RODOSOL)
    model, config = plate_models.chosen_files()
    assert model.name == "rodosol_s_v2.onnx" and model.stat().st_size > 1_000_000
    assert config.is_file()


def test_a_missing_model_falls_back_to_general(state, monkeypatch):
    plate_models.select(plate_models.RODOSOL)
    monkeypatch.setattr(plate_models, "_DEFAULT_MODELS_DIR", state)
    assert plate_models.chosen_files() is None


def test_bad_saved_values_are_ignored(state):
    (state / "plate_reader.json").write_text('["rodosol"]')
    assert plate_models.selected() == plate_models.GENERAL
    with pytest.raises(ValueError):
        plate_models.select("other")


def test_the_route_saves_the_choice(state, monkeypatch):
    from surveillance.server.app import app
    client = app.test_client()
    assert client.get("/api/enhance/plates/model").get_json()["model"] == "general"
    saved = client.post("/api/enhance/plates/model", json={"model": "rodosol"})
    assert saved.status_code == 200 and saved.get_json()["model"] == "rodosol"
    assert client.post("/api/enhance/plates/model", json={"model": "x"}).status_code == 400
