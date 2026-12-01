"""Render the gameweek digest as readable Markdown - pure, unit-testable.

The digest itself (:func:`fpl_assistant.mcp_server.build_gameweek_digest`) is
JSON so an agent can reason over it; this turns that same payload into a
document a human reads: a heading per team, the XI as a table, the flags, and
the top moves. Nothing here touches the network or the FPL account.
"""

from __future__ import annotations

from datetime import UTC, datetime

# FPL element status letters, for humans.
_STATUS = {
    "a": "available",
    "d": "doubtful",
    "i": "injured",
    "s": "suspended",
    "u": "unavailable",
    "n": "not in squad",
    "l": "locked",
}


def _when(value: str | None) -> str:
    """An ISO timestamp as a short, human phrase (UTC)."""
    if not value:
        return "TBC"
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%a %d %b %Y, %H:%M UTC")


def _signed(value: float | None) -> str:
    return "?" if value is None else f"{value:+.2f}"


def _money(value: float | None) -> str:
    return "?" if value is None else f"£{value:.1f}m"


def _delta_money(delta: float | None) -> str:
    if delta is None:
        return "budget unchanged"
    if abs(delta) < 0.05:
        return "same price"
    return f"frees {_money(abs(delta))}" if delta < 0 else f"costs {_money(delta)}"


def _flags_block(flags: list[dict] | None) -> list[str]:
    out = ["", "### Flags", ""]
    if not flags:
        out.append("- None — everyone available.")
        return out
    for f in flags:
        status = (f.get("status") or "").lower()
        label = _STATUS.get(status, f.get("status") or "?")
        extra = []
        if f.get("chance_of_playing") is not None:
            extra.append(f"{f['chance_of_playing']}% chance")
        if (f.get("news") or "").strip():
            extra.append(str(f["news"]).strip())
        tail = (" — " + "; ".join(extra)) if extra else ""
        out.append(f"- **{f.get('name')}** ({f.get('team')}) — {label}{tail}")
    return out


def _notes_block(notes: list[str] | None) -> list[str]:
    if not notes:
        return []
    return ["", "### Notes", "", *[f"- {n}" for n in notes]]


def _classic_row(row: dict) -> str:
    return (
        f"| {row.get('position')} | {row.get('name')} | {row.get('team')} "
        f"| {_money(row.get('price'))} | {row.get('score')} | {row.get('tag') or ''} |"
    )


def _draft_row(row: dict) -> str:
    return f"| {row.get('position')} | {row.get('name')} | {row.get('team')} | {row.get('score')} |"


def _transfers_block(moves: list[dict] | None) -> list[str]:
    out = ["", "### Transfer ideas", ""]
    if not moves:
        out.append("- No move clears the bar this week — hold.")
        return out
    for i, m in enumerate(moves, 1):
        hit = "worth a hit" if m.get("worth_a_hit") else "not worth a hit yet"
        out.append(
            f"{i}. **{m['out']['name']} → {m['in']['name']}** "
            f"({_signed(m.get('gain'))} proj, {_delta_money(m.get('price_delta'))}) — "
            f"{hit} — {m.get('reason')}"
        )
    return out


def _waivers_block(recs: list[dict] | None) -> list[str]:
    out = ["", "### Waiver claims", ""]
    if not recs:
        out.append("- Nothing worth claiming off the wire.")
        return out
    for i, r in enumerate(recs, 1):
        out.append(
            f"{i}. **+ {r['add']['name']} ({r.get('position')})** for {r['drop']['name']} — "
            f"**{_signed(r.get('xi_gain'))} to the XI** ({_signed(r.get('score_gain'))} on the "
            f"player). {r.get('reason')}"
        )
    return out


def _trades_block(props: list[dict] | None) -> list[str]:
    out = ["", "### Trade ideas", ""]
    if not props:
        out.append("- No position-legal swap lifts your XI right now.")
        return out
    for i, p in enumerate(props, 1):
        out.append(
            f"{i}. **With {p.get('with')}** — you send **{p['you_give']['name']}**, receive "
            f"**{p['you_receive']['name']}** (you {_signed(p.get('your_xi_gain'))}, them "
            f"{_signed(p.get('their_xi_gain'))} · {p.get('fairness')})."
        )
        pitch = (p.get("pitch_to_them") or "").strip()
        if pitch:
            out.append(f"   > {pitch}")
    return out


