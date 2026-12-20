"""Single adapter pipeline for admitting a forecast run into the catalog.

Each provenance source (frozen W09 package, reviewed research publication,
registered RF job) prepares one :class:`AdmissionBundle`.  This module owns the
one replay-or-append admission step so all three paths share the same
idempotency and append semantics.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, runtime_checkable


@dataclass
class AdmissionBundle:
    """The run/attempt/report records one provenance adapter wants admitted."""

    runs: list[dict[str, Any]]
    attempts: list[dict[str, Any]]
    reports: list[dict[str, Any]]
    before_append: Callable[[], None] | None = None
    replay: Callable[[], dict[str, Any] | None] | None = None


@runtime_checkable
class ProvenanceAdapter(Protocol):
    """Adapter that turns a run directory and identity into an admission."""

    catalog: Any

    def prepare(
        self, run_dir: Path, identity: Mapping[str, Any]
    ) -> AdmissionBundle: ...


class PreparedAdapter:
    """Adapter for pipelines that already built their admission bundle."""

    def __init__(self, catalog: Any, bundle: AdmissionBundle) -> None:
        self.catalog = catalog
        self._bundle = bundle

    def prepare(
        self, run_dir: Path, identity: Mapping[str, Any]
    ) -> AdmissionBundle:
        del run_dir, identity
        return self._bundle


def admit_forecast_run(
    run_dir: Path,
    identity: Mapping[str, Any],
    provenance_adapter: ProvenanceAdapter,
) -> dict[str, Any]:
    """Admit one forecast run through its provenance adapter.

    The adapter owns run-directory reading and identity/provenance checks; this
    function owns the single replay-or-append admission step.
    """
    bundle = provenance_adapter.prepare(Path(run_dir), identity)
    if bundle.replay is not None:
        replay = bundle.replay()
        if replay is not None:
            return replay
    return provenance_adapter.catalog.add_records(
        runs=bundle.runs,
        attempts=bundle.attempts,
        reports=bundle.reports,
        before_append=bundle.before_append,
    )


__all__ = [
    "AdmissionBundle",
    "PreparedAdapter",
    "ProvenanceAdapter",
    "admit_forecast_run",
]
