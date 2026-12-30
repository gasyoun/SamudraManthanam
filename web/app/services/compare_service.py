"""Comparison service: fetch the same verse across multiple corpus sources.

Caller is `app.routers.compare.view_comparison`. Rendering is the caller's
responsibility — this module returns a pure data structure.

Range-merge handling
--------------------
Some translations group several verses into one `citation_block` (link_id like
"1.3-6" covering verses 3 through 6 of chapter 1). When the user requests verse
1.5, we first try an exact link_id match per source; if that misses, we GLOB
for `1.*-*` link_ids in the same source and accept any whose range covers 5.

Bridges
-------
A "bridge" source uses a different chapter numbering than the canonical work
(e.g. Mahābhārata Bhīṣma-parvan adhyāya 23 = Bhagavadgītā chapter 1). The
config's `chapter_offset` is added to the requested chapter before lookup.
"""

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Any

from app.compare_config import WORKS


@dataclass
class VerseHit:
    source_filename: str
    source_id: int          # current numeric source id (unstable across re-ingests)
    source_slug: str        # stable slug (used in template URL building)
    source_title: str
    label: str              # human-readable per compare_config (e.g. "Смирнов 1977")
    role: str               # "translation" | "commentary" | "anthology" | "context"
    link_id: str            # link_id we matched on (may be a range like "1.3-6")
    line_html: str          # original HTML
    line_text: str          # plain text (used for og:description / JSON-LD)
    line_num: int
    is_range_match: bool    # True if matched via range-merge fallback
    iast_html: str = ""     # extracted Sanskrit IAST block(s), if present
    translation_html: str = ""  # line_html minus the iast block(s)


_RANGE_LINK_ID = re.compile(r"^(\d+)\.(\d+)-(\d+)$")
_EXACT_LINK_ID = re.compile(r"^(\d+)\.(\d+)$")
_IAST_BLOCK = re.compile(
    r'<div class="chapter_block iast">.*?</div>', re.DOTALL | re.IGNORECASE
)


def _build_filename_to_work() -> dict[str, tuple[str, int]]:
    """Reverse-lookup: corpus filename → (work_slug, chapter_offset_to_canonical).

    `chapter_offset_to_canonical` is the amount to ADD to the source's chapter
    number to get the canonical work's chapter. For standalone sources this is
    0; for bridge sources it's `-bridge.chapter_offset` (e.g. Bhīṣma adhyāya 23
    + (-22) = Gītā chapter 1).
    """
    idx: dict[str, tuple[str, int]] = {}
    for slug, work in WORKS.items():
        for src in work["sources"]:
            idx[src["filename"]] = (slug, 0)
        for bridge in work.get("bridges", []):
            idx[bridge["filename"]] = (slug, -bridge["chapter_offset"])
    return idx


_FILENAME_TO_WORK = _build_filename_to_work()


def _build_filename_to_targets() -> dict[str, tuple[tuple[str, int], ...]]:
    """filename → every (work_slug, chapter_offset_to_canonical) it feeds.

    Same offsets as `_build_filename_to_work` (0 for a plain source,
    `-chapter_offset` for a bridge), but a list per filename: one file may
    serve several works or roles, and the single pass must not drop any of
    them. `_build_filename_to_work` keeps one entry per file because a search
    hit needs exactly one compare link.
    """
    idx: dict[str, list[tuple[str, int]]] = {}
    for slug, work in WORKS.items():
        for src in work["sources"]:
            idx.setdefault(src["filename"], []).append((slug, 0))
        for bridge in work.get("bridges", []):
            idx.setdefault(bridge["filename"], []).append((slug, -bridge["chapter_offset"]))
    return {name: tuple(targets) for name, targets in idx.items()}


_FILENAME_TO_TARGETS = _build_filename_to_targets()
_CHAPTER_COUNT = {slug: work["chapter_count"] for slug, work in WORKS.items()}


