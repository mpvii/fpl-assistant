"""Authentication: config, the token exchange/rotation, and the authed HTTP path.

No network and no browser here - the OIDC token endpoint and the HTTP client are
faked, and the pure reshape is fed a synthetic payload with the field names FPL
actually uses.
"""

from __future__ import annotations

from fpl_assistant import analyze, auth, http, keychain, login, mcp_server
from fpl_assistant.config import load_settings
from fpl_assistant.fpl import my_team_view

BOOT = {
    "elements": [
        {
            "id": 10,
            "team": 1,
            "element_type": 1,
            "web_name": "Keeper",
            "now_cost": 45,
            "status": "a",
            "ep_next": "4.0",
        },
        {
            "id": 11,
            "team": 2,
            "element_type": 3,
            "web_name": "Striker",
            "now_cost": 80,
            "status": "a",
            "ep_next": "6.0",
        },
    ],
    "teams": [
        {"id": 1, "name": "Arsenal", "short_name": "ARS"},
        {"id": 2, "name": "Chelsea", "short_name": "CHE"},
    ],
    "events": [
        {"id": 12, "is_current": True, "is_next": False, "finished": True},
        {"id": 13, "is_current": False, "is_next": True, "finished": False},
    ],
}

MY_TEAM = {
    "picks": [
        {
            "element": 10,
            "position": 1,
            "multiplier": 1,
            "is_captain": False,
            "is_vice_captain": False,
            "purchase_price": 45,
            "selling_price": 45,
        },
        {
            "element": 11,
            "position": 2,
            "multiplier": 2,
            "is_captain": True,
            "is_vice_captain": False,
            "purchase_price": 78,
            "selling_price": 80,
        },
    ],
    "chips": [
        {
            "name": "bench_boost",
            "status_for_entry": "available",
            "start_event": 1,
            "stop_event": 19,
        },
        {"name": "wildcard", "status_for_entry": "played", "start_event": 2, "stop_event": 19},
    ],
    "transfers": {"bank": 27, "value": 1025, "limit": 3, "made": 1, "event": 13},
}


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
def test_refresh_token_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.setenv("FPL_REFRESH_TOKEN", "seed-token")
    assert load_settings().refresh_token == "seed-token"


