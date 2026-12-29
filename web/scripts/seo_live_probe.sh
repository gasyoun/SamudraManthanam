#!/usr/bin/env bash
# Live SEO probe for samudra.samskrte.ru (H7877). Committed 28-12-2026 so a
# verifier re-runs the same set instead of a /tmp copy. Prints RAW evidence (head tags, robots meta,
# sitemap parse) so a verifier can re-run it and compare quotes.
# Usage: bash h7877_verify.sh <DEPLOY_DATE YYYY-MM-DD>
set -uo pipefail
BASE="${BASE:-https://samudra.samskrte.ru}"
DEPLOY_DATE="${1:?usage: h7877_verify.sh <DEPLOY_DATE>}"
T="$(mktemp -d "${TMPDIR:-/tmp}/h7877.XXXXXX")"
fail=0
ok()   { printf 'PASS  %s\n' "$1"; }
bad()  { printf 'FAIL  %s\n' "$1"; fail=$((fail+1)); }
get()  { curl -sS -m 40 -o "$T/$2" -w '%{http_code} %{time_total}' "$BASE$1"; }

echo "=== base=$BASE  deploy_date=$DEPLOY_DATE  at=$(date -u +%Y-%m-%dT%H:%M:%SZ) ==="

# 1) health
code=$(get /api/health health.json); echo "--- GET /api/health -> $code"
grep -q '"status":"ok"' "$T/health.json" && ! grep -q '"ok":false' "$T/health.json" && ok "health status=ok, no component reports ok:false ($(head -c 150 "$T/health.json"))" || bad "health: $(head -c 200 "$T/health.json")"

# 2) home
code=$(get / home.html); echo "--- GET / -> $code"
echo "--- raw head lines (title/description/robots/canonical):"
grep -n -i -E '<title>|name="description"|name="robots"|rel="canonical"' "$T/home.html" | cut -c1-230
echo "--- raw H1 lines:"
grep -n -i -E '<h1[ >]|</h1>' "$T/home.html" | cut -c1-200
h1n=$(grep -o -i '<h1[ >]' "$T/home.html" | wc -l | tr -d ' ')
[ "${code%% *}" = 200 ] && [ "$h1n" = 1 ] && ok "home: exactly one H1" || bad "home: http=$code h1_count=$h1n"
grep -q '<h1 class="home-title">Санскритско-русский словарь онлайн</h1>' "$T/home.html" && ok "home: H1 text is the baseline string" || bad "home: H1 text"
canon=$(grep -o 'rel="canonical" href="[^"]*"' "$T/home.html" | head -1)
[ "$canon" = 'rel="canonical" href="https://samudra.samskrte.ru/"' ] && ok "home: canonical self-referential" || bad "home: canonical '$canon'"
desc=$(grep -o 'name="description" content="[^"]*"' "$T/home.html" | head -1)
echo "$desc" | grep -q -E '[А-Яа-яЁё]' && ! grep -q 'Poiskovaya' "$T/home.html" && ok "home: description is Russian, no translit placeholder" || bad "home: description: $desc"
grep -q 'href="/slovari"' "$T/home.html" && ok "home: links to /slovari" || bad "home: no /slovari link"

# 3) /s/ result page -> noindex,follow
code=$(get "/s/?q=deva" s.html); echo "--- GET /s/?q=deva -> $code"
grep -n -i 'name="robots"' "$T/s.html" | cut -c1-160
[ "${code%% *}" = 200 ] && grep -q 'name="robots" content="noindex,follow"' "$T/s.html" && ok "/s/ result page: noindex,follow" || bad "/s/ result page: http=$code"
code=$(get "/s/svasti" s2.html); echo "--- GET /s/svasti -> $code"
grep -q 'name="robots" content="noindex,follow"' "$T/s2.html" && ok "/s/svasti (pretty path): noindex,follow" || bad "/s/svasti noindex"
# H9428 (29-12-2026): the result page is bounded — under 500 KB and under 2 s.
# It used to ship every hit in one document: 5,771,270 B, 7.2 s on a retry.
sz=$(wc -c < "$T/s2.html" | tr -d ' '); pt="${code#* }"
if [ "${code%% *}" = 200 ] && [ "$sz" -lt 500000 ] && awk -v t="$pt" 'BEGIN{exit !(t+0 < 2)}'; then
  ok "/s/svasti is bounded: ${sz} B in ${pt}s (< 500000 B, < 2 s)"
else
  bad "/s/svasti unbounded: http=$code bytes=$sz (limits: < 500000 B, < 2 s)"
fi
echo "--- robots.txt (must NOT disallow /s/, else the tag is never seen):"
get /robots.txt robots.txt >/dev/null; cat "$T/robots.txt"
grep -q -i -E '^Disallow: /s' "$T/robots.txt" && bad "robots.txt blocks /s/" || ok "robots.txt leaves /s/ crawlable"

