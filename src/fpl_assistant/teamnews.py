"""Team news and injuries from the community web sources.

Two providers, both best-effort:

* :func:`scout_team_news` reads Fantasy Football Scout's rolling *Team News*
  article - the community-standard digest of every Premier League manager's
  pre-deadline press conference - and splits it into one block per club. The
  latest article is discovered from the site's RSS feed, so no key is needed.
* :func:`api_football_injuries` reads the structured ``/injuries`` feed from
  API-Football (api-sports.io). It needs a key (``FPL_API_FOOTBALL_KEY`` or the
  macOS Keychain, item ``api-football``) and reports ``configured: false`` when
  there is none.

Both degrade to an empty, clearly-labelled result on any change or failure, and
always carry the source URL and a fetched-at timestamp so the agent can cite the
source rather than restate it. We keep short summaries plus a link - never a bulk
copy of someone else's article.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from difflib import SequenceMatcher
from html import unescape
from typing import Any

from .config import load_settings
from .http import FetchError, HttpClient

FFS_BASE = "https://www.fantasyfootballscout.co.uk"
FFS_FEED = f"{FFS_BASE}/feed/"
API_FOOTBALL_BASE = "https://v3.football.api-sports.io"
API_FOOTBALL_KEY_ENV = "FPL_API_FOOTBALL_KEY"
API_FOOTBALL_KEY_ACCOUNT = "api-football"
API_FOOTBALL_LEAGUE = 39  # Premier League

# Team news moves fastest in the final hours before a deadline; a short TTL keeps
# us current without hammering someone else's site.
_TTL = 1800

_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
_H1 = re.compile(r"(?is)<h1[^>]*>(.*?)</h1>")
_H2 = re.compile(r"(?is)<h2[^>]*>(.*?)</h2>")
_PARA = re.compile(r"(?is)<p[^>]*>(.*?)</p>")
_ITEM = re.compile(r"(?is)<li[^>]*>(.*?)</li>")
_ARTICLE = re.compile(r"(?is)<article[^>]*>(.*?)</article>")
_TEAM_NEWS_RE = re.compile(r"team news|injury updates", re.I)

# Headings that are not clubs: the article title and its meta sections.
_META = ("GAMEWEEK", "PRESS CONFERENCE", "INJURY UPDATES", "TEAM NEWS")

# FFScout writes clubs in full ("NOTTINGHAM FOREST"); FPL uses short names
# ("Nott'm Forest"). Map the full names to FPL's short code so a presser lines up
# with the squad without the agent having to guess.
_FULL_TO_SHORT = {
    "Arsenal": "ARS",
    "Aston Villa": "AVL",
    "AFC Bournemouth": "BOU",
    "Bournemouth": "BOU",
    "Brentford": "BRE",
    "Brighton & Hove Albion": "BHA",
    "Brighton": "BHA",
    "Burnley": "BUR",
    "Chelsea": "CHE",
    "Coventry City": "COV",
    "Crystal Palace": "CRY",
    "Everton": "EVE",
    "Fulham": "FUL",
    "Hull City": "HUL",
    "Ipswich Town": "IPS",
    "Leeds United": "LEE",
    "Liverpool": "LIV",
    "Manchester City": "MCI",
    "Manchester United": "MUN",
    "Newcastle United": "NEW",
    "Nottingham Forest": "NFO",
    "Sheffield United": "SHU",
    "Sunderland": "SUN",
    "Tottenham Hotspur": "TOT",
    "West Ham United": "WHU",
    "Wolverhampton Wanderers": "WOL",
}


def _key(name: str) -> str:
    """Normalise a club name for comparison (case, punctuation, noise words)."""
    name = name.lower().replace("&", " and ")
    name = re.sub(r"[^a-z0-9 ]+", " ", name)
    name = re.sub(r"\b(and|the|fc|afc|cf)\b", " ", name)
    return _WS.sub(" ", name).strip()


_ALIAS = {_key(k): v for k, v in _FULL_TO_SHORT.items()}


def resolve_team(name: str, teams: list[dict] | None = None) -> str | None:
    """Map a club name from the web to FPL's short code, or ``None`` if unsure.

    Exact alias match first; otherwise a fuzzy match against the supplied FPL
    teams (``{"short_name", "name"}``) so promoted clubs still line up.
    """
    if not name:
        return None
    key = _key(name)
    if key in _ALIAS:
        return _ALIAS[key]
    best: str | None = None
    best_ratio = 0.0
    for team in teams or []:
        for candidate in (team.get("name"), team.get("short_name")):
            if not candidate:
                continue
            ratio = SequenceMatcher(None, key, _key(candidate)).ratio()
            if ratio > best_ratio:
                best_ratio, best = ratio, team.get("short_name")
    return best if best_ratio >= 0.8 else None


def _clean(fragment: str) -> str:
    return _WS.sub(" ", unescape(_TAG.sub(" ", fragment))).strip()


def _blocks(body: str):
    """Yield ``(heading, body)`` for each ``<h2>`` section of the article."""
    heads = [(m.start(), m.end(), _clean(m.group(1))) for m in _H2.finditer(body)]
    for i, (_, end, heading) in enumerate(heads):
        stop = heads[i + 1][0] if i + 1 < len(heads) else len(body)
        yield heading, body[end:stop]


def _is_club_heading(text: str, teams: list[dict] | None = None) -> bool:
    text = text.strip()
    if not text or len(text) > 40:
        return False
    upper = text.upper()
    if any(marker in upper for marker in _META):
        return False
    if text == upper and 1 <= len(text.split()) <= 4:
        return True
    return resolve_team(text, teams) is not None


def _section_text(segment: str, limit: int = 600) -> str | None:
    paragraphs = [p for p in (_clean(x) for x in _PARA.findall(segment)) if p]
    if paragraphs:
        return _WS.sub(" ", " ".join(paragraphs)).strip()[:limit] or None
    items = [p for p in (_clean(x) for x in _ITEM.findall(segment)) if p]
    if items:
        return _WS.sub(" ", " ".join(items)).strip()[:limit] or None
    return _clean(segment)[:limit] or None


def _parse_key_updates(segment: str) -> list[dict]:
    updates = []
    for raw in (_clean(x) for x in _ITEM.findall(segment)):
        if not raw or ":" not in raw:
            continue
        team, note = raw.split(":", 1)
        team, note = team.strip(), note.strip()
        if team and note and len(team) <= 40:
            updates.append({"team": team, "note": note})
    return updates


def _gameweek(title: str | None) -> int | None:
    if not title:
        return None
    match = re.search(r"gameweek\s+(\d+)", title, re.I)
    return int(match.group(1)) if match else None


def parse_scout_team_news(
    html: str,
    *,
    url: str | None = None,
    fetched_at: str | None = None,
    teams: list[dict] | None = None,
) -> dict:
    """Split an FFScout Team News article into a block per club (pure)."""
    article = _ARTICLE.search(html)
    body = article.group(1) if article else html
    h1 = _H1.search(body)
    h2s = _H2.findall(body)
    title = _clean(h1.group(1)) if h1 else (_clean(h2s[0]) if h2s else None)

    clubs = []
    key_updates: list[dict] = []
    for heading, segment in _blocks(body):
        upper = heading.upper()
        if "INJURY UPDATES" in upper and "GAMEWEEK" in upper and "TEAM NEWS" not in upper:
            key_updates = _parse_key_updates(segment)
            continue
        if not _is_club_heading(heading, teams):
            continue
        clubs.append(
            {
                "team": heading.title(),
                "team_short": resolve_team(heading, teams),
                "summary": _section_text(segment),
            }
        )

    return {
        "source": "Fantasy Football Scout",
        "source_url": url,
        "title": title,
        "gameweek": _gameweek(title),
        "fetched_at": fetched_at,
        "key_updates": key_updates,
        "clubs": clubs,
        "clubs_reported": len(clubs),
    }


def parse_rss(text: str) -> list[dict]:
    """Parse an RSS feed into ``{title, link, published}`` items (pure)."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    items = []
    for node in root.iter("item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        if not title or not link:
            continue
        items.append(
            {
                "title": title,
                "link": link,
                "published": (node.findtext("pubDate") or "").strip() or None,
            }
        )
    return items


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _empty_scout(fetched_at: str, note: str, url: str | None = None) -> dict:
    return {
        "source": "Fantasy Football Scout",
        "source_url": url,
        "fetched_at": fetched_at,
        "key_updates": [],
        "clubs": [],
        "clubs_reported": 0,
        "note": note,
    }


async def _latest_team_news() -> dict | None:
    feed = await HttpClient().get_text(FFS_FEED, ttl=_TTL)
    for item in parse_rss(feed):
        if _TEAM_NEWS_RE.search(item["title"]):
            return item
    return None


async def _fpl_teams() -> list[dict]:
    """FPL's team list, for a fuzzy name match. A nicety - empty on failure."""
    try:
        from . import fpl

        teams = await fpl.teams_by_id()
    except Exception:  # noqa: BLE001 - team names are optional context
        return []
    if isinstance(teams, dict):
        return list(teams.values())
    return list(teams)


async def scout_team_news(max_clubs: int | None = None) -> dict:
    """Latest club team news: managers' pressers, injuries and doubts.

    Discovers the newest FFScout Team News post via its RSS feed, then returns
    one block per club (``team``, ``team_short``, ``summary``) plus a
    ``key_updates`` digest. Always carries ``source_url`` and ``fetched_at``.
    """
    fetched_at = _now()
    try:
        item = await _latest_team_news()
    except FetchError as exc:
        return _empty_scout(fetched_at, f"Could not read the FFScout feed: {exc}")
    if item is None:
        return _empty_scout(fetched_at, "No recent Team News post in the FFScout feed.")

    try:
        html = await HttpClient().get_text(item["link"], ttl=_TTL)
    except FetchError as exc:
        return _empty_scout(fetched_at, f"Could not fetch the article: {exc}", url=item["link"])

    result = parse_scout_team_news(
        html, url=item["link"], fetched_at=fetched_at, teams=await _fpl_teams()
    )
    result["published"] = item.get("published")
    if max_clubs:
        result["clubs"] = result["clubs"][:max_clubs]
    return result


def _api_football_key() -> str | None:
    key = (os.environ.get(API_FOOTBALL_KEY_ENV) or "").strip()
    if key:
        return key
    try:
        from . import keychain

        return (keychain.get(API_FOOTBALL_KEY_ACCOUNT) or "").strip() or None
    except Exception:  # noqa: BLE001 - the Keychain is best-effort
        return None


def api_football_configured() -> bool:
    """True if an API-Football key is available (env var or macOS Keychain)."""
    return _api_football_key() is not None


def parse_api_football(payload: Any) -> list[dict]:
    """Flatten API-Football's ``/injuries`` response into simple rows (pure)."""
    if not isinstance(payload, dict):
        return []
    rows = []
    for item in payload.get("response") or []:
        if not isinstance(item, dict):
            continue
        player = item.get("player") or {}
        team = item.get("team") or {}
        fixture = item.get("fixture") or {}
        rows.append(
            {
                "player": player.get("name"),
                "team": team.get("name"),
                "team_id": team.get("id"),
                "type": player.get("type"),
                "reason": player.get("reason"),
                "fixture_date": fixture.get("date"),
            }
        )
    return rows


async def api_football_injuries(team: str | None = None, player: str | None = None) -> dict:
    """Structured injury list (player, type, reason) from API-Football.

    Needs a key; without one it returns ``configured: false`` and a hint. Optionally
    filtered by ``team`` or ``player`` (case-insensitive substring).
    """
    base: dict = {"source": "API-Football (api-sports.io)", "league": "Premier League"}
    key = _api_football_key()
    if not key:
        return {
            **base,
            "configured": False,
            "hint": (
                "No API-Football key. Get a free one at https://www.api-football.com "
                "and store it with `fpl api-key`, or set FPL_API_FOOTBALL_KEY."
            ),
        }

    season = load_settings().season()
    url = f"{API_FOOTBALL_BASE}/injuries?league={API_FOOTBALL_LEAGUE}&season={season}"
    try:
        payload = await HttpClient().get_json(url, ttl=_TTL * 6, headers={"x-apisports-key": key})
    except FetchError as exc:
        return {**base, "configured": True, "season": season, "error": str(exc)}

    errors = payload.get("errors") if isinstance(payload, dict) else None
    if errors:
        return {**base, "configured": True, "season": season, "error": errors}

    injuries = parse_api_football(payload)
    if team:
        needle = team.strip().lower()
        injuries = [i for i in injuries if needle in (i.get("team") or "").lower()]
    if player:
        needle = player.strip().lower()
        injuries = [i for i in injuries if needle in (i.get("player") or "").lower()]
    return {
        **base,
        "configured": True,
        "season": season,
        "count": len(injuries),
        "injuries": injuries,
    }


__all__ = [
    "API_FOOTBALL_KEY_ACCOUNT",
    "api_football_configured",
    "api_football_injuries",
    "parse_api_football",
    "parse_rss",
    "parse_scout_team_news",
    "resolve_team",
    "scout_team_news",
]
