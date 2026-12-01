"""Offline tests for the gameweek digest composition (no network).

The digest is composed from the other tools, so the only thing worth asserting
offline is its shape and how it degrades: a team you have not configured is
reported as such, ``which`` selects teams, and an unknown value is rejected.
All of those return before any fetch, so these tests never hit the network.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fpl_assistant import mcp_server


def _settings(entry_id: int | None = None, draft_league_id: int | None = None):
    """A stand-in for ``load_settings`` with only the fields the digest reads."""
    return lambda: SimpleNamespace(entry_id=entry_id, draft_league_id=draft_league_id)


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
