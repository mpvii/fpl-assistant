from __future__ import annotations

from datetime import date

from fpl_assistant.config import current_season_start_year, load_settings


def test_season_start_year_rolls_over_in_july():
    assert current_season_start_year(date(2026, 12, 1)) == 2026
    assert current_season_start_year(date(2026, 6, 30)) == 2025
    assert current_season_start_year(date(2026, 7, 1)) == 2026


def test_load_settings_reads_env(monkeypatch):
    monkeypatch.setenv("FPL_ENTRY_ID", "123456")
    monkeypatch.delenv("FPL_LEAGUE_ID", raising=False)
    settings = load_settings()
    assert settings.entry_id == 123456
    assert settings.league_id is None
    assert settings.cache_ttl > 0


def test_zero_entry_id_means_unset(monkeypatch):
    monkeypatch.setenv("FPL_ENTRY_ID", "0")
    assert load_settings().entry_id is None
