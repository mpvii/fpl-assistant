---
name: FPL Draft
description: Use when managing an FPL Draft team - setting the draft XI, working the waiver wire, or proposing/accepting trades with other managers
---

# Managing a draft team

FPL Draft is a **separate game** from the classic one, with its own public API
and its own tools (`fpl_draft_*`). The important differences:

- **Unique ownership.** Every player is held by exactly one manager. The rest
  are free agents (the waiver pool). So "buy" means claim, and "sell" means drop
  or trade - there is no market to buy into.
- **No prices and no captain.** A squad is a fixed **2 GKP / 5 DEF / 5 MID /
  3 FWD** (15), the XI is 11 with 4 bench and autosubs.
- **Trades preserve positions.** A MID can only leave a squad if a MID arrives -
  the position counts on each side must match, because every squad sits exactly
  on the 2/5/5/3 limit. A same-position 1-for-1 is therefore *zero-sum on raw
  projection*: the realistic, winnable trades take a player who is **spare for
  the other manager** (deep where you are short).
- **Waivers and free agency.** Dropped players run on waivers at the weekly
  time, ordered by `waiver_pick`; after that, free agents are first-come.
- Every tool is **read-only**. You recommend; the user acts on the site.

## 1. Set the scene

- `fpl_draft_status` - league name/format, your rank and waiver priority, and
  the next gameweek's **deadline, waivers time and trades time** (they differ).
  State the deadline you are working to.
- `fpl_gameweek_digest` - one snapshot across every team you run (classic *and*
  draft): the XI, projection, flags, waiver calls and trade ideas in a single
  call. Handy as the fast path before drilling into the `fpl_draft_*` tools.
- If it errors, the draft league is not configured: set `FPL_DRAFT_LEAGUE_ID` and
  `FPL_DRAFT_ENTRY_ID` (or `draft_league_id` / `draft_entry_id` / `draft_team` in
  `config.toml`). The league id is the number in `.../league/<ID>/standings`.

## 2. Your squad and XI

- `fpl_draft_my_squad` - your XV with each player's projection, grouped by
  position, plus your best XI and bench.
- `fpl_draft_lineup` - the best valid XI and bench order (no captain). Draft
  formations are the classic ones: 1 GK + 3-5 DEF, 2-5 MID, 1-3 FWD.
- Projection is **FPL expected points x OUR fixture difficulty + form** (the same
  model as the classic tools) - trust it over FPL's laggy FDR, and say when a
  model favourite is a minutes risk.

## 3. The waiver wire

- `fpl_draft_waivers` - same-position claims (best free agent in, your weakest at
  that position out) ranked by the gain to your best XI. `xi_gain` 0.0 means it
  only strengthens the bench.
- `fpl_draft_free_agents` - the best unowned players, filterable by `position`
  and `min_minutes` (default 0; set ~270 to hide small samples).
- Priority matters: `waiver_pick` 1 claims first, and the number improves as you
  pass. If your pick is low, weigh that against waiting.

## 4. Trades

- `fpl_draft_trades` - position-legal 1-for-1s that lift your XI, each with the
  **partner's own projected delta** (`their_xi_gain`) and a `fairness` label:
  - `win-win` / `no worse off for them` - the honest, winnable ones (you are
    taking a player who is spare for them). Lead with these.
  - `slight cost to them - needs a pitch` / `ask - they lose value` - only send
    if the pitch (fixtures, form, a profile they want) genuinely covers it.
- The tool also lists any **live offers involving you** (`active_trades_involving_you`),
  with direction and the players each way. Check `state` and `event`: a stale
  offer may reference players you have since moved on.
- `fpl_draft_rosters` - every manager's squad, so you can see who owns whom and
  who is genuinely deep before you propose.

## 5. Ground it in news

Draft still lives and dies on minutes. Use the scout tools - `fpl_team_news`,
`fpl_scout_report`, `fpl_api_football_injuries`, `fpl_fetch_page` - before you
advise on a flagged player or claim someone coming back from injury.

## How to answer

- Name the gameweek and the deadline. Recommend, don't gamble: a primary move and
  one alternative, and what would change your mind.
- For a trade, say plainly who wins on the model (your gain and their gain) and
  give the one-line pitch you would actually send. Don't dress up a trade that
  costs the other manager - flag it as an ask.
- For a waiver, respect position legality: every add is a same-position drop.
- Keep it tight and human. One clear move beats a wall of numbers.
