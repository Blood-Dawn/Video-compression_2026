"""The plate status route reuses one reader instead of rebuilding OCR backends (audit A02-003)."""


from surveillance.server.routes import plates_bp


def test_status_builds_a_ready_reader_once(monkeypatch):
    built = []

    class CountingReader:
        ocr_available = True

        def __init__(self):
            built.append(1)

        def status(self):
            return {"ocr_backend": "onnx"}

    monkeypatch.setattr(plates_bp, "_import_plate_reader", lambda: CountingReader)
    monkeypatch.setattr(plates_bp, "_status_reader", None)
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(plates_bp.plates_bp)
    client = app.test_client()
    for _ in range(3):
        assert client.get("/api/enhance/plates/status").get_json() == {"ocr_backend": "onnx"}
    assert len(built) == 1


def test_status_retries_while_the_backend_is_missing(monkeypatch):
    built = []

    class MissingReader:
        ocr_available = False

        def __init__(self):
            built.append(1)

        def status(self):
            return {"ocr_backend": "none"}

    monkeypatch.setattr(plates_bp, "_import_plate_reader", lambda: MissingReader)
    monkeypatch.setattr(plates_bp, "_status_reader", None)
    plates_bp._reader_for_status()
    plates_bp._reader_for_status()
    assert len(built) == 2
