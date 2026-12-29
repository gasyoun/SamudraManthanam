"""H7877 — SEO baseline: home H1/canonical/description, `noindex,follow` on
result pages, and the sitemap (deploy-date lastmod floor + dictionary URLs).

Every assertion here mirrors one line of the handoff's acceptance so a
regression names the exact baseline item it broke.
"""

import logging
import re
import xml.etree.ElementTree as ET
from datetime import date
from html import unescape
from types import SimpleNamespace

import aiosqlite
import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

import app.routers.seo as seo
import app.routers.seo_dict as seo_dict
from app.main import app
from app.routers.home import HOME_DESCRIPTION
from app.services import dict_service
from app.services.dict_service import DICTS
from app.settings import DEFAULT_SITE_DESCRIPTION, Settings, settings

client = TestClient(app)

H1 = "Санскритско-русский словарь онлайн"
SM_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
SHARDS = tuple(f"/sitemap-dict/{code}.xml" for code in DICTS)
EVERY_SITEMAP = (
    "/sitemap.xml",
    "/sitemap-core.xml",
    "/sitemap-sources.xml",
    "/sitemap-compare.xml",
) + SHARDS


def _locs(body: str) -> list[str]:
    return [e.text for e in ET.fromstring(body).iter(SM_NS + "loc")]


def _meta_description(body: str) -> str:
    m = re.search(r'<meta name="description" content="([^"]*)"', body)
    assert m, "no meta description rendered"
    return unescape(m.group(1))


@pytest.fixture
def deploy_date(monkeypatch):
    """Pin the app-deploy date the sitemap lastmod floor reads, and start
    every test with empty shard caches (monkeypatched data is not a key)."""

    def _set(value: str) -> None:
        monkeypatch.setattr(seo, "_APP_CODE_DATE", value)

    seo_dict._dict_shard_cache.clear()
    yield _set
    seo_dict._dict_shard_cache.clear()


@pytest_asyncio.fixture
async def corpus_built():
    """`corpus_meta.generated_at` = 2026-05-17, removed again afterwards."""
    db = await aiosqlite.connect(settings.DB_PATH)
    await db.execute(
        "INSERT OR REPLACE INTO corpus_meta (key, value) "
        "VALUES ('generated_at', '2026-05-17T12:34:56.789012')"
    )
    await db.commit()
    await db.close()
    yield "2026-05-17"
    db = await aiosqlite.connect(settings.DB_PATH)
    await db.execute("DELETE FROM corpus_meta WHERE key = 'generated_at'")
    await db.commit()
    await db.close()


# ── home page ───────────────────────────────────────────────────────────────


def test_home_has_exactly_one_h1_and_it_is_the_russian_baseline_one():
    body = client.get("/").text
    h1s = re.findall(r"<h1\b[^>]*>(.*?)</h1>", body, flags=re.S)
    assert len(h1s) == 1, f"expected one H1, got {len(h1s)}"
    assert h1s[0].strip() == H1


def test_home_description_is_russian_and_names_the_dictionary():
    body = client.get("/").text
    description = _meta_description(body)
    assert description == HOME_DESCRIPTION
    assert re.search(r"[А-Яа-яЁё]", description), "description is not Russian"
    assert "Poiskovaya" not in body


def test_home_canonical_is_self_referential(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "https://samudra.samskrte.ru")
    body = client.get("/").text
    canon = re.findall(r'<link rel="canonical" href="([^"]+)"', body)
    assert canon == ["https://samudra.samskrte.ru/"]


