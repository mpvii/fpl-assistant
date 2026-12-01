#!/usr/bin/env bash
# Install (or refresh) the shared FPL MCP server as a launchd agent.
#
# Why: OpenCode spawns a `local` stdio MCP server per session and does not reap
# them, so the process count grows without bound. Running the server ONCE over
# HTTP and pointing OpenCode at it as a `remote` server means a single process
# serves every session - nothing is spawned per session.
#
#   bash scripts/install_http_service.sh            install / refresh + start
#   bash scripts/install_http_service.sh uninstall  stop + remove the agent
#
# Override the port with FPL_MCP_PORT (default 8765).
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LABEL="com.fplassistant.mcp"
PORT="${FPL_MCP_PORT:-8765}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LOG_DIR="$HOME/Library/Logs"
MCP_BIN="$REPO_DIR/.venv/bin/fpl-assistant-mcp"
UID_NUM="$(id -u)"

if [ "${1:-}" = "uninstall" ]; then
  launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "removed launchd agent $LABEL"
  exit 0
fi

if [ ! -x "$MCP_BIN" ]; then
  echo "error: $MCP_BIN not found. Run 'uv sync' in $REPO_DIR first." >&2
  exit 1
fi

mkdir -p "$(dirname "$PLIST")" "$LOG_DIR"

cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$MCP_BIN</string>
    <string>--transport</string><string>streamable-http</string>
    <string>--host</string><string>127.0.0.1</string>
    <string>--port</string><string>$PORT</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$REPO_DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$LOG_DIR/fpl-assistant-mcp.log</string>
  <key>StandardErrorPath</key><string>$LOG_DIR/fpl-assistant-mcp.err.log</string>
</dict>
</plist>
PLIST_EOF

# (re)load the agent, tolerating an already-loaded service
if launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1; then
  launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
  for _ in $(seq 1 20); do
    launchctl print "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || break
    sleep 0.25
  done
fi
launchctl bootstrap "gui/$UID_NUM" "$PLIST" 2>/dev/null \
  || launchctl kickstart -k "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 \
  || true

# wait until it answers the initialize handshake
for _ in $(seq 1 30); do
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 \
    -X POST "http://127.0.0.1:$PORT/mcp" \
    -H 'Content-Type: application/json' \
    -H 'Accept: application/json, text/event-stream' \
    -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"health","version":"0"}}}' \
    2>/dev/null || true)"
  if [ "$code" = "200" ]; then
    echo "FPL MCP HTTP service is up: http://127.0.0.1:$PORT/mcp"
    exit 0
  fi
  sleep 0.5
done

echo "warning: agent loaded but http://127.0.0.1:$PORT/mcp is not answering 200 yet." >&2
echo "  launchctl print gui/$UID_NUM/$LABEL" >&2
echo "  tail -20 $LOG_DIR/fpl-assistant-mcp.err.log" >&2
exit 1
