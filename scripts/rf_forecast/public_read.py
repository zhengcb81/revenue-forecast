"""Versioned read-only in-process facade for the revenue-forecast catalog.

The Dashboard may read the owner catalog in-process instead of spawning a
fresh ``report_catalog_cli.py`` / ``report_catalog_compare_cli.py`` subprocess
for every read.  This module is a thin, read-only delegation over the existing
WAL-indexed :class:`~rf_forecast.catalog.report_catalog.ReportCatalog` and
:func:`~rf_forecast.catalog.report_catalog_compare.compare_reports`.

There is no write, forecast-engine, artifact-publication, importer or job
method here.  One client owns one validated owner root; the catalog keeps its
own WAL index cache, guarded here by an instance lock because the Dashboard
may issue overlapping reads from worker threads.  No module-level state is
mutated.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from rf_forecast.catalog.forecast_library import ForecastLibrary
from rf_forecast.catalog.report_catalog import ReportCatalog
from rf_forecast.catalog.report_catalog_compare import (
    SCHEMA_VERSION as COMPARISON_SCHEMA_VERSION,
    compare_reports as _compare_reports,
)
from rf_forecast.catalog.report_catalog_deployment import (
    DeploymentError,
    resolve_owner_root,
)

__all__ = ["ReportCatalogClient"]

_OWNER_ROOT_REQUIRED_MESSAGE = (
    "an explicit absolute owner workspace holding a managed report catalog is required"
)


class ReportCatalogClient:
    """Read-only facade over one owner workspace's report catalog."""

    __slots__ = ("_catalog", "_library", "_lock")

    def __init__(self, owner_root: str | Path) -> None:
        if isinstance(owner_root, Path):
            candidate = str(owner_root)
        elif isinstance(owner_root, str):
            candidate = owner_root
        else:
            raise DeploymentError("owner_root_invalid", _OWNER_ROOT_REQUIRED_MESSAGE)
        resolved = resolve_owner_root(candidate)
        if resolved is None:
            raise DeploymentError("owner_root_missing", _OWNER_ROOT_REQUIRED_MESSAGE)
        self._catalog = ReportCatalog(root=resolved)
        self._library = ForecastLibrary(resolved, catalog=self._catalog)
        self._lock = threading.RLock()

    # -- catalog reads ------------------------------------------------------

    def list_runs(
        self,
        entity_id: str | None = None,
        *,
        market: str | None = None,
        security_id: str | None = None,
        ticker: str | None = None,
        analysis_subject_id: str | None = None,
        information_as_of: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        with self._lock:
            return self._catalog.list_runs(
                entity_id,
                market=market,
                security_id=security_id,
                ticker=ticker,
                analysis_subject_id=analysis_subject_id,
                information_as_of=information_as_of,
                cursor=cursor,
                limit=limit,
            )

    def list_reports(
        self,
        entity_id: str | None = None,
        *,
        market: str | None = None,
        security_id: str | None = None,
        ticker: str | None = None,
        analysis_subject_id: str | None = None,
        information_as_of: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        with self._lock:
            return self._catalog.list_reports(
                entity_id,
                market=market,
                security_id=security_id,
                ticker=ticker,
                analysis_subject_id=analysis_subject_id,
                information_as_of=information_as_of,
                cursor=cursor,
                limit=limit,
            )

    def get_report(self, report_id: str) -> dict[str, Any]:
        with self._lock:
            return self._catalog.get_report(report_id)

    def get_calculation(self, report_id: str, node_id: str) -> dict[str, Any]:
        with self._lock:
            return self._catalog.get_calculation(report_id, node_id)

    def get_calculation_trace(
        self, report_id: str, node_id: str,
    ) -> dict[str, Any]:
        with self._lock:
            return self._catalog.get_calculation_trace(report_id, node_id)

    def compare_reports(self, request: Any) -> dict[str, Any]:
        """Return the public ``rf-report-comparison/1`` envelope."""
        with self._lock:
            result = _compare_reports(request, catalog=self._catalog)
        return {"schema_version": COMPARISON_SCHEMA_VERSION, **result}

    # -- auto-discovered forecast library reads -----------------------------

    def list_library(self) -> dict[str, Any]:
        """Return the pathless ``rf-forecast-library/1`` catalog over output/ and ReportCatalog."""
        with self._lock:
            return self._library.list_library()

    def get_library_report(self, report_id: str) -> dict[str, Any]:
        """Return the full ``rf-forecast-library-detail/1`` payload for one library report."""
        with self._lock:
            return self._library.get_library_report(report_id)
