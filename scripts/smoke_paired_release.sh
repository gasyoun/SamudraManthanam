#!/bin/bash
# Paired-release staging smoke for SamudraManthanam (H8810 · Q82–Q88).
#
# Runs the release-acceptance checks against ONE app+corpus pair behind a base
# URL: five Russian dictionaries (one known entry and one known miss each),
# one Russian reverse-search hit, one stable passage link, one legacy saved
# reference and one deliberately unresolved reference. Prints one
# PASS/FAIL line per check plus a summary; exits non-zero if any check fails.
#
# Usage:
#   scripts/smoke_paired_release.sh [BASE_URL]
#   BASE_URL defaults to http://127.0.0.1:8011 (staging instance).
#
# Portability: bash + curl + grep only. No GNU-only flags (runs on the Debian
# LXC *and* macOS/BSD).
set -uo pipefail

BASE="${1:-http://127.0.0.1:8011}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

PASS=0
FAIL=0

say() { printf '%s\n' "$*"; }

# check NAME EXPECTED_CODES URL [NEEDLE]
#   EXPECTED_CODES: pipe-separated HTTP codes that count as pass
#   NEEDLE (optional): fixed string that must appear in the body
check() {
  local name="$1" want="$2" url="$3" needle="${4:-}"
  local body="$TMP/body" code
  code="$(curl -sS -m 45 -o "$body" -w '%{http_code}' "$BASE$url" 2>"$TMP/err" || echo 000)"
  local ok=0
  case "|$want|" in *"|$code|"*) ok=1 ;; esac
  if [ "$ok" = 1 ] && [ -n "$needle" ]; then
    grep -qF -- "$needle" "$body" || ok=0
  fi
  if [ "$ok" = 1 ]; then
    PASS=$((PASS + 1)); printf 'PASS  %-58s %s %s\n' "$name" "$code" "$url"
  else
    FAIL=$((FAIL + 1)); printf 'FAIL  %-58s %s %s\n' "$name" "$code" "$url"
    [ -n "$needle" ] && printf '      missing needle: %s\n' "$needle"
    head -c 200 "$TMP/err" 2>/dev/null | sed 's/^/      /'
  fi
}

# check_redirect NAME URL EXPECTED_LOCATION_FRAGMENT
check_redirect() { # check_redirect NAME URL LOCATION_FRAGMENT EXPECTED_CODES
  local name="$1" url="$2" frag="$3" want="${4:-301|302|303|307|308}"
  local hdrs="$TMP/hdrs" code ok=0
  code="$(curl -sS -m 45 -o /dev/null -D "$hdrs" -w '%{http_code}' "$BASE$url" 2>/dev/null || echo 000)"
  case "|$want|" in *"|$code|"*) ok=1 ;; esac
  [ "$ok" = 1 ] && grep -qi "^location:.*$frag" "$hdrs" || ok=0
  if [ "$ok" = 1 ]; then
    PASS=$((PASS + 1)); printf 'PASS  %-58s %s %s\n' "$name" "$code" "$url"
  else
    FAIL=$((FAIL + 1)); printf 'FAIL  %-58s %s (want %s) %s\n' "$name" "$code" "$want" "$url"
    grep -i '^location:' "$hdrs" | head -1 | sed 's/^/      /'
  fi
}

say "== paired-release smoke · $(date -u '+%Y-%m-%dT%H:%M:%SZ') · $BASE"

# ── 0. liveness and corpus identity ─────────────────────────────────────────
check "health: corpus db + state db"            "200" "/api/health" '"status":"ok"'
BODY="$(curl -sS -m 45 "$BASE/api/health" 2>/dev/null || true)"
say "      corpus metadata: $(printf '%s' "$BODY" | tr -d '\n' | grep -o '"corpus_version":"[^"]*"' | head -1)"
say "      bundle metadata: $(printf '%s' "$BODY" | tr -d '\n' | grep -o '"bundle_version":"[^"]*"' | head -1)"
say "      source_count:    $(printf '%s' "$BODY" | tr -d '\n' | grep -o '"source_count":[0-9]*' | head -1)"

# ── 1. dictionary landing + the five surfaces ───────────────────────────────
check "dict landing /slovari"                   "200" "/slovari" "Фриш"
for code in frish kochergina kossovich knauer slovar-smirnova; do
  check "dict page: $code (has entries)"        "200" "/slovari/$code" "/slovari/$code/a/"
done

# ── 2. one known entry per dictionary (positive control) ────────────────────
# Entry slugs are SLP1 renderings of the IAST headword (DictEntry.slug).
check "hit frish (a-)"                          "200" "/slovari/frish/a-"           ""
check "hit kochergina (abaddha)"                "200" "/slovari/kochergina/abadDa"  ""
check "hit kossovich (a, first letter)"         "200" "/slovari/kossovich/a"        ""
check "hit knauer (aṃśa)"                       "200" "/slovari/knauer/aMSa"        ""
check "hit slovar-smirnova (svasti)"            "200" "/slovari/slovar-smirnova/svasti" ""

# ── 3. one deliberate miss per dictionary (negative control) ───────────────
# A miss must NOT return a corpus entry page; 404 is the expected shape and a
# 200 page carrying the "not found" state is accepted as well — the point is
# that nothing is fabricated.
miss() { # miss NAME URL
  local name="$1" url="$2" body="$TMP/miss" code state
  code="$(curl -sS -m 45 -o "$body" -w '%{http_code}' "$BASE$url" 2>/dev/null || echo 000)"
  state="unexpected"
  if [ "$code" = "404" ]; then
    state="404"
  elif [ "$code" = "200" ]; then
    if grep -qiE 'не найд|ничего не найдено|no entr|not found' "$body"; then
      state="200-notfound"
    fi
  fi
  if [ "$state" = "unexpected" ]; then
    FAIL=$((FAIL + 1)); printf 'FAIL  %-58s %s %s (state=%s)\n' "$name" "$code" "$url" "$state"
  else
    PASS=$((PASS + 1)); printf 'PASS  %-58s %s %s (%s)\n' "$name" "$code" "$url" "$state"
  fi
}
for code in frish kochergina kossovich knauer slovar-smirnova; do
  miss "miss: $code (zzqqxx)" "/slovari/$code/zzqqxx-$(date +%s)"
done

# ── 4. Russian reverse search (one known hit) ──────────────────────────────
check "reverse RU search: часть (≥1 card)"      "200" "/slovari/ru/%D1%87%D0%B0%D1%81%D1%82%D1%8C" "Найдено записей:"

# ── 5. stable passage link + anchor permalink ──────────────────────────────
check "stable passage: sundarakāṇḍa"            "200" "/sources/05_ramayana-sundarakanda" ""
check_redirect "anchor permalink → ?highlight=" "/sources/05_ramayana-sundarakanda/anchor/05_ramayana-sundarakanda:1.1%23sa" "highlight=" "302"

# ── 6. saved reader references ─────────────────────────────────────────────
# Legacy numeric URL saved by an older reader must still resolve (301/302 to
# the slug URL); a reference that cannot be resolved must fail closed (404)
# instead of silently serving a wrong passage.
check_redirect "saved ref: legacy numeric /sources/1" "/sources/1" "/sources/" "301"
check "saved ref: unresolvable /sources/999999"  "404" "/sources/999999"

say "-- summary: pass=$PASS fail=$FAIL"
[ "$FAIL" -eq 0 ] || exit 1
