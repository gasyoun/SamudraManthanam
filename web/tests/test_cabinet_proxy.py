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
import re

import pytest
from app import cabinet_proxy
from app.cabinet_proxy import (
    CABINET_REQUEST_HEADER,
    CABINET_SIGNATURE_HEADER,
    CABINET_TIMESTAMP_HEADER,
    CABINET_USER_HEADER,
    CABINET_VERIFIED_HEADER,
    CABINET_VERSION,
    REFUSAL_REASONS,
    REASON_BAD_MARKER,
    REASON_BAD_SIGNATURE,
    REASON_BAD_TIMESTAMP,
    REASON_BAD_USER_REF,
    REASON_SECRET_UNCONFIGURED,
    REASON_STALE_TIMESTAMP,
    cabinet_proxy_guard,
    cabinet_proxy_signature,
    get_refusal_counts,
    reset_refusal_counts,
    verify_cabinet_proxy_request,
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
    reset_refusal_counts()
    yield
    reset_refusal_counts()


def _assert_generic_refusal(response):
    """Every refusal has one body, one non-cacheable shape, no verified header."""
    assert response.status_code == 403
    assert response.json() == {"detail": "Forbidden"}
    assert response.text == '{"detail":"Forbidden"}'
    assert response.headers["cache-control"] == "no-store"
    assert CABINET_VERIFIED_HEADER not in response.headers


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


@pytest.mark.parametrize("marker", ["v2", "", "V1", " v1", "v1 ", "v1\n"])
def test_marker_must_be_exactly_v1(marker):
    response = client.get("/api/health", headers=_signed_headers(marker=marker))

    _assert_generic_refusal(response)


def test_bad_marker_is_refused_before_routing_not_ignored():
    """A wrong marker on an unknown path is a 403, not a 404 passthrough."""
    response = client.get(
        "/definitely-not-a-route", headers=_signed_headers(marker="v2")
    )

    _assert_generic_refusal(response)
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
        "a" * 64 + "\n",
        " " + "a" * 63,
        "a" * 63 + "-",
    ],
)
def test_user_ref_must_be_canonical_64_lowercase_hex(ref):
    response = client.get("/api/health", headers=_signed_headers(ref=ref))

    _assert_generic_refusal(response)


# ── Timestamp window ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "timestamp",
    [
        "",
        "abc",
        "-1",
        "1.5",
        "+1800000000",
        " 1800000000",
        "1800000000\n",
        "9" * 13,
        str(NOW - 61),
        str(NOW + 61),
        str(NOW - 10_000),
        str(NOW + 10_000),
    ],
)
def test_timestamp_outside_window_or_not_unix_seconds_is_refused(timestamp):
    response = client.get("/api/health", headers=_signed_headers(timestamp=timestamp))

    _assert_generic_refusal(response)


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
        "0" * 64 + "\n",
        " " + "0" * 63,
        "0" * 64,  # right shape, wrong digest
    ],
)
def test_signature_must_be_a_valid_hex_hmac(signature):
    response = client.get("/api/health", headers=_signed_headers(signature=signature))

    _assert_generic_refusal(response)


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

    _assert_generic_refusal(response)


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

# ── W1 H8993: adversarial hardening pins + reason-code observability ─────────


def test_assertion_header_names_are_case_insensitive():
    """HTTP header names are case-insensitive on the wire."""
    response = client.get(
        "/api/health", headers={k.lower(): v for k, v in _signed_headers().items()}
    )

    assert response.status_code == 200
    assert response.headers[CABINET_VERIFIED_HEADER] == CABINET_VERSION
    assert response.headers["cache-control"] == "private, no-store"


def test_signature_for_one_method_is_not_valid_for_another():
    get_signature = cabinet_proxy_signature(DUMMY_SECRET, USER_REF, str(NOW), "GET")
    response = client.post(
        "/api/search",
        json={"query": "arjuna", "mode": "plain"},
        headers=_signed_headers(method="POST", signature=get_signature),
    )

    _assert_generic_refusal(response)


def test_refusal_for_each_invalid_class_is_non_cacheable_and_unmarked():
    """Cache discipline holds for every refusal, not only the closed lane."""
    cases = {
        REASON_BAD_MARKER: _signed_headers(marker="v2"),
        REASON_BAD_USER_REF: _signed_headers(ref="B" * 64),
        REASON_BAD_TIMESTAMP: _signed_headers(timestamp="not-a-timestamp"),
        REASON_STALE_TIMESTAMP: _signed_headers(timestamp=str(NOW + 61)),
        REASON_BAD_SIGNATURE: _signed_headers(signature="0" * 64),
    }
    for reason, headers in cases.items():
        reset_refusal_counts()
        response = client.get("/api/health", headers=headers)
        _assert_generic_refusal(response)
        assert get_refusal_counts()[reason] == 1
        for other, count in get_refusal_counts().items():
            if other != reason:
                assert count == 0


