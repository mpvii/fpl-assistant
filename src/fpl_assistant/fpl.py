"""The official Fantasy Premier League API.

Base: ``https://fantasy.premierleague.com/api``

Endpoints used (all public, no auth):

* ``bootstrap-static/``            - every player, team, gameweek and rule
* ``fixtures/``                    - the full season fixture list with difficulty
* ``element-summary/{id}/``        - one player's history and upcoming fixtures
* ``entry/{id}/``                  - a manager's summary (rank, bank, value)
* ``entry/{id}/event/{gw}/picks/`` - a manager's picks for one gameweek
* ``entry/{id}/history/``          - a manager's gameweek-by-gameweek history
* ``leagues-classic/{id}/standings/`` - mini-league standings

The client returns raw API shapes and offers small, well-named helpers to
reshape them into things an analyst (or an agent) actually wants: a flat
player view, per-team fixture difficulty, and so on.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .http import AuthError, FetchError, HttpClient

BASE = "https://fantasy.premierleague.com/api"

POSITION_NAMES = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}

# TTLs (seconds): cheap, stable data caches longer than team-specific data.
TTL_BOOTSTRAP = 3600
TTL_FIXTURES = 3600
TTL_ELEMENT = 3600
TTL_ENTRY = 300
TTL_LEAGUE = 600

_client: HttpClient | None = None


def client() -> HttpClient:
    global _client
    if _client is None:
        _client = HttpClient()
    return _client


# --------------------------------------------------------------------------- #
# Raw endpoints
# --------------------------------------------------------------------------- #
async def bootstrap(*, force: bool = False) -> dict:
    return await client().get_json(f"{BASE}/bootstrap-static/", ttl=TTL_BOOTSTRAP, force=force)


async def fixtures(*, force: bool = False) -> list[dict]:
    return await client().get_json(f"{BASE}/fixtures/", ttl=TTL_FIXTURES, force=force)


async def element_summary(player_id: int, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/element-summary/{player_id}/", ttl=TTL_ELEMENT, force=force
    )


async def entry(entry_id: int, *, force: bool = False) -> dict:
    return await client().get_json(f"{BASE}/entry/{entry_id}/", ttl=TTL_ENTRY, force=force)


async def entry_picks(entry_id: int, gameweek: int, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/entry/{entry_id}/event/{gameweek}/picks/", ttl=TTL_ENTRY, force=force
    )


async def entry_history(entry_id: int, *, force: bool = False) -> dict:
    return await client().get_json(f"{BASE}/entry/{entry_id}/history/", ttl=TTL_ENTRY, force=force)


async def my_team(entry_id: int, *, force: bool = False) -> dict:
    """Your *live* team - the authenticated endpoint.

    This is the only endpoint that shows your uncommitted squad before a
    deadline (the public ``entry_picks`` only exists once a gameweek has
    started), and the only one that reports your real free transfers, bank and
    chips. It is sent with ``X-API-Authorization: Bearer <access_token>`` (see
    :mod:`fpl_assistant.auth`) and is never cached.
    """
    return await client().get_json(
        f"{BASE}/my-team/{entry_id}/",
        auth_read=True,
        force=force,
    )


async def me(*, force: bool = False) -> dict:
    """The signed-in account: ``{"player": ..., "watched": [...]}``.

    Unauthenticated it returns ``{"player": None}``; authenticated, ``player``
    carries your entry id, so this doubles as a login check and an entry-id
    lookup. Sent with the same Bearer header as :func:`my_team`.
    """
    return await client().get_json(f"{BASE}/me/", auth_read=True, force=force)


async def league_standings(league_id: int, page: int = 1, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/leagues-classic/{league_id}/standings/?page_standings={page}",
        ttl=TTL_LEAGUE,
        force=force,
    )


# --------------------------------------------------------------------------- #
# Derived helpers
# --------------------------------------------------------------------------- #
def teams_by_id(boot: dict) -> dict[int, dict]:
    return {t["id"]: t for t in boot.get("teams", [])}


def elements(boot: dict) -> list[dict]:
    return boot.get("elements", [])


def elements_by_id(boot: dict) -> dict[int, dict]:
    return {e["id"]: e for e in boot.get("elements", [])}


def current_gameweek(boot: dict) -> dict | None:
    for event in boot.get("events", []):
        if event.get("is_current"):
            return event
    return None


def next_gameweek(boot: dict) -> dict | None:
    for event in boot.get("events", []):
        if event.get("is_next"):
            return event
    # fall back to the earliest unfinished event
    unfinished = [e for e in boot.get("events", []) if not e.get("finished")]
    return unfinished[0] if unfinished else None


def gameweek(boot: dict, gw_id: int) -> dict | None:
    for event in boot.get("events", []):
        if event.get("id") == gw_id:
            return event
    return None


def next_unfinished_gameweek_id(boot: dict) -> int | None:
    nxt = next_gameweek(boot)
    return nxt["id"] if nxt else None


def player_view(element: dict, teams: dict[int, dict]) -> dict:
    """Flatten a bootstrap element into the fields worth reasoning about."""
    team = teams.get(element.get("team", 0), {})
    price = element.get("now_cost", 0) / 10.0
    status = element.get("status", "a")
    return {
        "id": element["id"],
        "name": element.get("web_name") or element.get("second_name", ""),
        "full_name": f"{element.get('first_name', '')} {element.get('second_name', '')}".strip(),
        "team": team.get("name"),
        "team_id": element.get("team"),
        "team_short": team.get("short_name"),
        "element_type": element.get("element_type"),
        "position": POSITION_NAMES.get(element.get("element_type"), "?"),
        "price": round(price, 1),
        "status": status,
        "flagged": status != "a",
        "news": element.get("news") or "",
        "chance_of_playing": element.get("chance_of_playing_next_round"),
        "form": _num(element.get("form")),
        "points_per_game": _num(element.get("points_per_game")),
        "total_points": element.get("total_points"),
        "minutes": element.get("minutes"),
        "starts": element.get("starts"),
        "goals": element.get("goals_scored"),
        "assists": element.get("assists"),
        "clean_sheets": element.get("clean_sheets"),
        "bonus": element.get("bonus"),
        "bps": element.get("bps"),
        "ict_index": _num(element.get("ict_index")),
        "influence": _num(element.get("influence")),
        "creativity": _num(element.get("creativity")),
        "threat": _num(element.get("threat")),
        "xg": _num(element.get("expected_goals")),
        "xa": _num(element.get("expected_assists")),
        "xgi": _num(element.get("expected_goal_involvements")),
        "xg90": _num(element.get("expected_goals_per_90")),
        "xa90": _num(element.get("expected_assists_per_90")),
        "xgi90": _num(element.get("expected_goal_involvements_per_90")),
        "xgc90": _num(element.get("expected_goals_conceded_per_90")),
        "selected_by_percent": _num(element.get("selected_by_percent")),
        "transfers_in_event": element.get("transfers_in_event"),
        "transfers_out_event": element.get("transfers_out_event"),
        "cost_change_event": element.get("cost_change_event"),
        "cost_change_start": element.get("cost_change_start"),
        "value_form": _num(element.get("value_form")),
        "value_season": _num(element.get("value_season")),
        "ep_next": _num(element.get("ep_next")),
        "ep_this": _num(element.get("ep_this")),
        "penalties_order": element.get("penalties_order"),
        "corners_order": element.get("corners_and_indirect_freekicks_order"),
        "direct_freekicks_order": element.get("direct_freekicks_order"),
        "defensive_contribution_per_90": _num(element.get("defensive_contribution_per_90")),
        "scout_risks": element.get("scout_risks") or "",
        "scout_news_link": element.get("scout_news_link"),
    }


def _num(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return None


def _tenths(value: Any) -> float | None:
    """FPL stores money in tenths of a million (27 -> £2.7m)."""
    if value in (None, ""):
        return None
    try:
        return round(float(value) / 10.0, 1)
    except (TypeError, ValueError):
        return None


def my_team_view(data: dict, boot: dict) -> dict:
    """Reshape the authenticated ``my-team`` payload into our usual flat shapes.

    Returns the squad as player views (with captain/vice/multiplier and, unlike
    the public picks, purchase/selling prices) plus bank, value, free transfers,
    transfers made and chips. ``*_tenths`` keep the raw units the public
    ``entry_history`` uses, so downstream code can treat both the same.
    """
    teams = teams_by_id(boot)
    by_id = elements_by_id(boot)
    squad: list[dict] = []
    for pick in data.get("picks", []):
        element = by_id.get(pick.get("element"))
        if not element:
            continue
        view = player_view(element, teams)
        view["multiplier"] = pick.get("multiplier")
        view["is_captain"] = pick.get("is_captain")
        view["is_vice_captain"] = pick.get("is_vice_captain")
        view["squad_position"] = pick.get("position")
        view["purchase_price"] = _tenths(pick.get("purchase_price"))
        view["selling_price"] = _tenths(pick.get("selling_price"))
        squad.append(view)

    transfers = data.get("transfers") or {}
    chips = [
        {
            "name": chip.get("name"),
            "status": chip.get("status_for_entry"),
            "start_event": chip.get("start_event"),
            "stop_event": chip.get("stop_event"),
        }
        for chip in data.get("chips", [])
    ]
    return {
        "squad": squad,
        "bank_tenths": transfers.get("bank"),
        "value_tenths": transfers.get("value"),
        "bank": _tenths(transfers.get("bank")),
        "value": _tenths(transfers.get("value")),
        "free_transfers": transfers.get("limit"),
        "transfers_made": transfers.get("made"),
        "event": transfers.get("event"),
        "chips": chips,
    }


def team_fixture_difficulty(
    fixtures_list: Iterable[dict],
    teams: dict[int, dict],
    team_id: int,
    from_event: int,
    horizon: int = 6,
) -> list[dict]:
    """The next ``horizon`` fixtures for a team, with opponent and difficulty (1-5)."""
    rows: list[dict] = []
    ordered = sorted(
        (f for f in fixtures_list if f.get("event") is not None),
        key=lambda f: (f["event"], f.get("kickoff_time") or ""),
    )
    for fixture in ordered:
        event = fixture["event"]
        if event < from_event:
            continue
        if fixture.get("team_h") == team_id:
            opponent, difficulty, home = fixture["team_a"], fixture["team_h_difficulty"], True
        elif fixture.get("team_a") == team_id:
            opponent, difficulty, home = fixture["team_h"], fixture["team_a_difficulty"], False
        else:
            continue
        rows.append(
            {
                "event": event,
                "opponent": teams.get(opponent, {}).get("short_name"),
                "opponent_name": teams.get(opponent, {}).get("name"),
                "home": home,
                "difficulty": difficulty,
            }
        )
        if len(rows) >= horizon:
            break
    return rows


def average_difficulty(rows: list[dict]) -> float | None:
    if not rows:
        return None
    return round(sum(r["difficulty"] for r in rows) / len(rows), 2)


def upcoming_by_team(
    fixtures_list: Iterable[dict],
    teams: dict[int, dict],
    from_event: int,
    horizon: int = 6,
) -> dict[int, list[dict]]:
    return {
        team_id: team_fixture_difficulty(fixtures_list, teams, team_id, from_event, horizon)
        for team_id in teams
    }


def filter_players(
    views: list[dict],
    *,
    position: str | None = None,
    team: str | None = None,
    max_price: float | None = None,
    min_price: float | None = None,
    max_ownership: float | None = None,
    min_minutes: int | None = None,
    available_only: bool = True,
) -> list[dict]:
    result = []
    for p in views:
        if available_only and p["status"] not in ("a", "d"):
            continue
        if position and p["position"] != position.upper():
            continue
        if team and (p["team"] != team and p["team_short"] != team):
            continue
        if max_price is not None and p["price"] > max_price:
            continue
        if min_price is not None and p["price"] < min_price:
            continue
        if max_ownership is not None and (p["selected_by_percent"] or 0) > max_ownership:
            continue
        if min_minutes is not None and (p["minutes"] or 0) < min_minutes:
            continue
        result.append(p)
    return result


def sort_players(views: list[dict], key: str = "total_points", desc: bool = True) -> list[dict]:
    def sort_key(player: dict) -> tuple:
        value = player.get(key)
        # None sorts last regardless of direction
        return (value is None, value if value is not None else 0)

    return sorted(views, key=sort_key, reverse=desc)


__all__ = [
    "BASE",
    "POSITION_NAMES",
    "AuthError",
    "FetchError",
    "bootstrap",
    "fixtures",
    "element_summary",
    "entry",
    "entry_picks",
    "entry_history",
    "my_team",
    "my_team_view",
    "me",
    "league_standings",
    "teams_by_id",
    "elements",
    "elements_by_id",
    "current_gameweek",
    "next_gameweek",
    "gameweek",
    "next_unfinished_gameweek_id",
    "player_view",
    "team_fixture_difficulty",
    "average_difficulty",
    "upcoming_by_team",
    "filter_players",
    "sort_players",
]
