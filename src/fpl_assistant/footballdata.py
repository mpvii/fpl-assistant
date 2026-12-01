"""football-data.co.uk: a reliable second statistical source.

One plain CSV per division per season, no API key, no blocking:

    https://football-data.co.uk/mmz4281/{season}/E0.csv

``season`` is the four-digit code for the season's two years (2026/27 -> 2627).
Each row is a played match with final score, expected goals (``HxG``/``AxG``),
shots, shots on target and bookmaker odds. We derive a per-team table - points,
goals, xG for/against, shots on target, and recent form - which is a genuinely
independent read on team strength alongside the FPL API.

Team names here differ slightly from FPL (e.g. ``Tottenham`` vs ``Spurs``);
:func:`team_key` normalises both so callers can align them.
"""

from __future__ import annotations

import csv
import io
import re
from collections import defaultdict

from .config import load_settings
from .http import HttpClient

BASE = "https://football-data.co.uk/mmz4281"
DIVISION = "E0"  # Premier League
_TTL = 3600 * 6

# football-data name -> FPL name, where they differ.
ALIASES = {
    "tottenham": "spurs",
    "wolverhampton": "wolves",
    "nottinghamforest": "nottmforest",
    "hull": "hullcity",
    "coventry": "coventrycity",
    "ipswich": "ipswichtown",
    "manunited": "manutd",
}


def season_code(start_year: int) -> str:
    return f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"


def team_key(name: str) -> str:
    key = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    return ALIASES.get(key, key)


def _to_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_int(value) -> int | None:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


async def season_matches(season: int | None = None) -> list[dict]:
    """All played matches for the season, in date order."""
    settings = load_settings()
    season = season or settings.season()
    url = f"{BASE}/{season_code(season)}/{DIVISION}.csv"
    text = await HttpClient().get_text(url, ttl=_TTL)
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    matches: list[dict] = []
    for row in reader:
        if not row.get("HomeTeam"):
            continue
        matches.append(
            {
                "date": row.get("Date"),
                "home": row.get("HomeTeam"),
                "away": row.get("AwayTeam"),
                "home_goals": _to_int(row.get("FTHG")),
                "away_goals": _to_int(row.get("FTAG")),
                "result": row.get("FTR"),
                "home_xg": _to_float(row.get("HxG")),
                "away_xg": _to_float(row.get("AxG")),
                "home_sot": _to_int(row.get("HST")),
                "away_sot": _to_int(row.get("AST")),
                "home_shots": _to_int(row.get("HS")),
                "away_shots": _to_int(row.get("AS")),
            }
        )
    return matches


def _blank() -> dict:
    return {
        "played": 0,
        "won": 0,
        "drawn": 0,
        "lost": 0,
        "goals_for": 0,
        "goals_against": 0,
        "xg_for": 0.0,
        "xg_against": 0.0,
        "sot_for": 0,
        "sot_against": 0,
        "form": [],
    }


def team_stats(matches: list[dict]) -> list[dict]:
    """Aggregate matches into a per-team table, sorted by goal difference."""
    acc: dict[str, dict] = defaultdict(_blank)

    def add_match(team: str, gf, ga, xgf, xga, sotf, sota, result: str, is_home: bool) -> None:
        row = acc[team]
        row["played"] += 1
        if (gf or 0) > (ga or 0):
            row["won"] += 1
            row["form"].append("W")
        elif (gf or 0) < (ga or 0):
            row["lost"] += 1
            row["form"].append("L")
        else:
            row["drawn"] += 1
            row["form"].append("D")
        row["goals_for"] += gf or 0
        row["goals_against"] += ga or 0
        row["xg_for"] += xgf or 0.0
        row["xg_against"] += xga or 0.0
        row["sot_for"] += sotf or 0
        row["sot_against"] += sota or 0

    for m in matches:
        homescore = m["home_goals"] if m["home_goals"] is not None else 0
        awayscore = m["away_goals"] if m["away_goals"] is not None else 0
        add_match(
            m["home"],
            homescore,
            awayscore,
            m["home_xg"],
            m["away_xg"],
            m["home_sot"],
            m["away_sot"],
            m["result"] or "",
            True,
        )
        add_match(
            m["away"],
            awayscore,
            homescore,
            m["away_xg"],
            m["home_xg"],
            m["away_sot"],
            m["home_sot"],
            m["result"] or "",
            False,
        )

    table: list[dict] = []
    for team, row in acc.items():
        played = row["played"] or 1
        points = row["won"] * 3 + row["drawn"]
        table.append(
            {
                "team": team,
                "played": row["played"],
                "won": row["won"],
                "drawn": row["drawn"],
                "lost": row["lost"],
                "points": points,
                "goals_for": row["goals_for"],
                "goals_against": row["goals_against"],
                "goal_diff": row["goals_for"] - row["goals_against"],
                "xg_for": round(row["xg_for"], 2),
                "xg_against": round(row["xg_against"], 2),
                "xg_diff": round(row["xg_for"] - row["xg_against"], 2),
                "xg_for_90": round(row["xg_for"] / played, 2),
                "xg_against_90": round(row["xg_against"] / played, 2),
                "sot_for": row["sot_for"],
                "sot_against": row["sot_against"],
                "form": "".join(row["form"][-5:]),
            }
        )
    table.sort(key=lambda t: (t["points"], t["goal_diff"], t["xg_diff"]), reverse=True)
    return table


async def team_table(season: int | None = None) -> list[dict]:
    return team_stats(await season_matches(season))


__all__ = ["season_matches", "team_stats", "team_table", "team_key", "season_code", "BASE"]
