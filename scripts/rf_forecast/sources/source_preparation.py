"""WU-1000: the single production orchestration entry — source preparation.

From a FilingRequest, this CLI drives the REAL cross-repo chain as
subprocesses: filing-fetch (resolve/ensure, always requested in pathless
SourceRef v2 form) → company-wiki catalog (verified raw open) → RevenueSourceRecord
+ reuse receipt.  The verified open is done by company-wiki itself
(``--company-wiki-catalog-config`` is required; missing/unavailable config is a
named failure before any outbound call).  The former legacy normalized-body
reader survives only as ``_prepare_legacy_source``, an isolated helper for
historical offline fixture replay — it is not a production default and is
never called from ``prepare_source``.

The forecast calculator (revenue_forecast.py) stays pure: it consumes the
validated source record and never touches network/catalog/download.

Exit codes: 0 = source record produced; 1 = not found/not admissible;
2 = usage error; 3 = internal.
"""

from __future__ import annotations

from typing import Any

from rf_forecast.observability.rf_cli_feedback import observe_startup

from rf_forecast.contracts.company_wiki_original import VerifiedOriginalRead
from rf_forecast.sources.company_wiki_narrative_reader import read_narrative_context
from rf_forecast.sources.company_wiki_source_reader_v2 import open_source_version_v2, validate_source_reader_receipt_version
from rf_forecast.sources.company_wiki_source_v2 import build_revenue_source_record_from_verified_read, build_revenue_source_record_from_original
from rf_forecast.sources.source_narrative_context import narrative_read_receipt

import json
from rf_forecast.common.runtime_layout import legacy_script, runtime_directory, stage_arguments
from rf_forecast.common.settings import (
    DEFAULT_FILING_TIMEOUT_SECONDS,
    DEFAULT_NARRATIVE_TIMEOUT_SECONDS,
    ENV_CWP_CATALOG_CONFIG,
    ENV_FILING_TIMEOUT_SECONDS,
    RFSettings,
    SettingsError,
    parse_optional_path,
    parse_strict_float,
)
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = runtime_directory()
FILING_FETCH_CLIENT = legacy_script("filing_fetch_client.py")

from rf_forecast.sources import company_wiki_source  # noqa: E402
from rf_forecast.sources.filing_upstream_cause import failure_observation, parse_error_document, safe_failure_message, validated_source_failure_reason  # noqa: E402
from rf_forecast.observability.rf_cli_feedback import DiagnosticParser, Invocation, exit_cli, observed_entry  # noqa: E402
from rf_forecast.observability.rf_local_diagnostics import redact_text  # noqa: E402
from rf_forecast.sources.filing_fetch_client import load_filing_fetch_root, select_filing  # noqa: E402
from rf_forecast.sources.source_period_semantics import valid_fiscal_year  # noqa: E402

def _resolve_timeout_seconds(timeout_seconds: float | None) -> float:
    try:
        if timeout_seconds is None:
            scoped = (
                {ENV_FILING_TIMEOUT_SECONDS: os.environ[ENV_FILING_TIMEOUT_SECONDS]}
                if ENV_FILING_TIMEOUT_SECONDS in os.environ
                else {}
            )
            return RFSettings.from_env(scoped).filing_timeout_seconds
        if isinstance(timeout_seconds, str):
            raise SettingsError("timeout_seconds must be a finite positive number")
        return parse_strict_float(
            timeout_seconds, name="timeout_seconds", strictly_positive=True,
        )
    except SettingsError as exc:
        raise RuntimeError(f"invalid_source_preparation_timeout: {exc}") from exc


