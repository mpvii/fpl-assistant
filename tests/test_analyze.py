from __future__ import annotations

from fpl_assistant import analyze
from fpl_assistant.analyze import (
    FT_CAP,
    estimate_free_transfers,
    fixture_factor,
    optimize_lineup,
    score_player,
    suggest_transfers,
)
from tests.support import make_player


def test_fixture_factor_easier_is_better():
    assert fixture_factor(2.0) > 1.0
    assert fixture_factor(4.0) < 1.0
    assert fixture_factor(None) == 1.0


def test_score_player_uses_expected_points_and_form():
    p = make_player(1, 3, score=5.0)
    assert score_player(p, None) == 5.0
    p["form"] = 2.0
    assert score_player(p, None) == 5.6  # 5 + 0.3*2


def test_optimize_lineup_picks_valid_xi_and_captain(squad):
    scorer = lambda player: player["ep_next"]  # noqa: E731
    result = optimize_lineup(squad, scorer)

    assert "error" not in result
    assert len(result["starters"]) == 11
    d, m, f = (int(x) for x in result["formation"].split("-"))
    assert d + m + f == 10
    assert 3 <= d <= 5 and 2 <= m <= 5 and 1 <= f <= 3
    assert len(result["bench"]) == 4
    # highest scorer overall must be captain
    assert result["captain"] == max(squad, key=scorer)["name"]


def test_optimize_lineup_rejects_incomplete_squad():
    only_gk = [make_player(1, 1, 3.0)]
    result = optimize_lineup(only_gk, lambda p: p["ep_next"])
    assert "error" in result


def test_estimate_free_transfers_banks_then_spends():
    history = {"current": [{"event_transfers": 0}, {"event_transfers": 0}]}
    assert estimate_free_transfers(history) == min(FT_CAP, 3)

    spending = {"current": [{"event_transfers": 0}, {"event_transfers": 2}]}
    assert estimate_free_transfers(spending) == 1


def test_suggest_transfers_finds_a_better_option(squad):
    # Make the weakest midfielder (MID0 -> mid id 8) cheap and poor on a hard team.
    out = next(p for p in squad if p["name"] == "MID0")
    out["price"] = 6.0
    out["team_id"] = 1
    context = [*squad]
    upgrade = make_player(100, 3, score=99.0, price=6.5, name="Upgrade", team_id=2, xgi90=0.9)
    context.append(upgrade)

    result = suggest_transfers(squad, context, avg_fdr_by_team={1: 4.0, 2: 2.0}, bank=0.5, limit=3)
    top = result["top_transfers"][0]
    assert top["in"]["name"] == "Upgrade"
    assert top["out"]["name"] == "MID0"
    assert top["gain"] > 0
    assert top["worth_a_hit"] is True

    # budget respected: cannot afford a 20.0 player with 0.5 in the bank
    premium = make_player(101, 3, score=200.0, price=20.0, name="Premium")
    result2 = suggest_transfers(
        squad, [*squad, premium], avg_fdr_by_team={1: 3.0}, bank=0.0, limit=3
    )
    assert all(s["in"]["price"] <= s["out"]["price"] for s in result2["top_transfers"])


async def test_analyze_squad_uses_provided_fetches(monkeypatch, squad):
    """Passing the pieces in must skip the network, so the digest can share one fetch."""

    def boom(*_args, **_kwargs):
        raise AssertionError("analyze_squad should not fetch when the pieces are provided")

    for name in ("load_context", "fetch_squad", "entry_history", "entry"):
        monkeypatch.setattr(analyze, name, boom)

    context = {"avg_fdr_by_team": {}}
    squad_data = {
        "squad": squad,
        "source": "my-team",
        "gameweek": 13,
        "entry_history": {"bank": 0, "value": 0},
        "free_transfers": 3,
        "chips": [],
    }
    out = await analyze.analyze_squad(
        1,
        5,
        context=context,
        squad_data=squad_data,
        history={"current": []},
        entry_info={
            "id": 1,
            "name": "Test FC",
            "player_first_name": "A",
            "player_last_name": "B",
        },
    )

    assert out["formation"]
    assert out["squad_source"] == "my-team"
    assert out["free_transfers"] == 3