# 4) sitemap-core: parses, lastmod >= deploy date, dictionary landings present
code=$(get /sitemap-core.xml core.xml); echo "--- GET /sitemap-core.xml -> $code  bytes=$(wc -c < "$T/core.xml" | tr -d ' ')"
python3 - "$T/core.xml" "$DEPLOY_DATE" <<'PY' || fail=$((fail+1))
import sys, xml.etree.ElementTree as ET
path, deploy = sys.argv[1], sys.argv[2]
ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
root = ET.parse(path).getroot()            # raises on malformed XML
urls = root.findall(ns + "url")
locs = [u.findtext(ns + "loc") for u in urls]
lms = [u.findtext(ns + "lastmod") for u in urls]
print(f"PASS  sitemap-core parses: {len(urls)} <url>, lastmod values={sorted(set(lms))}")
stale = sorted({l for l in lms if not l or l < deploy})
print(("FAIL" if stale else "PASS") + f"  every lastmod >= deploy date {deploy}" + (f" (stale: {stale})" if stale else ""))
home = [l for l in locs if l.rstrip("/") == "https://samudra.samskrte.ru"]
need = ["/slovari", "/slovari/frish", "/slovari/kochergina", "/slovari/kossovich", "/slovari/knauer", "/slovari/slovar-smirnova"]
miss = [n for n in need if not any(l.endswith(n) for l in locs)] + (["/"] if not home else [])
have = [n for n in need if n not in miss] + (["/"] if home else [])
print(("PASS" if not miss else "FAIL") + f"  core carries {len(have)}/7: {have}" + (f" MISSING={miss}" if miss else ""))
assert not stale and not miss
PY
echo "--- raw first 3 <url> of sitemap-core:"; grep -o '<url>.*</url>' "$T/core.xml" | head -3 | cut -c1-260
grep -o '<url><loc>[^<]*</loc>' "$T/core.xml" | grep -c '/slovari' | sed 's/^/--- dictionary URLs in core: /'

# 5) sitemap index + shards
code=$(get /sitemap.xml index.xml); echo "--- GET /sitemap.xml -> $code"
python3 - "$T/index.xml" "$DEPLOY_DATE" <<'PY' || fail=$((fail+1))
import sys, xml.etree.ElementTree as ET
ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
root = ET.parse(sys.argv[1]).getroot()
kids = [(s.findtext(ns+"loc"), s.findtext(ns+"lastmod")) for s in root.findall(ns+"sitemap")]
print("PASS  sitemap index parses; children:")
for loc, lm in kids: print(f"        {lm or '-':<10} {loc}")
bad = [k for k in kids if k[0].endswith(("/sitemap-core.xml",)) and (not k[1] or k[1] < sys.argv[2])]
print(("FAIL  core index entry lastmod stale: " + str(bad)) if bad else "PASS  index entry for core has lastmod >= deploy date")
assert not bad
PY
# 5b) EVERY child the index advertises must answer inside a hard timeout.
#     A verifier found (28-12-2026) that this probe skipped 2 of the 8 children
#     and printed ALL PASS while /sitemap-sources.xml hung: a child that times
#     out or is not well-formed XML is a FAIL, and the list is discovered from
#     the index — never hard-coded here.
python3 - "$T/index.xml" <<'PY' > "$T/children.txt"
import sys, xml.etree.ElementTree as ET
ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
for s in ET.parse(sys.argv[1]).getroot().findall(ns + "sitemap"):
    print(s.findtext(ns + "loc"))
PY
echo "--- every child of the index (discovered from /sitemap.xml): $(wc -l < "$T/children.txt" | tr -d ' ')"
while IFS= read -r loc; do
  [ -n "$loc" ] || continue
  path="${loc#"$BASE"}"
  out=$(curl -sS -m "${CHILD_TIMEOUT:-25}" -o "$T/child.xml" -w '%{http_code} %{time_total}s' "$loc" 2>&1); rc=$?
  if [ $rc -ne 0 ]; then
    bad "child $path: no answer within ${CHILD_TIMEOUT:-25}s or transport error (curl rc=$rc)"
  elif [ "${out%% *}" = 200 ] && python3 -c "import xml.etree.ElementTree as E,sys; E.parse(sys.argv[1])" "$T/child.xml" 2>/dev/null; then
    ok "child $path -> 200 in ${out##* }, well-formed"
  else
    bad "child $path -> $out"
  fi
done < "$T/children.txt"

