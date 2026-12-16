# ROADMAP — SamudraManthanam (2026-12 window)

_Created: 14-12-2026 · Last updated: 16-12-2026_

_Dr. Mārcis Gasūns_

Programme view for the December 2026 `/ask-batch` tranche 2. Index:
[PLAN_SamudraManthanam_SIGNED_REQUESTS_HARDENING_2026-12.md](https://github.com/gasyoun/SamudraManthanam/blob/main/docs/PLAN_SamudraManthanam_SIGNED_REQUESTS_HARDENING_2026-12.md).

| Wave | Content | Gate / trigger | State |
|---|---|---|---|
| W1 | Signed-request gate verify/harden (H8790 surface) + `.ai_state` truth-pass (S-F1, S-F2) | Verify refusal paths and cache invariants without granting any capability | 🟡 Verification pending |
| W2 | Capability-bearing signed grant bridge (scholar tier) | separate human-gated wave (S-F1) | ⏸ human-gated |
| Exec | H3552 risk-ranked review (S-F4) | Review and inactive gate design merged in [#337](https://github.com/gasyoun/SamudraManthanam/pull/337); a completed review does not activate that gate | ✅ Executed 28-08-2026 |
| Human | W5 НКРЯ outreach letters sent by MG (S-F3); agent follow-up after | MG sends (package voted 10/10) | ⏸ human step |

Background facts the roadmap assumes (measured November–December 2026, see
[.ai_state.md](https://github.com/gasyoun/SamudraManthanam/blob/main/.ai_state.md)
and [`web/IDENTITY_TRUST_CONTRACT.md`](https://github.com/gasyoun/SamudraManthanam/blob/main/web/IDENTITY_TRUST_CONTRACT.md) §6):
signed-request verification from the Systema cabinet shipped 10-12-2026
(#472); the verified assertion grants no session/capability by design;
`SAMUDRA_PROXY_SECRET` unset closes the marked lane (403) while the public
surface stays open; `.ai_state.md` queue body stale since 10-11-2026.
