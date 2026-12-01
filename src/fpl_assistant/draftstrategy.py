"""Draft strategy: lineup, waivers and trades - pure, unit-testable.

Everything here takes plain player dicts (the flattened view from
:mod:`fpl_assistant.fpl`) plus a ``scorer`` built by
:func:`fpl_assistant.analyze.make_scorer`, so a draft player is valued exactly
like a classic one: expected points, nudged by OUR fixture difficulty and form.

Two things make Draft different and shape the logic:

* **No captain**, and a fixed 2/5/5/3 squad. Depth matters, because the bench is
  real (autosubs), so an upgrade that only strengthens the bench still has value.
* **Trades preserve positions.** A MID can only leave if a MID arrives. With one
  objective projection, a same-position 1-for-1 is zero-sum on starting-XI value:
  the realistic trades are the ones where the partner is *deep* at that position
  (their spare piece starts for you) - so we rank by your gain, keep the trade
  honest by reporting the partner's own projected delta, and give the pitch
  (fixtures, form, depth) that would actually make it land.
"""

from __future__ import annotations

from collections.abc import Callable

from .analyze import FORMATIONS
from .draft import POSITION_BY_TYPE

Player = dict
Scorer = Callable[[dict], float]


# --------------------------------------------------------------------------- #
# Lineup
# --------------------------------------------------------------------------- #
def player_row(player: Player, scorer: Scorer) -> dict:
    """A compact, serialisable row for a player in this draft context."""
    return {
        "id": player["id"],
        "name": player["name"],
        "team": player.get("team_short"),
        "position": player.get("position") or POSITION_BY_TYPE.get(player.get("element_type")),
        "score": round(scorer(player), 2),
        "form": player.get("form"),
        "xgi90": player.get("xgi90"),
        "minutes": player.get("minutes"),
        "status": player.get("status"),
        "news": player.get("news") or "",
    }


def best_xi(squad: list[Player], scorer: Scorer) -> dict:
    """The highest-scoring valid draft XI, with a bench order. No captain.

    Draft formations are the classic ones - 1 GK plus 3-5 DEF, 2-5 MID, 1-3 FWD.
    """
    gks = sorted([p for p in squad if p["element_type"] == 1], key=scorer, reverse=True)
    defs = sorted([p for p in squad if p["element_type"] == 2], key=scorer, reverse=True)
    mids = sorted([p for p in squad if p["element_type"] == 3], key=scorer, reverse=True)
    fwds = sorted([p for p in squad if p["element_type"] == 4], key=scorer, reverse=True)

    if not gks:
        return {"error": "Squad has no goalkeeper."}

    best: tuple[float, list[Player], tuple[int, int, int]] | None = None
    for d, m, f in FORMATIONS:
        if len(defs) < d or len(mids) < m or len(fwds) < f:
            continue
        starters = [gks[0], *defs[:d], *mids[:m], *fwds[:f]]
        total = sum(scorer(p) for p in starters)
        if best is None or total > best[0]:
            best = (total, starters, (d, m, f))

    if best is None:
        return {"error": "Squad cannot field a valid XI (need 1 GK, 3-5 DEF, 2-5 MID, 1-3 FWD)."}

    total, starters, (d, m, f) = best
    starter_ids = {p["id"] for p in starters}
    bench_outfield = sorted(
        [p for p in squad if p["id"] not in starter_ids and p["element_type"] != 1],
        key=scorer,
        reverse=True,
    )
    bench_gk = gks[1] if len(gks) > 1 else None
    bench = [*bench_outfield, *([bench_gk] if bench_gk else [])]

    return {
        "projected_points": round(total, 2),
        "formation": f"{d}-{m}-{f}",
        "starters": [player_row(p, scorer) for p in starters],
        "bench": [player_row(p, scorer) for p in bench],
    }


def xi_total(squad: list[Player], scorer: Scorer) -> float:
    return float(best_xi(squad, scorer).get("projected_points") or 0.0)


def squad_total(squad: list[Player], scorer: Scorer) -> float:
    return round(sum(scorer(p) for p in squad), 2)


def _starter_ids(squad: list[Player], scorer: Scorer) -> set[int]:
    return {row["id"] for row in best_xi(squad, scorer).get("starters", [])}


def _with_swap(squad: list[Player], out: Player, inn: Player) -> list[Player]:
    return [inn if p["id"] == out["id"] else p for p in squad]


def _fdr(player: Player, fdr_by_team: dict[int, float | None] | None) -> float | None:
    if not fdr_by_team:
        return None
    return fdr_by_team.get(player.get("team_id"))


