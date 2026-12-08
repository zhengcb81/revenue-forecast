"""Phase-4 RF hardening unit tests (RF-01, RF-04).

Covers:
  - owner_atomic_io: WinError {5, 32, 33} retry (including before_replace),
    immediate fail on existing directory / POSIX / non-transient PermissionError,
    temp cleanup on mid-write/hook failure.
  - strict_json: duplicate keys, NaN/Infinity/float overflow, invalid UTF-8,
    surrogates, non-object root, and check_pathless.
  - common.settings (RFSettings): rejects bool as int/float, rejects NaN/Inf,
    ASCII-only isdigit(), centralized timeouts (300.0/900.0/10.0), safe clamping.
  - RF-01: lazy ${USER_PROFILE}, RF_FILING_FETCH_ROOT env override, no sibling
    ROOT.parent guesses in tools/, dead config/company_wiki.json removed,
    and zero personal/.venv paths across shipped/tool/e2e trees.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any, cast

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))

from rf_forecast.common import owner_atomic_io as aio  # noqa: E402
from rf_forecast.common.settings import (  # noqa: E402
    DEFAULT_FILING_EXIT_GRACE_SECONDS,
    DEFAULT_FILING_TIMEOUT_SECONDS,
    DEFAULT_STATEMENT_TIMEOUT_SECONDS,
    ENV_FILING_FETCH_ROOT,
    RFSettings,
    SettingsError,
    parse_strict_float,
    parse_strict_int,
    read_clamped_float,
    read_clamped_int,
)
from rf_forecast.common.strict_json import (  # noqa: E402
    PathLeakError,
    StrictJsonError,
    check_pathless,
    loads_strict,
    loads_strict_object,
)
from rf_forecast.observability import rf_local_diagnostics  # noqa: E402
from rf_forecast.sources import filing_fetch_client as ffc  # noqa: E402


# ---------------------------------------------------------------------------
# owner_atomic_io hardening
# ---------------------------------------------------------------------------


def _win_perm_error(winerror: int | None) -> PermissionError:
    err = PermissionError("access denied")
    if winerror is not None:
        setattr(err, "winerror", winerror)
    return err


@pytest.mark.parametrize("winerror", (5, 32, 33))
@pytest.mark.parametrize("with_hook", (False, True))
def test_atomic_replace_retries_transient_winerror_with_or_without_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winerror: int, with_hook: bool,
) -> None:
    target = tmp_path / "artifact.json"
    real_replace = os.replace
    attempts = 0
    sleeps: list[float] = []
    hook_calls = 0

    def flaky_replace(src: Path, dst: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts <= 2:
            raise _win_perm_error(winerror)
        real_replace(src, dst)

    def hook() -> None:
        nonlocal hook_calls
        hook_calls += 1

    monkeypatch.setattr(aio, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(aio.os, "replace", flaky_replace)
    monkeypatch.setattr(aio.time, "sleep", sleeps.append)

    aio.replace_file_bytes(target, b'{"ok":true}\n', before_replace=hook if with_hook else None)

    assert target.read_bytes() == b'{"ok":true}\n'
    assert attempts == 3
    assert len(sleeps) == 2
    assert hook_calls == (1 if with_hook else 0)
    assert not list(tmp_path.glob(".rf-*.tmp"))


def test_atomic_replace_winerror_5_on_existing_directory_fails_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target_dir = tmp_path / "occupied_dir"
    target_dir.mkdir()
    sleeps: list[float] = []

    def fail_dir(src: Path, dst: Path) -> None:
        raise _win_perm_error(5)

    monkeypatch.setattr(aio, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(aio.os, "replace", fail_dir)
    monkeypatch.setattr(aio.time, "sleep", sleeps.append)

    with pytest.raises(PermissionError):
        aio.replace_file_bytes(target_dir, b"payload")

    assert sleeps == []
    assert not list(tmp_path.glob(".rf-*.tmp"))


def test_atomic_replace_posix_permission_error_fails_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "readonly.json"
    sleeps: list[float] = []

    def fail_posix(src: Path, dst: Path) -> None:
        raise PermissionError("permission denied")

    monkeypatch.setattr(aio, "_is_windows_platform", lambda: False)
    monkeypatch.setattr(aio.os, "replace", fail_posix)
    monkeypatch.setattr(aio.time, "sleep", sleeps.append)

    with pytest.raises(PermissionError):
        aio.replace_file_bytes(target, b"payload")

    assert sleeps == []
    assert not list(tmp_path.glob(".rf-*.tmp"))


@pytest.mark.parametrize("winerror", (None, 19, 1314))
def test_atomic_replace_non_transient_winerror_fails_immediately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winerror: int | None,
) -> None:
    target = tmp_path / "file.json"
    sleeps: list[float] = []

    def fail_other(src: Path, dst: Path) -> None:
        raise _win_perm_error(winerror)

    monkeypatch.setattr(aio, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(aio.os, "replace", fail_other)
    monkeypatch.setattr(aio.time, "sleep", sleeps.append)

    with pytest.raises(PermissionError):
        aio.replace_file_bytes(target, b"payload")

    assert sleeps == []
    assert not list(tmp_path.glob(".rf-*.tmp"))


def test_atomic_replace_cleans_temp_on_mid_write_or_hook_failure(tmp_path: Path) -> None:
    target = tmp_path / "target.json"

    def abort() -> None:
        raise RuntimeError("hook aborted before replace")

    with pytest.raises(RuntimeError, match="hook aborted"):
        aio.replace_file_bytes(target, b"never-published", before_replace=abort)

    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


# ---------------------------------------------------------------------------
# strict_json + check_pathless
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected_code"),
    [
        (b'{"a":1,"a":2}', "duplicate_key"),
        (b'{"a":NaN}', "nonfinite_number"),
        (b'{"a":Infinity}', "nonfinite_number"),
        (b'{"a":-Infinity}', "nonfinite_number"),
        (b'{"a":1e500}', "nonfinite_number"),
        (b"\xff\xfe", "invalid_utf8"),
        (b"{bad", "invalid_json"),
    ],
)
def test_strict_json_rejects_malformed_or_ambiguous_inputs(raw: bytes, expected_code: str) -> None:
    with pytest.raises(StrictJsonError) as exc:
        loads_strict(raw)
    assert exc.value.code == expected_code


def test_strict_json_object_rejects_non_object_and_surrogates() -> None:
    with pytest.raises(StrictJsonError) as exc_list:
        loads_strict_object(b"[1, 2, 3]")
    assert exc_list.value.code == "not_object"

    with pytest.raises(StrictJsonError) as exc_surr:
        loads_strict_object(b'{"bad":"\\ud800"}', reject_surrogates=True)
    assert exc_surr.value.code == "invalid_surrogate"

    assert loads_strict_object(b'{"ok": 42, "nested": [1.5]}') == {"ok": 42, "nested": [1.5]}


def test_check_pathless_rejects_forbidden_keys_and_physical_locators() -> None:
    check_pathless({"source_id": "urn:company-wiki:source:sha256:abc", "items": [{"ok": True}]},
                   check_string_values=True)
    with pytest.raises(PathLeakError):
        check_pathless({"nested": {"canonical_path": "relative/file.pdf"}})
    posix_sample = "/".join(("", "Users", "alice", "secret.pdf"))
    win_sample = "\\".join(("C:", "temp", "secret.pdf"))
    with pytest.raises(PathLeakError):
        check_pathless({"note": posix_sample}, check_string_values=True)
    with pytest.raises(PathLeakError):
        check_pathless({"note": win_sample}, check_string_values=True)


# ---------------------------------------------------------------------------
# RFSettings strict validation
# ---------------------------------------------------------------------------


def test_rf_settings_defaults_and_strict_validation(tmp_path: Path) -> None:
    defaults = RFSettings()
    assert defaults.statement_timeout_seconds == DEFAULT_STATEMENT_TIMEOUT_SECONDS == 300.0
    assert defaults.filing_timeout_seconds == DEFAULT_FILING_TIMEOUT_SECONDS == 900.0
    assert defaults.filing_exit_grace_seconds == DEFAULT_FILING_EXIT_GRACE_SECONDS == 10.0

    # Reject bool as int or float
    with pytest.raises(SettingsError):
        parse_strict_int(True, name="n")
    with pytest.raises(SettingsError):
        parse_strict_int(False, name="n")
    with pytest.raises(SettingsError):
        parse_strict_float(True, name="x")
    with pytest.raises(SettingsError):
        RFSettings(statement_timeout_seconds=cast(Any, True))
    with pytest.raises(SettingsError):
        RFSettings(local_diagnostics_log_generations=cast(Any, True))

    # Reject NaN / Inf / non-positive timeouts
    for bad_float in (float("nan"), float("inf"), float("-inf"), "NaN", "Infinity", "-inf", "0", "-5"):
        with pytest.raises(SettingsError):
            parse_strict_float(bad_float, name="timeout", strictly_positive=True)
        with pytest.raises(SettingsError):
            RFSettings(filing_timeout_seconds=cast(Any, bad_float))

    # Reject non-ASCII digits and underscores in ASCII-only int parsing
    for bad_int in ("²", "٣", "١٢٣", "1_000", "12.5", ""):
        with pytest.raises(SettingsError):
            parse_strict_int(bad_int, name="count")

    # Safe clamping rejects NaN/Inf/Unicode digits and falls back to default
    assert read_clamped_float("K", 1.0, 0.05, 30.0, environ={"K": "NaN"}) == 1.0
    assert read_clamped_float("K", 1.0, 0.05, 30.0, environ={"K": "inf"}) == 1.0
    assert read_clamped_int("K", 3, 2, 16, environ={"K": "²"}) == 3

    loaded = RFSettings.from_env({
        "RF_FILING_FETCH_ROOT": str(tmp_path),
        "RF_STATEMENT_TIMEOUT_SECONDS": "120.5",
        "RF_FILING_TIMEOUT_SECONDS": "600",
        "RF_FILING_EXIT_GRACE_SECONDS": "5",
    })
    assert loaded.filing_fetch_root == tmp_path
    assert loaded.statement_timeout_seconds == 120.5
    assert loaded.filing_timeout_seconds == 600.0
    assert loaded.filing_exit_grace_seconds == 5.0


def test_local_diagnostics_lock_wait_rejects_nan_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RF_LOCAL_DIAGNOSTICS_LOCK_WAIT", "NaN")
    assert rf_local_diagnostics.log_lock_wait_seconds() == 1.0
    monkeypatch.setenv("RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS", "²")
    assert rf_local_diagnostics.log_generations() == 3


# ---------------------------------------------------------------------------
# RF-01: lazy ${USER_PROFILE}, RF_FILING_FETCH_ROOT, no sibling guesses/paths
# ---------------------------------------------------------------------------


def test_filing_fetch_root_lazy_user_profile_and_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ff_root = tmp_path / "ff"
    (ff_root / "scripts").mkdir(parents=True)
    (ff_root / "scripts" / "fetch_filing.py").write_text("# stub\n", encoding="utf-8")

    # 1. Explicit absolute path in config NEVER calls Path.home()
    cfg = tmp_path / "filing_fetch.json"
    cfg.write_text(json.dumps({"schema_version": "1.0", "filing_fetch_root": str(ff_root)}), encoding="utf-8")

    def boom_home() -> Path:
        raise RuntimeError("home directory unavailable")

    monkeypatch.delenv("USERPROFILE", raising=False)
    monkeypatch.setattr(Path, "home", staticmethod(boom_home))
    assert ffc.load_filing_fetch_root(config_path=cfg) == ff_root.resolve()

    # 2. Config that actually uses ${USER_PROFILE} raises structured config_error when home unavailable
    cfg_token = tmp_path / "filing_fetch_token.json"
    cfg_token.write_text(
        json.dumps({"schema_version": "1.0", "filing_fetch_root": "${USER_PROFILE}/filing-fetch"}),
        encoding="utf-8",
    )
    with pytest.raises(ffc._ClientError) as exc_info:
        ffc.load_filing_fetch_root(config_path=cfg_token)
    assert exc_info.value.error_code == "config_error"
    assert "USER_PROFILE" in str(exc_info.value)

    # 3. RF_FILING_FETCH_ROOT overrides default config/filing_fetch.json
    monkeypatch.setenv(ENV_FILING_FETCH_ROOT, str(ff_root))
    assert ffc.load_filing_fetch_root() == ff_root.resolve()

    # 4. Relative RF_FILING_FETCH_ROOT fails closed with config_error
    monkeypatch.setenv(ENV_FILING_FETCH_ROOT, "relative/path")
    with pytest.raises(ffc._ClientError) as exc_rel:
        ffc.load_filing_fetch_root()
    assert exc_rel.value.error_code == "config_error"


def test_rf01_five_tools_fail_fast_without_sibling_guesses(monkeypatch: pytest.MonkeyPatch) -> None:
    import daily_t2_runner
    import drift_patrol
    import release_readiness
    import scenario_runner
    import weekly_t3_assurance

    for var in ("RF_CWP_CATALOG_CONFIG", "RF_COMPANY_WIKI_ROOT", "RF_FILING_FETCH_ROOT"):
        monkeypatch.delenv(var, raising=False)

    with pytest.raises(ValueError, match="RF_CWP_CATALOG_CONFIG"):
        daily_t2_runner.resolve_catalog_config(None)

    with pytest.raises(ValueError, match="RF_FILING_FETCH_ROOT"):
        weekly_t3_assurance.resolve_filing_fetch_root(None)

    with pytest.raises(ValueError, match="RF_FILING_FETCH_ROOT"):
        weekly_t3_assurance.read_weekly_t3()

    with pytest.raises(ValueError, match="RF_COMPANY_WIKI_ROOT"):
        scenario_runner.run_test("wiki", "tests/x.py")

    with pytest.raises(ValueError, match="RF_FILING_FETCH_ROOT"):
        scenario_runner.run_test("filing", "tests/x.py")

    assert drift_patrol.check_config_drift() == []
    assert drift_patrol.check_dependency_drift() == []
    assert release_readiness.head_fingerprints()["filing"] == ""
    assert release_readiness.head_fingerprints()["wiki"] == ""


def test_rf01_no_dead_company_wiki_json_or_personal_paths() -> None:
    assert not (ROOT / "config" / "company_wiki.json").exists()
    personal_marker = "".join(("\u90d1", "\u66fe", "\u6ce2"))
    venv_marker = ".venv/Scripts/python.exe"
    offenders: list[str] = []
    for folder in ("config", "scripts", "tools", "e2e"):
        base = ROOT / folder
        for path in sorted(base.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if path.suffix in {".pyc", ".pyo", ".png", ".pdf", ".zip"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if personal_marker in text or venv_marker in text:
                offenders.append(path.relative_to(ROOT).as_posix())
    assert offenders == [], offenders
