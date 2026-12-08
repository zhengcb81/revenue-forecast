"""Typed, strictly validated runtime settings, environment variables, and timeouts."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
import os
from pathlib import Path

# Canonical timeout constants (seconds).
DEFAULT_STATEMENT_TIMEOUT_SECONDS: float = 300.0
DEFAULT_FILING_TIMEOUT_SECONDS: float = 900.0
DEFAULT_FILING_EXIT_GRACE_SECONDS: float = 10.0
DEFAULT_ATTESTATION_TIMEOUT_SECONDS: float = 10.0
DEFAULT_NARRATIVE_TIMEOUT_SECONDS: float = 30.0

# Canonical local-diagnostics retention constants.
DEFAULT_LOG_BYTES: int = 1024 * 1024
DEFAULT_LOG_GENERATIONS: int = 3
DEFAULT_LOG_LOCK_WAIT_SECONDS: float = 1.0
DEFAULT_PUBLISHER: str = "revenue-forecast"

# Canonical environment variable names.
ENV_FILING_FETCH_ROOT = "RF_FILING_FETCH_ROOT"
ENV_COMPANY_WIKI_ROOT = "RF_COMPANY_WIKI_ROOT"
ENV_CWP_CATALOG_CONFIG = "RF_CWP_CATALOG_CONFIG"
ENV_STATEMENT_TIMEOUT_SECONDS = "RF_STATEMENT_TIMEOUT_SECONDS"
ENV_FILING_TIMEOUT_SECONDS = "RF_FILING_TIMEOUT_SECONDS"
ENV_FILING_EXIT_GRACE_SECONDS = "RF_FILING_EXIT_GRACE_SECONDS"
ENV_REPORT_CATALOG = "REVENUE_REPORT_CATALOG"
ENV_IDENTITY_BRIDGE_CONFIG = "RF_IDENTITY_BRIDGE_CONFIG"
ENV_PUBLICATION_REGISTRY = "REVENUE_PUBLICATION_REGISTRY"
ENV_PUBLISHER = "REVENUE_PUBLISHER"
ENV_ATTESTATION_PROVIDER = "REVENUE_ATTESTATION_PROVIDER"
ENV_LOCAL_DIAGNOSTICS_LOG_BYTES = "RF_LOCAL_DIAGNOSTICS_LOG_BYTES"
ENV_LOCAL_DIAGNOSTICS_LOG_GENERATIONS = "RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS"
ENV_LOCAL_DIAGNOSTICS_LOCK_WAIT = "RF_LOCAL_DIAGNOSTICS_LOCK_WAIT"


class SettingsError(ValueError):
    """Raised when an RF setting or environment variable fails strict validation."""


def _parse_ascii_int_text(raw: str, name: str) -> int:
    stripped = raw.strip()
    if not stripped:
        raise SettingsError(f"{name} must be an integer")
    digits = stripped[1:] if stripped[0] in ("+", "-") else stripped
    if not digits or not digits.isascii() or not digits.isdigit():
        raise SettingsError(f"{name} must be an ASCII base-10 integer")
    try:
        return int(stripped)
    except ValueError as exc:
        raise SettingsError(f"{name} integer exceeds string conversion limit") from exc


def parse_strict_int(
    value: object,
    *,
    name: str,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    """Validate an integer strictly: reject bool, floats, and non-ASCII digits."""
    if isinstance(value, bool):
        raise SettingsError(f"{name} must be an integer, not bool")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        parsed = _parse_ascii_int_text(value, name)
    else:
        raise SettingsError(f"{name} must be an integer")
    if minimum is not None and parsed < minimum:
        raise SettingsError(f"{name} must be >= {minimum}")
    if maximum is not None and parsed > maximum:
        raise SettingsError(f"{name} must be <= {maximum}")
    return parsed


def _parse_ascii_float_text(raw: str, name: str) -> float:
    stripped = raw.strip()
    if not stripped or not stripped.isascii() or "_" in stripped:
        raise SettingsError(f"{name} must be a finite ASCII number")
    try:
        return float(stripped)
    except ValueError as exc:
        raise SettingsError(f"{name} must be a finite ASCII number") from exc


def _check_float_bounds(
    parsed: float,
    *,
    name: str,
    minimum: float | None,
    maximum: float | None,
    strictly_positive: bool,
) -> float:
    if not math.isfinite(parsed):
        raise SettingsError(f"{name} must be finite (NaN/Inf forbidden)")
    if strictly_positive and parsed <= 0.0:
        raise SettingsError(f"{name} must be > 0")
    if minimum is not None and parsed < minimum:
        raise SettingsError(f"{name} must be >= {minimum}")
    if maximum is not None and parsed > maximum:
        raise SettingsError(f"{name} must be <= {maximum}")
    return parsed


def parse_strict_float(
    value: object,
    *,
    name: str,
    minimum: float | None = None,
    maximum: float | None = None,
    strictly_positive: bool = False,
) -> float:
    """Validate a finite float strictly: reject bool, NaN, Inf, and non-ASCII text."""
    if isinstance(value, bool):
        raise SettingsError(f"{name} must be a finite number, not bool")
    if isinstance(value, (int, float)):
        try:
            parsed = float(value)
        except OverflowError as exc:
            raise SettingsError(f"{name} exceeds finite float range") from exc
    elif isinstance(value, str):
        parsed = _parse_ascii_float_text(value, name)
    else:
        raise SettingsError(f"{name} must be a finite number")
    return _check_float_bounds(
        parsed, name=name, minimum=minimum, maximum=maximum, strictly_positive=strictly_positive,
    )


def parse_optional_path(
    value: object,
    *,
    name: str,
    must_be_absolute: bool = False,
) -> Path | None:
    """Parse an optional path setting; empty string means unset, whitespace-only fails."""
    if value is None or value == "":
        return None
    if isinstance(value, Path):
        text = str(value)
    elif isinstance(value, str):
        text = value
    else:
        raise SettingsError(f"{name} must be a filesystem path")
    if not text.strip() or text != text.strip():
        raise SettingsError(f"{name} must be non-empty trimmed path text")
    resolved = Path(text)
    if must_be_absolute and not resolved.is_absolute():
        raise SettingsError(f"{name} must be an absolute path")
    return resolved


def read_clamped_int(
    name: str,
    default: int,
    minimum: int,
    maximum: int,
    *,
    environ: Mapping[str, object] | None = None,
) -> int:
    """Read an optional operator integer knob, clamping valid values and falling back safely."""
    source = os.environ if environ is None else environ
    raw = source.get(name)
    if not isinstance(raw, str) or not raw.strip():
        return default
    try:
        parsed = parse_strict_int(raw, name=name)
    except SettingsError:
        return default
    return min(max(parsed, minimum), maximum)


def read_clamped_float(
    name: str,
    default: float,
    minimum: float,
    maximum: float,
    *,
    environ: Mapping[str, object] | None = None,
) -> float:
    """Read an optional operator float knob, rejecting NaN/Inf/bool and clamping safely."""
    source = os.environ if environ is None else environ
    raw = source.get(name)
    if not isinstance(raw, str) or not raw.strip():
        return default
    try:
        parsed = parse_strict_float(raw, name=name)
    except SettingsError:
        return default
    return min(max(parsed, minimum), maximum)


def _env_str(source: Mapping[str, object], name: str) -> str | None:
    raw = source.get(name)
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise SettingsError(f"{name} must be a string in environment")
    return raw


def _env_path(source: Mapping[str, object], name: str) -> Path | None:
    return parse_optional_path(_env_str(source, name), name=name)


def _env_timeout(
    source: Mapping[str, object],
    name: str,
    default: float,
    *,
    strictly_positive: bool = True,
    minimum: float | None = None,
) -> float:
    raw = _env_str(source, name)
    if raw is None or raw == "":
        return default
    return parse_strict_float(
        raw, name=name, minimum=minimum, strictly_positive=strictly_positive,
    )


def _env_text(source: Mapping[str, object], name: str, default: str | None) -> str | None:
    raw = _env_str(source, name)
    if raw is None or raw == "":
        return default
    return raw


def _env_clamped_int(
    source: Mapping[str, object], name: str, default: int, minimum: int, maximum: int,
) -> int:
    raw = _env_str(source, name)
    if raw is None:
        return default
    return read_clamped_int(name, default, minimum, maximum, environ={name: raw})


def _env_clamped_float(
    source: Mapping[str, object], name: str, default: float, minimum: float, maximum: float,
) -> float:
    raw = _env_str(source, name)
    if raw is None:
        return default
    return read_clamped_float(name, default, minimum, maximum, environ={name: raw})


@dataclass(frozen=True)
class RFSettings:
    """Validated runtime settings for revenue-forecast libraries and tools."""

    filing_fetch_root: Path | None = None
    company_wiki_root: Path | None = None
    cwp_catalog_config: Path | None = None
    statement_timeout_seconds: float = DEFAULT_STATEMENT_TIMEOUT_SECONDS
    filing_timeout_seconds: float = DEFAULT_FILING_TIMEOUT_SECONDS
    filing_exit_grace_seconds: float = DEFAULT_FILING_EXIT_GRACE_SECONDS
    report_catalog: Path | None = None
    identity_bridge_config: Path | None = None
    publication_registry: Path | None = None
    publisher: str = DEFAULT_PUBLISHER
    attestation_provider: str | None = None
    local_diagnostics_log_bytes: int = DEFAULT_LOG_BYTES
    local_diagnostics_log_generations: int = DEFAULT_LOG_GENERATIONS
    local_diagnostics_lock_wait: float = DEFAULT_LOG_LOCK_WAIT_SECONDS

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "filing_fetch_root",
            parse_optional_path(self.filing_fetch_root, name=ENV_FILING_FETCH_ROOT),
        )
        object.__setattr__(
            self, "company_wiki_root",
            parse_optional_path(self.company_wiki_root, name=ENV_COMPANY_WIKI_ROOT),
        )
        object.__setattr__(
            self, "cwp_catalog_config",
            parse_optional_path(self.cwp_catalog_config, name=ENV_CWP_CATALOG_CONFIG),
        )
        object.__setattr__(
            self, "statement_timeout_seconds",
            parse_strict_float(
                self.statement_timeout_seconds,
                name=ENV_STATEMENT_TIMEOUT_SECONDS,
                strictly_positive=True,
            ),
        )
        object.__setattr__(
            self, "filing_timeout_seconds",
            parse_strict_float(
                self.filing_timeout_seconds,
                name=ENV_FILING_TIMEOUT_SECONDS,
                strictly_positive=True,
            ),
        )
        object.__setattr__(
            self, "filing_exit_grace_seconds",
            parse_strict_float(
                self.filing_exit_grace_seconds,
                name=ENV_FILING_EXIT_GRACE_SECONDS,
                minimum=0.0,
            ),
        )
        object.__setattr__(
            self, "report_catalog",
            parse_optional_path(self.report_catalog, name=ENV_REPORT_CATALOG),
        )
        object.__setattr__(
            self, "identity_bridge_config",
            parse_optional_path(self.identity_bridge_config, name=ENV_IDENTITY_BRIDGE_CONFIG),
        )
        object.__setattr__(
            self, "publication_registry",
            parse_optional_path(self.publication_registry, name=ENV_PUBLICATION_REGISTRY),
        )
        if not isinstance(self.publisher, str) or not self.publisher.strip():
            raise SettingsError(f"{ENV_PUBLISHER} must be a non-empty string")
        if self.attestation_provider is not None and not isinstance(self.attestation_provider, str):
            raise SettingsError(f"{ENV_ATTESTATION_PROVIDER} must be a string or None")
        object.__setattr__(
            self, "local_diagnostics_log_bytes",
            parse_strict_int(
                self.local_diagnostics_log_bytes,
                name=ENV_LOCAL_DIAGNOSTICS_LOG_BYTES,
                minimum=512,
                maximum=64 * 1024 * 1024,
            ),
        )
        object.__setattr__(
            self, "local_diagnostics_log_generations",
            parse_strict_int(
                self.local_diagnostics_log_generations,
                name=ENV_LOCAL_DIAGNOSTICS_LOG_GENERATIONS,
                minimum=2,
                maximum=16,
            ),
        )
        object.__setattr__(
            self, "local_diagnostics_lock_wait",
            parse_strict_float(
                self.local_diagnostics_lock_wait,
                name=ENV_LOCAL_DIAGNOSTICS_LOCK_WAIT,
                minimum=0.05,
                maximum=30.0,
            ),
        )

    @classmethod
    def from_env(cls, environ: Mapping[str, object] | None = None) -> RFSettings:
        """Build validated RFSettings from the process environment or a mapping."""
        source = os.environ if environ is None else environ
        publisher = _env_text(source, ENV_PUBLISHER, DEFAULT_PUBLISHER) or DEFAULT_PUBLISHER
        return cls(
            filing_fetch_root=_env_path(source, ENV_FILING_FETCH_ROOT),
            company_wiki_root=_env_path(source, ENV_COMPANY_WIKI_ROOT),
            cwp_catalog_config=_env_path(source, ENV_CWP_CATALOG_CONFIG),
            statement_timeout_seconds=_env_timeout(
                source, ENV_STATEMENT_TIMEOUT_SECONDS, DEFAULT_STATEMENT_TIMEOUT_SECONDS,
            ),
            filing_timeout_seconds=_env_timeout(
                source, ENV_FILING_TIMEOUT_SECONDS, DEFAULT_FILING_TIMEOUT_SECONDS,
            ),
            filing_exit_grace_seconds=_env_timeout(
                source,
                ENV_FILING_EXIT_GRACE_SECONDS,
                DEFAULT_FILING_EXIT_GRACE_SECONDS,
                strictly_positive=False,
                minimum=0.0,
            ),
            report_catalog=_env_path(source, ENV_REPORT_CATALOG),
            identity_bridge_config=_env_path(source, ENV_IDENTITY_BRIDGE_CONFIG),
            publication_registry=_env_path(source, ENV_PUBLICATION_REGISTRY),
            publisher=publisher,
            attestation_provider=_env_text(source, ENV_ATTESTATION_PROVIDER, None),
            local_diagnostics_log_bytes=_env_clamped_int(
                source,
                ENV_LOCAL_DIAGNOSTICS_LOG_BYTES,
                DEFAULT_LOG_BYTES,
                512,
                64 * 1024 * 1024,
            ),
            local_diagnostics_log_generations=_env_clamped_int(
                source,
                ENV_LOCAL_DIAGNOSTICS_LOG_GENERATIONS,
                DEFAULT_LOG_GENERATIONS,
                2,
                16,
            ),
            local_diagnostics_lock_wait=_env_clamped_float(
                source,
                ENV_LOCAL_DIAGNOSTICS_LOCK_WAIT,
                DEFAULT_LOG_LOCK_WAIT_SECONDS,
                0.05,
                30.0,
            ),
        )
