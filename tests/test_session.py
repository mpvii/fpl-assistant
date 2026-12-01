"""The authenticated read path: config, the my-team reshape, and fallback.

No network here - the live endpoint is faked, and the pure reshape is fed a
synthetic payload with the field names FPL actually uses.
"""

from __future__ import annotations

from fpl_assistant import analyze, mcp_server
from fpl_assistant.config import load_settings
from fpl_assistant.fpl import my_team_view
from fpl_assistant.http import AuthError

BOOT = {
    "elements": [
        {
            "id": 10,
            "team": 1,
            "element_type": 1,
            "web_name": "Keeper",
            "now_cost": 45,
            "status": "a",
            "ep_next": "4.0",
        },
        {
            "id": 11,
            "team": 2,
            "element_type": 3,
            "web_name": "Striker",
            "now_cost": 80,
            "status": "a",
            "ep_next": "6.0",
        },
    ],
    "teams": [
        {"id": 1, "name": "Arsenal", "short_name": "ARS"},
        {"id": 2, "name": "Chelsea", "short_name": "CHE"},
    ],
    "events": [{"id": 13, "is_next": True, "finished": False}],
}

MY_TEAM = {
    "picks": [
        {
            "element": 10,
            "position": 1,
            "multiplier": 1,
            "is_captain": False,
            "is_vice_captain": False,
            "purchase_price": 45,
            "selling_price": 45,
        },
        {
            "element": 11,
            "position": 2,
            "multiplier": 2,
            "is_captain": True,
            "is_vice_captain": False,
            "purchase_price": 78,
            "selling_price": 80,
        },
    ],
    "chips": [
        {
            "name": "bench_boost",
            "status_for_entry": "available",
            "start_event": 1,
            "stop_event": 19,
        },
        {"name": "wildcard", "status_for_entry": "played", "start_event": 2, "stop_event": 19},
    ],
    "transfers": {"bank": 27, "value": 1025, "limit": 3, "made": 1, "event": 13},
}


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
def test_session_id_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.setenv("FPL_SESSION_ID", "abc123")
    assert load_settings().session_id == "abc123"


def test_session_id_from_file(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_SESSION_ID", raising=False)
    (tmp_path / "config.toml").write_text('session_id = "fromfile"\n')
    assert load_settings().session_id == "fromfile"


def test_session_id_defaults_to_none(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_SESSION_ID", raising=False)
    assert load_settings().session_id is None


# --------------------------------------------------------------------------- #
# my_team_view
# --------------------------------------------------------------------------- #
def test_my_team_view_reshapes():
    view = my_team_view(MY_TEAM, BOOT)

    assert view["bank"] == 2.7
    assert view["value"] == 102.5
    assert view["bank_tenths"] == 27
    assert view["value_tenths"] == 1025
    assert view["free_transfers"] == 3
    assert view["transfers_made"] == 1
    assert view["event"] == 13

    captain = next(p for p in view["squad"] if p["is_captain"])
    assert captain["name"] == "Striker"
    assert captain["multiplier"] == 2
    assert captain["selling_price"] == 8.0
    assert captain["purchase_price"] == 7.8

    assert {c["name"]: c["status"] for c in view["chips"]} == {
        "bench_boost": "available",
        "wildcard": "played",
    }


def test_my_team_view_tolerates_missing_fields():
    view = my_team_view({"picks": []}, BOOT)
    assert view["squad"] == []
    assert view["bank"] is None
    assert view["value"] is None
    assert view["free_transfers"] is None
    assert view["chips"] == []


def test_my_team_view_skips_unknown_elements():
    view = my_team_view({"picks": [{"element": 999}]}, BOOT)
    assert view["squad"] == []


# --------------------------------------------------------------------------- #
# fetch_squad: live first, public fallback
# --------------------------------------------------------------------------- #
async def test_fetch_squad_prefers_live_my_team(monkeypatch):
    async def fake_bootstrap():
        return BOOT

    async def fake_my_team(entry_id, session_id):
        assert entry_id == 1
        assert session_id == "abc"
        return MY_TEAM

    monkeypatch.setattr(analyze, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(analyze, "my_team", fake_my_team)

    data = await analyze.fetch_squad(1, session_id="abc")

    assert data["source"] == "my-team"
    assert data["gameweek"] == 13
    assert data["free_transfers"] == 3
    assert data["transfers_made"] == 1
    assert data["entry_history"] == {"bank": 27, "value": 1025}
    assert {p["name"] for p in data["squad"]} == {"Keeper", "Striker"}


async def test_fetch_squad_falls_back_when_session_rejected(monkeypatch):
    async def fake_bootstrap():
        return BOOT

    async def fake_my_team(entry_id, session_id):
        raise AuthError("session expired")

    async def fake_picks(entry_id, gw):
        return {
            "picks": [{"element": 10, "position": 1, "multiplier": 1}],
            "entry_history": {"bank": 5, "value": 1000},
        }

    monkeypatch.setattr(analyze, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(analyze, "my_team", fake_my_team)
    monkeypatch.setattr(analyze, "entry_picks", fake_picks)

    data = await analyze.fetch_squad(1, session_id="abc")

    assert data["source"] == "picks"
    assert data["free_transfers"] is None
    assert [p["name"] for p in data["squad"]] == ["Keeper"]


async def test_fetch_squad_ignores_session_for_an_explicit_gameweek(monkeypatch):
    """An explicit gameweek is a request for the public picks, live session or not."""

    async def fake_bootstrap():
        return BOOT

    async def fake_my_team(entry_id, session_id):  # pragma: no cover - must not run
        raise AssertionError("live team should not be fetched for an explicit gameweek")

    async def fake_picks(entry_id, gw):
        assert gw == 12
        return {"picks": [], "entry_history": {}}

    monkeypatch.setattr(analyze, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(analyze, "my_team", fake_my_team)
    monkeypatch.setattr(analyze, "entry_picks", fake_picks)

    data = await analyze.fetch_squad(1, 12, session_id="abc")
    assert data["gameweek"] == 12
    assert data["source"] == "picks"


# --------------------------------------------------------------------------- #
# Resolution order: live > manual > estimate
# --------------------------------------------------------------------------- #
def test_resolve_bank_prefers_live_then_api(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    assert mcp_server._resolve_bank(0.0, live=True) == (0.0, "live")
    assert mcp_server._resolve_bank(2.5) == (2.5, "api")


def test_resolve_free_transfers_prefers_live(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    ft, source, _estimate = mcp_server._resolve_free_transfers({"current": []}, live_ft=4)
    assert (ft, source) == (4, "live")
