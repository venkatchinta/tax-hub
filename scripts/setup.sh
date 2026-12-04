#!/usr/bin/env bash
# One-command local setup & bootstrap script for Tax Document Hub (macOS / Linux / WSL).
#
# Usage:
#   ./scripts/setup.sh
#   ./scripts/setup.sh --target ~/tax-hub --start --lmstudio
set -euo pipefail

REPO_URL="${TAXHUB_REPO_URL:-https://github.com/venkatchinta/tax-hub.git}"
TARGET_DIR=""
UPDATE=0
SKIP_TESTS=0
START_APP=0
USE_LMSTUDIO=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo)       REPO_URL="$2"; shift 2 ;;
    --target)     TARGET_DIR="$2"; shift 2 ;;
    --update)     UPDATE=1; shift ;;
    --skip-tests) SKIP_TESTS=1; shift ;;
    --start)      START_APP=1; shift ;;
    --lmstudio)   USE_LMSTUDIO=1; shift ;;
    *)            echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

step() { printf "\n==> %s\n" "$1"; }
ok()   { printf "  [OK] %s\n" "$1"; }
warn() { printf "  [WARN] %s\n" "$1"; }

step "Checking prerequisites (Git, Node.js 20+, Python 3.11+)"

command -v git >/dev/null 2>&1 || { echo "git is required. Please install git and re-run." >&2; exit 1; }
ok "$(git --version)"

command -v node >/dev/null 2>&1 || { echo "Node.js 20+ is required. Please install Node.js 20+ and re-run." >&2; exit 1; }
NODE_MAJOR="$(node -p "process.versions.node.split('.')[0]")"
if [[ "$NODE_MAJOR" -lt 20 ]]; then
  echo "Node.js 20+ is required (found $(node -v))." >&2
  exit 1
fi
ok "Node.js $(node -v)"

PY_BIN=""
for cand in python3.12 python3.11 python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      PY_BIN="$(command -v "$cand")"
      break
    fi
  fi
done
if [[ -z "$PY_BIN" ]]; then
  echo "Python 3.11+ is required. Please install Python 3.11+ and re-run." >&2
  exit 1
fi
ok "Python $("$PY_BIN" --version) ($PY_BIN)"

step "Preparing Tax Document Hub repository"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARENT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"

if [[ -n "$TARGET_DIR" ]]; then
  REPO_DIR="$TARGET_DIR"
elif [[ -f "$PARENT_DIR/package.json" && -f "$PARENT_DIR/python/server.py" ]]; then
  REPO_DIR="$PARENT_DIR"
elif [[ -f "./package.json" && -f "./python/server.py" ]]; then
  REPO_DIR="$(pwd)"
else
  REPO_DIR="$(pwd)/tax-hub"
fi

if [[ ! -d "$REPO_DIR/.git" ]]; then
  git clone "$REPO_URL" "$REPO_DIR"
  ok "Cloned into $REPO_DIR"
else
  ok "Using existing repository at $REPO_DIR"
  if [[ "$UPDATE" -eq 1 ]]; then
    git -C "$REPO_DIR" pull --ff-only || warn "Could not fast-forward pull; continuing with local tree."
  fi
fi

step "Configuring local privacy Git hooks"
git -C "$REPO_DIR" config core.hooksPath .githooks
ok "Enabled .githooks/pre-commit and .githooks/pre-push"

step "Setting up isolated Python virtual environment (.venv)"
VENV_PY="$REPO_DIR/.venv/bin/python"
if [[ ! -x "$VENV_PY" ]]; then
  "$PY_BIN" -m venv "$REPO_DIR/.venv"
fi
"$VENV_PY" -m pip install --upgrade pip -q
"$VENV_PY" -m pip install -r "$REPO_DIR/python/requirements.txt"
ok "Python dependencies installed"

step "Installing Node.js, Electron, and React renderer dependencies"
(
  cd "$REPO_DIR"
  npm install
  # Newer npm versions skip dependency postinstall scripts by default; ensure Electron binary exists.
  if [[ ! -f "node_modules/electron/path.txt" && -f "node_modules/electron/install.js" ]]; then
    echo "  Downloading Electron desktop runtime binary..."
    node node_modules/electron/install.js
  fi
  if [[ -f "renderer/node_modules/esbuild/install.js" ]]; then
    node renderer/node_modules/esbuild/install.js >/dev/null 2>&1 || true
  fi
)
ok "Node & renderer dependencies installed"

step "Running privacy guardrail and Python test suite"
"$VENV_PY" "$REPO_DIR/scripts/privacy_check.py" --mode repo --repo "$REPO_DIR"
ok "Privacy guardrail passed"

if [[ "$SKIP_TESTS" -eq 0 ]]; then
  "$VENV_PY" -m pytest "$REPO_DIR/python/tests" -q
  ok "All local Python tests passed"
else
  warn "Skipped pytest (--skip-tests)"
fi

step "Checking local open-model servers (127.0.0.1 only)"
FOUND_SERVER=0
if command -v curl >/dev/null 2>&1; then
  if curl -fsS --max-time 2 http://127.0.0.1:1234/v1/models >/dev/null 2>&1; then
    ok "LM Studio reachable at http://127.0.0.1:1234/v1"
    FOUND_SERVER=1
  else
    echo "  LM Studio not currently listening on http://127.0.0.1:1234/v1"
  fi
  if curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    ok "Ollama reachable at http://127.0.0.1:11434"
    FOUND_SERVER=1
  else
    echo "  Ollama not currently listening on http://127.0.0.1:11434"
  fi
fi
if [[ "$FOUND_SERVER" -eq 0 ]]; then
  warn "Start LM Studio (Local Server on port 1234) or Ollama before extracting documents."
fi

printf "\nSetup complete! Launch Tax Document Hub anytime:\n"
printf "  cd \"%s\"\n" "$REPO_DIR"
printf "  ./scripts/start.sh --lmstudio    # start configured for LM Studio (:1234/v1)\n"
printf "  ./scripts/start.sh               # start with saved / default model settings\n\n"

if [[ "$START_APP" -eq 1 ]]; then
  if [[ "$USE_LMSTUDIO" -eq 1 ]]; then
    exec "$REPO_DIR/scripts/start.sh" --lmstudio
  else
    exec "$REPO_DIR/scripts/start.sh"
  fi
fi
