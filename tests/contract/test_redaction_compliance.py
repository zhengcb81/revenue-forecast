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

import json
import time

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


ADVERSARIAL_CASES: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...], bool], ...] = (
    (
        "json_auth_token",
        '{"Authorization": "Token synth_json_tok_41", "keep": "ok"}',
        ("synth_json_tok_41",),
        ('"keep": "ok"',),
        True,
    ),
    (
        "json_auth_mixed_quote",
        '{"Authorization": "raw\'synth_mixed_42", "keep": "ok"}',
        ("synth_mixed_42",),
        ('"keep": "ok"',),
        True,
    ),
    (
        "json_auth_escaped_quote",
        r'{"Authorization": "Bearer \"synth_esc_43\" tail", "keep": "ok"}',
        ("synth_esc_43", "tail"),
        ('"keep": "ok"',),
        True,
    ),
    (
        "py_auth_mixed_quote",
        "{'Authorization': 'raw\"synth_py_44', 'keep': 'ok'}",
        ("synth_py_44",),
        ("'keep': 'ok'",),
        False,
    ),
    (
        "json_cookie_value",
        '{"Cookie": "sid=synth_json_ck_45; csrf=synth_json_csrf_46", "keep": "ok"}',
        ("synth_json_ck_45", "synth_json_csrf_46"),
        ('"keep": "ok"',),
        True,
    ),
    (
        "json_set_cookie_escaped_quote",
        r'{"Set-Cookie": "sid=\"synth_sc_47\"; HttpOnly", "keep": "ok"}',
        ("synth_sc_47",),
        ('"keep": "ok"',),
        True,
    ),
    (
        "json_multi_embedded_cookies",
        '{"a": "Cookie: k=synth_emb_48", "b": "Set-Cookie: s=synth_emb_49", "c": "keep"}',
        ("synth_emb_48", "synth_emb_49"),
        ('"c": "keep"',),
        True,
    ),
    (
        "json_embedded_cookie_escaped_quotes",
        r'{"a": "Cookie: sid=\"synth_emb_q_50\"; csrf=synth_emb_c_51", "b": "keep"}',
        ("synth_emb_q_50", "synth_emb_c_51"),
        ('"b": "keep"',),
        True,
    ),
    (
        "rfc6265_quoted_cookie_preserves_next_header",
        'Cookie: sid="synth_rfc_52"; csrf=synth_rfc_53\r\nHost: keep.example',
        ("synth_rfc_52", "synth_rfc_53"),
        ("Host: keep.example",),
        False,
    ),
    (
        "rfc6265_quoted_set_cookie_preserves_next_header",
        'Set-Cookie: sid="synth_rfc_54"; HttpOnly\r\nHost: keep.example',
        ("synth_rfc_54",),
        ("Host: keep.example",),
        False,
    ),
    (
        "folded_after_colon_cookie_preserves_next_header",
        "Cookie:\r\n  sid=synth_fold_55; csrf=synth_fold_56\r\nHost: keep.example",
        ("synth_fold_55", "synth_fold_56"),
        ("Host: keep.example",),
        False,
    ),
    (
        "repr_folded_cookie_preserves_next_header",
        r"'Cookie: sid=synth_rfold_57;\r\n\tcsrf=synth_rfold_58\r\nHost: keep.example'",
        ("synth_rfold_57", "synth_rfold_58"),
        (r"\r\nHost: keep.example",),
        False,
    ),
    (
        "unclosed_quote_cookie_preserves_next_header",
        'Cookie: sid="synth_unclosed_59\r\nHost: keep.example',
        ("synth_unclosed_59",),
        ("Host: keep.example",),
        False,
    ),
    (
        "apostrophe_before_cookie_never_leaks_quoted_cookie",
        "User's request failed: Cookie: sid='synth_apos_60'; csrf=synth_apos_61",
        ("synth_apos_60", "synth_apos_61"),
        ("User's request failed:",),
        False,
    ),
    (
        "json_credential_escaped_and_mixed_quotes",
        r'{"password": "synth_pw\"62", "api_key": "synth\'ak_63", "keep": "ok"}',
        ("synth_pw", "62", "synth", "ak_63"),
        ('"keep": "ok"',),
        True,
    ),
    (
        "py_credential_mixed_quotes",
        "{'password': 'synth_py\"pw_64', 'keep': 'ok'}",
        ("synth_py", "pw_64"),
        ("'keep': 'ok'",),
        False,
    ),
    (
        "cli_quoted_and_raw_secrets",
        '--api-key "synth_cli_65" --token=\'synth_cli_66\' --password synth_cli_67 --api-key=synth_cli_68',
        ("synth_cli_65", "synth_cli_66", "synth_cli_67", "synth_cli_68"),
        ("--api-key ", "--token=", "--password ", "--api-key="),
        False,
    ),
    (
        "json_embedded_cli_quoted_secret",
        r'{"cmd": "tool --api-key \"synth_cli_69\"", "keep": "ok"}',
        ("synth_cli_69",),
        ('"keep": "ok"',),
        True,
    ),
    (
        "aws_secret_access_and_private_keys",
        "AWS_SECRET_ACCESS_KEY=synth_aws_70 SECRET_KEY=synth_sk_71 PRIVATE_KEY=synth_pk_72 AWS_ACCESS_KEY=synth_ak_73",
        ("synth_aws_70", "synth_sk_71", "synth_pk_72", "synth_ak_73"),
        ("AWS_SECRET_ACCESS_KEY=", "SECRET_KEY=", "PRIVATE_KEY=", "AWS_ACCESS_KEY="),
        False,
    ),
    (
        "bare_bearer_dotted_and_colon_tokens",
        "Bearer abc.def.ghi Bearer prod.secret_token_987654321 Bearer Auth.secret_123 Bearer session:secret_123",
        ("abc.def.ghi", "secret_token_987654321", "Auth.secret_123", "session:secret_123"),
        ("[REDACTED]",),
        False,
    ),
    (
        "bare_bearer_quoted_tokens",
        'Bearer "synth_bq_74" Bearer \'synth_bq_75\'',
        ("synth_bq_74", "synth_bq_75"),
        ('Bearer "[REDACTED]"', "Bearer '[REDACTED]'"),
        False,
    ),
    (
        "json_embedded_escaped_quoted_bearer",
        r'{"msg": "Bearer \"synth_bq_76\"", "keep": "ok"}',
        ("synth_bq_76",),
        ('"keep": "ok"',),
        True,
    ),
    (
        "nested_escaped_json_cookie",
        r'{"payload": "{\"Cookie\": \"sid=synth_nj_ck\", \"keep\": \"ok\"}"}',
        ("synth_nj_ck",),
        (r'\"keep\": \"ok\"',),
        True,
    ),
    (
        "nested_escaped_json_authorization",
        r'{"payload": "{\"Authorization\": \"Token synth_nj_tok\", \"keep\": \"ok\"}"}',
        ("synth_nj_tok",),
        (r'\"keep\": \"ok\"',),
        True,
    ),
    (
        "nested_escaped_json_password",
        r'{"payload": "{\"password\": \"synth_nj_pw\", \"keep\": \"ok\"}"}',
        ("synth_nj_pw",),
        (r'\"keep\": \"ok\"',),
        True,
    ),
    (
        "quoted_folded_after_colon_cookie_no_quote_inversion",
        '"Cookie:\r\n  sid=synth_fp1", "b": "Cookie: sid=synth_fp2", "c": "keep"',
        ("synth_fp1", "synth_fp2"),
        ('"c": "keep"',),
        False,
    ),
    (
        "unbalanced_prose_single_quote_before_raw_cookie",
        "it's a 'test Cookie: sid='synth_sq_leak'; csrf=synth_sq_csrf",
        ("synth_sq_leak", "synth_sq_csrf"),
        ("it's a 'test Cookie: [REDACTED]",),
        False,
    ),
    (
        "aws4_sigv4_authorization_preserves_next_header",
        "Authorization: AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20260101/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;x-amz-date, Signature=synth_sigv4_99\r\nHost: keep.example",
        ("AKIAIOSFODNN7EXAMPLE", "synth_sigv4_99"),
        ("Host: keep.example",),
        False,
    ),
    (
        "digest_authorization_preserves_next_header",
        'Authorization: Digest username="u", realm="r", response="synth_dig_resp_99"\r\nHost: keep.example',
        ("synth_dig_resp_99",),
        ("Host: keep.example",),
        False,
    ),
    (
        "json_embedded_digest_authorization",
        r'{"hdr": "Authorization: Digest username=\"u\", realm=\"r\", response=\"synth_dig_resp_99\"", "keep": "ok"}',
        ("synth_dig_resp_99",),
        ('"keep": "ok"',),
        True,
    ),
    (
        "bare_aws_akia_prefix",
        "failed using key AKIAIOSFODNN7EXAMPLE in region us-east-1",
        ("AKIAIOSFODNN7EXAMPLE",),
        ("in region us-east-1",),
        False,
    ),
)


