"""A small command-line front end over the same tools the MCP server exposes.

Handy for eyeballing output or wiring into a cron/notify job without an agent:

    fpl status
    fpl players --position MID --sort xgi90 --limit 10
    fpl login                 # sign in via a browser (stores a refresh token)
    fpl squad                 # uses FPL_ENTRY_ID
    fpl my-team               # live, authenticated squad (needs fpl login)
    fpl transfers
    fpl understat --sort xgi90
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any, NoReturn

from . import auth, keychain, login, mcp_server, scout, teamnews
from .config import load_settings
from .fpl import bootstrap, elements, me, player_view, teams_by_id


def _print(data: Any) -> None:
    print(json.dumps(data, indent=2, default=str))


def _fail(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    raise SystemExit(1)


async def _me() -> dict:
    try:
        account = await me()
    except Exception as exc:  # noqa: BLE001 - a CLI should print, not traceback
        return {"configured": auth.configured(), "error": str(exc)}
    return {"configured": auth.configured(), "account": account}


async def _detect_entry() -> int | None:
    info = await _me()
    player = (info.get("account") or {}).get("player") or {}
    return player.get("entry")


def _api_key(args: argparse.Namespace) -> dict:
    """Store/forget/report the API-Football key. The key never touches argv."""
    if args.forget:
        return {"api_football_key_removed": keychain.delete(teamnews.API_FOOTBALL_KEY_ACCOUNT)}
    if args.save:
        if not keychain.available():
            return {"saved": False, "error": "Keychain unavailable (needs macOS + `security`)"}
        import getpass

        secret = getpass.getpass("API-Football key (hidden): ").strip()
        if not secret:
            return {"saved": False, "error": "no key entered"}
        return {"api_football_key_saved": keychain.set(teamnews.API_FOOTBALL_KEY_ACCOUNT, secret)}
    return {
        "configured": teamnews.api_football_configured(),
        "source": "FPL_API_FOOTBALL_KEY env var or the macOS Keychain (item 'api-football')",
    }


async def _run(args: argparse.Namespace) -> None:
    if args.command == "status":
        _print(await mcp_server.status())
    elif args.command == "login":
        settings = load_settings()
        email = args.email or settings.email
        # Prompt on the main thread so the hidden prompt has a controlling TTY.
        password = login.resolve_password(email=email, prompt=True) if args.save_password else None
        try:
            # Playwright's sync API must not run inside the event loop.
            summary = await asyncio.to_thread(
                login.run_login,
                timeout=args.timeout,
                headless=args.headless,
                email=email,
                password=password,
                prompt=False,
                save_password=args.save_password,
            )
        except (login.PlaywrightMissing, TimeoutError, RuntimeError) as exc:
            _fail(str(exc))
        detected = await _detect_entry()
        if detected:
            summary["entry_id"] = detected
        _print(summary)
    elif args.command == "logout":
        cleared_password = (
            keychain.delete(login.PASSWORD_ACCOUNT) if args.forget_password else False
        )
        auth.clear_tokens()
        _print(
            {
                "signed_out": True,
                "password_forgotten": cleared_password,
                "tokens_file": str(auth.tokens_path()),
            }
        )
    elif args.command == "auth-status":
        _print(auth.status())
    elif args.command == "me":
        _print(await _me())
    elif args.command == "players":
        from .fpl import filter_players, sort_players

        boot = await bootstrap()
        teams = teams_by_id(boot)
        views = [player_view(e, teams) for e in elements(boot)]
        filtered = filter_players(
            views,
            position=args.position,
            team=args.team,
            max_price=args.max_price,
            min_minutes=args.min_minutes,
            available_only=not args.include_flagged,
        )
        key = "price" if args.sort in ("price", "cost") else args.sort
        _print({"count": len(filtered), "players": sort_players(filtered, key, True)[: args.limit]})
    elif args.command == "player":
        _print(await mcp_server.get_player(args.player))
    elif args.command == "fixtures":
        _print(await mcp_server.fixture_difficulty(args.team, args.horizon))
    elif args.command == "ticker":
        _print(await mcp_server.fixture_ticker(args.horizon, args.ascending, args.limit))
    elif args.command == "strength":
        _print(await mcp_server.league_strength())
    elif args.command == "table":
        _print(await mcp_server.football_data_table())
    elif args.command == "form":
        _print(await mcp_server.team_form(args.team))
    elif args.command == "squad":
        _print(await mcp_server.get_squad(args.entry_id, args.gameweek))
    elif args.command == "my-team":
        _print(await mcp_server.get_my_team(args.entry_id))
    elif args.command == "analyze":
        _print(await mcp_server.analyze_my_squad(args.entry_id, args.horizon))
    elif args.command == "lineup":
        _print(await mcp_server.optimize_lineup(args.entry_id, args.horizon))
    elif args.command == "transfers":
        _print(
            await mcp_server.suggest_transfers(args.entry_id, args.horizon, args.limit, args.bank)
        )
    elif args.command == "league":
        _print(await mcp_server.league_table(args.league_id, args.page))
    elif args.command == "scout":
        _print(await mcp_server.scout_report(args.players))
    elif args.command == "understat":
        _print(await mcp_server.understat_players(args.sort, args.limit, args.min_minutes))
    elif args.command == "understat-teams":
        _print(await mcp_server.understat_teams(args.limit))
    elif args.command == "team-news":
        _print(await mcp_server.team_news(args.max_clubs))
    elif args.command == "injuries":
        _print(await mcp_server.api_football_injuries(args.team, args.player))
    elif args.command == "api-key":
        _print(_api_key(args))
    elif args.command == "draft-status":
        _print(await mcp_server.draft_status(args.league_id, args.entry_id))
    elif args.command == "draft-squad":
        _print(await mcp_server.draft_my_squad(args.league_id, args.entry_id, args.horizon))
    elif args.command == "draft-lineup":
        _print(await mcp_server.draft_lineup(args.league_id, args.entry_id, args.horizon))
    elif args.command == "draft-free-agents":
        _print(
            await mcp_server.draft_free_agents(
                args.position,
                args.league_id,
                args.entry_id,
                args.horizon,
                args.min_minutes,
                args.limit,
            )
        )
    elif args.command == "draft-waivers":
        _print(
            await mcp_server.draft_waivers(args.league_id, args.entry_id, args.horizon, args.limit)
        )
    elif args.command == "draft-trades":
        _print(
            await mcp_server.draft_trades(args.league_id, args.entry_id, args.horizon, args.limit)
        )
    elif args.command == "draft-rosters":
        _print(await mcp_server.draft_rosters(args.league_id, args.entry_id, args.horizon))
    elif args.command == "digest":
        if args.fmt in ("md", "markdown") or args.out:
            res = await mcp_server.gameweek_digest_markdown(args.which, args.horizon, args.out)
            if res.get("path"):
                print(f"wrote {res['path']}")
            else:
                print(res["markdown"])
        else:
            _print(await mcp_server.gameweek_digest(args.which, args.horizon))
    elif args.command == "page":
        _print(await scout.fetch_page_text(args.url, args.max_chars))
    else:  # pragma: no cover - argparse enforces known commands
        raise SystemExit(f"unknown command {args.command!r}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fpl", description="Fantasy Premier League assistant")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Config and current/next gameweek")

    p_login = sub.add_parser("login", help="Sign in via a browser (stores a refresh token)")
    p_login.add_argument("--timeout", type=float, default=300.0, help="Seconds to wait for login")
    p_login.add_argument(
        "--headless", action="store_true", help="No visible window (rarely useful)"
    )
    p_login.add_argument("--email", default=None, help="Your FPL account email (else from config)")
    p_login.add_argument(
        "--save-password",
        action="store_true",
        dest="save_password",
        help="Prompt for your password (hidden) and save it to the macOS Keychain",
    )

    p_logout = sub.add_parser("logout", help="Forget the stored FPL token")
    p_logout.add_argument(
        "--forget-password",
        action="store_true",
        dest="forget_password",
        help="Also delete the saved FPL password from the Keychain",
    )
    sub.add_parser("auth-status", help="Show whether you are signed in to FPL")
    sub.add_parser("me", help="Your FPL account (needs login)")

    p_players = sub.add_parser("players", help="List players")
    p_players.add_argument("--position", choices=["GKP", "DEF", "MID", "FWD"])
    p_players.add_argument("--team")
    p_players.add_argument("--max-price", type=float, dest="max_price")
    p_players.add_argument("--min-minutes", type=int, default=None, dest="min_minutes")
    p_players.add_argument("--sort", default="total_points")
    p_players.add_argument("--limit", type=int, default=25)
    p_players.add_argument("--include-flagged", action="store_true")

    p_player = sub.add_parser("player", help="One player's detail")
    p_player.add_argument("player")

    p_fix = sub.add_parser("fixtures", help="A team's upcoming fixtures (our difficulty)")
    p_fix.add_argument("team")
    p_fix.add_argument("--horizon", type=int, default=6)

    p_ticker = sub.add_parser("ticker", help="Every team's upcoming fixture difficulty")
    p_ticker.add_argument("--horizon", type=int, default=6)
    p_ticker.add_argument("--desc", action="store_false", dest="ascending", help="Hardest first")
    p_ticker.add_argument("--limit", type=int, default=20)

    sub.add_parser("strength", help="Our team ratings (results, form, xG)")

    sub.add_parser("table", help="Independent team table (football-data.co.uk)")

    p_form = sub.add_parser("form", help="A team's season form (football-data.co.uk)")
    p_form.add_argument("team")

    for name in ("squad", "analyze", "lineup", "transfers"):
        p = sub.add_parser(name)
        p.add_argument("--entry-id", type=int, default=None)
        p.add_argument("--horizon", type=int, default=5)
        if name == "squad":
            p.add_argument("--gameweek", type=int, default=None)
        if name == "transfers":
            p.add_argument("--limit", type=int, default=8)
            p.add_argument("--bank", type=float, default=None)

    p_myteam = sub.add_parser("my-team", help="Live authenticated squad (needs `fpl login`)")
    p_myteam.add_argument("--entry-id", type=int, default=None)

    p_league = sub.add_parser("league", help="Mini-league standings")
    p_league.add_argument("--league-id", type=int, default=None)
    p_league.add_argument("--page", type=int, default=1)

    p_scout = sub.add_parser("scout", help="Scout report for players")
    p_scout.add_argument("players", nargs="+")

    p_us = sub.add_parser("understat", help="Understat player xG/xA")
    p_us.add_argument("--sort", default="xgi")
    p_us.add_argument("--limit", type=int, default=25)
    p_us.add_argument("--min-minutes", type=int, default=270, dest="min_minutes")

    p_ust = sub.add_parser("understat-teams", help="Understat team xG for/against")
    p_ust.add_argument("--limit", type=int, default=20)

    p_news = sub.add_parser("team-news", help="Latest club team news (FFScout pressers)")
    p_news.add_argument("--max-clubs", type=int, default=None, dest="max_clubs")

    p_inj = sub.add_parser("injuries", help="Structured injury list (API-Football, needs a key)")
    p_inj.add_argument("--team", default=None)
    p_inj.add_argument("--player", default=None)

    p_key = sub.add_parser("api-key", help="Store/forget the API-Football key (Keychain)")
    p_key.add_argument("--save", action="store_true", help="Prompt (hidden) and store it")
    p_key.add_argument("--forget", action="store_true", help="Delete the stored key")

    p_draft_status = sub.add_parser("draft-status", help="Your FPL Draft league at a glance")
    p_draft_status.add_argument("--league-id", type=int, default=None, dest="league_id")
    p_draft_status.add_argument("--entry-id", type=int, default=None, dest="entry_id")

    for draft_name, draft_help in (
        ("draft-squad", "Your draft XV and best XI"),
        ("draft-lineup", "Your best draft XI for the next gameweek"),
        ("draft-rosters", "Every manager's draft squad"),
    ):
        p = sub.add_parser(draft_name, help=draft_help)
        p.add_argument("--league-id", type=int, default=None, dest="league_id")
        p.add_argument("--entry-id", type=int, default=None, dest="entry_id")
        p.add_argument("--horizon", type=int, default=5)

    p_dfa = sub.add_parser("draft-free-agents", help="Best available free agents")
    p_dfa.add_argument("--position", choices=["GKP", "DEF", "MID", "FWD"])
    p_dfa.add_argument("--league-id", type=int, default=None, dest="league_id")
    p_dfa.add_argument("--entry-id", type=int, default=None, dest="entry_id")
    p_dfa.add_argument("--horizon", type=int, default=5)
    p_dfa.add_argument("--min-minutes", type=int, default=0, dest="min_minutes")
    p_dfa.add_argument("--limit", type=int, default=25)

    for draft_name, draft_help in (
        ("draft-waivers", "Waiver/free-agency calls: who to claim and drop"),
        ("draft-trades", "Position-legal trade proposals"),
    ):
        p = sub.add_parser(draft_name, help=draft_help)
        p.add_argument("--league-id", type=int, default=None, dest="league_id")
        p.add_argument("--entry-id", type=int, default=None, dest="entry_id")
        p.add_argument("--horizon", type=int, default=5)
        p.add_argument("--limit", type=int, default=6)

    p_digest = sub.add_parser("digest", help="Gameweek digest for each of your teams")
    p_digest.add_argument("--which", choices=["all", "classic", "draft"], default="all")
    p_digest.add_argument("--horizon", type=int, default=5)
    p_digest.add_argument(
        "--format",
        dest="fmt",
        choices=["json", "markdown", "md"],
        default="json",
        help="json (default) or markdown for a readable document",
    )
    p_digest.add_argument(
        "--out",
        metavar="PATH",
        default=None,
        help="write the Markdown digest to PATH (implies --format markdown)",
    )

    p_page = sub.add_parser("page", help="Fetch a page as text")
    p_page.add_argument("url")
    p_page.add_argument("--max-chars", type=int, default=8000, dest="max_chars")

    return parser


def main() -> None:
    args = _build_parser().parse_args()
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
