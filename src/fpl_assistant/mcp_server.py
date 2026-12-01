"""The MCP surface: the tools an agent (or the CLI) calls.

Run it over stdio with ``fpl-assistant-mcp`` (the default) or over HTTP with
``fpl-assistant-mcp --transport streamable-http --port 8765``. HTTP mode is how
OpenCode connects by default: one shared process serves every session, instead
of OpenCode spawning a fresh stdio process per session.

Tool names here become ``fpl_<name>`` when OpenCode connects (server name
``fpl``), and in the default Code Mode they appear as ``tools.fpl.<name>``.
Every tool returns plain JSON-serialisable data.
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import os
from datetime import UTC, datetime
from pathlib import Path

from mcp.server import MCPServer

from . import (
    analyze,
    auth,
    digest,
    draft,
    draftstrategy,
    footballdata,
    keychain,
    scout,
    strength,
    teamnews,
    understat,
)
from .config import load_settings
from .fpl import (
    AuthError,
    FetchError,
    bootstrap,
    current_gameweek,
    element_summary,
    elements,
    entry,
    entry_history,
    league_standings,
    next_gameweek,
    player_view,
    teams_by_id,
)
from .login import PASSWORD_ACCOUNT, PlaywrightMissing, resolve_email, run_login

_AUTH_HINT = (
    "Not signed in to FPL. Run `fpl login` once (or call the `fpl_login` tool): it "
    "opens a browser, you log in normally, and it stores a refresh token (in the "
    "macOS Keychain, never in the repo) that the tool rotates automatically from "
    "then on. Until then, the team tools use your last completed gameweek and the "
    "free transfers are an estimate."
)

INSTRUCTIONS = """\
This server gives live Fantasy Premier League data and analysis.

Data sources: the official FPL API (stats, xG/xA, prices, fixtures, scout
fields), football-data.co.uk (an independent team xG/shots/form source),
Fantasy Football Scout's Team News round-up (managers' pressers, per club),
API-Football's structured injury list (with a key), and a page fetcher for
scout articles and press conferences found with web search. (Understat
xG/xA/xGI is also wired in, but best-effort.)

Fixture difficulty is OUR OWN model, not FPL's laggy 1-5 rating: an opponent is
rated from points per game, recent form and xG, then nudged for venue. Use
fixture_difficulty for one team, fixture_ticker to compare every team's run, and
league_strength for the ratings behind them. FPL's number is still returned as
fpl_difficulty so you can see where the two disagree.

Ground rules when advising on a team:
- Always prefer live tool data over memory; the season changes every week.
- State the gameweek and the deadline you are working to.
- Show your reasoning: fixtures, form, minutes security, price, and flags.
- Recommend, do not gamble: name a primary option and one or two alternatives,
  and say what would change your mind (injury news, price rise, rotation).
- For transfers, respect the bank and any -4 hit; justify why a hit pays back.
- Fetch the scout link or a press conference when a player's status is unclear.
- Your live team: if you are signed in (run `fpl login` once), the team tools
  read your *authenticated*, pre-deadline squad with your real bank, free
  transfers and chips, marked source: live. Call get_my_team to see it
  explicitly. When not signed in they fall back to your last completed gameweek,
  and the free transfers are then an estimate.

FPL Draft is a SEPARATE game with its own, public API (unique ownership, trades,
waivers, no prices, no captain). Use the draft_* tools for a draft team:
draft_status (league, standings, waiver order, deadline), draft_my_squad and
draft_lineup (your XV and best XI), draft_waivers (free-agent claims and who to
drop) and draft_trades (position-legal swaps, each with the partner's own
projected delta so you can be honest about who wins). Draft trades preserve
positions - a MID only for a MID - because a squad is fixed at 2 GK / 5 DEF /
5 MID / 3 FWD, so a swap is zero-sum on raw value; the realistic ones target a
rival who is deep where you are short. Configure your draft team with
FPL_DRAFT_LEAGUE_ID and FPL_DRAFT_ENTRY_ID (or draft_league_id / draft_entry_id /
draft_team in config.toml).

