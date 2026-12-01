#!/usr/bin/env bash
# Install the FPL assistant into OpenCode's GLOBAL config so it is available in
# every session, not just this repo.
#
#   bash scripts/install_global.sh
#
# It:
#   1. syncs the venv and starts the shared MCP HTTP service (launchd)
#   2. backs up ~/.config/opencode/opencode.json
#   3. points the `fpl` server at the HTTP service as a `remote` server
#   4. adds this repo's .opencode/skills to the global `skills` array
#   5. copies the `fpl` agent into ~/.config/opencode/agents/
#
# The server runs ONCE as a launchd service and OpenCode connects over HTTP, so
# OpenCode does not spawn (and leak) a stdio process per session. Re-run this
# after pulling changes; it is idempotent. It never sets a global default agent
# - `fpl` stays opt-in per session.
#
# To also install the browser-driven sign-in (`fpl login`), run with
# FPL_WITH_LOGIN=1 - it adds Playwright and downloads Chromium.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
CONFIG="$CONFIG_DIR/opencode.json"
AGENTS_DIR="$CONFIG_DIR/agents"
SKILLS_DIR="$REPO_DIR/.opencode/skills"
PORT="${FPL_MCP_PORT:-8765}"

if ! command -v uv >/dev/null 2>&1; then
  echo "error: 'uv' is not on PATH. Install it first: https://docs.astral.sh/uv/" >&2
  exit 1
fi

# 1: make the venv current, then (re)start the shared HTTP service.
# --inexact keeps any extra already installed (e.g. the `login` extra), so a
# re-run does not silently remove Playwright.
(cd "$REPO_DIR" && uv sync --quiet --inexact)
if [[ "${FPL_WITH_LOGIN:-0}" == "1" ]]; then
  echo "installing the browser-login extra (Playwright + Chromium)..."
  (cd "$REPO_DIR" && uv sync --quiet --inexact --extra login && uv run playwright install chromium)
fi
bash "$REPO_DIR/scripts/install_http_service.sh"

mkdir -p "$AGENTS_DIR"

# 2 + 3 + 4: merge config with python (preserves every unrelated setting)
REPO_DIR="$REPO_DIR" PORT="$PORT" CONFIG="$CONFIG" SKILLS_DIR="$SKILLS_DIR" python3 - <<'PY'
import json, os, shutil

config = os.environ["CONFIG"]
repo = os.environ["REPO_DIR"]
port = os.environ["PORT"]
skills_dir = os.environ["SKILLS_DIR"]

if os.path.exists(config):
    shutil.copy2(config, config + ".bak-before-fpl-install")
    with open(config) as fh:
        data = json.load(fh)
else:
    os.makedirs(os.path.dirname(config), exist_ok=True)
    data = {"$schema": "https://opencode.ai/config.json"}

servers = data.setdefault("mcp", {}).setdefault("servers", {})
servers["fpl"] = {
    "type": "remote",
    "url": f"http://127.0.0.1:{port}/mcp",
    "oauth": False,
    "codemode": False,
}

skills = data.setdefault("skills", [])
if skills_dir not in skills:
    skills.append(skills_dir)

with open(config, "w") as fh:
    json.dump(data, fh, indent=2)
    fh.write("\n")
print("config updated:", config)
PY

# 5: the agent file (there is no global "agent sources" array, so copy it)
cp "$REPO_DIR/.opencode/agents/fpl.md" "$AGENTS_DIR/fpl.md"

echo
echo "Installed FPL assistant globally:"
echo "  MCP server   fpl    -> http://127.0.0.1:$PORT/mcp  (launchd: com.fplassistant.mcp)"
echo "  Agent        fpl    -> $AGENTS_DIR/fpl.md"
echo "  Skills       fpl-team, fpl-scout, fpl-draft -> $SKILLS_DIR"
echo
echo "To read your live team:  uv run fpl login   (or FPL_WITH_LOGIN=1 bash scripts/install_global.sh)"
echo "Check it:  opencode mcp list | grep fpl"