@pytest.mark.parametrize(
    ("case_id", "payload", "secrets", "preserved", "valid_json"),
    ADVERSARIAL_CASES,
    ids=[row[0] for row in ADVERSARIAL_CASES],
)
def test_adversarial_redaction_and_idempotence(
    case_id: str,
    payload: str,
    secrets: tuple[str, ...],
    preserved: tuple[str, ...],
    valid_json: bool,
) -> None:
    redacted = redact_text(payload)
    leaked = [secret for secret in secrets if secret in redacted]
    assert not leaked, f"{case_id} leaked {leaked}: {redacted!r}"
    for fragment in preserved:
        assert fragment in redacted, f"{case_id} lost {fragment!r}: {redacted!r}"
    if valid_json:
        assert isinstance(json.loads(redacted), dict), redacted
    second_pass = redact_text(redacted)
    assert second_pass == redacted, f"{case_id} is not idempotent: {redacted!r} -> {second_pass!r}"
    assert "[REDACTED]]" not in redacted and "[REDACTED]]" not in second_pass


FINANCIAL_PROSE_CASES: tuple[str, ...] = (
    "Basic earnings per share rose 12% in Q3 2026.",
    "Basic Understanding of GAAP revenue recognition.",
    "Basic Authentication failed before token issuance.",
    "Basic EPS_2026 guidance remained unchanged.",
    "Bearer shares were converted into registered shares.",
    "Bearer shares. Next fiscal period begins in January.",
    "A bearer bond pays coupons to the physical holder.",
    "Bearer bond: coupon 5% payable semi-annually.",
    '{"msg": "Bearer ", "keep": "ok"}',
)


