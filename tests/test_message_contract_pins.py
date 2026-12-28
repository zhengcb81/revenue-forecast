"""Message-contract pins — verbatim text assertions for RF public source contracts."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

_RF_DEFAULT = ROOT / "scripts"
_CW_DEFAULT = ROOT.parent / "company-wiki" / "src" / "company_wiki" / "source_catalog"
if not _CW_DEFAULT.is_dir():
    _CW_DEFAULT = Path.home() / "Projects" / "company-wiki" / "src" / "company_wiki" / "source_catalog"

RF_SCRIPTS = Path(os.environ.get("GAPS_PIN_RF_SCRIPTS", _RF_DEFAULT))
CW_DIR = Path(os.environ.get("GAPS_PIN_CW_DIR", _CW_DEFAULT))

COUNTS_SENTENCE = (
    "parser/llm counts absent from the resolution envelope — fail "
    "closed instead of fabricating 0"
)


# --- #9: parser/llm counts fail-closed sentence ----------------------------


def test_counts_sentence_pinned_verbatim():
    import ast

    source = (RF_SCRIPTS / "rf_forecast/sources/source_preparation.py").read_text(encoding="utf-8")
    constants = [
        node.value for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    assert COUNTS_SENTENCE in constants


# --- #8: RF SourceRef lowercase SHA-256 -------------------------------------


def test_rf_source_ref_requires_a_lowercase_sha256_before_reader_io(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(RF_SCRIPTS))
    import rf_forecast.sources.company_wiki_source_reader_v2 as reader

    source = json.loads((ROOT / "tests" / "fixtures" / "cwp_source_ref_v2.json").read_text(encoding="utf-8"))
    source["content_sha256"] = "A" * 64

    def forbidden(*_args, **_kwargs):
        pytest.fail("invalid hash reached the source reader process")

    monkeypatch.setattr(reader, "_run_reader", forbidden)
    with pytest.raises(reader.SourceVersionTransportError) as failure:
        reader.open_source_version_v2(
            source_ref=source, catalog_config=tmp_path / "catalog.json",
            as_of_date="2026-07-18", expected_fiscal_year=2025,
        )
    assert str(failure.value) == "source_ref SHA-256 is invalid"


# --- #3: runner vocabulary is NOT product vocabulary (structural zero-hit) ---


def test_cases_json_declared_expectation_missing_absent_in_product():
    needle = "cases_json_declared_expectation_missing"
    for tree in (RF_SCRIPTS, CW_DIR):
        if not tree.is_dir():
            continue
        for path in tree.rglob("*.py"):
            assert needle not in path.read_text(encoding="utf-8", errors="replace"), (
                f"{needle!r} unexpectedly present in {path} — "
                f"it is RUNNER vocabulary (M01-M04 runner side), not product vocabulary")
