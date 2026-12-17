#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

echo "=== Setting up konn3ct_local_testing ==="

if command -v uv >/dev/null 2>&1; then
  echo "Using uv (fast, disk-cached virtualenv)..."
  [ -x ".venv/bin/python" ] || uv venv .venv
  uv pip install --python .venv/bin/python -r requirements.txt
else
  if [ ! -x ".venv/bin/python" ]; then
    if command -v python3.12 >/dev/null 2>&1; then
      python3.12 -m venv .venv
    else
      python3 -m venv .venv
    fi
  fi
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi

.venv/bin/python -m playwright install chromium || echo "Warning: Playwright Chromium download skipped; BrowserHarness falls back to Chrome/Edge."

if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "Created .env from .env.example"
fi

echo ""
echo "Setup complete! Quick start:"
echo "  1. Start Local Web Dashboard: .venv/bin/python cli.py dashboard"
echo "  2. List scenarios:            .venv/bin/python cli.py list"
echo "  3. Run HF001.1 audio suite:   .venv/bin/python cli.py run hf001_two_party_audio --env local --quick"
