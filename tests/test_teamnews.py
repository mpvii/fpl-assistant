from __future__ import annotations

from fpl_assistant.teamnews import (
    api_football_injuries,
    parse_api_football,
    parse_rss,
    parse_scout_team_news,
    resolve_team,
)

# A trimmed copy of the shape Fantasy Football Scout actually serves: an
# <article> whose sections are <h2> headings, with the clubs in upper case and a
# "KEY ... INJURY UPDATES" digest before the per-club presser write-ups.
ARTICLE = """
<html><body>
<article>
  <h2>FPL Gameweek 13 team news: Monday's live injury updates</h2>
  <h2>KEY GAMEWEEK 13 INJURY UPDATES FROM MONDAY</h2>
  <ul>
    <li>Manchester United : Maguire banned, Mazraoui ill</li>
    <li>Ipswich Town : No injury concerns</li>
  </ul>
  <h2>PRESS CONFERENCE TIMES</h2>
  <p>Seven managers face the media on Monday.</p>
  <h2>MANCHESTER UNITED</h2>
  <p>Harry Maguire is suspended. Noussair Mazraoui is ill.</p>
  <h2>IPSWICH TOWN</h2>
  <p>Everyone has come through Gameweek 12 unscathed.</p>
</article>
</body></html>
"""

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item>
    <title>FPL General's Gameweek 13 team reveal</title>
    <link>https://www.fantasyfootballscout.co.uk/2026/11/30/general-gw13</link>
    <pubDate>Mon, 30 Nov 2026 12:00:00 +0000</pubDate>
  </item>
  <item>
    <title>FPL Gameweek 13 team news: Monday's live injury updates</title>
    <link>https://www.fantasyfootballscout.co.uk/2026/11/30/gw13-team-news</link>
    <pubDate>Mon, 30 Nov 2026 09:00:00 +0000</pubDate>
  </item>
</channel></rss>
"""

INJURIES = {
    "get": "injuries",
    "results": 2,
    "errors": [],
    "response": [
        {
            "player": {
                "id": 1,
                "name": "Harry Maguire",
                "type": "Missing Fixture",
                "reason": "Suspended",
            },
            "team": {"id": 33, "name": "Manchester United"},
            "fixture": {"id": 900, "date": "2026-12-02T20:15:00+00:00"},
        },
        {
            "player": {
                "id": 2,
                "name": "Enzo Le Fee",
                "type": "Questionable",
                "reason": "Muscle Injury",
            },
            "team": {"id": 71, "name": "Sunderland"},
            "fixture": {"id": 901, "date": "2026-12-03T19:30:00+00:00"},
        },
    ],
}


def test_parse_scout_team_news_splits_clubs_and_skips_meta():
    result = parse_scout_team_news(ARTICLE, url="https://example/gw13", fetched_at="now")
    assert result["title"] == "FPL Gameweek 13 team news: Monday's live injury updates"
    assert result["gameweek"] == 13
    assert result["source_url"] == "https://example/gw13"
    assert [c["team_short"] for c in result["clubs"]] == ["MUN", "IPS"]
    mun = result["clubs"][0]
    assert mun["team"] == "Manchester United"
    assert "Maguire is suspended" in mun["summary"]
    # The title and PRESS CONFERENCE TIMES headings must not become clubs.
    assert result["clubs_reported"] == 2


def test_parse_scout_team_news_reads_key_updates():
    result = parse_scout_team_news(ARTICLE)
    assert result["key_updates"] == [
        {"team": "Manchester United", "note": "Maguire banned, Mazraoui ill"},
        {"team": "Ipswich Town", "note": "No injury concerns"},
    ]


def test_resolve_team_aliases_and_unknowns():
    assert resolve_team("MANCHESTER UNITED") == "MUN"
    assert resolve_team("NOTTINGHAM FOREST") == "NFO"
    assert resolve_team("Nott'm Forest") is None  # not an alias; no teams to fuzz against
    assert resolve_team("Real Madrid") is None


def test_resolve_team_fuzzy_matches_against_fpl_names():
    teams = [{"name": "Some Long Name FC", "short_name": "XYZ"}]
    assert resolve_team("Some Long Name", teams) == "XYZ"


def test_parse_rss_reads_items_and_finds_team_news():
    items = parse_rss(FEED)
    assert len(items) == 2
    assert items[1]["published"] == "Mon, 30 Nov 2026 09:00:00 +0000"
    team_news = [i for i in items if "team news" in i["title"].lower()]
    assert [i["link"] for i in team_news] == [
        "https://www.fantasyfootballscout.co.uk/2026/11/30/gw13-team-news"
    ]


def test_parse_rss_tolerates_garbage():
    assert parse_rss("<not-xml") == []


def test_parse_api_football_flattens_rows():
    rows = parse_api_football(INJURIES)
    assert rows[0]["player"] == "Harry Maguire"
    assert rows[0]["team"] == "Manchester United"
    assert rows[0]["type"] == "Missing Fixture"
    assert rows[0]["reason"] == "Suspended"
    assert rows[1]["fixture_date"] == "2026-12-03T19:30:00+00:00"


async def test_api_football_injuries_without_key(monkeypatch):
    monkeypatch.delenv("FPL_API_FOOTBALL_KEY", raising=False)
    result = await api_football_injuries()
    assert result["configured"] is False
    assert "api-football.com" in result["hint"]
