"""
src/surveillance/server/routes/tokens_bp.py

Device-token management for the mobile client (M0.10).

  * GET    /api/auth/tokens              - list paired devices (no secrets)
  * POST   /api/auth/tokens              - mint one, returns the secret ONCE
  * DELETE /api/auth/tokens/<token_id>   - revoke one device
  * POST   /api/auth/tokens/revoke_all   - revoke every device

Every route here requires the PASSWORD (HTTP Basic), never a Bearer token. A
stolen phone token must not mint successors or revoke other devices, which
would let an attacker persist and lock the owner out. surveillance.server.security.auth records the
authenticating scheme on flask.g; ``current_auth_scheme()`` reads it back.

The minted secret is returned once, in the POST response, and only its SHA-256
is persisted. No route can re-reveal it.

Author: Bloodawn (KheivenD), 2026-07-18 (M0.10 - device tokens).
"""

from flask import Blueprint, Response, jsonify, request

from surveillance.server.security import device_tokens
from surveillance.server.security.auth import SCHEME_BEARER, current_auth_scheme
from surveillance.server.logging_setup import log

tokens_bp = Blueprint("tokens", __name__)

# Cap on live tokens: a guard against a runaway client, not a security boundary.
_MAX_TOKENS = 50


def _server_url() -> str:
    """The address a phone on this network should type in: http://<LAN IP>:<port>."""
    import socket
    ip = "127.0.0.1"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))   # picks the default route; sends nothing
            ip = s.getsockname()[0]
    except OSError:
        pass
    try:
        port = int(request.environ.get("SERVER_PORT") or 5000)
    except (TypeError, ValueError):
        port = 5000
    return f"http://{ip}:{port}"


def _https_info():
    """(https server_url, fingerprint) when the HTTPS listener runs, else (None, None)."""
    from surveillance.server.security import tls_cert
    info = tls_cert.info()
    if not info:
        return None, None
    http = _server_url()
    host = http[len("http://"):].rsplit(":", 1)[0]
    return f"https://{host}:{info['port']}", info["fingerprint"]


def _require_password_auth():
    """Return a 403 Response if this request authenticated with a token.

    None means the caller is allowed to proceed.
    """
    if current_auth_scheme() == SCHEME_BEARER:
        return Response(
            '{"error": "Token management requires the dashboard password, '
            'not a device token."}',
            403, {"Content-Type": "application/json"})
    return None


_MAX_TTL_DAYS = 3650


def _parse_ttl_days(raw):
    """(days or None, error). Only an absent value means "never expires"."""
    if raw is None or raw == "":
        return None, None
    if isinstance(raw, bool):
        return None, "ttl_days must be a whole number of days"
    try:
        days = int(raw)
    except (TypeError, ValueError, OverflowError):
        return None, "ttl_days must be a whole number of days"
    if not 1 <= days <= _MAX_TTL_DAYS:
        return None, f"ttl_days must be between 1 and {_MAX_TTL_DAYS}"
    return days, None


@tokens_bp.route("/api/auth/tokens", methods=["GET"])
def api_list_tokens():
    """List paired devices. Returns metadata only, never hashes or secrets."""
    denied = _require_password_auth()
    if denied is not None:
        return denied
    items = [t.to_public() for t in device_tokens.list_tokens()]
    return jsonify({"tokens": items, "count": len(items)})


@tokens_bp.route("/api/auth/tokens", methods=["POST"])
def api_mint_token():
    """Mint a device token. The secret is in the response and never again."""
    denied = _require_password_auth()
    if denied is not None:
        return denied

    data = request.get_json(silent=True) or {}
    label = str(data.get("label") or "").strip()

    live = sum(1 for t in device_tokens.list_tokens() if t.is_usable())
    if live >= _MAX_TOKENS:
        return jsonify({
            "error": f"Token limit reached ({_MAX_TOKENS} live). "
                     "Revoke an unused device first.",
        }), 409

    ttl, ttl_error = _parse_ttl_days(data.get("ttl_days"))
    if ttl_error:
        return jsonify({"error": ttl_error}), 400

    # An unreadable store is reported, not papered over: minting on a failed
    # read would delete every other paired device.
    try:
        secret, rec = device_tokens.mint_token(label, ttl_days=ttl)
    except device_tokens.StoreUnreadable as exc:
        log.error("Refusing to mint a token: %s", exc)
        return jsonify({
            "error": "The device-token store could not be read, so pairing a "
                     "new device would have unpaired the existing ones. "
                     "Nothing was changed. Check the server log.",
        }), 503
    # Never log the secret.
    log.info("Device token minted: label=%r id=%s expires=%s",
             rec.label, rec.id, rec.expires_at or "never")
    https_url, fingerprint = _https_info()
    resp = jsonify({
        "token": secret,          # shown once; the client must store it now
        "id": rec.id,
        "label": rec.label,
        "created_at": rec.created_at,
        "expires_at": rec.expires_at,
        "server_url": https_url or _server_url(),
        "http_url": _server_url(),
        "fingerprint": fingerprint,
        "warning": "Copy this token now. It cannot be shown again.",
    })
    # The one-time secret must not stay in a browser or proxy cache.
    resp.headers["Cache-Control"] = "no-store"
    return resp, 201


@tokens_bp.route("/api/auth/tokens/<token_id>", methods=["DELETE"])
def api_revoke_token(token_id):
    """Revoke one device by id."""
    denied = _require_password_auth()
    if denied is not None:
        return denied
    try:
        ok = device_tokens.revoke_token(str(token_id))
    except device_tokens.StoreUnreadable as exc:
        log.error("Refusing to revoke a token: %s", exc)
        return jsonify({
            "error": "The device-token store could not be read. Nothing was "
                     "changed. Check the server log.",
        }), 503
    if not ok:
        return jsonify({"error": "No live token with that id."}), 404
    log.info("Device token revoked: id=%s", token_id)
    return jsonify({"revoked": True, "id": token_id})


@tokens_bp.route("/api/auth/tokens/revoke_all", methods=["POST"])
def api_revoke_all_tokens():
    """Revoke every device. The panic button for a lost phone."""
    denied = _require_password_auth()
    if denied is not None:
        return denied
    try:
        n = device_tokens.revoke_all()
    except device_tokens.StoreUnreadable as exc:
        log.error("Refusing to revoke all tokens: %s", exc)
        return jsonify({
            "error": "The device-token store could not be read. Nothing was "
                     "changed. Check the server log.",
        }), 503
    log.info("All device tokens revoked (%d).", n)
    return jsonify({"revoked": True, "count": n})


@tokens_bp.route("/api/auth/tokens/<token_id>", methods=["PATCH"])
def api_rename_token(token_id):
    """Rename a device. A blank name goes back to the phone's own name or MAC."""
    denied = _require_password_auth()
    if denied is not None:
        return denied
    data = request.get_json(silent=True) or {}
    try:
        rec = device_tokens.rename_token(str(token_id), str(data.get("label") or ""))
    except device_tokens.StoreUnreadable as exc:
        log.error("Refusing to rename a token: %s", exc)
        return jsonify({"error": "The device-token store could not be read. "
                                 "Nothing was changed."}), 503
    if rec is None:
        return jsonify({"error": "No device with that id."}), 404
    return jsonify(rec.to_public())
