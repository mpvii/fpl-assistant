"""Shared fixtures for the pure-logic tests (no network)."""

from __future__ import annotations

import pytest

from tests.support import full_squad


@pytest.fixture
def squad() -> list[dict]:
    return full_squad()


@pytest.fixture(autouse=True)
def _disable_keychain(monkeypatch):
    """Keep tests off the real macOS Keychain.

    Without this, ``auth.save_tokens`` would write to the user's real Keychain
    (or prompt). Disabling it makes the token store fall back to the file, which
    tests already point at a temp dir via ``FPL_ASSISTANT_HOME``.
    """
    monkeypatch.setenv("FPL_DISABLE_KEYCHAIN", "1")
