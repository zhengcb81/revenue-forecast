"""Thin subprocess client for the standalone filing-fetch skill.

Revenue-forecast no longer owns identity resolution, reuse-first lookup, market
routing, staging, dedup, or canonical write.  Those responsibilities belong to
``filing-fetch`` (which delegates to ``company-wiki``).  This module merely
constructs a request, calls the filing-fetch CLI, validates the response, and
returns a capture-ready handle.  ``company_wiki_source.py`` then converts that
handle into a revenue source/capture record.

Run as a CLI exactly as SKILL.md documents::

    echo '<request-json>' | python scripts/filing_fetch_client.py [--allow-download]

or with an explicit request file::

    python scripts/filing_fetch_client.py --request-file req.json
"""

from __future__ import annotations

from rf_forecast.observability.rf_cli_feedback import observe_startup

from rf_forecast.observability.rf_cli_feedback import DiagnosticParser, Invocation, exit_cli, observed_entry
from rf_forecast.common.runtime_layout import runtime_directory
from rf_forecast.common.settings import (
    DEFAULT_FILING_EXIT_GRACE_SECONDS,
    DEFAULT_FILING_TIMEOUT_SECONDS,
    ENV_FILING_EXIT_GRACE_SECONDS,
    ENV_FILING_FETCH_ROOT,
    ENV_FILING_TIMEOUT_SECONDS,
    ENV_STATEMENT_TIMEOUT_SECONDS,
    RFSettings,
    SettingsError,
    parse_optional_path,
    parse_strict_float,
)
from rf_forecast.common.pathless import PathLeakError, check_pathless

import json
import os
import re
import subprocess
import sys

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rf_forecast.sources.company_wiki_narrative_contracts import NarrativeTransportError, canonical_bytes, decode_object
from rf_forecast.sources.company_wiki_narrative_process import run_bounded
from rf_forecast.sources.filing_upstream_cause import FAILURE_STATUSES, failure_detail, failure_observation, safe_failure_message, validated_failure_candidates
from rf_forecast.observability.rf_local_diagnostics import child_traceback_facts, record_local_error, redact_text

_DEPENDENCY_ERROR_LINE = re.compile(r"^(ImportError|ModuleNotFoundError):", re.MULTILINE)


