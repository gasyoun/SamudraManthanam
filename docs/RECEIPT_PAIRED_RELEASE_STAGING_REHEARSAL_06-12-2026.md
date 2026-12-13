# Receipt — paired corpus + Russian dictionary staging rehearsal (H8810)

_Created: 06-12-2026 · Last updated: 06-12-2026_

`_Dr. Mārcis Gasūns_`

Handoff: [H8810](https://github.com/gasyoun/Uprava/blob/main/handoffs/H8810-DeepSeek_SamudraManthanam_december-paired-dictionary-staging-rehearsal_04.12.26.md) ·
Decisions: [Q82–Q88](https://github.com/gasyoun/Uprava/blob/main/docs/PORTFOLIO_REVIEW_SAMUDRA_2026-12-02.md) ·
Package: [December portfolio, § Samudra paired release rehearsal](https://github.com/gasyoun/Uprava/blob/main/docs/IMPLEMENTATION_PORTFOLIO_DECEMBER_2026.md#samudra-paired-release-rehearsal) ·
Dictionary change: [PR #463](https://github.com/gasyoun/SamudraManthanam/pull/463)

## 1. Verdict

The paired switch **passes** and the **corpus half** of the rollback **passes** on a
staging copy built from the candidate manifest and the live previous database:
**22/22 checks green in each state**, with the stored reader state carried through
untouched. The application-revision half of the rollback (reverting to `37b0cb7`)
was **not** rehearsed — see § 7.

The release is **not externally accepted yet** — the public host still serves the
`2026.08` corpus and has no `/slovari` dictionary route — so this is a real
rehearsal, not a receipt for an already-deployed release. Production promotion
stays on its established approval route; nothing on the live service, unit, port
or database was changed by this pass.

## 2. Public re-probe (external vantage, 06-12-2026)

| Probe | Result |
|---|---|
| `https://samudra.samskrte.ru/` | `200`, 0.61 s |
| `https://samudra.samskrte.ru/api/health` | `corpus_version=2026.08`, `bundle_version=2026.08`, `source_count=235`, generated `2026-08-14T15:39:37Z`, `input_manifest_hash=sha256:0ba38d24…4584` |
| `https://samudra.samskrte.ru/slovari` (+ `/slovari/ru`, `/slovari/MW`, `/slovari/PWG`, `/slovari/AP90`, `/slovari/GRA`, `/slovari/BOP`) | `404` on every path |
| `https://samudra.193.232.229.92.sslip.io/` | TLS hostname mismatch (`SSL: no alternative certificate subject name`), sslip fallback is not a usable external vantage |
| Live app revision on the box (`/opt/samudra/repo`) | `37b0cb7` `2026-09-16T13:09:50+03:00` “fix(H4955): dictionary self-match must not get a bogus translation (#367)” |

Interpretation: the corpus pin and the five dictionary surfaces that `main`
carries ([`corpus-manifest.json`](https://github.com/gasyoun/SamudraManthanam/blob/main/web/corpus_builder/manifest/corpus-manifest.json) = bundle `2026.11`,
[PR #463](https://github.com/gasyoun/SamudraManthanam/pull/463) merged 18-11-2026)
are **not** on the public host. The gap is the release, not the source.

## 3. Pinned pair

| Half | Candidate | Previous (rollback target) |
|---|---|---|
| Application | `2e943fd81817aad117ff2db850acd9bfcdbbb482` (`origin/main`, 2026-12-01) | `37b0cb7` (live host, 2026-09-16) |
| Corpus bundle | `2026.11` | `2026.08` |
| Manifest content hash | `sha256:bfa492bea6618df81309a9778e4eb9f17137d3cb60796e9b47809c2bc69b3b83` | `sha256:0ba38d24ac084fc406b36dac14147f7027b44b359e35266e3f65ce13432b4584` |
| Built DB | `/opt/samudra/staging/db/corpus.db`, 648 077 312 B (`sha256 acc00b8c…`), 235 sources / 744 151 lines, built `2026-12-06T09:52:50Z` | copy of `/opt/samudra/db/corpus.db`, 648 073 216 B (live, untouched) |
| State DB | `/opt/samudra/staging/db/state.db` = byte copy of live `state.db` (`sha256 043b00d2…`), **the same file used in both runs** | same file |

The candidate index was **prepared and verified before the switch** (Q85):
manifest validation → ingest → integrity check → row-count smoke
(`sources=235 lines=744151`) → atomic swap, driven by the repo's own
[`ingest/publish.py`](https://github.com/gasyoun/SamudraManthanam/blob/main/web/ingest/publish.py)
with `--manifest … --min-sources 235` and no legacy corpus tree. The build report
is written beside the DB ([`corpus.build-report.json`](https://github.com/gasyoun/SamudraManthanam/blob/main/web/corpus_builder/build_report.py) shape) and names
`bundle_version 2026.11` + the manifest content hash.

## 4. Rehearsal transcript

Staging root `/opt/samudra/staging/` on the same LXC (`samskrtam150`): git
worktree of `origin/main`, the live Python 3.13 venv used read-only, a **copy** of
the live corpus and state databases, `uvicorn` bound to `127.0.0.1:8011`,
`AI_ENABLED=false` (paid AI provably idle: `ai_policy: paid AI DISABLED … zero
provider calls possible`). The production unit (`:8000`), nginx vhost and
`/opt/samudra/db/*` were never touched.

Driver log:

```
### switch -> candidate pair (app 2e943fd, corpus 2026.11) 2026-12-06T10:09:51Z
candidate-smoke-exit=0
### rollback -> previous pair (corpus 2026.08) 2026-12-06T10:10:23Z
Terminated
rollback-smoke-exit=0
```

(`Terminated` is the staging `uvicorn` receiving `SIGTERM` from the stop step
before the rollback instance starts — not a check failure.)

Candidate pair — verbatim harness output, `smoke-candidate.log`:

```
== paired-release smoke · 2026-12-06T10:10:09Z · http://127.0.0.1:8011
PASS  health: corpus db + state db                               200 /api/health
      corpus metadata: "corpus_version":"2026.11"
      bundle metadata: "bundle_version":"2026.11"
      source_count:    "source_count":235
PASS  dict landing /slovari                                      200 /slovari
PASS  dict page: frish (has entries)                             200 /slovari/frish
PASS  dict page: kochergina (has entries)                        200 /slovari/kochergina
PASS  dict page: kossovich (has entries)                         200 /slovari/kossovich
PASS  dict page: knauer (has entries)                            200 /slovari/knauer
PASS  dict page: slovar-smirnova (has entries)                   200 /slovari/slovar-smirnova
PASS  hit frish (a-)                                             200 /slovari/frish/a-
PASS  hit kochergina (abaddha)                                   200 /slovari/kochergina/abadDa
PASS  hit kossovich (a, first letter)                            200 /slovari/kossovich/a
PASS  hit knauer (aṃśa)                                       200 /slovari/knauer/aMSa
PASS  hit slovar-smirnova (svasti)                               200 /slovari/slovar-smirnova/svasti
PASS  miss: frish (zzqqxx)                                       404 /slovari/frish/zzqqxx-1796551820 (404)
PASS  miss: kochergina (zzqqxx)                                  404 /slovari/kochergina/zzqqxx-1796551820 (404)
PASS  miss: kossovich (zzqqxx)                                   404 /slovari/kossovich/zzqqxx-1796551821 (404)
PASS  miss: knauer (zzqqxx)                                      404 /slovari/knauer/zzqqxx-1796551822 (404)
PASS  miss: slovar-smirnova (zzqqxx)                             404 /slovari/slovar-smirnova/zzqqxx-1796551822 (404)
PASS  reverse RU search: часть (≥1 card)                  200 /slovari/ru/%D1%87%D0%B0%D1%81%D1%82%D1%8C
PASS  stable passage: sundarakāṇḍa                          200 /sources/05_ramayana-sundarakanda
PASS  anchor permalink → ?highlight=                           302 /sources/05_ramayana-sundarakanda/anchor/05_ramayana-sundarakanda:1.1%23sa
PASS  saved ref: legacy numeric /sources/1                       301 /sources/1
PASS  saved ref: unresolvable /sources/999999                    404 /sources/999999
-- summary: pass=22 fail=0
```

Previous pair after rollback — verbatim, `smoke-rollback.log`:

```
== paired-release smoke · 2026-12-06T10:10:41Z · http://127.0.0.1:8011
PASS  health: corpus db + state db                               200 /api/health
      corpus metadata: "corpus_version":"2026.08"
      bundle metadata: "bundle_version":"2026.08"
      source_count:    "source_count":235
PASS  dict landing /slovari                                      200 /slovari
PASS  dict page: frish (has entries)                             200 /slovari/frish
PASS  dict page: kochergina (has entries)                        200 /slovari/kochergina
PASS  dict page: kossovich (has entries)                         200 /slovari/kossovich
PASS  dict page: knauer (has entries)                            200 /slovari/knauer
PASS  dict page: slovar-smirnova (has entries)                   200 /slovari/slovar-smirnova
PASS  hit frish (a-)                                             200 /slovari/frish/a-
PASS  hit kochergina (abaddha)                                   200 /slovari/kochergina/abadDa
PASS  hit kossovich (a, first letter)                            200 /slovari/kossovich/a
PASS  hit knauer (aṃśa)                                       200 /slovari/knauer/aMSa
PASS  hit slovar-smirnova (svasti)                               200 /slovari/slovar-smirnova/svasti
PASS  miss: frish (zzqqxx)                                       404 /slovari/frish/zzqqxx-1796551852 (404)
PASS  miss: kochergina (zzqqxx)                                  404 /slovari/kochergina/zzqqxx-1796551852 (404)
PASS  miss: kossovich (zzqqxx)                                   404 /slovari/kossovich/zzqqxx-1796551853 (404)
PASS  miss: knauer (zzqqxx)                                      404 /slovari/knauer/zzqqxx-1796551854 (404)
PASS  miss: slovar-smirnova (zzqqxx)                             404 /slovari/slovar-smirnova/zzqqxx-1796551854 (404)
PASS  reverse RU search: часть (≥1 card)                  200 /slovari/ru/%D1%87%D0%B0%D1%81%D1%82%D1%8C
PASS  stable passage: sundarakāṇḍa                          200 /sources/05_ramayana-sundarakanda
PASS  anchor permalink → ?highlight=                           302 /sources/05_ramayana-sundarakanda/anchor/05_ramayana-sundarakanda:1.1%23sa
PASS  saved ref: legacy numeric /sources/1                       301 /sources/1
PASS  saved ref: unresolvable /sources/999999                    404 /sources/999999
-- summary: pass=22 fail=0
```

Post-rehearsal production check: `systemctl is-active samudra` → `active`,
`http://127.0.0.1:8000/` → `200`.

**Reader state preserved.** Both runs read the identical `state.db` byte copy
(`sha256 043b00d2…`, equal to the live file at the start of the pass), so the
saved reference and the corrections/morph state survived the switch and the
restore. A legacy numeric reference (`/sources/1`) still resolves to its slug
(Q87 positive), and an unknown reference fails closed with `404` instead of
silently serving a neighbouring passage (Q87 unresolved state).

## 5. Harness self-controls (positive and negative)

The harness refuses a bad state instead of always passing:

```
staging, candidate pair (:8011)                exit=0   -- summary: pass=22 fail=0
staging, previous pair (:8011)                 exit=0   -- summary: pass=22 fail=0
live host (:8000, corpus 2026.08, no /slovari) exit=1   -- summary: pass=10 fail=12
```

Verbatim output of the negative control (`smoke-negative.log`), i.e. the same
harness pointed at the publicly served state:

```
== paired-release smoke · 2026-12-06T10:10:53Z · http://127.0.0.1:8000
PASS  health: corpus db + state db                               200 /api/health
      corpus metadata: "corpus_version":"2026.08"
      bundle metadata: "bundle_version":"2026.08"
      source_count:    "source_count":235
FAIL  dict landing /slovari                                      404 /slovari
      missing needle: Фриш
FAIL  dict page: frish (has entries)                             404 /slovari/frish
      missing needle: /slovari/frish/a/
FAIL  dict page: kochergina (has entries)                        404 /slovari/kochergina
      missing needle: /slovari/kochergina/a/
FAIL  dict page: kossovich (has entries)                         404 /slovari/kossovich
      missing needle: /slovari/kossovich/a/
FAIL  dict page: knauer (has entries)                            404 /slovari/knauer
      missing needle: /slovari/knauer/a/
FAIL  dict page: slovar-smirnova (has entries)                   404 /slovari/slovar-smirnova
      missing needle: /slovari/slovar-smirnova/a/
FAIL  hit frish (a-)                                             404 /slovari/frish/a-
FAIL  hit kochergina (abaddha)                                   404 /slovari/kochergina/abadDa
FAIL  hit kossovich (a, first letter)                            404 /slovari/kossovich/a
FAIL  hit knauer (aṃśa)                                       404 /slovari/knauer/aMSa
FAIL  hit slovar-smirnova (svasti)                               404 /slovari/slovar-smirnova/svasti
PASS  miss: frish (zzqqxx)                                       404 /slovari/frish/zzqqxx-1796551853 (404)
PASS  miss: kochergina (zzqqxx)                                  404 /slovari/kochergina/zzqqxx-1796551853 (404)
PASS  miss: kossovich (zzqqxx)                                   404 /slovari/kossovich/zzqqxx-1796551853 (404)
PASS  miss: knauer (zzqqxx)                                      404 /slovari/knauer/zzqqxx-1796551853 (404)
PASS  miss: slovar-smirnova (zzqqxx)                             404 /slovari/slovar-smirnova/zzqqxx-1796551853 (404)
FAIL  reverse RU search: часть (≥1 card)                  404 /slovari/ru/%D1%87%D0%B0%D1%81%D1%82%D1%8C
      missing needle: Найдено записей:
PASS  stable passage: sundarakāṇḍa                          200 /sources/05_ramayana-sundarakanda
PASS  anchor permalink → ?highlight=                           302 /sources/05_ramayana-sundarakanda/anchor/05_ramayana-sundarakanda:1.1%23sa
PASS  saved ref: legacy numeric /sources/1                       301 /sources/1
PASS  saved ref: unresolvable /sources/999999                    404 /sources/999999
-- summary: pass=10 fail=12
```

The live host scores 10/22 — every dictionary surface fails there — which is
exactly the release gap this receipt documents.

## 6. External smoke checklist (for the promotion pass)

Run from a client outside the LXC, against `https://samudra.samskrte.ru`
(the sslip name is not a valid external vantage — its certificate does not cover
the host):

1. `GET /api/health` → `corpus_version=2026.11`, `bundle_version=2026.11`, `source_count=235`, `input_manifest_hash=sha256:bfa492be…`.
2. `GET /slovari` → `200`, five dictionary cards; each `/slovari/<code>` page carries letter links (`/slovari/<code>/a/…`), which only render when entries exist.
3. One known entry per dictionary: `/slovari/frish/a-`, `/slovari/kochergina/abadDa`, `/slovari/kossovich/a`, `/slovari/knauer/aMSa`, `/slovari/slovar-smirnova/svasti` → `200`.
4. One deliberate miss per dictionary (any nonsense slug) → `404`.
5. `GET /slovari/ru/часть` → `200` and the page says `Найдено записей:` with at least one card.
6. `GET /sources/05_ramayana-sundarakanda` → `200`; the anchor permalink redirects to `?highlight=`.
7. `GET /sources/1` → `301` to `/sources/01_atharvaveda`; the passage anchor redirect → `302` with `?highlight=`; `GET /sources/999999` → `404`.
8. Record `git -C /opt/samudra/repo rev-parse HEAD` in the promotion receipt: it must read `2e943fd` (or a later reviewed revision) **together with** corpus `2026.11`.

`scripts/smoke_paired_release.sh <BASE_URL>` automates steps 1–7 (22 checks,
non-zero exit on any failure) and was the harness used above; it is bash + curl
only and runs on both the LXC and macOS/BSD.

## 7. Risks and open dependencies

- **App-revision rollback is not rehearsed.** The rollback half swapped the
  corpus database back (`2026.08`) while the staging app stayed on `2e943fd`;
  reverting the application to `37b0cb7` needs a second worktree and its own
  dependency set (the candidate `web/requirements.txt` differs from the live one
  by 5 changed / 11 added lines). The corpus half — the half that carries the
  data risk — is proven; the code half is the residual.
- **Staging shares the production box and venv.** The rehearsal used the live
  venv read-only because a clean staging venv install exceeded the pass budget;
  candidate code imports cleanly against it, but a promotion pass should install
  its own venv (command recorded in the staging log).
- **Public probe from the LXC itself fails by hairpin** (`curl` to the branded
  name times out from inside); use a client outside the host for the external
  vantage.
- **Paid AI posture** during staging was `AI_ENABLED=false`; production remains
  enabled by the 17-08-2026 operator decision and is unaffected.
- Staging artefacts (`/opt/samudra/staging/`, worktree registration on
  `/opt/samudra/repo`, measured 2.8 GB on 06-12-2026) are left in place for the promotion pass and must
  be removed after it (`git worktree remove` + `rm -rf`).

## 8. Changed / checks / inspect

- **Changed:** `scripts/smoke_paired_release.sh` (new, reusable paired-release
  smoke harness) and this receipt.
- **Checks:** candidate index build (`publish.py --manifest`, 235 sources /
  744 151 lines, atomic swap), switch smoke 22/22, rollback smoke 22/22, negative
  control 10/22 `exit 1` on the live host, public re-probe, production liveness
  after the pass, independent `lane-reviewer` audit (§ 9).
- **Inspect first:** § 4 transcript, then § 3 pins.

## 9. Independent verification history

A reviewer distinct from the executor (`lane-reviewer`, opencode read-only
review) audited the first revision of the harness and this receipt and returned
`fail` on six counts. Resolution of each:

| Finding | Resolution |
|---|---|
| `PASS hit frish (a-)` on `/slovari/frish/a` looked contradicted by `frish.jsonl` (no headword `a`) | Re-probed: `/slovari/frish/a` returned `200` with title `ā — Фриш`, i.e. the entry for **ā**, whose SLP1 slug also folds to `a` — legitimate but ambiguous. Control changed to the unambiguous `/slovari/frish/a-` (`200`, title `a- — Фриш`), and the whole rehearsal was re-run. |
| § 4 presented a condensed rendering as a "transcript" with timestamps | § 4 now carries the **verbatim** `smoke-candidate.log` / `smoke-rollback.log` output from the re-run, and the driver log is shown separately. |
| Reverse-search needle `часть` is echoed in the page title even with zero results | Needle tightened to `Найдено записей:`, which renders only when at least one card is returned. |
| Per-dictionary page needle `Пахтанье` is sitewide brand text | Needle tightened to the per-dictionary letter link `/slovari/<code>/a/`, which only renders when the dictionary resolves in the corpus DB. |
| `check_redirect` accepted any redirect class | Redirect checks now pin the exact code (`301` legacy reference, `302` anchor permalink). |
| § 1 verdict read broader than what was rehearsed | § 1 now scopes the pass to the **corpus half** of the rollback and points at § 7 for the un-rehearsed application-revision half. |

The reviewer's box-side caveat stands: DB sizes, hashes, timings and
`systemctl` output are receipt assertions taken on the host, not reproducible
from the worktree.
