"""Our own fixture-difficulty model.

FPL's 1-5 fixture difficulty moves slowly: it reflects a team's reputation more
than this season's evidence, so it lags the table and ignores form entirely.
We build our own rating from what teams have actually done:

* **results** - points per game this season, blended with form (points per game
  over the last five),
* **attack**  - goals for per game, blended with xG for per 90 where we have it,
* **defence** - goals against per game, blended with xG against per 90.

Each opponent's strength is nudged for venue (home sides are stronger), mapped
to a 1-5 difficulty for a single number you can sort on, and also split into
**attack** and **defence** sub-ratings so a hard fixture for a striker and a
hard fixture for a keeper are told apart.

Everything here is pure: pass in the FPL fixtures list (finished games carry the
scores) and, optionally, an xG table from football-data.co.uk. No network.
"""

from __future__ import annotations

from collections.abc import Iterable

# Home edge on the 0-1 strength scale (top-flight home advantage is ~0.3 goals).
HOME_ADVANTAGE = 0.08

# How much weight results, attack and defence carry in a team's overall strength.
W_RESULTS = 0.5
W_ATTACK = 0.25
W_DEFENCE = 0.25


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _norm(values: dict[int, float | None]) -> dict[int, float]:
    """Min-max normalise a dict of numbers onto 0-1; None and flat maps to 0.5."""
    present = [v for v in values.values() if v is not None]
    if not present:
        return {key: 0.5 for key in values}
    low, high = min(present), max(present)
    span = high - low
    return {
        key: 0.5 if (value is None or span == 0) else (value - low) / span
        for key, value in values.items()
    }


def team_records(fixtures: Iterable[dict]) -> dict[int, dict]:
    """Per-team results from the season's finished fixtures: points, goals, form."""
    acc: dict[int, dict] = {}

    def row(team_id: int) -> dict:
        return acc.setdefault(
            team_id,
            {
                "team_id": team_id,
                "played": 0,
                "won": 0,
                "drawn": 0,
                "lost": 0,
                "goals_for": 0,
                "goals_against": 0,
                "points": 0,
                "results": [],
            },
        )

    played = sorted(
        (f for f in fixtures if f.get("finished") and f.get("event") is not None),
        key=lambda f: (f["event"], f.get("kickoff_time") or ""),
    )
    for fixture in played:
        home_id, away_id = fixture.get("team_h"), fixture.get("team_a")
        home_score, away_score = fixture.get("team_h_score"), fixture.get("team_a_score")
        if None in (home_id, away_id, home_score, away_score):
            continue
        for side, goals_for, goals_against in (
            (row(home_id), home_score, away_score),
            (row(away_id), away_score, home_score),
        ):
            side["played"] += 1
            side["goals_for"] += goals_for
            side["goals_against"] += goals_against
            if goals_for > goals_against:
                side["won"] += 1
                side["points"] += 3
                side["results"].append("W")
            elif goals_for < goals_against:
                side["lost"] += 1
                side["results"].append("L")
            else:
                side["drawn"] += 1
                side["points"] += 1
                side["results"].append("D")

    records: dict[int, dict] = {}
    for team_id, raw in acc.items():
        n = max(1, raw["played"])
        last5 = raw["results"][-5:]
        form_points = sum(3 if r == "W" else 1 if r == "D" else 0 for r in last5)
        records[team_id] = {
            "team_id": team_id,
            "played": raw["played"],
            "won": raw["won"],
            "drawn": raw["drawn"],
            "lost": raw["lost"],
            "goals_for": raw["goals_for"],
            "goals_against": raw["goals_against"],
            "goal_diff": raw["goals_for"] - raw["goals_against"],
            "points": raw["points"],
            "ppg": round(raw["points"] / n, 2),
            "gf_pg": round(raw["goals_for"] / n, 2),
            "ga_pg": round(raw["goals_against"] / n, 2),
            "gd_pg": round((raw["goals_for"] - raw["goals_against"]) / n, 2),
            "form": "".join(last5),
            "form_ppg": round(form_points / len(last5), 2) if last5 else None,
        }
    return records


def standings(records: dict[int, dict]) -> list[dict]:
    """Rank teams by points, goal difference then goals for; annotate ``position``."""
    rows = sorted(
        records.values(),
        key=lambda r: (r["points"], r["goal_diff"], r["goals_for"]),
        reverse=True,
    )
    for index, record in enumerate(rows, 1):
        record["position"] = index
    return rows


