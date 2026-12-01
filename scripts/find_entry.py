#!/usr/bin/env python
"""Find your FPL entry (team) id from a mini-league you are in.

Your entry id is the number in your team URL:
    https://fantasy.premierleague.com/entry/<ID>/event/13

If you do not have it handy, find a mini-league you are in, copy its id from
its URL (``/leagues/<ID>/standings/c``), then:

    uv run scripts/find_entry.py --league 123456 --name "team or manager name"

It pages through the standings and prints any matching team/manager names with
their entry ids.
"""

from __future__ import annotations

import argparse
import asyncio

from fpl_assistant.fpl import league_standings


async def search(league_id: int, query: str, max_pages: int = 10) -> None:
    q = query.lower()
    found = 0
    for page in range(1, max_pages + 1):
        data = await league_standings(league_id, page)
        standings = data.get("standings", {})
        results = standings.get("results", [])
        if not results:
            break
        for row in results:
            entry_name = (row.get("entry_name", "") or "").lower()
            player_name = (row.get("player_name", "") or "").lower()
            if q in entry_name or q in player_name:
                print(
                    f"entry_id={row.get('entry')}  rank={row.get('rank')}  "
                    f"team={row.get('entry_name')!r}  manager={row.get('player_name')!r}"
                )
                found += 1
        if not standings.get("has_next"):
            break

    if not found:
        print(
            f"No team/manager matching {query!r} in league {league_id} "
            f"(searched pages 1-{max_pages})."
        )
        print("Tip: your team name may differ, or the league may be private.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Find an FPL entry id in a mini-league")
    parser.add_argument("--league", type=int, required=True, help="Classic mini-league id")
    parser.add_argument("--name", required=True, help="Your team or manager name (substring)")
    parser.add_argument("--max-pages", type=int, default=10, dest="max_pages")
    args = parser.parse_args()
    asyncio.run(search(args.league, args.name, args.max_pages))


if __name__ == "__main__":
    main()
