"""Squad, lineup and transfer reasoning.

The scoring model is deliberately simple and inspectable so you can argue with
it. It leans on the FPL API's own expected-points fields and our own fixture
difficulty (:mod:`fpl_assistant.strength`), with form and underlying numbers
(xG/xA per 90) as tie-breakers:

    score(p) = expected_points(p) * fixture_factor(team) + form_bonus(p)

* ``expected_points`` prefers ``ep_next`` (FPL's own next-gameweek projection),
  falls back to ``ep_this`` then points-per-game.
* ``fixture_factor`` nudges a player up when their next fixtures are easy
  (our difficulty below 3 on the 1-5 scale) and down when they are hard. The
  difficulty is our own - results, form and xG - not FPL's laggy FDR.
* ``form_bonus`` is a small additive term from recent form.

Every function here takes plain dicts (the flattened player view from
:mod:`fpl_assistant.fpl`) so the maths stays unit-testable without the network.
"""

from __future__ import annotations

from collections.abc import Callable

from . import auth, strength
from .fpl import (
    AuthError,
    FetchError,
    bootstrap,
    current_gameweek,
    elements,
    entry,
    entry_history,
    entry_picks,
    fixtures,
    my_team,
    my_team_view,
    next_gameweek,
    next_unfinished_gameweek_id,
    player_view,
    teams_by_id,
    upcoming_by_team,
)

# Valid outfield shapes: 1 GK plus d DEF, m MID, f FWD summing to 10.
FORMATIONS: list[tuple[int, int, int]] = [
    (d, m, f) for d in range(3, 6) for m in range(2, 6) for f in range(1, 4) if d + m + f == 10
]

# Free-transfer cap. 2025/26 onward the cap is 5 (it was 2 before).
FT_CAP = 5


def base_expected_points(player: dict) -> float:
    for key in ("ep_next", "ep_this", "points_per_game"):
        value = player.get(key)
        if value:
            return float(value)
    return 0.0


def fixture_factor(avg_fdr: float | None) -> float:
    if not avg_fdr:
        return 1.0
    return 1.0 + (3.0 - avg_fdr) * 0.08


def form_bonus(player: dict) -> float:
    form = player.get("form") or 0.0
    return float(form) * 0.3


def score_player(player: dict, avg_fdr: float | None = None) -> float:
    return round(base_expected_points(player) * fixture_factor(avg_fdr) + form_bonus(player), 3)


def make_scorer(avg_fdr_by_team: dict[int, float | None]) -> Callable[[dict], float]:
    def scorer(player: dict) -> float:
        return score_player(player, avg_fdr_by_team.get(player.get("team_id")))

    return scorer


