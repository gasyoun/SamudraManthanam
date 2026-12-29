"""H7790 — dictionary layer UI tests.

Builds a private fixture corpus.db carrying the five dict sources with
REAL sample lines from the corpus jsonl (the mojibake-repaired shapes),
then exercises the dict routes end-to-end: landing page, per-dict
alphabet index, headword entry page, Devanagari/IAST/SLP1 lookup and the
reverse RU→Sa gloss search with dict badges.
"""
import json
import re
import sqlite3
from pathlib import Path
from urllib.parse import quote, unquote
from xml.etree import ElementTree as ET

import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport

import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.main import app  # noqa: E402
from app.settings import settings  # noqa: E402
from app.services import dict_service  # noqa: E402

_SM_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"

FRISH_LINE = "/देव/\t/deva/\t/deva/\t/дэва/\tdeva m.; бог, божество"
FRISH_MOJI_LINE = "/акампитa/\t/ākampita/\t/Akampita/\t/акампита/\tākampita (pp. < kamp) ; дрожащий"
KOCH_LINE = "°आख्यायिन् /-ākhyāyin/ сообщающий или рассказывающий что-л."
KOSS_LINE = "22 अब्दशत /abdaśata/ /abdazata/ /абдашата/ <i>abda-śata</i>, <i>ср</i>. (-<i>tam</i>), столѣтіе."
KNAUER_LINE = "अंश\t/aṃśa/\t/aMza/\t/анша/\taṅśa m. часть, доля; S. 2, 26 наслѣдственная доля.\tс. 193"
SMIR_LINE = "СВАСТИ\tsvasti\tsvasti\t(Б-г)\t(II-2) XI, 21; ж. р. счастье, удача;"

# H9425: the shapes that decide the alphabet bucket — an aspirate, a diphthong
# and a retroflex aspirate, all slash-wrapped the way both dictionaries store
# every headword, plus a Knauer suffix headword that starts with a hyphen.
FRISH_KHARA_LINE = "/खर/\t/khara/\t/khara/\t/кхара/\tkhara m. осёл, мул"
FRISH_AIKYA_LINE = "/ऐक्य/\t/aikya/\t/aikya/\t/аикья/\taikya n. единство"
FRISH_THAKA_LINE = "/ट्ठक/\t/ṭhāka/\t/wWaka/\t/тхака/\tṭhāka m. горшок"
KNAUER_SUFFIX_LINE = "॰अक्ष\t/-akṣa/\t/-akSa/\t/-акша/\t-akṣa суффикс\tс. 193"
KNAUER_ARKA_LINE = "अर्क\t/arka/\t/arka/\t/арка/\tarka m. солнце.\tс. 193"

SOURCES = [
    ("frish", "Фриш", FRISH_LINE),
    ("kochergina", "Кочергина", KOCH_LINE),
    ("kossovich", "Коссович", KOSS_LINE),
    ("knauer", "Кнауэр", KNAUER_LINE),
    ("slovar-smirnova", "Смирнов", SMIR_LINE),
]


@pytest_asyncio.fixture
async def dict_db(tmp_path_factory):
    db_path = str(tmp_path_factory.mktemp("dict") / "dict_corpus.db")
    import aiosqlite
    from app.db import create_schema

    db = await aiosqlite.connect(db_path)
    await create_schema(db)
    for i, (slug, title, line) in enumerate(SOURCES, start=1):
        await db.execute(
            "INSERT INTO sources (id, filename, title, sort_order, slug) "
            "VALUES (?, ?, ?, ?, ?)", (i, f"{slug}.jsonl", title, i, slug))
        await db.execute(
            "INSERT INTO corpus_lines (line_text, line_html, source_id, "
            "line_num, link_id, chapter, canonical_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (line, line, i, i, f"{slug}:e1", "", f"{slug}:e1"),
        )
    await db.commit()
    await db.close()
    yield db_path
    try:
        os.remove(db_path)
    except OSError:
        pass


