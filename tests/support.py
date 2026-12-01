"""Test helpers: build flattened player-view dicts without the network."""

from __future__ import annotations

POS = {1: "GKP", 2: "DEF", 3: "MID", 4: "FWD"}


def make_player(
    pid: int,
    pos: int,
    score: float,
    *,
    team_id: int = 1,
    price: float = 5.0,
    name: str | None = None,
    status: str = "a",
    minutes: int = 900,
    xgi90: float = 0.2,
    cost_change_event: int = 0,
) -> dict:
    return {
        "id": pid,
        "name": name or f"P{pid}",
        "element_type": pos,
        "team_id": team_id,
        "team_short": "TST",
        "position": POS[pos],
        "price": price,
        "status": status,
        "flagged": status != "a",
        "news": "",
        "chance_of_playing": None,
        "ep_next": score,
        "ep_this": score,
        "points_per_game": score,
        "form": 0.0,
        "minutes": minutes,
        "selected_by_percent": 5.0,
        "xgi90": xgi90,
        "cost_change_event": cost_change_event,
    }


def full_squad() -> list[dict]:
    """A legal 2-5-5-3 squad with increasing scores."""
    squad = []
    pid = 1
    for pos, count in ((1, 2), (2, 5), (3, 5), (4, 3)):
        for i in range(count):
            squad.append(make_player(pid, pos, score=float(pid), name=f"{POS[pos]}{i}"))
            pid += 1
    return squad