# --------------------------------------------------------------------------- #
# Lineup optimisation
# --------------------------------------------------------------------------- #
def optimize_lineup(squad: list[dict], scorer: Callable[[dict], float]) -> dict:
    """Return the highest-scoring valid XI, bench order, captain and vice."""
    gks = sorted([p for p in squad if p["element_type"] == 1], key=scorer, reverse=True)
    defs = sorted([p for p in squad if p["element_type"] == 2], key=scorer, reverse=True)
    mids = sorted([p for p in squad if p["element_type"] == 3], key=scorer, reverse=True)
    fwds = sorted([p for p in squad if p["element_type"] == 4], key=scorer, reverse=True)

    if not gks:
        return {"error": "Squad has no goalkeeper."}

    best: tuple[float, list[dict]] | None = None
    for d, m, f in FORMATIONS:
        if len(defs) < d or len(mids) < m or len(fwds) < f:
            continue
        starters = [gks[0], *defs[:d], *mids[:m], *fwds[:f]]
        total = sum(scorer(p) for p in starters)
        if best is None or total > best[0]:
            best = (total, starters)

    if best is None:
        return {"error": "Squad cannot field a valid XI (need 1 GK, 3-5 DEF, 2-5 MID, 1-3 FWD)."}

    total, starters = best
    starter_ids = {p["id"] for p in starters}
    bench_outfield = sorted(
        [p for p in squad if p["id"] not in starter_ids and p["element_type"] != 1],
        key=scorer,
        reverse=True,
    )
    bench_gk = gks[1] if len(gks) > 1 else None
    bench = [*bench_outfield, *([bench_gk] if bench_gk else [])]

    ranked = sorted(starters, key=scorer, reverse=True)
    captain = ranked[0]
    vice = ranked[1] if len(ranked) > 1 else ranked[0]

    def counts(players: list[dict]) -> dict:
        return {
            "DEF": sum(1 for p in players if p["element_type"] == 2),
            "MID": sum(1 for p in players if p["element_type"] == 3),
            "FWD": sum(1 for p in players if p["element_type"] == 4),
        }

    starter_counts = counts(starters)
    return {
        "projected_points": round(total, 2),
        "formation": f"{starter_counts['DEF']}-{starter_counts['MID']}-{starter_counts['FWD']}",
        "starters": [_lineup_row(p, scorer, _tag(p, captain, vice)) for p in starters],
        "bench": [_lineup_row(p, scorer, "GK" if p["element_type"] == 1 else "") for p in bench],
        "captain": captain["name"],
        "vice_captain": vice["name"],
    }


def _tag(player: dict, captain: dict, vice: dict) -> str:
    if player["id"] == captain["id"]:
        return "C"
    if player["id"] == vice["id"]:
        return "V"
    return ""


def _lineup_row(player: dict, scorer: Callable[[dict], float], tag: str) -> dict:
    return {
        "id": player["id"],
        "name": player["name"],
        "team": player["team_short"],
        "position": player["position"],
        "price": player["price"],
        "score": round(scorer(player), 2),
        "tag": tag,
    }


# --------------------------------------------------------------------------- #
# Context: all players + fixtures + difficulty
# --------------------------------------------------------------------------- #
async def load_context(horizon: int = 5, *, use_second_source: bool = True) -> dict:
    """Fetch everything needed for analysis once: players, fixtures, difficulty.

    Difficulty is our own model (results + form + xG), not FPL's slow 1-5 rating;
    the second source is used for xG but degrades silently if it is unavailable.
    """
    boot = await bootstrap()
    fixtures_list = await fixtures()
    teams = teams_by_id(boot)

    cur = current_gameweek(boot)
    nxt = next_gameweek(boot)
    from_event = (nxt or cur or {"id": 1})["id"]

    views = [player_view(e, teams) for e in elements(boot)]

    records = strength.team_records(fixtures_list)
    strength.standings(records)
    xg: dict[int, dict] = {}
    if use_second_source:
        try:
            from . import footballdata

            xg = strength.xg_by_team_id(await footballdata.team_table(), teams)
        except Exception:  # noqa: BLE001 - the second source is best-effort
            xg = {}
    ratings = strength.team_ratings(records, xg)

    fdr_by_team = {
        tid: strength.fixture_rows(fixtures_list, teams, tid, from_event, records, ratings, horizon)
        for tid in teams
    }
    avg_by_team = {tid: strength.average_difficulty(rows) for tid, rows in fdr_by_team.items()}

    return {
        "bootstrap": boot,
        "fixtures": fixtures_list,
        "teams": teams,
        "views": views,
        "fdr_by_team": fdr_by_team,
        "avg_fdr_by_team": avg_by_team,
        "fpl_fdr_by_team": upcoming_by_team(fixtures_list, teams, from_event, horizon),
        "records": records,
        "ratings": ratings,
        "xg": xg,
        "from_event": from_event,
        "current_gameweek": cur,
        "next_gameweek": nxt,
    }


def squad_gameweek(boot: dict) -> int:
    """The gameweek whose picks represent your current squad."""
    cur = current_gameweek(boot)
    if cur:
        return cur["id"]
    finished = [e["id"] for e in boot.get("events", []) if e.get("finished")]
    return max(finished) if finished else 1


