# ARCHITECTURE — SamudraManthanam signed-requests hardening

_Created: 14-12-2026 · Last updated: 14-12-2026_

_Dr. Mārcis Gasūns_

Companion to
[PLAN_SamudraManthanam_SIGNED_REQUESTS_HARDENING_2026-12.md](https://github.com/gasyoun/SamudraManthanam/blob/main/docs/PLAN_SamudraManthanam_SIGNED_REQUESTS_HARDENING_2026-12.md).

## Surfaces in scope

- Receiving gate (`web/app/cabinet_proxy.py`, H8790/#472): Systema cabinet
  reverse-proxy assertions. Marker `X-Systema-Cabinet-Request: v1` (any other
  value refused, not ignored), `X-Systema-User-Id` exactly 64 lowercase hex,
  `X-Systema-Proxy-Timestamp` within ±60 s (future outside the window refused
  like old), `X-Systema-Proxy-Sig` 64-hex HMAC-SHA256 over
  `ref|timestamp|METHOD` keyed by `SAMUDRA_PROXY_SECRET`, compared with
  `hmac.compare_digest`.
- Refusal/acceptance behaviour (contract §6): any invalid marked request →
  one generic non-cacheable `403 {"detail": "Forbidden"}` before routing;
  refusal log carries a fixed reason code only (never secret, user ref,
  timestamp, or signature). Verified → `X-Systema-Cabinet-Verified: v1` with
  `Cache-Control: private, no-store`, no session/route/capability change;
  client-supplied verified header stripped pre-routing. Secret unset → the
  marked lane is closed (every marked request 403), public surface unaffected.
- Wiring: gate applied in `web/app/main.py` (verified-request gate), settings
  in `web/app/settings.py`; focused tests `web/tests/test_cabinet_proxy.py`.

## Invariants

- Zero capability is the design, not a missing feature: path binding is
  deliberately absent from the HMAC message (the gate grants nothing, so
  there is nothing to bind); replay is bounded by the 60 s window.
- The marker is a claim, trusted only when every field verifies — a request
  with no marker is an ordinary public request with no trusted identity.
- Wave 1 changes no capability semantics: it proves the shipped invariants
  under adversarial variation and adds refusal observability (reason-code
  counts have no secret/user material to leak).
- Tests use dummy secrets only; production secret values never appear in
  fixtures, logs, or the diff.
