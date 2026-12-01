from __future__ import annotations

from fpl_assistant.footballdata import season_code, team_key, team_stats

MATCHES = [
    {
        "home": "Arsenal",
        "away": "Chelsea",
        "home_goals": 2,
        "away_goals": 1,
        "result": "H",
        "home_xg": 1.8,
        "away_xg": 0.9,
        "home_sot": 6,
        "away_sot": 3,
        "home_shots": 12,
        "away_shots": 8,
    },
    {
        "home": "Chelsea",
        "away": "Spurs",
        "home_goals": 0,
        "away_goals": 0,
        "result": "D",
        "home_xg": 1.0,
        "away_xg": 1.1,
        "home_sot": 4,
        "away_sot": 4,
        "home_shots": 9,
        "away_shots": 10,
    },
]


def test_season_code():
    assert season_code(2026) == "2627"
    assert season_code(2025) == "2526"


def test_team_key_aliases():
    assert team_key("Tottenham") == team_key("Spurs")
    assert team_key("Nott'm Forest") == team_key("Nottm Forest")


def test_team_stats_aggregates_points_and_form():
    table = team_stats(MATCHES)
    by_team = {t["team"]: t for t in table}

    arsenal = by_team["Arsenal"]
    assert arsenal["played"] == 1
    assert arsenal["points"] == 3
    assert arsenal["goal_diff"] == 1
    assert arsenal["xg_for"] == 1.8
    assert arsenal["form"] == "W"

    chelsea = by_team["Chelsea"]
    assert chelsea["played"] == 2
    assert chelsea["won"] == 0
    assert chelsea["drawn"] == 1
    assert chelsea["lost"] == 1
    assert chelsea["points"] == 1
    assert chelsea["form"] == "LD"
    assert chelsea["xg_for"] == 1.9  # 0.9 + 1.0
    assert chelsea["sot_against"] == 10  # 6 at Arsenal + 4 vs Spurs
    assert chelsea["goals_against"] == 2