async def fetch_my_team(entry_id: int, *, boot: dict | None = None) -> dict:
    """Fetch your live, authenticated team (pre-deadline).

    Returns the same shape as :func:`fetch_squad`, plus the real ``free_transfers``,
    ``transfers_made`` and ``chips``, with ``source="my-team"``. Only callers that
    hold a credential should use this; it raises
    :class:`~fpl_assistant.http.AuthError` when the token is missing or rejected
    and :class:`~fpl_assistant.http.FetchError` when the upstream is unreachable.
    """
    boot = boot or await bootstrap()
    data = await my_team(entry_id)
    view = my_team_view(data, boot)
    gw_id = next_unfinished_gameweek_id(boot) or squad_gameweek(boot)
    return {
        "gameweek": gw_id,
        "source": "my-team",
        "picks": data,
        "squad": view["squad"],
        "entry_history": {"bank": view["bank_tenths"], "value": view["value_tenths"]},
        "free_transfers": view["free_transfers"],
        "transfers_made": view["transfers_made"],
        "chips": view["chips"],
    }


async def fetch_squad(entry_id: int, gameweek: int | None = None) -> dict:
    """Your current squad.

    If you are signed in (``fpl login``) and no explicit ``gameweek`` was asked
    for, we read your *live* team, so a deadline-day transfer is visible
    immediately. Any failure there degrades to the public picks for the active
    gameweek.
    """
    boot = await bootstrap()
    if gameweek is None and auth.configured():
        try:
            return await fetch_my_team(entry_id, boot=boot)
        except (AuthError, FetchError):
            pass  # no credential, or FPL said no - fall back to the public picks

    gw_id = gameweek or squad_gameweek(boot)
    picks = await entry_picks(entry_id, gw_id)
    teams = teams_by_id(boot)
    by_id = {e["id"]: e for e in elements(boot)}
    squad = []
    for pick in picks.get("picks", []):
        element = by_id.get(pick["element"])
        if not element:
            continue
        view = player_view(element, teams)
        view["multiplier"] = pick.get("multiplier")
        view["is_captain"] = pick.get("is_captain")
        view["is_vice_captain"] = pick.get("is_vice_captain")
        view["squad_position"] = pick.get("position")
        squad.append(view)
    return {
        "gameweek": gw_id,
        "source": "picks",
        "picks": picks,
        "squad": squad,
        "entry_history": picks.get("entry_history", {}),
        "free_transfers": None,
        "chips": None,
    }


# --------------------------------------------------------------------------- #
# Free transfers (an estimate - the API does not expose it directly)
# --------------------------------------------------------------------------- #
def estimate_free_transfers(history: dict, cap: int = FT_CAP) -> int:
    """Estimate banked free transfers from gameweek history.

    Model: you receive one new free transfer each gameweek, banked up to ``cap``,
    and each transfer actually made spends one. Wildcard / free-hit weeks make
    unlimited transfers, so this is a best-effort estimate - always treat it as
    such and cross-check the game.
    """
    current = history.get("current", [])
    ft = 1
    for week in current:
        ft = min(cap, ft + 1)
        used = week.get("event_transfers") or 0
        ft = max(0, ft - used)
    return ft


