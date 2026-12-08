"""FC-1303: production SLO probe (READ-ONLY).

Times real resolver queries (exact canary / latest-as-of / bundle) against
the production catalog via the frozen resolver CLI, reports p50/p95/p99 and
peak RSS, and exits non-zero when a frozen budget is exceeded.

Production catalog and roots are opened read-only (mode=ro / query_only
semantics live in the catalog caller; this tool never writes).  The probe
report is written to the isolated ``--report`` path.

Exit 0 = all budgets green; 2 = budget breach (alarm, not fatal).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING or __package__:
    from .rf_owner_runtime import cli_bootstrap
else:
    from rf_owner_runtime import cli_bootstrap


if TYPE_CHECKING or __package__:
    from .rf_owner_runtime import DiagnosticParser, Invocation, exit_cli, observed_entry
else:
    from rf_owner_runtime import DiagnosticParser, Invocation, exit_cli, observed_entry

import argparse
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from rf_forecast.common.owner_atomic_io import replace_file_bytes
from rf_forecast.common.settings import SettingsError, parse_strict_int
from rf_forecast.common.strict_json import StrictJsonError, loads_strict_object

# Frozen SLO budgets (seconds) — measured then frozen (FC-1303, findings 62).
BUDGETS = {
    "exact_p95": 5.0,
    "latest_p95": 5.0,
    "bundle_p95": 5.0,
    "peak_rss_gb": 2.0,
}

SAMPLES = 10
DEFAULT_DOCUMENT_KIND = "annual_report"
OWNER_EXPORT_CLI = "company_wiki.source_catalog.source_export_v2_cli"


def _load_probe_spec(
    *,
    probe_config: Path | None,
    company_query: str | None,
    market: str | None,
    fiscal_year: int | None,
    document_kind: str | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build exact and latest_as_of probes from CLI flags and/or JSON config."""
    configured: dict[str, Any] = {}
    if probe_config is not None:
        try:
            configured = loads_strict_object(probe_config.read_bytes())
        except (OSError, StrictJsonError) as exc:
            raise ValueError(f"invalid --probe-config: {exc}") from exc

    resolved_company = company_query if company_query is not None else configured.get("company_query")
    resolved_market = market if market is not None else configured.get("market")
    raw_year = fiscal_year if fiscal_year is not None else configured.get("fiscal_year")
    resolved_kind = (
        document_kind
        if document_kind is not None
        else configured.get("document_kind", DEFAULT_DOCUMENT_KIND)
    )

    if not isinstance(resolved_company, str) or not resolved_company.strip():
        raise ValueError("company is required: pass --company or set company_query in --probe-config")
    if not isinstance(resolved_market, str) or not resolved_market.strip():
        raise ValueError("market is required: pass --market or set market in --probe-config")
    if not isinstance(resolved_kind, str) or not resolved_kind.strip():
        raise ValueError("document_kind must be a non-empty string")
    if raw_year is None:
        raise ValueError("fiscal year is required: pass --fiscal-year or set fiscal_year in --probe-config")
    try:
        resolved_year = parse_strict_int(raw_year, name="fiscal_year", minimum=1900, maximum=2200)
    except SettingsError as exc:
        raise ValueError(str(exc)) from exc

    exact_probe = {
        "company_query": resolved_company.strip(),
        "market": resolved_market.strip(),
        "document_kind": resolved_kind.strip(),
        "fiscal_year": resolved_year,
    }
    latest_probe = {
        "company_query": resolved_company.strip(),
        "market": resolved_market.strip(),
        "document_kind": resolved_kind.strip(),
        "mode": "latest_as_of",
    }
    return exact_probe, latest_probe


def _resolve(request: dict[str, Any], config: Path) -> float:
    """One resolve call (exact or latest_as_of per request); wall seconds."""
    cmd = [sys.executable, "-B", "-m", "company_wiki.source_catalog.cli",
           "--config", str(config), "resolve", "--entity", str(request["company_query"]),
           "--market", str(request["market"]), "--document-kind", str(request["document_kind"])]
    if request.get("mode") == "latest_as_of":
        cmd.extend(["--mode", str(request["mode"])])
    else:
        cmd.extend(["--fiscal-year", str(request["fiscal_year"])])
    t0 = time.perf_counter()
    completed = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
    if completed.returncode != 0:
        raise subprocess.CalledProcessError(
            completed.returncode, cmd, completed.stdout, completed.stderr)
    return time.perf_counter() - t0


def _measure_bundle(source_ref: dict[str, Any], config: Path) -> float:
    """Measure one real read-only source-export v2 bundle call; wall seconds."""
    cmd = [sys.executable, "-B", "-m", OWNER_EXPORT_CLI, "--config", str(config)]
    body = json.dumps({
        "schema_version": "2.0",
        "source_refs": [source_ref],
        "evidence_spans": [],
    }).encode("utf-8")
    t0 = time.perf_counter()
    completed = subprocess.run(cmd, input=body, capture_output=True, timeout=120, check=False)
    if completed.returncode != 0:
        raise subprocess.CalledProcessError(
            completed.returncode, cmd, completed.stdout, completed.stderr)
    return time.perf_counter() - t0