def compare_url_for_hit(source_filename: str, link_id: str) -> str | None:
    """Return ``/compare/{work}/{ch}.{v}`` for a search hit, or None if not eligible.

    Used by ``html_service.render_fragment`` to surface a "Сравнить переводы"
    cross-link next to each search result whose source participates in a
    comparison view.

    Handles:
    - filenames not in any work's source list → None (most of the corpus).
    - link_ids like ``chapter_1`` or empty → None.
    - range-merged link_ids (``1.5-7``) → uses the first verse in the range
      (``/compare/.../1.5``); the comparison page itself handles range fallback.
    - bridge sources (e.g. MBh Bhīṣma-parvan) → applies the inverse chapter
      offset so a hit at ``link_id="23.1"`` maps to ``/compare/bhagavadgita/1.1``,
      and silently returns None when the bridge link_id falls outside the
      canonical work's chapter range (e.g. Bhīṣma chapter 5, before the Gītā).
    """
    if not source_filename or not link_id:
        return None
    entry = _FILENAME_TO_WORK.get(source_filename)
    if entry is None:
        return None
    work_slug, ch_offset = entry

    m = _EXACT_LINK_ID.match(link_id) or _RANGE_LINK_ID.match(link_id)
    if not m:
        return None
    ch_src = int(m.group(1))
    v = int(m.group(2))

    target_ch = ch_src + ch_offset
    if target_ch < 1 or v < 1:
        return None
    if target_ch > WORKS[work_slug]["chapter_count"]:
        return None
    return f"/compare/{work_slug}/{target_ch}.{v}"


def _link_id_covers(link_id: str, ch: int, v: int) -> bool:
    """True if link_id is exactly "ch.v" or a range "ch.first-last" covering v."""
    if link_id == f"{ch}.{v}":
        return True
    m = _RANGE_LINK_ID.match(link_id)
    if not m:
        return False
    if int(m.group(1)) != ch:
        return False
    return int(m.group(2)) <= v <= int(m.group(3))


def _split_iast_and_translation(line_html: str) -> tuple[str, str]:
    """Extract Sanskrit IAST blocks from a corpus line.

    Corpus HTML often nests `<div class="chapter_block iast">` (Sanskrit) and
    `<div class="chapter_block translation">` (Russian) inside `citation_block`.
    To avoid showing the same Sanskrit IAST 10 times on a comparison page, we
    extract IAST once and strip it from per-source HTML.

    Returns (iast_concatenated, html_without_iast). If no IAST block exists,
    returns ("", line_html).
    """
    matches = _IAST_BLOCK.findall(line_html)
    if not matches:
        return "", line_html
    stripped = _IAST_BLOCK.sub("", line_html)
    return "".join(matches), stripped


async def _fetch_verse(db, filename: str, ch: int, v: int) -> tuple[dict | None, bool]:
    """Find one row in `filename` matching link_id `ch.v` exactly,
    or a range-merge link_id whose range covers v.

    Returns (row_dict_or_None, is_range_match).
    """
    sql = """
        SELECT cl.source_id, s.title AS source_title, s.slug AS source_slug,
               cl.link_id, cl.line_html, cl.line_text, cl.line_num
        FROM corpus_lines cl
        JOIN sources s ON cl.source_id = s.id
        WHERE s.filename = ? AND cl.link_id = ?
        LIMIT 1
    """
    async with db.execute(sql, (filename, f"{ch}.{v}")) as cur:
        row = await cur.fetchone()
        if row:
            return dict(row), False

    sql_range = """
        SELECT cl.source_id, s.title AS source_title, s.slug AS source_slug,
               cl.link_id, cl.line_html, cl.line_text, cl.line_num
        FROM corpus_lines cl
        JOIN sources s ON cl.source_id = s.id
        WHERE s.filename = ? AND cl.link_id GLOB ?
    """
    async with db.execute(sql_range, (filename, f"{ch}.*-*")) as cur:
        async for row in cur:
            if _link_id_covers(row["link_id"], ch, v):
                return dict(row), True
    return None, False


def _make_hit(src_cfg: dict, row: dict, is_range: bool) -> VerseHit:
    iast, translation = _split_iast_and_translation(row["line_html"])
    return VerseHit(
        source_filename=src_cfg["filename"],
        source_id=row["source_id"],
        source_slug=row["source_slug"] or "",
        source_title=row["source_title"],
        label=src_cfg["label"],
        role=src_cfg["role"],
        link_id=row["link_id"],
        line_html=row["line_html"],
        line_text=row["line_text"],
        line_num=row["line_num"],
        is_range_match=is_range,
        iast_html=iast,
        translation_html=translation,
    )


def _expand_link_id(link_id: str):
    """Yield every (chapter, verse) pair covered by a single link_id.

    "1.5"   → (1, 5)
    "1.3-6" → (1, 3), (1, 4), (1, 5), (1, 6)
    anything else (chapter anchors, empty, bibliographic refs) → no yield.
    """
    m = _EXACT_LINK_ID.match(link_id)
    if m:
        yield int(m.group(1)), int(m.group(2))
        return
    m = _RANGE_LINK_ID.match(link_id)
    if m:
        ch = int(m.group(1))
        first = int(m.group(2))
        last = int(m.group(3))
        if first <= last:
            for v in range(first, last + 1):
                yield ch, v


