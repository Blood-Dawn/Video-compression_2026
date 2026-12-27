"""
Search footage by what it looks like ("red truck at night").

Exact words in the phrase (times, dates, camera, counts) become the same SQL
filters smart search uses; the model ranks the clips that pass by how closely
their pictures match the rest. Indexing and the model download run one at a
time on a background thread.
"""
from __future__ import annotations

import logging
import subprocess
import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from surveillance.engine.search import model_files, still_scene
from surveillance.engine.search.embed_model import EmbeddingModel
from surveillance.engine.search.frames import crops_for, sample_frames, still_crops
from surveillance.server.security.path_safety import allowed_media_roots, is_path_allowed
from surveillance.server.services.nl_query import split_filters
from surveillance.storage.db import vectors
from surveillance.storage.db.schema import initialize_database

log = logging.getLogger("svcs.visual_search")

_BATCH = 16
# Several wordings of the phrase, averaged: steadier than any one of them.
_TEMPLATES = ("a photo of {}", "a security camera photo of {}", "{}")
_lock = threading.Lock()
_job: dict = {"running": False, "kind": "", "done": 0, "total": 0, "failed": 0, "error": ""}
_model: EmbeddingModel | None = None


def get_model() -> EmbeddingModel:
    global _model
    if _model is None:
        _model = EmbeddingModel()
    return _model


@lru_cache(maxsize=1)
def _detector():
    """The object detector the pipeline uses, or None when its model is missing."""
    from surveillance.engine.detection.onnx_backend import YoloOnnxDetector
    detector = YoloOnnxDetector()
    return detector if detector.available else None


def resolve_clip(db_path: str | Path, file_path: str) -> Path | None:
    """The clip on disk, or None when it is gone or outside the media folders."""
    path = Path(file_path)
    if not path.is_absolute():
        path = Path(db_path).parent / path
    if not path.is_file() or not is_path_allowed(path, allowed_media_roots()):
        return None
    return path.resolve()


def index_clip(db_path, model, segment_id: int, file_path: str, duration: float) -> bool:
    """Embed one clip's pictures and store them. False when it could not be read."""
    path = resolve_clip(db_path, file_path)
    if path is None:
        return False  # left pending: a removed drive may come back
    try:
        frames = sample_frames(path, duration)
    except (OSError, subprocess.SubprocessError, cv2.error) as exc:
        log.warning("Visual search could not read %s: %s", path.name, exc)
        frames = []
    # A model or detector error is not the clip's fault, so it is not caught
    # here: the job stops and the clip stays pending.
    crops = crops_for(frames, _detector())
    picture = still_scene.load(path)
    if picture is not None:
        crops += still_crops(picture, _detector())
    rows = []
    for start in range(0, len(crops), _BATCH):
        batch = crops[start:start + _BATCH]
        embedded = model.embed_images([c.image for c in batch]).astype(np.float16)
        rows += [(c.seconds, c.box, v.tobytes()) for c, v in zip(batch, embedded)]
    vectors.save(db_path, segment_id, model.model_id, rows, "" if rows else "unreadable")
    return bool(rows)


def index_pending(db_path: str | Path, model, step=lambda ok: None) -> None:
    """Index every visible clip that this model has not seen."""
    initialize_database(db_path)
    vectors.ensure_tables(db_path)
    vectors.prune(db_path)
    todo = vectors.pending(db_path, model.model_id)
    with _lock:
        _job.update(total=len(todo))
    for segment_id, file_path, duration in todo:
        step(index_clip(db_path, model, segment_id, file_path, duration))


def _count_clip(ok: bool) -> None:
    with _lock:
        _job["done"] += 1
        _job["failed"] += 0 if ok else 1


def _count_bytes(count: int) -> None:
    with _lock:
        _job["done"] += count


def _run(work) -> None:
    try:
        work()
    except Exception:  # noqa: BLE001
        log.exception("Visual search job failed")
        with _lock:
            _job["error"] = "The job stopped early, see the server log"
    finally:
        with _lock:
            _job["running"] = False


