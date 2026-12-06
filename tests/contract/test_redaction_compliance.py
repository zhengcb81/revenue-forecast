"""SB-6 compliance: the production redactor clears every synthetic credential.

This is the RF carrier of the ecosystem-wide 32-vector redaction suite
(``p3-remediation-spec.md`` §2).  It binds this repository's real production
function ``rf_local_diagnostics.redact_text``, so a regression in the shipped
redactor fails here.

When ``P3-00 v2`` lands ``anti_trick_gate_spec.compliance_redaction``, replace
the local ``VECTORS``/``BENIGN`` tables with a single call to
``assert_redaction_compliance(redact_text)``; the vector contents below are
verbatim from the spec and must not be relaxed.
"""

from __future__ import annotations

import pytest

from tools.anti_trick_gate_spec.compliance_redaction import assert_redaction_compliance
from rf_forecast.observability.rf_local_diagnostics import redact_facts, redact_text

# (vector id, synthetic input, substrings that must not survive redaction)
VECTORS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("V01", "Authorization: Bearer synth_bearer_alpha987654321", ("synth_bearer_alpha987654321",)),
    ("V02", "authorization: bearer synth_lower_tok_88776655", ("synth_lower_tok_88776655",)),
    ("V03", "Authorization: Basic c3ludGhfdXNlcjpzeW50aF9wYXNz", ("c3ludGhfdXNlcjpzeW50aF9wYXNz",)),
    ("V04", "Authorization: Token synth_drf_token_44556677", ("synth_drf_token_44556677",)),
    ("V05", "Authorization: synth_raw_auth_99887766", ("synth_raw_auth_99887766",)),
    ("V06", "Proxy-Authorization: Basic cHJveHlfdXNlcjpwcm94eV9wYXNz", ("cHJveHlfdXNlcjpwcm94eV9wYXNz",)),
    ("V07", "Authorization: Bearer\r\n\tsynth_folded_bearer_crlf01", ("synth_folded_bearer_crlf01",)),
    ("V08", "Authorization: Basic\r\n  c3ludGhfZm9sZGVkX2Jhc2ljMDI=", ("c3ludGhfZm9sZGVkX2Jhc2ljMDI=",)),
    ("V09", "Authorization:\n  Bearer synth_folded_hdr_lf03", ("synth_folded_hdr_lf03",)),
    ("V10", "'Authorization: Bearer\\r\\n\\tsynth_repr_folded_04'", ("synth_repr_folded_04",)),
    ("V11", "failed request with Bearer synth_bare_bearer_05", ("synth_bare_bearer_05",)),
    ("V12", "Bearer\n\tsynth_bare_folded_bearer_06", ("synth_bare_folded_bearer_06",)),
    ("V13", "upstream rejected Basic c3ludGhfYmFyZV9iYXNpY18wNw==", ("c3ludGhfYmFyZV9iYXNpY18wNw==",)),
    ("V14", "Basic\r\n  c3ludGhfYmFyZV9mb2xkZWRfMDg=", ("c3ludGhfYmFyZV9mb2xkZWRfMDg=",)),
    (
        "V15",
        "Cookie: session_id=synth_cookie_val_09; csrftoken=synth_csrf_10",
        ("synth_cookie_val_09", "synth_csrf_10"),
    ),
    ("V16", "Set-Cookie: sid=synth_setcookie_11; HttpOnly; Secure", ("synth_setcookie_11",)),
    ("V17", "X-API-Key: synth_xapikey_header_12", ("synth_xapikey_header_12",)),
    ("V18", "https://synth_u1:synth_p1_secret@api.example.invalid/v1", ("synth_p1_secret",)),
    ("V19", "https://synth_single_url_tok_13@git.example.invalid/repo.git", ("synth_single_url_tok_13",)),
    ("V20", "wss://synth_ws_user:synth_ws_pass_14@stream.example.invalid/ws", ("synth_ws_pass_14",)),
    ("V21", "postgresql://synth_pg:synth_pg_pass_15@127.0.0.1:5432/db", ("synth_pg_pass_15",)),
    (
        "V22",
        "redis://:synth_redis_pwd_16@127.0.0.1:6379/0 socks5://u:synth_socks_17@127.0.0.1:1080",
        ("synth_redis_pwd_16", "synth_socks_17"),
    ),
    ("V23", "ftp://synth_ftp:synth_ftp_pwd_18@files.example.invalid/a.pdf", ("synth_ftp_pwd_18",)),
    (
        "V24",
        "GET /q?api_key=synth_qkey_19&access_token=synth_qtok_20&token=synth_qtok_21",
        ("synth_qkey_19", "synth_qtok_20", "synth_qtok_21"),
    ),
    (
        "V25",
        '{"password": "synth_json_pwd_22", "client_secret": "synth_json_sec_23"}',
        ("synth_json_pwd_22", "synth_json_sec_23"),
    ),
    (
        "V26",
        "API_SECRET=synth_env_sec_24 DEEPSEEK_API_KEY=synth_env_ds_25",
        ("synth_env_sec_24", "synth_env_ds_25"),
    ),
    (
        "V27",
        "key1=sk-1234567890 key2=sk-proj-SynthLongKeyAbCdEf1234567890",
        ("sk-1234567890", "SynthLongKeyAbCdEf1234567890"),
    ),
    ("V28", "tavily=tvly-synth9876543210abcdef", ("tvly-synth9876543210abcdef",)),
    (
        "V29",
        "ghp_SynthPat0123456789 gho_SynthOauth0123456789 ghu_SynthUsr0123456789 "
        "ghs_SynthSrv0123456789 ghr_SynthRef0123456789",
        (
            "SynthPat0123456789",
            "SynthOauth0123456789",
            "SynthUsr0123456789",
            "SynthSrv0123456789",
            "SynthRef0123456789",
        ),
    ),
    (
        "V30",
        "AIzaSySynthShort12 AIzaSySynthLongKey0123456789abcdef",
        ("AIzaSySynthShort12", "AIzaSySynthLongKey0123456789abcdef"),
    ),
    (
        "V31",
        "Traceback (most recent call last):\n"
        "RuntimeError: https://u:synth_tb_pwd_26@host failed Authorization: Bearer\n\tsynth_tb_tok_27",
        ("synth_tb_pwd_26", "synth_tb_tok_27"),
    ),
    (
        "V32",
        '{"err": "Authorization: Basic\\n  c3ludGhfZXNjX2Jhc2ljXzI4", "cookie": "Cookie: k=synth_ck_29"}',
        ("c3ludGhfZXNjX2Jhc2ljXzI4", "synth_ck_29"),
    ),
)

