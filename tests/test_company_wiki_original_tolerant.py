"""RF-G14: tolerant CWP readers and the trusted-receipt byte rule."""

from __future__ import annotations

from copy import deepcopy
from datetime import date
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rf_forecast.contracts.company_wiki_original import (  # noqa: E402
    OriginalProvenanceError,
    verify_original_read,
)
from rf_forecast.sources import company_wiki_narrative_contracts as narrative  # noqa: E402
from test_company_wiki_source_v2 import BODY, _inputs  # noqa: E402

AS_OF = date(2026, 7, 18)


def _verified(**kwargs):
    ref, receipt, manifest = (deepcopy(value) for value in _inputs())
    return verify_original_read(
        body=kwargs.pop("body", BODY),
        source_ref=kwargs.pop("ref", ref),
        receipt=kwargs.pop("receipt", receipt),
        manifest=kwargs.pop("manifest", manifest),
        as_of=AS_OF,
        **kwargs,
    )


def test_new_cwp_ref_and_manifest_fields_are_tolerated():
    ref, receipt, manifest = (deepcopy(value) for value in _inputs())
    ref["cwp_added_field"] = "tolerated"
    manifest["cwp_added_field"] = {"note": "tolerated"}
    original = verify_original_read(
        body=BODY, source_ref=ref, receipt=receipt, manifest=manifest, as_of=AS_OF
    )
    assert original.source_ref["cwp_added_field"] == "tolerated"
    assert original.manifest["cwp_added_field"] == {"note": "tolerated"}


@pytest.mark.parametrize("field", ["canonical_path", "storage_path", "path"])
def test_forbidden_location_fields_still_refuse(field):
    ref, _, _ = (deepcopy(value) for value in _inputs())
    ref[field] = "private/raw.pdf"
    with pytest.raises(OriginalProvenanceError, match="storage location"):
        _verified(ref=ref)


def test_trusted_read_trusts_the_verified_receipt():
    """The internal CWP CLI read does not re-hash the whole original."""
    tampered = BODY[:-1] + b"X"
    original = _verified(body=tampered, reverify_bytes=False)
    assert original.body == tampered


def test_explicit_reverify_rehashes_the_bytes():
    tampered = BODY[:-1] + b"X"
    with pytest.raises(OriginalProvenanceError, match="source_bytes_mismatch"):
        _verified(body=tampered, reverify_bytes=True)
    assert _verified().body == BODY


def test_declared_size_mismatch_always_refuses():
    with pytest.raises(OriginalProvenanceError, match="source_bytes_mismatch"):
        _verified(body=BODY + b" ", reverify_bytes=False)


def test_narrative_wire_keeps_its_closed_contract():
    """The CWP narrative export publishes one explicit extensions namespace.

    RF-G14's tolerant reading applies to the CWP original/candidate boundary;
    this export contract refuses an unpublished top-level key instead of
    silently dropping it, and still admits the declared extensions namespace.
    """
    fields = {"schema_version", "status", "document_id"}
    base = {field: None for field in fields}
    assert narrative._exact(dict(base), fields, "fields are invalid") == base
    with pytest.raises(narrative.NarrativeTransportError):
        narrative._exact({**base, "cwp_added_field": "tolerated"}, fields, "fields are invalid")
    extended = narrative._with_extensions(
        {**base, "extensions": {}}, fields, "fields are invalid"
    )
    assert extended["extensions"] == {}