def test_sensitive_aws_and_key_fields_are_redacted_in_facts() -> None:
    detail = {
        "AWS_SECRET_ACCESS_KEY": "synth_aws_fact_1",
        "SECRET_KEY": "synth_sk_fact_2",
        "PRIVATE_KEY": "synth_pk_fact_3",
        "token_count": 4096,
        "max_tokens": 8192,
        "secret_sauce_score": 0,
    }
    projected = redact_facts(detail)
    assert projected["AWS_SECRET_ACCESS_KEY"] == "[REDACTED]"
    assert projected["SECRET_KEY"] == "[REDACTED]"
    assert projected["PRIVATE_KEY"] == "[REDACTED]"
    assert projected["token_count"] == 4096
    assert projected["max_tokens"] == 8192
    assert projected["secret_sauce_score"] == 0


def test_nested_escaped_json_payloads_remain_valid_double_decoded_json() -> None:
    payloads = (
        r'{"payload": "{\"Cookie\": \"sid=synth_nj_ck\", \"keep\": \"ok\"}"}',
        r'{"payload": "{\"Authorization\": \"Token synth_nj_tok\", \"keep\": \"ok\"}"}',
        r'{"payload": "{\"password\": \"synth_nj_pw\", \"keep\": \"ok\"}"}',
    )
    for raw in payloads:
        redacted = redact_text(raw)
        outer = json.loads(redacted)
        inner = json.loads(outer["payload"])
        assert inner["keep"] == "ok"
        assert "[REDACTED]" in inner.values()


@pytest.mark.parametrize("prose", FINANCIAL_PROSE_CASES)
def test_financial_prose_is_never_over_redacted(prose: str) -> None:
    assert redact_text(prose) == prose


@pytest.mark.parametrize(("vector", "payload", "_secrets"), VECTORS, ids=[row[0] for row in VECTORS])
def test_canonical_vectors_are_idempotent(vector: str, payload: str, _secrets: tuple[str, ...]) -> None:
    once = redact_text(payload)
    twice = redact_text(once)
    assert twice == once, f"{vector} not idempotent: {once!r} -> {twice!r}"
    assert "[REDACTED]]" not in once


REDOS_PAYLOADS: tuple[tuple[str, str], ...] = (
    ("tabs_4000", "\t" * 4000),
    ("auth_tabs_8000", "Authorization: Bearer" + "\t" * 4000 + "x" + "\t" * 4000),
    ("bearer_tabs_4000", "Bearer" + "\t" * 4000 + "x"),
    ("basic_tabs_4000", "Basic" + "\t" * 4000 + "x"),
    ("cookie_tabs_4000", "Cookie: " + "\t" * 4000),
    ("cookie_quotes_4000", "Cookie: " + '"' * 4000),
    ("cred_dash_8000", "a-" * 4000 + "x"),
    ("cred_under_8000", "a_" * 4000 + "x"),
    ("cli_dash_8000", "--a-" * 2000 + "x"),
    ("userinfo_8000", "a" * 8000 + "://x"),
    ("fold_spam_8000", "Authorization: x" + "\n " * 4000),
    ("repr_fold_spam_8000", "Authorization: x" + r"\r\n\t" * 2000),
    ("unclosed_auth_quote_8000", 'Authorization: "' + "a" * 8000),
    ("unclosed_cred_quote_8000", 'password: "' + "a" * 8000),
    ("auth_digest_8000", "Authorization: Digest " + "a=1, " * 1600 + "b=2"),
    ("auth_digest_bad_8000", "Authorization: Digest " + "a," * 4000),
    ("bearer_unclosed_quote_8000", 'Bearer "' + "a" * 8000),
)


@pytest.mark.parametrize(("case_id", "payload"), REDOS_PAYLOADS, ids=[row[0] for row in REDOS_PAYLOADS])
def test_redaction_is_linear_time_under_redos_inputs(case_id: str, payload: str) -> None:
    start = time.perf_counter()
    redact_text(payload)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert elapsed_ms < 50.0, f"{case_id} took {elapsed_ms:.2f}ms (budget: 50ms)"
