#!/usr/bin/env bash
# Install the FPL assistant into OpenCode's GLOBAL config so it is available in
# every session, not just this repo.
#
#   bash scripts/install_global.sh
#
# It:
#   1. backs up ~/.config/opencode/opencode.json
#   2. adds the `fpl` MCP server (pointing at this repo)
#   3. adds this repo's .opencode/skills to the global `skills` array
#   4. copies the `fpl` agent into ~/.config/opencode/agents/
#
# Re-run it after pulling changes. It is idempotent. It never sets a global
# default agent - `fpl` stays opt-in per session.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
CONFIG="$CONFIG_DIR/opencode.json"
AGENTS_DIR="$CONFIG_DIR/agents"
SKILLS_DIR="$REPO_DIR/.opencode/skills"

if ! command -v uv >/dev/null 2>&1; then
  echo "error: 'uv' is not on PATH. Install it first: https://docs.astral.sh/uv/" >&2
  exit 1
fi
UV_BIN="$(command -v uv)"

mkdir -p "$AGENTS_DIR"

# 1 + 2 + 3: merge config with python (preserves every unrelated setting)
REPO_DIR="$REPO_DIR" UV_BIN="$UV_BIN" CONFIG="$CONFIG" SKILLS_DIR="$SKILLS_DIR" python3 - <<'PY'
import json, os, shutil

config = os.environ["CONFIG"]
repo = os.environ["REPO_DIR"]
uv = os.environ["UV_BIN"]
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
    "type": "local",
    "command": [uv, "run", "--quiet", "fpl-assistant-mcp"],
    "cwd": repo,
    "codemode": False,
    "environment": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"},
}

skills = data.setdefault("skills", [])
if skills_dir not in skills:
    skills.append(skills_dir)

with open(config, "w") as fh:
    json.dump(data, fh, indent=2)
    fh.write("\n")
print("config updated:", config)
PY

# 4: the agent file (there is no global "agent sources" array, so copy it)
cp "$REPO_DIR/.opencode/agents/fpl.md" "$AGENTS_DIR/fpl.md"

echo
echo "Installed FPL assistant globally:"
echo "  MCP server   fpl    -> $REPO_DIR"
echo "  Agent        fpl    -> $AGENTS_DIR/fpl.md"
echo "  Skills       fpl-team, fpl-scout -> $SKILLS_DIR"
echo
echo "Check it:  opencode mcp list | grep fpl"
