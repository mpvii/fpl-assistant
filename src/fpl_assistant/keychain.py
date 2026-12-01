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

import base64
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


# ``security`` will store a long value, but its interactive prompt caps a typed
# value at 128 bytes, and the argv form puts the secret in the process table where
# ``ps`` can see it. So we hand the value to ``security -i`` on stdin - no argv,
# room for the kilobytes a token needs - base64-encoded behind a marker so no
# whitespace can confuse the command parser.
_MARKER = "fpl1:"


def _encode(secret: str) -> str:
    return _MARKER + base64.b64encode(secret.encode("utf-8")).decode("ascii")


def _decode(raw: str | None) -> str | None:
    """Undo :func:`_encode`; a value with no marker is returned as-is (legacy)."""
    if raw is None:
        return None
    if not raw.startswith(_MARKER):
        return raw
    try:
        return base64.b64decode(raw[len(_MARKER) :]).decode("utf-8")
    except (ValueError, UnicodeDecodeError):  # a truncated or corrupt item
        return None


def _read(account: str, service: str) -> str | None:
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
    return result.stdout.rstrip("\n") or None


def _write(account: str, secret: str, service: str) -> bool:
    command = f"add-generic-password -U -a {account} -s {service} -w {_encode(secret)}\n"
    try:
        result = subprocess.run(
            ["security", "-i"],
            input=command,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _delete(account: str, service: str) -> bool:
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


def get(account: str, service: str = SERVICE) -> str | None:
    """Return the stored secret for ``account``, or ``None`` if absent/unreadable."""
    if not available():
        return None
    return _decode(_read(account, service))


def set(account: str, secret: str, service: str = SERVICE) -> bool:
    """Store (or replace) ``secret`` under ``account``. Returns success."""
    if not available() or not secret:
        return False
    return _write(account, secret, service)


def delete(account: str, service: str = SERVICE) -> bool:
    """Remove the item for ``account``. Returns whether it is gone."""
    if not available():
        return False
    return _delete(account, service)


__all__ = ["SERVICE", "available", "delete", "get", "set"]
