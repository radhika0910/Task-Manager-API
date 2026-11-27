"""
tasks/idempotency.py  –  In-memory idempotency store.

An idempotency key (sent in the Idempotency-Key HTTP header) guarantees
that retrying a request never creates duplicate records.

Rules
-----
* Same key + same body  → return the stored successful response body.
* Same key + diff body  → return 422 (Unprocessable Entity).
* No key                → process normally, do not store.
* Only successful (2xx) responses are stored; failed requests can be
  retried with the same key after the client fixes the input.

Storage
-------
Module-level dict  { key: {"body": bytes, "status": int} }
This resets on server restart, which is acceptable for a learning project.
A production system would use Redis or a database table.
"""
import hashlib
import json

from rest_framework.response import Response
from rest_framework import status as http_status

from .responses import error_response

# { idempotency_key: {"body_hash": str, "response_body": dict, "status_code": int} }
_store: dict[str, dict] = {}


def _hash_body(body: dict) -> str:
    """Stable SHA-256 hash of the request body dict."""
    serialised = json.dumps(body, sort_keys=True, default=str)
    return hashlib.sha256(serialised.encode()).hexdigest()


def check_idempotency(request) -> tuple[str | None, Response | None]:
    """
    Read the Idempotency-Key header and check the in-memory store.

    Returns
    -------
    (key, None)      – key was given but not seen before; caller should proceed
                       normally and call store_response() on success.
    (None, None)     – no key given; caller proceeds without idempotency.
    (key, Response)  – cached response (same body) or 422 (body mismatch);
                       caller should return this Response immediately.
    """
    key = request.headers.get("Idempotency-Key")
    if not key:
        return None, None

    body_hash = _hash_body(request.data)

    if key not in _store:
        # First time we see this key – store the hash but not yet a response
        _store[key] = {"body_hash": body_hash, "response_body": None, "status_code": None}
        return key, None

    stored = _store[key]

    if stored["body_hash"] != body_hash:
        return key, error_response(
            code="IDEMPOTENCY_CONFLICT",
            message="Idempotency-Key already used with a different request body",
            details=[{"field": "Idempotency-Key", "issue": "body does not match the original request"}],
            status=http_status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    # Same key, same body – return cached response if we have one
    if stored["response_body"] is not None:
        return key, Response(stored["response_body"], status=stored["status_code"])

    # Same key, same body, but we never stored a successful response
    # (the first attempt failed). Let the caller retry.
    return key, None


def store_response(key: str | None, response: Response) -> None:
    """
    Persist a successful response for the given idempotency key.
    Call this only after a 2xx response has been built.
    """
    if key is None:
        return
    if response.status_code < 200 or response.status_code >= 300:
        return  # Only cache successes
    if key in _store:
        _store[key]["response_body"] = response.data
        _store[key]["status_code"]   = response.status_code