# --------------------------------------------------------------------------- #
# Squad analysis
# --------------------------------------------------------------------------- #
async def analyze_squad(
    entry_id: int,
    horizon: int = 5,
    *,
    context: dict | None = None,
    squad_data: dict | None = None,
    history: dict | None = None,
    entry_info: dict | None = None,
) -> dict:
    """The headline squad review.

    The fetches are shared: pass ``context`` / ``squad_data`` / ``history`` /
    ``entry_info`` you already hold (e.g. the gameweek digest) so the XI and the
    transfer ideas are computed from the *same* squad, rather than fetching it
    twice and risking a different result between calls.
    """
    if context is None:
        context = await load_context(horizon)
    if squad_data is None:
        squad_data = await fetch_squad(entry_id)
    if history is None:
        history = await entry_history(entry_id)
    if entry_info is None:
        entry_info = await entry(entry_id)

    avg = context["avg_fdr_by_team"]
    scorer = make_scorer(avg)
    squad = squad_data["squad"]
    source = squad_data.get("source")

    lineup = optimize_lineup(squad, scorer)
    hist = squad_data["entry_history"]

    live_bank = round((hist.get("bank") or 0) / 10.0, 1)
    if source == "my-team":
        bank, bank_source = live_bank, "live"
    elif live_bank:
        bank, bank_source = live_bank, "api"
    else:
        bank, bank_source = 0.0, "unknown"
    value = round((hist.get("value") or 0) / 10.0, 1)

    ft_estimate = estimate_free_transfers(history)
    live_ft = squad_data.get("free_transfers")
    if live_ft is not None:
        free_transfers, ft_source = int(live_ft), "live"
    else:
        free_transfers, ft_source = ft_estimate, "estimate"

    flagged = [
        {
            "name": p["name"],
            "team": p["team_short"],
            "status": p["status"],
            "news": p["news"],
            "chance_of_playing": p["chance_of_playing"],
        }
        for p in squad
        if p["flagged"]
    ]
    price_risers = sorted(
        [p for p in squad if (p.get("cost_change_event") or 0) != 0],
        key=lambda p: p.get("cost_change_event") or 0,
        reverse=True,
    )[:5]

    best_xi_value = lineup.get("projected_points")
    return {
        "manager": _manager_line(entry_info, history),
        "gameweek": squad_data["gameweek"],
        "squad_source": source,
        "bank": bank,
        "bank_source": bank_source,
        "squad_value": value,
        "free_transfers": free_transfers,
        "free_transfers_source": ft_source,
        "free_transfers_estimate": ft_estimate,
        "chips": squad_data.get("chips"),
        "formation": lineup.get("formation"),
        "projected_points": best_xi_value,
        "captain": lineup.get("captain"),
        "vice_captain": lineup.get("vice_captain"),
        "starters": lineup.get("starters", []),
        "bench": lineup.get("bench", []),
        "flagged_players": flagged,
        "price_changes": [
            {"name": p["name"], "change": round((p.get("cost_change_event") or 0) / 10.0, 1)}
            for p in price_risers
        ],
        "notes": _squad_notes(squad, flagged, avg),
    }


def _manager_line(entry_info: dict, history: dict) -> dict:
    overall = None
    if history.get("current"):
        overall = history["current"][-1].get("overall_rank")
    manager = (
        f"{entry_info.get('player_first_name', '')} {entry_info.get('player_last_name', '')}"
    ).strip()
    return {
        "entry_id": entry_info.get("id"),
        "team_name": entry_info.get("name"),
        "manager": manager,
        "overall_rank": overall or entry_info.get("summary_overall_rank"),
        "total_points": entry_info.get("summary_overall_points"),
    }


def _squad_notes(
    squad: list[dict], flagged: list[dict], avg_fdr: dict[int, float | None]
) -> list[str]:
    notes: list[str] = []
    if flagged:
        notes.append(f"{len(flagged)} flagged player(s): " + ", ".join(p["name"] for p in flagged))
    tricky = [p for p in squad if (avg_fdr.get(p.get("team_id")) or 0) >= 3.4]
    if tricky:
        names = ", ".join(f"{p['name']} ({p['team_short']})" for p in tricky[:6])
        notes.append("Hard run of fixtures: " + names)
    cheap_enablers = [p for p in squad if p["price"] <= 4.5 and p["minutes"] and p["minutes"] > 450]
    if cheap_enablers:
        notes.append("Cheap minutes: " + ", ".join(p["name"] for p in cheap_enablers[:6]))
    return notes