# ──────────────────────────────────────────────────────────────────────────────
# ONE memoised pass for every work (H9424, 30-12-2026).
#
# `corpus_lines` is an FTS5 virtual table and `source_id` / `link_id` are both
# UNINDEXED: no predicate on either can seek, so every query that filters on
# them is a linear pass over the whole table. The two columns are also stored
# after `line_text` and `line_html` in each record, so a pass that reads only
# them still walks the pages of the 236 MB of `line_html`.
#
# Until now `enumerate_verses` ran one such pass per source list plus one per
# bridge, and `/sitemap-compare.xml` called it once per work. On the live
# corpus (744,151 rows) that cost 2.5–7.2 s per request — every request, no
# memo (seo_live_probe.sh, 30-12-2026 00:58Z, before this change).
#
# Now exactly ONE pass reads (source_id, link_id) for every work at once, and
# the answer is memoised per process while `corpus_meta.generated_at` is
# unchanged — the contract `/sitemap-sources.xml` got in H7877. A caller waits
# for the pass no longer than `_VERSE_SCAN_BUDGET_S`, and a pass that failed or
# timed out is not retried for `_VERSE_RETRY_S`.
# ──────────────────────────────────────────────────────────────────────────────

_VERSE_SCAN_BUDGET_S = 15.0   # a caller never waits longer than this
_VERSE_CACHE_TTL_S = 600.0    # a successful pass is reused this long
_VERSE_RETRY_S = 60.0         # a failed / timed-out pass is retried no sooner
_VERSE_SCAN_BATCH = 5000     # rows per trip across aiosqlite's thread hop

# Exactly ONE linear scan of the FTS5 table, no correlation, no join per row.
# `tests/test_compare_scan.py` pins this in the query plan.
#
# The pass is restricted to the configured compare sources. That changes
# nothing in the answer — the per-work filter did the same — and it cuts the
# rows that cross into Python from the whole table to those sources' lines.
# It matters on the live corpus, where EVERY row carries a non-empty
# `link_id`: 30,366 rows instead of 744,151, 0.56 s instead of 1.00 s for the
# pass (read-only, 30-12-2026 01:18Z). The `IN (SELECT …)` is not correlated:
# `sources` is read once through its unique index on `filename`.
def _build_verse_scan_sql() -> str:
    names = sorted(_FILENAME_TO_TARGETS)
    quoted = ",".join("'" + name.replace("'", "''") + "'" for name in names)
    return (
        "SELECT cl.source_id, cl.link_id FROM corpus_lines cl\n"
        "    WHERE cl.source_id IN (SELECT s.id FROM sources s WHERE s.filename IN ({}))\n"
        "      AND cl.link_id != ''".format(quoted)
    )


_VERSE_SCAN_SQL = _build_verse_scan_sql()


class VerseScanUnavailable(RuntimeError):
    """The single pass over `corpus_lines` failed or exceeded its budget."""


_verse_cache: dict = {}  # {gen, verses, ts, ok} — the last pass, see the note


def _reset_verse_cache() -> None:
    """Forget the memoised pass (tests, or after a direct DB edit)."""
    _verse_cache.clear()


async def _generated_at(db) -> str:
    """Full `corpus_meta.generated_at` value, or `""` (cheap indexed read)."""
    try:
        async with db.execute(
            "SELECT value FROM corpus_meta WHERE key = 'generated_at'"
        ) as cursor:
            row = await cursor.fetchone()
        return str(row[0]) if row and row[0] else ""
    except Exception:
        return ""


async def _scan_all_verses(db) -> dict[str, set[tuple[int, int]]]:
    """The single linear pass itself; raises on error or on budget expiry."""
    async with db.execute("SELECT id, filename FROM sources") as cursor:
        filenames = {row[0]: row[1] for row in await cursor.fetchall()}
    verses: dict[str, set[tuple[int, int]]] = {slug: set() for slug in WORKS}
    async with db.execute(_VERSE_SCAN_SQL) as cursor:
        # Batched, not `async for`: a per-row trip through aiosqlite's thread
        # costs more than the scan on a 744k-row table, and one `fetchall`
        # would hold every row in memory at once.
        while rows := await cursor.fetchmany(_VERSE_SCAN_BATCH):
            for source_id, link_id in rows:
                targets = _FILENAME_TO_TARGETS.get(filenames.get(source_id), ())
                for slug, ch_offset in targets:
                    top = _CHAPTER_COUNT[slug]
                    for ch, v in _expand_link_id(link_id):
                        if 1 <= ch + ch_offset <= top and v >= 1:
                            verses[slug].add((ch + ch_offset, v))
    return verses