@pytest_asyncio.fixture
async def client(dict_db, monkeypatch):
    # point the app at the dict fixture db for the duration of each test
    monkeypatch.setattr(settings, "DB_PATH", dict_db)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.mark.asyncio
async def test_dict_landing_lists_all_five(client):
    r = await client.get("/slovari")
    assert r.status_code == 200
    for needle in ("Фриш", "Кочергина", "Коссович", "Кнауэр", "Смирнов"):
        assert needle in r.text, needle
    # every dict card is available with an entry count
    assert "Скоро в корпусе" not in r.text


@pytest.mark.asyncio
async def test_dict_page_alphabet_index(client):
    r = await client.get("/slovari/frish")
    assert r.status_code == 200
    assert "Алфавитный указатель" in r.text
    assert "записей" in r.text


@pytest.mark.asyncio
async def test_frish_letter_page_and_entry_page(client):
    r = await client.get("/slovari/frish/a/d")
    assert r.status_code == 200
    assert "deva" in r.text
    # entry page by SLP1 slug
    r2 = await client.get("/slovari/frish/deva")
    assert r2.status_code == 200
    assert "देव" in r2.text
    assert "бог" in r2.text


@pytest.mark.asyncio
async def test_lookup_accepts_devanagari(client):
    r = await client.get("/slovari/lookup", params={"q": "देव"})
    # exact single match → 303 redirect to the entry page
    assert r.status_code == 303
    assert r.headers["location"].endswith("/slovari/frish/deva")


@pytest.mark.asyncio
async def test_lookup_accepts_iast_and_slp1(client):
    r = await client.get("/slovari/lookup", params={"q": "deva"})
    assert r.status_code in (200, 303)
    if r.status_code == 303:
        assert "/slovari/frish/deva" in r.headers["location"]
    else:
        assert "deva" in r.text


@pytest.mark.asyncio
async def test_reverse_ru_search_returns_badged_cards(client):
    r = await client.get("/slovari/ru/бог")
    assert r.status_code == 200
    assert "deva" in r.text
    assert "Фриш" in r.text  # dict badge on the card


@pytest.mark.asyncio
async def test_reverse_ru_search_no_result(client):
    r = await client.get("/slovari/ru/экзистенциальный")
    assert r.status_code == 200
    assert "не найдено" in r.text


@pytest.mark.asyncio
async def test_slovari_not_swallowed_by_search_catchall(client):
    """/slovari must win over /s/{query:path} (router order pin)."""
    r = await client.get("/slovari/frish")
    assert r.status_code == 200
    assert "Фриш" in r.text


@pytest.mark.asyncio
async def test_entry_404_unknown_headword(client):
    r = await client.get("/slovari/frish/zzzznotaword")
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_dict_sitemap_shard_lists_letter_and_headword_pages(client):
    """H7877 — `/sitemap-dict/{code}.xml` submits this dictionary's pages."""
    import app.routers.seo_dict as seo_dict
    seo_dict._dict_shard_cache.clear()
    r = await client.get("/sitemap-dict/frish.xml")
    assert r.status_code == 200
    locs = [e.text for e in ET.fromstring(r.text).iter(_SM_NS + "loc")]
    assert "/slovari/frish" in locs
    assert "/slovari/frish/deva" in locs         # headword page (SLP1 slug)
    assert all(loc.startswith("/slovari/frish") for loc in locs)
    # H9425: Frish headwords are stored slash-wrapped; the shard used to
    # carry no letter page at all because every entry fell into one "/"
    # bucket. The wrapping is now stripped, so the letter page is submitted
    # and a wrapping character never reaches a letter URL.
    assert "/slovari/frish/a/d" in locs
    assert not any("/a/%2F" in loc or loc.endswith("/a//") for loc in locs)
    # Helper / query-shaped pages are noindex and never submitted.
    assert not any("/lookup" in loc or "/ru/" in loc for loc in locs)
    # Every dictionary in the corpus gets its own shard headed by its page.
    for code in ("kochergina", "kossovich", "knauer", "slovar-smirnova"):
        r = await client.get(f"/sitemap-dict/{code}.xml")
        assert r.status_code == 200
        assert f"/slovari/{code}" in r.text