for c in frish kochergina kossovich knauer slovar-smirnova; do
  code=$(get "/sitemap-dict/$c.xml" "d_$c.xml"); n=$(grep -o '<url>' "$T/d_$c.xml" | wc -l | tr -d ' '); letters=$(grep -o '<url><loc>[^<]*/a/[^<]*</loc>' "$T/d_$c.xml" | wc -l | tr -d ' ')
  python3 -c "import xml.etree.ElementTree as E,sys; E.parse(sys.argv[1])" "$T/d_$c.xml" 2>/dev/null && wf=well-formed || wf=MALFORMED
  echo "--- shard $c: http=$code urls=$n letter_pages=$letters $wf"
  [ "${code%% *}" = 200 ] && [ "$wf" = well-formed ] && [ "$n" -ge 1 ] && ok "shard $c serves (>=1 url, <= 50000: $([ "$n" -le 50000 ] && echo yes || echo NO))" || bad "shard $c"
  # H9425: a shard with 0 letter pages means bucket_of collapsed the dictionary
  # into one non-letter bucket (Frish and Knauer shipped exactly that).
  [ "$letters" -ge 1 ] && ok "shard $c carries letter pages ($letters)" || bad "shard $c carries 0 letter pages"
done
echo "--- shard total urls: $(cat "$T"/d_*.xml | grep -o '<url>' | wc -l | tr -d ' ')  (57,736 headwords expected across shards)"
# H9428 (29-12-2026): every dictionary shard answers in under 2 s, on two
# consecutive passes. A cold worker (two per deploy) used to stack one full
# unindexed pass per request on the event loop — 12.7 s for kochergina right
# after the 28-12-2026 deploy; builds are coalesced and rendered off-loop now.
for pass in 1 2; do
  slow=0
  for c in frish kochergina kossovich knauer slovar-smirnova; do
    out=$(curl -sS -m "${CHILD_TIMEOUT:-25}" -o /dev/null -w '%{http_code} %{time_total}' "$BASE/sitemap-dict/$c.xml"); rc=$?
    if [ $rc -ne 0 ] || [ "${out%% *}" != 200 ] || ! awk -v t="${out#* }" 'BEGIN{exit !(t+0 < 2)}'; then
      bad "shard timing pass $pass: $c -> ${out:-no answer (curl rc=$rc)} (limit: < 2 s)"; slow=$((slow+1))
    fi
  done
  [ $slow -eq 0 ] && ok "shard timing pass $pass: all 5 shards under 2 s"
done
echo "--- raw head of kochergina shard:"; head -c 330 "$T/d_kochergina.xml"; echo
echo "--- Frish: non-letter bucket must not be submitted:"; grep -c -E '/a/%2F|/a//<|/a//<' "$T/d_frish.xml" | sed 's/^/    garbage letter urls: /'

# 5c) H9425: every letter page the Frish and Knauer shards submit must
#     resolve 200, declare a canonical and not be noindex. The list is read
#     from the shard that was just fetched, never hard-coded.
for c in frish knauer; do
  grep -o '<url><loc>[^<]*/a/[^<]*</loc>' "$T/d_$c.xml" | sed -e 's/^<url><loc>//' -e 's#</loc>$//' > "$T/letters_$c.txt"
  lp_n=0; lp_bad=0
  while IFS= read -r loc; do
    [ -n "$loc" ] || continue
    lp_n=$((lp_n+1))
    case "$loc" in http*) url="$loc";; *) url="$BASE$loc";; esac
    out=$(curl -sS -m "${LETTER_TIMEOUT:-20}" -o "$T/lp.html" -w '%{http_code} %{time_total}s' "$url" 2>&1); rc=$?
    if [ $rc -ne 0 ] || [ "${out%% *}" != 200 ]; then
      bad "letter page ${loc#"$BASE"} -> ${out:-no answer (curl rc=$rc)}"; lp_bad=$((lp_bad+1))
    elif ! grep -q 'rel="canonical"' "$T/lp.html" || grep -q 'name="robots" content="noindex' "$T/lp.html"; then
      bad "letter page ${loc#"$BASE"}: canonical missing or noindex"; lp_bad=$((lp_bad+1))
    fi
  done < "$T/letters_$c.txt"
  if [ "$lp_n" -ge 1 ] && [ $lp_bad -eq 0 ]; then ok "shard $c: all $lp_n letter pages resolve 200 with a canonical"; fi
done

# 6) a submitted headword page really resolves 200 with canonical
code=$(get "/slovari/kochergina/a/a" letter.html); echo "--- GET /slovari/kochergina/a/a -> $code"
grep -n -i -E 'rel="canonical"|name="robots"' "$T/letter.html" | cut -c1-170

echo "=== RESULT: $([ $fail -eq 0 ] && echo ALL PASS || echo "$fail FAILURES") ==="
rm -rf "$T"; exit $([ $fail -eq 0 ] && echo 0 || echo 1)
