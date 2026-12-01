from __future__ import annotations

from fpl_assistant.scout import html_to_text
from fpl_assistant.understat import _extract, best_name_match


def test_extract_decodes_understat_blob():
    blob = r"[{\x22xG\x22: \x221.5\x22, \x22player_name\x22: \x22M. Salah\x22}]"
    html = "<script>var playersData = JSON.parse('" + blob + "');</script>"
    data = _extract(html, "playersData")
    assert data == [{"xG": "1.5", "player_name": "M. Salah"}]


def test_extract_missing_returns_none():
    assert _extract("<html></html>", "playersData") is None


def test_best_name_match_prefers_surname():
    name, ratio = best_name_match("Salah", ["E. Haaland", "M. Salah", "B. Saka"])
    assert name == "M. Salah"
    assert ratio >= 0.85


def test_html_to_text_strips_scripts_and_keeps_blocks():
    html = (
        "<html><head><title>ignore</title></head>"
        "<body><script>bad()</script>"
        "<p>Hello <b>world</b></p><div>Second line</div></body></html>"
    )
    text = html_to_text(html)
    assert "Hello world" in text
    assert "Second line" in text
    assert "bad()" not in text
    assert "ignore" not in text