def test_verify_function_returns_exact_fixed_reason_for_each_failure_class():
    valid_sig = cabinet_proxy_signature(DUMMY_SECRET, USER_REF, str(NOW), "GET")

    def verify(**overrides):
        values = {
            "method": "GET",
            "user_ref": USER_REF,
            "timestamp": str(NOW),
            "signature": valid_sig,
            "secret": DUMMY_SECRET,
            "now": NOW,
        }
        values.update(overrides)
        return verify_cabinet_proxy_request(**values)

    assert verify(secret="") == REASON_SECRET_UNCONFIGURED
    assert verify(user_ref="A" * 64) == REASON_BAD_USER_REF
    assert verify(timestamp="abc") == REASON_BAD_TIMESTAMP
    assert verify(timestamp=str(NOW + 61)) == REASON_STALE_TIMESTAMP
    assert verify(timestamp=str(NOW - 61)) == REASON_STALE_TIMESTAMP
    assert verify(signature="0" * 64) == REASON_BAD_SIGNATURE
    assert verify() is None
    # Non-ASCII lookalikes cannot reach Python slice/regex acceptance either;
    # exercise them directly because HTTP header transport forbids raw Unicode.
    assert verify(user_ref="\u0430" * 64) == REASON_BAD_USER_REF
    assert verify(timestamp="\u0661\u0668\u0660\u0660\u0660\u0660\u0660\u0660\u0660\u0660") == REASON_BAD_TIMESTAMP


def test_verify_uppercases_the_method_in_the_hmac_message():
    lowercase_sig = hmac.new(
        DUMMY_SECRET.encode("utf-8"),
        f"{USER_REF}|{NOW}|get".encode(),
        hashlib.sha256,
    ).hexdigest()
    uppercase_sig = cabinet_proxy_signature(DUMMY_SECRET, USER_REF, str(NOW), "get")

    assert (
        verify_cabinet_proxy_request(
            method="get",
            user_ref=USER_REF,
            timestamp=str(NOW),
            signature=lowercase_sig,
            secret=DUMMY_SECRET,
            now=NOW,
        )
        == REASON_BAD_SIGNATURE
    )
    assert (
        verify_cabinet_proxy_request(
            method="get",
            user_ref=USER_REF,
            timestamp=str(NOW),
            signature=uppercase_sig,
            secret=DUMMY_SECRET,
            now=NOW,
        )
        is None
    )


def test_signature_comparison_uses_hmac_compare_digest(monkeypatch):
    calls = []
    real_compare_digest = hmac.compare_digest

    def spy(left, right):
        calls.append((left, right))
        return real_compare_digest(left, right)

    monkeypatch.setattr(cabinet_proxy.hmac, "compare_digest", spy)
    expected = cabinet_proxy_signature(DUMMY_SECRET, USER_REF, str(NOW), "GET")

    response = client.get("/api/health", headers=_signed_headers())

    assert response.status_code == 200
    assert calls == [(expected, expected)]


def test_refusal_log_canary_is_fixed_reason_only_and_counters_increment(caplog):
    """Dummy canary: no secret/ref/timestamp/signature ever reaches the log."""
    timestamp = str(NOW - 61)
    ref = "b" * 64
    signature = "c" * 64
    marker = "v2-canary-not-a-marker"

    with caplog.at_level("WARNING"):
        response = client.get(
            "/api/health",
            headers={
                CABINET_REQUEST_HEADER: marker,
                CABINET_USER_HEADER: ref,
                CABINET_TIMESTAMP_HEADER: timestamp,
                CABINET_SIGNATURE_HEADER: signature,
            },
        )

    _assert_generic_refusal(response)
    logged = re.findall(r"cabinet proxy request refused: (\S+)", caplog.text)
    assert logged == [REASON_BAD_MARKER]
    assert set(REFUSAL_REASONS) >= set(logged)
    assert get_refusal_counts()[REASON_BAD_MARKER] == 1
    for sensitive in (DUMMY_SECRET, marker, ref, timestamp, signature):
        assert sensitive not in caplog.text
        assert sensitive not in response.text
        assert sensitive not in str(response.headers)


