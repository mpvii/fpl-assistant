"""FPL Draft - a separate game with its own, public API.

Draft leagues run on ``draft.premierleague.com`` and, unlike the main game, the
league endpoints are **public and unauthenticated**: the league, who owns whom,
every waiver/free-agent move and every trade are readable without a login. So
this module needs no credential and (unlike :mod:`fpl_assistant.fpl`) has no
``my-team`` read.

What is different about Draft:

* **No prices and no captain.** A squad is a fixed 15 - 2 GKP, 5 DEF, 5 MID,
  3 FWD - and a starting XI is 11 with autosubs.
* **Ownership is unique.** Each player is held by exactly one manager, and
  everyone unowned is a free agent (the waiver pool).
* **Trades are position-preserving.** A MID can only leave a squad if a MID
  arrives; the position counts on each side must match, because every squad sits
  exactly on the 2/5/5/3 limit. (Confirmed against real trades in the wild.)

Element ids are the **same** as the main FPL API, so a draft player id can be
looked up directly in :mod:`fpl_assistant.fpl` and scored by the existing
:mod:`fpl_assistant.analyze` model - no second valuation pipeline.

Endpoints used (all public):

* ``game``                               - current/next event, waiver/trade state
* ``bootstrap-static``                   - the draft player pool, teams, events
* ``league/{id}/details``                - league meta, entries (incl. waiver order), standings
* ``league/{id}/element-status``         - ownership: one row per player, ``owner`` = entry id
* ``draft/{id}/choices``                 - the draft board (who picked whom)
* ``draft/league/{id}/transactions``     - every waiver (``w``) and free-agent (``f``) move
* ``draft/league/{id}/trades``           - trade offers and their state
* ``entry/{id}/public``                  - a manager's public card (incl. their leagues)
* ``entry/{id}/event/{gw}``              - one manager's XI + bench for a played gameweek
"""

from __future__ import annotations

from .fpl import player_view
from .http import FetchError, HttpClient

BASE = "https://draft.premierleague.com/api"

# TTLs (seconds). Ownership and transactions move during the week; the season-long
# bootstrap and the draft board do not.
TTL_GAME = 120
TTL_LEAGUE = 300
TTL_OWNERSHIP = 300
TTL_BOOTSTRAP = 3600

POSITION_BY_TYPE = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}
# A draft squad is fixed at these counts; keep it in one place.
SQUAD_NEEDS = {1: 2, 2: 5, 3: 5, 4: 3}
SQUAD_SIZE = sum(SQUAD_NEEDS.values())

_client: HttpClient | None = None


def client() -> HttpClient:
    global _client
    if _client is None:
        _client = HttpClient()
    return _client


# --------------------------------------------------------------------------- #
# Raw endpoints
# --------------------------------------------------------------------------- #
async def game(*, force: bool = False) -> dict:
    return await client().get_json(f"{BASE}/game", ttl=TTL_GAME, force=force)


async def draft_bootstrap(*, force: bool = False) -> dict:
    return await client().get_json(f"{BASE}/bootstrap-static", ttl=TTL_BOOTSTRAP, force=force)


async def league_details(league_id: int, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/league/{league_id}/details", ttl=TTL_LEAGUE, force=force
    )


async def element_status(league_id: int, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/league/{league_id}/element-status", ttl=TTL_OWNERSHIP, force=force
    )


async def draft_choices(league_id: int, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/draft/{league_id}/choices", ttl=TTL_BOOTSTRAP, force=force
    )


async def transactions(league_id: int, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/draft/league/{league_id}/transactions", ttl=TTL_OWNERSHIP, force=force
    )


async def trades(league_id: int, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/draft/league/{league_id}/trades", ttl=TTL_OWNERSHIP, force=force
    )


async def entry_public(entry_id: int, *, force: bool = False) -> dict:
    return await client().get_json(f"{BASE}/entry/{entry_id}/public", ttl=TTL_LEAGUE, force=force)