def team_ratings(
    records: dict[int, dict],
    xg: dict[int, dict] | None = None,
) -> dict[int, dict]:
    """Per-team strength on a 0-1 scale, with attack/defence components.

    ``xg`` maps an FPL team id to ``{"xg_for_90", "xg_against_90"}`` (from
    football-data.co.uk). When a team is missing xG, its goals per game are used
    alone, so the model still works with no second source.
    """
    xg = xg or {}
    ids = list(records)

    results_raw = {
        tid: 0.6 * records[tid]["ppg"]
        + 0.4
        * (
            records[tid]["form_ppg"]
            if records[tid].get("form_ppg") is not None
            else records[tid]["ppg"]
        )
        for tid in ids
    }
    attack_raw = {
        tid: (
            0.5 * records[tid]["gf_pg"] + 0.5 * xg[tid]["xg_for_90"]
            if tid in xg and xg[tid].get("xg_for_90") is not None
            else records[tid]["gf_pg"]
        )
        for tid in ids
    }
    defence_raw = {  # higher = leakier = worse
        tid: (
            0.5 * records[tid]["ga_pg"] + 0.5 * xg[tid]["xg_against_90"]
            if tid in xg and xg[tid].get("xg_against_90") is not None
            else records[tid]["ga_pg"]
        )
        for tid in ids
    }

    n_results = _norm(results_raw)
    n_attack = _norm(attack_raw)
    n_defence_bad = _norm(defence_raw)

    out: dict[int, dict] = {}
    for tid in ids:
        attack = n_attack[tid]
        defence = 1.0 - n_defence_bad[tid]
        strength = W_RESULTS * n_results[tid] + W_ATTACK * attack + W_DEFENCE * defence
        out[tid] = {
            "team_id": tid,
            "attack": round(attack, 3),
            "defence": round(defence, 3),
            "results": round(n_results[tid], 3),
            "strength": round(strength, 3),
        }
    return out


def _five(value: float) -> float:
    """Map a 0-1 difficulty (harder = higher) onto FPL's 1-5 scale."""
    return round(1.0 + 4.0 * _clamp01(value), 1)


def fixture_rows(
    fixtures: Iterable[dict],
    teams: dict[int, dict],
    team_id: int,
    from_event: int,
    records: dict[int, dict],
    ratings: dict[int, dict],
    horizon: int = 6,
) -> list[dict]:
    """A team's next ``horizon`` fixtures with our own difficulty rating.

    ``difficulty`` is the opponent's overall strength, ``attack_difficulty`` how
    hard the fixture is for your attackers (opponent's defence) and
    ``defence_difficulty`` how hard it is for your defenders (opponent's attack).
    FPL's own number is included as ``fpl_difficulty`` for comparison.
    """
    ordered = sorted(
        (f for f in fixtures if f.get("event") is not None),
        key=lambda f: (f["event"], f.get("kickoff_time") or ""),
    )
    rows: list[dict] = []
    for fixture in ordered:
        event = fixture["event"]
        if event < from_event:
            continue
        if fixture.get("team_h") == team_id:
            opponent, opponent_home, fpl_difficulty = (
                fixture.get("team_a"),
                False,
                fixture.get("team_h_difficulty"),
            )
        elif fixture.get("team_a") == team_id:
            opponent, opponent_home, fpl_difficulty = (
                fixture.get("team_h"),
                True,
                fixture.get("team_a_difficulty"),
            )
        else:
            continue

        rate = ratings.get(opponent, {})
        record = records.get(opponent, {})
        venue = HOME_ADVANTAGE if opponent_home else -HOME_ADVANTAGE
        rows.append(
            {
                "event": event,
                "opponent": teams.get(opponent, {}).get("short_name"),
                "opponent_name": teams.get(opponent, {}).get("name"),
                "home": not opponent_home,
                "difficulty": _five(rate.get("strength", 0.5) + venue),
                "attack_difficulty": _five(rate.get("defence", 0.5) + venue),
                "defence_difficulty": _five(rate.get("attack", 0.5) + venue),
                "opponent_form": record.get("form"),
                "opponent_position": record.get("position"),
                "fpl_difficulty": fpl_difficulty,
            }
        )
        if len(rows) >= horizon:
            break
    return rows


def average_difficulty(rows: list[dict], key: str = "difficulty") -> float | None:
    values = [r[key] for r in rows if r.get(key) is not None]
    if not values:
        return None
    return round(sum(values) / len(values), 2)


def xg_by_team_id(fd_table: list[dict], teams: dict[int, dict]) -> dict[int, dict]:
    """Align a football-data.co.uk table to FPL team ids (best-effort)."""
    from .footballdata import team_key

    by_key = {team_key(row.get("team", "")): row for row in fd_table}
    out: dict[int, dict] = {}
    for team_id, team in teams.items():
        for name in (team.get("name"), team.get("short_name")):
            found = by_key.get(team_key(name or ""))
            if found:
                out[team_id] = {
                    "xg_for_90": found.get("xg_for_90"),
                    "xg_against_90": found.get("xg_against_90"),
                }
                break
    return out


__all__ = [
    "HOME_ADVANTAGE",
    "W_RESULTS",
    "W_ATTACK",
    "W_DEFENCE",
    "team_records",
    "standings",
    "team_ratings",
    "fixture_rows",
    "average_difficulty",
    "xg_by_team_id",
]
