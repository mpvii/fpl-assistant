"""Shared fixtures for the pure-logic tests (no network)."""

from __future__ import annotations

import pytest

from tests.support import full_squad


@pytest.fixture
def squad() -> list[dict]:
    return full_squad()
