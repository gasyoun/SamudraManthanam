"""H8790: Samudra's receiving side of the Systema cabinet proxy assertion.

The contract under test, from the outside in:

* no ``X-Systema-Cabinet-Request`` header -> ordinary public request, existing
  routing, no trusted header and no identity/capability;
* marker present -> ``SAMUDRA_PROXY_SECRET`` must be nonempty, the user ref
  must be 64 lowercase hex, the timestamp must be unix seconds within 60 s of
  the receiver (past or future), and the signature must be the constant-time
  HMAC over ``ref|timestamp|UPPERCASE_METHOD``;
* any failure -> the same generic 403 before routing, with no assertion value
  in the body or the log;
* success -> existing routing, plus exactly the response marker
  ``X-Systema-Cabinet-Verified: v1`` (never on an unmarked request).

These tests use only dummy secrets and dummy references.
"""

import hashlib
import hmac

import pytest
from app import cabinet_proxy
from app.cabinet_proxy import (
    CABINET_REQUEST_HEADER,
    CABINET_SIGNATURE_HEADER,
    CABINET_TIMESTAMP_HEADER,
    CABINET_USER_HEADER,
    CABINET_VERIFIED_HEADER,
    CABINET_VERSION,
    cabinet_proxy_guard,
    cabinet_proxy_signature,
)
from app.main import app
from app.settings import settings
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

client = TestClient(app)

DUMMY_SECRET = "dummy-h8790-secret-not-a-real-credential"
DUMMY_OTHER_SECRET = "dummy-h8790-other-secret-not-a-real-credential"
USER_REF = "a" * 64
NOW = 1_800_000_000


@pytest.fixture(autouse=True)
def fixed_proxy_environment(monkeypatch):
    """Freeze the receiving clock and install a dummy shared secret."""
    monkeypatch.setattr(cabinet_proxy, "_now", lambda: NOW)
    monkeypatch.setattr(settings, "SAMUDRA_PROXY_SECRET", DUMMY_SECRET)


def _signed_headers(
    *,
    method: str = "GET",
    ref: str = USER_REF,
    timestamp: str = str(NOW),
    signature: str | None = None,
    marker: str | None = CABINET_VERSION,
    secret: str = DUMMY_SECRET,
) -> dict[str, str]:
    if signature is None:
        signature = cabinet_proxy_signature(secret, ref, timestamp, method)
    headers = {
        CABINET_USER_HEADER: ref,
        CABINET_TIMESTAMP_HEADER: timestamp,
        CABINET_SIGNATURE_HEADER: signature,
    }
    if marker is not None:
        headers[CABINET_REQUEST_HEADER] = marker
    return headers


# ── Unmarked public requests keep the existing behaviour ────────────────────


def test_unmarked_request_is_served_normally_without_verified_header():
    response = client.get("/api/health")

    assert response.status_code == 200
    assert CABINET_VERIFIED_HEADER not in response.headers


def test_unmarked_request_cannot_supply_the_verified_header():
    """A client-supplied marker is stripped, never echoed."""
    response = client.get(
        "/api/health", headers={CABINET_VERIFIED_HEADER: CABINET_VERSION}
    )

    assert response.status_code == 200
    assert CABINET_VERIFIED_HEADER not in response.headers


def test_unmarked_request_reaches_routing_even_with_assertion_headers():
    """Without the explicit marker the extra headers mean nothing."""
    response = client.get(
        "/definitely-not-a-route", headers=_signed_headers(marker=None)
    )

    assert response.status_code == 404
    assert CABINET_VERIFIED_HEADER not in response.headers


def test_public_requests_still_work_when_cabinet_secret_is_unset(monkeypatch):
    monkeypatch.setattr(settings, "SAMUDRA_PROXY_SECRET", "")

    response = client.get("/api/health")

    assert response.status_code == 200
    assert CABINET_VERIFIED_HEADER not in response.headers


# ── Valid marked request ────────────────────────────────────────────────────


def test_valid_marked_request_is_routed_and_marked_verified():
    response = client.get("/api/health", headers=_signed_headers())

    assert response.status_code == 200
    assert response.headers[CABINET_VERIFIED_HEADER] == CABINET_VERSION
    # The verified response is not cacheable: a shared cache must not replay
    # the marker to a later unmarked caller.
    assert response.headers["cache-control"] == "private, no-store"


def test_valid_marked_request_does_not_expose_the_user_ref():
    response = client.get("/api/health", headers=_signed_headers())

    assert response.status_code == 200
    assert USER_REF not in response.text
    assert USER_REF not in str(response.headers)


def test_valid_marked_post_uses_existing_routing():
    response = client.post(
        "/api/search",
        json={"query": "arjuna", "mode": "plain"},
        headers=_signed_headers(method="POST"),
    )

    assert response.status_code == 200
    assert response.headers[CABINET_VERIFIED_HEADER] == CABINET_VERSION


def test_verified_cabinet_request_does_not_bypass_admin_auth():
    """The marker is not an admin credential or an elevated session."""
    response = client.post("/api/admin/vacuum", headers=_signed_headers(method="POST"))

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_hmac_message_is_exact_ref_pipe_timestamp_pipe_uppercase_method():
    expected = hmac.new(
        DUMMY_SECRET.encode("utf-8"),
        f"{USER_REF}|{NOW}|GET".encode(),
        hashlib.sha256,
    ).hexdigest()

    assert cabinet_proxy_signature(DUMMY_SECRET, USER_REF, str(NOW), "get") == expected


