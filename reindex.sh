#!/bin/bash
# Corpus publish script — no Docker required.
# Validates, ingests into a temp DB, integrity-checks, backs up, and atomically swaps.
#
# Environment variables (all have defaults):
#   MANIFEST_PATH  Path to corpus-manifest.json (defaults to repo manifest if
#                  present; set MANIFEST_PATH="" to force legacy --corpus-path)
#   CORPUS_PATH    Path to legacy corpus directory (Data/ + Programdata/)
#   DB_PATH        Path to the live corpus.db
#   NEXT_DB_PATH   Temp DB built before the swap (cleaned up on success)
#   BACKUP_DIR     Directory for timestamped backups
#   VENV           Path to the Python venv (if using one)
#   MIN_SOURCES    Minimum source count accepted by smoke-check (default: 1)

set -euo pipefail

CORPUS_PATH="${CORPUS_PATH:-/corpus}"
DB_PATH="${DB_PATH:-/app/corpus.db}"
NEXT_DB_PATH="${NEXT_DB_PATH:-/app/corpus.next.db}"
BACKUP_DIR="${BACKUP_DIR:-/app/backups}"
VENV="${VENV:-}"
MIN_SOURCES="${MIN_SOURCES:-1}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WEB_DIR="$SCRIPT_DIR/web"

if [ -z "${MANIFEST_PATH+x}" ]; then
    if [ -f "$WEB_DIR/corpus_builder/manifest/corpus-manifest.json" ]; then
        MANIFEST_PATH="$WEB_DIR/corpus_builder/manifest/corpus-manifest.json"
    else
        MANIFEST_PATH=""
    fi
fi

echo "[$(date '+%Y-%m-%d %H:%M:%S')] Starting corpus publish…"
echo "  manifest: ${MANIFEST_PATH:-<legacy corpus-path>}"
echo "  corpus:   $CORPUS_PATH"
echo "  live db:  $DB_PATH"
echo "  temp db:  $NEXT_DB_PATH"
echo "  backups:  $BACKUP_DIR"

# Activate virtualenv if provided
if [ -n "$VENV" ]; then
    # shellcheck disable=SC1091
    source "$VENV/bin/activate"
fi

# H2433 — run any configured headless Corpus_builder jobs before ingest.
# No jobs file / SKIP_HEADLESS_CB=1 → no-op (prod HTML-only rsync unaffected).
python "$SCRIPT_DIR/scripts/run_headless_cb.py" --repo-root "$SCRIPT_DIR" --corpus-path "$CORPUS_PATH"

cd "$WEB_DIR"

if [ -n "$MANIFEST_PATH" ]; then
    PUBLISH_ARGS=(--manifest "$MANIFEST_PATH" --repo-root "$SCRIPT_DIR")
else
    PUBLISH_ARGS=(--corpus-path "$CORPUS_PATH")
fi

EXIT_CODE=0
PYTHONPATH="$WEB_DIR" python -m ingest.publish \
    "${PUBLISH_ARGS[@]}"          \
    --db-path      "$DB_PATH"      \
    --next-db-path "$NEXT_DB_PATH" \
    --backup-dir   "$BACKUP_DIR"   \
    --min-sources  "$MIN_SOURCES" || EXIT_CODE=$?

if [ $EXIT_CODE -eq 0 ]; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Publish complete."
else
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] Publish FAILED (exit $EXIT_CODE)." >&2
    exit $EXIT_CODE
fi
