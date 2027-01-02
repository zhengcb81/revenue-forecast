"""Regression tests for P2 batch CLI & lint parity friction fixes."""

from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rf_forecast.cli import financial_statement_source, fix_hashes, lint_input  # noqa: E402
from rf_forecast.reporting import revenue_backtest  # noqa: E402
from rf_forecast.reporting.forecast_application import run_forecast  # noqa: E402
from rf_forecast.reporting.forecast_output_validation import validate_published_forecast  # noqa: E402
from test_recognition_bridge import forecast_document  # noqa: E402


class LintEngineParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = forecast_document()

    def test_lint_catches_invalid_prompt_injection_status(self) -> None:
        data = copy.deepcopy(self.base)
        data["sources"][0]["capture"]["prompt_injection_status"] = "clean"
        fix_hashes.apply_hash_fixes(data)
        findings = lint_input.lint(data)
        blocking = [f for f in findings if f["category"] not in lint_input.ADVISORY_CATEGORIES]
        self.assertTrue(
            any("prompt-injection" in f["message"] or "prompt_injection" in f["message"] for f in blocking),
            findings,
        )

    def test_lint_catches_historical_revenue_wrong_value_key(self) -> None:
        data = copy.deepcopy(self.base)
        rec = data["historical_revenue"][0]
        rec["revenue"] = rec.pop("value")
        findings = lint_input.lint(data)
        blocking = [f for f in findings if f["category"] not in lint_input.ADVISORY_CATEGORIES]
        self.assertTrue(
            any(f["category"] == "engine_validation" and f["path"] == "historical_revenue" for f in blocking),
            findings,
        )

    def test_lint_catches_missing_research_coverage_revenue_mechanism(self) -> None:
        data = copy.deepcopy(self.base)
        growth_rec = next(r for r in data["research_coverage"] if r["dimension"] == "growth_curve")
        growth_rec.pop("revenue_mechanism", None)
        findings = lint_input.lint(data)
        blocking = [f for f in findings if f["category"] not in lint_input.ADVISORY_CATEGORIES]
        self.assertTrue(
            any("revenue_mechanism" in f["message"] for f in blocking),
            findings,
        )

    def test_lint_catches_management_target_invalid_measurement_basis(self) -> None:
        data = copy.deepcopy(self.base)
        if data.get("management_targets"):
            data["management_targets"][0]["measurement_basis"] = "invalid_basis"
        else:
            data["management_targets"] = [
                {
                    "target_id": "t_bad",
                    "description": "Bad basis",
                    "metric": "revenue",
                    "measurement_basis": "invalid_basis",
                    "perimeter": "consolidated",
                    "horizon": "FY2026",
                    "raw_value_kind": "numeric",
                    "stated_value": 165.0,
                    "unit": "USD million",
                    "treatment": "anchored_target",
                    "claim_ids": [],
                }
            ]
        findings = lint_input.lint(data)
        blocking = [f for f in findings if f["category"] not in lint_input.ADVISORY_CATEGORIES]
        self.assertTrue(
            any(f["category"] == "engine_validation" and f["path"] == "management_targets" for f in blocking),
            findings,
        )

    def test_lint_catches_segment_model_mismatch_across_scenarios(self) -> None:
        data = copy.deepcopy(self.base)
        data["segments"][0]["scenarios"]["low"]["model"] = "direct_growth"
        findings = lint_input.lint(data)
        blocking = [f for f in findings if f["category"] not in lint_input.ADVISORY_CATEGORIES]
        self.assertTrue(
            any(f["category"] == "engine_validation" and "same model" in f["message"] for f in blocking),
            findings,
        )