# ---------------------------------------------------------------- H9425
# The alphabet index of Frish and Knauer served 0 letter pages on production
# while the other three dictionaries had 6–45. Both dictionaries store every
# headword slash-wrapped (`/deva/`) and `bucket_of` keyed off the raw cell,
# so all 8,156 Frish and 3,271 Knauer entries fell into one "/" bucket. The
# same loop tried `k` before `kh` and `a` before `ai`, so none of the
# two-letter letters of the varṇamālā was ever reached in any dictionary
# (only `kṣ` and `jñ`, which it tried first).


@pytest.mark.parametrize("cell, bucket", [
    ("/deva/", "d"),                 # Frish / Knauer storage: slash-wrapped
    ("/a-/ /an-/", "a"),             # multi-headword cell: the first one keys
    ("deva", "d"),                   # unwrapped (Kochergina, Kossovich) as before
    ("/khara/", "kh"),               # longest match: an aspirate is its own letter
    ("/aikya/", "ai"),
    ("/auṣadha/", "au"),
    ("/ṭhāka/", "ṭh"),
    ("/kṣīra/", "kṣ"),               # compound buckets keep their page (H7790)
    ("/jñāna/", "jñ"),
    ("/Īdṛkṣa/ /īdṛś/", "ī"),       # upper-case IAST for ई as printed in Frish
    ("-akṣa", "-"),                  # Knauer suffix headword: own non-letter bucket
    ("", "?"),
    ("   ", "?"),
])
def test_bucket_of_strips_the_slash_wrapping_and_matches_longest(cell, bucket):
    assert dict_service.bucket_of(cell) == bucket


def test_bucket_of_reaches_every_varnamala_letter():
    """No two-letter letter is shadowed by its own one-letter prefix."""
    for letter in (*dict_service.ALPHABET_ORDER, *dict_service._COMPOUND_BUCKETS):
        assert dict_service.bucket_of(f"/{letter}a/") == letter, letter
        assert dict_service.bucket_of(f"{letter}a") == letter, letter
    order = dict_service._BUCKET_MATCH_ORDER
    assert len(order) == len(set(order)) == len(dict_service.ALPHABET_ORDER) + 2
    assert [len(b) for b in order] == sorted((len(b) for b in order), reverse=True)


def test_alphabet_sort_key_orders_by_bucket_then_normalised_headword():
    keys = [dict_service.alphabet_sort_key(c) for c in
            ("/khara/", "/āsrama/", "/aikya/", "/akṣara/", "/Kūpa/", "/aṅga/")]
    assert [k[0] for k in keys] == [dict_service.ALPHABET_POSITION[b] for b in
                                    ("kh", "ā", "ai", "a", "k", "a")]
    # Same bucket → the slash-free, NFC, case-folded headword decides (plain
    # code-point order, not a varṇamālā collation of the whole word); the raw
    # cell is only the tie-breaker.
    assert dict_service.alphabet_sort_key("/Īdṛkṣa/ /īdṛś/") == (
        dict_service.ALPHABET_POSITION["ī"], "īdṛkṣa īdṛś", "/Īdṛkṣa/ /īdṛś/")
    assert dict_service.alphabet_sort_key("/akṣara/") < dict_service.alphabet_sort_key("/alpa/")
    assert dict_service.alphabet_sort_key("/Akṣara/") < dict_service.alphabet_sort_key("/alpa/")


