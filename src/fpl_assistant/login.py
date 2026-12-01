"""Sign in to FPL by driving a real browser.

PingOne's login page sits behind Cloudflare and rejects non-headless-browser
clients, so the only reliable way to get the *first* refresh token is to have a
real browser complete the real login. ``fpl login`` opens one, clears the cookie
banner, clicks the site's own "Log in" button (so PingOne's PKCE handshake is the
genuine one), and - if you have stored your password - fills and submits the
sign-in form for you. It then waits for the FPL app to store its OIDC session in
``localStorage`` (key ``oidc.user:...``) and lifts the ``refresh_token`` out.

The password, if you use it, comes from the macOS Keychain (see
:mod:`fpl_assistant.keychain`) and is read at runtime - never written to a file
by us and never passed on a command line. The resulting refresh token is stored
in the Keychain too. Nothing here touches the FPL API's write endpoints.

You need Playwright and a browser::

    uv sync --extra login
    uv run playwright install chromium
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

from . import auth, keychain
from .config import load_settings

FPL_URL = "https://fantasy.premierleague.com/"
OIDC_KEY_PREFIX = "oidc.user:"
PASSWORD_ACCOUNT = "password"
# The account email is not a secret, but it is personal: keep it in the Keychain
# (or config `email` / FPL_EMAIL) so an unattended login can fill the username.
EMAIL_ACCOUNT = "email"

# The cookie notice overlays the page and can swallow the login click.
_COOKIE_SELECTORS = ("#onetrust-accept-btn-handler", "button:has-text('Accept all')")
# The site's own sign-in control (role=button, accessible name "Log in").
_LOGIN_NAME = re.compile(r"log\s*in", re.IGNORECASE)
_SIGNIN_NAME = re.compile(r"sign\s*in", re.IGNORECASE)

# Playwright advertises itself as automated; the sign-in page's risk check may not
# like that. Hide the obvious tell for the user's own login.
_STEALTH_JS = "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"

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


def resolve_password(
    *,
    email: str | None = None,
    echo: Callable[[str], None] = print,
    prompt: bool = True,
) -> str | None:
    """The FPL password, from the Keychain if present, else a hidden prompt.

    Returns ``None`` when nothing is available (e.g. no TTY to prompt on), in
    which case the login falls back to letting the user type it in the window.
    """
    stored = keychain.get(PASSWORD_ACCOUNT)
    if stored:
        echo("Using the FPL password from your Keychain.")
        return stored
    if not prompt:
        return None
    try:
        import getpass

        entered = getpass.getpass(f"FPL password for {email or 'your account'}: ")
    except (EOFError, KeyboardInterrupt):
        return None
    except Exception:  # noqa: BLE001 - e.g. there is no TTY to prompt on
        return None
    return entered or None


def resolve_email(
    *,
    email: str | None = None,
    echo: Callable[[str], None] = print,
) -> str | None:
    """The FPL account email: explicit, then config/``FPL_EMAIL``, then Keychain.

    Needed to fill the username for an unattended login; without it the window
    still opens, but you have to type the email yourself.
    """
    if email:
        return email.strip() or None
    configured = load_settings().email
    if configured:
        return configured
    stored = keychain.get(EMAIL_ACCOUNT)
    if stored:
        echo("Using the FPL email from your Keychain.")
        return stored
    return None


def _read_oidc(page: Any) -> str | None:
    """The raw ``oidc.user:...`` JSON, if the FPL origin has stored one yet."""
    if "fantasy.premierleague.com" not in page.url:
        return None
    try:
        return page.evaluate(_READ_OIDC)
    except Exception:  # noqa: BLE001 - navigation race or a closed page; retry
        return None


def _prepare_login(page: Any, echo: Callable[[str], None]) -> None:
    """Clear the cookie banner and click the site's "Log in" control for the user.

    Best-effort throughout: if the DOM differs, we fall back to letting the user
    do it by hand rather than failing the whole login.
    """
    try:
        page.wait_for_selector(
            "#onetrust-accept-btn-handler, button:has-text('Log in')", timeout=15000
        )
    except Exception:  # noqa: BLE001 - slow or different DOM; carry on
        pass

    for selector in _COOKIE_SELECTORS:
        try:
            button = page.query_selector(selector)
        except Exception:  # noqa: BLE001
            button = None
        if button is not None:
            try:
                button.click(timeout=2000)
                page.wait_for_timeout(500)
                break
            except Exception:  # noqa: BLE001
                pass

    if _read_oidc(page):
        return  # already signed in; nothing to click

    try:
        page.get_by_role("button", name=_LOGIN_NAME).first.click(timeout=4000)
        echo("Opened the FPL sign-in form.")
    except Exception:  # noqa: BLE001
        echo("If a 'Log in' button is showing, click it; otherwise sign in as usual.")


def _submit_password_login(
    page: Any, email: str, password: str, echo: Callable[[str], None]
) -> bool:
    """Fill the PingOne sign-in form and submit it. Best-effort."""
    try:
        page.wait_for_selector("#username", timeout=20000)
    except Exception:  # noqa: BLE001
        echo("Could not find the sign-in form; please sign in in the window.")
        return False

    try:
        page.fill("#username", email)
        page.fill("#password", password)
        try:
            page.locator("form:has(#password) button").filter(has_text=_SIGNIN_NAME).first.click(
                timeout=4000
            )
        except Exception:  # noqa: BLE001 - fall back to pressing Enter
            page.press("#password", "Enter")
        echo("Submitted the sign-in form (finish any check in the window).")
        return True
    except Exception as exc:  # noqa: BLE001
        echo(f"Could not submit the form automatically ({exc}); please sign in in the window.")
        return False


def capture_oidc_session(
    *,
    timeout: float = 300.0,
    headless: bool = False,
    url: str = FPL_URL,
    email: str | None = None,
    password: str | None = None,
    echo: Callable[[str], None] = print,
) -> dict:
    """Open a browser, drive or hand over the login, and return the OIDC user data.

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
            context.add_init_script(_STEALTH_JS)
            page = context.new_page()
            page.goto(url)
            try:
                page.bring_to_front()
            except Exception:  # noqa: BLE001
                pass
            if not headless:
                _prepare_login(page, echo)
                if email and password:
                    _submit_password_login(page, email, password, echo)

            deadline = time.time() + timeout
            while time.time() < deadline:
                if page.is_closed():
                    break
                raw = _read_oidc(page)
                if raw:
                    break
                try:
                    page.wait_for_timeout(2000)
                except Exception:  # noqa: BLE001 - window closed mid-wait
                    break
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
    email: str | None = None,
    password: str | None = None,
    prompt: bool = False,
    save_password: bool = False,
    echo: Callable[[str], None] = print,
) -> dict:
    """Capture the refresh token and persist it, ready for :mod:`fpl_assistant.auth`.

    If no ``password`` is given, one is taken from the Keychain (and, when
    ``prompt`` is set, prompted for if absent). If ``save_password`` is set and a
    password was used, it is stored in the Keychain so the next login needs
    nothing typed. The email is resolved the same way (explicit, config, then
    Keychain) and, once known, is remembered in the Keychain so a later login can
    fill both fields with no typing. Returns a small summary (never the tokens or
    the password).
    """
    email = resolve_email(email=email, echo=echo)
    password = password or resolve_password(email=email, echo=echo, prompt=prompt)

    # Save the password before the browser step, so an abandoned or blocked
    # login still leaves it stored and the next attempt needs nothing typed.
    saved_password = False
    if save_password and password:
        saved_password = keychain.set(PASSWORD_ACCOUNT, password)
        echo(
            "Password saved to the Keychain."
            if saved_password
            else "Could not save the password to the Keychain."
        )

    session = capture_oidc_session(
        timeout=timeout, headless=headless, email=email, password=password, echo=echo
    )
    refresh_token = session.get("refresh_token")
    if not refresh_token:
        raise RuntimeError(
            "Signed in, but no refresh_token was stored. FPL may have withheld "
            "offline access; try again, or run `fpl login` once more."
        )

    tokens = auth.Tokens(
        access_token=session.get("access_token") or "",
        refresh_token=refresh_token,
        expires_at=float(session.get("expires_at") or 0.0),
        id_token=session.get("id_token"),
    )
    auth.save_tokens(tokens)

    profile = session.get("profile") or {}
    account = profile.get("email") or email
    if account:
        # Remember it so the next login can fill the username unattended.
        keychain.set(EMAIL_ACCOUNT, account)
    storage = auth.status()["storage"]
    echo(f"Signed in as {account}." if account else "Signed in.")
    echo(f"Saved FPL tokens to {storage} ({auth.tokens_path()}).")
    return {
        "signed_in": True,
        "email": account,
        "storage": storage,
        "password_saved_to_keychain": saved_password,
        "scope": session.get("scope"),
        "expires_at": session.get("expires_at"),
    }


__all__ = [
    "EMAIL_ACCOUNT",
    "PlaywrightMissing",
    "capture_oidc_session",
    "resolve_email",
    "resolve_password",
    "run_login",
]