def test_stale_future_timestamp_logs_only_stale_reason_without_values(caplog):
    timestamp = str(NOW + 61)
    ref = "d" * 64
    signature = cabinet_proxy_signature(DUMMY_SECRET, ref, timestamp, "GET")

    with caplog.at_level("WARNING"):
        response = client.get(
            "/api/health",
            headers=_signed_headers(
                ref=ref, timestamp=timestamp, signature=signature
            ),
        )

    _assert_generic_refusal(response)
    logged = re.findall(r"cabinet proxy request refused: (\S+)", caplog.text)
    assert logged == [REASON_STALE_TIMESTAMP]
    assert get_refusal_counts()[REASON_STALE_TIMESTAMP] == 1
    for sensitive in (DUMMY_SECRET, ref, timestamp, signature):
        assert sensitive not in caplog.text


def test_closed_lane_logs_secret_unconfigured_without_assertion_values(
    monkeypatch, caplog
):
    monkeypatch.setattr(settings, "SAMUDRA_PROXY_SECRET", "")
    ref = "e" * 64
    timestamp = str(NOW)
    signature = cabinet_proxy_signature(DUMMY_SECRET, ref, timestamp, "GET")

    with caplog.at_level("WARNING"):
        response = client.get(
            "/api/health",
            headers=_signed_headers(
                ref=ref, timestamp=timestamp, signature=signature
            ),
        )

    _assert_generic_refusal(response)
    logged = re.findall(r"cabinet proxy request refused: (\S+)", caplog.text)
    assert logged == [REASON_SECRET_UNCONFIGURED]
    assert get_refusal_counts()[REASON_SECRET_UNCONFIGURED] == 1
    for sensitive in (DUMMY_SECRET, ref, timestamp, signature):
        assert sensitive not in caplog.text


def test_refusal_counts_snapshot_is_fixed_keys_and_immutable():
    snapshot = get_refusal_counts()
    assert snapshot == {reason: 0 for reason in REFUSAL_REASONS}
    snapshot[REASON_BAD_MARKER] = 999
    assert get_refusal_counts()[REASON_BAD_MARKER] == 0


def _probe_app():
    probe = FastAPI()
    probe.middleware("http")(cabinet_proxy_guard)
    hits = []

    @probe.get("/probe")
    async def probe_route(request: Request):
        hits.append("ran")
        return {"seen_verified": request.headers.get(CABINET_VERIFIED_HEADER)}

    return probe, hits


def test_closed_lane_refuses_marked_before_handler_and_unmarked_routes(monkeypatch):
    monkeypatch.setattr(settings, "SAMUDRA_PROXY_SECRET", "")
    probe, hits = _probe_app()
    probe_client = TestClient(probe)

    marked = probe_client.get("/probe", headers=_signed_headers())
    _assert_generic_refusal(marked)
    assert hits == []

    unmarked = probe_client.get("/probe")
    assert unmarked.status_code == 200
    assert unmarked.json() == {"seen_verified": None}
    assert CABINET_VERIFIED_HEADER not in unmarked.headers
    assert "cache-control" not in unmarked.headers
    assert hits == ["ran"]


@pytest.mark.parametrize(
    "headers_factory",
    [
        lambda: _signed_headers(marker="v2"),
        lambda: _signed_headers(ref="B" * 64),
        lambda: _signed_headers(timestamp="abc"),
        lambda: _signed_headers(timestamp=str(NOW + 61)),
        lambda: _signed_headers(signature="0" * 64),
    ],
)
def test_every_invalid_marked_class_is_refused_before_any_handler_runs(
    headers_factory,
):
    probe, hits = _probe_app()
    probe_client = TestClient(probe)

    response = probe_client.get("/probe", headers=headers_factory())

    _assert_generic_refusal(response)
    assert hits == []


def test_valid_marked_request_reaches_handler_with_client_verified_header_stripped():
    probe, hits = _probe_app()
    probe_client = TestClient(probe)

    headers = _signed_headers()
    headers[CABINET_VERIFIED_HEADER] = "client-forged"
    response = probe_client.get("/probe", headers=headers)

    assert response.status_code == 200
    assert response.json() == {"seen_verified": None}
    assert response.headers.get_list(CABINET_VERIFIED_HEADER) == [CABINET_VERSION]
    assert response.headers["cache-control"] == "private, no-store"
    assert hits == ["ran"]
