"""FPL authentication: the PingOne OIDC token dance.

FPL retired the old ``users.premierleague.com`` cookie login. The game now signs
you in through PingOne OIDC at ``account.premierleague.com/as`` and calls the API
with an ``X-API-Authorization: Bearer <access_token>`` header (a cookie alone no
longer authenticates anything).

Access tokens are short-lived, so the durable credential is the **refresh
token** the browser keeps in ``localStorage`` (key ``oidc.user:...``). ``fpl
login`` captures one; here we exchange it for an access token at the token
endpoint and persist whatever the server hands back.

Two things worth knowing about PingOne:

* it **rotates the refresh token on every exchange** - the value you gave us is
  spent, so we must save the new one or the next call fails; and
* the login page is behind Cloudflare and will not accept a headless client, so
  getting the *first* refresh token is a browser job (see :mod:`fpl_assistant.login`).

Nothing here writes to the FPL API - this is authentication for reads.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from . import keychain
from .config import home_dir, load_settings

# The public FPL web client. Overridable if FPL reshuffles its OIDC setup.
AUTHORITY = os.environ.get("FPL_OIDC_AUTHORITY", "https://account.premierleague.com/as")
CLIENT_ID = os.environ.get("FPL_OIDC_CLIENT_ID", "bfcbaf69-aade-4c1b-8f00-c1cb8a193030")
TOKEN_URL = os.environ.get("FPL_TOKEN_URL", f"{AUTHORITY}/token")

# Keychain item holding the tokens JSON (preferred over the disk file).
TOKEN_ACCOUNT = "tokens"

# The header the FPL API reads. It is not the standard Authorization header.
AUTH_HEADER = "X-API-Authorization"

# Refresh a little before the token actually expires.
EXPIRY_SKEW = 60


class AuthNotConfigured(RuntimeError):
    """No refresh token is available: the user has not run `fpl login`."""


class AuthExpired(RuntimeError):
    """The refresh token was rejected - it expired or was revoked. Log in again."""


@dataclass
class Tokens:
    access_token: str = ""
    refresh_token: str | None = None
    expires_at: float = 0.0
    id_token: str | None = None

    def valid(self, skew: int = EXPIRY_SKEW) -> bool:
        return bool(self.access_token) and time.time() < (self.expires_at - skew)

    def as_dict(self) -> dict:
        return asdict(self)


def tokens_path() -> Path:
    return home_dir() / "tokens.json"


def _token_sources():
    """The raw stored token JSON, Keychain first, then the legacy file."""
    yield keychain.get(TOKEN_ACCOUNT)
    path = tokens_path()
    if path.exists():
        try:
            yield path.read_text("utf-8")
        except OSError:
            return


def load_tokens() -> Tokens | None:
    for raw in _token_sources():
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue  # a truncated or corrupt item; try the next source
        return Tokens(
            access_token=data.get("access_token") or "",
            refresh_token=data.get("refresh_token") or None,
            expires_at=float(data.get("expires_at") or 0.0),
            id_token=data.get("id_token") or None,
        )
    return None


def save_tokens(tokens: Tokens) -> None:
    """Persist the tokens, preferring the Keychain over a plaintext file.

    The ``id_token`` is not stored: nothing reads it, and at a few kilobytes it
    dominates the payload, which we keep small enough for ``security -i``.
    """
    payload = json.dumps(
        {
            "access_token": tokens.access_token,
            "refresh_token": tokens.refresh_token,
            "expires_at": tokens.expires_at,
        }
    )
    if keychain.set(TOKEN_ACCOUNT, payload) and keychain.get(TOKEN_ACCOUNT) == payload:
        try:
            tokens_path().unlink()  # never leave a plaintext copy behind
        except (FileNotFoundError, OSError):
            pass
        return
    path = tokens_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload, "utf-8")
    try:
        path.chmod(0o600)  # a credential: owner-only
    except OSError:
        pass


def clear_tokens() -> None:
    keychain.delete(TOKEN_ACCOUNT)
    try:
        tokens_path().unlink()
    except FileNotFoundError:
        pass


def stored_refresh_token() -> str | None:
    """The refresh token to exchange: the rotated one we saved, else the seed."""
    tokens = load_tokens()
    if tokens and tokens.refresh_token:
        return tokens.refresh_token
    return load_settings().refresh_token


def configured() -> bool:
    """True if we have something to authenticate with (or a live access token)."""
    tokens = load_tokens()
    if tokens and (tokens.access_token or tokens.refresh_token):
        return True
    return bool(load_settings().refresh_token)


async def refresh_access_token(refresh_token: str) -> Tokens:
    """Exchange a refresh token for a fresh access token (and save the rotation)."""
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as client:
        response = await client.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": CLIENT_ID,
                "refresh_token": refresh_token,
            },
            headers={"Accept": "application/json"},
        )
    if response.status_code >= 400:
        detail = _error_detail(response)
        if response.status_code in (400, 401, 403):
            raise AuthExpired(f"FPL rejected the refresh token: {detail}")
        raise AuthExpired(f"FPL token endpoint error {response.status_code}: {detail}")

    try:
        payload = response.json()
    except ValueError as exc:
        raise AuthExpired(f"FPL token endpoint returned non-JSON: {exc}") from exc

    access = payload.get("access_token")
    if not access:
        raise AuthExpired(f"FPL token endpoint returned no access_token: {payload}")

    expires_in = payload.get("expires_in")
    expires_at = time.time() + float(expires_in) if expires_in else time.time() + 1800
    tokens = Tokens(
        access_token=access,
        # PingOne usually rotates; keep the previous one if it did not.
        refresh_token=payload.get("refresh_token") or refresh_token,
        expires_at=expires_at,
        id_token=payload.get("id_token"),
    )
    save_tokens(tokens)
    return tokens


def _error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    return body.get("error_description") or body.get("error") or str(body)


async def access_token(*, force: bool = False) -> str:
    """A valid access token, refreshing from the stored refresh token if needed."""
    tokens = load_tokens()
    if tokens and tokens.valid() and not force:
        return tokens.access_token

    refresh_token = stored_refresh_token()
    if not refresh_token:
        raise AuthNotConfigured("No FPL refresh token. Run `fpl login` first.")
    return (await refresh_access_token(refresh_token)).access_token


def _storage() -> str:
    """Where the tokens live: the Keychain, the legacy plaintext file, or nowhere."""
    if keychain.get(TOKEN_ACCOUNT):
        return "keychain"
    if tokens_path().exists():
        return "file"
    return "none"


def status() -> dict:
    """A human-readable view of the stored credential (never prints the secrets)."""
    tokens = load_tokens()
    refresh = stored_refresh_token()
    info: dict = {
        "configured": configured(),
        "keychain_available": keychain.available(),
        "storage": _storage(),
        "tokens_file": str(tokens_path()),
        "has_refresh_token": bool(refresh),
        "has_access_token": bool(tokens and tokens.access_token),
        "access_token_valid": bool(tokens and tokens.valid()),
        "authority": AUTHORITY,
        "client_id": CLIENT_ID,
    }
    if tokens and tokens.expires_at:
        info["access_token_expires_in_seconds"] = max(0, int(tokens.expires_at - time.time()))
    return info


__all__ = [
    "AUTH_HEADER",
    "AuthExpired",
    "AuthNotConfigured",
    "Tokens",
    "access_token",
    "clear_tokens",
    "configured",
    "load_tokens",
    "refresh_access_token",
    "save_tokens",
    "status",
    "stored_refresh_token",
    "tokens_path",
]
