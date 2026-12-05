"""RF-G05: legitimate proof nesting has no depth cap; path leaks still refuse."""

from __future__ import annotations

from pathlib import Path

import pytest

from rf_forecast.catalog import report_catalog_source_alias as alias


def _nested(depth: int) -> dict:
    value: dict = {"evidence_ref": "urn:fixture:leaf", "note": "leaf"}
    for _ in range(depth - 1):
        value = {"child": value}
    return value


def test_forty_level_nested_proof_is_pathless():
    alias._assert_proof_pathless(_nested(40))


def test_two_hundred_level_nested_proof_is_pathless():
    alias._assert_proof_pathless(_nested(200))


def test_deep_https_locator_inside_nesting_is_accepted():
    value = _nested(40)
    cursor = value
    while "child" in cursor:
        cursor = cursor["child"]
    cursor["report_url"] = "https://www.example.com/reports/fy2025.pdf"
    alias._assert_proof_pathless(value)


def _leaks(absolute: str):
    """Host-neutral private locators; the drive-shaped form is composed."""
    return [
        absolute,
        {"nested": {"deeper": {"evidence_ref": absolute}}},
        {"evidence_list": [absolute]},
        {"report_url": "s:" + absolute},
    ]


def test_path_leaks_still_refuse_at_any_depth(tmp_path):
    absolute = str(Path(tmp_path.anchor) / "home" / "filing-private.pdf")
    for leak in _leaks(absolute):
        with pytest.raises(alias.IdentityBridgeError):
            alias._assert_proof_pathless(_nested(40) | {"leak": leak})