async def entry_event(entry_id: int, event: int, *, force: bool = False) -> dict:
    return await client().get_json(
        f"{BASE}/entry/{entry_id}/event/{event}", ttl=TTL_LEAGUE, force=force
    )


async def league_snapshot(league_id: int) -> dict:
    """Everything needed to reason about one league: details, ownership, game state."""
    return {
        "league_id": league_id,
        "details": await league_details(league_id),
        "status": await element_status(league_id),
        "game": await game(),
        "bootstrap": await draft_bootstrap(),
    }


# --------------------------------------------------------------------------- #
# Derived helpers - plain dicts in, plain dicts out (so they are easy to test)
# --------------------------------------------------------------------------- #
def league_meta(details: dict) -> dict:
    return details.get("league") or {}


def league_entries(details: dict) -> list[dict]:
    """The managers: ``entry_id`` (the owner id), ``entry_name``, ``waiver_pick``."""
    return details.get("league_entries") or []


def standings(details: dict) -> list[dict]:
    return details.get("standings") or []


def standings_map(details: dict) -> dict[int, dict]:
    """Standings keyed by ``league_entry`` id (the manager's id within the league)."""
    return {row.get("league_entry"): row for row in standings(details)}


def waiver_order(details: dict) -> list[dict]:
    """Managers in waiver priority order: ``waiver_pick`` 1 is first claim."""
    return sorted(league_entries(details), key=lambda e: e.get("waiver_pick") or 999)


def owner_by_element(status: dict) -> dict[int, int | None]:
    """``element id -> owning entry id`` (``None`` where the player is a free agent)."""
    return {row["element"]: row.get("owner") for row in status.get("element_status", [])}


def status_by_element(status: dict) -> dict[int, str]:
    return {row["element"]: row.get("status") for row in status.get("element_status", [])}


def squad_element_ids(status: dict, entry_id: int) -> list[int]:
    """The element ids owned by ``entry_id`` (their 15-man draft squad)."""
    return [
        row["element"] for row in status.get("element_status", []) if row.get("owner") == entry_id
    ]


def free_agent_ids(status: dict, *, include_locked: bool = False) -> list[int]:
    """Unowned players. ``status`` ``a`` = available; ``l`` = locked (e.g. left the PL)."""
    rows = status.get("element_status", [])
    return [
        row["element"]
        for row in rows
        if row.get("owner") is None and (include_locked or row.get("status") == "a")
    ]


def entry_by_id(details: dict, entry_id: int) -> dict | None:
    for le in league_entries(details):
        if le.get("entry_id") == entry_id:
            return le
    return None


def find_entry(details: dict, team_name: str) -> dict | None:
    """Match a manager by team name (exact, then case-insensitive substring)."""
    needle = (team_name or "").strip().lower()
    if not needle:
        return None
    entries = league_entries(details)
    for le in entries:
        if (le.get("entry_name") or "").lower() == needle:
            return le
    for le in entries:
        if needle in (le.get("entry_name") or "").lower():
            return le
    return None


def resolve_entry_id(
    details: dict, entry_id: int | None = None, team_name: str | None = None
) -> int:
    """The draft entry id for you: by id, else by team name, else a clear error."""
    entries = league_entries(details)
    if entry_id:
        if any(le.get("entry_id") == int(entry_id) for le in entries):
            return int(entry_id)
        raise ValueError(f"No entry {entry_id} in this draft league.")
    if team_name:
        match = find_entry(details, team_name)
        if match:
            return int(match["entry_id"])
        names = ", ".join(sorted(le.get("entry_name") or "?" for le in entries))
        raise ValueError(f"No draft team matching '{team_name}'. Teams: {names}")
    raise ValueError(
        "No draft entry id. Pass entry_id, or set FPL_DRAFT_ENTRY_ID / "
        "FPL_DRAFT_TEAM (or draft_entry_id / draft_team in config.toml)."
    )


