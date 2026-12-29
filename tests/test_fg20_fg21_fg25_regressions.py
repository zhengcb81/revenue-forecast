"""Regression tests for FG-20 (float-dust snap), FG-21a (safe failure reason
preservation & ISO-2 market candidates), and FG-25 (global ISO-4217 currencies)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from rf_forecast.engine.research.input_quantities import (  # noqa: E402
    convert_input_quantity,
    money_currency,
    same_money_currency,
)
from rf_forecast.reporting.revenue_report import _num  # noqa: E402
from rf_forecast.sources.filing_upstream_cause import (  # noqa: E402
    safe_failure_message,
    validated_failure_candidates,
)


def test_fg20_num_snaps_ieee754_subtraction_dust_to_zero():
    assert _num(8.3266727e-15) == "0.00"
    assert _num(-8.3266727e-15) == "0.00"
    assert _num(1e-13) == "0.00"
    # Genuine small coefficients must NOT be erased
    assert _num(0.0004) == "0.0004"
    assert _num(-0.00125) == "-0.00125"
    assert _num(1234.56) == "1,234.56"


def test_fg21a_safe_failure_message_preserves_snake_case_reason_and_blocks_raw_leaks():
    # Known upstream cause codes stay intact instead of collapsing to 'unspecified'
    msg = safe_failure_message(
        {
            "status": "ambiguous",
            "reason": "multiple_local_matches",
            "upstream_cause": {"code": "multiple_local_matches"},
        },
        prefix="filing_fetch",
    )
    assert msg == "filing_fetch: status=ambiguous: multiple_local_matches"

    msg_novel = safe_failure_message(
        {"status": "not_found", "reason": "reported_fiscal_year_unconfirmed"},
        prefix="filing_fetch",
    )
    assert msg_novel == "filing_fetch: status=not_found: reported_fiscal_year_unconfirmed"

    # Dirty strings (paths, URLs, spaces, uppercase) still collapse safely to unspecified
    msg_dirty = safe_failure_message(
        {"status": "not_found", "reason": "https://secret.example/token=abc failed"},
        prefix="filing_fetch",
    )
    assert msg_dirty == "filing_fetch: status=not_found: unspecified"


def test_fg21a_validated_failure_candidates_accepts_global_iso2_markets():
    candidates = validated_failure_candidates(
        [
            {"ticker": "EUZ.DE", "canonical_name": "Eckert & Ziegler SE", "market": "DE", "exchange": "XETRA"},
            {"ticker": "6861.T", "canonical_name": "Keyence Corp", "market": "JP", "exchange": "TSE"},
            {"ticker": "MSFT", "canonical_name": "Microsoft", "market": "US", "exchange": "NASDAQ"},
            {"ticker": "BAD", "canonical_name": "Invalid Market", "market": "EUROPE", "exchange": "X"},
        ]
    )
    assert candidates is not None
    assert [c["market"] for c in candidates] == ["DE", "JP", "US"]


@pytest.mark.parametrize("code", ["EUR", "GBP", "JPY", "CHF", "DKK", "TWD", "KRW", "CAD", "AUD", "SGD"])
def test_fg25_global_iso4217_currencies_supported(code: str):
    assert money_currency(code) == code.lower()
    assert same_money_currency(code, code.lower()) is True
    assert same_money_currency(code, "USD") is False
    rec = convert_input_quantity(1.5, input_unit=f"{code.lower()}_billion", engine_unit=f"{code.lower()}_million")
    assert rec["engine_value"] == pytest.approx(1500.0)
