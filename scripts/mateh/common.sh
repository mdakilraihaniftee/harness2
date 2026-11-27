#!/usr/bin/env bash
set -euo pipefail
MATEH_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MATEH_PY="${MATEH_PY:-$MATEH_REPO/.venv/bin/python}"
cd "$MATEH_REPO"
export PYTHONDONTWRITEBYTECODE=1
