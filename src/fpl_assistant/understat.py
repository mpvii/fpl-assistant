"""Understat: a second statistical source for expected goals and assists.

Understat is not an official API - the data is embedded in each league and
player page as ``JSON.parse('...')`` blobs. We decode those blobs best-effort
and degrade to an empty result on any change or failure, so a scrape that
breaks a field never breaks a conversation.

League page: ``https://understat.com/league/EPL/{season}`` where ``season`` is
the year the season started (2026 for 2026/27).
"""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher

from .config import load_settings
from .http import HttpClient

BASE = "https://understat.com"
_TTL = 3600 * 6


def _extract(html: str, var: str):
    match = re.search(var + r"\s*=\s*JSON\.parse\('([^']+)'\)", html)
    if not match:
        return None
    try:
        decoded = bytes(match.group(1), "utf-8").decode("unicode_escape")
        return json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def _to_float(value, default: float = 0.0) -> float:
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return default


def _to_int(value, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


async def _league_html(season: int | None) -> str:
    settings = load_settings()
    season = season or settings.season()
    return await HttpClient().get_text(f"{BASE}/league/EPL/{season}", ttl=_TTL)


def _per90(value: float, minutes: int) -> float | None:
    return round(value * 90 / minutes, 3) if minutes else None


async def league_players(season: int | None = None) -> list[dict]:
    """Per-player xG/xA/xGI for the season, from Understat's league page."""
    data = _extract(await _league_html(season), "playersData") or []
    players: list[dict] = []
    for raw in data:
        minutes = _to_int(raw.get("time"))
        xg = _to_float(raw.get("xG"))
        xa = _to_float(raw.get("xA"))
        npg = _to_float(raw.get("npxG"))
        players.append(
            {
                "understat_id": raw.get("id"),
                "name": raw.get("player_name"),
                "team": raw.get("team_title"),
                "position": raw.get("position"),
                "games": _to_int(raw.get("games")),
                "minutes": minutes,
                "goals": _to_int(raw.get("goals")),
                "assists": _to_int(raw.get("assists")),
                "shots": _to_int(raw.get("shots")),
                "key_passes": _to_int(raw.get("key_passes")),
                "xg": xg,
                "npxg": round(npg, 3),
                "xa": xa,
                "xgi": round(xg + xa, 3),
                "xg90": _per90(xg, minutes),
                "xa90": _per90(xa, minutes),
                "xgi90": _per90(xg + xa, minutes),
                "xgchain": _to_float(raw.get("xGChain")),
                "xgbuildup": _to_float(raw.get("xGBuildup")),
            }
        )
    return players


async def league_teams(season: int | None = None) -> list[dict]:
    """Per-team xG for and against over the season, from Understat's league page."""
    data = _extract(await _league_html(season), "teamsData") or {}
    teams: list[dict] = []
    for team in data.values():
        history = team.get("history", [])
        if not history:
            continue
        xg = sum(_to_float(m.get("xG")) for m in history)
        xga = sum(_to_float(m.get("xGA")) for m in history)
        goals = sum(_to_int(m.get("scored")) for m in history)
        conceded = sum(_to_int(m.get("missed")) for m in history)
        games = len(history)
        teams.append(
            {
                "understat_id": team.get("id"),
                "team": team.get("title"),
                "games": games,
                "xg": round(xg, 2),
                "xga": round(xga, 2),
                "xg90": round(xg / games, 2) if games else None,
                "xga90": round(xga / games, 2) if games else None,
                "goals": goals,
                "conceded": conceded,
                "xg_diff": round(xg - xga, 2),
            }
        )
    teams.sort(key=lambda t: t["xg_diff"], reverse=True)
    return teams


def best_name_match(query: str, candidates: list[str]) -> tuple[str | None, float]:
    """Fuzzy-match an FPL player name to an Understat name. Returns (name, ratio)."""
    best: tuple[str | None, float] = (None, 0.0)
    q = query.lower().strip()
    for candidate in candidates:
        # understat uses "F. Surname"; compare on surname and initials too
        ratio = SequenceMatcher(None, q, candidate.lower().strip()).ratio()
        surname = candidate.split()[-1].lower() if candidate.split() else ""
        if surname and surname in q:
            ratio = max(ratio, 0.85)
        if ratio > best[1]:
            best = (candidate, round(ratio, 3))
    return best


__all__ = ["league_players", "league_teams", "best_name_match", "BASE"]