async def enumerate_all_verses(db) -> dict[str, list[tuple[int, int]]]:
    """Verses of EVERY configured work from ONE memoised pass:
    `{work_slug: sorted [(chapter, verse), …]}` in `WORKS` order.

    Raises `VerseScanUnavailable` when the pass fails or exceeds
    `_VERSE_SCAN_BUDGET_S` — and for `_VERSE_RETRY_S` afterwards, so a slow
    or broken corpus cannot make every request pay for it. Callers decide
    what an unknown answer means for them. The memo is keyed on
    `corpus_meta.generated_at`, so a re-ingest invalidates it.
    """
    gen = await _generated_at(db)
    cache = _verse_cache
    if cache and cache["gen"] == gen:
        ttl = _VERSE_CACHE_TTL_S if cache["ok"] else _VERSE_RETRY_S
        if time.monotonic() - cache["ts"] < ttl:
            if not cache["ok"]:
                raise VerseScanUnavailable("verse scan failed recently; retry deferred")
            return {slug: list(pairs) for slug, pairs in cache["verses"].items()}

    ok, verses = False, {}
    try:
        scanned = await asyncio.wait_for(_scan_all_verses(db), _VERSE_SCAN_BUDGET_S)
        verses = {slug: tuple(sorted(pairs)) for slug, pairs in scanned.items()}
        ok = True
    except Exception:
        verses = {}
    cache.update(gen=gen, verses=verses, ts=time.monotonic(), ok=ok)
    if not ok:
        raise VerseScanUnavailable("verse scan over corpus_lines failed or timed out")
    return {slug: list(pairs) for slug, pairs in verses.items()}


async def enumerate_verses(db, work_slug: str) -> list[tuple[int, int]]:
    """Return the sorted set of (chapter, verse) pairs for which
    `/compare/{work_slug}/{ch}.{v}` would render at least one hit.

    Used by the per-work index page and the sitemap. Aggregates across every
    source listed in `compare_config.WORKS[work_slug]`, expanding range-merged
    link_ids and applying the inverse chapter offset for bridge sources.
    Out-of-range chapters (e.g. pre-Gītā or post-Gītā Bhīṣma) are dropped.

    Served from the ONE memoised pass every work shares (see the note above);
    raises `VerseScanUnavailable` when that pass fails, as a database error
    surfaced here before.
    """
    if work_slug not in WORKS:
        return []
    return (await enumerate_all_verses(db))[work_slug]


async def get_comparison(db, work_slug: str, ch: int, v: int) -> dict[str, Any] | None:
    """Resolve a verse across all sources configured for `work_slug`.

    Returns None when the work is unknown, the chapter is out of range, or no
    source contained the verse (route should respond 404). Otherwise returns a
    template-ready dict with `hits` populated in config order.
    """
    work = WORKS.get(work_slug)
    if work is None:
        return None
    if ch < 1 or ch > work["chapter_count"]:
        return None

    hits: list[VerseHit] = []
    canonical_iast = ""  # first non-empty IAST wins for the top-of-page display

    for src_cfg in work["sources"]:
        row, is_range = await _fetch_verse(db, src_cfg["filename"], ch, v)
        if row is None:
            continue
        hit = _make_hit(src_cfg, row, is_range)
        if hit.iast_html and not canonical_iast:
            canonical_iast = hit.iast_html
        hits.append(hit)

    for bridge in work.get("bridges", []):
        target_ch = ch + bridge["chapter_offset"]
        row, is_range = await _fetch_verse(db, bridge["filename"], target_ch, v)
        if row is None:
            continue
        hit = _make_hit(bridge, row, is_range)
        if hit.iast_html and not canonical_iast:
            canonical_iast = hit.iast_html
        hits.append(hit)

    if not hits:
        return None

    return {
        "work_slug": work_slug,
        "work_title": work["title"],
        "work_title_iast": work["title_iast"],
        "description": work["description"],
        "chapter_count": work["chapter_count"],
        "chapter": ch,
        "verse": v,
        "hits": hits,
        "canonical_iast": canonical_iast,
        "translation_count": sum(1 for h in hits if h.role in ("translation", "anthology")),
        "commentary_count": sum(1 for h in hits if h.role == "commentary"),
        "context_count": sum(1 for h in hits if h.role == "context"),
    }
