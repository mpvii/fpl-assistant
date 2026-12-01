"""Sign in to FPL by driving a real browser.

PingOne's login page sits behind Cloudflare and rejects headless clients, so the
only reliable way to get the *first* refresh token is to let a human log in the
way they normally would. ``fpl login`` opens a browser, waits for the FPL app to
store its OIDC session in ``localStorage`` (key ``oidc.user:...``), and lifts the
``refresh_token`` out of it. From then on :mod:`fpl_assistant.auth` keeps it
fresh - this module is only needed to establish the credential.

You need Playwright and a browser::

    uv sync --extra login
    uv run playwright install chromium

Capture the (possibly rotating) token elsewhere; we never see or store the
password, and nothing here touches the FPL API's write endpoints.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable

from . import auth

FPL_URL = "https://fantasy.premierleague.com/"
OIDC_KEY_PREFIX = "oidc.user:"

# Read the first oidc.user:* entry out of the page's localStorage.
_READ_OIDC = """
() => {
  const key = Object.keys(localStorage).find(k => k.startsWith('oidc.user:'));
  return key ? localStorage.getItem(key) : null;
}
"""


class PlaywrightMissing(RuntimeError):
    """Playwright (or its browser) is not installed."""


def _require_sync_playwright():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise PlaywrightMissing(
            "Playwright is not installed. Run:\n"
            "  uv sync --extra login\n"
            "  uv run playwright install chromium"
        ) from exc
    return sync_playwright


def capture_oidc_session(
    *,
    timeout: float = 300.0,
    headless: bool = False,
    url: str = FPL_URL,
    echo: Callable[[str], None] = print,
) -> dict:
    """Open a browser, wait for the user to sign in, and return the OIDC user data.

    Polls ``localStorage`` until the FPL app has written its ``oidc.user:...``
    entry (which only happens once the login redirect completes). Raises
    :class:`TimeoutError` if it does not appear in ``timeout`` seconds.
    """
    sync_playwright = _require_sync_playwright()
    echo("Opening a browser - log in to Fantasy Premier League as usual.")
    echo("(This window is just for login; it closes itself once you are in.)")

    raw: str | None = None
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=headless)
        except Exception as exc:  # noqa: BLE001 - surface a helpful install hint
            raise PlaywrightMissing(
                "Could not launch Chromium. Install it with:\n  uv run playwright install chromium"
            ) from exc
        try:
            context = browser.new_context()
            page = context.new_page()
            page.goto(url)
            deadline = time.time() + timeout
            while time.time() < deadline:
                if "fantasy.premierleague.com" in page.url:
                    try:
                        raw = page.evaluate(_READ_OIDC)
                    except Exception:  # noqa: BLE001 - navigation race; retry
                        raw = None
                if raw:
                    break
                page.wait_for_timeout(2000)
        finally:
            browser.close()

    if not raw:
        raise TimeoutError(
            f"No FPL session appeared within {int(timeout)}s. "
            "Make sure you complete the login in the browser window."
        )
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Could not parse the FPL session from the browser: {exc}") from exc


def run_login(
    *,
    timeout: float = 300.0,
    headless: bool = False,
    echo: Callable[[str], None] = print,
) -> dict:
    """Capture the refresh token and persist it, ready for :mod:`fpl_assistant.auth`.

    Returns a small summary (never the tokens themselves).
    """
    session = capture_oidc_session(timeout=timeout, headless=headless, echo=echo)
    refresh_token = session.get("refresh_token")
    if not refresh_token:
        raise RuntimeError(
            "Signed in, but no refresh_token was stored. FPL may have withheld "
            "offline access; try again, or paste one with the manual method."
        )

    tokens = auth.Tokens(
        access_token=session.get("access_token") or "",
        refresh_token=refresh_token,
        expires_at=float(session.get("expires_at") or 0.0),
        id_token=session.get("id_token"),
    )
    auth.save_tokens(tokens)

    profile = session.get("profile") or {}
    email = profile.get("email")
    echo(f"Signed in as {email}." if email else "Signed in.")
    echo(f"Saved FPL tokens to {auth.tokens_path()} (mode 600).")
    return {
        "signed_in": True,
        "tokens_file": str(auth.tokens_path()),
        "scope": session.get("scope"),
        "expires_at": session.get("expires_at"),
    }


__all__ = ["PlaywrightMissing", "capture_oidc_session", "run_login"]
