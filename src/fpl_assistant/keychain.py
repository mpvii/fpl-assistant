"""macOS Keychain access for FPL credentials.

The Keychain is the right home for a secret: not a config file, not the repo,
not the process arguments. This wraps the built-in ``security`` tool so we can
store and read secrets without any third-party dependency.

We feed a secret to ``security add-generic-password`` over stdin (it prompts
twice - value, then retype), so the value never appears in ``argv`` (where
``ps`` could see it) and is never written to disk by us. Items we create are
read back by the same tool the process uses, so a read does not raise an access
prompt.

Everything is best-effort and macOS-only: off macOS, or if ``security`` is
missing, :func:`available` is false and callers fall back (for the token, to the
file store).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

# One Keychain service, one item per credential ("password", "tokens", ...).
SERVICE = "fpl-assistant"

# A read should be instant; a lock prompt must not hang a background service.
_TIMEOUT = 15


def available() -> bool:
    """True if this is macOS with the ``security`` tool on PATH."""
    if os.environ.get("FPL_DISABLE_KEYCHAIN"):
        return False
    return sys.platform == "darwin" and shutil.which("security") is not None


def get(account: str, service: str = SERVICE) -> str | None:
    """Return the stored secret for ``account``, or ``None`` if absent/unreadable."""
    if not available():
        return None
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-a", account, "-s", service, "-w"],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    secret = result.stdout.rstrip("\n")
    return secret or None


def set(account: str, secret: str, service: str = SERVICE) -> bool:
    """Store (or replace) ``secret`` under ``account``. Returns success."""
    if not available() or not secret:
        return False
    try:
        result = subprocess.run(
            ["security", "add-generic-password", "-U", "-a", account, "-s", service, "-w"],
            input=f"{secret}\n{secret}\n",
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def delete(account: str, service: str = SERVICE) -> bool:
    """Remove the item for ``account``. Returns whether it is gone."""
    if not available():
        return False
    try:
        result = subprocess.run(
            ["security", "delete-generic-password", "-a", account, "-s", service],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


__all__ = ["SERVICE", "available", "delete", "get", "set"]
