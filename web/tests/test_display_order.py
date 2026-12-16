"""Display-order fast path: verification, flag lifecycle, and exact equivalence.

The optimization is only legitimate while it returns exactly what the sorted
query returned, so the load-bearing tests are the equivalence ones and the
ones that prove a bad corpus can never keep a stale "trusted" flag.
"""

import aiosqlite
import pytest

from app.services.display_order import (
    META_KEY,
    check_rows,
    display_order_matches_rowid,
    read_flag,
    verify,
)
from app.services.search_service import search_plain, sort_by_display_order

ORDER = {1: 1, 2: 2}


def test_check_rows_accepts_rowid_order():
    report = check_rows([(1, 1), (1, 2), (2, 1), (2, 2)], ORDER)
    assert report["ok"]
    assert report["violations"] == 0


def test_check_rows_flags_a_row_the_sort_would_place_earlier():
    report = check_rows([(1, 1), (2, 1), (1, 2)], ORDER)
    assert not report["ok"]
    assert report["violations"] == 1
    assert report["first_violation"] == {
        "row_index": 3,
        "previous_source_id": 2,
        "source_id": 1,
        "line_num": 2,
    }


def test_check_rows_allows_equal_keys():
    assert check_rows([(1, 5), (1, 5)], ORDER)["ok"]


def test_check_rows_orders_nulls_first_like_sql():
    # SQLite ASC puts NULL first: (1, None) then (1, 1) is in order...
    assert check_rows([(1, None), (1, 1)], ORDER)["ok"]
    # ...and the reverse is a violation.
    assert not check_rows([(1, 1), (1, None)], ORDER)["ok"]


def test_check_rows_rejects_unknown_source():
    report = check_rows([(1, 1), (99, 1)], ORDER)
    assert not report["ok"]
    assert report["unknown_sources"] == 1


def test_check_rows_rejects_empty_corpus():
    assert not check_rows([], ORDER)["ok"]


@pytest.mark.asyncio
async def test_verify_writes_flag_for_ordered_corpus(test_db):
    async with aiosqlite.connect(test_db) as db:
        db.row_factory = aiosqlite.Row
        # test_db is session-scoped: never assume another test left no flag.
        await db.execute("DELETE FROM corpus_meta WHERE key = ?", (META_KEY,))
        await db.commit()
        assert await read_flag(db) is None
        assert not await display_order_matches_rowid(db)

        report = await verify(db, write=True)

        assert report["ok"]
        assert report["written"]
        assert await read_flag(db) == "1"
        assert await display_order_matches_rowid(db)


@pytest.mark.asyncio
async def test_verify_dry_run_never_writes(test_db):
    async with aiosqlite.connect(test_db) as db:
        await db.execute("DELETE FROM corpus_meta WHERE key = ?", (META_KEY,))
        await db.commit()
        report = await verify(db, write=False)
        assert report["ok"]
        assert not report["written"]
        assert await read_flag(db) is None


@pytest.mark.asyncio
async def test_verify_clears_a_stale_flag_when_layout_breaks(test_db):
    async with aiosqlite.connect(test_db) as db:
        db.row_factory = aiosqlite.Row
        await db.execute("DELETE FROM corpus_meta WHERE key = ?", (META_KEY,))
        await db.commit()
        await verify(db, write=True)
        assert await read_flag(db) == "1"

        # A later row for an earlier source breaks rowid order.
        await db.execute(
            "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num) "
            "VALUES ('late', '<p>late</p>', 1, 99)"
        )
        await db.commit()

        report = await verify(db, write=True)

        assert not report["ok"]
        assert report["cleared"]
        assert await read_flag(db) is None
        assert not await display_order_matches_rowid(db)


@pytest.mark.asyncio
async def test_unreadable_flag_degrades_to_the_sorted_query():
    async with aiosqlite.connect(":memory:") as db:
        # No corpus_meta table at all: must be False, not an exception.
        assert not await display_order_matches_rowid(db)


@pytest.mark.asyncio
async def test_search_results_identical_with_and_without_the_flag(test_db):
    async with aiosqlite.connect(test_db) as db:
        db.row_factory = aiosqlite.Row
        for query in ("sa", "svasti", "tat", "быть"):
            slow = await search_plain(db, query, False, False, None, 50)
            await verify(db, write=True)
            fast = await search_plain(db, query, False, False, None, 50)
            assert fast == slow, query
            # Also for the case-sensitive/whole-word over-fetch branch.
            slow_ww = await search_plain(db, query, True, True, None, 50)
            fast_ww = await search_plain(db, query, True, True, None, 50)
            assert fast_ww == slow_ww, query
            await db.execute("DELETE FROM corpus_meta WHERE key = ?", (META_KEY,))
            await db.commit()


@pytest.mark.asyncio
async def test_search_fast_path_preserves_order_across_sources(test_db):
    async with aiosqlite.connect(test_db) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num) "
            "VALUES ('sa extra', '<p>sa extra</p>', 1, 1)"
        )
        await db.commit()
        slow = await search_plain(db, "sa", False, False, None, 50)
        await verify(db, write=True)
        fast = await search_plain(db, "sa", False, False, None, 50)
        assert [r["source_id"] for r in fast] == [r["source_id"] for r in slow]
        assert [r["line_num"] for r in fast] == [r["line_num"] for r in slow]
        assert fast == slow


def test_sort_by_display_order_matches_sql():
    rows = [
        {"source_id": 2, "line_num": 3},
        {"source_id": 1, "line_num": 9},
        {"source_id": 2, "line_num": 1},
        {"source_id": 1, "line_num": None},
    ]
    got = sort_by_display_order(list(rows), {1: 1, 2: 2})
    assert [(r["source_id"], r["line_num"]) for r in got] == [
        (1, None),
        (1, 9),
        (2, 1),
        (2, 3),
    ]
