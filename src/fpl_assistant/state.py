"""Manual state: things the FPL API does not tell us.

The API exposes your bank and squad value, but **not** how many free transfers
you have banked. We estimate that from history; this module lets you record the
truth instead, and persists it so it survives across sessions.

Stored as ``state.json`` next to ``config.toml`` (``~/.config/fpl-assistant/``).
Keep it in step with the game - call ``save_state`` whenever you know a better
number, and ``save_state(clear=True)`` to fall back to the estimate.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import home_dir


def state_path() -> Path:
    return home_dir() / "state.json"


def _as_int(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _as_float(value: object) -> float | None:
    if value in (None, ""):
        return None
    try:
        return round(float(value), 1)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


@dataclass
class ManualState:
    free_transfers: int | None = None
    bank: float | None = None
    note: str | None = None
    updated: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def load_state() -> ManualState:
    path = state_path()
    if not path.exists():
        return ManualState()
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return ManualState()
    return ManualState(
        free_transfers=_as_int(data.get("free_transfers")),
        bank=_as_float(data.get("bank")),
        note=data.get("note"),
        updated=data.get("updated"),
    )


def save_state(
    *,
    free_transfers: int | None = None,
    bank: float | None = None,
    note: str | None = None,
    clear: bool = False,
) -> ManualState:
    """Merge the given fields into the stored state and persist it.

    Passing ``clear=True`` deletes the state entirely and returns an empty one.
    Fields left as ``None`` keep their previous value.
    """
    path = state_path()
    if clear:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return ManualState()

    current = load_state()
    new = ManualState(
        free_transfers=free_transfers if free_transfers is not None else current.free_transfers,
        bank=bank if bank is not None else current.bank,
        note=note if note is not None else current.note,
        updated=time.time(),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(new.as_dict(), indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return new


__all__ = ["ManualState", "load_state", "save_state", "state_path"]