class _ClientError(RuntimeError):
    """Raised when filing-fetch cannot return a capture-ready handle.

    Carries the structured upstream error fields (``status`` / ``error_code`` /
    ``retryable`` / ``candidates``) when filing-fetch emitted a JSON error
    document, so callers and the CLI surface diagnostics instead of a bare
    ``"no stderr"`` string.
    """

    def __init__(
        self,
        message: str,
        *,
        status: str | None = None,
        error_code: str | None = None,
        retryable: bool | None = None,
        candidates: list | None = None,
        upstream_cause: dict[str, Any] | None = None,
        acquisition_failure: dict[str, Any] | None = None,
        stage: str | None = None,
        attempts: int | None = None,
        calls: int | None = None,
        downloads: int | None = None,
        source_failure_reason: str | None = None,
        acquisition_observation: dict[str, Any] | None = None,
        request_diagnostic: dict[str, Any] | None = None,
        companion_observation: dict[str, Any] | None = None,
        filing_fetch_result: dict[str, Any] | None = None,
        producer_exit_code: int | None = None,
        transport_facts: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.transport_facts = transport_facts or {}
        self.status = status if isinstance(status, str) and status in FAILURE_STATUSES else None
        self.error_code = error_code if isinstance(error_code, str) and error_code in FAILURE_STATUSES else None
        self.retryable = retryable if type(retryable) is bool else None
        self.candidates = validated_failure_candidates(candidates)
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


# The location of the standalone filing-fetch canonical repo comes from an
# explicit config file (FC-1202: no implicit sibling-directory lookup).
# ``config/filing_fetch.json`` may use ${SKILL_ROOT}/${USER_PROFILE} tokens
# and must resolve to an absolute directory containing scripts/fetch_filing.py.
# A caller may override via the *filing_fetch_root* keyword argument.
_SKILL_ROOT = runtime_directory()
FILING_FETCH_CONFIG_SCHEMA_VERSION = "1.0"
_DEFAULT_FILING_FETCH_CONFIG = _SKILL_ROOT / "config" / "filing_fetch.json"


def load_filing_fetch_root(*, config_path: Path | None = None) -> Path:
    """Locate the public filing reader, preserving the existing configuration API."""
    return _public_entry("fetch_filing.py", config_path=config_path).parent.parent


def _env_filing_fetch_root() -> Path | None:
    """Resolve an optional RF_FILING_FETCH_ROOT override, failing closed if invalid."""
    raw = os.environ.get(ENV_FILING_FETCH_ROOT)
    if raw is None or raw == "":
        return None
    try:
        root = parse_optional_path(raw, name=ENV_FILING_FETCH_ROOT, must_be_absolute=True)
    except SettingsError as exc:
        raise _ClientError(str(exc), error_code="config_error", retryable=False) from exc
    if root is None:
        return None
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise _ClientError(
            f"configured {ENV_FILING_FETCH_ROOT} does not exist: {root}",
            error_code="config_error",
            retryable=False,
        ) from exc
    if not resolved.is_dir():
        raise _ClientError(
            f"configured {ENV_FILING_FETCH_ROOT} must be a directory",
            error_code="config_error",
            retryable=False,
        )
    return resolved


def _resolve_user_profile() -> str:
    profile = os.environ.get("USERPROFILE")
    if profile:
        return profile
    try:
        return str(Path.home())
    except RuntimeError as exc:
        raise _ClientError(
            "cannot expand ${USER_PROFILE}: USERPROFILE/HOME is not set",
            error_code="config_error",
            retryable=False,
        ) from exc


def _expand_root_tokens(configured: str) -> str:
    def _replace_token(match: re.Match[str]) -> str:
        if match.group(1) == "SKILL_ROOT":
            return str(_SKILL_ROOT)
        return _resolve_user_profile()

    expanded = re.sub(r"\$\{(SKILL_ROOT|USER_PROFILE)\}", _replace_token, configured)
    if "${" in expanded:
        raise _ClientError(
            f"unsupported token in filing_fetch_root: {configured}",
            error_code="config_error",
            retryable=False,
        )
    return expanded


def _configured_root(config_path: Path | None) -> Path:
    """Resolve the caller's configured tool root independently of its operations."""
    if config_path is not None and not isinstance(config_path, Path):
        raise TypeError("config_path must be pathlib.Path or None")
    selected = config_path or _DEFAULT_FILING_FETCH_CONFIG
    try:
        selected = selected.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise _ClientError(
            f"filing-fetch config does not exist: {selected}",
            error_code="config_error",
            retryable=False,
        ) from exc
    if not selected.is_file():
        raise _ClientError(
            "filing-fetch config must be a file",
            error_code="config_error",
            retryable=False,
        )
    try:
        payload = json.loads(selected.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _ClientError(
            f"invalid filing-fetch config: {exc}",
            error_code="config_error",
            retryable=False,
        ) from exc
    if not isinstance(payload, dict):
        raise _ClientError(
            "filing-fetch config must be an object",
            error_code="config_error",
            retryable=False,
        )
    required_fields = {"schema_version", "filing_fetch_root"}
    forbidden_fields = {"allowed_handle_roots", "allowed_roots"}
    if not (required_fields <= set(payload)) or (set(payload) & forbidden_fields):
        raise _ClientError(
            "filing-fetch config must contain required schema_version/"
            "filing_fetch_root without forbidden allowlist keys (FC-1202)",
            error_code="config_error",
            retryable=False,
        )
    if payload["schema_version"] != FILING_FETCH_CONFIG_SCHEMA_VERSION:
        raise _ClientError(
            f"filing-fetch config schema_version must be "
            f"{FILING_FETCH_CONFIG_SCHEMA_VERSION}",
            error_code="config_error",
            retryable=False,
        )
    configured = payload["filing_fetch_root"]
    if (
        not isinstance(configured, str)
        or not configured.strip()
        or configured != configured.strip()
    ):
        raise _ClientError(
            "filing-fetch config filing_fetch_root must be non-empty trimmed text",
            error_code="config_error",
            retryable=False,
        )
    expanded = _expand_root_tokens(configured)
    try:
        root = Path(expanded).expanduser()
    except RuntimeError as exc:
        raise _ClientError(
            f"cannot expand home directory in filing_fetch_root: {configured}",
            error_code="config_error",
            retryable=False,
        ) from exc
    if not root.is_absolute():
        raise _ClientError(
            "filing-fetch config filing_fetch_root must be absolute after "
            "token expansion",
            error_code="config_error",
            retryable=False,
        )
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise _ClientError(
            f"configured filing_fetch_root does not exist: {root}",
            error_code="config_error",
            retryable=False,
        ) from exc
    if not resolved.is_dir():
        raise _ClientError(
            "configured filing_fetch_root must be a directory",
            error_code="config_error",
            retryable=False,
        )
    return resolved


_FILING_FETCH_EXIT_GRACE_SECONDS = DEFAULT_FILING_EXIT_GRACE_SECONDS
_STATEMENTS_REQUEST = "financial-statements-request/1"
STATEMENTS_RESPONSE = "financial-statements-response/1"
_STATEMENTS_SUCCESS = ("complete", "partial", "not_found", "unavailable")


def _public_entry(
    script_name: str, *, root: Path | None = None, config_path: Path | None = None,
) -> Path:
    if root is not None:
        selected_root = root.resolve()
    elif config_path is not None:
        selected_root = _configured_root(config_path)
    else:
        selected_root = _env_filing_fetch_root() or _configured_root(None)
    entry = selected_root / "scripts" / script_name
    if not entry.is_file():
        raise _ClientError(
            f"configured filing_fetch_root lacks scripts/{script_name}: {selected_root}",
            error_code="config_error",
            retryable=False,
        )
    return entry


@dataclass(frozen=True)
class StatementSourceResult:
    """The FF public result with its producer exit status and full diagnostics."""

    exit_code: int
    envelope: dict[str, Any]
    diagnostics: bytes = b""


def _statement_error(status: str, reason: str) -> StatementSourceResult:
    return StatementSourceResult(2, {
        "schema_version": STATEMENTS_RESPONSE,
        "status": status,
        "reason": reason,
        # A timed-out request may have started acquisition. No automatic retry.
        "retryable": False,
    })


def _statement_result(exit_code: int, stdout: bytes, stderr: bytes) -> StatementSourceResult:
    try:
        envelope = decode_object(stdout)
    except NarrativeTransportError as exc:
        return _statement_error("upstream_error", exc.reason)
    if envelope.get("schema_version") != STATEMENTS_RESPONSE:
        return _statement_error("upstream_error", "invalid_statement_response_schema")
    status = envelope.get("status")
    if exit_code == 0 and status in _STATEMENTS_SUCCESS and isinstance(envelope.get("statements"), list):
        return StatementSourceResult(0, envelope, stderr)
    if exit_code == 1 and status == "fatal":
        return StatementSourceResult(1, envelope, stderr)
    if exit_code == 2 and status in ("request_error", "config_error", "upstream_error"):
        return StatementSourceResult(2, envelope, stderr)
    return _statement_error("upstream_error", "invalid_statement_response")


def _scoped_timeout_env(
    primary_env: str, timeout_seconds: float | None,
) -> tuple[dict[str, str], bool]:
    scoped: dict[str, str] = {}
    if timeout_seconds is None and primary_env in os.environ:
        scoped[primary_env] = os.environ[primary_env]
    raw_grace = os.environ.get(ENV_FILING_EXIT_GRACE_SECONDS)
    has_grace = bool(raw_grace)
    if has_grace and raw_grace is not None:
        scoped[ENV_FILING_EXIT_GRACE_SECONDS] = raw_grace
    return scoped, has_grace


def _statement_timeouts(timeout_seconds: float | None) -> tuple[float, float]:
    scoped, has_grace = _scoped_timeout_env(ENV_STATEMENT_TIMEOUT_SECONDS, timeout_seconds)
    settings = RFSettings.from_env(scoped)
    effective = (
        settings.statement_timeout_seconds
        if timeout_seconds is None
        else parse_strict_float(timeout_seconds, name="timeout_seconds", strictly_positive=True)
    )
    grace = settings.filing_exit_grace_seconds if has_grace else _FILING_FETCH_EXIT_GRACE_SECONDS
    return effective, grace


def _filing_timeouts(timeout_seconds: float | None) -> tuple[float, float]:
    scoped, has_grace = _scoped_timeout_env(ENV_FILING_TIMEOUT_SECONDS, timeout_seconds)
    settings = RFSettings.from_env(scoped)
    effective = (
        settings.filing_timeout_seconds
        if timeout_seconds is None
        else parse_strict_float(timeout_seconds, name="timeout_seconds", strictly_positive=True)
    )
    grace = settings.filing_exit_grace_seconds if has_grace else _FILING_FETCH_EXIT_GRACE_SECONDS
    return effective, grace


def request_financial_statements(
    request: dict[str, Any],
    *,
    timeout_seconds: float | None = None,
    filing_fetch_root: Path | None = None,
    filing_fetch_root_config: Path | None = None,
    company_wiki_config: Path | None = None,
) -> StatementSourceResult:
    """Read the FF-owned wire value without interpreting statement rows or periods."""
    if request.get("schema_version") != _STATEMENTS_REQUEST:
        return _statement_error("request_error", "invalid_statement_request_schema")
    try:
        effective_timeout, exit_grace = _statement_timeouts(timeout_seconds)
    except SettingsError:
        return _statement_error("request_error", "invalid_statement_timeout")
    try:
        script = _public_entry(
            "fetch_statements.py", root=filing_fetch_root, config_path=filing_fetch_root_config,
        )
    except _ClientError:
        return _statement_error("config_error", "filing_fetch_statements_unavailable")
    payload = {"intent": "reuse_only", **request}
    try:
        body = canonical_bytes(payload)
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return _statement_error("request_error", "invalid_statement_request")
    command = [sys.executable, "-B", str(script), "--timeout-seconds", str(effective_timeout)]
    if company_wiki_config is not None:
        command.extend(["--config", str(company_wiki_config.resolve())])
    try:
        completed = run_bounded(
            command, body, stdout_limit=None, stderr_limit=None,
            timeout_seconds=effective_timeout + exit_grace,
        )
    except NarrativeTransportError as exc:
        return _statement_error("upstream_error", exc.reason)
    if completed.returncode:
        saved = record_local_error(
            "filing_fetch_statements", code="upstream_process_exit",
            producer_exit_code=completed.returncode,
            child_errors=child_traceback_facts(completed.stderr.decode("utf-8", errors="replace")),
        )
        if not saved:
            # The recorder is itself unavailable. This result's diagnostics field
            # is the caller's remaining channel, so the double failure must ride
            # there instead of vanishing.
            return _statement_result(completed.returncode, completed.stdout,
                                     completed.stderr + b"\nrf_local_diagnostics_unavailable\n")
    return _statement_result(completed.returncode, completed.stdout, completed.stderr)


def _try_loads(data: str | bytes) -> Any:
    """Parse one UTF-8 JSON document, independently of diagnostic output."""
    if not data:
        return None
    try:
        return json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None


def resolve_filing_result(
    request: dict[str, Any],
    *,
    allow_download: bool = False,
    timeout_seconds: float | None = None,
    filing_fetch_root: Path | None = None,
    company_wiki_config: Path | None = None,
    source_ref_v2: bool = False,
    debug: bool = False,
) -> dict[str, Any]:
    """Resolve (or, when authorized, ensure) a filing via filing-fetch.

    Returns the complete validated machine result on success, or raises
    ``_ClientError`` carrying the upstream status / error_code / retryable /
    candidates when filing-fetch fails.
    """
    try:
        effective_timeout, exit_grace = _filing_timeouts(timeout_seconds)
    except SettingsError as exc:
        raise _ClientError(str(exc), error_code="config_error", retryable=False) from exc
    root = filing_fetch_root or load_filing_fetch_root()
    script = root / "scripts" / "fetch_filing.py"
    if not script.is_file():
        raise _ClientError(
            f"filing-fetch script not found at {script}; "
            "install the skill or override filing_fetch_root"
        )
    cmd = [sys.executable, str(script)]
    if allow_download:
        cmd.append("--allow-download")
    if source_ref_v2:
        cmd.append("--source-ref-v2")
    if debug:
        cmd.append("--debug")
    if company_wiki_config is not None:
        cmd.extend(["--config", str(company_wiki_config)])
    cmd.extend(["--timeout-seconds", str(effective_timeout)])
    environment = dict(os.environ)
    environment["PYTHONUTF8"] = "1"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            cmd,
            input=json.dumps(request, ensure_ascii=False).encode("utf-8"),
            capture_output=True,
            timeout=effective_timeout + exit_grace,
            cwd=root,
            env=environment,
            check=False,
            shell=False,
            creationflags=creationflags,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _ClientError(
            "filing-fetch subprocess failed",
            transport_facts={"code": "filing_fetch_subprocess_failed", "exception_type": type(exc).__name__},
        ) from exc
    stderr = completed.stderr.decode("utf-8", errors="replace")
    if completed.returncode != 0:
        # filing-fetch writes its structured error document to STDOUT and exits
        # non-zero (stderr is typically empty). Parse stdout first so callers
        # receive error_code / retryable / candidates; fall back to stderr only
        # when stdout is not a JSON object.
        payload = _try_loads(completed.stdout)
        if isinstance(payload, dict):
            detail = failure_detail(payload)
            raise _ClientError(
                safe_failure_message(payload, prefix=f"filing-fetch exited {completed.returncode}"),
                status=payload.get("status"),
                error_code=payload.get("error_code"),
                retryable=detail.get("retryable"),
                candidates=detail.get("candidates"),
                **failure_observation(payload),
            )
        # The owner combines these child facts with its public occurrence.
        dependency_error = _DEPENDENCY_ERROR_LINE.search(stderr)
        suffix = f" (stderr reports {dependency_error.group(1)})" if dependency_error else ""
        raise _ClientError(
            f"filing-fetch exited {completed.returncode}: invalid upstream error document{suffix}",
            source_failure_reason="filing_fetch_invalid_error_document",
            producer_exit_code=completed.returncode,
            transport_facts={"code": "filing_fetch_invalid_error_document",
                             "child_errors": child_traceback_facts(stderr)},
        )
    try:
        response = json.loads(completed.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _ClientError(
            "filing-fetch stdout is not valid JSON",
            source_failure_reason="filing_fetch_invalid_response_json",
            producer_exit_code=completed.returncode,
            transport_facts={"code": "filing_fetch_invalid_response_json",
                             "child_errors": child_traceback_facts(stderr), "exception_type": type(exc).__name__},
        ) from exc
    if not isinstance(response, dict):
        raise _ClientError("filing-fetch response must be an object")
    status = response.get("status")
    if response.get("schema_version") == "2.0":
        filing = response.get("filing")
        if (status == "source_candidate" and isinstance(filing, dict)
                and filing.get("status") == "source_candidate"
                and isinstance(filing.get("source_ref"), dict)):
            _validate_pathless_result(response)
            return response
        raise _ClientError(
            safe_failure_message(response, prefix="filing-fetch returned"),
            status=status, error_code=status,
            retryable=filing.get("retryable", False) if isinstance(filing, dict) else False,
            candidates=filing.get("candidates") if isinstance(filing, dict) else None,
            **failure_observation(response),
        )
    if status != "capture_ready":
        raise _ClientError(
            safe_failure_message(response, prefix="filing-fetch returned"),
            status=status,
            error_code=response.get("error_code"),
            retryable=response.get("retryable"),
            candidates=response.get("candidates"),
            **failure_observation(response),
        )
    handle = response.get("handle")
    if not isinstance(handle, dict):
        raise _ClientError("filing-fetch response missing 'handle' object")
    return response


def _validate_pathless_result(value: Any) -> None:
    """The v2 result has no storage locations; usage stays producer-owned."""
    try:
        check_pathless(value, check_string_values=False)
    except PathLeakError as exc:
        raise _ClientError("filing-fetch v2 result contains a storage location") from exc


def select_filing(result: dict[str, Any]) -> dict[str, Any]:
    """Select the filing once, preserving the legacy handle interface."""
    if result.get("schema_version") == "2.0":
        return result["filing"]
    if "handle" in result:
        return result["handle"]
    # Historical injected source-preparation fixtures already hold a handle.
    if "source_ref" in result:
        return result
    raise _ClientError("filing-fetch result missing filing handle")


def resolve_filing(
    request: dict[str, Any], *, allow_download: bool = False,
    timeout_seconds: float | None = None, filing_fetch_root: Path | None = None,
    company_wiki_config: Path | None = None, source_ref_v2: bool = False,
    debug: bool = False,
) -> dict[str, Any]:
    """Compatibility API: return only the selected capture-ready filing."""
    return select_filing(resolve_filing_result(
        request, allow_download=allow_download, timeout_seconds=timeout_seconds,
        filing_fetch_root=filing_fetch_root, company_wiki_config=company_wiki_config,
        source_ref_v2=source_ref_v2, debug=debug,
    ))


def _emit_error(
    error_code: str,
    message: str,
    *,
    retryable: bool | None = False,
    candidates: list | None = None,
    upstream_cause: dict[str, Any] | None = None,
    acquisition_failure: dict[str, Any] | None = None,
    stage: str | None = None,
    attempts: int | None = None,
    calls: int | None = None,
    downloads: int | None = None,
    source_failure_reason: str | None = None,
    acquisition_observation: dict[str, Any] | None = None,
    request_diagnostic: dict[str, Any] | None = None,
    companion_observation: dict[str, Any] | None = None,
    filing_fetch_result: dict[str, Any] | None = None,
    producer_exit_code: int | None = None,
) -> None:
    """Write a structured error document to stderr (success stream on stdout)."""
    payload: dict[str, Any] = {
        "error_code": error_code,
        "error": message,
        "retryable": bool(retryable),
    }
    safe_candidates = validated_failure_candidates(candidates)
    if safe_candidates:
        payload["candidates"] = safe_candidates
    payload.update(failure_observation({"upstream_cause": upstream_cause, "acquisition_failure": acquisition_failure,
                                       "stage": stage, "attempts": attempts, "calls": calls, "downloads": downloads,
                                       "source_failure_reason": source_failure_reason,
                                       "acquisition_observation": acquisition_observation, "request_diagnostic": request_diagnostic,
                                       "companion_observation": companion_observation,
                                       "filing_fetch_result": filing_fetch_result, "producer_exit_code": producer_exit_code}))
    sys.stderr.write(json.dumps(payload, ensure_ascii=False))
    sys.stderr.write("\n")


def _read_cli_request(request_file: str | None, runtime: Invocation) -> dict | None:
    if request_file:
        try:
            request_text = Path(request_file).read_text(encoding="utf-8-sig")
        except OSError as exc:
            runtime.note_native("config_error", kind="refusal", effect="not_started", error=exc)
            _emit_error("config_error", redact_text(f"cannot read request file: {exc}"), retryable=False)
            return None
    else:
        request_text = sys.stdin.read().lstrip("\ufeff")
    runtime.stage = "request-decode"
    runtime.note_input(request_text)
    try:
        request = json.loads(request_text)
    except (ValueError, RecursionError) as exc:
        runtime.note_native("config_error", kind="refusal", effect="not_started", error=exc)
        _emit_error("config_error", "request must be a JSON object", retryable=False)
        return None
    if not isinstance(request, dict):
        runtime.note_native("config_error", kind="refusal", effect="not_started")
        _emit_error("config_error", "request must be a JSON object", retryable=False)
        return None
    return request


def _report_client_failure(exc: _ClientError, runtime: Invocation) -> None:
    code = exc.error_code or exc.status or "fatal"
    runtime.note_native(exc.source_failure_reason or code,
                        producer_exit_code=exc.producer_exit_code, error=exc)
    runtime.transport_facts = {"operation": "filing_fetch", **exc.transport_facts}
    _emit_error(
        code,
        redact_text(str(exc)),
        retryable=exc.retryable,
        candidates=exc.candidates,
        upstream_cause=exc.upstream_cause,
        acquisition_failure=exc.acquisition_failure,
        stage=exc.stage, attempts=exc.attempts, calls=exc.calls, downloads=exc.downloads,
        source_failure_reason=exc.source_failure_reason,
        acquisition_observation=exc.acquisition_observation,
        request_diagnostic=exc.request_diagnostic,
        companion_observation=exc.companion_observation,
        filing_fetch_result=exc.filing_fetch_result,
        producer_exit_code=exc.producer_exit_code,
    )


@observed_entry(machine_stderr=True, owner=True)
def main(argv: list[str] | None = None, *, runtime: Invocation) -> int:
    """CLI entry: read a request, resolve it, print the handle JSON to stdout."""
    # Speak UTF-8 on Windows regardless of the platform default (matches
    # filing-fetch's own stdin/stdout handling): handles and requests routinely
    # carry non-ASCII issuer names and canonical paths.
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    parser = DiagnosticParser(
        description="Resolve (or ensure) a filing via the standalone filing-fetch skill.",
    )
    parser.add_argument(
        "--request-file",
        help="Path to a request JSON file. If omitted, the request is read from stdin.",
    )
    parser.add_argument(
        "--allow-download",
        action="store_true",
        help="Authorize filing-fetch to download when no reusable source is found.",
    )
    parser.add_argument("--result-envelope", action="store_true",
                        help="return the complete filing-fetch machine result")
    parser.add_argument(
        "--source-ref-v2",
        action="store_true",
        help="request a pathless SourceRef for a later verified company-wiki read",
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
            f"Overall deadline forwarded to filing-fetch "
            f"(default: {ENV_FILING_TIMEOUT_SECONDS} or {DEFAULT_FILING_TIMEOUT_SECONDS})."
        ),
    )
    parser.add_argument(
        "--filing-fetch-root",
        help="Override the filing-fetch skill root (advanced; defaults to "
        "config/filing_fetch.json).",
    )
    parser.add_argument(
        "--company-wiki-config",
        type=Path,
        default=None,
        help="Override the company-wiki config passed to filing-fetch (E2E fixtures).",
    )
    args = parser.parse_args(argv)

    request = _read_cli_request(args.request_file, runtime)
    if request is None:
        return 1

    root = Path(args.filing_fetch_root) if args.filing_fetch_root else None
    runtime.note_operation("resolve-filing", external_work_possible=args.allow_download)
    try:
        resolver = resolve_filing_result if args.result_envelope else resolve_filing
        handle = resolver(
            request,
            allow_download=args.allow_download,
            timeout_seconds=args.timeout_seconds,
            filing_fetch_root=root,
            company_wiki_config=args.company_wiki_config,
            source_ref_v2=args.source_ref_v2,
            debug=args.debug,
        )
    except _ClientError as exc:
        _report_client_failure(exc, runtime)
        return 2

    sys.stdout.write(json.dumps(handle, ensure_ascii=False))
    sys.stdout.write("\n")
    return 0


def console_entry() -> int:
    return exit_cli(main)


if __name__ == "__main__":
    with observe_startup(__file__, native_entry=True, machine_stderr=True):
        raise SystemExit(console_entry())