def test_exact_timestamp_string_is_signed_not_the_reparsed_integer():
    timestamp = "0" + str(NOW)

    accepted = client.get("/api/health", headers=_signed_headers(timestamp=timestamp))
    assert accepted.status_code == 200
    assert accepted.headers[CABINET_VERIFIED_HEADER] == CABINET_VERSION

    # Signing the re-rendered integer instead of the exact header must fail.
    wrong_signature = cabinet_proxy_signature(DUMMY_SECRET, USER_REF, str(NOW), "GET")
    rejected = client.get(
        "/api/health",
        headers=_signed_headers(timestamp=timestamp, signature=wrong_signature),
    )
    assert rejected.status_code == 403


# ── Secret configuration ────────────────────────────────────────────────────


def test_marked_request_fails_closed_without_a_configured_secret(monkeypatch):
    monkeypatch.setattr(settings, "SAMUDRA_PROXY_SECRET", "")

    response = client.get("/api/health", headers=_signed_headers())

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}
    assert response.headers["cache-control"] == "no-store"
    assert CABINET_VERIFIED_HEADER not in response.headers


# ── Marker ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("marker", ["v2", "", "V1"])
def test_marker_must_be_exactly_v1(marker):
    response = client.get("/api/health", headers=_signed_headers(marker=marker))

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


# ── User reference ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "ref",
    [
        "",
        "a" * 63,
        "a" * 65,
        "A" * 64,
        "g" * 64,
    ],
)
def test_user_ref_must_be_canonical_64_lowercase_hex(ref):
    response = client.get("/api/health", headers=_signed_headers(ref=ref))

    assert response.status_code == 403


# ── Timestamp window ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "timestamp", ["", "abc", "-1", "1.5", str(NOW - 61), str(NOW + 61)]
)
def test_timestamp_outside_window_or_not_unix_seconds_is_refused(timestamp):
    response = client.get("/api/health", headers=_signed_headers(timestamp=timestamp))

    assert response.status_code == 403


@pytest.mark.parametrize("timestamp", [str(NOW - 60), str(NOW), str(NOW + 60)])
def test_timestamp_inside_inclusive_60_second_window_is_accepted(timestamp):
    response = client.get("/api/health", headers=_signed_headers(timestamp=timestamp))

    assert response.status_code == 200
    assert response.headers[CABINET_VERIFIED_HEADER] == CABINET_VERSION


# ── Signature ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "signature",
    [
        "",
        "0" * 63,
        "0" * 65,
        "z" * 64,
        "0" * 64,  # right shape, wrong digest
    ],
)
def test_signature_must_be_a_valid_hex_hmac(signature):
    response = client.get("/api/health", headers=_signed_headers(signature=signature))

    assert response.status_code == 403


def test_signature_hex_case_does_not_change_the_digest_value():
    response = client.get(
        "/api/health",
        headers=_signed_headers(
            signature=cabinet_proxy_signature(
                DUMMY_SECRET, USER_REF, str(NOW), "GET"
            ).upper()
        ),
    )

    assert response.status_code == 200
    assert response.headers[CABINET_VERIFIED_HEADER] == CABINET_VERSION


def test_signature_made_with_a_different_secret_is_refused():
    response = client.get(
        "/api/health", headers=_signed_headers(secret=DUMMY_OTHER_SECRET)
    )

    assert response.status_code == 403


def test_signature_is_bound_to_the_exact_user_ref():
    signature_for_other_ref = cabinet_proxy_signature(
        DUMMY_SECRET, "c" * 64, str(NOW), "GET"
    )

    response = client.get(
        "/api/health", headers=_signed_headers(signature=signature_for_other_ref)
    )

    assert response.status_code == 403


def test_signature_is_bound_to_the_uppercase_method():
    lowercase_signature = hmac.new(
        DUMMY_SECRET.encode("utf-8"),
        f"{USER_REF}|{NOW}|get".encode(),
        hashlib.sha256,
    ).hexdigest()

    response = client.get(
        "/api/health", headers=_signed_headers(signature=lowercase_signature)
    )

    assert response.status_code == 403


@pytest.mark.parametrize(
    "missing_header",
    [CABINET_USER_HEADER, CABINET_TIMESTAMP_HEADER, CABINET_SIGNATURE_HEADER],
)
def test_each_assertion_header_is_required(missing_header):
    headers = _signed_headers()
    del headers[missing_header]

    response = client.get("/api/health", headers=headers)

    assert response.status_code == 403


# ── Refusal semantics ───────────────────────────────────────────────────────


def test_invalid_marked_request_is_refused_before_routing():
    """403 rather than 404 proves the router was never reached."""
    response = client.get(
        "/definitely-not-a-route", headers=_signed_headers(signature="0" * 64)
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}


def test_refusal_is_generic_and_logs_no_assertion_values(caplog):
    bad_ref = "b" * 64
    bad_signature = "c" * 64

    with caplog.at_level("WARNING"):
        response = client.get(
            "/api/health",
            headers=_signed_headers(ref=bad_ref, signature=bad_signature),
        )

    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}
    assert response.text == '{"detail":"Forbidden"}'
    for sensitive in (DUMMY_SECRET, bad_ref, bad_signature):
        assert sensitive not in response.text
        assert sensitive not in str(response.headers)
        assert sensitive not in caplog.text


def test_client_supplied_verified_header_never_reaches_a_handler():
    """Defence in depth: the app, not the caller, owns the verified header."""
    probe = FastAPI()
    probe.middleware("http")(cabinet_proxy_guard)

    @probe.get("/echo-verified")
    async def echo_verified(request: Request):
        return {"seen": request.headers.get(CABINET_VERIFIED_HEADER)}

    probe_client = TestClient(probe)
    response = probe_client.get(
        "/echo-verified", headers={CABINET_VERIFIED_HEADER: CABINET_VERSION}
    )

    assert response.status_code == 200
    assert response.json() == {"seen": None}
    assert CABINET_VERIFIED_HEADER not in response.headers
