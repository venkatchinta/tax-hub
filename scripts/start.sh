#!/usr/bin/env bash
# Launch or test Tax Document Hub locally using the project's .venv Python.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
VENV_PY="$REPO_DIR/.venv/bin/python"

if [[ ! -x "$VENV_PY" ]]; then
  echo "Virtual environment not found at $VENV_PY. Run ./scripts/setup.sh first." >&2
  exit 1
fi

export TAXHUB_PYTHON="$VENV_PY"
MODE="dev"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --lmstudio)
      export TAXHUB_LLM_PRESET="lmstudio"
      export TAXHUB_LLM_PROVIDER="openai_compatible"
      export TAXHUB_LLM_BASE_URL="http://127.0.0.1:1234/v1"
      shift
      ;;
    --ollama)
      export TAXHUB_LLM_PRESET="ollama"
      export TAXHUB_LLM_PROVIDER="ollama"
      export TAXHUB_LLM_BASE_URL="http://127.0.0.1:11434"
      shift
      ;;
    --test)  MODE="test"; shift ;;
    --build) MODE="build"; shift ;;
    *)       echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

cd "$REPO_DIR"

if [[ "$MODE" == "test" ]]; then
  "$VENV_PY" scripts/privacy_check.py --mode repo --repo "$REPO_DIR"
  exec "$VENV_PY" -m pytest python/tests -q
elif [[ "$MODE" == "build" ]]; then
  exec npm run build:renderer
else
  exec npm run dev
fi
