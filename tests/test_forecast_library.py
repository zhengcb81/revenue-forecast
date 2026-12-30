"""Unit tests for automatic read-only ForecastLibrary discovery and public_read/CLI wiring."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from test_recognition_bridge import forecast_document  # noqa: E402
from rf_forecast.catalog.forecast_library import (  # noqa: E402
    ForecastLibrary,
    LIBRARY_DETAIL_SCHEMA_VERSION,
    LIBRARY_SCHEMA_VERSION,
)
from rf_forecast.cli.revenue_forecast import run_forecast  # noqa: E402
from rf_forecast.common.pathless import is_physical_locator  # noqa: E402
from rf_forecast.public_read import ReportCatalogClient  # noqa: E402


def _write_company_output(
    root: Path,
    folder: str,
    *,
    company_name: str,
    currency: str = "USD",
    as_of_date: str = "2026-12-29",
    markdown: str = "# Forecast Report\n\nSummary body.",
) -> tuple[str, dict]:
    doc = copy.deepcopy(forecast_document())
    doc["company_name"] = company_name
    doc["currency"] = currency
    doc["as_of_date"] = as_of_date
    doc["forecast_version"] = "2026-12-29-v1"
    if currency != "USD":
        for param in doc.get("parameters", []):
            if param.get("currency") == "USD":
                param["currency"] = currency
            if isinstance(param.get("unit"), str):
                param["unit"] = param["unit"].replace("USD", currency)
        for claim in doc.get("evidence_claims", []):
            for uk in ("unit", "extracted_unit"):
                if isinstance(claim.get(uk), str):
                    claim[uk] = claim[uk].replace("USD", currency)
        for tgt in doc.get("management_targets", []):
            for k in ("raw_currency", "comparison_currency"):
                if tgt.get(k) == "USD":
                    tgt[k] = currency
            if isinstance(tgt.get("raw_unit"), str):
                tgt["raw_unit"] = tgt["raw_unit"].replace("USD", currency)
    result = run_forecast(doc)
    out_dir = root / "output" / folder
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "input.json").write_text(json.dumps(doc), encoding="utf-8")
    (out_dir / "forecast.json").write_text(json.dumps(result), encoding="utf-8")
    (out_dir / "forecast.md").write_text(markdown, encoding="utf-8")
    (out_dir / "snapshot.json").write_text(
        json.dumps({"snapshot_id": "a" * 64, "input_sha256": result["input_sha256"]}),
        encoding="utf-8",
    )
    return result["result_sha256"], result


def test_forecast_library_auto_discovers_new_output_without_restart(tmp_path: Path) -> None:
    (tmp_path / "artifacts" / "report_catalog").mkdir(parents=True)
    (tmp_path / "PLANNING_STATUS.md").write_text(
        "### P0 — 第一梯队\n"
        "| 1 | [x] | #1 | `ACME` | 艾克美(ACME) | 美股 | 最优 | 7.80 | 7.00 | 7.50 | 强 | 已建档 | 完成 |\n"
        "| 2 | [x] | #2 | `600989.SH` | 宝丰能源 | A股 | 最优 | 6.91 | 5.46 | 7.00 | 强 | 已建档 | 完成 |\n",
        encoding="utf-8",
    )
    _write_company_output(
        tmp_path,
        "acme-2026-12-29-v1",
        company_name="Acme Corp (NYSE: ACME)",
        currency="USD",
        markdown="# Acme Report\n\nChecked C:\\Users\\secret\\draft.txt and https://www.sec.gov/edgar.",
    )

    client = ReportCatalogClient(tmp_path)
    lib1 = client.list_library()
    assert lib1["schema_version"] == LIBRARY_SCHEMA_VERSION
    assert lib1["total"] == 1
    assert lib1["real_total"] == 1
    first = lib1["items"][0]
    assert first["ticker"] == "ACME"
    assert first["market"] == "US"
    assert first["queue_tier"] == "P0"
    assert first["queue_rank"] == 1
    assert first["display_name"] == "艾克美(ACME)"
    assert first["has_snapshot"] is True
    assert first["has_markdown"] is True

    detail = client.get_library_report(first["report_id"])
    assert detail["schema_version"] == LIBRARY_DETAIL_SCHEMA_VERSION
    assert detail["markdown"] is not None
    assert "C:\\Users\\secret" not in detail["markdown"]
    assert "https://www.sec.gov/edgar" in detail["markdown"]
    assert len(detail["segments"]) >= 1
    assert len(detail["growth_drivers"]) >= 1

    # Drop a brand-new forecast folder on disk — client must auto-discover on next read!
    _write_company_output(
        tmp_path,
        "baofeng-600989sh-2026-12-29-v1",
        company_name="Ningxia Baofeng Energy Group Co., Ltd. (600989.SH)",
        currency="CNY",
    )
    lib2 = client.list_library()
    assert lib2["total"] == 2
    assert lib2["catalog_revision"] != lib1["catalog_revision"]
    tickers = {item["ticker"] for item in lib2["items"]}
    assert tickers == {"ACME", "600989.SH"}
    bf = next(item for item in lib2["items"] if item["ticker"] == "600989.SH")
    assert bf["market"] == "CN"
    assert bf["currency"] == "CNY"
    assert bf["queue_tier"] == "P0"


def test_pathless_re_allows_https_urls_and_blocks_drive_paths() -> None:
    assert is_physical_locator("https://www.sec.gov/Archives/edgar/data/1/doc.htm") is False
    assert is_physical_locator("http://example.com/report") is False
    assert is_physical_locator("C:\\Users\\alice\\secret.json") is True
    assert is_physical_locator("D:/work/report.md") is True
    assert is_physical_locator("\\\\server\\share\\file.pdf") is True
    assert is_physical_locator("/Users/alice/report.pdf") is True


def test_report_catalog_cli_list_and_get_library_report(tmp_path: Path) -> None:
    (tmp_path / "artifacts" / "report_catalog").mkdir(parents=True)
    _write_company_output(
        tmp_path,
        "tsugami-01651hk-2026-12-29-v1",
        company_name="Precision Tsugami (China) Corporation Limited",
        currency="CNY",
    )
    cli = Path(__file__).resolve().parents[1] / "scripts" / "report_catalog_cli.py"
    list_proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(cli), "--owner-root", str(tmp_path), "list-library"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert list_proc.returncode == 0, list_proc.stderr
    listed = json.loads(list_proc.stdout)
    assert listed["schema_version"] == LIBRARY_SCHEMA_VERSION
    assert listed["total"] == 1
    assert listed["items"][0]["ticker"] == "01651.HK"
    assert listed["items"][0]["market"] == "HK"

    rid = listed["items"][0]["report_id"]
    det_proc = subprocess.run(
        [
            sys.executable, "-X", "utf8", str(cli),
            "--owner-root", str(tmp_path), "get-library-report", "--report-id", rid,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert det_proc.returncode == 0, det_proc.stderr
    detail = json.loads(det_proc.stdout)
    assert detail["schema_version"] == LIBRARY_DETAIL_SCHEMA_VERSION
    assert detail["report_id"] == rid


def test_forecast_library_rejects_unknown_report_id(tmp_path: Path) -> None:
    lib = ForecastLibrary(tmp_path)
    with pytest.raises(Exception) as exc_info:
        lib.get_library_report("rflib-does-not-exist")
    assert getattr(exc_info.value, "code", None) == "not_found"
