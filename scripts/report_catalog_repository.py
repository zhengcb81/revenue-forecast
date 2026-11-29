"""Read-only evidence port for verified report lineage."""

from __future__ import annotations

from typing import Protocol


class CatalogRepository(Protocol):
    """Return original report inputs and retained sources for registered records."""

    def read_report_input(self, report: dict) -> dict: ...
    def read_retained_source(self, report: dict, source: dict) -> bytes | None: ...
