"""Configuration: your entry id, cache location and fetch politeness.

Everything is optional. Resolution order for each value is:

1. the ``FPL_ASSISTANT_*`` environment variable,
2. ``config.toml`` under ``FPL_ASSISTANT_HOME`` (default ``~/.config/fpl-assistant``),
3. the built-in default.

Nothing here is required for the read-only tools to work; only tools that need
*your* team require an entry id.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

APP_NAME = "fpl-assistant"
DEFAULT_HOME = Path.home() / ".config" / APP_NAME
DEFAULT_CACHE = Path.home() / ".cache" / APP_NAME
DEFAULT_USER_AGENT = (
    "fpl-assistant/0.1 "
    "(+https://github.com/mpv/fpl-assistant; personal Fantasy Premier League helper)"
)


def home_dir() -> Path:
    override = os.environ.get("FPL_ASSISTANT_HOME")
    return Path(override).expanduser() if override else DEFAULT_HOME


def current_season_start_year(today: date | None = None) -> int:
    """Return the year the current FPL season started (e.g. 2026 for 2026/27)."""
    today = today or date.today()
    return today.year if today.month >= 7 else today.year - 1


def _as_int(value: object) -> int | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Settings:
    entry_id: int | None = None
    league_id: int | None = None
    # FPL Draft is a separate game with its own ids. league_id is the number in
    # draft.premierleague.com/league/<ID>/standings; entry_id is your draft team
    # id. Either way, draft_team_name lets us find your entry by name within a
    # league (e.g. "Sample Draft FC").
    draft_league_id: int | None = None
    draft_entry_id: int | None = None
    draft_team_name: str | None = None
    # Your FPL account email (used by `fpl login` to fill the sign-in form). Not
    # secret, but personal - keep it out of the repo like the entry id.
    email: str | None = None
    # Optional seed for your FPL OIDC refresh token. Normally `fpl login` writes
    # one to tokens.json; this env/config value is only a fallback for the first
    # run. It is a credential - keep it out of git.
    refresh_token: str | None = None
    cache_dir: Path = field(default_factory=lambda: DEFAULT_CACHE)
    cache_ttl: int = 1800
    user_agent: str = DEFAULT_USER_AGENT
    understat_season: int | None = None

    def season(self) -> int:
        return self.understat_season or current_season_start_year()


def _load_file() -> dict:
    path = home_dir() / "config.toml"
    if not path.exists():
        return {}
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def load_settings() -> Settings:
    data = _load_file()

    cache_dir = os.environ.get("FPL_ASSISTANT_CACHE_DIR")
    cache_ttl = os.environ.get("FPL_ASSISTANT_CACHE_TTL")

    return Settings(
        entry_id=_as_int(os.environ.get("FPL_ENTRY_ID") or data.get("entry_id")),
        league_id=_as_int(os.environ.get("FPL_LEAGUE_ID") or data.get("league_id")),
        draft_league_id=_as_int(
            os.environ.get("FPL_DRAFT_LEAGUE_ID") or data.get("draft_league_id")
        ),
        draft_entry_id=_as_int(os.environ.get("FPL_DRAFT_ENTRY_ID") or data.get("draft_entry_id")),
        draft_team_name=os.environ.get("FPL_DRAFT_TEAM") or data.get("draft_team") or None,
        email=os.environ.get("FPL_EMAIL") or data.get("email") or None,
        refresh_token=(os.environ.get("FPL_REFRESH_TOKEN") or data.get("refresh_token") or None),
        cache_dir=Path(cache_dir).expanduser() if cache_dir else DEFAULT_CACHE,
        cache_ttl=int(cache_ttl) if cache_ttl else int(data.get("cache_ttl") or 1800),
        user_agent=data.get("user_agent") or os.environ.get("FPL_USER_AGENT") or DEFAULT_USER_AGENT,
        understat_season=_as_int(
            os.environ.get("FPL_UNDERSTAT_SEASON") or data.get("understat_season")
        ),
    )