# --------------------------------------------------------------------------- #
# Transfer suggestions
# --------------------------------------------------------------------------- #
def suggest_transfers(
    squad: list[dict],
    all_players: list[dict],
    avg_fdr_by_team: dict[int, float | None],
    *,
    bank: float = 0.0,
    limit: int = 8,
    min_minutes: int = 270,
    hitting_threshold: float = 2.0,
) -> dict:
    """Rank one-for-one transfers by projected score gain within budget.

    ``squad`` and ``all_players`` are flattened player views. This is a pure
    function so it can be tested without the network.
    """
    scorer = make_scorer(avg_fdr_by_team)
    owned = {p["id"] for p in squad}

    candidates = [
        p
        for p in all_players
        if p["id"] not in owned
        and p["status"] in ("a", "d")
        and (p.get("chance_of_playing") is None or p["chance_of_playing"] > 0)
        and (p.get("minutes") or 0) >= min_minutes
    ]

    suggestions: list[dict] = []
    for out in squad:
        budget = round(out["price"] + bank, 1)
        out_score = scorer(out)
        pool = [
            c
            for c in candidates
            if c["element_type"] == out["element_type"] and c["price"] <= budget
        ]
        if not pool:
            continue
        best_in = max(pool, key=scorer)
        gain = scorer(best_in) - out_score
        suggestions.append(
            {
                "out": _swap_row(out, out_score),
                "in": _swap_row(best_in, scorer(best_in)),
                "price_delta": round(best_in["price"] - out["price"], 1),
                "budget_after": round(budget - best_in["price"], 1),
                "gain": round(gain, 2),
                "worth_a_hit": gain >= hitting_threshold,
                "reason": _swap_reason(out, best_in, avg_fdr_by_team),
            }
        )

    suggestions.sort(key=lambda s: s["gain"], reverse=True)
    top = suggestions[:limit]

    upgrades = sorted(candidates, key=scorer, reverse=True)[:limit]
    return {
        "bank": bank,
        "top_transfers": top,
        "best_upgrades_anywhere": [_swap_row(p, scorer(p)) for p in upgrades],
        "method": (
            "Score = FPL expected points x fixture factor + form. One-for-one swaps "
            "only, within bank. 'worth_a_hit' means the gain clears a -4 hit "
            "(gain >= 2.0, i.e. the points you would recoup over two gameweeks)."
        ),
    }


def _swap_row(player: dict, score: float) -> dict:
    return {
        "id": player["id"],
        "name": player["name"],
        "team": player["team_short"],
        "position": player["position"],
        "price": player["price"],
        "score": round(score, 2),
        "form": player.get("form"),
        "xgi90": player.get("xgi90"),
        "selected_by_percent": player.get("selected_by_percent"),
    }


def _swap_reason(out: dict, into: dict, avg_fdr: dict[int, float | None]) -> str:
    bits = []
    out_fdr = avg_fdr.get(out.get("team_id"))
    in_fdr = avg_fdr.get(into.get("team_id"))
    if out_fdr and in_fdr and in_fdr < out_fdr - 0.2:
        bits.append(
            f"easier fixtures ({into['team_short']} {in_fdr} vs {out['team_short']} {out_fdr})"
        )
    if (into.get("form") or 0) > (out.get("form") or 0) + 1:
        bits.append(f"better form ({into.get('form')} vs {out.get('form')})")
    if (into.get("xgi90") or 0) > (out.get("xgi90") or 0) + 0.1:
        bits.append(f"higher xGI/90 ({into.get('xgi90')} vs {out.get('xgi90')})")
    if not bits:
        bits.append("better expected points")
    return "; ".join(bits)


__all__ = [
    "FORMATIONS",
    "FT_CAP",
    "base_expected_points",
    "fixture_factor",
    "score_player",
    "make_scorer",
    "optimize_lineup",
    "load_context",
    "fetch_squad",
    "fetch_my_team",
    "squad_gameweek",
    "estimate_free_transfers",
    "analyze_squad",
    "suggest_transfers",
]
