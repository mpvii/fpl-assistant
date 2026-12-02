"""Pure-logic tests for the FPL Draft layer (no network)."""

from __future__ import annotations

import pytest

from fpl_assistant import draft
from fpl_assistant.draftstrategy import (
    best_xi,
    trade_proposals,
    waiver_recommendations,
    xi_total,
)
from tests.support import make_player

STATUS = {
    "element_status": [
        {"element": 1, "owner": 100, "status": "o", "in_accepted_trade": False},
        {"element": 2, "owner": 100, "status": "o", "in_accepted_trade": False},
        {"element": 3, "owner": None, "status": "a", "in_accepted_trade": False},
        {"element": 4, "owner": None, "status": "l", "in_accepted_trade": False},
        {"element": 5, "owner": 200, "status": "o", "in_accepted_trade": False},
    ]
}

DETAILS = {
    "league": {
        "id": 999,
        "name": "Test Draft",
        "scoring": "h",
        "trades": "y",
        "transaction_mode": "free-agency",
        "closed": False,
    },
    "league_entries": [
        {
            "entry_id": 100,
            "id": 11,
            "entry_name": "Sample Draft FC",
            "waiver_pick": 4,
            "player_first_name": "Alex",
            "player_last_name": "Morgan",
        },
        {
            "entry_id": 200,
            "id": 12,
            "entry_name": "Rivals FC",
            "waiver_pick": 1,
            "player_first_name": "A",
            "player_last_name": "B",
        },
    ],
    "standings": [
        {"league_entry": 11, "rank": 2, "total": 20},
        {"league_entry": 12, "rank": 1, "total": 25},
    ],
}

BOOT = {
    "events": {
        "current": 12,
        "next": 13,
        "data": [
            {
                "id": 13,
                "name": "Gameweek 13",
                "deadline_time": "2026-12-01T18:30:00Z",
                "waivers_time": "2026-11-30T18:30:00Z",
                "trades_time": "2026-11-29T18:30:00Z",
                "finished": False,
            }
        ],
    }
}

TRADES = {
    "trades": [
        {
            "id": 1,
            "event": 6,
            "state": "p",
            "offered_entry": 100,
            "received_entry": 200,
            "offer_time": "t0",
            "response_time": None,
            "tradeitem_set": [{"element_in": 7, "element_out": 8}],
        },
        {
            "id": 2,
            "event": 7,
            "state": "a",
            "offered_entry": 999,  # not you
            "received_entry": 888,
            "tradeitem_set": [],
        },
    ]
}


# --------------------------------------------------------------------------- #
# draft: derived helpers
# --------------------------------------------------------------------------- #
def test_owner_and_squad_slicing():
    owners = draft.owner_by_element(STATUS)
    assert owners[1] == 100
    assert owners[3] is None
    assert draft.squad_element_ids(STATUS, 100) == [1, 2]


def test_free_agent_ids_excludes_locked_by_default():
    assert draft.free_agent_ids(STATUS) == [3]
    assert draft.free_agent_ids(STATUS, include_locked=True) == [3, 4]


def test_waiver_order_is_priority_one_first():
    assert [e["entry_id"] for e in draft.waiver_order(DETAILS)] == [200, 100]


def test_standings_map_keys_by_league_entry():
    assert draft.standings_map(DETAILS)[11]["rank"] == 2


def test_resolve_entry_id_by_id_team_and_errors():
    assert draft.resolve_entry_id(DETAILS, 100) == 100
    assert draft.resolve_entry_id(DETAILS, team_name="sample draft fc") == 100
    assert draft.resolve_entry_id(DETAILS, team_name="Rivals") == 200
    with pytest.raises(ValueError):
        draft.resolve_entry_id(DETAILS, team_name="Nobody")
    with pytest.raises(ValueError):
        draft.resolve_entry_id(DETAILS)
    with pytest.raises(ValueError):
        draft.resolve_entry_id(DETAILS, 12345)


def test_event_timings_and_game_state():
    assert draft.event_timings(BOOT, 13)["waivers_time"] == "2026-11-30T18:30:00Z"
    assert draft.event_timings(BOOT, 99) is None
    snapshot = {
        "game": {
            "current_event": 12,
            "next_event": 13,
            "waivers_processed": True,
            "trades_time_for_approval": False,
        },
        "bootstrap": BOOT,
    }
    state = draft.game_state(snapshot)
    assert state["next_event"] == 13
    assert state["next_event_timings"]["deadline_time"] == "2026-12-01T18:30:00Z"


def test_trade_activity_filters_to_your_offers():
    activity = draft.trade_activity(TRADES, 100)
    assert activity["count"] == 1
    trade = activity["trades"][0]
    assert trade["direction"] == "outgoing"
    assert trade["with_entry"] == 200
    assert trade["you_receive"] == [7] and trade["you_give"] == [8]


# --------------------------------------------------------------------------- #
# draftstrategy: lineup, waivers, trades
# --------------------------------------------------------------------------- #
def test_best_xi_is_valid_and_captainless(squad):
    scorer = lambda p: p["ep_next"]  # noqa: E731
    result = best_xi(squad, scorer)
    assert len(result["starters"]) == 11
    assert len(result["bench"]) == 4
    assert "captain" not in result
    d, m, f = (int(x) for x in result["formation"].split("-"))
    assert d + m + f == 10 and 3 <= d <= 5 and 2 <= m <= 5 and 1 <= f <= 3