class BacktestSnapshotErgonomicsTests(unittest.TestCase):
    def test_create_defaults_version_from_input_preserving_input_sha256(self) -> None:
        data = forecast_document()
        data["forecast_version"] = "2027-01-02-v1"
        forecast = run_forecast(copy.deepcopy(data))
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "acme-2027-01-02-v1"
            bundle.mkdir()
            (bundle / "input.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            snap_path = bundle / "snapshot.json"

            # Omit --version and pass bundle directory directly.
            rc = revenue_backtest.main(["create", str(bundle), "--output", str(snap_path)])
            self.assertEqual(rc, 0)
            snapshot = json.loads(snap_path.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["forecast_version"], "2027-01-02-v1")
            self.assertEqual(snapshot["input_sha256"], forecast["input_sha256"])
            validate_published_forecast(snapshot["forecast_result"], snapshot["input_document"])

            # Without --overwrite, second create fails cleanly with guidance.
            stderr_buf = io.StringIO()
            with redirect_stderr(stderr_buf):
                rc_dup = revenue_backtest.main(["create", str(bundle), "--output", str(snap_path)])
            self.assertEqual(rc_dup, 2)
            self.assertIn("--overwrite", stderr_buf.getvalue())

            # With --overwrite, snapshot is atomically replaced.
            rc_over = revenue_backtest.main(
                ["create", str(bundle), "--output", str(snap_path), "--overwrite"]
            )
            self.assertEqual(rc_over, 0)

    def test_create_warns_when_explicit_version_overrides_input_version(self) -> None:
        data = forecast_document()
        data["forecast_version"] = "2027-01-02-v1"
        with tempfile.TemporaryDirectory() as tmp:
            inp = Path(tmp) / "input.json"
            snap = Path(tmp) / "snapshot.json"
            inp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            stderr_buf = io.StringIO()
            with redirect_stderr(stderr_buf):
                rc = revenue_backtest.main(
                    ["create", str(inp), "--version", "override-v2", "--output", str(snap)]
                )
            self.assertEqual(rc, 0)
            self.assertIn("overrides input.json forecast_version", stderr_buf.getvalue())
            snapshot = json.loads(snap.read_text(encoding="utf-8"))
            self.assertEqual(snapshot["forecast_version"], "override-v2")

    def test_create_requires_version_when_absent_from_both_cli_and_input(self) -> None:
        data = forecast_document()
        data.pop("forecast_version", None)
        with tempfile.TemporaryDirectory() as tmp:
            inp = Path(tmp) / "input.json"
            snap = Path(tmp) / "snapshot.json"
            inp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            stderr_buf = io.StringIO()
            with redirect_stderr(stderr_buf):
                rc = revenue_backtest.main(["create", str(inp), "--output", str(snap)])
            self.assertEqual(rc, 2)
            self.assertIn("forecast_version is required", stderr_buf.getvalue())


class DirectoryInputErgonomicsTests(unittest.TestCase):
    def test_cli_tools_accept_bundle_directory_path(self) -> None:
        data = forecast_document()
        data["evidence_claims"][0]["excerpt_sha256"] = "0" * 64
        root = Path(__file__).resolve().parents[1]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp) / "demo-bundle"
            bundle.mkdir()
            (bundle / "input.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

            # fix_hashes on directory resolves <dir>/input.json and writes back cleanly.
            self.assertEqual(fix_hashes.main([str(bundle), "--check"]), 2)
            self.assertEqual(fix_hashes.main([str(bundle)]), 0)
            self.assertEqual(fix_hashes.main([str(bundle), "--check"]), 0)

            # lint_input on directory resolves <dir>/input.json cleanly.
            self.assertEqual(lint_input.main([str(bundle)]), 0)

            # revenue_forecast CLI on directory resolves <dir>/input.json cleanly.
            proc = subprocess.run(
                [sys.executable, str(root / "scripts" / "revenue_forecast.py"), str(bundle), "--validate-only"],
                capture_output=True, text=True, encoding="utf-8", env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("valid", proc.stdout)

    def test_empty_directory_reports_clear_error_not_permission_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stderr_buf = io.StringIO()
            with redirect_stderr(stderr_buf):
                rc_fix = fix_hashes.main([tmp, "--check"])
            self.assertEqual(rc_fix, 2)
            self.assertIn("directory without input.json", stderr_buf.getvalue())

            stderr_buf2 = io.StringIO()
            with redirect_stderr(stderr_buf2):
                rc_lint = lint_input.main([tmp])
            self.assertEqual(rc_lint, 2)
            self.assertIn("directory without input.json", stderr_buf2.getvalue())


class FinancialStatementSourcePrettyTests(unittest.TestCase):
    def test_pretty_flag_formats_indented_json_and_default_stays_compact(self) -> None:
        fake_result = mock.Mock(
            envelope={"schema_version": "rf-financial-statements/1", "status": "ok", "rows": [1]},
            exit_code=0,
            diagnostics=b"",
        )
        with tempfile.TemporaryDirectory() as tmp:
            req_path = Path(tmp) / "req.json"
            req_path.write_text(json.dumps({"entity": "Acme"}), encoding="utf-8")

            with mock.patch.object(
                financial_statement_source, "request_financial_statements", return_value=fake_result
            ):
                compact_buf = io.BytesIO()
                with mock.patch.object(sys, "stdout", mock.Mock(buffer=compact_buf)):
                    rc = financial_statement_source.main(["--request-file", str(req_path)])
                self.assertEqual(rc, 0)
                compact_text = compact_buf.getvalue().decode("utf-8")
                self.assertEqual(len(compact_text.strip().splitlines()), 1)

                pretty_buf = io.BytesIO()
                with mock.patch.object(sys, "stdout", mock.Mock(buffer=pretty_buf)):
                    rc_pretty = financial_statement_source.main(
                        ["--request-file", str(req_path), "--pretty"]
                    )
                self.assertEqual(rc_pretty, 0)
                pretty_text = pretty_buf.getvalue().decode("utf-8")
                self.assertGreater(len(pretty_text.strip().splitlines()), 1)
                self.assertEqual(json.loads(pretty_text), json.loads(compact_text))


if __name__ == "__main__":
    unittest.main()
