#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p data
export FLAME_TRACE=1 RANKING_MODE=adaptive FIND_ADAPTIVE_SEARCH=true
# Keep practice outlines compact. Ranked source passages remain available
# through their published slice IDs.
export MAX_INSPECT_SLICES="${MAX_INSPECT_SLICES:-24}"
export HTTP_MAX_RESPONSE_BYTES=15000000
export DATABASE_URL="sqlite:///$(mktemp "$PWD/data/practice-XXXXXXXX.db")"
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8787}" --no-access-log