async def _make_dict_client(tmp_path_factory, monkeypatch, sources):
    """A private corpus.db with `sources` = [(slug, [line, …])] and a client."""
    import aiosqlite
    from app.db import create_schema
    import app.routers.seo_dict as seo_dict

    db_path = str(tmp_path_factory.mktemp("dict_h9425") / "corpus.db")
    db = await aiosqlite.connect(db_path)
    try:
        await create_schema(db)
        for sid, (slug, lines) in enumerate(sources, start=1):
            await db.execute(
                "INSERT INTO sources (id, filename, title, sort_order, slug) "
                "VALUES (?, ?, ?, ?, ?)", (sid, f"{slug}.jsonl", slug, sid, slug))
            await db.executemany(
                "INSERT INTO corpus_lines (line_text, line_html, source_id, "
                "line_num, link_id, chapter, canonical_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(t, t, sid, n, f"{slug}:e{n}", "", f"{slug}:e{n}")
                 for n, t in enumerate(lines, start=1)],
            )
        await db.commit()
    finally:
        await db.close()
    monkeypatch.setattr(settings, "DB_PATH", db_path)
    seo_dict._dict_shard_cache.clear()
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _shard_locs(ac, code):
    r = await ac.get(f"/sitemap-dict/{code}.xml")
    assert r.status_code == 200, code
    return [e.text for e in ET.fromstring(r.text).iter(_SM_NS + "loc")]


def _letter_page(code, letter):
    return f"/slovari/{code}/a/{quote(letter, safe='')}"


async def _assert_every_letter_page_resolves(ac, code, locs):
    """Every submitted letter page answers 200 and declares a canonical."""
    letters = [loc for loc in locs if f"/slovari/{code}/a/" in loc]
    assert letters, f"{code}: shard carries no letter page"
    for loc in letters:
        r = await ac.get(loc)
        assert r.status_code == 200, loc
        canonical = re.search(r'<link rel="canonical" href="([^"]*)"', r.text)
        assert canonical, loc
        assert unquote(canonical.group(1)).endswith(
            unquote(loc)), (loc, canonical.group(1))
        assert 'name="robots" content="noindex' not in r.text, loc
    return letters


@pytest.mark.asyncio
async def test_slash_wrapped_dictionaries_get_letter_pages_back(tmp_path_factory,
                                                                 monkeypatch):
    """H9425 — Frish and Knauer shards submit letter pages that resolve."""
    ac = await _make_dict_client(tmp_path_factory, monkeypatch, [
        ("frish", [FRISH_LINE, FRISH_KHARA_LINE, FRISH_AIKYA_LINE, FRISH_THAKA_LINE]),
        ("knauer", [KNAUER_LINE, KNAUER_SUFFIX_LINE, KNAUER_ARKA_LINE]),
    ])
    async with ac:
        frish = await _shard_locs(ac, "frish")
        assert frish[0] == "/slovari/frish"
        assert {l for l in frish if "/a/" in l} == {
            _letter_page("frish", "d"), _letter_page("frish", "kh"),
            _letter_page("frish", "ai"), _letter_page("frish", "ṭh"),
        }
        await _assert_every_letter_page_resolves(ac, "frish", frish)
        # Every headword page is still submitted — the fix adds pages, it
        # never trades them for letter pages.
        assert {"/slovari/frish/deva", "/slovari/frish/Kara",
                "/slovari/frish/Ekya", "/slovari/frish/WAka"} <= set(frish)

        knauer = await _shard_locs(ac, "knauer")
        # The hyphen-led suffix headwords are a bucket of their own; it is not
        # a letter, so it is not submitted — but its headword page is.
        assert [l for l in knauer if "/a/" in l] == [_letter_page("knauer", "a")]
        assert {"/slovari/knauer/aMSa", "/slovari/knauer/-akza",
                "/slovari/knauer/arka"} <= set(knauer)
        await _assert_every_letter_page_resolves(ac, "knauer", knauer)
        r = await ac.get("/slovari/knauer/a/-")
        assert r.status_code == 200 and "-akṣa" in r.text

        # The pages themselves agree with the sitemap: the dictionary page
        # links every letter page and no wrapping-character URL, a letter page
        # lists its words, and an entry page links back to its letter. The
        # templates spell the letter raw where the sitemap percent-encodes it;
        # a browser encodes the href on the way out, so compare decoded.
        r = await ac.get("/slovari/frish")
        for letter in ("d", "kh", "ai", "ṭh"):
            assert f'href="/slovari/frish/a/{letter}"' in r.text, letter
        assert "/a//'" not in r.text and "/a/%2F" not in r.text
        r = await ac.get(_letter_page("frish", "kh"))
        # only the aspirate's page carries khara; deva stays on its own page
        assert 'href="/slovari/frish/Kara"' in r.text
        assert 'href="/slovari/frish/deva"' not in r.text
        assert 'href="/slovari/frish/deva"' in (await ac.get(_letter_page("frish", "d"))).text
        r = await ac.get("/slovari/frish/WAka")
        assert r.status_code == 200
        assert f'href="/slovari/frish/a/ṭh"' in r.text


