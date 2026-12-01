---
name: FPL Team
description: Use when reviewing your FPL squad, choosing a lineup, picking a captain, or planning transfers within budget
---

# Managing the team

A repeatable routine for a gameweek review. Adapt it - you do not have to run
every step every time.

## 1. Set the scene

- `fpl_status` - current and next gameweek, and the deadline. Say both.
- `fpl_gameweek_digest` - a single snapshot for every team you run (this classic
  one *and* your draft team): the XI, projection, flags and the top moves. Use it
  as the fast path, then drill into the tools below for the detail.
- If no entry id is configured, tell the user how to set it (`FPL_ENTRY_ID` or
  `config.toml`) or find it with `scripts/find_entry.py`.
- Free transfers and bank: when the user is signed in (`fpl login`) the tools read
  the real values from the live team, marked source `live`; otherwise the bank
  still comes from the public API and the free-transfer count is an `estimate`
  reconstructed from history. Say which you are using, rather than implying a
  precise number you do not have.

## 2. See the squad

- `fpl_get_my_team` - your live, saved squad if the user is signed in
  (`fpl login`): the 15 you have actually set for the next gameweek, with real
  bank, free transfers and chips. On deadline day this is the source of truth; if
  it reports `configured: false`, fall back to the tools below and say the
  picture is as of your last completed gameweek.
- `fpl_analyze_my_squad` - the headline: best XI, formation, projected points,
  captain, flagged players, price changes, and notes. It reports `squad_source`
  (`my-team` = live, `picks` = last completed gameweek).
- `fpl_get_squad` - full detail if you need a specific player's numbers.

## 3. Set the XI

- `fpl_optimize_lineup` - best valid XI, bench order, captain and vice.
- Sanity-check it against the eye: is a starter a rotation risk or a doubt?
  A name the model loves but who is minutes-risk should be called out.

## 4. Plan transfers

- `fpl_suggest_transfers` - ranked one-for-one swaps within the bank, with a
  `worth_a_hit` flag and the reason for each move.
- Then reason about it:
  - Prefer **one well-reasoned move** over a scattergun of hits.
  - A -4 is worth it when the gain clears the hit over the next couple of
    gameweeks, or when the move is a genuine long-term fix.
  - Watch the **free-transfer count** and the **bank**; a move that leaves no
    money for next week may not be worth it. Free transfers are `live` when the
    user is signed in (`fpl login`), else `manual` if recorded, else an estimate
    - say which.
  - Check **fixtures**: a good player with a brutal run is not a good buy now.

## 5. Bring in a second opinion

- `fpl_fixture_difficulty` for the run of games around each candidate. The
  difficulty is **our own model** (results, recent form and xG, adjusted for
  venue), not FPL's 1-5 FDR; `fpl_difficulty` is FPL's number for comparison.
  Trust ours, and say where they disagree.
- `fpl_fixture_ticker` to compare every team's run at once - find the clubs with
  the easy games before you shop.
- `fpl_league_strength` for the ratings behind the difficulty (position, form,
  attack, defence, strength), useful for arguing a call.
- `fpl_team_form` / `fpl_football_data_table` for independent xG and shots.
- `fpl_understat_players` for xG/xA/xGI per player, when it returns data.

## Output

Give the user:

1. **The headline** - this week's XI and captain in one or two lines.
2. **The call** - the transfer you would make, or "hold", with the reason.
3. **The alternatives** - one or two, and what would change your mind.
4. **The caveats** - anything uncertain (fitness, minutes, estimates).

Keep it short and specific to their team.