# --------------------------------------------------------------------------- #
# Waivers / free agency
# --------------------------------------------------------------------------- #
def waiver_recommendations(
    my_squad: list[Player],
    free_agents: list[Player],
    scorer: Scorer,
    *,
    fdr_by_team: dict[int, float | None] | None = None,
    limit: int = 6,
    min_gain: float = 0.2,
) -> dict:
    """Who to claim off the pool and who to drop, keeping the squad legal.

    In Draft you can only add a player at a position by dropping one of the same
    position (the squad must stay 2/5/5/3), so each recommendation is a
    same-position swap: the best available free agent in, your weakest at that
    position out. Ranked by the gain to your best XI, then to bench depth.
    """
    base = xi_total(my_squad, scorer)
    owned = {p["id"] for p in my_squad}
    recs: list[dict] = []

    for element_type, label in POSITION_BY_TYPE.items():
        mine = [p for p in my_squad if p["element_type"] == element_type]
        pool = [
            p for p in free_agents if p["element_type"] == element_type and p["id"] not in owned
        ]
        if not mine or not pool:
            continue
        pool = sorted(pool, key=scorer, reverse=True)
        drop = sorted(mine, key=scorer)[0]
        for add in pool[:3]:
            score_gain = round(scorer(add) - scorer(drop), 2)
            if score_gain < min_gain:
                break
            xi_gain = round(xi_total(_with_swap(my_squad, drop, add), scorer) - base, 2)
            recs.append(
                {
                    "position": label,
                    "add": player_row(add, scorer),
                    "drop": player_row(drop, scorer),
                    "score_gain": score_gain,
                    "xi_gain": xi_gain,
                    "reason": _waiver_reason(add, drop, fdr_by_team),
                }
            )

    recs.sort(key=lambda r: (r["xi_gain"], r["score_gain"]), reverse=True)
    return {
        "projected_xi": round(base, 2),
        "recommendations": recs[:limit],
        "method": (
            "Same-position claim (Draft keeps 2/5/5/3): best available free agent in, "
            "weakest at that position out. Ranked by the gain to your best XI, then to "
            "squad depth. 'xi_gain' 0.0 means it strengthens the bench, not the XI."
        ),
    }


def _waiver_reason(add: Player, drop: Player, fdr_by_team: dict[int, float | None] | None) -> str:
    bits = [f"projects {round(add.get('form') or 0, 1)} form vs {round(drop.get('form') or 0, 1)}"]
    add_fdr, drop_fdr = _fdr(add, fdr_by_team), _fdr(drop, fdr_by_team)
    if add_fdr and drop_fdr and add_fdr < drop_fdr - 0.2:
        bits.append(
            f"easier run ({add.get('team_short')} {add_fdr} vs {drop.get('team_short')} {drop_fdr})"
        )
    if (add.get("xgi90") or 0) > (drop.get("xgi90") or 0) + 0.1:
        bits.append(f"higher xGI/90 ({add.get('xgi90')} vs {drop.get('xgi90')})")
    return "; ".join(bits)