def _read_deadline(timeout_seconds: float) -> float:
    if (isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
        raise RuntimeError("invalid_source_preparation_timeout: expected finite positive caller budget")
    return time.monotonic() + timeout_seconds


def _remaining_timeout(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeError("source_preparation_deadline_exhausted: no time remains for the next public read")
    return remaining


def _read_request(runtime: Invocation, request_file: str | None) -> dict:
    data = (
        Path(request_file).read_text(encoding="utf-8-sig")
        if request_file
        else sys.stdin.read().lstrip("\ufeff")
    )
    runtime.note_input(data)
    return json.loads(data)


_SOURCE_TYPE_BY_KIND = {
    "annual_report": "regulatory_filing",
    "quarterly_report": "regulatory_filing",
    "semi_annual_report": "regulatory_filing",
    "regulatory_filing": "regulatory_filing",
    "investor_presentation": "investor_presentation",
    "earnings_transcript": "earnings_transcript",
    "official_statistics": "official_statistics",
    "company_release": "company_release",
    "investor_relations": "company_release",
    "investor_call_transcript": "earnings_transcript",
    "broker_research": "specialist_research",
    "prospectus": "regulatory_filing",
    "equity_offering_prospectus": "regulatory_filing",
    "convertible_bond_prospectus": "regulatory_filing",
    "news": "reputable_news",
}
_SOURCE_LOCATION_FIELDS = {
    "path",
    "canonical_path",
    "relative_path",
    "storage_path",
    "canonical_location_id",
    "root_path",
    "filesystem_path",
}


def _revenue_source_type(handle: dict) -> str:
    kind = handle.get("document_kind")
    if not isinstance(kind, str) or kind not in _SOURCE_TYPE_BY_KIND:
        raise RuntimeError("unsupported_revenue_document_kind")
    return _SOURCE_TYPE_BY_KIND[kind]


def _expand_bridge_tokens(configured: str, *, skill_root: Path) -> str | None:
    """Expand ${USER_PROFILE} and ${SKILL_ROOT} tokens used in bridge configs."""
    profile = os.environ.get("USERPROFILE")
    if not profile:
        try:
            profile = str(Path.home())
        except RuntimeError:
            return None

    def _replace(match: re.Match[str]) -> str:
        return str(skill_root) if match.group(1) == "SKILL_ROOT" else profile

    expanded = re.sub(r"\$\{(SKILL_ROOT|USER_PROFILE)\}", _replace, configured)
    return None if "${" in expanded else expanded


def _validate_company_wiki_config_role(company_wiki_config: Path | None) -> None:
    if company_wiki_config is None:
        return
    if company_wiki_config.suffix.lower() in {".yaml", ".yml"}:
        raise RuntimeError(
            "--company-wiki-config expects filing-fetch's JSON bridge config "
            "(company_wiki.json), not a YAML catalog file; pass source_catalog.yaml "
            "via --company-wiki-catalog-config"
        )


def _validate_catalog_config_role(resolved: Path) -> None:
    if resolved.suffix.lower() != ".json":
        return
    try:
        payload = json.loads(resolved.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return
    if isinstance(payload, dict) and "company_wiki_root" in payload:
        raise RuntimeError(
            "--company-wiki-catalog-config expects company-wiki's source_catalog.yaml, "
            "not filing-fetch's company_wiki.json (pass company_wiki.json via "
            "--company-wiki-config or omit both to auto-resolve)"
        )


def _catalog_config_from_bridge_json(bridge_path: Path, *, skill_root: Path) -> Path | None:
    """Derive <company_wiki_root>/config/source_catalog.yaml from company_wiki.json."""
    try:
        resolved_bridge = bridge_path.expanduser().resolve(strict=True)
    except OSError:
        return None
    if not resolved_bridge.is_file():
        return None
    try:
        payload = json.loads(resolved_bridge.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    candidate: Path | None = None
    explicit_catalog = payload.get("catalog_config")
    wiki_root = payload.get("company_wiki_root")
    if isinstance(explicit_catalog, str) and explicit_catalog.strip():
        expanded = _expand_bridge_tokens(explicit_catalog.strip(), skill_root=skill_root)
        if expanded is not None:
            candidate = Path(expanded).expanduser()
    elif isinstance(wiki_root, str) and wiki_root.strip():
        expanded = _expand_bridge_tokens(wiki_root.strip(), skill_root=skill_root)
        if expanded is not None:
            candidate = Path(expanded).expanduser() / "config" / "source_catalog.yaml"
    if candidate is None:
        return None
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    return resolved if resolved.is_file() else None


def resolve_catalog_config(
    catalog_config: Path | None = None,
    *,
    company_wiki_config: Path | None = None,
    filing_fetch_root: Path | None = None,
    external: bool = False,
) -> Path:
    """Resolve company-wiki's source_catalog.yaml from explicit config chain.

    Resolution order (zero implicit sibling-directory guessing):
    1. Explicit ``catalog_config`` argument.
    2. ``RF_CWP_CATALOG_CONFIG`` environment variable (when non-empty).
    3. Explicit ``company_wiki_config`` JSON bridge (``company_wiki_root`` / ``catalog_config``).
    4. Configured ``filing_fetch_root`` -> ``config/company_wiki.json`` bridge.
    """
    _validate_company_wiki_config_role(company_wiki_config)
    selected = catalog_config
    if selected is None and not external:
        raw_env = os.environ.get(ENV_CWP_CATALOG_CONFIG)
        if raw_env is not None and raw_env != "":
            try:
                selected = parse_optional_path(raw_env, name=ENV_CWP_CATALOG_CONFIG)
            except SettingsError as exc:
                raise RuntimeError(f"invalid {ENV_CWP_CATALOG_CONFIG}: {exc}") from exc
        elif company_wiki_config is not None:
            selected = _catalog_config_from_bridge_json(
                company_wiki_config, skill_root=company_wiki_config.parent.parent,
            )
        else:
            ff_root: Path | None = filing_fetch_root
            if ff_root is None:
                try:
                    ff_root = load_filing_fetch_root()
                except (RuntimeError, OSError):
                    ff_root = None
            if ff_root is not None:
                selected = _catalog_config_from_bridge_json(
                    ff_root / "config" / "company_wiki.json", skill_root=ff_root,
                )
    if not isinstance(selected, Path):
        raise RuntimeError(
            "SourceRef v2 requires company_wiki_catalog_config "
            "(pass --company-wiki-catalog-config <source_catalog.yaml>, "
            "set RF_CWP_CATALOG_CONFIG, or configure company_wiki_root in "
            "filing-fetch/config/company_wiki.json)"
        )
    if external:
        if not selected.is_absolute():
            raise RuntimeError("reader config handle must be absolute")
        return selected
    try:
        resolved = selected.expanduser().resolve(strict=True)
    except OSError as exc:
        raise RuntimeError("company-wiki catalog config is unavailable") from exc
    if not resolved.is_file():
        raise RuntimeError("company-wiki catalog config must be a file")
    _validate_catalog_config_role(resolved)
    return resolved


def _catalog_config_for_reader(
    catalog_config: Path | None,
    *,
    company_wiki_config: Path | None = None,
    filing_fetch_root: Path | None = None,
    external: bool = False,
) -> Path:
    """Resolve the required catalog config; named failure before outbound."""
    return resolve_catalog_config(
        catalog_config,
        company_wiki_config=company_wiki_config,
        filing_fetch_root=filing_fetch_root,
        external=external,
    )


def _filing_fetch_command(
    python: tuple[str, ...],
    *,
    filing_fetch_root: Path | None,
    company_wiki_config: Path | None,
    allow_download: bool,
    timeout_seconds: float,
    debug: bool = False,
) -> tuple[str, ...]:
    stage = stage_arguments(FILING_FETCH_CLIENT, "rf_forecast.entrypoints.filing_fetch_client")
    command = (*python, *stage, "--source-ref-v2", "--result-envelope")
    if filing_fetch_root is not None:
        command = (*command, "--filing-fetch-root", str(filing_fetch_root))
    if company_wiki_config is not None:
        command = (*command, "--company-wiki-config", str(company_wiki_config))
    if allow_download:
        command = (*command, "--allow-download")
    if debug:
        command = (*command, "--debug")
    if timeout_seconds:
        command = (*command, "--timeout-seconds", str(timeout_seconds))
    return command


class FilingSourcePreparationError(RuntimeError):
    """A source failure with its safe upstream diagnostic, without inference."""

    def __init__(self, message: str, *, upstream_cause: dict | None = None,
                 acquisition_failure: dict | None = None, stage: str | None = None,
                 attempts: int | None = None, calls: int | None = None, downloads: int | None = None,
                 source_failure_reason: str | None = None,
                 acquisition_observation: dict | None = None, request_diagnostic: dict | None = None,
                 companion_observation: dict | None = None, filing_fetch_result: dict | None = None,
                 producer_exit_code: int | None = None):
        super().__init__(message)
        observed = failure_observation({"upstream_cause": upstream_cause, "acquisition_failure": acquisition_failure,
                                       "stage": stage, "attempts": attempts, "calls": calls, "downloads": downloads,
                                       "source_failure_reason": source_failure_reason,
                                       "acquisition_observation": acquisition_observation, "request_diagnostic": request_diagnostic,
                                       "companion_observation": companion_observation,
                                       "filing_fetch_result": filing_fetch_result, "producer_exit_code": producer_exit_code})
        self.companion_observation = observed.get("companion_observation")
        self.filing_fetch_result = observed.get("filing_fetch_result")
        self.producer_exit_code = observed.get("producer_exit_code")
        self.request_diagnostic = observed.get("request_diagnostic")
        self.upstream_cause = observed.get("upstream_cause")
        self.acquisition_failure = observed.get("acquisition_failure")
        self.acquisition_observation = observed.get("acquisition_observation")
        self.stage = observed.get("stage")
        self.attempts = observed.get("attempts")
        self.calls = observed.get("calls")
        self.downloads = observed.get("downloads")
        self.source_failure_reason = observed.get("source_failure_reason")


def _safe_preparation_failure(exc: BaseException, stage: str) -> str:
    """Keep local named deadline/refusal diagnostics without copying a body."""
    marker = str(exc).split(":", 1)[0]
    if marker in {"source_preparation_deadline_exhausted", "invalid_source_preparation_timeout"}:
        return marker
    reason = validated_source_failure_reason(getattr(exc, "source_failure_reason", None))
    if reason is not None:
        if reason in {"document_kind_mismatch", "fiscal_year_mismatch", "fiscal_period_mismatch"}:
            return "source validation refused: " + reason.replace("_mismatch", " mismatch")
        return "source reader refused: " + reason
    return f"source preparation failed at {stage}"


def _run_filing_fetch(request: dict, command: tuple[str, ...], timeout: float) -> dict:
    proc = subprocess.run(
        command,
        input=json.dumps(request, ensure_ascii=False),
        text=True,
        encoding="utf-8",
        capture_output=True,
        cwd=str(PROJECT_ROOT),
        timeout=timeout + 30,
        check=False,
    )
    if proc.returncode != 0:
        payload = parse_error_document(proc.stderr)
        raise FilingSourcePreparationError(
            safe_failure_message(payload, prefix=f"filing-fetch client exited {proc.returncode}"),
            **failure_observation(payload),
        )
    payload = json.loads(proc.stdout)
    return payload if isinstance(payload, dict) else {}


def _validate_v2_candidate(request: dict, handle: dict) -> int | None:
    source_ref = handle.get("source_ref")
    if _SOURCE_LOCATION_FIELDS & set(handle):
        raise RuntimeError(
            "filing-fetch SourceRef candidate contains a storage location"
        )
    if isinstance(source_ref, dict) and _SOURCE_LOCATION_FIELDS & set(source_ref):
        raise RuntimeError("filing-fetch SourceRef contains a storage location")
    if not isinstance(source_ref, dict):
        raise RuntimeError("filing-fetch SourceRef candidate is missing source_ref")
    if handle.get("document_kind") != request.get("document_kind"):
        raise FilingSourcePreparationError("filing-fetch SourceRef document_kind mismatch", source_failure_reason="document_kind_mismatch")
    fiscal_year: Any = handle.get("fiscal_year")
    document_kind: Any = handle.get("document_kind")
    if not valid_fiscal_year(document_kind, fiscal_year):
        raise RuntimeError("SourceRef v2 requires a valid resolved fiscal_year")
    requested_year = request.get("fiscal_year")
    if requested_year is not None and (type(requested_year) is not int or requested_year < 1):
        raise RuntimeError("SourceRef v2 requires a valid requested fiscal_year")
    if requested_year is not None and requested_year != fiscal_year:
        raise FilingSourcePreparationError("filing-fetch SourceRef fiscal_year mismatch", source_failure_reason="fiscal_year_mismatch")
    resolved_period = handle.get("fiscal_period")
    if resolved_period is not None and (
            not isinstance(resolved_period, str) or not resolved_period.strip()
            or resolved_period.strip() != resolved_period):
        raise RuntimeError("SourceRef v2 requires a valid resolved fiscal_period")
    requested_period = request.get("fiscal_period")
    if requested_period is None:
        # FF/CWP already resolved one source. Omission is no extra period
        # constraint, never an instruction to replace its observed period.
        requested_period = resolved_period
        if request.get("document_kind") == "annual_report" and resolved_period not in (None, "FY"):
            requested_period = "FY"  # Preserve the existing annual-only rule.
    if resolved_period != requested_period:
        raise FilingSourcePreparationError("filing-fetch SourceRef fiscal_period mismatch", source_failure_reason="fiscal_period_mismatch")
    return fiscal_year


def _v2_resolution_events(handle: dict) -> tuple[str, int]:
    outcome = handle.get("resolution_outcome")
    if not isinstance(outcome, str) or outcome not in {
        "reused_existing",
        "reused_after_discovery",
        "downloaded_new",
    }:
        raise RuntimeError("filing-fetch SourceRef resolution_outcome is invalid")
    downloads = handle.get("download_events")
    if isinstance(downloads, bool) or downloads not in (0, 1):
        raise RuntimeError("filing-fetch SourceRef download_events is invalid")
    expected_downloads = int(outcome == "downloaded_new")
    if downloads != expected_downloads:
        raise RuntimeError("filing-fetch SourceRef outcome/download_events mismatch")
    return outcome, downloads


def _prepare_source_ref_v2(
    request: dict,
    handle: dict,
    catalog_config: Path,
    *,
    timeout_seconds: float, source_reader_receipt_version: str = "2.1",
    registered_read: bool = False, source_reader_command: tuple[str, ...] | None = None,
    reverify_bytes: bool = False,
) -> dict:
    """Open and record one pathless candidate using company-wiki's verifier."""

    version = validate_source_reader_receipt_version(source_reader_receipt_version)
    deadline = _read_deadline(timeout_seconds)
    reader_options: dict[str, Any] = (
        {"source_reader_receipt_version": version} if version == "2.2" else {}
    )
    if source_reader_command is not None:
        reader_options["reader_command"] = source_reader_command
    fiscal_year = _validate_v2_candidate(request, handle)
    outcome, downloads = ("reused_existing", 0) if registered_read else _v2_resolution_events(handle)
    original = open_source_version_v2(
        source_ref=handle["source_ref"],
        catalog_config=catalog_config,
        as_of_date=str(request.get("as_of_date", "")),
        expected_fiscal_year=fiscal_year,
        timeout_seconds=_remaining_timeout(deadline), reverify_bytes=reverify_bytes,
        **reader_options,
    )
    body, receipt, manifest = original
    if registered_read:
        _registered_manifest_constraints(handle, manifest)
    options: dict[str, Any] = dict(source_candidate=handle, source_type=_revenue_source_type(handle),
        publisher=str(handle.get("provider") or "company-wiki"), page_or_section="1",
        prompt_injection_status=handle.get("prompt_injection_status"))
    if isinstance(original, VerifiedOriginalRead):
        record = build_revenue_source_record_from_original(original=original, **options)
    else:
        # Historical injected/tuple readers are raw inputs, never trusted by a
        # boolean. The public raw builder validates them at that boundary.
        record = build_revenue_source_record_from_verified_read(source_ref=handle["source_ref"],
            read_receipt=receipt, source_bytes=body, source_manifest=manifest,
            as_of_date=str(request.get("as_of_date", "")), **options)
    record["reuse_receipt"] = {
        "parser_calls": None,
        "llm_calls": None,
        "download_calls": downloads,
        "outcome": outcome,
        "policy_hash": receipt["policy_sha256"],
        "source_read_policy_sha256": receipt["source_read_policy_sha256"],
        "prompt_injection_status": record["capture"]["prompt_injection_status"],
        "artifact_read": [],
        "producer_events": [],
        "artifact_read_events": [],
        "artifact_failed_events": [],
    }
    return record


def _prepare_legacy_source(request: dict, handle: dict) -> dict:
    """ISOLATED historical offline-fixture path (P5-RF): builds a record from
    the legacy resolution_envelope plus derived normalized/summary/sections
    artifact bodies.  NOT a production default and never invoked by
    ``prepare_source``; retained only so legacy offline contract fixtures
    (e.g. tests/test_fc904, tests/test_message_contract_pins) keep replaying
    their real assertions.  New code must not call this.
    """
    # Download evidence comes from the resolution envelope, never from the
    # existence of a returned handle; absent evidence is fail-closed.
    envelope = handle.get("resolution_envelope")
    if not isinstance(envelope, dict):
        raise RuntimeError(
            "company-wiki resolution envelope missing — download evidence "
            "cannot be derived; fail closed instead of fabricating counts"
        )
    download_events = envelope.get("download_events")
    if isinstance(download_events, bool) or download_events not in (0, 1):
        raise RuntimeError(
            f"invalid download_events in resolution envelope: {download_events!r}"
        )
    artifact_read, producer_events = company_wiki_source.select_artifact_roles(handle)
    io_evidence = company_wiki_source.verify_artifact_reads(handle, artifact_read)
    artifact_read_events = io_evidence["verified_read_events"]
    artifact_failed_events = io_evidence["failed_read_events"]
    prompt_injection_status = envelope.get("prompt_injection_status")
    if prompt_injection_status is None:
        prompt_injection_status = "not_reviewed"
    parser_calls = envelope.get("parser_calls")
    llm_calls = envelope.get("llm_calls")
    if parser_calls is None or llm_calls is None:
        raise RuntimeError(
            "parser/llm counts absent from the resolution envelope — fail "
            "closed instead of fabricating 0"
        )
    record = company_wiki_source.build_revenue_source_record(
        handle,
        as_of_date=str(request.get("as_of_date", "")),
        source_type=_revenue_source_type({**request, **handle}),
        publisher=str(handle.get("provider") or "unknown"),
        page_or_section="1",
        prompt_injection_status=prompt_injection_status,
    )
    record["reuse_receipt"] = {
        "parser_calls": parser_calls,
        "llm_calls": llm_calls,
        "download_calls": download_events,
        "outcome": envelope.get("outcome"),
        "policy_hash": envelope.get("policy_hash"),
        "activation_epoch": envelope.get("activation_epoch"),
        "bundle_status": envelope.get("bundle_status"),
        "prompt_injection_status": prompt_injection_status,
        "artifact_read": artifact_read,
        "producer_events": producer_events,
        "artifact_read_events": artifact_read_events,
        "artifact_failed_events": artifact_failed_events,
    }
    return record



def _registered_manifest_constraints(candidate: dict, manifest: dict) -> None:
    """Bind supplied period/issuer facts to the same public verified-open manifest."""
    fields = ("document_kind", "fiscal_year", "fiscal_period", "market", "security_id", "canonical_entity_id")
    for key in fields:
        if key in candidate:
            expected, actual = candidate[key], manifest[key]
            if type(expected) is not type(actual) or expected != actual:
                raise RuntimeError("registered_source_manifest_mismatch:" + key)


def prepare_registered_source_result(
    candidate: dict, *, as_of_date: str, company_wiki_catalog_config: Path | None = None,
    timeout_seconds: float = DEFAULT_NARRATIVE_TIMEOUT_SECONDS, source_reader_receipt_version: str = "2.1",
    source_reader_command: tuple[str, ...] | None = None,
    reverify_bytes: bool = False,
) -> dict:
    """Read a registered pathless official source through the same exact verifier.

    Acquisition/discovery remain upstream. This entry opens the already registered
    candidate once and produces a real SourceCapture, without asking FF to resolve
    a nonfinancial document or inventing a financial year.
    """
    request = {field: candidate.get(field) for field in
               ("document_kind", "fiscal_year", "fiscal_period")}
    request["as_of_date"] = as_of_date
    source = _prepare_source_ref_v2(request, candidate,
        _catalog_config_for_reader(company_wiki_catalog_config, external=source_reader_command is not None), timeout_seconds=timeout_seconds,
        source_reader_receipt_version=source_reader_receipt_version, registered_read=True,
        source_reader_command=source_reader_command, reverify_bytes=reverify_bytes)
    return {"schema_version": "source-preparation-result/1", "source": source,
            "filing_fetch": None, "narrative": None}


def prepare_source_result(
    request: dict,
    *,
    allow_download: bool = False,
    timeout_seconds: float | None = None,
    python: tuple[str, ...] = (sys.executable,),
    company_wiki_config: Path | None = None,
    filing_fetch_root: Path | None = None,
    source_reader_v2: bool = True,
    company_wiki_catalog_config: Path | None = None,
    narrative_request: dict | None = None,
    source_reader_receipt_version: str = "2.1",
    source_reader_command: tuple[str, ...] | None = None,
    narrative_reader_command: tuple[str, ...] | None = None,
    reverify_bytes: bool = False,
    debug: bool = False,
) -> dict:
    """Orchestrate the real chain and return the RevenueSourceRecord.

    The only default route is SourceRef v2: the FF candidate is requested in
    pathless SourceRef form and verified by company-wiki's reader with the
    REQUIRED ``company_wiki_catalog_config`` (missing/unavailable config is a
    named failure before any outbound call).  ``source_reader_v2`` remains
    accepted only for call-site compatibility — it is a no-op, there is no
    legacy fallback.
    """
    version = validate_source_reader_receipt_version(source_reader_receipt_version)
    effective_timeout = _resolve_timeout_seconds(timeout_seconds)
    deadline = _read_deadline(effective_timeout)
    reader_options: dict[str, Any] = (
        {"source_reader_receipt_version": version} if version == "2.2" else {}
    )
    if source_reader_command is not None:
        reader_options["reader_command"] = source_reader_command
    catalog_config = _catalog_config_for_reader(
        company_wiki_catalog_config,
        company_wiki_config=company_wiki_config,
        filing_fetch_root=filing_fetch_root,
        external=source_reader_command is not None,
    )
    command = _filing_fetch_command(
        python,
        filing_fetch_root=filing_fetch_root,
        company_wiki_config=company_wiki_config,
        allow_download=allow_download,
        timeout_seconds=effective_timeout,
        debug=debug,
    )
    filing_fetch = _run_filing_fetch(request, command, _remaining_timeout(deadline))
    stage = "source_reader"
    try:
        record = _prepare_source_ref_v2(
            request,
            select_filing(filing_fetch),
            catalog_config,
            timeout_seconds=_remaining_timeout(deadline),
            source_reader_command=source_reader_command,
            reverify_bytes=reverify_bytes,
            **{k: v for k, v in reader_options.items() if k != "reader_command"},
        )
        narrative = None
        if narrative_request is not None:
            stage = "narrative_reader"
            narrative_options: dict[str, Any] = (
                {"reader_command": narrative_reader_command}
                if narrative_reader_command is not None else {})
            context = read_narrative_context(narrative_request, catalog_config=catalog_config,
                timeout_seconds=_remaining_timeout(deadline), **narrative_options)
            value = context.to_dict()
            refs = value["parent_source_refs"] if value.get("schema_version") == "revenue-narrative-context/3" else [value["source_ref"]]
            if select_filing(filing_fetch)["source_ref"] not in refs:
                raise RuntimeError("narrative SourceRef does not match the prepared source")
            narrative = narrative_read_receipt(context)
    except (RuntimeError, ValueError, OSError) as exc:
        observed = failure_observation(filing_fetch)
        observed["stage"] = stage
        reason = validated_source_failure_reason(getattr(exc, "source_failure_reason", None))
        if reason is not None:
            observed["source_failure_reason"] = reason
        raise FilingSourcePreparationError(_safe_preparation_failure(exc, stage), **observed) from exc
    return {"schema_version": "source-preparation-result/1", "source": record,
            "filing_fetch": filing_fetch, "narrative": narrative}


def prepare_source(
    request: dict, *, allow_download: bool = False, timeout_seconds: float | None = None,
    python: tuple[str, ...] = (sys.executable,), company_wiki_config: Path | None = None,
    filing_fetch_root: Path | None = None, source_reader_v2: bool = True,
    company_wiki_catalog_config: Path | None = None, narrative_request: dict | None = None,
    source_reader_receipt_version: str = "2.1",
    source_reader_command: tuple[str, ...] | None = None,
    narrative_reader_command: tuple[str, ...] | None = None,
    reverify_bytes: bool = False,
    debug: bool = False,
) -> dict:
    """Compatibility source-only entry; the full result is an explicit sidecar."""
    return prepare_source_result(
        request, allow_download=allow_download, timeout_seconds=timeout_seconds, python=python,
        company_wiki_config=company_wiki_config, filing_fetch_root=filing_fetch_root,
        source_reader_v2=source_reader_v2, company_wiki_catalog_config=company_wiki_catalog_config,
        narrative_request=narrative_request, source_reader_receipt_version=source_reader_receipt_version,
        source_reader_command=source_reader_command,
        narrative_reader_command=narrative_reader_command,
        reverify_bytes=reverify_bytes,
        debug=debug,
    )["source"]


@observed_entry(machine_stderr=True)
def main(argv: list[str] | None = None, *, runtime: Invocation) -> int:
    parser = DiagnosticParser(
        description="Revenue source preparation — the single production entry."
    )
    parser.add_argument("--request-file", help="request JSON file (else stdin)")
    parser.add_argument("--allow-download", action="store_true")
    parser.add_argument("--result-envelope", action="store_true",
                        help="retain filing-fetch result and explicit narrative read receipt")
    parser.add_argument("--narrative-request-file", type=Path,
                        help="explicit existing narrative-read-request/1 or projected /3; never starts a model")
    parser.add_argument(
        "--source-reader-v2",
        action="store_true",
        help="compatibility no-op: SourceRef v2 is the only default; "
        "the legacy normalized-body reader is no longer reachable",
    )
    parser.add_argument(
        "--company-wiki-catalog-config",
        type=Path,
        default=None,
        help="path to company-wiki source_catalog.yaml (auto-resolved from RF_CWP_CATALOG_CONFIG or filing-fetch/config/company_wiki.json when omitted)",
    )
    parser.add_argument("--source-reader-receipt-version", choices=("2.1", "2.2"), default="2.1",
                        help="declared producer receipt capability; 2.2 explicitly requests availability evidence")
    parser.add_argument(
        "--reverify-bytes",
        action="store_true",
        help="explicitly re-hash each trusted CWP original instead of trusting its verified read receipt",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="forward --debug to filing-fetch to include per-candidate exclusion traces",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=None,
        help=(
            f"overall timeout in seconds "
            f"(default: {ENV_FILING_TIMEOUT_SECONDS} or {DEFAULT_FILING_TIMEOUT_SECONDS})"
        ),
    )
    parser.add_argument(
        "--company-wiki-config",
        type=Path,
        default=None,
        help="override filing-fetch's company_wiki.json bridge config (JSON, not source_catalog.yaml)",
    )
    parser.add_argument(
        "--filing-fetch-root",
        type=Path,
        default=None,
        help="override the filing-fetch skill root for the chain (E2E)",
    )
    parser.add_argument("--source-reader-command-json", help="JSON argv prefix for the public original reader")
    parser.add_argument("--narrative-reader-command-json", help="JSON argv prefix for the public narrative reader")
    args = parser.parse_args(argv)

    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    runtime.stage = "request-decode"
    try:
        request = _read_request(runtime, args.request_file)
        runtime.stage = "prepare-source"
        prepare = prepare_source_result if args.result_envelope else prepare_source
        narrative_request = (json.loads(args.narrative_request_file.read_text(encoding="utf-8-sig"))
                             if args.narrative_request_file else None)
        record = prepare(
            request,
            allow_download=args.allow_download,
            timeout_seconds=args.timeout_seconds,
            company_wiki_config=args.company_wiki_config,
            filing_fetch_root=args.filing_fetch_root,
            source_reader_v2=args.source_reader_v2,
            company_wiki_catalog_config=args.company_wiki_catalog_config,
            narrative_request=narrative_request,
            source_reader_receipt_version=args.source_reader_receipt_version,
            reverify_bytes=args.reverify_bytes,
            debug=args.debug,
            source_reader_command=(tuple(json.loads(args.source_reader_command_json))
                                   if args.source_reader_command_json else None),
            narrative_reader_command=(tuple(json.loads(args.narrative_reader_command_json))
                                      if args.narrative_reader_command_json else None),
        )
    except (json.JSONDecodeError, ValueError) as exc:
        runtime.note_native("bad_request", kind="refusal")
        sys.stderr.write(json.dumps({"error_code": "bad_request", "error": redact_text(str(exc))}))
        sys.stderr.write("\n")
        return 2
    except RuntimeError as exc:
        failure: dict[str, Any] = {"error_code": "upstream", "error": redact_text(str(exc))}
        failure.update(failure_observation({key: getattr(exc, key, None) for key in
                       ("upstream_cause", "acquisition_failure", "stage", "attempts", "calls", "downloads",
                        "source_failure_reason", "acquisition_observation", "request_diagnostic",
                        "companion_observation", "filing_fetch_result", "producer_exit_code")}))
        runtime.note_native(failure.get("source_failure_reason") or failure["error_code"],
                    producer_exit_code=failure.get("producer_exit_code"))
        sys.stderr.write(json.dumps(failure))
        sys.stderr.write("\n")
        return 3
    sys.stdout.write(json.dumps(record, ensure_ascii=False, indent=2))
    sys.stdout.write("\n")
    return 0


def console_entry() -> int:
    return exit_cli(main)


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True, machine_stderr=True):
        raise SystemExit(console_entry())
