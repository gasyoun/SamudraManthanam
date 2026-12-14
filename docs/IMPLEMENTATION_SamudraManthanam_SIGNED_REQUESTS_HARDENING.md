# IMPLEMENTATION — SamudraManthanam signed-requests hardening

_Created: 14-12-2026 · Last updated: 14-12-2026_

_Dr. Mārcis Gasūns_

Companion to
[PLAN_SamudraManthanam_SIGNED_REQUESTS_HARDENING_2026-12.md](https://github.com/gasyoun/SamudraManthanam/blob/main/docs/PLAN_SamudraManthanam_SIGNED_REQUESTS_HARDENING_2026-12.md).

## W1 — verify/harden the H8790 gate (DeepSeek, medium)

1. Adversarial test pass over `web/tests/test_cabinet_proxy.py` against
   contract §6, adding only missing edge cases: non-`v1` marker refused (not
   ignored); future timestamp outside ±60 s refused symmetrically; malformed
   user-id lengths/cases; hex-case insensitivity of the digest value;
   method upper-casing in the HMAC message; timestamp used verbatim.
2. Cache invariants: verified response carries `Cache-Control: private,
   no-store`; refusal 403 is non-cacheable; a client-supplied
   `X-Systema-Cabinet-Verified` header is stripped before routing and never
   trusted.
3. Closed-lane behaviour: with `SAMUDRA_PROXY_SECRET` unset/empty, every
   marked request gets the generic 403 and no handler runs; unmarked public
   routing is byte-identical to before the gate.
4. Refusal observability: reason-code counts (fixed codes only — bad marker,
   bad user-id shape, stale/future timestamp, bad signature, lane closed)
   exposed for ops; assert in tests that no secret, user ref, timestamp, or
   signature value can appear in a log line (dummy-secret canary).
5. S-F2 bundled truth-pass: rewrite the stale `.ai_state.md` queue body
   (stale since 10-11-2026) to December truth (gate shipped #472, H8810
   receipt, H3552 queued, W5 letters human step). Facts only.
6. Any code change stays inside the gate module/tests; if hardening appears
   to need capability semantics, stop (autonomy contract) — that is the
   human-gated W2, not this wave.

## Out of scope for wave 1

The capability-bearing grant bridge and scholar-tier entitlement (W2,
human-gated); H3552 execution (already queued, S-F4); W5 letters (human,
S-F3); corpus/ingest surfaces.
