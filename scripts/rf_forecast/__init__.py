"""RF rf forecast package."""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from rf_forecast.public_read import ReportCatalogClient

__all__ = ["ReportCatalogClient"]


def __getattr__(name: str) -> Any:
    if name == "ReportCatalogClient":
        return getattr(importlib.import_module("rf_forecast.public_read"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
