# CLAUDE.md

_Parallel Sanskrit–Russian corpus search platform: FastAPI + SQLite FTS5 web app (`web/`) and legacy Lazarus/Free Pascal Windows desktop client (`PO.EXE`)._

- Org conventions: [`../CLAUDE.md`](https://github.com/gasyoun/github-spine/blob/main/CLAUDE.md)
- Encodings / corpus data: [Sanskrit context primer](https://github.com/gasyoun/github-spine/blob/main/SANSKRIT_CONTEXT_PRIMER.md)
- Reading-order & doc map: [`DOCUMENTATION_INDEX.md`](https://github.com/gasyoun/SamudraManthanam/blob/main/DOCUMENTATION_INDEX.md)
- Agent skills / issues / labels / domain: [`AGENTS.md`](https://github.com/gasyoun/SamudraManthanam/blob/main/AGENTS.md)
- Memory store: [`.claude/projects/SamudraManthanam/memory/`](https://github.com/gasyoun/SamudraManthanam/tree/main/.claude/projects/SamudraManthanam/memory)

## Run & test

```powershell
cd web
python -m uvicorn app.main:app --reload
$env:PYTHONPATH="."; python -m pytest -m "not corpus"
$env:PYTHONPATH="."; $env:USE_REAL_CORPUS="1"; python -m pytest -m "corpus"
```

- Search DB build: `./build-web-db.ps1` · Corpus publish/re-index: `./reindex.sh` (see [`OPS.md`](https://github.com/gasyoun/SamudraManthanam/blob/main/OPS.md)).
- Desktop (legacy): [`Index/Index_pr.lpi`](https://github.com/gasyoun/SamudraManthanam/blob/main/Index/Index_pr.lpi) (Lazarus: TurboPowerIPro, LCL); bump `CURRENT_VERSION` in [`Units/UpdateChecker.pas`](https://github.com/gasyoun/SamudraManthanam/blob/main/Units/UpdateChecker.pas) on release.

## Irreducible domain & ops hazards

- **Prod deploy**: `https://samudra.samskrte.ru/` (`root@193.232.229.92`, `/opt/samudra/repo`). The older `samudra.193.232.229.92.sslip.io` name fails TLS. Do **not** invent a second deploy path; corpus reindex is separate from `systemctl restart samudra` and `samudra-word-of-day.service`.
- **Single engine**: Do not start a second desktop search engine or a second web indexer.
- **Mojibake repair**: `web/corpus_builder/repair_dict_mojibake.py` leaves 333 unrepairable instances flagged in `web/corpus_builder/mojibake_report/` — never rewrite them.
- **Changelog**: One file per entry in `changelog_queue/` (no bullets under `[Unreleased]`); entries without a `- ` line are skipped at release cut.
- **Danger facts**: [Uprava DANGER_FACTS.md](https://github.com/gasyoun/Uprava/blob/main/DANGER_FACTS.md) and [`AGENTS.md`](https://github.com/gasyoun/SamudraManthanam/blob/main/AGENTS.md).

_Dr. Mārcis Gasūns_
