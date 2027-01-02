from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from test_data_contract import finalize_contract  # noqa: E402
from test_recognition_bridge import add_parameter, forecast_document  # noqa: E402
from rf_forecast.cli import lint_input  # noqa: E402


def _usage_platform_doc(base: dict) -> tuple[dict, str, str]:
    """Return an engine-valid document whose Segment 0 uses usage_platform."""
    data = copy.deepcopy(base)
    seg = data["segments"][0]
    years = data["forecast_years"]
    for scenario, mult in (("low", 1.0), ("base", 1.1), ("high", 1.2)):
        act_ids = [
            add_parameter(
                data, f"up_act_{scenario}_{year}", 100.0 * mult ** (year - 2025),
                year, scenario, dimension="activity",
            )
            for year in years
        ]
        rate_ids = [
            add_parameter(
                data, f"up_rate_{scenario}_{year}", 1.0,
                year, scenario, dimension="revenue_per_activity",
            )
            for year in years
        ]
        seg["scenarios"][scenario] = {
            "model": "usage_platform",
            "driver_parameter_ids": {
                "eligible_activity": act_ids,
                "monetization_rate": rate_ids,
            },
            "rationale": f"{scenario} usage platform test",
        }
    base_driver_ids = [
        pid
        for s in data["segments"]
        for ids in s["scenarios"]["base"]["driver_parameter_ids"].values()
        for pid in ids
    ]
    growth_rec = next(r for r in data["research_coverage"] if r["dimension"] == "growth_curve")
    growth_rec["parameter_ids"] = base_driver_ids
    data["growth_driver_tree"]["drivers"][0]["parameter_ids"] = [f"up_act_base_{years[0]}"]
    finalize_contract(data)
    return data, f"up_act_base_{years[0]}", f"up_act_base_{max(years)}"


def _direct_growth_doc(base: dict) -> tuple[dict, str]:
    """Return an engine-valid document whose Segment 0 uses direct_growth."""
    data = copy.deepcopy(base)
    seg = data["segments"][0]
    years = data["forecast_years"]
    for scenario, rate in (("low", 0.0), ("base", 0.1), ("high", 0.2)):
        rate_ids = [
            add_parameter(
                data, f"dg_rate_{scenario}_{year}", rate,
                year, scenario, dimension="ratio",
            )
            for year in years
        ]
        seg["scenarios"][scenario] = {
            "model": "direct_growth",
            "driver_parameter_ids": {"growth_rate": rate_ids},
            "rationale": f"{scenario} direct growth test",
        }
    base_driver_ids = [
        pid
        for s in data["segments"]
        for ids in s["scenarios"]["base"]["driver_parameter_ids"].values()
        for pid in ids
    ]
    growth_rec = next(r for r in data["research_coverage"] if r["dimension"] == "growth_curve")
    growth_rec["parameter_ids"] = base_driver_ids
    data["growth_driver_tree"]["drivers"][0]["parameter_ids"] = [f"dg_rate_base_{years[0]}"]
    finalize_contract(data)
    return data, f"dg_rate_base_{years[0]}"


class LintTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = forecast_document()

    def test_clean_doc_has_zero_findings(self) -> None:
        self.assertEqual(lint_input.lint(self.base), [])

    def test_minimal_two_key_capture_passes_lint(self) -> None:
        # FG-04: minimal 2-key capture ({captured_date, snapshot_sha256}) with no
        # receipt_sha256/host_receipt and claims omitting capture_receipt_sha256 passes.
        data = copy.deepcopy(self.base)
        source = data["sources"][0]
        sha = source["capture"]["snapshot_sha256"]
        source["capture"] = {
            "captured_date": source["capture"]["captured_date"],
            "snapshot_sha256": sha,
        }
        for claim in data["evidence_claims"]:
            if claim["source_id"] == source["source_id"]:
                claim.pop("capture_receipt_sha256", None)
        self.assertEqual(lint_input.lint(data), [])

    def test_nine_key_capture_without_host_receipt_passes_lint(self) -> None:
        # FG-04: 9-key CWP capture (no host_receipt) passes lint cleanly after hash sync.
        from rf_forecast.cli import fix_hashes

        data = copy.deepcopy(self.base)
        data["sources"][0]["capture"].pop("host_receipt", None)
        fix_hashes.apply_hash_fixes(data)
        self.assertEqual(lint_input.lint(data), [])

    def test_secondary_external_source_without_capture_passes_lint(self) -> None:
        data = copy.deepcopy(self.base)
        data["sources"].append(
            {
                "source_id": "industry_ref",
                "source_type": "industry_association",
                "title": "Benchmark",
                "publisher": "Association",
                "url": "https://www.example-industry.org/note",
                "published_date": "2026-06-01",
                "page_or_section": "Table 1",
            }
        )
        self.assertEqual(lint_input.lint(data), [])

    def test_growth_driver_claim_accepts_driver_id_or_evidence_id(self) -> None:
        # FG-08: lint agrees with drivers.py accepting target_id == driver_id or evidence_id.
        data = copy.deepcopy(self.base)
        driver = data["growth_driver_tree"]["drivers"][0]
        cid = driver["evidence_nodes"][0]["claim_ids"][0]
        claim = next(c for c in data["evidence_claims"] if c["claim_id"] == cid)
        claim["target_id"] = driver["driver_id"]
        self.assertEqual(lint_input.lint(data), [])

        claim["target_id"] = "wrong_target_id"
        findings = lint_input.lint(data)
        self.assertTrue(
            any(
                f["category"] == "reference"
                and f"target_id='{driver['evidence_nodes'][0]['evidence_id']}' (or '{driver['driver_id']}')" in f["message"]
                for f in findings
            ),
            findings,
        )

    def test_additive_capture_metadata_key_passes_lint(self) -> None:
        # Open-key capture contract (Wave D3): additive keys on capture are
        # tolerated cleanly; only missing required fields or non-object captures fail.
        data = copy.deepcopy(self.base)
        data["sources"][0]["capture"]["additive_metadata"] = "x"
        from rf_forecast.cli import fix_hashes

        fix_hashes.apply_hash_fixes(data)
        self.assertEqual(lint_input.lint(data), [])

    def test_detects_non_object_capture(self) -> None:
        data = copy.deepcopy(self.base)
        data["sources"][0]["capture"] = "not-an-object"
        findings = lint_input.lint(data)
        self.assertTrue(any(f["category"] == "capture_shape" for f in findings), findings)

    def test_fewer_than_nine_research_dimensions_is_advisory_not_blocking(self) -> None:
        # RF-G13 alignment: < 9 dimensions is an advisory gap, never a blocking error;
        # duplicate dimension names remain blocking.
        data = copy.deepcopy(self.base)
        data["research_coverage"] = data["research_coverage"][:4]
        findings = lint_input.lint(data)
        self.assertTrue(
            any(f["category"] == "research-coverage-gaps" and f["severity"] == "advisory" for f in findings),
            findings,
        )
        blocking = [f for f in findings if f["category"] not in lint_input.ADVISORY_CATEGORIES]
        self.assertEqual(blocking, [])

        dup = copy.deepcopy(self.base)
        dup["research_coverage"].append(copy.deepcopy(dup["research_coverage"][0]))
        dup_findings = lint_input.lint(dup)
        self.assertTrue(
            any(f["category"] == "aggregate" and "duplicate" in f["message"] for f in dup_findings),
            dup_findings,
        )

    def test_assumption_and_derived_parameters_allow_omitted_source_ids(self) -> None:
        # Align with contracts.document.validate_parameters: source_ids defaults
        # to [] on assumptions/derived_facts, while reported_fact/management_guidance
        # still require source_ids.
        data = copy.deepcopy(self.base)
        data["parameters"].append(
            {
                "parameter_id": "unsourced_assumption",
                "kind": "analyst_assumption",
                "value": 0.1,
                "unit": "ratio",
                "dimension": "ratio",
                "time_basis": "annual",
                "period": "FY2026",
                "definition": "assumption without explicit source_ids key",
                "rationale": "sensitivity context",
            }
        )
        data["parameters"].append(
            {
                "parameter_id": "derived_no_sources",
                "kind": "derived_fact",
                "value": 100.0,
                "unit": "USD million",
                "currency": "USD",
                "scale": "million",
                "dimension": "revenue",
                "time_basis": "annual",
                "period": "FY2025",
                "definition": "derived fact without source_ids key",
                "formula": "x0",
                "input_parameter_ids": ["segment_a_base"],
            }
        )
        self.assertEqual(lint_input.lint(data), [])

        missing_fact = copy.deepcopy(self.base)
        del missing_fact["parameters"][0]["source_ids"]
        findings = lint_input.lint(missing_fact)
        self.assertTrue(
            any(f["category"] == "parameter_shape" and "source_ids" in f["message"] for f in findings),
            findings,
        )

    def test_detects_missing_capture_key(self) -> None:
        data = copy.deepcopy(self.base)
        del data["sources"][0]["capture"]["captured_date"]
        findings = lint_input.lint(data)
        self.assertTrue(any(f["category"] == "capture_shape" for f in findings), findings)

    def test_detects_ghost_source_id(self) -> None:
        data = copy.deepcopy(self.base)
        data["parameters"][0]["source_ids"] = ["ghost_source"]
        findings = lint_input.lint(data)
        self.assertTrue(any("ghost_source" in f["message"] for f in findings), findings)

    def test_detects_claim_target_mismatch(self) -> None:
        data = copy.deepcopy(self.base)
        claim = next(c for c in data["evidence_claims"] if c["target_type"] == "parameter")
        claim["target_id"] = "segment_b_base"
        findings = lint_input.lint(data)
        self.assertTrue(
            any(f["category"] == "reference" and "does not support" in f["message"] for f in findings),
            findings,
        )

    def test_detects_stale_receipt_and_excerpt_hashes(self) -> None:
        data = copy.deepcopy(self.base)
        data["sources"][0]["capture"]["receipt_sha256"] = "0" * 64
        data["evidence_claims"][0]["excerpt_sha256"] = "0" * 64
        findings = lint_input.lint(data)
        self.assertGreaterEqual([f["category"] for f in findings].count("hash"), 2, findings)

    def test_detects_attribution_weight_not_one(self) -> None:
        data = copy.deepcopy(self.base)
        data["growth_driver_tree"]["drivers"][0]["segment_attribution"][0]["weight"] = 0.8
        findings = lint_input.lint(data)
        self.assertTrue(
            any(f["category"] == "aggregate" and "weight" in f["message"] for f in findings),
            findings,
        )

    def test_collect_all_reports_independent_violations(self) -> None:
        data = copy.deepcopy(self.base)
        data["parameters"][0]["source_ids"] = ["ghost_source"]
        data["evidence_claims"][0]["excerpt_sha256"] = "0" * 64
        data["growth_driver_tree"]["drivers"][0]["segment_attribution"][0]["weight"] = 0.8
        findings = lint_input.lint(data)
        categories = {f["category"] for f in findings}
        self.assertIn("reference", categories)
        self.assertIn("hash", categories)
        self.assertIn("aggregate", categories)
        self.assertGreaterEqual(len(findings), 3)


class LintCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = forecast_document()
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, data: dict) -> str:
        path = os.path.join(self.dir, "input.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        return path

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        root = Path(__file__).resolve().parents[1]
        cmd = [sys.executable, str(root / "scripts" / "lint_input.py"), *args]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)

    def test_clean_doc_exit_0(self) -> None:
        result = self._run(self._write(copy.deepcopy(self.base)))
        self.assertEqual(result.returncode, 0)

    def test_findings_exit_2(self) -> None:
        data = copy.deepcopy(self.base)
        data["parameters"][0]["source_ids"] = ["ghost_source"]
        result = self._run(self._write(data))
        self.assertEqual(result.returncode, 2)
        self.assertIn("ghost_source", result.stdout + result.stderr)

    def test_fewer_than_nine_research_dimensions_cli_exits_0(self) -> None:
        data = copy.deepcopy(self.base)
        data["research_coverage"] = data["research_coverage"][:4]
        result = self._run(self._write(data))
        self.assertEqual(result.returncode, 0)
        self.assertIn("[advisory/research-coverage-gaps]", result.stdout + result.stderr)

    def test_conclusion_digit_without_claim_warns(self) -> None:
        # FG-06: advisory heuristic warns with [advisory/conclusion-facts] and exits 0 (never blocks).
        data = copy.deepcopy(self.base)
        record = next(r for r in data["research_coverage"] if r["dimension"] == "policy")
        record["conclusion"] = "市場規模預計年增長7%但無任何 claim 背書"
        record["parameter_ids"] = []
        result = self._run("--check-conclusion-facts", self._write(data))
        self.assertEqual(result.returncode, 0)
        output = result.stdout + result.stderr
        self.assertIn("[advisory/conclusion-facts]", output)
        self.assertIn("policy", output)

    def test_advisory_plus_blocking_still_exits_2(self) -> None:
        # FG-06: blocking structural/reference errors still exit 2 alongside advisory warnings.
        data = copy.deepcopy(self.base)
        data["parameters"][0]["source_ids"] = ["ghost_source"]
        record = next(r for r in data["research_coverage"] if r["dimension"] == "policy")
        record["conclusion"] = "市場規模預計年增長7%但無任何 claim 背書"
        record["parameter_ids"] = []
        result = self._run("--check-conclusion-facts", self._write(data))
        self.assertEqual(result.returncode, 2)
        output = result.stdout + result.stderr
        self.assertIn("[reference]", output)
        self.assertIn("[advisory/conclusion-facts]", output)

    def test_conclusion_non_financial_standards_dates_and_citations_ignored(self) -> None:
        # FG-06: standards, SEC forms, locators, index/product names, dates & period shorthands
        # must not generate false-positive conclusion-facts warnings.
        data = copy.deepcopy(self.base)
        record = next(r for r in data["research_coverage"] if r["dimension"] == "policy")
        record["conclusion"] = (
            "Per ASC 606, ASC 205, IFRS 15, Rule 10b5-1, Reg S-X Article 11 / Art. 11, "
            "Section 13, Form 10-K, Form 10-Q, Form 8-K, 8-K/A, and 20-F (Item 1A, Item 7, "
            "Note 1, Note 12, Exhibit 99, Exhibit 99.1, Ex. 99.2, p.52, pp.48-49), "
            "tracking S&P 500, S&P 100, 451 Research, and 0DTE on 2026-10-27, Oct 27, 2026, "
            "July 1, 2026, Nov 17/18, Jan 1 across 9M 2026, Q1-Q4, H1/H2, 3Y, 12m, 24m, FY2025."
        )
        record["parameter_ids"] = []
        result = self._run("--check-conclusion-facts", self._write(data))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(lint_input.lint(data, check_conclusion_facts=True), [])

    def test_conclusion_digit_strips_trailing_punctuation(self) -> None:
        # FG-06: trailing commas/periods are stripped so tokens like '99,,' or '23,' or '2026.' never appear.
        tokens = lint_input._conclusion_digit_tokens(
            "In 2026., margins reached 23, and segment mix hit 99,, while dollar sales rose $50m."
        )
        self.assertEqual(tokens, ["23", "99", "50"])

    def test_conclusion_digit_with_claim_passes(self) -> None:
        # Phase 17.3 正向护栏: 同记录引用的 claim excerpt 含该数字 → 0 findings
        data = copy.deepcopy(self.base)
        import hashlib
        record = next(r for r in data["research_coverage"] if r["dimension"] == "growth_curve")
        driver_pid = record["parameter_ids"][0]
        claim = next(
            c for c in data["evidence_claims"]
            if c["target_type"] == "parameter" and c["target_id"] == driver_pid
        )
        claim["excerpt"] = "來源摘錄：雲收入同比增長7%"
        claim["excerpt_sha256"] = hashlib.sha256(claim["excerpt"].encode("utf-8")).hexdigest()
        record["conclusion"] = "模型驅動收入路徑年增長7%（有 claim 背書）"
        result = self._run("--check-conclusion-facts", self._write(data))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_sensitivity_absolute_level_param_pre_terminal_warns(self) -> None:
        # FG-09: advisory-only heuristic prints [advisory/sensitivity-propagation] and exits 0.
        data, pid_early, _pid_term = _usage_platform_doc(self.base)
        data["sensitivity_tests"] = [
            {"name": "pre-terminal", "parameter_id": pid_early, "shock_type": "percent", "shock_value": 0.1},
        ]
        result = self._run("--check-sensitivity-propagation", self._write(data))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = result.stdout + result.stderr
        self.assertIn("[advisory/sensitivity-propagation]", output)
        self.assertIn(pid_early, output)

    def test_sensitivity_pre_terminal_suppressed_when_terminal_test_exists_on_same_driver(self) -> None:
        # FG-09: suppress noise when a terminal-year sensitivity test already covers the same segment/driver.
        data, pid_early, pid_term = _usage_platform_doc(self.base)
        data["sensitivity_tests"] = [
            {"name": "early", "parameter_id": pid_early, "shock_type": "percent", "shock_value": 0.1},
            {"name": "terminal", "parameter_id": pid_term, "shock_type": "percent", "shock_value": 0.1},
        ]
        self.assertEqual(lint_input.lint(data, check_sensitivity_propagation=True), [])
        result = self._run("--check-sensitivity-propagation", self._write(data))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("sensitivity-propagation", result.stdout + result.stderr)

    def test_sensitivity_terminal_param_passes(self) -> None:
        # Phase 17.4 正向护栏: 终期年参数（usage_platform 绝对水平型但年份==终期）→ 0 findings
        # （真正触发 year >= terminal_year 短路分支，而非依赖模型传播型）
        data, _pid_early, pid_term = _usage_platform_doc(self.base)
        data["sensitivity_tests"] = [
            {"name": "terminal", "parameter_id": pid_term, "shock_type": "percent", "shock_value": 0.1},
        ]
        result = self._run("--check-sensitivity-propagation", self._write(data))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_sensitivity_growth_rate_param_passes(self) -> None:
        # Phase 17.4 正向护栏: direct_growth growth_rate 为传播型 → 0 findings
        data, pid = _direct_growth_doc(self.base)
        data["sensitivity_tests"] = [
            {"name": "growth-rate", "parameter_id": pid, "shock_type": "percent", "shock_value": 0.1},
        ]
        result = self._run("--check-sensitivity-propagation", self._write(data))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class LintHeuristicInProcessTests(unittest.TestCase):
    """In-process coverage for the opt-in heuristics (subprocess CLI tests are
    invisible to the coverage run, so the flag branches need direct calls)."""

    def setUp(self) -> None:
        self.base = forecast_document()

    def test_conclusion_facts_flag_reports_in_process(self) -> None:
        data = copy.deepcopy(self.base)
        record = next(r for r in data["research_coverage"] if r["dimension"] == "policy")
        record["conclusion"] = "市場規模預計年增長7%但無任何 claim 背書"
        record["parameter_ids"] = []
        findings = lint_input.lint(data, check_conclusion_facts=True)
        self.assertTrue(any(f["category"] == "conclusion-facts" for f in findings), findings)
        # 默认关闭（向后兼容护栏）
        self.assertFalse(any(f["category"] == "conclusion-facts" for f in lint_input.lint(data)))

    def test_sensitivity_propagation_flag_reports_in_process(self) -> None:
        data = copy.deepcopy(self.base)
        segment = data["segments"][0]
        pid = f"0_base_{data['forecast_years'][0]}"
        segment["scenarios"]["base"] = {
            "model": "usage_platform",
            "driver_parameter_ids": {"eligible_activity": [pid], "monetization_rate": []},
            "rationale": "in-process coverage",
        }
        data["sensitivity_tests"] = [
            {"name": "t", "parameter_id": pid, "shock_type": "percent", "shock_value": 0.1},
        ]
        findings = lint_input.lint(data, check_sensitivity_propagation=True)
        self.assertTrue(any(f["category"] == "sensitivity-propagation" for f in findings), findings)
        # 默认关闭（向后兼容护栏）
        self.assertFalse(any(f["category"] == "sensitivity-propagation" for f in lint_input.lint(data)))

    def test_odd_number_token_does_not_crash(self) -> None:
        # 审查回归（B1 Important）: "1.2.3" 类 token 通过数字正则但不是 float，
        # 启发式必须不崩溃（lint "never raises" 契约）
        data = copy.deepcopy(self.base)
        record = next(r for r in data["research_coverage"] if r["dimension"] == "policy")
        record["conclusion"] = "版本1.2.3已部署，增長7%，2026.06.18公告"
        record["parameter_ids"] = []
        findings = lint_input.lint(data, check_conclusion_facts=True)
        self.assertTrue(any(f["category"] == "conclusion-facts" for f in findings), findings)

    def test_management_communication_conclusion_facts_in_process(self) -> None:
        data = copy.deepcopy(self.base)
        record = next(r for r in data["management_communication_coverage"] if r["category"] == "latest_annual_filing")
        record["conclusion"] = "董事會公告披露回購金額7億元"
        record["material_revenue_target_ids"] = []
        findings = lint_input.lint(data, check_conclusion_facts=True)
        self.assertTrue(any(f["category"] == "conclusion-facts" for f in findings), findings)


class MainInProcessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = forecast_document()
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _path(self, data: dict) -> str:
        path = os.path.join(self.dir, "i.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False)
        return path

    def test_main_clean_returns_0(self) -> None:
        self.assertEqual(lint_input.main([self._path(copy.deepcopy(self.base))]), 0)

    def test_main_findings_return_2(self) -> None:
        data = copy.deepcopy(self.base)
        data["parameters"][0]["source_ids"] = ["ghost_source"]
        self.assertEqual(lint_input.main([self._path(data)]), 2)

    def test_main_bad_json_returns_2(self) -> None:
        path = os.path.join(self.dir, "bad.json")
        Path(path).write_text("{x", encoding="utf-8")
        self.assertEqual(lint_input.main([path]), 2)

    def test_main_non_object_input_returns_2(self) -> None:
        path = os.path.join(self.dir, "arr.json")
        Path(path).write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(lint_input.main([path]), 2)


if __name__ == "__main__":
    unittest.main()
