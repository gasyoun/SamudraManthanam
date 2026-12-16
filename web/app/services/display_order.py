"""Whether a corpus's rowid order is its display order.

Why this exists
---------------
``/api/search`` ordered by ``(sources.sort_order, corpus_lines.line_num)``.
``corpus_lines`` is an FTS5 table, so every column but ``line_text`` is
UNINDEXED: to sort, SQLite must read every matching row from the content table,
join it, and sort the whole match set in a temp B-tree before ``LIMIT`` can take
50 rows. Measured on a 1.5M-line corpus: ~1.5 s at 237k matches for a query that
returns 50 rows, while the same query ordered by ``cl.rowid`` takes 17 ms.

``ingest`` inserts sources in ``sort_order`` and each source's lines in
``line_num`` order, so in a corpus built by ingest ``rowid`` order *is* display
order, and ``ORDER BY cl.rowid LIMIT n`` returns exactly the rows the sorted
query would. But that is a property of the data, not of the schema, so it is
never assumed: it is verified once per corpus and recorded in ``corpus_meta``
as ``display_order_rowid=1``. Absent or any other value means "not verified"
and the exact sorted query is used.

Who writes the flag
-------------------
* ``ingest`` verifies the corpus it just built and writes or clears the flag.
* ``web/scripts/verify_display_order.py`` does the same for an existing
  corpus.db (the 521 MB production corpus is not rebuilt for this).

Nothing may mutate ``corpus_lines`` (rowid layout or line order) without
clearing the flag; ``corpus_meta`` is rewritten wholesale by every ingest, so a
rebuild cannot inherit a stale verdict.

Verification cost is a full content-table scan (the rows carry the large
unindexed HTML columns), ~10 s on a 1.5M-line corpus, which is why it is a
one-off build/ops step rather than a per-request or per-boot check.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional, Tuple

import aiosqlite

logger = logging.getLogger(__name__)

#: corpus_meta key holding the verdict. Value ``"1"`` means verified.
META_KEY = "display_order_rowid"

#: The only value that enables the fast path.
TRUSTED_VALUE = "1"

_FETCH_BATCH = 4096


def _display_key(
    source_order: Dict[int, int], source_id: Any, line_num: Any
) -> Tuple[int, int, Any]:
    """The Python twin of ``ORDER BY s.sort_order, cl.line_num`` (ASC, NULLs first)."""
    return (
        source_order.get(source_id, 0),
        0 if line_num is None else 1,
        line_num or 0,
    )


def sort_by_display_order(
    results: List[Dict[str, Any]], source_order: Dict[int, int]
) -> List[Dict[str, Any]]:
    """Sort rows by ``(sources.sort_order, line_num)``, NULL line_num first.

    The same key the SQL used to express as ``ORDER BY s.sort_order, cl.line_num``
    (SQLite puts NULLs first in ASC). Used after a scan that had to run in FTS
    rowid order; the sort is stable, so equal keys keep the scanned order.
    """
    results.sort(
        key=lambda row: _display_key(
            source_order, row.get("source_id"), row.get("line_num")
        )
    )
    return results


class _OrderChecker:
    """Streaming check that ``(source_id, line_num)`` is non-decreasing by rowid."""

    def __init__(self, source_order: Dict[int, int]) -> None:
        self.source_order = source_order
        self.rows = 0
        self.violations = 0
        self.unknown_sources = 0
        self.first_violation: Optional[Dict[str, Any]] = None
        self._prev: Optional[Tuple[int, int, Any]] = None
        self._prev_source: Any = None

    def feed(self, rows: Iterable[Tuple[Any, Any]]) -> None:
        for source_id, line_num in rows:
            self.rows += 1
            if source_id not in self.source_order:
                self.unknown_sources += 1
            key = _display_key(self.source_order, source_id, line_num)
            if self._prev is not None and key < self._prev:
                self.violations += 1
                if self.first_violation is None:
                    self.first_violation = {
                        "row_index": self.rows,
                        "previous_source_id": self._prev_source,
                        "source_id": source_id,
                        "line_num": line_num,
                    }
            self._prev = key
            self._prev_source = source_id

    def report(self) -> Dict[str, Any]:
        return {
            "rows": self.rows,
            "violations": self.violations,
            "unknown_sources": self.unknown_sources,
            "first_violation": self.first_violation,
            "ok": self.rows > 0 and self.violations == 0 and self.unknown_sources == 0,
        }


def check_rows(
    rows: Iterable[Tuple[Any, Any]],
    source_order: Dict[int, int],
) -> Dict[str, Any]:
    """Walk ``(source_id, line_num)`` pairs in rowid order and count violations.

    ``rows`` must already be in rowid order. A violation is one row whose
    display key is smaller than its predecessor's, i.e. a row that the ordered
    query would have placed earlier. Source ids absent from ``source_order``
    also fail the check (their sort_order is unknown, so no verdict is
    possible) but are counted separately as ``unknown_sources``.
    """
    checker = _OrderChecker(source_order)
    checker.feed(rows)
    return checker.report()


async def source_sort_orders(db: aiosqlite.Connection) -> Dict[int, int]:
    """`sources.id -> sort_order`: the first half of the display-order key."""
    async with db.execute("SELECT id, sort_order FROM sources") as cursor:
        return {row[0]: row[1] for row in await cursor.fetchall()}


async def read_flag(db: aiosqlite.Connection) -> Optional[str]:
    async with db.execute(
        "SELECT value FROM corpus_meta WHERE key = ?", (META_KEY,)
    ) as cursor:
        row = await cursor.fetchone()
    return row[0] if row else None


async def display_order_matches_rowid(db: aiosqlite.Connection) -> bool:
    """True only when the corpus was verified to be in display order by rowid.

    Never raises: a missing corpus_meta table or an unreadable flag means the
    optimisation is simply unavailable, never that a search fails.
    """
    try:
        return (await read_flag(db)) == TRUSTED_VALUE
    except Exception:  # noqa: BLE001 - an optimisation hint must not break search
        logger.debug(
            "display_order: flag unreadable, using the sorted query", exc_info=True
        )
        return False


async def verify(db: aiosqlite.Connection, write: bool = False) -> Dict[str, Any]:
    """Verify the corpus layout and optionally record the verdict.

    Returns the check report. With ``write=True`` a passing corpus gets
    ``display_order_rowid=1`` and anything else has the flag removed, so a
    failed check can never leave a stale "trusted" behind.
    """
    source_order = await source_sort_orders(db)

    checker = _OrderChecker(source_order)
    async with db.execute(
        "SELECT source_id, line_num FROM corpus_lines ORDER BY rowid"
    ) as cursor:
        while True:
            batch = await cursor.fetchmany(_FETCH_BATCH)
            if not batch:
                break
            checker.feed((row[0], row[1]) for row in batch)

    report = checker.report()

    if write:
        if report["ok"]:
            await db.execute(
                "INSERT OR REPLACE INTO corpus_meta (key, value) VALUES (?, ?)",
                (META_KEY, TRUSTED_VALUE),
            )
        else:
            await db.execute("DELETE FROM corpus_meta WHERE key = ?", (META_KEY,))
        await db.commit()

    report["written"] = bool(write and report["ok"])
    report["cleared"] = bool(write and not report["ok"])
    return report