# --------------------------------------------------------------------------- #
# Trades
# --------------------------------------------------------------------------- #
def trade_proposals(
    my_squad: list[Player],
    rivals: list[dict],
    scorer: Scorer,
    *,
    fdr_by_team: dict[int, float | None] | None = None,
    limit: int = 6,
    min_gain: float = 0.5,
    per_rival: int = 2,
) -> dict:
    """Position-legal, mutually plausible swaps that improve your best XI.

    For every rival we try a same-position 1-for-1 in each direction and keep the
    ones that lift your XI. We report the partner's own projected delta too - a
    portion of these are XI-neutral for them (you take a player who is spare for
    them), which is the honest case to pitch. Ranked by your gain, preferring
    trades that do not hurt the other manager.

    ``rivals`` is a list of ``{entry_id, entry_name, manager, squad}``.
    """
    base = xi_total(my_squad, scorer)
    proposals: list[dict] = []

    for rival in rivals:
        their_squad = rival.get("squad") or []
        if not their_squad:
            continue
        their_base = xi_total(their_squad, scorer)
        their_starters = _starter_ids(their_squad, scorer)
        for element_type, label in POSITION_BY_TYPE.items():
            mine = [p for p in my_squad if p["element_type"] == element_type]
            theirs = [p for p in their_squad if p["element_type"] == element_type]
            for cand in theirs:
                for give in mine:
                    my_gain = round(xi_total(_with_swap(my_squad, give, cand), scorer) - base, 2)
                    if my_gain < min_gain:
                        continue
                    their_gain = round(
                        xi_total(_with_swap(their_squad, cand, give), scorer) - their_base, 2
                    )
                    proposals.append(
                        {
                            "with": rival.get("entry_name"),
                            "with_manager": rival.get("manager"),
                            "position": label,
                            "you_receive": player_row(cand, scorer),
                            "you_give": player_row(give, scorer),
                            "your_xi_gain": my_gain,
                            "their_xi_gain": their_gain,
                            "they_have_depth": cand["id"] not in their_starters,
                            "fairness": _fairness(their_gain),
                            "why_you": _trade_reason(give, cand, fdr_by_team),
                            "pitch_to_them": _pitch(
                                give,
                                cand,
                                their_gain,
                                cand["id"] not in their_starters,
                                fdr_by_team,
                            ),
                        }
                    )

    # Keep a couple per rival so the list is diverse, then rank by our gain and
    # prefer trades that leave the other manager no worse off.
    proposals.sort(key=lambda p: (p["their_xi_gain"] >= 0, p["your_xi_gain"]), reverse=True)
    picked: list[dict] = []
    seen: dict[str, int] = {}
    for prop in proposals:
        key = prop["with"]
        if seen.get(key, 0) >= per_rival:
            continue
        seen[key] = seen.get(key, 0) + 1
        picked.append(prop)
        if len(picked) >= limit:
            break

    return {
        "projected_xi": round(base, 2),
        "proposals": picked,
        "method": (
            "Position-preserving 1-for-1s that lift your best XI. Draft trades cannot "
            "cross positions (the squad is fixed at 2/5/5/3), so a swap is zero-sum on "
            "raw value - these target rivals who are DEEP where you are short, where the "
            "player you take is spare for them. 'their_xi_gain' is the partner's own "
            "projected change: at or above 0.0 is the honest, winnable pitch."
        ),
    }


def _fairness(their_gain: float) -> str:
    if their_gain >= 0.5:
        return "win-win"
    if their_gain >= -0.01:
        return "no worse off for them"
    if their_gain >= -2.0:
        return "slight cost to them - needs a pitch"
    return "ask - they lose value on the model"


def _trade_reason(give: Player, cand: Player, fdr_by_team: dict[int, float | None] | None) -> str:
    bits: list[str] = []
    cand_fdr, give_fdr = _fdr(cand, fdr_by_team), _fdr(give, fdr_by_team)
    if cand_fdr and give_fdr and cand_fdr < give_fdr - 0.2:
        bits.append(
            f"easier run than {give.get('name')} ({cand.get('team_short')} {cand_fdr} "
            f"vs {give.get('team_short')} {give_fdr})"
        )
    if (cand.get("form") or 0) > (give.get("form") or 0) + 0.5:
        bits.append(f"better form ({cand.get('form')} vs {give.get('form')})")
    if (cand.get("xgi90") or 0) > (give.get("xgi90") or 0) + 0.1:
        bits.append(f"higher xGI/90 ({cand.get('xgi90')} vs {give.get('xgi90')})")
    if not bits:
        bits.append("a projected upgrade to your best XI")
    return "; ".join(bits)


def _pitch(
    give: Player,
    cand: Player,
    their_gain: float,
    cand_is_spare: bool,
    fdr_by_team: dict[int, float | None] | None,
) -> str:
    if their_gain >= 0.5:
        return f"a straight upgrade for them: +{their_gain} to their best XI"
    bits: list[str] = []
    if cand_is_spare:
        bits.append(f"{cand.get('name')} is spare for them at {give.get('position')}")
    give_fdr, cand_fdr = _fdr(give, fdr_by_team), _fdr(cand, fdr_by_team)
    if give_fdr and cand_fdr and give_fdr < cand_fdr - 0.2:
        bits.append(f"{give.get('name')} has the kinder fixtures ({give_fdr} vs {cand_fdr})")
    if (give.get("form") or 0) > (cand.get("form") or 0):
        bits.append(
            f"{give.get('name')} is the better form ({give.get('form')} vs {cand.get('form')})"
        )
    if (give.get("xgi90") or 0) > (cand.get("xgi90") or 0) + 0.1:
        bits.append(f"{give.get('name')} has the higher xGI/90")
    if not bits:
        bits.append(f"{give.get('name')} reshapes their squad")
    return "; ".join(bits)


__all__ = [
    "best_xi",
    "player_row",
    "xi_total",
    "squad_total",
    "waiver_recommendations",
    "trade_proposals",
]