def _start(kind: str, total: int, work) -> bool:
    """Run ``work`` on a thread unless a job is already running."""
    with _lock:
        if _job["running"]:
            return False
        _job.update(running=True, kind=kind, done=0, total=total, failed=0, error="")
    threading.Thread(target=_run, args=(work,), name=f"visual-{kind}", daemon=True).start()
    return True


def busy() -> bool:
    with _lock:
        return _job["running"]


def start_index(db_path: str | Path) -> bool:
    return _start("index", 0, lambda: index_pending(db_path, get_model(), _count_clip))


def start_download() -> bool:
    return _start("download", model_files.TOTAL_BYTES,
                  lambda: model_files.download(progress=_count_bytes))


def status(db_path: str | Path | None) -> dict:
    with _lock:
        job = dict(_job)
    indexed, total = 0, 0
    if db_path and Path(db_path).exists():
        initialize_database(db_path)
        vectors.ensure_tables(db_path)
        indexed, total = vectors.counts(db_path, model_files.MODEL_ID)
    return {"installed": model_files.installed(), "download_mb": model_files.TOTAL_BYTES // 1_000_000,
            "indexed": indexed, "clips": total, "job": job}


def _best_per_clip(db_path, model_id: str, filters: dict, query: np.ndarray) -> dict[int, tuple]:
    """{segment_id: (score, vector_id, seconds)} for the closest picture of each clip."""
    best: dict[int, tuple] = {}
    for batch in vectors.matching(db_path, model_id, filters["clauses"], filters["params"]):
        matrix = np.frombuffer(b"".join(row[3] for row in batch), dtype=np.float16)
        scores = matrix.reshape(len(batch), -1).astype(np.float32) @ query
        for (vector_id, segment_id, seconds, _), score in zip(batch, scores.tolist()):
            if segment_id not in best or score > best[segment_id][0]:
                best[segment_id] = (score, vector_id, seconds)
    return best


def _playable(db_path, ranked: list, limit: int) -> list[dict]:
    """The first `limit` ranked clips that can still be opened. Recordings on a
    detached drive stay in the index, so look past them as far as needed."""
    results = []
    for start in range(0, len(ranked), limit):
        chunk = ranked[start:start + limit]
        rows = vectors.segment_rows(db_path, [segment_id for segment_id, _ in chunk])
        for segment_id, (score, vector_id, seconds) in chunk:
            row = rows.get(segment_id)
            if row is None or resolve_clip(db_path, row["file_path"]) is None:
                continue
            results.append({**row, "score": round(score, 4), "moment_id": vector_id,
                            "seek_seconds": round(max(seconds, 0.0), 1)})
            if len(results) == limit:
                return results
    return results


def phrase_vector(model, phrase: str) -> np.ndarray:
    """One unit vector for a description, averaged over a few wordings."""
    query = sum(model.embed_text(t.format(phrase)) for t in _TEMPLATES)
    return query / np.linalg.norm(query)


def search(q: str, db_path: str | Path, model, limit: int = 24) -> dict:
    """The clips whose pictures best match the phrase, closest first."""
    initialize_database(db_path)
    vectors.ensure_tables(db_path)
    filters = split_filters(q)
    phrase = filters["rest"] or q.strip().lower()
    results = _closest(db_path, model.model_id, filters, phrase_vector(model, phrase), limit)
    return {"query": q, "looked_for": phrase, "explain": filters["explain"],
            "count": len(results), "segments": results}


def _closest(db_path, model_id: str, filters: dict, query: np.ndarray, limit: int) -> list[dict]:
    best = _best_per_clip(db_path, model_id, filters, query)
    ranked = sorted(best.items(), key=lambda item: item[1][0], reverse=True)
    return _playable(db_path, ranked, max(1, min(int(limit), 100)))


def search_picture(picture: np.ndarray, db_path: str | Path, model, limit: int = 24) -> dict:
    """The clips with something that looks most like a picture the user chose."""
    initialize_database(db_path)
    vectors.ensure_tables(db_path)
    results = _closest(db_path, model.model_id, {"clauses": [], "params": []},
                       model.embed_images([picture])[0], limit)
    return {"count": len(results), "segments": results}
