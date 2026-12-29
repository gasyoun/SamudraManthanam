"""H9428 — two response bounds on samudra: the search page and the sitemap shards.

`/s/svasti` answered 5,771,270 B of HTML (7.2 s on retry) and
`/sitemap-dict/kochergina.xml` took 12.7 s under load on 28-12-2026.

Search page. The query was never the cost (560 rows, 0.02 s on the live
corpus); the result template emits ~10 KB per hit and the page rendered all
of them. It is bounded twice — `SEARCH_PAGE_SIZE` rows, and
`_FRAGMENT_BUDGET_BYTES` on the rendered block — because rows alone cannot
bound bytes: the largest single `line_html` in the production corpus is
615,106 B, so one hit outgrows any row cap. These tests pin both, on a hit
count far above the page and on a line of exactly that size.

Shards. A warm shard is served from the memo; the outlier was the cold
worker, where every request mid-build started a pass of its own. These tests
pin the coalescing (one build per shard however many requests arrive), the
memo (a second request never rebuilds) and the budget (a build that runs out
of time answers 503 + Retry-After, never an empty 200).
"""

import asyncio

import aiosqlite
import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import create_schema
from app.main import app
from app.routers import seo_dict
from app.routers.search_page import (
    _FRAGMENT_BUDGET_BYTES,
    _TEASER_CHARS,
    SEARCH_PAGE_SIZE,
)
from app.services import dict_service
from app.settings import settings

#: The acceptance figure: a page under 500 KB. A fragment over this means
#: the bounds are decoration.
PAGE_LIMIT_BYTES = 500_000
#: `MAX(LENGTH(line_html))` on the production corpus, 29-12-2026.
GIANT_LINE_BYTES = 615_106
HITS = 2 * SEARCH_PAGE_SIZE + 15  # two full pages and a partial third

_block = 'class="citation_block"'


def _count(text: str, needle: str = _block) -> int:
    return text.count(needle)


@pytest.fixture
def bounds_db(tmp_path, monkeypatch):
    """A private corpus: `HITS` lines answering «svasti», one line of the
    corpus's largest recorded size answering «mahagram»."""
    path = str(tmp_path / "bounds.db")

    async def seed():
        db = await aiosqlite.connect(path)
        await create_schema(db)
        await db.execute(
            "INSERT INTO sources (id, filename, title, sort_order, slug) "
            "VALUES (1, 'one.html', 'Source One', 1, 'one')"
        )
        for n in range(1, HITS + 1):
            await db.execute(
                "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num) "
                "VALUES (?, ?, 1, ?)",
                (f"svasti line {n}", f"<p>svasti line {n}</p>", n),
            )
        giant = "mahagram " + "x" * (GIANT_LINE_BYTES - 20)
        await db.execute(
            "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num) "
            "VALUES (?, ?, 1, ?)",
            (giant, f"<p>{giant}</p>", HITS + 1),
        )
        # One line a query can match exactly — for measuring the page chrome.
        await db.execute(
            "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num) "
            "VALUES ('ekam', '<p>ekam</p>', 1, ?)",
            (HITS + 2,),
        )
        await db.commit()
        await db.close()

    asyncio.run(seed())
    monkeypatch.setattr(settings, "DB_PATH", path)
    return path


client = TestClient(app)


# ── search page: rows ────────────────────────────────────────────────────────


def test_page_lists_one_window_and_names_the_rest(bounds_db):
    r = client.get("/s/svasti")
    assert r.status_code == 200
    body = r.text
    assert _count(body) == SEARCH_PAGE_SIZE
    # The total is still the real one — one FTS5 COUNT, not the window's length.
    assert f"Найдено <strong>{HITS}</strong>" in body
    assert f"показаны 1–{SEARCH_PAGE_SIZE}" in body
    assert "Страница 1 из 3" in body
    assert 'rel="next" href="/s/svasti?page=2"' in body
    assert 'rel="prev"' not in body
    # A result page is noindex and every page is the first page's URL.
    assert 'name="robots" content="noindex,follow"' in body
    assert 'rel="canonical" href="/s/svasti"' in body