def _percentiles(values: list[float]) -> dict[str, float]:
    ordered = sorted(values)
    return {
        "p50": statistics.median(ordered),
        "p95": ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))],
        "p99": ordered[min(len(ordered) - 1, int(len(ordered) * 0.99))],
    }


def _peak_rss_gb() -> float | None:
    if sys.platform == "linux":
        import resource  # noqa: PLC0415

        # Linux reports the peak of completed resolver children in KiB.
        return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / (1024**2)
    if sys.platform != "win32":
        return None
    # The Windows backend uses psutil's working-set counter when available.
    try:
        import psutil  # noqa: PLC0415
    except ImportError:
        return None
    try:
        me = psutil.Process()
        kids = me.children(recursive=True)
        if kids:
            return max(k.memory_info().rss for k in kids) / (1024**3)
        return me.memory_info().peak_wset / (1024**3)
    except (AttributeError, psutil.Error):
        return None


@observed_entry
def main(argv: list[str] | None = None, *, runtime: Invocation) -> int:
    parser = DiagnosticParser(description=__doc__)
    # Old wrappers may still send this argument. Only the owner config selects data.
    parser.add_argument("--catalog", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--config", type=Path, required=True, help="CWP public resolver configuration")
    parser.add_argument("--probe-config", type=Path, default=None,
                        help="JSON file providing company_query, market, fiscal_year (and optional document_kind)")
    parser.add_argument("--company", "--company-query", dest="company_query", default=None,
                        help="target company query (required unless provided in --probe-config)")
    parser.add_argument("--market", default=None,
                        help="target market code e.g. CN/HK/US (required unless provided in --probe-config)")
    parser.add_argument("--fiscal-year", type=int, default=None,
                        help="target fiscal year (required unless provided in --probe-config)")
    parser.add_argument("--document-kind", default=None,
                        help=f"target document kind (default: {DEFAULT_DOCUMENT_KIND})")
    parser.add_argument("--bundle-source-ref", type=Path, default=None,
                        help="optional SourceRef v2 JSON file to measure real bundle export latency")
    parser.add_argument("--samples", type=int, default=SAMPLES)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args(argv)

    try:
        exact_probe, latest_probe = _load_probe_spec(
            probe_config=args.probe_config,
            company_query=args.company_query,
            market=args.market,
            fiscal_year=args.fiscal_year,
            document_kind=args.document_kind,
        )
    except ValueError as exc:
        parser.error(str(exc))

    bundle_ref: dict[str, Any] | None = None
    if args.bundle_source_ref is not None:
        try:
            bundle_ref = loads_strict_object(args.bundle_source_ref.read_bytes())
        except (OSError, StrictJsonError) as exc:
            parser.error(f"invalid --bundle-source-ref: {exc}")

    samples = max(3, args.samples)
    exact: list[float] = []
    latest: list[float] = []
    bundle: list[float] = []
    try:
        for _ in range(samples):
            exact.append(_resolve(exact_probe, args.config))
            latest.append(_resolve(latest_probe, args.config))
            if bundle_ref is not None:
                bundle.append(_measure_bundle(bundle_ref, args.config))
    except subprocess.CalledProcessError as exc:
        runtime.note_native("cwp_resolve_failed", producer_exit_code=exc.returncode, error=exc)
        print(f"CWP resolve failed (exit {exc.returncode})", file=sys.stderr)
        return 1
    except (OSError, subprocess.TimeoutExpired) as exc:
        runtime.note_native(type(exc).__name__, error=exc)
        print(f"CWP resolve failed ({type(exc).__name__})", file=sys.stderr)
        return 1

    rss = _peak_rss_gb()
    exact_stats = _percentiles(exact)
    latest_stats = _percentiles(latest)
    bundle_stats = _percentiles(bundle) if bundle else None
    results: dict[str, Any] = {
        "probe": exact_probe,
        "exact": exact_stats,
        "latest": latest_stats,
        "bundle": bundle_stats,
        "peak_rss_gb": round(rss, 3) if rss is not None else None,
        "samples": samples,
        "catalog": None,
    }
    breaches: list[str] = []
    if exact_stats["p95"] > BUDGETS["exact_p95"]:
        breaches.append(f"exact p95 {exact_stats['p95']:.3f}s > {BUDGETS['exact_p95']}s")
    if latest_stats["p95"] > BUDGETS["latest_p95"]:
        breaches.append(f"latest p95 {latest_stats['p95']:.3f}s > {BUDGETS['latest_p95']}s")
    if bundle_stats is not None and bundle_stats["p95"] > BUDGETS["bundle_p95"]:
        breaches.append(f"bundle p95 {bundle_stats['p95']:.3f}s > {BUDGETS['bundle_p95']}s")
    if results["peak_rss_gb"] is not None and results["peak_rss_gb"] > BUDGETS["peak_rss_gb"]:
        breaches.append(f"peak RSS {results['peak_rss_gb']}GB > {BUDGETS['peak_rss_gb']}GB")

    report = {"slo_probe": results, "budgets": BUDGETS, "breaches": breaches}
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report is not None:
        replace_file_bytes(args.report, (rendered + "\n").encode("utf-8"))
    print(rendered)
    return 2 if breaches else 0


if __name__ == "__main__":
    with cli_bootstrap(__file__):
        raise SystemExit(exit_cli(main))