def test_refresh_token_from_file(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_REFRESH_TOKEN", raising=False)
    (tmp_path / "config.toml").write_text('refresh_token = "fromfile"\n')
    assert load_settings().refresh_token == "fromfile"


def test_refresh_token_defaults_to_none(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_REFRESH_TOKEN", raising=False)
    assert load_settings().refresh_token is None


# --------------------------------------------------------------------------- #
# Token store
# --------------------------------------------------------------------------- #
def test_tokens_round_trip(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    assert auth.load_tokens() is None
    assert auth.configured() is False

    auth.save_tokens(auth.Tokens(access_token="acc", refresh_token="ref", expires_at=9e9))
    loaded = auth.load_tokens()
    assert loaded.access_token == "acc"
    assert loaded.refresh_token == "ref"
    assert loaded.valid() is True
    assert auth.configured() is True

    auth.clear_tokens()
    assert auth.load_tokens() is None


def test_tokens_expiry():
    assert auth.Tokens(access_token="a", expires_at=0.0).valid() is False
    assert auth.Tokens(access_token="a", expires_at=9e9).valid() is True


def test_stored_refresh_token_prefers_store_then_seed(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.setenv("FPL_REFRESH_TOKEN", "seed")
    assert auth.stored_refresh_token() == "seed"
    auth.save_tokens(auth.Tokens(access_token="a", refresh_token="rotated", expires_at=9e9))
    assert auth.stored_refresh_token() == "rotated"


# --------------------------------------------------------------------------- #
# The token exchange (faked httpx)
# --------------------------------------------------------------------------- #
class _FakeResponse:
    def __init__(self, status_code: int, payload: dict | str):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload

    @property
    def text(self) -> str:
        return self._payload if isinstance(self._payload, str) else ""


class _FakeAsyncClient:
    """Stand-in for httpx.AsyncClient capturing the posted form."""

    calls: list = []

    def __init__(self, response: _FakeResponse):
        self._response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, data=None, headers=None):
        type(self).calls.append({"url": url, "data": data, "headers": headers})
        return self._response


def _patch_token_response(monkeypatch, response: _FakeResponse):
    _FakeAsyncClient.calls = []
    monkeypatch.setattr(auth.httpx, "AsyncClient", lambda **kwargs: _FakeAsyncClient(response))


async def test_refresh_access_token_exchanges_and_saves_rotation(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    _patch_token_response(
        monkeypatch,
        _FakeResponse(
            200,
            {
                "access_token": "acc-1",
                "refresh_token": "ref-2",
                "id_token": "id-1",
                "expires_in": 3600,
                "token_type": "Bearer",
            },
        ),
    )

    tokens = await auth.refresh_access_token("ref-1")

    assert tokens.access_token == "acc-1"
    assert tokens.refresh_token == "ref-2"  # rotation captured
    assert tokens.id_token == "id-1"
    assert tokens.valid() is True
    # pingone rotates: the new refresh token must be persisted
    assert auth.load_tokens().refresh_token == "ref-2"

    call = _FakeAsyncClient.calls[0]
    assert call["url"] == auth.TOKEN_URL
    assert call["data"]["grant_type"] == "refresh_token"
    assert call["data"]["refresh_token"] == "ref-1"
    assert call["data"]["client_id"] == auth.CLIENT_ID


async def test_refresh_access_token_keeps_old_refresh_when_not_rotated(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    _patch_token_response(
        monkeypatch, _FakeResponse(200, {"access_token": "acc", "expires_in": 600})
    )
    tokens = await auth.refresh_access_token("ref-1")
    assert tokens.refresh_token == "ref-1"
    assert auth.load_tokens().refresh_token == "ref-1"


async def test_refresh_access_token_rejects_invalid_grant(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    _patch_token_response(
        monkeypatch,
        _FakeResponse(400, {"error": "invalid_grant", "error_description": "Failed to decode"}),
    )
    try:
        await auth.refresh_access_token("bogus")
    except auth.AuthExpired as exc:
        assert "invalid_grant" in str(exc) or "Failed to decode" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected AuthExpired")


async def test_access_token_requires_a_seed(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_REFRESH_TOKEN", raising=False)
    try:
        await auth.access_token()
    except auth.AuthNotConfigured:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected AuthNotConfigured")


async def test_access_token_reuses_valid_token(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.setenv("FPL_REFRESH_TOKEN", "seed")
    auth.save_tokens(auth.Tokens(access_token="live", refresh_token="seed", expires_at=9e9))

    # httpx must not be touched while the access token is still valid
    monkeypatch.setattr(
        auth.httpx, "AsyncClient", lambda **k: (_ for _ in ()).throw(AssertionError("called"))
    )
    assert await auth.access_token() == "live"


async def test_access_token_refreshes_when_expired(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.setenv("FPL_REFRESH_TOKEN", "seed")
    auth.save_tokens(auth.Tokens(access_token="stale", refresh_token="seed", expires_at=0.0))
    _patch_token_response(
        monkeypatch, _FakeResponse(200, {"access_token": "fresh", "expires_in": 3600})
    )
    assert await auth.access_token() == "fresh"
    assert auth.load_tokens().refresh_token == "seed"


# --------------------------------------------------------------------------- #
# The authed HTTP path sends the Bearer header
# --------------------------------------------------------------------------- #
class _FakeGetResponse:
    def __init__(self, text: str = "{}", status_code: int = 200):
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            request = http.httpx.Request("GET", "https://example.test")
            response = http.httpx.Response(self.status_code, request=request)
            raise http.httpx.HTTPStatusError("boom", request=request, response=response)


class _FakeGetClient:
    def __init__(self, response: _FakeGetResponse):
        self._response = response
        self.seen_headers: dict | None = None

    async def get(self, url, headers=None):
        self.seen_headers = headers
        return self._response


async def test_authed_get_sends_bearer_header(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))

    async def fake_access_token(*, force=False):
        return "access-123"

    monkeypatch.setattr(http.auth, "access_token", fake_access_token)
    client = http.HttpClient()
    fake = _FakeGetClient(_FakeGetResponse('{"ok": true}'))
    client._client = fake  # bypass the network

    data = await client.get_json("https://fantasy.premierleague.com/api/my-team/1/", auth_read=True)

    assert data == {"ok": True}
    assert fake.seen_headers == {auth.AUTH_HEADER: "Bearer access-123"}


async def test_authed_get_without_credential_raises_autherror(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_REFRESH_TOKEN", raising=False)

    async def not_configured(*, force=False):
        raise auth.AuthNotConfigured("no token")

    monkeypatch.setattr(http.auth, "access_token", not_configured)
    client = http.HttpClient()
    client._client = _FakeGetClient(_FakeGetResponse())

    try:
        await client.get_json("https://x/api/my-team/1/", auth_read=True)
    except http.AuthError:
        pass
    else:  # pragma: no cover
        raise AssertionError("expected AuthError")


# --------------------------------------------------------------------------- #
# my_team_view
# --------------------------------------------------------------------------- #
def test_my_team_view_reshapes():
    view = my_team_view(MY_TEAM, BOOT)

    assert view["bank"] == 2.7
    assert view["value"] == 102.5
    assert view["bank_tenths"] == 27
    assert view["free_transfers"] == 3
    assert view["transfers_made"] == 1

    captain = next(p for p in view["squad"] if p["is_captain"])
    assert captain["name"] == "Striker"
    assert captain["multiplier"] == 2
    assert captain["selling_price"] == 8.0
    assert {c["name"]: c["status"] for c in view["chips"]} == {
        "bench_boost": "available",
        "wildcard": "played",
    }


def test_my_team_view_tolerates_missing_fields():
    view = my_team_view({"picks": []}, BOOT)
    assert view["squad"] == []
    assert view["bank"] is None
    assert view["free_transfers"] is None
    assert view["chips"] == []


# --------------------------------------------------------------------------- #
# fetch_squad: live first (when signed in), public fallback
# --------------------------------------------------------------------------- #
async def test_fetch_squad_prefers_live_when_signed_in(monkeypatch):
    async def fake_bootstrap():
        return BOOT

    async def fake_my_team(entry_id):
        assert entry_id == 1
        return MY_TEAM

    monkeypatch.setattr(analyze, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(analyze, "my_team", fake_my_team)
    monkeypatch.setattr(analyze.auth, "configured", lambda: True)

    data = await analyze.fetch_squad(1)

    assert data["source"] == "my-team"
    assert data["free_transfers"] == 3
    assert data["entry_history"] == {"bank": 27, "value": 1025}


async def test_fetch_squad_uses_public_when_not_signed_in(monkeypatch):
    async def fake_bootstrap():
        return BOOT

    async def fake_picks(entry_id, gw):
        assert gw == 12
        return {"picks": [{"element": 10, "position": 1, "multiplier": 1}], "entry_history": {}}

    monkeypatch.setattr(analyze, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(analyze, "entry_picks", fake_picks)
    monkeypatch.setattr(analyze.auth, "configured", lambda: False)

    data = await analyze.fetch_squad(1)
    assert data["source"] == "picks"
    assert data["free_transfers"] is None


async def test_fetch_squad_falls_back_when_auth_rejected(monkeypatch):
    async def fake_bootstrap():
        return BOOT

    async def fake_my_team(entry_id):
        raise http.AuthError("expired")

    async def fake_picks(entry_id, gw):
        return {"picks": [], "entry_history": {"bank": 5, "value": 1000}}

    monkeypatch.setattr(analyze, "bootstrap", fake_bootstrap)
    monkeypatch.setattr(analyze, "my_team", fake_my_team)
    monkeypatch.setattr(analyze, "entry_picks", fake_picks)
    monkeypatch.setattr(analyze.auth, "configured", lambda: True)

    data = await analyze.fetch_squad(1)
    assert data["source"] == "picks"


# --------------------------------------------------------------------------- #
# Resolution order: live > manual > estimate
# --------------------------------------------------------------------------- #
def test_resolve_bank_prefers_live_then_api(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    assert mcp_server._resolve_bank(0.0, live=True) == (0.0, "live")
    assert mcp_server._resolve_bank(2.5) == (2.5, "api")


def test_resolve_free_transfers_prefers_live(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    ft, source, _estimate = mcp_server._resolve_free_transfers({"current": []}, live_ft=4)
    assert (ft, source) == (4, "live")


# --------------------------------------------------------------------------- #
# macOS Keychain: secrets via the `security` tool, never in argv
# --------------------------------------------------------------------------- #
class _Proc:
    def __init__(self, returncode: int = 0, stdout: str = ""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = ""


def test_keychain_set_feeds_encoded_secret_via_stdin(monkeypatch):
    calls: dict = {}

    def fake_run(args, input=None, capture_output=None, text=None, timeout=None):
        calls["args"] = list(args)
        calls["input"] = input
        return _Proc(0)

    monkeypatch.setattr(keychain, "available", lambda: True)
    monkeypatch.setattr(keychain.subprocess, "run", fake_run)

    assert keychain.set("password", "s3cret") is True
    assert calls["args"] == ["security", "-i"]  # the value is never in argv
    assert "s3cret" not in calls["input"]  # ...and is encoded on stdin, not literal
    assert keychain._decode(calls["input"].split(" -w ", 1)[1].strip()) == "s3cret"


def test_keychain_encode_decode_round_trip():
    for secret in ("hunter2", 'a b\tc"d\ne', "x" * 5000):
        assert keychain._decode(keychain._encode(secret)) == secret


def test_keychain_get_decodes_a_marked_value(monkeypatch):
    monkeypatch.setattr(keychain, "available", lambda: True)
    monkeypatch.setattr(
        keychain.subprocess, "run", lambda *a, **k: _Proc(0, keychain._encode("s3cret") + "\n")
    )
    assert keychain.get("password") == "s3cret"


def test_keychain_get_ignores_a_corrupt_marked_value(monkeypatch):
    monkeypatch.setattr(keychain, "available", lambda: True)
    monkeypatch.setattr(keychain.subprocess, "run", lambda *a, **k: _Proc(0, "fpl1:abc\n"))
    assert keychain.get("tokens") is None


def test_keychain_get_reads_stdout(monkeypatch):
    monkeypatch.setattr(keychain, "available", lambda: True)
    monkeypatch.setattr(keychain.subprocess, "run", lambda *a, **k: _Proc(0, "topsecret\n"))
    assert keychain.get("password") == "topsecret"


def test_keychain_get_missing_returns_none(monkeypatch):
    monkeypatch.setattr(keychain, "available", lambda: True)
    monkeypatch.setattr(keychain.subprocess, "run", lambda *a, **k: _Proc(44, ""))
    assert keychain.get("password") is None


def test_keychain_disabled_is_unavailable(monkeypatch):
    monkeypatch.setenv("FPL_DISABLE_KEYCHAIN", "1")
    assert keychain.available() is False
    assert keychain.get("password") is None


def test_save_tokens_prefers_keychain_over_file(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    store: dict = {}
    monkeypatch.setattr(auth.keychain, "available", lambda: True)
    monkeypatch.setattr(
        auth.keychain,
        "set",
        lambda account, secret, service=auth.keychain.SERVICE: (
            store.__setitem__(account, secret) is None
        ),
    )
    monkeypatch.setattr(
        auth.keychain,
        "get",
        lambda account, service=auth.keychain.SERVICE: store.get(account),
    )

    auth.save_tokens(auth.Tokens(access_token="a", refresh_token="rotated", expires_at=9e9))

    assert not auth.tokens_path().exists()  # no plaintext file left behind
    assert auth.load_tokens().refresh_token == "rotated"
    assert auth._storage() == "keychain"


def test_load_tokens_falls_back_to_file_when_store_is_corrupt(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    (tmp_path / "tokens.json").write_text(
        '{"access_token": "a", "refresh_token": "fromfile", "expires_at": 9e9}'
    )
    # a corrupt item in the store must not shadow the good file
    monkeypatch.setattr(
        auth.keychain,
        "get",
        lambda account, service=auth.keychain.SERVICE: "{not valid json",
    )
    loaded = auth.load_tokens()
    assert loaded is not None and loaded.refresh_token == "fromfile"


def test_resolve_password_prefers_keychain(monkeypatch):
    monkeypatch.setattr(
        login.keychain,
        "get",
        lambda account, service=login.keychain.SERVICE: "hunter2",
    )
    assert login.resolve_password(email="me@example.com") == "hunter2"


def test_resolve_password_without_prompt_returns_none(monkeypatch):
    monkeypatch.setattr(login.keychain, "get", lambda account, service=login.keychain.SERVICE: None)
    assert login.resolve_password(prompt=False) is None


def test_resolve_email_prefers_explicit(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_EMAIL", raising=False)
    assert login.resolve_email(email="  Me@Example.com  ") == "Me@Example.com"


def test_resolve_email_from_config(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_EMAIL", raising=False)
    (tmp_path / "config.toml").write_text('email = "cfg@example.com"\n')
    assert login.resolve_email() == "cfg@example.com"


def test_resolve_email_falls_back_to_keychain(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_EMAIL", raising=False)
    monkeypatch.setattr(
        login.keychain,
        "get",
        lambda account, service=login.keychain.SERVICE: (
            "kc@example.com" if account == login.EMAIL_ACCOUNT else None
        ),
    )
    assert login.resolve_email() == "kc@example.com"


def test_run_login_fills_and_remembers_the_email(monkeypatch, tmp_path):
    monkeypatch.setenv("FPL_ASSISTANT_HOME", str(tmp_path))
    monkeypatch.delenv("FPL_EMAIL", raising=False)

    saved: dict = {}
    monkeypatch.setattr(
        login.keychain,
        "set",
        lambda account, secret, service=login.keychain.SERVICE: (
            saved.__setitem__(account, secret) is None
        ),
    )
    captured: dict = {}

    def fake_capture(**kwargs):
        captured.update(kwargs)
        return {
            "refresh_token": "ref-1",
            "access_token": "acc-1",
            "expires_at": 9e9,
            "profile": {"email": "Me@Example.com"},
        }

    monkeypatch.setattr(login, "capture_oidc_session", fake_capture)

    summary = login.run_login(
        email="me@example.com", password="pw", prompt=False, echo=lambda message: None
    )

    assert summary["signed_in"] is True
    assert summary["email"] == "Me@Example.com"
    assert captured["email"] == "me@example.com"  # username filled for the form
    assert captured["password"] == "pw"
    assert saved[login.EMAIL_ACCOUNT] == "Me@Example.com"  # remembered for next time
    assert auth.load_tokens().refresh_token == "ref-1"
