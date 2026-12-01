---
name: FPL Scout
description: Use when gathering injury/team news, scout reports, press conferences, or a second statistical opinion on players and teams
---

# Scouting and second opinions

Use this when the question is about *information* rather than squad mechanics:
who is fit, who is in form, whose underlying numbers are good, what the scout
is saying.

## FPL's own scout fields

- `fpl_scout_report` with a list of players - returns each player's status,
  `news`, `chance_of_playing`, `scout_risks` and `scout_news_link`.
- Follow the `scout_news_link` with `fpl_fetch_page` for the full scout write-up.

## Club team news and injuries

- `fpl_team_news` - Fantasy Football Scout's rolling Team News round-up, split
  into one block per club (`team`, `team_short`, `summary`) plus a `key_updates`
  digest. The fastest read on fit/doubt/rotation across the league; it carries
  `source_url` and `fetched_at`, so say *when* the news is from.
- `fpl_api_football_injuries` - a structured injury list (player, injury type,
  reason) for the Premier League. Needs a free API-Football key (`fpl api-key`);
  without one it returns `configured: false`, so fall back to `fpl_team_news`.
- Both are *today's* truth, not a guarantee. The FPL flag can lag the presser and
  vice versa: when they disagree, lead with the newest, most direct source (the
  manager's own words) and flag the conflict rather than picking silently.

## The wider web

- Search the web for the latest on a player (team news, press conferences,
  rotation) - the agent can use web search directly.
- `fpl_fetch_page` any promising URL to read it as clean text.
- Prefer the most recent, most official source (club press conference, the
  manager's own words) over aggregators.
- Anything you learn this way is *today's* truth - say when you found it, and
  treat it as a reason to re-check rather than a certainty.

## A second statistical opinion

- `fpl_league_strength` - our own team ratings: table position, form, attack,
  defence and overall strength, built from results and xG. Use it to judge
  whether a team is actually good or just riding variance.
- `fpl_fixture_ticker` and `fpl_fixture_difficulty` - our own fixture difficulty
  (results + form + xG). The ticker ranks every team's run; the per-team view
  splits it into attack/defence difficulty.
- `fpl_football_data_table` and `fpl_team_form` - independent team strength:
  points, goals, xG for/against, shots on target and recent form from
  football-data.co.uk. Good for "is this team actually good, or just lucky?"
- `fpl_understat_players` / `fpl_understat_teams` - Understat xG/xA/xGI. This is
  a best-effort source and may return an empty result; if it does, carry on with
  the FPL API's own expected stats and say the source was unavailable.

## Turning it into advice

- Cross-check two sources before you commit: FPL expected stats **and**
  football-data xG, or a scout line **and** a fixture-difficulty read.
- Translate numbers into a call: "xGI/90 of 0.7 on easy fixtures" -> "buy";
  "great points but xG well below his goals" -> "regression risk, don't overpay".
- Always tie it back to the user's team: is this player an upgrade on someone
  they own, within budget?