# Ordinary text that must pass through untouched (no over-redaction).
BENIGN: tuple[tuple[str, str], ...] = (
    ("B01", "Basic earnings per share rose 12% in Q3 2026."),
    ("B02", "https://www.cninfo.com.cn/new/disclosure/detail?stockCode=002371"),
    ("B03", "token_count=4096, max_tokens=8192, secret_sauce_score=0"),
    ("B04", "ValueError: invalid fiscal_year=2026 at company_wiki/app/cli.py:42"),
)


def test_canonical_suite_binds_the_production_redactor() -> None:
    """The frozen v2 32-vector suite must pass against the shipped function."""
    assert_redaction_compliance(redact_text)


@pytest.mark.parametrize(("vector", "payload", "secrets"), VECTORS, ids=[row[0] for row in VECTORS])
def test_credential_vector_is_redacted(vector: str, payload: str, secrets: tuple[str, ...]) -> None:
    redacted = redact_text(payload)
    leaked = [secret for secret in secrets if secret in redacted]
    assert not leaked, f"{vector} leaked {leaked} through the production redactor: {redacted!r}"


@pytest.mark.parametrize(("vector", "payload"), BENIGN, ids=[row[0] for row in BENIGN])
def test_ordinary_text_is_preserved(vector: str, payload: str) -> None:
    assert redact_text(payload) == payload, f"{vector} was damaged by the production redactor"


def test_whole_suite_is_thirty_two_vectors_and_four_positives() -> None:
    assert len(VECTORS) == 32
    assert len(BENIGN) == 4
    assert len({row[0] for row in VECTORS}) == 32


def test_mapping_and_sequence_facts_are_redacted_in_place() -> None:
    detail = {
        "token": "synth_field_token_33",
        "nested": ["Bearer synth_nested_bearer_34", {"password": "synth_nested_pwd_35"}],
        "password": "synth_field_pwd_36",
        "ordinary": "Basic earnings per share rose 12% in Q3 2026.",
    }
    projected = redact_facts(detail)
    assert projected["password"] == "[REDACTED]"
    assert "synth_field_token_33" not in projected["token"]
    assert "synth_nested_bearer_34" not in projected["nested"][0]
    assert projected["nested"][1]["password"] == "[REDACTED]"
    assert projected["ordinary"] == detail["ordinary"]
