"""Offline tests for the gameweek digest - composition and Markdown (no network).

The digest is composed from the other tools, so the only things worth asserting
offline are its shape and how it degrades (a team you have not configured is
reported as such, ``which`` selects teams, an unknown value is rejected), plus
the pure Markdown renderer and the file write. All of those return before any
fetch, so these tests never hit the network.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fpl_assistant import digest as digest_md
from fpl_assistant import mcp_server


def _settings(entry_id: int | None = None, draft_league_id: int | None = None):
    """A stand-in for ``load_settings`` with only the fields the digest reads."""
    return lambda: SimpleNamespace(entry_id=entry_id, draft_league_id=draft_league_id)


# --------------------------------------------------------------------------- #
# Composition
# --------------------------------------------------------------------------- #
async def test_digest_reports_teams_unconfigured(monkeypatch):
    monkeypatch.setattr(mcp_server, "load_settings", _settings())
    digest = await mcp_server.build_gameweek_digest()

    assert digest["which"] == "all"
    assert digest["teams"]["classic"]["configured"] is False
    assert digest["teams"]["draft"]["configured"] is False
    # A hint is offered rather than an error.
    assert "hint" in digest["teams"]["classic"]
    assert "hint" in digest["teams"]["draft"]


async def test_digest_which_selects_one_team(monkeypatch):
    monkeypatch.setattr(mcp_server, "load_settings", _settings())

    only_classic = await mcp_server.build_gameweek_digest(which="classic")
    assert set(only_classic["teams"]) == {"classic"}

    only_draft = await mcp_server.build_gameweek_digest(which="draft")
    assert set(only_draft["teams"]) == {"draft"}


async def test_digest_rejects_unknown_which(monkeypatch):
    monkeypatch.setattr(mcp_server, "load_settings", _settings())
    with pytest.raises(ValueError):
        await mcp_server.build_gameweek_digest(which="nonsense")


# --------------------------------------------------------------------------- #
# Markdown rendering
# --------------------------------------------------------------------------- #
CLASSIC = {
    "configured": True,
    "kind": "classic",
    "entry_id": 1,
    "team_name": "Behind Closed Dorgus",
    "manager": "Mark Porter",
    "gameweek": 13,
    "deadline": "2026-12-01T18:30:00Z",
    "squad_gameweek": 13,
    "squad_source": "my-team",
    "bank": 0.0,
    "bank_source": "live",
    "free_transfers": 3,
    "free_transfers_source": "live",
    "chips_available": ["bboost", "freehit"],
    "lineup": {
        "formation": "4-3-3",
        "projected_points": 81.28,
        "captain": "Wirtz",
        "vice_captain": "Ajer",
        "starters": [
            {
                "name": "Wirtz",
                "team": "LIV",
                "position": "MID",
                "price": 8.5,
                "score": 9.9,
                "tag": "C",
            },
        ],
        "bench": [{"name": "Rogers", "team": "AVL", "position": "MID", "price": 6.0, "score": 4.0}],
    },
    "flags": [
        {"name": "Saka", "team": "ARS", "status": "d", "news": "Knock", "chance_of_playing": 75}
    ],
    "top_transfers": [
        {
            "out": {"name": "Mbeumo"},
            "in": {"name": "Alysson"},
            "price_delta": -2.8,
            "gain": 9.97,
            "worth_a_hit": True,
            "reason": "easier fixtures",
        }
    ],
    "notes": ["Hard run of fixtures: Kinsky (TOT)"],
}

DRAFT = {
    "configured": True,
    "kind": "draft",
    "league": {"id": 19380, "name": "Draught Excluders"},
    "entry_id": 104433,
    "team_name": "Hall not Gay",
    "manager": "Mark Porter",
    "gameweek": 13,
    "deadline": "2026-12-01T18:30:00Z",
    "waivers_time": "2026-11-30T18:30:00Z",
    "trades_time": "2026-11-29T18:30:00Z",
    "waiver_pick": 4,
    "lineup": {
        "formation": "5-3-2",
        "projected_points": 61.99,
        "starters": [{"name": "Trafford", "team": "MCI", "position": "GKP", "score": 4.2}],
        "bench": [{"name": "Lammens", "team": "MUN", "position": "GKP", "score": 2.0}],
    },
    "flags": [{"name": "Boscagli", "team": "SUN", "status": "s", "news": "Suspended until 5 Dec"}],
    "waivers": [
        {
            "position": "FWD",
            "add": {"name": "Emegha"},
            "drop": {"name": "Welbeck"},
            "score_gain": 3.1,
            "xi_gain": 5.23,
            "reason": "projects 4.0 form vs 1.1",
        }
    ],
    "trade_ideas": [
        {
            "with": "Benneys Boys",
            "position": "FWD",
            "you_receive": {"name": "Muniz"},
            "you_give": {"name": "Welbeck"},
            "your_xi_gain": 0.6,
            "their_xi_gain": 0.0,
            "fairness": "no worse off for them",
            "pitch_to_them": "Muniz is spare for you.",
        }
    ],
    "notes": ["Flagged: Boscagli", "Waiver priority 4 of 8"],
}

WHOLE = {
    "which": "all",
    "horizon": 5,
    "generated_at": "2026-12-01T14:00:00+00:00",
    "teams": {"classic": CLASSIC, "draft": DRAFT},
}


def test_markdown_has_a_section_per_team():
    md = digest_md.to_markdown(WHOLE)

    assert md.startswith("# FPL gameweek digest")
    assert "Behind Closed Dorgus — classic" in md
    assert "Hall not Gay — draft" in md
    # The XI table carries the captain tag and a price.
    assert "| Wirtz |" in md and "| C |" in md
    # The moves are rendered, with the money delta spelled out.
    assert "Mbeumo → Alysson" in md and "frees £2.8m" in md
    assert "+ Emegha (FWD)" in md and "Welbeck" in md
    assert "With Benneys Boys" in md and "Muniz is spare for you." in md
    # Flags are spelled out, not left as a status letter.
    assert "Suspended until 5 Dec" in md and "doubtful" in md


def test_markdown_handles_unconfigured_team():
    md = digest_md.to_markdown(
        {
            "which": "draft",
            "horizon": 5,
            "teams": {"draft": {"configured": False, "hint": "Set it"}},
        }
    )
    assert "Not configured" in md and "Set it" in md
    assert "## Classic team" not in md


async def test_markdown_tool_writes_a_file(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server, "load_settings", _settings())
    target = tmp_path / "sub" / "digest.md"
    out = await mcp_server.render_markdown_digest(path=str(target))

    assert out["markdown"].startswith("# FPL gameweek digest")
    assert target.exists()
    assert target.read_text(encoding="utf-8") == out["markdown"]
    assert out["path"] == str(target.resolve())
