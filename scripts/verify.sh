#!/usr/bin/env bash
# What CI runs (.github/workflows/ci.yml), locally. Healthy output ends with VERIFY OK.
#   scripts/verify.sh          black, bandit, pytest (not slow)
#   scripts/verify.sh --setup  build .venv with CI's extras (needs uv)
set -euo pipefail
cd "$(dirname "$0")/.."

if [ "${1:-}" = "--setup" ]; then
  uv venv --python 3.11 .venv
  uv pip install --python .venv -e ".[dev,memory,knowledge,adapters]" black bandit hypothesis
  exit 0
fi

[ -x .venv/bin/pytest ] || { echo "No .venv here. Run: scripts/verify.sh --setup" >&2; exit 1; }

echo "== black"
.venv/bin/black --check .
echo "== bandit"
.venv/bin/bandit -r fieldworks/ -ll -q 2>/dev/null
echo "== pytest"
.venv/bin/pytest -m "not slow" -q

echo "VERIFY OK"
