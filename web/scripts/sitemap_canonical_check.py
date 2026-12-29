#!/usr/bin/env python3
"""H9426 — every dictionary sitemap loc must equal the canonical of the page
it points to.

A sitemap `<loc>` is percent-encoded (`quote(slug, safe="")`, a space is
`%20`) while the dictionary layer built its canonical from the decoded
`request.url.path` (a raw space). Crawlers normalise the difference, but a
sitemap loc must equal the page canonical, so this script reads the locs of
every `/sitemap-dict/*.xml` shard and compares each with the
`<link rel="canonical">` of the page it serves.

Stdlib only, read-only against the site.

    python web/scripts/sitemap_canonical_check.py                 # every loc
    python web/scripts/sitemap_canonical_check.py --limit 400     # sample
    python web/scripts/sitemap_canonical_check.py --base http://127.0.0.1:8000

Exit 0 only on zero mismatches.
"""

from __future__ import annotations

import argparse
import random
import re
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from urllib.parse import urljoin
from urllib.request import Request, urlopen

SM_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
CANON_RE = re.compile(r'<link[^>]*rel="canonical"[^>]*href="([^"]+)"', re.IGNORECASE)
UA = "samudra-sitemap-canonical-check/1.0 (H9426)"


def fetch(url: str, timeout: float) -> str:
    req = Request(url, headers={"User-Agent": UA, "Accept-Encoding": "identity"})
    with urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def shard_locs(base: str, timeout: float) -> dict[str, list[str]]:
    """loc lists per shard, discovered from /sitemap.xml (never hard-coded)."""
    idx = ET.fromstring(fetch(urljoin(base, "/sitemap.xml"), timeout))
    out: dict[str, list[str]] = {}
    for s in idx.findall(SM_NS + "sitemap"):
        loc = s.findtext(SM_NS + "loc") or ""
        if "/sitemap-dict/" not in loc:
            continue
        root = ET.fromstring(fetch(loc, timeout))
        out[loc] = [u.findtext(SM_NS + "loc") or "" for u in root.findall(SM_NS + "url")]
    return out


def check_one(base: str, loc: str, timeout: float) -> str | None:
    """None when the page canonical equals the loc, else a mismatch line."""
    url = urljoin(base, loc)
    try:
        body = fetch(url, timeout)
    except Exception as exc:  # noqa: BLE001 — reported as a failure line
        return f"{loc}\tFETCH-ERROR {exc}"
    m = CANON_RE.search(body)
    canon = unescape(m.group(1)) if m else ""
    if canon == url:
        return None
    kind = "NO-CANONICAL" if not canon else "MISMATCH"
    return f"{loc}\t{kind}\tcanonical={canon}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="https://samudra.samskrte.ru")
    ap.add_argument("--limit", type=int, default=0,
                    help="check at most N locs per shard (random, seeded); 0 = all")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--show", type=int, default=15, help="print at most N mismatches")
    a = ap.parse_args(argv)

    shards = shard_locs(a.base, a.timeout)
    if not shards:
        print("FAIL no /sitemap-dict/ shard in the sitemap index")
        return 1

    jobs: list[tuple[str, str]] = []
    for shard, locs in shards.items():
        # Every loc with a reserved or non-ASCII byte is where encoders
        # disagree, so those are always checked; the rest is the sample.
        risky = [l for l in locs if "%" in l]
        plain = [l for l in locs if "%" not in l]
        if a.limit:
            plain = random.Random(20261228).sample(plain, min(a.limit, len(plain)))
        picked = risky + plain
        print(f"shard {shard.rsplit('/', 1)[-1]}: {len(locs)} locs, "
              f"{len(risky)} percent-encoded, checking {len(picked)}")
        jobs += [(shard, l) for l in picked if l]

    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        results = list(pool.map(lambda j: check_one(a.base, j[1], a.timeout), jobs))
    bad = [r for r in results if r]
    per_shard: dict[str, int] = {}
    for shard, r in zip((j[0] for j in jobs), results):
        if r:
            per_shard[shard] = per_shard.get(shard, 0) + 1
    for shard in shards:
        print(f"  {shard.rsplit('/', 1)[-1]}: {per_shard.get(shard, 0)} mismatches")
    for line in bad[: a.show]:
        print(f"  {line}")
    if len(bad) > a.show:
        print(f"  … {len(bad) - a.show} more")
    verdict = "PASS" if not bad else "FAIL"
    print(f"{verdict} loc/canonical: checked={len(jobs)} mismatches={len(bad)} "
          f"base={a.base}")
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())
