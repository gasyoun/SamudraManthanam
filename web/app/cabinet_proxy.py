"""Systema cabinet reverse-proxy assertion — receiving side (H8790).

The Systema cabinet is served from the same host as Samudra and reverse-proxies
some Samudra requests.  Those requests may carry an explicit signed assertion
naming the cabinet user:

.. code-block:: text

    X-Systema-Cabinet-Request: v1
    X-Systema-User-Id: <64 lowercase hex>
    X-Systema-Proxy-Timestamp: <unix seconds>
    X-Systema-Proxy-Sig: <hex HMAC-SHA256>

The marker is only a *claim*.  It becomes trusted only when every part of the
assertion verifies:

* a nonempty ``SAMUDRA_PROXY_SECRET`` is configured for this deployment;
* the user reference is exactly 64 lowercase hexadecimal characters;
* the timestamp is unix seconds within a 60-second window of the receiving
  clock — future timestamps outside that window are rejected just like old
  ones, so a stolen assertion cannot be replayed indefinitely;
* ``X-Systema-Proxy-Sig`` is the constant-time-compared HMAC-SHA256, keyed by
  ``SAMUDRA_PROXY_SECRET``, over exactly ``ref|timestamp|METHOD`` with the HTTP
  method uppercased.

A request without the marker is an ordinary public request: it passes through
unchanged and receives neither the trusted header nor any identity or
capability.  A request *with* the marker but incomplete or invalid evidence is
refused with one generic 403 **before routing**, so no handler, session,
private data or capability is ever reached.

A verified request keeps the existing routing and receives only the response
header ``X-Systema-Cabinet-Verified: v1``.  It gets no Samudra session and no
route or data that an unmarked request cannot reach.  Verified responses are
also marked non-cacheable: the marker must never be replayed to an unmarked
caller by a shared cache.

The HMAC message is deliberately the three contract fields and not the path:
the assertions this gate accepts do not grant a capability, so path binding
would add no protection here.  Replay is bounded by the timestamp window.

Refusal observability is limited to the fixed reason codes below.  Each
refusal increments an in-process counter for its code; ops can read a snapshot
with :func:`get_refusal_counts` (and the warning log line carries the code
only).  No header value, secret, user reference, timestamp or signature ever
enters the counters or the log.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import threading
import time

from fastapi import Request
from fastapi.responses import JSONResponse

from app.settings import settings

logger = logging.getLogger(__name__)

#: Request/response header names from the cabinet proxy contract.
CABINET_REQUEST_HEADER = "X-Systema-Cabinet-Request"
CABINET_USER_HEADER = "X-Systema-User-Id"
CABINET_TIMESTAMP_HEADER = "X-Systema-Proxy-Timestamp"
CABINET_SIGNATURE_HEADER = "X-Systema-Proxy-Sig"
CABINET_VERIFIED_HEADER = "X-Systema-Cabinet-Verified"

#: The only marker version this receiver understands.  Any other value is
#: refused rather than ignored: an unmarked public request is one thing, a
#: request claiming a newer cabinet protocol is not something to guess about.
CABINET_VERSION = "v1"

#: Accepted clock skew in either direction, in seconds.  A future timestamp
#: more than this far ahead is refused exactly like an old one.
CABINET_PROXY_WINDOW_SECONDS = 60

_USER_REF_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_TIMESTAMP_RE = re.compile(r"\A[0-9]{1,12}\Z")
# Hex digests are case-insensitive as values; compare the lowercased form so a
# sender using .upper() is not refused for a representation difference.
_SIGNATURE_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_VERIFIED_HEADER_BYTES = CABINET_VERIFIED_HEADER.lower().encode("ascii")

# Fixed refusal reasons.  These are the only strings that ever reach the log;
# no header value, user reference, timestamp or signature is logged.
REASON_BAD_MARKER = "bad_marker"
REASON_SECRET_UNCONFIGURED = "secret_unconfigured"
REASON_BAD_USER_REF = "bad_user_ref"
REASON_BAD_TIMESTAMP = "bad_timestamp"
REASON_STALE_TIMESTAMP = "stale_timestamp"
REASON_BAD_SIGNATURE = "bad_signature"

#: The complete fixed vocabulary of refusal reason codes.  Only these keys can
#: ever appear in the ops counters or the refusal log.
REFUSAL_REASONS = (
    REASON_BAD_MARKER,
    REASON_SECRET_UNCONFIGURED,
    REASON_BAD_USER_REF,
    REASON_BAD_TIMESTAMP,
    REASON_STALE_TIMESTAMP,
    REASON_BAD_SIGNATURE,
)

_REFUSAL_COUNTS = {reason: 0 for reason in REFUSAL_REASONS}
_REFUSAL_COUNTS_LOCK = threading.Lock()


def _record_refusal(reason: str) -> int:
    """Increment one fixed reason-code counter and return its new value."""
    with _REFUSAL_COUNTS_LOCK:
        _REFUSAL_COUNTS[reason] += 1
        return _REFUSAL_COUNTS[reason]


def get_refusal_counts() -> dict[str, int]:
    """Return a snapshot of the fixed-code refusal counters for ops/tests.

    The snapshot is keyed only by :data:`REFUSAL_REASONS`; it never contains a
    header value, secret, user reference, timestamp or signature.  Counters
    are per-process (the app runs multiple uvicorn workers), matching the
    per-worker log lines operators already aggregate.
    """
    with _REFUSAL_COUNTS_LOCK:
        return dict(_REFUSAL_COUNTS)


def reset_refusal_counts() -> None:
    """Zero the fixed-code counters (test isolation / ops diagnostics)."""
    with _REFUSAL_COUNTS_LOCK:
        for reason in _REFUSAL_COUNTS:
            _REFUSAL_COUNTS[reason] = 0


def _now() -> int:
    """Current unix time in whole seconds (patched in tests)."""
    return int(time.time())


def cabinet_proxy_signature(
    secret: str,
    user_ref: str,
    timestamp: str,
    method: str,
) -> str:
    """Return the lowercase hex HMAC expected for one assertion.

    ``timestamp`` is the exact header string, not a re-rendered integer; the
    cabinet signs the bytes it sends.  The method is uppercased in the message
    because HTTP methods are case-sensitive on the wire but the contract fixes
    the uppercase spelling.
    """
    message = f"{user_ref}|{timestamp}|{method.upper()}".encode()
    return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_cabinet_proxy_request(
    *,
    method: str,
    user_ref: str | None,
    timestamp: str | None,
    signature: str | None,
    secret: str,
    now: int | None = None,
) -> str | None:
    """Verify one marked request; return a fixed reason on refusal, else None.

    Every check is deliberately done before any hint is returned to the caller.
    The caller maps any non-None reason to the same generic 403, so the reason
    stays an internal/log-only detail and cannot become an oracle.
    """
    if not secret:
        return REASON_SECRET_UNCONFIGURED

    if user_ref is None or _USER_REF_RE.fullmatch(user_ref) is None:
        return REASON_BAD_USER_REF

    if timestamp is None or _TIMESTAMP_RE.fullmatch(timestamp) is None:
        return REASON_BAD_TIMESTAMP

    try:
        issued_at = int(timestamp)
    except ValueError:  # pragma: no cover - the regex above already guarantees digits
        return REASON_BAD_TIMESTAMP

    current = _now() if now is None else now
    if abs(current - issued_at) > CABINET_PROXY_WINDOW_SECONDS:
        return REASON_STALE_TIMESTAMP

    if signature is None or _SIGNATURE_RE.fullmatch(signature) is None:
        return REASON_BAD_SIGNATURE

    expected = cabinet_proxy_signature(secret, user_ref, timestamp, method)
    if not hmac.compare_digest(expected, signature.lower()):
        return REASON_BAD_SIGNATURE

    return None


def _forbidden() -> JSONResponse:
    """The one refusal shape: generic, stable, and free of assertion detail.

    The refusal is non-cacheable too: a shared cache must not store a 403 for a
    URL and later serve it to an ordinary unmarked request for that URL.
    """
    return JSONResponse(
        status_code=403,
        content={"detail": "Forbidden"},
        headers={"Cache-Control": "no-store"},
    )


def _strip_client_verified_header(request: Request) -> None:
    """Remove a client-supplied marker so handlers can never mistake it for ours.

    The app adds ``X-Systema-Cabinet-Verified`` only on a verified response.
    Stripping any inbound copy means an ordinary request cannot smuggle the
    trusted header into handler code, even if a future handler starts reading
    request headers.
    """
    headers = request.scope.get("headers")
    if not headers:
        return
    request.scope["headers"] = [
        (name, value)
        for name, value in headers
        if name.lower() != _VERIFIED_HEADER_BYTES
    ]


async def cabinet_proxy_guard(request: Request, call_next):
    """Refuse invalid marked requests before routing; mark verified ones.

    Registered as HTTP middleware so an invalid assertion cannot reach *any*
    handler.  An unmarked request is routed exactly as before.  The response
    header is set only after downstream routing has produced a normal response
    for an assertion that passed every check.
    """
    marker = request.headers.get(CABINET_REQUEST_HEADER)
    verified = False

    if marker is not None:
        if marker != CABINET_VERSION:
            reason = REASON_BAD_MARKER
        else:
            reason = verify_cabinet_proxy_request(
                method=request.method,
                user_ref=request.headers.get(CABINET_USER_HEADER),
                timestamp=request.headers.get(CABINET_TIMESTAMP_HEADER),
                signature=request.headers.get(CABINET_SIGNATURE_HEADER),
                secret=settings.SAMUDRA_PROXY_SECRET,
            )
        if reason is not None:
            # Fixed reason code only: never the ref, timestamp, signature or
            # secret.  The caller still gets the same generic 403 for every
            # failure, so this log detail is not an oracle.
            _record_refusal(reason)
            logger.warning("cabinet proxy request refused: %s", reason)
            return _forbidden()
        verified = True

    _strip_client_verified_header(request)
    response = await call_next(request)
    if verified:
        response.headers[CABINET_VERIFIED_HEADER] = CABINET_VERSION
        # A shared cache keyed only by URL could otherwise serve this marker to
        # a later unmarked public request.
        response.headers["Cache-Control"] = "private, no-store"
    return response