def test_home_canonical_is_root_relative_without_a_public_base(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_BASE_URL", "")
    body = client.get("/").text
    canon = re.findall(r'<link rel="canonical" href="([^"]+)"', body)
    assert canon == ["/"]


def test_home_links_to_the_dictionary_section():
    # First crawl path from the home page to the H7790 dictionary pages.
    assert 'href="/slovari"' in client.get("/").text


# ── result pages ────────────────────────────────────────────────────────────


def test_result_page_with_hits_serves_noindex_follow():
    r = client.get("/s/svasti")
    assert r.status_code == 200
    assert 'name="robots" content="noindex,follow"' in r.text
    # still crawlable: no page is blocked in robots.txt, so the tag is seen
    assert "Disallow: /s/" not in client.get("/robots.txt").text


# ── SITE_DESCRIPTION stays Russian ──────────────────────────────────────────


def test_transliterated_site_description_is_replaced_by_the_russian_default(caplog):
    caplog.set_level(logging.WARNING)
    s = Settings(
        _env_file=None,
        SITE_DESCRIPTION="Poiskovaya sistema po sanskrito-russkomu parallel'nomu korpusu.",
    )
    assert s.SITE_DESCRIPTION == DEFAULT_SITE_DESCRIPTION
    assert "Cyrillic" in caplog.text


def test_russian_site_description_is_kept_as_configured():
    s = Settings(_env_file=None, SITE_DESCRIPTION="Санскритско-русский словарь онлайн.")
    assert s.SITE_DESCRIPTION == "Санскритско-русский словарь онлайн."


# ── sitemap lastmod: later of the corpus build and the app deploy ───────────


def test_app_content_date_is_a_well_formed_date_not_in_the_future():
    value = seo._compute_app_content_date()
    if not value:  # nothing stat'able — allowed, the floor is then unknown
        return
    assert re.match(r"^\d{4}-\d{2}-\d{2}$", value)
    assert value <= date.today().isoformat()


def test_core_lastmod_is_the_later_of_corpus_and_deploy_date(corpus_built, deploy_date):
    deploy_date("2026-12-27")
    core = client.get("/sitemap-core.xml").text
    assert core.count("<lastmod>2026-12-27</lastmod>") == core.count("<url>")
    assert corpus_built not in core


def test_leaf_sitemaps_keep_the_corpus_only_lastmod(corpus_built, deploy_date):
    deploy_date("2026-12-27")
    sources = client.get("/sitemap-sources.xml").text
    assert sources.count(f"<lastmod>{corpus_built}</lastmod>") == sources.count("<url>")
    assert "2026-12-27" not in sources
    assert "2026-12-27" not in client.get("/sitemap-compare.xml").text


def test_index_carries_the_hub_lastmod_on_core_and_shards_only(
    corpus_built, deploy_date
):
    deploy_date("2026-12-27")
    idx = client.get("/sitemap.xml").text
    assert idx.count("<lastmod>2026-12-27</lastmod>") == 1 + len(DICTS)
    assert idx.count(f"<lastmod>{corpus_built}</lastmod>") == 2


def test_core_lastmod_floors_to_the_deploy_date_without_corpus_meta(deploy_date):
    deploy_date("2026-12-27")
    core = client.get("/sitemap-core.xml").text
    assert core.count("<lastmod>2026-12-27</lastmod>") == core.count("<url>")
    assert "<lastmod>" not in client.get("/sitemap-sources.xml").text


def test_core_lastmod_keeps_the_corpus_date_when_the_corpus_is_newer(
    corpus_built, deploy_date
):
    deploy_date("2026-01-01")
    core = client.get("/sitemap-core.xml").text
    assert core.count(f"<lastmod>{corpus_built}</lastmod>") == core.count("<url>")
    assert "2026-01-01" not in core


# ── sitemap contents ────────────────────────────────────────────────────────


def test_core_lists_the_dictionary_landing_and_every_loaded_dictionary(
    deploy_date, monkeypatch
):
    deploy_date("")

    async def all_five(db):
        return {code: i for i, code in enumerate(DICTS, start=1)}

    monkeypatch.setattr(dict_service, "resolve_dict_source_ids", all_five)
    locs = _locs(client.get("/sitemap-core.xml").text)
    assert "/slovari" in locs
    for code in DICTS:
        assert f"/slovari/{code}" in locs
    assert len(locs) == len(set(locs)), "duplicate URL in the core sitemap"


def test_core_never_submits_a_dictionary_that_is_not_in_the_corpus(deploy_date):
    # The default fixture corpus has no dictionary sources; a missing one
    # renders a noindex page, so only the (always indexable) landing is due.
    deploy_date("")
    locs = _locs(client.get("/sitemap-core.xml").text)
    assert "/slovari" in locs
    assert not [loc for loc in locs if loc.startswith("/slovari/")]


def test_index_references_one_shard_per_dictionary_and_each_shard_is_xml(deploy_date):
    deploy_date("")
    idx = client.get("/sitemap.xml").text
    for path in SHARDS:
        assert f"<loc>{path}</loc>" in idx
        r = client.get(path)
        assert r.status_code == 200, path
        ET.fromstring(r.text)


def test_every_sitemap_parses(corpus_built, deploy_date):
    deploy_date("2026-12-27")
    for path in EVERY_SITEMAP:
        ET.fromstring(client.get(path).text)


def test_no_sitemap_lists_a_noindex_result_page_or_a_dict_helper(deploy_date):
    deploy_date("")
    for path in EVERY_SITEMAP[1:]:
        body = client.get(path).text
        assert "/s/" not in body, path
        assert "/search" not in body, path
        assert "/slovari/lookup" not in body, path
        assert "/slovari/ru/" not in body, path


def test_shard_lists_only_its_own_dictionary(deploy_date, monkeypatch):
    deploy_date("")

    async def fake_ids(db):
        return {"frish": 1}

    async def fake_index(db, db_path, version, sid, code):
        return [SimpleNamespace(iast="deva", cyr="", slug="deva")]

    monkeypatch.setattr(dict_service, "resolve_dict_source_ids", fake_ids)
    monkeypatch.setattr(dict_service, "get_dict_index", fake_index)
    locs = _locs(client.get("/sitemap-dict/frish.xml").text)
    assert locs == ["/slovari/frish", "/slovari/frish/a/d", "/slovari/frish/deva"]
    # A dictionary with no source in the corpus serves a valid empty shard.
    assert _locs(client.get("/sitemap-dict/knauer.xml").text) == []


def test_shard_degrades_to_alphabet_pages_over_the_url_cap(
    deploy_date, monkeypatch, caplog
):
    deploy_date("")
    caplog.set_level(logging.WARNING)
    fake = [
        SimpleNamespace(iast=f"deva{i}", cyr="", slug=f"d{i}")
        for i in range(seo_dict._SITEMAP_URL_CAP)
    ]

    async def fake_ids(db):
        return {"frish": 1}

    async def fake_index(db, db_path, version, sid, code):
        return fake

    monkeypatch.setattr(dict_service, "resolve_dict_source_ids", fake_ids)
    monkeypatch.setattr(dict_service, "get_dict_index", fake_index)
    body = client.get("/sitemap-dict/frish.xml").text
    assert _locs(body) == ["/slovari/frish", "/slovari/frish/a/d"]
    assert "exceed" in caplog.text


# ── H9426: a shard loc must equal the canonical of the page it points to ────

def _canonical(body: str) -> str:
    m = re.search(r'<link rel="canonical" href="([^"]+)"', body)
    assert m, "no canonical rendered"
    return unescape(m.group(1))


def test_shard_loc_equals_page_canonical_for_a_slug_with_a_space(
    deploy_date, monkeypatch
):
    """The shard quotes the slug (space → %20); the page canonical is built
    from the decoded path, so before H9426 it carried the raw space."""
    deploy_date("")
    entry = dict_service.DictEntry("x", 1, iast="/A abl./")

    async def fake_ids(db):
        return {"frish": 1}

    async def fake_index(db, db_path, version, sid, code):
        return [entry]

    monkeypatch.setattr(dict_service, "resolve_dict_source_ids", fake_ids)
    monkeypatch.setattr(dict_service, "get_dict_index", fake_index)
    # The entry-page route calls the name it imported itself.
    from app.routers import dict as dict_router
    monkeypatch.setattr(dict_router, "get_dict_index", fake_index)
    monkeypatch.setattr(dict_router, "resolve_dict_source_ids", fake_ids, raising=False)
    locs = _locs(client.get("/sitemap-dict/frish.xml").text)
    entry_loc = [
        l for l in locs if "/a/" not in l and not l.endswith("/frish")
    ]
    # iast_to_slp1 lower-cases the stem: the slug is `a abl.`
    assert entry_loc == ["/slovari/frish/a%20abl."]
    # Ask for the loc exactly as the sitemap spells it.
    page = client.get(entry_loc[0])
    assert page.status_code == 200
    assert " " not in _canonical(page.text), _canonical(page.text)
    assert _canonical(page.text).endswith(entry_loc[0])
    assert f'<meta property="og:url" content="{_canonical(page.text)}"' in page.text


def test_letter_page_and_landing_canonical_equal_the_shard_loc(deploy_date):
    deploy_date("")
    for code in DICTS:
        for loc in _locs(client.get(f"/sitemap-dict/{code}.xml").text):
            if "/a/" not in loc:
                continue
            page = client.get(loc)
            assert page.status_code == 200, loc
            canon = _canonical(page.text)
            assert " " not in canon
            assert canon.endswith(loc), (loc, canon)