def test_best_xi_rejects_incomplete_squad():
    assert "error" in best_xi([make_player(1, 1, 3.0)], lambda p: p["ep_next"])


def _legal_squad(*, fwd: tuple[float, ...] = (2.0, 1.0, 0.5)) -> list[dict]:
    """A legal 2/5/5/3 squad; tweak the forward line as needed."""
    squad = [
        make_player(1, 1, 5.0),
        make_player(2, 1, 4.0),
        make_player(3, 2, 6.0),
        make_player(4, 2, 5.0),
        make_player(5, 2, 4.0),
        make_player(6, 2, 3.0),
        make_player(7, 2, 2.0),
        make_player(8, 3, 7.0),
        make_player(9, 3, 6.0),
        make_player(10, 3, 5.0),
        make_player(11, 3, 4.0),
        make_player(12, 3, 3.0),
    ]
    for i, score in enumerate(fwd):
        squad.append(make_player(13 + i, 4, score, name=f"FWD{i}"))
    return squad


def test_waiver_recommends_upgrade_and_same_position_drop():
    squad = _legal_squad()
    free = [make_player(99, 4, 9.0, name="FreeStar")]
    scorer = lambda p: p["ep_next"]  # noqa: E731
    result = waiver_recommendations(squad, free, scorer, limit=3)
    assert result["recommendations"], "expected at least one claim"
    top = result["recommendations"][0]
    assert top["add"]["name"] == "FreeStar"
    assert top["drop"]["position"] == "FWD"  # same-position drop
    assert top["xi_gain"] > 0


def test_waiver_ignores_inferior_free_agents():
    squad = _legal_squad(fwd=(8.0, 7.0, 6.0))
    free = [make_player(99, 4, 1.0, name="Dud")]
    scorer = lambda p: p["ep_next"]  # noqa: E731
    result = waiver_recommendations(squad, free, scorer)
    assert result["recommendations"] == []


def _my_squad() -> list[dict]:
    # A legal 2/5/5/3 squad that is weak up front (so we want a spare striker).
    return [
        make_player(1, 1, 5.0),
        make_player(2, 1, 4.0),
        make_player(3, 2, 6.0),
        make_player(4, 2, 5.0),
        make_player(5, 2, 4.0),
        make_player(6, 2, 3.0),
        make_player(7, 2, 2.0),
        make_player(8, 3, 7.0),
        make_player(9, 3, 6.0),
        make_player(10, 3, 5.0),
        make_player(11, 3, 4.0),
        make_player(12, 3, 3.0),
        make_player(13, 4, 3.0, name="Striker3"),
        make_player(14, 4, 2.0, name="Striker2"),
        make_player(15, 4, 1.0, name="Striker1"),
    ]


def _rival_deep_in_attack() -> dict:
    # Strong at the back and in midfield, so their extra strikers ride the bench.
    squad = [
        make_player(101, 1, 6.0),
        make_player(102, 1, 5.0),
        make_player(103, 2, 30.0),
        make_player(104, 2, 30.0),
        make_player(105, 2, 30.0),
        make_player(106, 2, 30.0),
        make_player(107, 2, 30.0),
        make_player(108, 3, 30.0),
        make_player(109, 3, 30.0),
        make_player(110, 3, 30.0),
        make_player(111, 3, 30.0),
        make_player(112, 3, 30.0),
        make_player(113, 4, 15.0, name="SpareStar"),
        make_player(114, 4, 14.0, name="SpareTwo"),
        make_player(115, 4, 13.0, name="SpareThree"),
    ]
    return {"entry_id": 200, "entry_name": "Rivals FC", "manager": "A B", "squad": squad}


def test_trade_finds_spare_striker_and_is_honest_about_them():
    scorer = lambda p: p["ep_next"]  # noqa: E731
    result = trade_proposals(
        _my_squad(), [_rival_deep_in_attack()], scorer, limit=200, per_rival=200
    )
    fwd = [p for p in result["proposals"] if p["position"] == "FWD"]
    assert fwd, "expected a forward trade against a rival deep in attack"
    # The honest ones take a striker who is spare for them (bench) and leave their
    # best XI no worse off - the only trades that are genuinely winnable.
    honest = [p for p in fwd if p["their_xi_gain"] >= 0 and p["they_have_depth"]]
    assert honest, "expected a striker trade that is spare for them"
    best = max(honest, key=lambda p: p["your_xi_gain"])
    assert best["your_xi_gain"] > 0
    assert best["fairness"] in ("win-win", "no worse off for them")


def test_trade_requires_a_real_gain():
    scorer = lambda p: p["ep_next"]  # noqa: E731
    rival = _rival_deep_in_attack()
    # Strip the rival's good strikers: no forward upgrade exists for us.
    rival["squad"] = [p for p in rival["squad"] if p["element_type"] != 4] + [
        make_player(113, 4, 0.5, name="Tiny1"),
        make_player(114, 4, 0.4, name="Tiny2"),
        make_player(115, 4, 0.3, name="Tiny3"),
    ]
    result = trade_proposals(_my_squad(), [rival], scorer, min_gain=0.5, limit=200, per_rival=200)
    assert [p for p in result["proposals"] if p["position"] == "FWD"] == []


def test_xi_total_matches_best_xi(squad):
    scorer = lambda p: p["ep_next"]  # noqa: E731
    assert xi_total(squad, scorer) == best_xi(squad, scorer)["projected_points"]