def event_timings(bootstrap: dict, event_id: int | None) -> dict | None:
    """Deadline, waiver and trade timings for one draft gameweek."""
    rows = (bootstrap.get("events") or {}).get("data") or []
    for event in rows:
        if event.get("id") == event_id:
            return {
                "id": event.get("id"),
                "name": event.get("name"),
                "deadline_time": event.get("deadline_time"),
                "waivers_time": event.get("waivers_time"),
                "trades_time": event.get("trades_time"),
                "finished": event.get("finished"),
            }
    return None


def game_state(snapshot: dict) -> dict:
    """A tidy view of ``game`` plus the next event's timings."""
    gm = snapshot.get("game") or {}
    nxt = gm.get("next_event")
    return {
        "current_event": gm.get("current_event"),
        "next_event": nxt,
        "waivers_processed": gm.get("waivers_processed"),
        "trades_time_for_approval": gm.get("trades_time_for_approval"),
        "next_event_timings": event_timings(snapshot.get("bootstrap") or {}, nxt),
    }


def player_ids_in_league(status: dict) -> set[int]:
    return {row["element"] for row in status.get("element_status", [])}


def element_views(bootstrap: dict) -> dict[int, dict]:
    """Flatten the DRAFT bootstrap into our player views, keyed by draft element id.

    Use this - not the main FPL bootstrap - for anything draft. The two games'
    element ids diverge for a minority of players (66 of 675 this season), so a
    draft id only names the right player inside the draft bootstrap; joining a
    draft squad onto the main bootstrap silently mislabels the tail of the pool.
    The draft element already carries everything the scorer needs - expected
    points, form, minutes, status/news and xG - so no main-FPL join is required.
    The per-90 xG fields the draft feed omits are derived from the season totals
    so the waiver/trade reasons still have them.
    """
    teams = {t["id"]: t for t in bootstrap.get("teams", [])}
    views: dict[int, dict] = {}
    for element in bootstrap.get("elements", []):
        view = player_view(element, teams)
        minutes = view.get("minutes") or 0
        if minutes:
            for total_key, per90_key in (("xg", "xg90"), ("xa", "xa90"), ("xgi", "xgi90")):
                if view.get(per90_key) is None and view.get(total_key) is not None:
                    view[per90_key] = round(view[total_key] * 90.0 / minutes, 3)
        views[view["id"]] = view
    return views


def trade_activity(trades_payload: dict, entry_id: int) -> dict:
    """Slice the league's trade list into offers involving you.

    ``state`` is a single letter from the API (observed: ``p`` = pending/proposed,
    ``a`` = accepted, ``r`` = rejected); we pass it through unchanged rather than
    pretend to know every value.
    """
    involved = []
    for trade in trades_payload.get("trades", []):
        offered = trade.get("offered_entry")
        received = trade.get("received_entry")
        if entry_id not in (offered, received):
            continue
        items = trade.get("tradeitem_set") or []
        involved.append(
            {
                "id": trade.get("id"),
                "event": trade.get("event"),
                "state": trade.get("state"),
                "direction": "outgoing" if offered == entry_id else "incoming",
                "with_entry": received if offered == entry_id else offered,
                "offer_time": trade.get("offer_time"),
                "response_time": trade.get("response_time"),
                # From your perspective: what you would receive vs give.
                "you_receive": [it.get("element_in") for it in items],
                "you_give": [it.get("element_out") for it in items],
            }
        )
    return {"count": len(involved), "trades": involved}


__all__ = [
    "BASE",
    "FetchError",
    "POSITION_BY_TYPE",
    "SQUAD_NEEDS",
    "SQUAD_SIZE",
    "client",
    "game",
    "draft_bootstrap",
    "league_details",
    "element_status",
    "draft_choices",
    "transactions",
    "trades",
    "entry_public",
    "entry_event",
    "league_snapshot",
    "league_meta",
    "league_entries",
    "standings",
    "standings_map",
    "waiver_order",
    "owner_by_element",
    "status_by_element",
    "squad_element_ids",
    "free_agent_ids",
    "entry_by_id",
    "find_entry",
    "resolve_entry_id",
    "event_timings",
    "game_state",
    "player_ids_in_league",
    "element_views",
    "trade_activity",
]
