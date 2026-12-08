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

import argparse
import json
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))

from rf_forecast.catalog import (  # noqa: E402
    report_catalog,
    report_catalog_identity_resolver,
    report_catalog_research_seal,
)
from rf_forecast.catalog.report_catalog_common import CatalogError  # noqa: E402
from rf_forecast.common import owner_atomic_io as aio  # noqa: E402
from rf_forecast.common.settings import (  # noqa: E402
    DEFAULT_FILING_EXIT_GRACE_SECONDS,
    DEFAULT_FILING_TIMEOUT_SECONDS,
    DEFAULT_STATEMENT_TIMEOUT_SECONDS,
    ENV_FILING_EXIT_GRACE_SECONDS,
    ENV_FILING_FETCH_ROOT,
    ENV_FILING_TIMEOUT_SECONDS,
    ENV_IDENTITY_BRIDGE_CONFIG,
    ENV_REPORT_CATALOG,
    ENV_STATEMENT_TIMEOUT_SECONDS,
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
from rf_forecast.sources import source_preparation as prep  # noqa: E402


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
    attempts = 0
    sleeps: list[float] = []

    def fail_dir(src: Path, dst: Path) -> None:
        nonlocal attempts
        attempts += 1
        raise _win_perm_error(5)

    monkeypatch.setattr(aio, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(aio.os, "replace", fail_dir)
    monkeypatch.setattr(aio.time, "sleep", sleeps.append)

    with pytest.raises(PermissionError):
        aio.replace_file_bytes(target_dir, b"payload")

    assert attempts == 1
    assert sleeps == []
    assert not list(tmp_path.glob(".rf-*.tmp"))


def test_atomic_replace_symlink_to_directory_is_retried_under_winerror_5(
    tmp_path: Path, try_symlink: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """os.lstat sees S_IFLNK (not S_IFDIR), so replacing a symlink-to-dir retries WinError 5."""
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    link_path = tmp_path / "dir_link"
    real_lstat = os.lstat
    real_replace = os.replace
    used_real_symlink = bool(try_symlink(link_path, real_dir, target_is_directory=True))
    if not used_real_symlink:
        link_path.write_bytes(b"placeholder")

    if not used_real_symlink:
        def fake_lstat(p: object) -> Any:
            if Path(str(p)).name == link_path.name:
                return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
            return real_lstat(cast(Any, p))

        monkeypatch.setattr(aio.os, "lstat", fake_lstat)

    attempts = 0
    sleeps: list[float] = []

    def flaky_replace(src: Path, dst: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise _win_perm_error(5)
        if used_real_symlink and os.name == "nt":
            link_path.rmdir()
        real_replace(src, dst)

    monkeypatch.setattr(aio, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(aio.os, "replace", flaky_replace)
    monkeypatch.setattr(aio.time, "sleep", sleeps.append)

    aio.replace_file_bytes(link_path, b"replaced")

    assert attempts == 2
    assert len(sleeps) == 1
    assert link_path.read_bytes() == b"replaced"
    assert real_dir.is_dir()


def test_atomic_replace_temp_unlink_oserror_does_not_mask_original_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "target.json"
    real_unlink = Path.unlink

    def boom_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name.startswith(".rf-") and self.name.endswith(".tmp"):
            raise PermissionError("simulated locked temp cleanup failure")
        real_unlink(self, missing_ok=missing_ok)

    def boom_hook() -> None:
        raise RuntimeError("original failure before replace")

    monkeypatch.setattr(Path, "unlink", boom_unlink)
    with pytest.raises(RuntimeError, match="original failure before replace"):
        aio.replace_file_bytes(target, b"payload", before_replace=boom_hook)

    monkeypatch.undo()
    for leftover in tmp_path.glob(".rf-*.tmp"):
        leftover.unlink(missing_ok=True)


def test_atomic_replace_validates_retry_bounds_before_touching_disk_and_caps_backoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    uncreated_dir = tmp_path / "never_created"
    target = uncreated_dir / "file.json"

    for bad_attempts in (True, False, 0, -1, 1.5, "3"):
        with pytest.raises(ValueError):
            aio.replace_file_bytes(target, b"x", max_attempts=cast(Any, bad_attempts))
    for bad_delay in (True, False, 0, -0.1, float("nan"), float("inf"), float("-inf"), 10**400, "0.1"):
        with pytest.raises(ValueError):
            aio.replace_file_bytes(target, b"x", base_delay=cast(Any, bad_delay))
        with pytest.raises(ValueError):
            aio.replace_file_bytes(target, b"x", max_delay=cast(Any, bad_delay))

    # Validation happened before touching disk: parent directory was never created.
    assert not uncreated_dir.exists()

    # Overflow-safe capped backoff even across >1024 retries.
    live_target = tmp_path / "capped.json"
    real_replace = os.replace
    attempts = 0
    sleeps: list[float] = []

    def flaky(src: Path, dst: Path) -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 1050:
            raise _win_perm_error(32)
        real_replace(src, dst)

    monkeypatch.setattr(aio, "_is_windows_platform", lambda: True)
    monkeypatch.setattr(aio.os, "replace", flaky)
    monkeypatch.setattr(aio.time, "sleep", sleeps.append)

    aio.replace_file_bytes(live_target, b"ok", max_attempts=1060, base_delay=0.01, max_delay=0.5)
    assert live_target.read_bytes() == b"ok"
    assert attempts == 1050
    assert len(sleeps) == 1049
    assert max(sleeps) <= 0.5
    assert sleeps[:4] == [0.01, 0.02, 0.04, 0.08]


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

    # Reject NaN / Inf / Overflow / non-positive timeouts
    for bad_float in (
        float("nan"), float("inf"), float("-inf"), 10**400, -10**400,
        "NaN", "Infinity", "-inf", "0", "-5",
    ):
        with pytest.raises(SettingsError):
            parse_strict_float(bad_float, name="timeout", strictly_positive=True)
        with pytest.raises(SettingsError):
            RFSettings(filing_timeout_seconds=cast(Any, bad_float))

    # Reject non-ASCII digits, underscores, and >4300-digit ints in ASCII-only int parsing
    huge_pos = "9" * 5000
    huge_neg = "-" + huge_pos
    for bad_int in ("²", "٣", "١٢٣", "1_000", "12.5", "", huge_pos, huge_neg):
        with pytest.raises(SettingsError):
            parse_strict_int(bad_int, name="count")

    # Safe clamping rejects NaN/Inf/Unicode/overlong digits and non-str values cleanly
    assert read_clamped_float("K", 1.0, 0.05, 30.0, environ={"K": "NaN"}) == 1.0
    assert read_clamped_float("K", 1.0, 0.05, 30.0, environ={"K": "inf"}) == 1.0
    assert read_clamped_float("K", 1.0, 0.05, 30.0, environ={"K": None}) == 1.0
    assert read_clamped_float("K", 1.0, 0.05, 30.0, environ={"K": 5}) == 1.0
    assert read_clamped_float("K", 1.0, 0.05, 30.0, environ={"K": True}) == 1.0
    assert read_clamped_int("K", 3, 2, 16, environ={"K": "²"}) == 3
    assert read_clamped_int("K", 3, 2, 16, environ={"K": huge_pos}) == 3
    assert read_clamped_int("K", 3, 2, 16, environ={"K": huge_neg}) == 3
    assert read_clamped_int("K", 3, 2, 16, environ={"K": None}) == 3
    assert read_clamped_int("K", 3, 2, 16, environ={"K": 5}) == 3
    assert read_clamped_int("K", 3, 2, 16, environ={"K": True}) == 3

    # RFSettings.from_env never crashes with ValueError on >4300-digit integer env vars
    overlong_pos = RFSettings.from_env({"RF_LOCAL_DIAGNOSTICS_LOG_BYTES": huge_pos})
    overlong_neg = RFSettings.from_env({"RF_LOCAL_DIAGNOSTICS_LOG_GENERATIONS": huge_neg})
    assert overlong_pos.local_diagnostics_log_bytes == defaults.local_diagnostics_log_bytes
    assert overlong_neg.local_diagnostics_log_generations == defaults.local_diagnostics_log_generations

    # from_env strictly enforces str values (never silently accepts non-str ints/Paths/bools)
    for bad_env in (
        {ENV_FILING_TIMEOUT_SECONDS: 42},
        {ENV_STATEMENT_TIMEOUT_SECONDS: 30.0},
        {ENV_FILING_EXIT_GRACE_SECONDS: 5},
        {ENV_FILING_FETCH_ROOT: tmp_path},
        {ENV_REPORT_CATALOG: 123},
        {"REVENUE_PUBLISHER": 999},
        {"RF_LOCAL_DIAGNOSTICS_LOG_BYTES": 1024},
    ):
        with pytest.raises(SettingsError):
            RFSettings.from_env(bad_env)

    # Canonical env-var alignment with production owners
    assert ENV_REPORT_CATALOG == "REVENUE_REPORT_CATALOG" == report_catalog.ENV_CATALOG
    assert ENV_IDENTITY_BRIDGE_CONFIG == "RF_IDENTITY_BRIDGE_CONFIG" == report_catalog_identity_resolver.ENV_CONFIG

    loaded = RFSettings.from_env({
        ENV_FILING_FETCH_ROOT: str(tmp_path),
        ENV_STATEMENT_TIMEOUT_SECONDS: "120.5",
        ENV_FILING_TIMEOUT_SECONDS: "600",
        ENV_FILING_EXIT_GRACE_SECONDS: "5",
        ENV_REPORT_CATALOG: str(tmp_path / "catalog.jsonl"),
        ENV_IDENTITY_BRIDGE_CONFIG: str(tmp_path / "bridge.json"),
    })
    assert loaded.filing_fetch_root == tmp_path
    assert loaded.statement_timeout_seconds == 120.5
    assert loaded.filing_timeout_seconds == 600.0
    assert loaded.filing_exit_grace_seconds == 5.0
    assert loaded.report_catalog == tmp_path / "catalog.jsonl"
    assert loaded.identity_bridge_config == tmp_path / "bridge.json"


def test_timeout_env_vars_are_wired_in_filing_fetch_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ff_root = tmp_path / "ff"
    (ff_root / "scripts").mkdir(parents=True)
    (ff_root / "scripts" / "fetch_statements.py").write_text("# stub\n", encoding="utf-8")
    (ff_root / "scripts" / "fetch_filing.py").write_text("# stub\n", encoding="utf-8")

    monkeypatch.setenv(ENV_STATEMENT_TIMEOUT_SECONDS, "77.5")
    monkeypatch.setenv(ENV_FILING_TIMEOUT_SECONDS, "222.0")
    monkeypatch.setenv(ENV_FILING_EXIT_GRACE_SECONDS, "4.5")

    seen_stmt: dict[str, Any] = {}

    def fake_run_bounded(command: list[str], body: bytes, **kwargs: Any) -> Any:
        seen_stmt["command"] = command
        seen_stmt["timeout_seconds"] = kwargs["timeout_seconds"]
        wire = json.dumps({
            "schema_version": ffc.STATEMENTS_RESPONSE,
            "status": "not_found",
            "statements": [],
        }).encode("utf-8")
        return SimpleNamespace(returncode=0, stdout=wire, stderr=b"")

    monkeypatch.setattr(ffc, "run_bounded", fake_run_bounded)
    res = ffc.request_financial_statements(
        {"schema_version": "financial-statements-request/1"},
        filing_fetch_root=ff_root,
    )
    assert res.exit_code == 0
    assert "--timeout-seconds" in seen_stmt["command"]
    assert seen_stmt["command"][seen_stmt["command"].index("--timeout-seconds") + 1] == "77.5"
    assert seen_stmt["timeout_seconds"] == pytest.approx(82.0)

    seen_filing: dict[str, Any] = {}

    def fake_subproc_run(cmd: list[str], **kwargs: Any) -> Any:
        seen_filing["cmd"] = cmd
        seen_filing["timeout"] = kwargs["timeout"]
        wire = json.dumps({
            "schema_version": "2.0",
            "status": "source_candidate",
            "filing": {"status": "source_candidate", "source_ref": {"source_id": "s1"}},
        }).encode("utf-8")
        return SimpleNamespace(returncode=0, stdout=wire, stderr=b"")

    monkeypatch.setattr(ffc.subprocess, "run", fake_subproc_run)
    out = ffc.resolve_filing_result({"company": "Test"}, filing_fetch_root=ff_root, source_ref_v2=True)
    assert out["status"] == "source_candidate"
    assert seen_filing["cmd"][seen_filing["cmd"].index("--timeout-seconds") + 1] == "222.0"
    assert seen_filing["timeout"] == pytest.approx(226.5)


def test_scoped_timeout_env_isolation_empty_grace_and_overflow_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ff_root = tmp_path / "ff"
    (ff_root / "scripts").mkdir(parents=True)
    (ff_root / "scripts" / "fetch_statements.py").write_text("# stub\n", encoding="utf-8")
    (ff_root / "scripts" / "fetch_filing.py").write_text("# stub\n", encoding="utf-8")
    catalog_cfg = tmp_path / "catalog.yaml"
    catalog_cfg.write_text("catalog: {}\n", encoding="utf-8")

    # Unrelated malformed env var must NOT break statement/filing/source-prep calls.
    monkeypatch.setenv("RF_COMPANY_WIKI_ROOT", "   ")
    monkeypatch.setenv(ENV_FILING_EXIT_GRACE_SECONDS, "")
    monkeypatch.delenv(ENV_STATEMENT_TIMEOUT_SECONDS, raising=False)
    monkeypatch.delenv(ENV_FILING_TIMEOUT_SECONDS, raising=False)
    # Empty RF_FILING_EXIT_GRACE_SECONDS="" must keep _FILING_FETCH_EXIT_GRACE_SECONDS.
    monkeypatch.setattr(ffc, "_FILING_FETCH_EXIT_GRACE_SECONDS", 7.25)

    seen_stmt_timeout: list[float] = []

    def fake_run_bounded(command: list[str], body: bytes, **kwargs: Any) -> Any:
        seen_stmt_timeout.append(kwargs["timeout_seconds"])
        wire = json.dumps({
            "schema_version": ffc.STATEMENTS_RESPONSE,
            "status": "not_found",
            "statements": [],
        }).encode("utf-8")
        return SimpleNamespace(returncode=0, stdout=wire, stderr=b"")

    monkeypatch.setattr(ffc, "run_bounded", fake_run_bounded)
    stmt_res = ffc.request_financial_statements(
        {"schema_version": "financial-statements-request/1"},
        filing_fetch_root=ff_root,
    )
    assert stmt_res.exit_code == 0
    assert seen_stmt_timeout == [pytest.approx(DEFAULT_STATEMENT_TIMEOUT_SECONDS + 7.25)]

    seen_filing_timeout: list[float] = []

    def fake_subproc_run(cmd: list[str], **kwargs: Any) -> Any:
        seen_filing_timeout.append(kwargs["timeout"])
        wire = json.dumps({
            "schema_version": "2.0",
            "status": "source_candidate",
            "filing": {"status": "source_candidate", "source_ref": {"source_id": "s1"}},
        }).encode("utf-8")
        return SimpleNamespace(returncode=0, stdout=wire, stderr=b"")

    monkeypatch.setattr(ffc.subprocess, "run", fake_subproc_run)
    filing_out = ffc.resolve_filing_result(
        {"company": "Test"}, filing_fetch_root=ff_root, source_ref_v2=True,
    )
    assert filing_out["status"] == "source_candidate"
    assert seen_filing_timeout == [pytest.approx(DEFAULT_FILING_TIMEOUT_SECONDS + 7.25)]

    # prepare_source_result also ignores unrelated malformed RF_COMPANY_WIKI_ROOT.
    seen_prep: list[float] = []
    monkeypatch.setattr(
        prep,
        "_run_filing_fetch",
        lambda req, cmd, rem: (seen_prep.append(rem), {
            "schema_version": "2.0",
            "status": "source_candidate",
            "filing": {"status": "source_candidate", "source_ref": {"source_id": "s1"}},
        })[1],
    )
    monkeypatch.setattr(
        prep,
        "_prepare_source_ref_v2",
        lambda *_a, **_kw: {"source_id": "s1"},
    )
    prep_out = prep.prepare_source_result({}, company_wiki_catalog_config=catalog_cfg)
    assert prep_out["source"] == {"source_id": "s1"}
    assert len(seen_prep) == 1 and seen_prep[0] > 0

    # Explicit timeout_seconds=10**400 fails closed via SettingsError (never OverflowError).
    with pytest.raises(SettingsError):
        ffc._statement_timeouts(cast(Any, 10**400))
    with pytest.raises(SettingsError):
        ffc._filing_timeouts(cast(Any, 10**400))

    bad_stmt = ffc.request_financial_statements(
        {"schema_version": "financial-statements-request/1"},
        timeout_seconds=cast(Any, 10**400),
        filing_fetch_root=ff_root,
    )
    assert bad_stmt.exit_code == 2
    assert bad_stmt.envelope["reason"] == "invalid_statement_timeout"

    with pytest.raises(ffc._ClientError) as exc_filing:
        ffc.resolve_filing_result(
            {"company": "Test"},
            timeout_seconds=cast(Any, 10**400),
            filing_fetch_root=ff_root,
        )
    assert exc_filing.value.error_code == "config_error"

    with pytest.raises(RuntimeError, match="invalid_source_preparation_timeout"):
        prep.prepare_source_result(
            {},
            company_wiki_catalog_config=catalog_cfg,
            timeout_seconds=cast(Any, 10**400),
        )


def test_write_admission_seal_translates_oserror_after_file_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    seal = tmp_path / "seals" / "seal.json"
    seal.parent.mkdir(parents=True)

    def raise_exists(*_args: Any, **_kwargs: Any) -> None:
        seal.write_bytes(b'{"peer":true}')
        raise FileExistsError("race")

    real_read_bytes = Path.read_bytes

    def fail_read(self: Path) -> bytes:
        if self == seal:
            raise OSError("unreadable after race")
        return real_read_bytes(self)

    monkeypatch.setattr(report_catalog_research_seal, "create_file_bytes", raise_exists)
    monkeypatch.setattr(Path, "read_bytes", fail_read)
    with pytest.raises(CatalogError) as exc_info:
        report_catalog_research_seal.write_admission_seal(tmp_path, seal, b'{"ok":true}')
    assert exc_info.value.code == "catalog_unavailable"


def test_schedule_register_forwards_explicit_config_and_filing_root(tmp_path: Path) -> None:
    import daily_t2_schedule
    import weekly_t3_schedule

    cfg = tmp_path / "source_catalog.yaml"
    ff_root = tmp_path / "filing-fetch"

    with patch("subprocess.run") as mock_daily:
        mock_daily.return_value.returncode = 0
        mock_daily.return_value.stderr = ""
        assert daily_t2_schedule.cmd_register(argparse.Namespace(config=cfg)) == 0
    daily_script = mock_daily.call_args[0][0][4]
    assert '" run-daily --config "' in daily_script
    assert str(cfg.resolve()) in daily_script

    with patch("subprocess.run") as mock_weekly:
        mock_weekly.return_value.returncode = 0
        mock_weekly.return_value.stderr = ""
        assert weekly_t3_schedule.cmd_register_weekly(argparse.Namespace(filing_fetch_root=ff_root)) == 0
    weekly_script = mock_weekly.call_args[0][0][4]
    assert '" run-weekly --filing-fetch-root "' in weekly_script
    assert str(ff_root.resolve()) in weekly_script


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
    venv_markers = (".venv/Scripts/python.exe", r".venv\Scripts\python.exe")
    offenders: list[str] = []
    for folder in ("config", "scripts", "tools", "e2e"):
        base = ROOT / folder
        for path in sorted(base.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            if path.suffix in {".pyc", ".pyo", ".png", ".pdf", ".zip"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if personal_marker in text or any(marker in text for marker in venv_markers):
                offenders.append(path.relative_to(ROOT).as_posix())
    assert offenders == [], offenders