# ------------------------------------------------------------ own data
# The tracked jsonl is what production ingests (H7790 owns the files; this
# handoff reads them and changes none). Mojibake the repair left flagged is
# pinned as a dated exception, never silently bucketed into a Sanskrit letter.
_KNOWN_NON_SANSKRIT_LETTERS = {"frish": {"р"}, "knauer": set()}   # H9425, 29-12-2026
_DICT_JSONL = Path(__file__).resolve().parents[1] / "corpus_builder" / "jsonl"


def _jsonl_rows(work):
    path = _DICT_JSONL / f"{work}.jsonl"
    if not path.is_file():
        pytest.skip(f"{path.name} is not on disk")
    with path.open(encoding="utf-8") as fh:
        return [(n, json.loads(line)) for n, line in enumerate(fh, start=1)
                if line.strip()]


@pytest.mark.parametrize("work", ["frish", "knauer"])
def test_h9425_own_data_every_headword_lands_in_a_letter_bucket(work):
    rows = _jsonl_rows(work)
    entries = [dict_service.parse_line(work, row["text"], row.get("html", ""),
                                       row["id"], n) for n, row in rows]
    index = dict_service.alphabet_index(entries)
    # nobody is dropped, and the one-bucket symptom is gone
    assert sum(i["count"] for i in index) == len(entries) > 3000
    assert len(index) > 1 and "/" not in {i["letter"] for i in index}
    letters = {i["letter"] for i in index if i["letter"].isalpha()}
    sanskrit = set(dict_service.ALPHABET_ORDER) | set(dict_service._COMPOUND_BUCKETS)
    assert letters - sanskrit == _KNOWN_NON_SANSKRIT_LETTERS[work]
    assert letters & sanskrit                       # letter_pages > 0
    # The shard stays under the sitemap cap, so no headword page is de-listed
    # in favour of the alphabet pages.
    import app.routers.seo_dict as seo_dict
    slugs = {e.slug for e in entries}
    assert 1 + len(letters) + len(slugs) <= seo_dict._SITEMAP_URL_CAP
    # each bucket really holds the words the route will filter it with
    by_bucket = {}
    for e in entries:
        by_bucket.setdefault(dict_service.bucket_of(e.iast or e.cyr or ""), []).append(e)
    assert {i["letter"] for i in index} == set(by_bucket)
    assert all(by_bucket[i["letter"]] for i in index)


@pytest.mark.asyncio
@pytest.mark.parametrize("work", ["frish", "knauer"])
async def test_h9425_own_data_shard_letters_all_resolve(tmp_path_factory, monkeypatch,
                                                        work):
    """End to end over the real lines: shard locs == pages that answer 200."""
    rows = _jsonl_rows(work)
    entries = [dict_service.parse_line(work, row["text"], row.get("html", ""),
                                       row["id"], n) for n, row in rows]
    ac = await _make_dict_client(tmp_path_factory, monkeypatch,
                                 [(work, [row["text"] for _, row in rows])])
    async with ac:
        locs = await _shard_locs(ac, work)
        letters = await _assert_every_letter_page_resolves(ac, work, locs)
        assert len(letters) >= 30, work
        assert len(locs) == 1 + len(letters) + len({e.slug for e in entries})
