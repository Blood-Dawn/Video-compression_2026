"""
Known vehicles: the user's plate list and what was seen.

Reading is open to any signed in client. Changing the list and starting a scan
need the dashboard password rather than a device token.
"""
from flask import Blueprint, jsonify, request

from surveillance.server.security.auth import refuse_device_token
from surveillance.server.services import known_vehicles
from surveillance.server.services.db_helpers import _get_archive_db_path
from surveillance.storage.db import initialize_database, plates

known_vehicles_bp = Blueprint("known_vehicles", __name__)

_PASSWORD_ONLY = "Changing known vehicles requires the dashboard password, not a device token."
_NOTHING = "Nothing has been recorded yet"


def _archive_db():
    """The metadata.db to use, or None when there is nothing recorded."""
    try:
        path = _get_archive_db_path()
    except ValueError:
        return None
    return path if path.exists() else None


def _ready_db():
    db_path = _archive_db()
    if db_path is not None:
        initialize_database(db_path)
        plates.ensure_tables(db_path)
    return db_path


@known_vehicles_bp.route("/api/vehicles")
def api_vehicles():
    db_path = _ready_db()
    return jsonify({
        "reader_ready": known_vehicles.reader_ready(),
        "job": known_vehicles.job(),
        "to_scan": len(plates.pending(db_path)) if db_path else 0,
        "known": plates.known(db_path) if db_path else [],
        "sightings": plates.sightings(db_path) if db_path else [],
    })


@known_vehicles_bp.route("/api/vehicles/known", methods=["POST"])
def api_vehicle_add():
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    db_path = _ready_db()
    if db_path is None:
        return jsonify({"error": _NOTHING}), 409
    data = request.get_json(silent=True) or {}
    try:
        plates.add_known(db_path, data.get("plate", ""), data.get("name", ""))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"known": plates.known(db_path)})


@known_vehicles_bp.route("/api/vehicles/known/<plate>", methods=["DELETE"])
def api_vehicle_remove(plate):
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    db_path = _ready_db()
    if db_path is None:
        return jsonify({"error": _NOTHING}), 409
    plates.remove_known(db_path, plate)
    return jsonify({"known": plates.known(db_path)})


@known_vehicles_bp.route("/api/vehicles/scan", methods=["POST"])
def api_vehicle_scan():
    refused = refuse_device_token(_PASSWORD_ONLY)
    if refused:
        return refused
    if not known_vehicles.reader_ready():
        return jsonify({"error": "The plate reader is not installed"}), 409
    db_path = _archive_db()
    if db_path is None:
        return jsonify({"error": _NOTHING}), 409
    started = known_vehicles.start_scan(db_path)
    return jsonify({"started": started}), 202 if started else 409
