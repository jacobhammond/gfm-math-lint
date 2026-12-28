"""Single source of truth for the gfm-math-lint package version."""

from __future__ import annotations

from importlib import metadata

_FALLBACK_VERSION = "1.0.0"

try:
    __version__ = metadata.version("gfm-math-lint")
except metadata.PackageNotFoundError:
    __version__ = _FALLBACK_VERSION
