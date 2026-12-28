"""ZR-702: single source of truth for the schema input field
contracts (REV-01/03).

The REQUIRED/OPTIONAL tuples below are the ONLY definition of the statically
linted field sets; ``lint_input`` imports them (it no longer carries its
own copy), and tests pin generator/validator consistency against them.
"""

from __future__ import annotations

TOP_LEVEL_REQUIRED = (
    "schema_version",
    "company_name",
    "as_of_date",
    "currency",
    "unit",
    "fiscal_year_end",
    "base_year",
    "forecast_years",
    "sources",
    "parameters",
    "segments",
    "reported_total_revenue_parameter_id",
    "historical_revenue",
    "research_coverage",
)

# Slimmed capture contract aligned with contracts.evidence.validate_source_capture:
# only captured_date and snapshot_sha256 are required on a present capture object;
# all ceremony / host-attestation fields are optional and validated only when present.
CAPTURE_REQUIRED = (
    "captured_date",
    "snapshot_sha256",
)

CAPTURE_OPTIONAL = (
    "capture_schema_version",
    "capture_method",
    "tool_name",
    "tool_call_id",
    "content_treatment",
    "prompt_injection_status",
    "host_receipt",
    "receipt_sha256",
)

CAPTURE_KNOWN = CAPTURE_REQUIRED + CAPTURE_OPTIONAL

CLAIM_REQUIRED = (
    "claim_id",
    "source_id",
    "target_type",
    "target_id",
    "support_type",
    "locator",
    "excerpt",
    "excerpt_sha256",
    "content_sha256",
    "verification_status",
)

PARAMETER_REQUIRED = (
    "parameter_id",
    "kind",
    "value",
    "unit",
    "period",
    "definition",
    "source_ids",
)

__all__ = [
    "TOP_LEVEL_REQUIRED",
    "CAPTURE_REQUIRED",
    "CAPTURE_OPTIONAL",
    "CAPTURE_KNOWN",
    "CLAIM_REQUIRED",
    "PARAMETER_REQUIRED",
]
