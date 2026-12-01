from __future__ import annotations

from fpl_assistant.fpl import (
    average_difficulty,
    filter_players,
    player_view,
    sort_players,
    team_fixture_difficulty,
)

TEAMS = {
    1: {"id": 1, "name": "Arsenal", "short_name": "ARS"},
    2: {"id": 2, "name": "Chelsea", "short_name": "CHE"},
    3: {"id": 3, "name": "Everton", "short_name": "EVE"},
}

ELEMENT = {
    "id": 42,
    "first_name": "Bukayo",
    "second_name": "Saka",
    "web_name": "Saka",
    "team": 1,
    "element_type": 3,
    "now_cost": 99,
    "status": "a",
    "news": "",
    "chance_of_playing_next_round": None,
    "form": "6.5",
    "points_per_game": "7.1",
    "total_points": 88,
    "minutes": 900,
    "expected_goals": "4.2",
    "expected_assists": "3.1",
    "expected_goal_involvements_per_90": "0.73",
    "selected_by_percent": "35.2",
    "ict_index": "120.5",
    "ep_next": "6.8",
}


def test_player_view_flattens_and_converts():
    view = player_view(ELEMENT, TEAMS)
    assert view["name"] == "Saka"
    assert view["team"] == "Arsenal"
    assert view["team_id"] == 1
    assert view["team_short"] == "ARS"
    assert view["position"] == "MID"
    assert view["price"] == 9.9
    assert view["form"] == 6.5
    assert view["xgi90"] == 0.73
    assert view["flagged"] is False


def test_filter_and_sort_players():
    def view(pid: int, cost: int, pos: int, points: int, status: str = "a") -> dict:
        return player_view(
            {
                **ELEMENT,
                "id": pid,
                "now_cost": cost,
                "element_type": pos,
                "total_points": points,
                "status": status,
            },
            TEAMS,
        )

    players = [
        view(1, 45, 1, 20),  # GKP, 4.5
        view(2, 120, 3, 90),  # MID, 12.0
        view(3, 60, 3, 5, "i"),  # MID, 6.0, injured
    ]

    mids = filter_players(players, position="MID", available_only=False)
    assert [p["id"] for p in mids] == [2, 3]

    affordable = filter_players(players, position="MID", max_price=7.0, available_only=False)
    assert [p["id"] for p in affordable] == [3]

    available = filter_players(players, available_only=True)
    assert [p["id"] for p in available] == [1, 2]

    ranked = sort_players(players, "total_points")
    assert [p["id"] for p in ranked] == [2, 1, 3]


def test_team_fixture_difficulty_filters_and_orders():
    fixtures = [
        {"event": 4, "team_h": 1, "team_a": 2, "team_h_difficulty": 2, "team_a_difficulty": 4},
        {"event": 6, "team_h": 3, "team_a": 1, "team_h_difficulty": 3, "team_a_difficulty": 5},
        {"event": 5, "team_h": 1, "team_a": 3, "team_h_difficulty": 1, "team_a_difficulty": 3},
    ]
    rows = team_fixture_difficulty(fixtures, TEAMS, 1, from_event=5, horizon=6)
    assert [r["event"] for r in rows] == [5, 6]
    assert rows[0]["opponent"] == "EVE"
    assert rows[0]["home"] is True
    assert rows[1]["opponent"] == "EVE"
    assert rows[1]["home"] is False
    assert rows[1]["difficulty"] == 5
    assert average_difficulty(rows) == 3.0
