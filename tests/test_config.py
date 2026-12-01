from __future__ import annotations

from datetime import date

from fpl_assistant.config import current_season_start_year, load_settings


def test_season_start_year_rolls_over_in_july():
    assert current_season_start_year(date(2026, 12, 1)) == 2026
    assert current_season_start_year(date(2026, 6, 30)) == 2025
    assert current_season_start_year(date(2026, 7, 1)) == 2026


def test_load_settings_reads_env(monkeypatch, tmp_path):
    # isolate from any real config.toml on this machine
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.setenv("FPL_ENTRY_ID", "123456")
    monkeypatch.delenv("FPL_LEAGUE_ID", raising=False)
    settings = load_settings()
    assert settings.entry_id == 123456
    assert settings.league_id is None
    assert settings.cache_ttl > 0


def test_config_file_is_read_when_env_absent(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_ENTRY_ID", raising=False)
    (tmp_path / "config.toml").write_text("entry_id = 42\nleague_id = 7\n")
    settings = load_settings()
    assert settings.entry_id == 42
    assert settings.league_id == 7


def test_zero_entry_id_means_unset(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.setenv("FPL_ENTRY_ID", "0")
    assert load_settings().entry_id is None
