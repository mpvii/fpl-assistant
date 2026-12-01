# FPL Assistant - repository guide

A personal Fantasy Premier League assistant: a Python service that exposes live
FPL data and analysis as MCP tools, wrapped in an OpenCode agent and two skills.

## What lives where

```
src/fpl_assistant/     the Python package
  config.py            entry id, optional token seed, cache location, season
  auth.py              PingOne OIDC: refresh-token exchange, rotation, Bearer
  keychain.py          macOS Keychain access for the password + refresh token
  login.py             browser-driven sign-in (Playwright) for `fpl login`
  http.py              cached, polite HTTP (httpx)
  fpl.py               official FPL API + derived helpers
  footballdata.py      football-data.co.uk (xG, shots, form) - the 2nd source
  strength.py          our own fixture difficulty (results, form, xG); pure
  understat.py         Understat xG/xA/xGI - best-effort, may return empty
  scout.py             scout fields + readable page text
  teamnews.py          team news (Fantasy Football Scout) + injuries (API-Football)
  analyze.py           lineup, squad and transfer logic (pure, unit-tested)
  draft.py             FPL Draft client (separate, public API) + derived helpers
  draftstrategy.py     draft lineup, waiver and trade logic (pure, unit-tested)
  digest.py            the gameweek digest rendered as Markdown (pure, unit-tested)
  mcp_server.py        the MCP tools (MCPServer from mcp>=2)
  cli.py               the `fpl` command for humans
.opencode/
  agents/fpl.md        the OpenCode agent (primary, no edit/shell)
  skills/fpl-team/     squad, lineup, transfers
  skills/fpl-scout/    news, scout reports, second opinions
  skills/fpl-draft/    draft lineup, waivers and trades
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
  a crash mid-conversation. This includes the scrapes: `teamnews.py` returns an
  empty, clearly-labelled result (with a `source_url`/`fetched_at`) when a page
  changes shape, so parsers are written against the live HTML and covered by
  offline tests.
- The MCP SDK is **v2** (`from mcp.server import MCPServer`), not `FastMCP`.

## Commands

```sh
uv sync                 # install
uv run pytest           # tests (offline)
uv run ruff check .     # lint
uv run ruff format .    # format
uv run fpl status       # hit the live API
uv run fpl login        # sign in via a browser (needs `uv sync --extra login` + chromium)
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
- The **authenticated read** is sign-in based: `fpl login` (Playwright) captures
  the PingOne OIDC **refresh token** into the macOS **Keychain** (service
  `fpl-assistant`, item `tokens`) where available, else
  `~/.config/fpl-assistant/tokens.json` (mode 600); `auth.py` exchanges it for a
  short-lived access token at `account.premierleague.com/as/token`, rotates it on
  every exchange, and the token is sent as the `X-API-Authorization: Bearer
  <access_token>` header (the old `sessionid` cookie no longer authenticates the
  API). `fpl.my_team` (GET `my-team/{id}/`) is the only endpoint that shows your
  uncommitted squad before a deadline, and the only source of truth for banked
  free transfers and chips. `http._get_authed` skips the disk cache and raises
  `AuthError` when the token is missing or rejected. `analyze.fetch_squad`
  prefers the live read (`source: "my-team"`) and falls back to the public picks
  otherwise. **Nothing here writes to the FPL API.**
- Secrets live in the **macOS Keychain**, never in a config file or the repo:
  `keychain.py` wraps the `security` tool (secrets go in over stdin, never in
  `argv`). `fpl login --save-password` prompts once (hidden) and stores the FPL
  password there, so later logins auto-fill the form; the refresh token is stored
  there too. `FPL_REFRESH_TOKEN` remains an env seed, and
  `FPL_DISABLE_KEYCHAIN=1` forces the file fallback (tests set it). The MCP
  `login`/`logout` tools wrap the same `run_login` flow, so the assistant can sign
  the user in from chat: the username is filled from the resolved **email**
  (explicit arg, then config `email` / `FPL_EMAIL`, then a Keychain item written
  on a successful login), and `run_login` needs both an email and a password to
  fill the form unattended.
- **Team news** comes from Fantasy Football Scout's Team News round-up
  (`teamnews.scout_team_news`): discovered via its RSS feed, fetched, and split
  into one block per club. No key. The **structured injury list** is API-Football
  (`api-sports.io/injuries`), keyed: the key lives in the Keychain (item
  `api-football`, written by `fpl api-key --save`) or `FPL_API_FOOTBALL_KEY`, and
  the tool returns `configured: false` without one. Both are best-effort, cached,
  and always carry `source_url` + `fetched_at` so the agent cites the source.
- **FPL Draft is a separate game with its own API** (`draft.premierleague.com/api`),
  public and unauthenticated: no login, and the classic OIDC token does not apply.
  It has no prices and no captain; a squad is fixed at 2 GKP / 5 DEF / 5 MID /
  3 FWD, and trades must preserve positions (a MID only for a MID). Configure your
  team with `FPL_DRAFT_LEAGUE_ID` and `FPL_DRAFT_ENTRY_ID` (or `draft_league_id` /
  `draft_entry_id` / `draft_team` in `config.toml`). **Draft element ids are the
  draft game's own** - join ownership to the *draft* bootstrap (`draft.element_views`),
  not the classic one, because the two id spaces diverge for some players.
  `draft.py` is the client; `draftstrategy.py` is the pure lineup/waiver/trade
  logic; the `draft_*` MCP tools and `fpl draft-*` CLI commands are read-only
  (recommend, never submit).
