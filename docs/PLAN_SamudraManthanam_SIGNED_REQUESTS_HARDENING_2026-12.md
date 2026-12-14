# PLAN — SamudraManthanam signed-requests hardening (2026-12)

_Created: 14-12-2026 · Last updated: 14-12-2026_

_Dr. Mārcis Gasūns_

Staged by `/ask-batch` (December 2026 window, tranche 2) — see the staging manifest
[ASK_BATCH_STAGING_2026-12.md](https://github.com/gasyoun/Uprava/blob/main/ASK_BATCH_STAGING_2026-12.md)
in Uprava. **Nothing in this plan executes until a queued handoff is launched.**
Prior-art consumed, not rebuilt: the signed-request receiver shipped 10-12-2026
([#472](https://github.com/gasyoun/SamudraManthanam/pull/472), H8790) —
[`web/app/cabinet_proxy.py`](https://github.com/gasyoun/SamudraManthanam/blob/main/web/app/cabinet_proxy.py)
receiving side, contract in
[`web/IDENTITY_TRUST_CONTRACT.md`](https://github.com/gasyoun/SamudraManthanam/blob/main/web/IDENTITY_TRUST_CONTRACT.md) §6,
tests in `web/tests/test_cabinet_proxy.py`. December also landed the paired
corpus + Russian dictionary staging rehearsal receipt (H8810, #473) and fleet
scorecard hardening (#466).

## Layer documents

- [ROADMAP_SamudraManthanam_2026-12.md](https://github.com/gasyoun/SamudraManthanam/blob/main/docs/ROADMAP_SamudraManthanam_2026-12.md) — waves and gates
- [ARCHITECTURE_SamudraManthanam_SIGNED_REQUESTS_HARDENING.md](https://github.com/gasyoun/SamudraManthanam/blob/main/docs/ARCHITECTURE_SamudraManthanam_SIGNED_REQUESTS_HARDENING.md) — the zero-capability gate, hardening surface
- [IMPLEMENTATION_SamudraManthanam_SIGNED_REQUESTS_HARDENING.md](https://github.com/gasyoun/SamudraManthanam/blob/main/docs/IMPLEMENTATION_SamudraManthanam_SIGNED_REQUESTS_HARDENING.md) — wave steps per handoff
- [VERIFICATION_SamudraManthanam_SIGNED_REQUESTS_HARDENING.md](https://github.com/gasyoun/SamudraManthanam/blob/main/docs/VERIFICATION_SamudraManthanam_SIGNED_REQUESTS_HARDENING.md) — tests, probes, acceptance

## Decisions taken

| # | Decision | Source |
|---|---|---|
| S-F1 | Wave 1 is verify/harden only: the zero-capability stance of the shipped gate stays (a verified assertion grants no session, private route, extra data, or elevated capability); the capability-bearing signed grant bridge (scholar-tier spec exists) is deferred as a separate human-gated wave | MG ruling, interactive tranche-2 R2, 14-12-2026 |
| S-F2 | The `.ai_state.md` queue truth-pass (queue body stale since 10-11-2026; only the header was sweep-refreshed) is bundled into wave 1 | `(default, not separately ruled)` |
| S-F3 | W5 НКРЯ outreach letters are a human MG step (showcase-bib package voted 10/10, ready); the plan records them and scopes agent work to follow-up only | `(default, not separately ruled)` |
| S-F4 | H3552 (30-day risk-ranked review + independent gate design) already exists queued — it is an execution candidate for the fleet lane, never re-minted by this plan | `(default, not separately ruled)` |

## Wave 1 (queued handoffs)

| Handoff slug | Model tier | Deliverable |
|---|---|---|
| `samudramathanam-signed-requests-hardening` | DeepSeek (medium) | Adversarial verify/harden of the H8790 gate (edge-case tests, refusal observability by reason code, cache/header invariants) + S-F2 `.ai_state` truth-pass; zero capability change |

Later waves (not minted by this batch): the capability-bearing signed grant
bridge (human-gated, spec in `docs/SPEC_SAMUDRA_SCHOLAR_TIER_PAID_CAPABILITY_2026.md`);
execution of the already-queued H3552 (S-F4); W5 letter follow-ups after the
human sends (S-F3).

## Autonomy contract

- Scope fence: hardening only. No session minting, no private-route or
  capability grant, no path-binding redesign of the HMAC message — the shipped
  contract (§6) is the spec; wave 1 proves it holds under adversarial input.
- Stop policy: stop and report when a hardening step needs the grant bridge, a
  secret-management change, or a prod deploy decision; stop when a focused test
  goes red outside the diff. Secrets are never logged, echoed, or committed —
  tests use dummy secrets only (the shipped test discipline).
- Ambiguity policy: where the contract §6 text and the code could differ, the
  contract governs and the diff aligns code/tests to it; ambiguity never
  resolves toward granting capability.
- Every wave lands by PR with the web test suite green (`pytest -m "not corpus"`).

## Open @DECIDE

None.

_Dr. Mārcis Gasūns_
