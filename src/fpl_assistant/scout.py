"""Scouting: the FPL scout fields plus readable text from any web page.

Two parts:

* :func:`scout_report` pulls the FPL API's own scout fields (``scout_risks``,
  ``news``, ``scout_news_link``) for one or more players.
* :func:`fetch_page_text` fetches an arbitrary URL and returns cleaned,
  readable text - for scout articles, club press conferences or injury news the
  agent finds with web search. It strips tags and scripts and caps the output.
"""

from __future__ import annotations

from html.parser import HTMLParser

from .http import HttpClient

_SKIP_TAGS = {"script", "style", "noscript", "svg", "head", "nav", "footer"}
_BLOCK_TAGS = {"p", "div", "li", "h1", "h2", "h3", "h4", "br", "tr", "section", "article"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [line.strip() for line in raw.splitlines()]
        return "\n".join(line for line in lines if line)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    return parser.text()


def scout_report(player: dict) -> dict:
    """Assemble the scout-oriented view of a single flattened player."""
    return {
        "id": player.get("id"),
        "name": player.get("name"),
        "team": player.get("team_short"),
        "position": player.get("position"),
        "price": player.get("price"),
        "status": player.get("status"),
        "news": player.get("news"),
        "chance_of_playing": player.get("chance_of_playing"),
        "scout_risks": player.get("scout_risks"),
        "scout_news_link": player.get("scout_news_link"),
        "form": player.get("form"),
        "xgi90": player.get("xgi90"),
        "selected_by_percent": player.get("selected_by_percent"),
    }


async def fetch_page_text(url: str, max_chars: int = 8000) -> dict:
    """Fetch a URL and return cleaned readable text, capped at ``max_chars``."""
    html = await HttpClient().get_text(url, ttl=1800)
    text = html_to_text(html)
    truncated = len(text) > max_chars
    return {
        "url": url,
        "characters": len(text),
        "truncated": truncated,
        "text": text[:max_chars],
    }


__all__ = ["scout_report", "fetch_page_text", "html_to_text"]
