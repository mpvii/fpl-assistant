from __future__ import annotations

from fpl_assistant import strength
from fpl_assistant.strength import _five


def fx(event, home, away, hs, as_, *, finished=True, hd=3, ad=3):
    return {
        "event": event,
        "team_h": home,
        "team_a": away,
        "team_h_score": hs,
        "team_a_score": as_,
        "team_h_difficulty": hd,
        "team_a_difficulty": ad,
        "finished": finished,
        "kickoff_time": f"2026-08-{event:02d}T14:00:00Z",
    }


# --------------------------------------------------------------------------- #
# Records & standings
# --------------------------------------------------------------------------- #
def test_team_records_points_goals_and_form():
    fixtures = [fx(1, 1, 2, 3, 0), fx(2, 1, 2, 1, 0)]
    records = strength.team_records(fixtures)

    strong = records[1]
    assert strong["played"] == 2
    assert strong["won"] == 2
    assert strong["points"] == 6
    assert strong["goals_for"] == 4
    assert strong["goals_against"] == 0
    assert strong["form"] == "WW"
    assert strong["ppg"] == 3.0
    assert strong["form_ppg"] == 3.0

    weak = records[2]
    assert weak["points"] == 0
    assert weak["lost"] == 2
    assert weak["form"] == "LL"
    assert weak["form_ppg"] == 0.0


def test_team_records_ignores_unfinished_fixtures():
    fixtures = [fx(1, 1, 2, 1, 0), fx(2, 1, 2, None, None, finished=False)]
    records = strength.team_records(fixtures)
    assert records[1]["played"] == 1
    assert records[1]["points"] == 3


def test_standings_rank_and_annotate_position():
    fixtures = [fx(1, 1, 2, 3, 0), fx(2, 1, 2, 1, 0), fx(3, 3, 1, 0, 0)]
    records = strength.team_records(fixtures)
    rows = strength.standings(records)

    assert rows[0]["team_id"] == 1
    assert records[1]["position"] == 1
    assert records[2]["position"] == 3  # 0 pts, worse goal difference than team 3
    assert records[3]["position"] == 2


# --------------------------------------------------------------------------- #
# Ratings
# --------------------------------------------------------------------------- #
def test_ratings_order_by_strength():
    records = {
        1: {"ppg": 2.6, "form_ppg": 3.0, "gf_pg": 2.5, "ga_pg": 0.5},
        2: {"ppg": 0.4, "form_ppg": 0.0, "gf_pg": 0.5, "ga_pg": 2.5},
        3: {"ppg": 1.5, "form_ppg": 1.5, "gf_pg": 1.5, "ga_pg": 1.5},
        4: {"ppg": 1.0, "form_ppg": 1.0, "gf_pg": 1.0, "ga_pg": 2.0},
    }
    ratings = strength.team_ratings(records)

    assert ratings[1]["strength"] > ratings[3]["strength"] > ratings[2]["strength"]
    assert ratings[1]["attack"] == 1.0
    assert ratings[1]["defence"] == 1.0
    assert ratings[2]["defence"] == 0.0


def test_ratings_use_xg_when_present():
    records = {
        1: {"ppg": 1.5, "form_ppg": 1.5, "gf_pg": 1.0, "ga_pg": 1.0},
        2: {"ppg": 1.5, "form_ppg": 1.5, "gf_pg": 1.0, "ga_pg": 1.0},
    }
    base = strength.team_ratings(records)
    xg = {
        1: {"xg_for_90": 2.5, "xg_against_90": 1.0},
        2: {"xg_for_90": 0.5, "xg_against_90": 1.0},
    }
    with_xg = strength.team_ratings(records, xg)

    assert base[1]["attack"] == 0.5  # identical goals -> flat -> neutral
    assert with_xg[1]["attack"] > with_xg[2]["attack"]
    assert with_xg[1]["attack"] > base[1]["attack"]


def test_xg_by_team_id_aligns_names():
    fd_table = [{"team": "Tottenham", "xg_for_90": 1.8, "xg_against_90": 1.2}]
    teams = {9: {"name": "Spurs", "short_name": "TOT"}}
    out = strength.xg_by_team_id(fd_table, teams)
    assert out[9]["xg_for_90"] == 1.8
    assert out[9]["xg_against_90"] == 1.2


# --------------------------------------------------------------------------- #
# Fixture difficulty
# --------------------------------------------------------------------------- #
def test_home_advantage_raises_opponent_difficulty():
    records = strength.team_records([fx(1, 1, 2, 3, 0), fx(2, 1, 2, 1, 0)])
    strength.standings(records)
    ratings = strength.team_ratings(records)
    teams = {1: {"name": "One", "short_name": "ONE"}, 2: {"name": "Two", "short_name": "TWO"}}

    fixtures = [
        fx(5, 1, 2, 0, 0, finished=False, hd=2, ad=4),  # team 1 home, opponent away
        fx(6, 2, 1, 0, 0, finished=False, hd=5, ad=1),  # team 1 away, opponent home
    ]
    rows = strength.fixture_rows(fixtures, teams, 1, 5, records, ratings, horizon=2)

    assert rows[0]["home"] is True
    assert rows[1]["home"] is False
    assert rows[0]["opponent"] == "TWO"
    # The same opponent is a harder fixture when they are at home.
    assert rows[0]["difficulty"] < rows[1]["difficulty"]
    # FPL's number is carried through, from team 1's perspective.
    assert rows[0]["fpl_difficulty"] == 2
    assert rows[1]["fpl_difficulty"] == 1


def test_fixture_rows_respect_horizon_and_from_event():
    records = strength.team_records([fx(1, 1, 2, 1, 1)])
    strength.standings(records)
    ratings = strength.team_ratings(records)
    teams = {1: {"name": "One", "short_name": "ONE"}, 2: {"name": "Two", "short_name": "TWO"}}
    fixtures = [fx(e, 1, 2, 0, 0, finished=False) for e in range(5, 10)]

    rows = strength.fixture_rows(fixtures, teams, 1, 6, records, ratings, horizon=2)
    assert [r["event"] for r in rows] == [6, 7]


def test_five_maps_and_clamps():
    assert _five(0.0) == 1.0
    assert _five(1.0) == 5.0
    assert _five(0.5) == 3.0
    assert _five(1.5) == 5.0
    assert _five(-1.0) == 1.0


def test_average_difficulty_skips_missing():
    rows = [{"difficulty": 2.0}, {"difficulty": 4.0}, {"difficulty": None}]
    assert strength.average_difficulty(rows) == 3.0
    assert strength.average_difficulty([]) is None
    assert strength.average_difficulty([{"other": 1}]) is None
