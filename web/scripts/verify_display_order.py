"""Verify that a corpus.db is in display order by rowid, optionally recording it.

`/api/search` can return the first N rows in display order by walking the FTS
table in rowid order instead of sorting every match — but only if rowid order
*is* display order, which is a property of a corpus built by ingest, not of the
schema. This script checks it and, with ``--write``, records the verdict in
``corpus_meta.display_order_rowid`` (the key the app reads). Without the flag
the app keeps using the exact sorted query, so this is safe to run late.

The check is a full content-table scan (~10 s on a 1.5M-line corpus), which is
why it is a one-off ops step rather than something the app does per request.

Usage::

    python scripts/verify_display_order.py --db ../corpus.db
    python scripts/verify_display_order.py --db ../corpus.db --write
    python scripts/verify_display_order.py --db ../corpus.db --clear
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import aiosqlite  # noqa: E402

from app.services.display_order import META_KEY, verify  # noqa: E402


async def _run(db_path: str, write: bool, clear: bool) -> int:
    db = await aiosqlite.connect(db_path)
    try:
        if clear:
            await db.execute("DELETE FROM corpus_meta WHERE key = ?", (META_KEY,))
            await db.commit()
            print(f"cleared {META_KEY} in {db_path}")
            return 0

        report = await verify(db, write=write)
        verdict = (
            "OK — rowid order is display order"
            if report["ok"]
            else "NOT in rowid order"
        )
        print(f"{db_path}: {verdict}")
        print(
            f"  rows checked: {report['rows']}, violations: {report['violations']}, "
            f"rows with unknown source: {report['unknown_sources']}"
        )
        if report["first_violation"]:
            print(f"  first violation: {report['first_violation']}")
        if write:
            print(
                f"  {META_KEY}="
                + ("1 (written)" if report["written"] else "(cleared: check failed)")
            )
        else:
            print("  (dry run; pass --write to record the verdict)")
        return 0 if report["ok"] else 1
    finally:
        await db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", required=True, help="Path to corpus.db")
    parser.add_argument(
        "--write",
        action="store_true",
        help=f"Record the verdict as {META_KEY}=1 (or clear it when the check fails)",
    )
    parser.add_argument(
        "--clear",
        action="store_true",
        help="Just remove the flag (use after any manual corpus_lines mutation)",
    )
    args = parser.parse_args()
    return asyncio.run(_run(args.db, args.write, args.clear))


if __name__ == "__main__":
    raise SystemExit(main())
