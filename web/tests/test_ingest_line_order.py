"""Ingest validation refuses a source whose ordinals collide.

`line_num` comes from the JSONL `seq`. A work assembled from per-skandha files
(each parse restarts its own counter) used to produce duplicate ordinals inside
one source: the reader interleaves the blocks and `id="L{line_num}"` anchors
collide. `_validate_jsonl_ingest` must refuse that corpus, not publish it.
"""

import aiosqlite
import pytest

from app.db import create_schema
from ingest.ingest import _validate_jsonl_ingest


async def _db_with(rows):
    db = await aiosqlite.connect(":memory:")
    db.row_factory = aiosqlite.Row
    await create_schema(db)
    await db.execute(
        "INSERT INTO sources (id, filename, title, sort_order, slug) "
        "VALUES (1, 'w.html', 'W', 1, 'w')"
    )
    await db.executemany(
        "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num, canonical_id) "
        "VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    await db.commit()
    return db


@pytest.mark.asyncio
async def test_duplicate_source_line_num_is_refused():
    db = await _db_with(
        [
            ("a", "<p>a</p>", 1, 0.5, "w:1.001.001#sa"),
            ("b", "<p>b</p>", 1, 1, "w:1.001.001#ru"),
            ("c", "<p>c</p>", 1, 0.5, "w:2.001.001#sa"),  # second block restarts
        ]
    )
    try:
        with pytest.raises(ValueError, match=r"duplicate \(source_id, line_num\)"):
            await _validate_jsonl_ingest(db)
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_unique_source_line_num_passes():
    db = await _db_with(
        [
            ("a", "<p>a</p>", 1, 0.5, "w:1.001.001#sa"),
            ("b", "<p>b</p>", 1, 1, "w:1.001.001#ru"),
            ("c", "<p>c</p>", 1, 1.5, "w:1.001.002#sa"),
        ]
    )
    try:
        await _validate_jsonl_ingest(db)  # must not raise
    finally:
        await db.close()