def test_pages_continue_without_overlap_or_gap(bounds_db):
    def ids(url):
        r = client.get(url)
        assert r.status_code == 200
        return [
            m
            for m in (f"res_1_{n}" for n in range(1, HITS + 1))
            if f'id="{m}"' in r.text
        ]

    first = ids("/s/svasti")
    second = ids("/s/svasti?page=2")
    third = ids("/s/svasti?page=3")
    assert len(first) == SEARCH_PAGE_SIZE and len(second) == SEARCH_PAGE_SIZE
    assert len(third) == HITS - 2 * SEARCH_PAGE_SIZE
    assert not (set(first) & set(second)) and not (set(second) & set(third))
    assert first + second + third == [f"res_1_{n}" for n in range(1, HITS + 1)]
    # The last page knows it is the last.
    last = client.get("/s/svasti?page=3").text
    assert 'rel="next"' not in last
    assert 'rel="prev" href="/s/svasti?page=2"' in last


def test_past_the_last_page_hands_over_to_the_last_page(bounds_db):
    """Never an empty page numbered «4 из 3» with a «previous» link on it."""
    r = client.get("/s/svasti?page=4", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/s/svasti?page=3"
    # When the total is not known (regex), the way back is the first page.
    r = client.get("/search?q=ekam&mode=regex&page=9", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"] == "/search?q=ekam&mode=regex"


# ── search page: bytes ───────────────────────────────────────────────────────


def test_one_hit_of_the_largest_recorded_size_stays_under_500kb(bounds_db):
    r = client.get("/s/mahagram")
    assert r.status_code == 200
    assert len(r.content) < PAGE_LIMIT_BYTES
    # The hit is still listed — as a bounded excerpt that links onward,
    # not as the line itself.
    assert _count(r.text) == 1
    # The excerpt is the first `_TEASER_CHARS` of the line ("mahagram " + x…).
    assert "x" * (_TEASER_CHARS - 20) in r.text
    assert "x" * _TEASER_CHARS not in r.text
    assert "&hellip;" in r.text


def test_fragment_budget_plus_real_chrome_is_under_the_page_limit(bounds_db):
    """The budget is only a bound if the rest of the page is accounted for.
    The chrome is measured here on a one-tiny-hit page, not assumed."""
    r = client.get("/s/svasti")  # full page
    tiny = client.get("/s/ekam")  # exactly one small hit
    assert _count(tiny.text) == 1
    chrome = len(tiny.content)  # page + one ~1 KB result
    assert chrome + _FRAGMENT_BUDGET_BYTES < PAGE_LIMIT_BYTES, (
        f"chrome {chrome} B + fragment budget {_FRAGMENT_BUDGET_BYTES} B "
        f"would exceed the {PAGE_LIMIT_BYTES} B acceptance figure"
    )
    assert len(r.content) < PAGE_LIMIT_BYTES


def test_many_big_hits_are_all_listed_within_the_budget(tmp_path, monkeypatch):
    """Thirty hits of 40 KB each: every row stays on the page (so `?page=2`
    never skips a hit) and the page still fits."""
    path = str(tmp_path / "big.db")

    async def seed():
        db = await aiosqlite.connect(path)
        await create_schema(db)
        await db.execute(
            "INSERT INTO sources (id, filename, title, sort_order, slug) "
            "VALUES (1, 'one.html', 'Source One', 1, 'one')"
        )
        big = "bahudev " + "y" * 40_000
        for n in range(1, SEARCH_PAGE_SIZE + 1):
            await db.execute(
                "INSERT INTO corpus_lines (line_text, line_html, source_id, line_num) "
                "VALUES (?, ?, 1, ?)",
                (big, f"<p>{big}</p>", n),
            )
        await db.commit()
        await db.close()

    asyncio.run(seed())
    monkeypatch.setattr(settings, "DB_PATH", path)
    r = client.get("/s/bahudev")
    assert r.status_code == 200
    assert len(r.content) < PAGE_LIMIT_BYTES
    assert _count(r.text) == SEARCH_PAGE_SIZE
    assert 'rel="next"' not in r.text  # all of them are here


# ── search page: URLs ────────────────────────────────────────────────────────


def test_query_string_form_keeps_the_page_through_the_redirect():
    r = client.get("/search?q=svasti&page=2", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "/s/svasti?page=2"
    r = client.get("/search?q=svasti", follow_redirects=False)
    assert r.headers["location"] == "/s/svasti"


def test_page_links_on_a_flagged_search_keep_every_flag(bounds_db):
    r = client.get("/search?q=svasti&mode=regex", follow_redirects=False)
    assert r.status_code == 200
    assert 'rel="next" href="/search?q=svasti&amp;mode=regex&amp;page=2"' in r.text
    # Not cheap to count: the stats line claims only the window it shows.
    assert f"Показаны результаты <strong>1–{SEARCH_PAGE_SIZE}</strong>" in r.text
    assert "Найдено <strong>" not in r.text


def test_out_of_range_page_is_a_422_not_a_wild_offset(bounds_db):
    assert client.get("/s/svasti?page=0").status_code == 422
    assert client.get("/s/svasti?page=99999").status_code == 422


# ── sitemap shards ───────────────────────────────────────────────────────────


def _entry(slug: str):
    import types

    return types.SimpleNamespace(iast=slug, cyr="", deva=slug, slug=slug)


def _fake_dictionary(monkeypatch, *, builds: list, delay: float = 0.0, code="frish"):
    async def ids(db):
        return {code: 1}

    async def index(db, db_path, version, sid, work):
        builds.append(work)
        if delay:
            await asyncio.sleep(delay)
        return [_entry("deva"), _entry("dharma")]

    monkeypatch.setattr(dict_service, "resolve_dict_source_ids", ids)
    monkeypatch.setattr(dict_service, "get_dict_index", index)


@pytest.mark.asyncio
async def test_cold_shard_is_built_once_however_many_requests_arrive(monkeypatch):
    builds: list = []
    _fake_dictionary(monkeypatch, builds=builds, delay=0.05)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as ac:
        responses = await asyncio.gather(
            *[ac.get("/sitemap-dict/frish.xml") for _ in range(8)]
        )
    assert [r.status_code for r in responses] == [200] * 8
    assert len({r.text for r in responses}) == 1  # one body, not eight drafts
    assert "/slovari/frish/deva" in responses[0].text
    assert builds == ["frish"]  # the bound: ONE build


@pytest.mark.asyncio
async def test_warm_shard_never_rebuilds(monkeypatch):
    builds: list = []
    _fake_dictionary(monkeypatch, builds=builds)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as ac:
        first = await ac.get("/sitemap-dict/frish.xml")
        for _ in range(5):
            assert (await ac.get("/sitemap-dict/frish.xml")).text == first.text
    assert builds == ["frish"]


@pytest.mark.asyncio
async def test_build_that_runs_out_of_time_answers_503_and_is_not_retried(monkeypatch):
    builds: list = []
    _fake_dictionary(monkeypatch, builds=builds, delay=1.0)
    monkeypatch.setattr(seo_dict, "_SHARD_BUILD_BUDGET_S", 0.05)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as ac:
        first = await ac.get("/sitemap-dict/frish.xml")
        again = await ac.get("/sitemap-dict/frish.xml")
    assert first.status_code == 503 and again.status_code == 503
    assert first.headers["retry-after"] == str(int(seo_dict._SHARD_RETRY_S))
    # An empty 200 is the one answer a crawler would believe here.
    assert "<urlset" not in first.text
    assert builds == ["frish"]  # gated, not piled up


@pytest.mark.asyncio
async def test_failed_build_still_fails_soft_to_an_empty_urlset(monkeypatch):
    async def ids(db):
        return {"frish": 1}

    async def index(db, *a):
        raise RuntimeError("disk")

    monkeypatch.setattr(dict_service, "resolve_dict_source_ids", ids)
    monkeypatch.setattr(dict_service, "get_dict_index", index)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://t"
    ) as ac:
        r = await ac.get("/sitemap-dict/frish.xml")
    assert r.status_code == 200 and "<urlset" in r.text


def test_shard_budget_is_bounded_and_the_retry_is_not_instant():
    assert 0 < seo_dict._SHARD_BUILD_BUDGET_S <= 30
    assert seo_dict._SHARD_RETRY_S >= 30