def _classic_section(team: dict) -> list[str]:
    if not team.get("configured"):
        return ["## Classic team", "", f"_Not configured — {team.get('hint')}_", ""]
    if team.get("error"):
        return [
            "## Classic team",
            "",
            f"_Unavailable — {team.get('error')}: {team.get('detail')}_",
            "",
        ]

    lineup = team.get("lineup") or {}
    src = team.get("squad_source")
    out = [f"## {team.get('team_name') or 'Classic team'} — classic", ""]
    out.append(f"**Gameweek {team.get('gameweek')}** · deadline **{_when(team.get('deadline'))}**")
    out.append(
        f"Squad as of gameweek {team.get('squad_gameweek')} · source **{src}**"
        + (" (signed in, live)" if src == "my-team" else " (last completed gameweek)")
    )
    chips = team.get("chips_available") or []
    out += ["", "| | |", "| --- | --- |"]
    out.append(f"| Bank | {_money(team.get('bank'))} ({team.get('bank_source')}) |")
    out.append(
        f"| Free transfers | {team.get('free_transfers')} ({team.get('free_transfers_source')}) |"
    )
    out.append(f"| Chips available | {', '.join(chips) if chips else 'none'} |")
    out.append(
        f"| Projected XI | **{lineup.get('projected_points')}** ({lineup.get('formation')}) |"
    )
    if lineup.get("captain"):
        out.append(f"| Captain | **{lineup.get('captain')}** (vice {lineup.get('vice_captain')}) |")

    out += [
        "",
        "### Starting XI",
        "",
        "| Pos | Player | Team | Price | Proj | |",
        "| --- | --- | --- | ---: | ---: | :--: |",
    ]
    out += [_classic_row(r) for r in lineup.get("starters", [])]
    bench = lineup.get("bench", [])
    if bench:
        out += ["", "**Bench:** " + ", ".join(str(r.get("name")) for r in bench)]
    out += _flags_block(team.get("flags"))
    out += _transfers_block(team.get("top_transfers"))
    out += _notes_block(team.get("notes"))
    return out


def _draft_section(team: dict) -> list[str]:
    if not team.get("configured"):
        return ["## Draft team", "", f"_Not configured — {team.get('hint')}_", ""]
    if team.get("error"):
        return [
            "## Draft team",
            "",
            f"_Unavailable — {team.get('error')}: {team.get('detail')}_",
            "",
        ]

    league = team.get("league") or {}
    lineup = team.get("lineup") or {}
    out = [f"## {team.get('team_name') or 'Draft team'} — draft", ""]
    out.append(f"**{league.get('name')}** · gameweek **{team.get('gameweek')}**")
    out.append(
        f"Deadline **{_when(team.get('deadline'))}** · waivers "
        f"**{_when(team.get('waivers_time'))}** · trades **{_when(team.get('trades_time'))}**"
    )
    if team.get("waiver_pick"):
        out.append(f"Waiver priority **{team.get('waiver_pick')}** (1 claims first)")

    out += [
        "",
        f"### Best XI ({lineup.get('formation')}, {lineup.get('projected_points')} projected)",
        "",
        "| Pos | Player | Team | Proj |",
        "| --- | --- | --- | ---: |",
    ]
    out += [_draft_row(r) for r in lineup.get("starters", [])]
    bench = lineup.get("bench", [])
    if bench:
        out += ["", "**Bench:** " + ", ".join(str(r.get("name")) for r in bench)]
    out += _flags_block(team.get("flags"))
    out += _waivers_block(team.get("waivers"))
    out += _trades_block(team.get("trade_ideas"))
    out += _notes_block(team.get("notes"))
    return out


def to_markdown(digest: dict) -> str:
    """Render a whole digest (both teams) as one Markdown document."""
    horizon = digest.get("horizon")
    sub = "A next-deadline snapshot of every team you run."
    if horizon:
        sub += f" Fixtures rated over the next {horizon} gameweeks."
    lines = ["# FPL gameweek digest", "", f"_{sub}_", ""]
    if digest.get("generated_at"):
        lines += [f"_Generated {_when(digest.get('generated_at'))}._", ""]

    teams = digest.get("teams") or {}
    for key, section in (("classic", _classic_section), ("draft", _draft_section)):
        team = teams.get(key)
        if team is None:
            continue
        if lines and lines[-1] != "":
            lines.append("")
        lines += ["---", ""]
        lines += section(team)
    return "\n".join(lines).rstrip() + "\n"