Set the FPL_ENTRY_ID environment variable (or entry_id in config.toml) so tools
default to your team.
"""

mcp = MCPServer("fpl", instructions=INSTRUCTIONS)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _resolve_entry(entry_id: int | None) -> int:
    resolved = entry_id or load_settings().entry_id
    if not resolved:
        raise ValueError(
            "No entry id. Set FPL_ENTRY_ID (or entry_id in config.toml), or pass entry_id. "
            "Find it in your team URL: fantasy.premierleague.com/entry/<ID>/event/<gw>"
        )
    return int(resolved)


def _full_name(element: dict) -> str:
    return f"{element.get('first_name', '')} {element.get('second_name', '')}".strip()


def _find_element(boot: dict, ref: str | int) -> dict:
    by_id = {e["id"]: e for e in elements(boot)}
    if isinstance(ref, int) or str(ref).isdigit():
        element = by_id.get(int(ref))
        if element:
            return element
        raise ValueError(f"No player with id {ref}")

    query = str(ref).lower().strip()
    for element in elements(boot):
        names = {str(element.get("web_name", "")).lower(), _full_name(element).lower()}
        if query in names:
            return element
    # substring, then fuzzy
    for element in elements(boot):
        blob = f"{_full_name(element)} {element.get('web_name', '')}".lower()
        if query in blob:
            return element
    names = [_full_name(e) for e in elements(boot)]
    close = difflib.get_close_matches(str(ref), names, n=1, cutoff=0.6)
    if close:
        target = close[0].lower()
        for element in elements(boot):
            if _full_name(element).lower() == target:
                return element
    raise ValueError(f"No player matching '{ref}'")


def _view(boot: dict, element: dict) -> dict:
    return player_view(element, teams_by_id(boot))


async def _live_team(entry_id: int) -> tuple[dict | None, str | None]:
    """Fetch the authenticated team if a credential is configured.

    Returns ``(data, None)`` on success and ``(None, reason)`` otherwise, where
    ``reason`` is ``unconfigured``, ``expired`` or ``unreachable``. Callers
    degrade to the public picks rather than failing.
    """
    if not auth.configured():
        return None, "unconfigured"
    try:
        return await analyze.fetch_my_team(entry_id), None
    except AuthError:
        return None, "expired"
    except FetchError:
        return None, "unreachable"


def _resolve_bank(live_bank: float | None, *, live: bool = False) -> tuple[float, str]:
    """Live (authenticated) bank wins, then the public bank, else zero."""
    if live and live_bank is not None:
        return live_bank, "live"
    if live_bank:
        return live_bank, "api"
    return 0.0, "unknown"


def _resolve_free_transfers(history: dict, live_ft: int | None = None) -> tuple[int, str, int]:
    """Live free transfers (authenticated) win, else the estimate from history."""
    estimate = analyze.estimate_free_transfers(history)
    if live_ft is not None:
        return int(live_ft), "live", estimate
    return estimate, "estimate", estimate


# --------------------------------------------------------------------------- #
# Tools: gameweek & status
# --------------------------------------------------------------------------- #
@mcp.tool()
async def status() -> dict:
    """Report configuration and the current/next gameweek, plus the next deadline."""
    settings = load_settings()
    boot = await bootstrap()
    cur = current_gameweek(boot)
    nxt = next_gameweek(boot)
    return {
        "entry_id_configured": settings.entry_id,
        "league_id_configured": settings.league_id,
        "cache_dir": str(settings.cache_dir),
        "total_players": len(elements(boot)),
        "current_gameweek": _gw(cur),
        "next_gameweek": _gw(nxt),
    }


@mcp.tool()
async def auth_status() -> dict:
    """Whether you are signed in to FPL, and when the access token expires.

    Never reveals the token itself. If ``configured`` is false, run ``fpl login``
    to sign in; the team tools use public data until then.
    """
    return auth.status()


@mcp.tool()
async def login(
    email: str | None = None,
    force: bool = False,
    timeout: float = 120.0,
    headless: bool = False,
) -> dict:
    """Sign in to FPL for you, by driving a real browser window.

    FPL's login sits behind a bot check that rejects a hidden browser, so this
    opens Chromium in your desktop session and drives the real sign-in: if your
    FPL password is already in the Keychain it is filled and submitted for you,
    otherwise you type it in the window (and clear any check FPL asks for). The
    refresh token it captures is stored in the Keychain, which is what the
    authenticated tools read - so the team tools go live afterwards. This never
    writes to your FPL account; it only signs in.

    Normally takes 15-30 seconds (longer if FPL asks for a check). If it reports
    ``already_signed_in`` and you want a fresh session, pass ``force=true``.
    ``headless`` stays off because the bot check fails a hidden browser. To save
    a password you would type, run ``fpl login --save-password`` once in a
    terminal - the tool cannot capture what you type into the window.
    """
    if not force and auth.configured():
        return {"signed_in": True, "already_signed_in": True, "auth": auth.status()}

    messages: list[str] = []

    def collect(message: str) -> None:
        messages.append(message)
        print(f"[fpl login] {message}", flush=True)

    account_email = resolve_email(email=email, echo=collect)
    try:
        summary = await asyncio.to_thread(
            run_login,
            timeout=timeout,
            headless=headless,
            email=account_email,
            password=None,  # the Keychain, if present; else type it in the window
            prompt=False,  # no TTY in the service - never prompt
            save_password=False,
            echo=collect,
        )
    except PlaywrightMissing as exc:
        return {
            "signed_in": False,
            "error": "playwright_missing",
            "detail": str(exc),
            "messages": messages,
            "hint": "uv sync --extra login && uv run playwright install chromium",
        }
    except TimeoutError as exc:
        timed_out = {
            "signed_in": False,
            "error": "timeout",
            "detail": str(exc),
            "messages": messages,
            "auth": auth.status(),
        }
        if not account_email:
            timed_out["hint"] = (
                "No FPL email is stored, so the username could not be filled. Retry "
                "with `email`, or set `email` in config / FPL_EMAIL, and type any "
                "check FPL asks for in the window."
            )
        else:
            timed_out["hint"] = (
                "The window is open and the form is filled; finish any check FPL asks "
                "for, or retry with a larger timeout."
            )
        return timed_out
    except RuntimeError as exc:
        return {
            "signed_in": False,
            "error": "failed",
            "detail": str(exc),
            "messages": messages,
            "auth": auth.status(),
        }

    summary["messages"] = messages
    summary["auth"] = auth.status()
    return summary


@mcp.tool()
async def logout(forget_password: bool = False) -> dict:
    """Sign out of FPL: drop the stored tokens (and, if asked, the password).

    Until you sign in again the team tools fall back to public data (your last
    completed gameweek). ``forget_password`` also removes the saved password from
    the Keychain, so the next sign-in asks for it again.
    """
    forgotten = keychain.delete(PASSWORD_ACCOUNT) if forget_password else False
    auth.clear_tokens()
    return {"signed_out": True, "password_forgotten": forgotten, "auth": auth.status()}


def _gw(event: dict | None) -> dict | None:
    if not event:
        return None
    return {
        "id": event.get("id"),
        "name": event.get("name"),
        "deadline_time": event.get("deadline_time"),
        "finished": event.get("finished"),
        "average_entry_score": event.get("average_entry_score"),
        "highest_score": event.get("highest_score"),
    }


# --------------------------------------------------------------------------- #
# Tools: players & fixtures
# --------------------------------------------------------------------------- #
@mcp.tool()
async def list_players(
    position: str | None = None,
    team: str | None = None,
    max_price: float | None = None,
    min_price: float | None = None,
    max_ownership: float | None = None,
    min_minutes: int | None = None,
    sort: str = "total_points",
    limit: int = 25,
    available_only: bool = True,
) -> dict:
    """List players with live stats, filtered and sorted.

    position: GKP/DEF/MID/FWD. team: full or short name (e.g. Arsenal or ARS).
    sort: any stat field, e.g. total_points, form, ict_index, xgi, xgi90,
    selected_by_percent, ep_next, now_cost via 'price'. available_only drops
    injured/suspended players.
    """
    boot = await bootstrap()
    teams = teams_by_id(boot)
    views = [player_view(e, teams) for e in elements(boot)]
    from .fpl import filter_players, sort_players

    filtered = filter_players(
        views,
        position=position,
        team=team,
        max_price=max_price,
        min_price=min_price,
        max_ownership=max_ownership,
        min_minutes=min_minutes,
        available_only=available_only,
    )
    key = "price" if sort in ("price", "cost") else sort
    ranked = sort_players(filtered, key=key, desc=True)
    return {"count": len(filtered), "players": ranked[:limit]}


@mcp.tool()
async def get_player(player: str) -> dict:
    """Full detail for one player by id or name, including recent gameweek history."""
    boot = await bootstrap()
    element = _find_element(boot, player)
    view = _view(boot, element)
    summary = await element_summary(element["id"])
    history = [
        {
            "gameweek": row.get("round"),
            "opponent_team": row.get("opponent_team"),
            "points": row.get("total_points"),
            "minutes": row.get("minutes"),
            "goals": row.get("goals_scored"),
            "assists": row.get("assists"),
            "bps": row.get("bps"),
            "value": (row.get("value") or 0) / 10.0,
        }
        for row in summary.get("history", [])[-6:]
    ]
    upcoming = summary.get("fixtures", [])[:6]
    return {"player": view, "recent": history, "upcoming_fixtures": upcoming}


@mcp.tool()
async def fixture_difficulty(team: str, horizon: int = 6) -> dict:
    """Next N fixtures for a team with OUR difficulty rating (not FPL's FDR).

    We rate an opponent from results (points per game), recent form and xG, then
    nudge for venue. ``difficulty`` is 1 (easy) to 5 (hard); ``attack_difficulty``
    is how hard the fixture is for your attackers (opponent's defence) and
    ``defence_difficulty`` for your defenders (opponent's attack).
    ``fpl_difficulty`` is FPL's own number, shown for comparison.
    """
    boot = await bootstrap()
    teams = teams_by_id(boot)
    match = next(
        (t for t in teams.values() if team in (t["name"], t["short_name"])),
        None,
    )
    if not match:
        raise ValueError(f"No team matching '{team}'")
    context = await analyze.load_context(horizon)
    rows = context["fdr_by_team"].get(match["id"], [])
    return {
        "team": match["name"],
        "from_gameweek": context["from_event"],
        "fixtures": rows,
        "average_difficulty": strength.average_difficulty(rows),
        "average_attack_difficulty": strength.average_difficulty(rows, "attack_difficulty"),
        "average_defence_difficulty": strength.average_difficulty(rows, "defence_difficulty"),
        "average_fpl_difficulty": strength.average_difficulty(rows, "fpl_difficulty"),
        "method": (
            "difficulty = opponent strength from points per game, last-5 form and "
            "xG for/against, adjusted for venue, mapped to 1-5. Our own model."
        ),
    }


@mcp.tool()
async def league_strength() -> dict:
    """Our team ratings: table position, form, attack, defence and overall strength.

    Built from results, recent form and xG - independent of FPL's own ratings.
    ``strength``, ``attack`` and ``defence`` are 0-1 (1 = strongest / best).
    """
    context = await analyze.load_context(horizon=1)
    teams = context["teams"]
    xg = context["xg"]
    rows = []
    for team_id, record in context["records"].items():
        rate = context["ratings"].get(team_id, {})
        rows.append(
            {
                "team": teams.get(team_id, {}).get("short_name"),
                "team_name": teams.get(team_id, {}).get("name"),
                "position": record.get("position"),
                "played": record["played"],
                "points": record["points"],
                "ppg": record["ppg"],
                "goal_diff": record["goal_diff"],
                "form": record["form"],
                "form_ppg": record["form_ppg"],
                "xg_for_90": xg.get(team_id, {}).get("xg_for_90"),
                "xg_against_90": xg.get(team_id, {}).get("xg_against_90"),
                "attack": rate.get("attack"),
                "defence": rate.get("defence"),
                "strength": rate.get("strength"),
            }
        )
    rows.sort(key=lambda r: r["strength"] if r["strength"] is not None else 0, reverse=True)
    return {
        "source": "results + form + xG (football-data.co.uk)",
        "teams": rows,
    }


@mcp.tool()
async def fixture_ticker(horizon: int = 6, ascending: bool = True, limit: int = 20) -> dict:
    """Every team's average fixture difficulty over the next N games, easiest first.

    ``average_difficulty`` is our own model; ``average_fpl_difficulty`` is FPL's,
    shown for comparison. Flip ``ascending`` to see the hardest runs.
    """
    context = await analyze.load_context(horizon)
    teams = context["teams"]
    rows = []
    for team_id, fixtures_rows in context["fdr_by_team"].items():
        rows.append(
            {
                "team": teams.get(team_id, {}).get("short_name"),
                "team_name": teams.get(team_id, {}).get("name"),
                "average_difficulty": strength.average_difficulty(fixtures_rows),
                "average_attack_difficulty": strength.average_difficulty(
                    fixtures_rows, "attack_difficulty"
                ),
                "average_defence_difficulty": strength.average_difficulty(
                    fixtures_rows, "defence_difficulty"
                ),
                "average_fpl_difficulty": strength.average_difficulty(
                    fixtures_rows, "fpl_difficulty"
                ),
                "fixtures": [
                    f"{row['opponent']} ({'H' if row['home'] else 'A'})" for row in fixtures_rows
                ],
            }
        )
    rows.sort(
        key=lambda r: r["average_difficulty"] if r["average_difficulty"] is not None else 99,
        reverse=not ascending,
    )
    return {
        "horizon": horizon,
        "from_gameweek": context["from_event"],
        "ascending": ascending,
        "teams": rows[:limit],
    }


# --------------------------------------------------------------------------- #
# Tools: my team
# --------------------------------------------------------------------------- #
@mcp.tool()
async def get_entry(entry_id: int | None = None) -> dict:
    """Your manager summary: team name, overall rank, total points, bank and value.

    With an FPL login (``fpl login``), the bank, value and free transfers come
    from your live team and are marked ``source: live``; otherwise they are as of
    the last deadline (``api``) or your recorded values.
    """
    eid = _resolve_entry(entry_id)
    info = await entry(eid)
    history = await entry_history(eid)
    current = history.get("current", [])
    last = current[-1] if current else {}
    manager = (f"{info.get('player_first_name', '')} {info.get('player_last_name', '')}").strip()

    live, _reason = await _live_team(eid)
    if live:
        hist = live["entry_history"]
        bank, bank_source = _resolve_bank(round((hist.get("bank") or 0) / 10.0, 1), live=True)
        squad_value = round((hist.get("value") or 0) / 10.0, 1)
    else:
        bank, bank_source = _resolve_bank(
            round((last.get("bank") or info.get("last_deadline_bank") or 0) / 10.0, 1)
        )
        squad_value = round((last.get("value") or info.get("last_deadline_value") or 0) / 10.0, 1)
    free_transfers, ft_source, ft_estimate = _resolve_free_transfers(
        history, live.get("free_transfers") if live else None
    )

    chips_used = [c.get("name") for c in history.get("chips", [])]
    if live:
        chips_used = [c["name"] for c in live.get("chips") or [] if c.get("status") == "played"]

    return {
        "entry_id": eid,
        "team_name": info.get("name"),
        "manager": manager,
        "overall_points": info.get("summary_overall_points"),
        "overall_rank": info.get("summary_overall_rank"),
        "bank": bank,
        "bank_source": bank_source,
        "squad_value": squad_value,
        "free_transfers": free_transfers,
        "free_transfers_source": ft_source,
        "free_transfers_estimate": ft_estimate,
        "chips_used": chips_used,
    }


@mcp.tool()
async def get_my_team(entry_id: int | None = None) -> dict:
    """Your live, authenticated team - visible before a deadline.

    The public API cannot show your squad until a gameweek has kicked off, so on
    deadline day this is the only way to see the 15 you have actually saved, plus
    your real bank, free transfers, chips, captain and vice. It needs an FPL
    login (run ``fpl login`` once); without one it returns ``configured: false``
    and the other tools fall back to your last completed gameweek.
    """
    eid = _resolve_entry(entry_id)
    if not auth.configured():
        return {"configured": False, "entry_id": eid, "hint": _AUTH_HINT}
    try:
        data = await analyze.fetch_my_team(eid)
    except AuthError as exc:
        return {
            "configured": True,
            "ok": False,
            "error": "auth_rejected",
            "detail": str(exc),
            "hint": _AUTH_HINT,
        }
    except FetchError as exc:
        return {"configured": True, "ok": False, "error": "unreachable", "detail": str(exc)}

    hist = data["entry_history"]
    squad = data["squad"]
    chips = data.get("chips") or []
    return {
        "configured": True,
        "ok": True,
        "entry_id": eid,
        "source": "my-team",
        "gameweek": data["gameweek"],
        "bank": round((hist.get("bank") or 0) / 10.0, 1),
        "squad_value": round((hist.get("value") or 0) / 10.0, 1),
        "free_transfers": data.get("free_transfers"),
        "transfers_made_this_gw": data.get("transfers_made"),
        "chips_available": [c for c in chips if c.get("status") == "available"],
        "chips_used": [c for c in chips if c.get("status") == "played"],
        "captain": next((p["name"] for p in squad if p.get("is_captain")), None),
        "vice_captain": next((p["name"] for p in squad if p.get("is_vice_captain")), None),
        "squad": squad,
    }


@mcp.tool()
async def get_squad(entry_id: int | None = None, gameweek: int | None = None) -> dict:
    """Your current 15, with each player's live stats and captain/vice flags.

    Uses the authenticated live team when you are signed in (and no explicit
    gameweek is given), so a deadline-day transfer shows up immediately.
    """
    eid = _resolve_entry(entry_id)
    data = await analyze.fetch_squad(eid, gameweek)
    hist = data["entry_history"]
    live = data.get("source") == "my-team"
    bank, bank_source = _resolve_bank(round((hist.get("bank") or 0) / 10.0, 1), live=live)
    result = {
        "entry_id": eid,
        "gameweek": data["gameweek"],
        "source": data.get("source"),
        "bank": bank,
        "bank_source": bank_source,
        "squad_value": round((hist.get("value") or 0) / 10.0, 1),
        "squad": data["squad"],
    }
    if live:
        result["free_transfers"] = data.get("free_transfers")
        result["chips"] = data.get("chips")
    return result


@mcp.tool()
async def analyze_my_squad(entry_id: int | None = None, horizon: int = 5) -> dict:
    """The headline view of your team: best XI, formation, flags, fixtures, notes."""
    return await analyze.analyze_squad(_resolve_entry(entry_id), horizon)


@mcp.tool()
async def optimize_lineup(entry_id: int | None = None, horizon: int = 5) -> dict:
    """Best valid starting XI, bench order, captain and vice for the next gameweek."""
    eid = _resolve_entry(entry_id)
    context = await analyze.load_context(horizon)
    squad_data = await analyze.fetch_squad(eid)
    scorer = analyze.make_scorer(context["avg_fdr_by_team"])
    result = analyze.optimize_lineup(squad_data["squad"], scorer)
    result["gameweek"] = context["next_gameweek"] or context["current_gameweek"]
    result["squad_source"] = squad_data.get("source")
    return result


@mcp.tool()
async def suggest_transfers(
    entry_id: int | None = None,
    horizon: int = 5,
    limit: int = 8,
    bank: float | None = None,
    min_minutes: int = 270,
) -> dict:
    """One-for-one transfer suggestions within budget, ranked by projected gain.

    Fetches your squad and bank automatically; override bank to model a scenario.
    """
    eid = _resolve_entry(entry_id)
    context = await analyze.load_context(horizon)
    squad_data = await analyze.fetch_squad(eid)
    live = squad_data.get("source") == "my-team"
    if bank is not None:
        resolved_bank, bank_source = bank, "override"
    else:
        resolved_bank, bank_source = _resolve_bank(
            round((squad_data["entry_history"].get("bank") or 0) / 10.0, 1), live=live
        )
    result = analyze.suggest_transfers(
        squad_data["squad"],
        context["views"],
        context["avg_fdr_by_team"],
        bank=resolved_bank,
        limit=limit,
        min_minutes=min_minutes,
    )
    free_transfers, ft_source, ft_estimate = _resolve_free_transfers(
        await entry_history(eid), squad_data.get("free_transfers")
    )
    result["gameweek"] = context["next_gameweek"] or context["current_gameweek"]
    result["squad_source"] = squad_data.get("source")
    result["bank_source"] = bank_source
    result["free_transfers"] = free_transfers
    result["free_transfers_source"] = ft_source
    result["free_transfers_estimate"] = ft_estimate
    return result


@mcp.tool()
async def league_table(league_id: int | None = None, page: int = 1) -> dict:
    """Mini-league standings for a classic league id (defaults to your configured league)."""
    lid = league_id or load_settings().league_id
    if not lid:
        raise ValueError("No league id. Pass league_id or set FPL_LEAGUE_ID / league_id.")
    data = await league_standings(int(lid), page)
    league = data.get("league", {})
    standings = data.get("standings", {})
    return {
        "league": {"id": league.get("id"), "name": league.get("name")},
        "has_next": standings.get("has_next"),
        "page": standings.get("page"),
        "results": [
            {
                "rank": row.get("rank"),
                "entry": row.get("entry"),
                "team_name": row.get("entry_name"),
                "manager": row.get("player_name"),
                "total": row.get("total"),
                "event_total": row.get("event_total"),
            }
            for row in standings.get("results", [])
        ],
    }


# --------------------------------------------------------------------------- #
# Tools: scouting & second source
# --------------------------------------------------------------------------- #
@mcp.tool()
async def scout_report(players: list[str]) -> dict:
    """Scout-oriented view for players by id or name: risk flags, news and scout link.

    Follow the returned scout_news_link with fetch_page for the full report.
    """
    boot = await bootstrap()
    reports = []
    for ref in players:
        try:
            reports.append(scout.scout_report(_view(boot, _find_element(boot, ref))))
        except ValueError as exc:
            reports.append({"query": ref, "error": str(exc)})
    return {"reports": reports}


@mcp.tool()
async def fetch_page(url: str, max_chars: int = 8000) -> dict:
    """Fetch a web page and return cleaned readable text (for scout reports/pressers)."""
    return await scout.fetch_page_text(url, max_chars)


@mcp.tool()
async def football_data_table() -> dict:
    """Independent team table from football-data.co.uk: points, goals, xG, shots, form."""
    table = await footballdata.team_table()
    return {"source": "football-data.co.uk", "teams": table}


@mcp.tool()
async def team_form(team: str) -> dict:
    """Season-to-date league form for a team: points, goals, xG for/against, last-5."""
    table = await footballdata.team_table()
    key = footballdata.team_key(team)
    row = next(
        (t for t in table if footballdata.team_key(t["team"]) == key),
        None,
    ) or next(
        (t for t in table if key and key in footballdata.team_key(t["team"])),
        None,
    )
    if not row:
        raise ValueError(f"No team matching '{team}' in football-data.co.uk")
    return row


@mcp.tool()
async def understat_players(sort: str = "xgi", limit: int = 25, min_minutes: int = 270) -> dict:
    """Understat per-player xG/xA/xGI (a second source alongside the FPL API)."""
    players = await understat.league_players()
    pool = [p for p in players if (p.get("minutes") or 0) >= min_minutes]
    valid = ("xg", "xa", "xgi", "xg90", "xa90", "xgi90", "goals", "assists")
    key = sort if sort in valid else "xgi"
    pool.sort(key=lambda p: p.get(key) or 0, reverse=True)
    return {"source": "understat", "count": len(pool), "players": pool[:limit]}


@mcp.tool()
async def understat_teams(limit: int = 20) -> dict:
    """Understat per-team xG for/against and xG difference (attacking/defensive strength)."""
    teams = await understat.league_teams()
    return {"source": "understat", "teams": teams[:limit]}


# --------------------------------------------------------------------------- #
# Tools: team news & injuries
# --------------------------------------------------------------------------- #
@mcp.tool()
async def team_news(max_clubs: int | None = None) -> dict:
    """Latest club team news: managers' press conferences, injuries and doubts.

    Reads Fantasy Football Scout's rolling Team News round-up and returns one
    block per club (``team``, ``team_short``, ``summary``) plus a ``key_updates``
    digest. Always carries ``source_url`` and ``fetched_at`` - cite the source and
    re-check near the deadline, as this is today's truth, not a guarantee.
    """
    return await teamnews.scout_team_news(max_clubs=max_clubs)


@mcp.tool()
async def api_football_injuries(team: str | None = None, player: str | None = None) -> dict:
    """Structured injury list (player, type, reason) from API-Football.

    Needs a free API-Football key (`fpl api-key`, or FPL_API_FOOTBALL_KEY);
    without one it returns ``configured: false``. Optionally filter by ``team`` or
    ``player`` (case-insensitive substring).
    """
    return await teamnews.api_football_injuries(team=team, player=player)


# --------------------------------------------------------------------------- #
# Tools: FPL Draft (a separate game with its own, public API)
# --------------------------------------------------------------------------- #
_DRAFT_HINT = (
    "No draft league configured. Set FPL_DRAFT_LEAGUE_ID (the number in "
    "draft.premierleague.com/league/<ID>/standings) and FPL_DRAFT_ENTRY_ID, or "
    "draft_league_id / draft_entry_id / draft_team in config.toml."
)


def _manager_name(entry: dict) -> str:
    return f"{entry.get('player_first_name', '')} {entry.get('player_last_name', '')}".strip()


def _draft_league_id(league_id: int | None) -> int:
    resolved = league_id or load_settings().draft_league_id
    if not resolved:
        raise ValueError(_DRAFT_HINT)
    return int(resolved)


async def _draft_context(league_id: int | None, entry_id: int | None, *, horizon: int = 5) -> dict:
    """Assemble the draft picture: league, your squad, rivals and the free-agent pool.

    Draft element ids equal the main FPL ids, so we score them with the very same
    ``analyze`` views and fixture model rather than a second valuation pipeline.
    """
    lid = _draft_league_id(league_id)
    settings = load_settings()
    context = await analyze.load_context(horizon)
    snapshot = await draft.league_snapshot(lid)
    # Use the DRAFT bootstrap for player identity: the draft and main FPL element
    # ids diverge for a minority of players, so only this maps a draft id to the
    # right name/team/type. Fixture difficulty still comes from the main context,
    # which is keyed by team id (and the two games share team ids).
    by_id = draft.element_views(snapshot["bootstrap"])
    details = snapshot["details"]
    status = snapshot["status"]
    eid = draft.resolve_entry_id(
        details, entry_id or settings.draft_entry_id, settings.draft_team_name
    )
    entries = draft.league_entries(details)

    def squad_of(owner_entry: int) -> list[dict]:
        return [by_id[i] for i in draft.squad_element_ids(status, owner_entry) if i in by_id]

    rivals = [
        {
            "entry_id": le.get("entry_id"),
            "entry_name": le.get("entry_name"),
            "manager": _manager_name(le),
            "waiver_pick": le.get("waiver_pick"),
            "squad": squad_of(le.get("entry_id")),
        }
        for le in entries
        if le.get("entry_id") != eid
    ]
    return {
        "league_id": lid,
        "entry_id": eid,
        "details": details,
        "snapshot": snapshot,
        "context": context,
        "by_id": by_id,
        "my_squad": squad_of(eid),
        "rivals": rivals,
        "free_agents": [by_id[i] for i in draft.free_agent_ids(status) if i in by_id],
    }


@mcp.tool()
async def draft_status(league_id: int | None = None, entry_id: int | None = None) -> dict:
    """Your draft league at a glance: format, standings, waiver order and deadline.

    FPL Draft is a separate game: unique ownership, no prices, no captain, and
    position-preserving trades. Configure it with FPL_DRAFT_LEAGUE_ID and
    FPL_DRAFT_ENTRY_ID (or draft_* in config.toml).
    """
    d = await _draft_context(league_id, entry_id, horizon=1)
    details = d["details"]
    league = draft.league_meta(details)
    me = draft.entry_by_id(details, d["entry_id"]) or {}
    standings = draft.standings_map(details)
    my_stand = standings.get(me.get("id")) or {}

    def row(entry: dict) -> dict:
        standing = standings.get(entry.get("id")) or {}
        return {
            "rank": standing.get("rank"),
            "total": standing.get("total"),
            "event_total": standing.get("event_total"),
            "team_name": entry.get("entry_name"),
            "manager": _manager_name(entry),
            "waiver_pick": entry.get("waiver_pick"),
            "is_you": entry.get("entry_id") == d["entry_id"],
        }

    table = sorted(
        [row(entry) for entry in draft.league_entries(details)],
        key=lambda r: r["rank"] if r["rank"] is not None else 99,
    )
    return {
        "league": {
            "id": league.get("id"),
            "name": league.get("name"),
            "scoring": "head-to-head" if league.get("scoring") == "h" else "points",
            "trades": league.get("trades"),
            "transaction_mode": league.get("transaction_mode"),
            "closed": league.get("closed"),
            "managers": len(draft.league_entries(details)),
        },
        "you": {
            "entry_id": d["entry_id"],
            "team_name": me.get("entry_name"),
            "manager": _manager_name(me),
            "rank": my_stand.get("rank"),
            "points": my_stand.get("total"),
            "waiver_pick": me.get("waiver_pick"),
            "squad_size": len(d["my_squad"]),
        },
        "game": draft.game_state(d["snapshot"]),
        "standings": table,
        "free_agents_available": len(d["free_agents"]),
    }


@mcp.tool()
async def draft_my_squad(
    league_id: int | None = None, entry_id: int | None = None, horizon: int = 5
) -> dict:
    """Your draft XV with each player's projection, plus your best XI and bench."""
    d = await _draft_context(league_id, entry_id, horizon=horizon)
    scorer = analyze.make_scorer(d["context"]["avg_fdr_by_team"])
    squad = d["my_squad"]
    lineup = draftstrategy.best_xi(squad, scorer)
    by_pos: dict[str, list[dict]] = {}
    for player in sorted(squad, key=scorer, reverse=True):
        by_pos.setdefault(player["position"], []).append(draftstrategy.player_row(player, scorer))
    me = draft.entry_by_id(d["details"], d["entry_id"]) or {}
    return {
        "entry_id": d["entry_id"],
        "team_name": me.get("entry_name"),
        "count": len(squad),
        "projected_xi": lineup.get("projected_points"),
        "formation": lineup.get("formation"),
        "starters": lineup.get("starters"),
        "bench": lineup.get("bench"),
        "squad_by_position": by_pos,
        "method": "Score = FPL expected points x OUR fixture difficulty + form (no captain).",
    }


@mcp.tool()
async def draft_lineup(
    league_id: int | None = None, entry_id: int | None = None, horizon: int = 5
) -> dict:
    """Your best draft XI and bench order for the next gameweek (no captain)."""
    d = await _draft_context(league_id, entry_id, horizon=horizon)
    scorer = analyze.make_scorer(d["context"]["avg_fdr_by_team"])
    lineup = draftstrategy.best_xi(d["my_squad"], scorer)
    lineup["entry_id"] = d["entry_id"]
    lineup["gameweek"] = (d["snapshot"].get("game") or {}).get("next_event")
    return lineup


@mcp.tool()
async def draft_free_agents(
    position: str | None = None,
    league_id: int | None = None,
    entry_id: int | None = None,
    horizon: int = 5,
    min_minutes: int = 0,
    limit: int = 25,
) -> dict:
    """The best available free agents (unowned players) in your draft league.

    Ranked by the same projection as the rest of the toolkit, so a low-minutes
    player only surfaces if expected points say so. Raise ``min_minutes`` to
    hide small samples (e.g. 270 for 'has played about three games').
    """
    d = await _draft_context(league_id, entry_id, horizon=horizon)
    scorer = analyze.make_scorer(d["context"]["avg_fdr_by_team"])
    pool = [
        p
        for p in d["free_agents"]
        if p.get("status") in ("a", "d") and (p.get("minutes") or 0) >= min_minutes
    ]
    if position:
        pool = [p for p in pool if p["position"] == position.upper()]
    pool.sort(key=scorer, reverse=True)
    return {
        "count": len(pool),
        "free_agents": [draftstrategy.player_row(p, scorer) for p in pool[:limit]],
        "method": "Unowned players, scored like a classic player. Filter by position/minutes.",
    }


@mcp.tool()
async def draft_waivers(
    league_id: int | None = None,
    entry_id: int | None = None,
    horizon: int = 5,
    limit: int = 6,
) -> dict:
    """Waiver / free-agency calls: who to claim and who to drop to stay legal.

    Each pick is a same-position swap (Draft keeps 2/5/5/3), ranked by the gain to
    your best XI. Your waiver priority is included - a lower pick number claims first.
    """
    d = await _draft_context(league_id, entry_id, horizon=horizon)
    scorer = analyze.make_scorer(d["context"]["avg_fdr_by_team"])
    result = draftstrategy.waiver_recommendations(
        d["my_squad"],
        d["free_agents"],
        scorer,
        fdr_by_team=d["context"]["avg_fdr_by_team"],
        limit=limit,
    )
    me = draft.entry_by_id(d["details"], d["entry_id"]) or {}
    order = draft.waiver_order(d["details"])
    result["entry_id"] = d["entry_id"]
    result["gameweek"] = (d["snapshot"].get("game") or {}).get("next_event")
    result["waiver_pick"] = me.get("waiver_pick")
    result["waiver_pick_note"] = (
        f"waiver_pick {me.get('waiver_pick')} of {len(order)} "
        "(1 = first claim; it improves as you pass)"
    )
    return result


@mcp.tool()
async def draft_trades(
    league_id: int | None = None,
    entry_id: int | None = None,
    horizon: int = 5,
    limit: int = 6,
) -> dict:
    """Realistic, position-legal trade proposals, plus any live offers involving you.

    Draft trades preserve positions (a MID for a MID) - the squad is fixed at
    2/5/5/3, so a swap is zero-sum on raw projection. The winnable ones target a
    rival who is DEEP where you are short, so the player you take is spare for
    them; 'their_xi_gain' is the partner's own projected delta (>= 0 is honest).
    """
    d = await _draft_context(league_id, entry_id, horizon=horizon)
    scorer = analyze.make_scorer(d["context"]["avg_fdr_by_team"])
    result = draftstrategy.trade_proposals(
        d["my_squad"],
        d["rivals"],
        scorer,
        fdr_by_team=d["context"]["avg_fdr_by_team"],
        limit=limit,
    )
    by_id = d["by_id"]
    owners = {r["entry_id"]: r.get("entry_name") for r in d["rivals"]}

    def named(ids: list) -> list[dict]:
        rows = []
        for element_id in ids or []:
            player = by_id.get(element_id)
            rows.append(draftstrategy.player_row(player, scorer) if player else {"id": element_id})
        return rows

    try:
        activity = draft.trade_activity(await draft.trades(d["league_id"]), d["entry_id"])
    except FetchError:
        activity = {"count": 0, "trades": []}
    for trade in activity.get("trades", []):
        trade["with_entry"] = owners.get(trade["with_entry"], trade["with_entry"])
        trade["you_receive"] = named(trade["you_receive"])
        trade["you_give"] = named(trade["you_give"])

    result["entry_id"] = d["entry_id"]
    result["gameweek"] = (d["snapshot"].get("game") or {}).get("next_event")
    result["active_trades_involving_you"] = activity
    return result


@mcp.tool()
async def draft_rosters(
    league_id: int | None = None, entry_id: int | None = None, horizon: int = 5
) -> dict:
    """Every manager's draft squad (who owns whom) - context for a trade."""
    d = await _draft_context(league_id, entry_id, horizon=horizon)
    scorer = analyze.make_scorer(d["context"]["avg_fdr_by_team"])
    me = draft.entry_by_id(d["details"], d["entry_id"]) or {}
    rosters = [
        {
            "team_name": me.get("entry_name"),
            "manager": _manager_name(me),
            "is_you": True,
            "squad": [draftstrategy.player_row(p, scorer) for p in d["my_squad"]],
        }
    ]
    for rival in d["rivals"]:
        rosters.append(
            {
                "team_name": rival.get("entry_name"),
                "manager": rival.get("manager"),
                "is_you": False,
                "squad": [draftstrategy.player_row(p, scorer) for p in rival.get("squad") or []],
            }
        )
    return {"league_id": d["league_id"], "rosters": rosters}


# --------------------------------------------------------------------------- #
# Tool: gameweek digest - one call across your teams
# --------------------------------------------------------------------------- #
async def _classic_digest(horizon: int) -> dict:
    """The classic digest: the headline squad review plus transfer ideas, one fetch."""
    settings = load_settings()
    if not settings.entry_id:
        return {
            "configured": False,
            "hint": "Set FPL_ENTRY_ID (or entry_id in config.toml) to include your classic team.",
        }
    eid = settings.entry_id
    try:
        # Fetch once and share: the XI and the transfer ideas must come from the
        # same squad (my-team can fall back to the public picks between calls).
        context = await analyze.load_context(horizon)
        squad_data = await analyze.fetch_squad(eid)
        history = await entry_history(eid)
        entry_info = await entry(eid)
        view = await analyze.analyze_squad(
            eid,
            horizon,
            context=context,
            squad_data=squad_data,
            history=history,
            entry_info=entry_info,
        )
        swaps = analyze.suggest_transfers(
            squad_data["squad"],
            context["views"],
            context["avg_fdr_by_team"],
            bank=view.get("bank") or 0.0,
            limit=3,
        )
    except (AuthError, FetchError) as exc:
        return {"configured": True, "error": "unreachable", "detail": str(exc)}

    boot = context["bootstrap"]
    nxt = next_gameweek(boot) or current_gameweek(boot)
    manager = view.get("manager") or {}
    return {
        "configured": True,
        "kind": "classic",
        "entry_id": eid,
        "team_name": manager.get("team_name"),
        "manager": manager.get("manager"),
        "gameweek": nxt.get("id") if nxt else view.get("gameweek"),
        "deadline": nxt.get("deadline_time") if nxt else None,
        "squad_gameweek": view.get("gameweek"),
        "squad_source": view.get("squad_source"),
        "bank": view.get("bank"),
        "bank_source": view.get("bank_source"),
        "free_transfers": view.get("free_transfers"),
        "free_transfers_source": view.get("free_transfers_source"),
        "chips_available": [
            c.get("name") for c in (view.get("chips") or []) if c.get("status") == "available"
        ],
        "lineup": {
            "formation": view.get("formation"),
            "projected_points": view.get("projected_points"),
            "captain": view.get("captain"),
            "vice_captain": view.get("vice_captain"),
            "starters": view.get("starters"),
            "bench": view.get("bench"),
        },
        "flags": view.get("flagged_players"),
        "top_transfers": swaps.get("top_transfers", []),
        "notes": view.get("notes"),
    }


async def _draft_digest(horizon: int) -> dict:
    """The draft gameweek digest, composed from the draft tools' own logic."""
    settings = load_settings()
    if not settings.draft_league_id:
        return {"configured": False, "hint": _DRAFT_HINT}
    try:
        d = await _draft_context(None, None, horizon=horizon)
    except (FetchError, ValueError) as exc:
        return {"configured": True, "error": "unreachable", "detail": str(exc)}

    fdr = d["context"]["avg_fdr_by_team"]
    scorer = analyze.make_scorer(fdr)
    lineup = draftstrategy.best_xi(d["my_squad"], scorer)
    waivers = draftstrategy.waiver_recommendations(
        d["my_squad"], d["free_agents"], scorer, fdr_by_team=fdr, limit=3
    )
    trades = draftstrategy.trade_proposals(
        d["my_squad"], d["rivals"], scorer, fdr_by_team=fdr, limit=3
    )
    me = draft.entry_by_id(d["details"], d["entry_id"]) or {}
    league = draft.league_meta(d["details"])
    game = draft.game_state(d["snapshot"])
    timings = game.get("next_event_timings") or {}
    flags = [draftstrategy.player_row(p, scorer) for p in d["my_squad"] if p.get("status") != "a"]

    notes: list[str] = []
    if flags:
        notes.append("Flagged: " + ", ".join(f["name"] for f in flags))
    if me.get("waiver_pick"):
        notes.append(
            f"Waiver priority {me.get('waiver_pick')} of {len(draft.league_entries(d['details']))}"
        )

    return {
        "configured": True,
        "kind": "draft",
        "league": {"id": league.get("id"), "name": league.get("name")},
        "entry_id": d["entry_id"],
        "team_name": me.get("entry_name"),
        "manager": _manager_name(me),
        "gameweek": game.get("next_event"),
        "deadline": timings.get("deadline_time"),
        "waivers_time": timings.get("waivers_time"),
        "trades_time": timings.get("trades_time"),
        "waiver_pick": me.get("waiver_pick"),
        "lineup": {
            "formation": lineup.get("formation"),
            "projected_points": lineup.get("projected_points"),
            "starters": lineup.get("starters"),
            "bench": lineup.get("bench"),
        },
        "flags": flags,
        "waivers": waivers.get("recommendations"),
        "trade_ideas": trades.get("proposals", [])[:3],
        "notes": notes,
    }


async def build_gameweek_digest(which: str = "all", horizon: int = 5) -> dict:
    """Assemble the per-team gameweek digest (the ``gameweek_digest`` tool body)."""
    requested = (which or "all").strip().lower()
    teams: dict = {}
    if requested in ("all", "classic", "fpl"):
        teams["classic"] = await _classic_digest(horizon)
    if requested in ("all", "draft"):
        teams["draft"] = await _draft_digest(horizon)
    if not teams:
        raise ValueError("which must be one of: all, classic, draft")
    return {
        "which": requested,
        "horizon": horizon,
        "generated_at": datetime.now(UTC).isoformat(),
        "teams": teams,
    }


@mcp.tool()
async def gameweek_digest(which: str = "all", horizon: int = 5) -> dict:
    """One-call gameweek digest for each of your teams (classic FPL and Draft).

    Composes the essentials for the next deadline into a single payload: the XI
    and its projection, flagged players, and the top action - transfer ideas for
    the classic team, waiver claims and trade ideas for the draft team.
    ``which`` is "all" (default), "classic" or "draft"; a team you have not
    configured is reported as such rather than erroring.
    """
    return await build_gameweek_digest(which, horizon)


@mcp.tool()
async def gameweek_digest_markdown(
    which: str = "all", horizon: int = 5, path: str | None = None
) -> dict:
    """The gameweek digest as a readable Markdown document.

    The same content as ``gameweek_digest``, rendered for a human to read: a
    section per team with the XI as a table, the flags, and the top moves
    (transfers, waiver claims, trade ideas). Pass ``path`` to also write it to a
    file - ``~`` is expanded and parent directories are created - and the
    resolved path comes back alongside the text. It writes only the report; it
    never touches your FPL account.
    """
    return await render_markdown_digest(which, horizon, path)


async def render_markdown_digest(
    which: str = "all", horizon: int = 5, path: str | None = None
) -> dict:
    """Render the digest to Markdown and optionally write it to ``path``."""
    result = await build_gameweek_digest(which, horizon)
    markdown = digest.to_markdown(result)
    out: dict = {"which": result["which"], "horizon": horizon, "markdown": markdown}
    if path:
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(markdown, encoding="utf-8")
        out["path"] = str(target.resolve())
    return out


def main() -> None:
    """Run the server: stdio by default, or HTTP for one shared process."""
    parser = argparse.ArgumentParser(
        prog="fpl-assistant-mcp",
        description="FPL assistant MCP server (stdio by default).",
    )
    parser.add_argument(
        "--transport",
        default=os.environ.get("FPL_MCP_TRANSPORT", "stdio"),
        choices=["stdio", "streamable-http", "sse"],
        help="Transport to serve on (default: stdio).",
    )
    parser.add_argument("--host", default=os.environ.get("FPL_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("FPL_MCP_PORT", "8765")))
    args = parser.parse_args()

    if args.transport == "stdio":
        mcp.run(transport="stdio")
    else:
        # stateless: no per-session bookkeeping on a long-lived shared server
        mcp.run(
            transport=args.transport,
            host=args.host,
            port=args.port,
            stateless_http=True,
        )


if __name__ == "__main__":
    main()
