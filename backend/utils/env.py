"""Shared environment-variable parsing helpers.

Every helper falls back to ``default`` on a missing, empty or malformed value;
none of them raises.
"""

from __future__ import annotations

import os

_TRUE = ("true",)


def env_int(name, default, *, minimum=None):
    """Parse an int env var.

    Missing, empty or unparseable values return ``default`` unchanged (it is
    not coerced, so a non-int default is returned as is). When ``minimum`` is
    given, parsed values below it also return ``default``.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default
    raw = raw.strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    if minimum is not None and value < minimum:
        return default
    return value


def env_float(name, default):
    """Parse a float env var; missing, empty or unparseable returns ``default``."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def env_bool(name, default=False, *, truthy=_TRUE):
    """Parse a boolean env var.

    Missing or blank returns ``default``. Otherwise the stripped, lower-cased
    value is true only when it is in ``truthy`` (just "true" by default).
    """
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in truthy
