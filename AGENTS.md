# FPL Assistant - repository guide

A personal Fantasy Premier League assistant: a Python service that exposes live
FPL data and analysis as MCP tools, wrapped in an OpenCode agent and two skills.

## What lives where

```
src/fpl_assistant/     the Python package
  config.py            entry id, session cookie, cache location, season
  http.py              cached, polite HTTP (httpx)
  fpl.py               official FPL API + derived helpers
  footballdata.py      football-data.co.uk (xG, shots, form) - the 2nd source
  strength.py          our own fixture difficulty (results, form, xG); pure
  understat.py         Understat xG/xA/xGI - best-effort, may return empty
  scout.py             scout fields + readable page text
  state.py             your recorded free transfers / bank (persists)
  analyze.py           lineup, squad and transfer logic (pure, unit-tested)
  mcp_server.py        the MCP tools (MCPServer from mcp>=2)
  cli.py               the `fpl` command for humans
.opencode/
  agents/fpl.md        the OpenCode agent (primary, no edit/shell)
  skills/fpl-team/     squad, lineup, transfers
  skills/fpl-scout/    news, scout reports, second opinions
opencode.json          connects to the shared MCP HTTP service; default agent
tests/                 pure-logic tests, no network
scripts/find_entry.py  find your entry id from a mini-league
scripts/install_http_service.sh  the shared HTTP MCP service (launchd)
scripts/install_global.sh        global OpenCode install (service + config + agent)
```

## Conventions

- Python 3.11+, `uv` for everything. `requires-python = ">=3.11"`.
- Keep `analyze.py` pure: it takes plain dicts so it can be tested offline.
  Network access belongs in `fpl.py`, `footballdata.py`, `understat.py`, `scout.py`.
- `strength.py` is pure too, and is the source of truth for fixture difficulty:
  it rates opponents from results, form and xG. `analyze.load_context` feeds its
  average into the scorer instead of FPL's 1-5 FDR (still returned as
  `fpl_difficulty` for comparison). Keep it that way - FPL's FDR is laggy.
- Every network failure degrades to cached/stale data or an empty result, never
  a crash mid-conversation.
- The MCP SDK is **v2** (`from mcp.server import MCPServer`), not `FastMCP`.

## Commands

```sh
uv sync                 # install
uv run pytest           # tests (offline)
uv run ruff check .     # lint
uv run ruff format .    # format
uv run fpl status       # hit the live API
uv run fpl-assistant-mcp                                          # MCP server on stdio (default)
uv run fpl-assistant-mcp --transport streamable-http --port 8765  # MCP server over HTTP
```

## Notes

- OpenCode connects to the MCP server as a **`remote`** server over
  `http://127.0.0.1:8765/mcp`. The server runs once as the launchd agent
  `com.fplassistant.mcp` (`scripts/install_http_service.sh`). Do **not** switch
  it back to a `local` stdio server: OpenCode spawns one per session and never
  reaps them, so the process count grows without bound. Keep `codemode: false`
  so the tools stay direct `fpl_*` tools, which is what the agent and skills
  call.
- Personal identifiers (entry id, league id) are never committed: they live in
  `~/.config/fpl-assistant/config.toml` or the environment.
- The **authenticated read** is opt-in via `session_id` (env `FPL_SESSION_ID` or
  config). `fpl.my_team` (GET `my-team/{id}/`) is the only endpoint that shows
  your uncommitted squad before a deadline, and the only source of truth for
  banked free transfers and chips. It is carried as the `sessionid` cookie in
  `http._get_authed`, which skips the disk cache; a rejected cookie raises
  `AuthError`. `analyze.fetch_squad` prefers it (`source: "my-team"`) and falls
  back to the public picks otherwise. **Nothing here writes to the FPL API.**
- The session cookie is a credential: keep it in config/env, never in the repo
  or the cache.
