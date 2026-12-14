# VERIFICATION — SamudraManthanam signed-requests hardening

_Created: 14-12-2026 · Last updated: 14-12-2026_

_Dr. Mārcis Gasūns_

Companion to
[PLAN_SamudraManthanam_SIGNED_REQUESTS_HARDENING_2026-12.md](https://github.com/gasyoun/SamudraManthanam/blob/main/docs/PLAN_SamudraManthanam_SIGNED_REQUESTS_HARDENING_2026-12.md).

## Automated checks

- Focused: `tests/test_cabinet_proxy.py` (from `web/`, `PYTHONPATH=.`) —
  shipped classes plus the W1 adversarial edge cases; dummy secrets only.
- Suite: `python -m pytest -m "not corpus"` from `web/` — green; public
  (unmarked) routing behaviour unchanged by the gate (existing route tests
  are the pin).
- Canary asserts: refusal log lines contain fixed reason codes only — a
  dummy secret/user-ref/timestamp planted in requests never appears in
  captured logs; verified responses carry `private, no-store`; refusal 403
  is non-cacheable; client-supplied verified header is stripped.
- Closed-lane test: empty `SAMUDRA_PROXY_SECRET` → marked requests 403
  pre-routing (no handler invocation observable), unmarked requests route.

## Acceptance

- All §6 contract rows have a passing test (marker, user-id shape, ±60 s
  window both directions, HMAC message with verbatim timestamp + uppercased
  method, generic pre-routing 403, response marker discipline).
- Zero capability delta: diff touches only the gate module, its tests, and
  the `.ai_state` truth-pass; no session/route/entitlement code changes.
- Any stop condition from the autonomy contract produces a report naming the
  blocking evidence, and the wave halts there.
