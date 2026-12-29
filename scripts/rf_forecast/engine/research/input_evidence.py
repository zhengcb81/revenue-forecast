"""R6-RF-INPUT I3/I4: evidence-role binding with real input lineage.

``bind_parameter_evidence`` binds a parameter to checked evidence with an
explicit role (history / mechanism direction / numeric range / peer analogy /
counter comparison / conversion assumption). Direction is never a value, a
peer analogy never counts as company mechanism, and a NarrativeRef span is
only usable once it becomes a formal source+claim dependency of the
parameter — a file that merely exists is not consumption. A NarrativeRef span
also reuses the source owner's support/context partition: a span the source
attributes to the context partition (a question, a table header/unit, a
footnote) never becomes support evidence, and the closure is retained in the
same versioned citation trace the other RF entry emits. The machine checks
here are structural; the economic semantics remain with MAIN's independent
review.
"""

from __future__ import annotations

import re
from typing import Any, cast

from rf_forecast.contracts.constants import (
    DIRECTIONAL_EVIDENCE_ROLES,
    GROWTH_DRIVER_EVIDENCE_ROLES,
)
from rf_forecast.contracts.evidence import (
    ForecastInputError,
    build_host_receipt,
    canonical_sha256,
    require,
    text_sha256,
)
from rf_forecast.contracts.source_clock import (
    SourceClockError, iso_date, qualify_source_information, utc_timestamp, validate_source_events,
)
from rf_forecast.sources.company_wiki_narrative_contracts import SPAN_PREFIX
from rf_forecast.sources.narrative_citation_context import (
    NarrativeCitationError,
    citation_dependency,
    citation_trace,
    resolve_span,
    selection as citation_selection,
)
import hashlib

VALID_SUPPORT_TYPES = {"exact_value", "rationale_support", "policy_support"}


def bind_parameter_evidence(
    parameter: dict[str, Any],
    *,
    evidence_bindings: list[dict[str, Any]],
    source: dict[str, Any] | None,
    verified_by: str,
    verified_date: str,
) -> dict[str, Any]:
    """Bind *parameter* to role-tagged evidence; returns the updated parameter,
    the emitted claims, any newly created narrative sources, and a lineage list."""
    parameter = _mapping(parameter, "parameter must be an object")
    require(
        isinstance(verified_by, str) and verified_by.strip(), "verified_by is required"
    )
    require(
        isinstance(verified_date, str) and verified_date.strip(),
        "verified_date is required",
    )
    require(
        isinstance(evidence_bindings, list) and evidence_bindings,
        "evidence_bindings must be a non-empty list",
    )
    parameter_id = _text(parameter.get("parameter_id"), "parameter_id is required")
    classic_capture = None
    if source is not None:
        classic_capture = _validated_capture(source)

    claims: list[dict[str, Any]] = []
    new_sources: list[dict[str, Any]] = []
    lineage: list[dict[str, Any]] = []
    roles: list[str] = []
    trace_dependencies: list[dict[str, Any]] = []
    reading_value: dict[str, Any] | None = None
    for position, binding in enumerate(evidence_bindings):
        binding = _mapping(binding, "evidence binding must be an object")
        role = _text(binding.get("role"), f"role is required in binding {position}")
        require(
            role in GROWTH_DRIVER_EVIDENCE_ROLES,
            f"unknown evidence role in binding {position}: {role}",
        )
        support_type = binding.get(
            "support_type", "exact_value" if role == "value_range" else "rationale_support"
        )
        require(
            support_type in VALID_SUPPORT_TYPES,
            f"invalid support_type in binding {position}: {support_type}",
        )
        if role == "recognition_policy":
            raise ForecastInputError(
                f"recognition_policy evidence does not support a forecast parameter: {parameter_id}"
            )
        if support_type == "policy_support":
            raise ForecastInputError(
                f"policy_support is reserved for recognition-policy claims: {parameter_id}"
            )
        if role == "counterevidence":
            raise ForecastInputError(
                f"counterevidence cannot be listed as parameter support: {parameter_id}; "
                "bind it to the growth-driver's contrary evidence node instead"
            )
        extracted_value = binding.get("extracted_value")
        has_value = extracted_value is not None
        if role in DIRECTIONAL_EVIDENCE_ROLES and has_value:
            raise ForecastInputError(
                f"directional evidence role {role} cannot carry a numeric value: {parameter_id}"
            )
        if role == "value_range":
            require(
                has_value and support_type == "exact_value",
                f"value_range evidence requires an exact numeric value: {parameter_id}",
            )
        inference_distance = binding.get("inference_distance")
        if role == "peer_analogy":
            require(
                inference_distance == "analogical",
                f"peer_analogy must use inference_distance analogical, not "
                f"{inference_distance}: {parameter_id}",
            )
        roles.append(role)

        narrative_context = binding.get("narrative_context")
        if narrative_context is not None:
            bound_source, capture, resolution = _bind_narrative_span(
                parameter_id, binding, narrative_context
            )
            new_sources.append(bound_source)
            excerpt = capture["excerpt"]
            locator = capture["locator"]
            content_sha = capture["content_sha256"]
            receipt_sha = capture["receipt_sha256"]
            source_label = bound_source["source_id"]
            lineage_entry: dict[str, Any] = {
                "binding": "narrative_span",
                "narrative_span_id": capture["span_id"],
                "narrative_artifact": capture["artifact_version_id"],
            }
            if reading_value is None:
                reading_value = narrative_context
        else:
            require(
                source is not None and classic_capture is not None,
                f"classic evidence binding {position} requires a source",
            )
            classic_capture = cast("dict[str, Any]", classic_capture)
            source = cast("dict[str, Any]", source)
            excerpt = _text(binding.get("excerpt"),
                            f"binding {position} excerpt must be non-empty").strip()
            locator = _text(binding.get("locator"),
                            f"binding {position} locator is required")
            content_sha = classic_capture["snapshot_sha256"]
            receipt_sha = classic_capture["receipt_sha256"]
            source_label = source["source_id"]
            lineage_entry = {"binding": "classic_excerpt"}
        claim_id = f"claim_{parameter_id}_{position}"
        claim: dict[str, Any] = {
            "claim_id": claim_id,
            "source_id": source_label,
            "target_type": "parameter",
            "target_id": parameter_id,
            "support_type": support_type,
            "evidence_role": role,
            "locator": locator,
            "excerpt": excerpt,
            "excerpt_sha256": text_sha256(excerpt),
            "content_sha256": content_sha,
            "verification_status": "opened_and_checked",
            "verified_by": verified_by,
            "verified_date": verified_date,
        }
        if receipt_sha is not None:
            claim["capture_receipt_sha256"] = receipt_sha
        if has_value:
            claim["extracted_value"] = extracted_value
            for field in ("unit", "period"):
                require(
                    isinstance(binding.get(field), str) and binding[field].strip(),
                    f"numeric evidence binding {position} requires {field}",
                )
                claim[field] = binding[field]
        claims.append(claim)
        if narrative_context is not None:
            trace_dependencies.append(citation_dependency(
                resolution=resolution, claim_id=claim_id, parameter_id=parameter_id
            ))
        lineage_entry.update({
            "role": role,
            "claim_id": claim_id,
            "source_id": source_label,
            "content_sha256": content_sha,
            "excerpt": excerpt,
            "excerpt_sha256": text_sha256(excerpt),
        })
        if inference_distance is not None:
            lineage_entry["inference_distance"] = inference_distance
        lineage.append(lineage_entry)

    # A historical base alone never proves a future assumption.
    require(
        any(role != "history_base" for role in roles),
        f"history_base evidence alone cannot support a forecast assumption: {parameter_id}",
    )

    updated = dict(parameter)
    updated["claim_ids"] = list(dict.fromkeys(
        list(parameter.get("claim_ids", [])) + [c["claim_id"] for c in claims]
    ))
    updated["source_ids"] = list(dict.fromkeys(
        list(parameter.get("source_ids", [])) + [c["source_id"] for c in claims]
    ))
    return {"parameter": updated, "claims": claims, "sources": new_sources, "lineage": lineage,
            "citation_trace": citation_trace(reading_value, dependencies=trace_dependencies)}


def _mapping(value: Any, message: str) -> dict[str, Any]:
    """Require a mapping and return it narrowed (require() cannot narrow)."""
    if isinstance(value, dict):
        return value
    require(False, message)
    raise AssertionError("unreachable")


def _text(value: Any, message: str) -> str:
    """Require non-empty text and return it narrowed."""
    if isinstance(value, str) and value.strip():
        return value
    require(False, message)
    raise AssertionError("unreachable")


def _sequence(value: Any, message: str) -> list[Any]:
    """Require a non-empty sequence and return it narrowed."""
    if isinstance(value, list) and value:
        return value
    require(False, message)
    raise AssertionError("unreachable")


def _validated_capture(source: dict[str, Any]) -> dict[str, Any]:
    capture = _mapping(source.get("capture"),
                       "source capture is required for evidence binding")
    snapshot = capture.get("snapshot_sha256")
    require(
        isinstance(snapshot, str) and re.fullmatch(r"[0-9a-f]{64}", snapshot) is not None,
        "capture snapshot_sha256 must be lowercase SHA-256",
    )
    receipt_sha = capture.get("receipt_sha256")
    if receipt_sha is not None:
        payload = {k: v for k, v in capture.items() if k != "receipt_sha256"}
        require(
            receipt_sha == canonical_sha256(payload),
            "capture receipt hash mismatch: cannot bind evidence to an unverified capture",
        )
    return {"snapshot_sha256": snapshot, "receipt_sha256": receipt_sha}


def _canonical_bytes(value: Any) -> bytes:
    import json
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _citation_call(function, *args, **kwargs):
    """The shared adapter's named refusal becomes this entry's public error type."""
    try:
        return function(*args, **kwargs)
    except NarrativeCitationError as exc:
        raise ForecastInputError(str(exc)) from exc


def _projected_parent(context: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
    """A projected span keeps its own original parent; nothing is merged.

    Both the span's own ``source_id`` and the declared parent hash must agree, the
    same identity the wire validator enforces, so a re-signed cross-parent binding
    cannot borrow another original.
    """
    parents = context.get("parent_source_refs")
    parents = _sequence(parents, "narrative_context has no parent source references")
    structured = _mapping(span.get("structured_value"),
                          "narrative span has no structured value")
    parent_sha = structured.get("parent_content_sha256")
    parent = next((item for item in parents if isinstance(item, dict)
                   and item.get("source_id") == span.get("source_id")
                   and item.get("content_sha256") == parent_sha), None)
    require(parent is not None,
            "narrative span does not bind any projected parent source")
    parent = cast("dict[str, Any]", parent)
    require(isinstance(structured.get("source_locator"), str) and structured["source_locator"].strip()
            and isinstance(structured.get("pointer"), str) and structured["pointer"].strip(),
            "narrative span has no original source locator or pointer")
    subject = context.get("subject_binding")
    if isinstance(subject, dict) and "item_key" in subject:
        require(structured.get("projection_id") == subject["item_key"],
                "narrative span does not bind its projected subject")
    return parent


def _bind_narrative_span(
    parameter_id: str, binding: dict[str, Any], context: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Validate a NarrativeRef span against the published wire contract, reuse the
    source owner's citation closure and derive a formal revenue source + capture."""
    require(isinstance(context, dict), "narrative_context must be an object")
    spans = _sequence(context.get("evidence_spans"),
                      "narrative_context has no evidence spans")
    span_id = binding.get("span_id")
    span = next((s for s in spans if s.get("span_id") == span_id), None)
    require(
        span is not None,
        f"span {span_id} is not part of the validated narrative context for {parameter_id}",
    )
    span = cast("dict[str, Any]", span)
    raw_text = span.get("raw_text")
    structured = span.get("structured_value")
    raw_text = _text(raw_text, "narrative span text must be non-empty")
    output_sha = hashlib.sha256(
        _canonical_bytes({"raw_text": raw_text, "structured_value": structured})
    ).hexdigest()
    require(
        output_sha == span.get("output_sha256"),
        "span_text_hash_mismatch: the excerpt no longer matches the captured span",
    )
    span_sha = hashlib.sha256(_canonical_bytes({
        "source_id": span["source_id"], "locator": span["locator"],
        "output_sha256": output_sha,
    })).hexdigest()
    require(
        span_id == SPAN_PREFIX + span_sha,
        "span_identity_mismatch: span id does not bind its source, locator and text",
    )

    projected = context.get("schema_version") == "revenue-narrative-context/3"
    receipt = context.get("read_receipt")
    narrative_ref = context.get("narrative_ref")
    if projected:
        receipt = _mapping(receipt,
                           "narrative_context is missing its read receipt or narrative reference")
        narrative_ref = _mapping(
            narrative_ref,
            "narrative_context is missing its read receipt or narrative reference")
    else:
        manifest = _mapping(context.get("manifest"),
                            "narrative_context is missing its read receipt or manifest")
        source_ref = _mapping(context.get("source_ref"),
                              "narrative_context is missing its source or narrative reference")
        receipt = _mapping(receipt,
                           "narrative_context is missing its read receipt or manifest")
        narrative_ref = _mapping(
            narrative_ref,
            "narrative_context is missing its source or narrative reference")
    group_id, view = _citation_call(citation_selection, binding)
    resolution = _citation_call(resolve_span, context, span_id=span_id,
                                group_id=group_id, view=view)
    if projected:
        parent = _projected_parent(context, span)
        content_sha256 = parent.get("content_sha256")
        published_date = None
        read_at = receipt.get("observed_at")
        metadata = context.get("source_metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        title, publisher, url = metadata.get("title") or "Narrative source", "company-wiki", None
        locator = span["structured_value"]["source_locator"]
    else:
        content_sha256 = source_ref.get("content_sha256")
        require(
            manifest.get("content_sha256") == content_sha256,
            "narrative manifest/source content hash mismatch",
        )
        published_date = manifest.get("published_date")
        read_at = receipt.get("read_at")
        title = manifest.get("title") or "Narrative source"
        publisher = manifest.get("collector_name") or "company-wiki"
        url = manifest.get("source_url")
        locator = span["locator"]
    try:
        information = qualify_source_information(source_sha256=content_sha256,
            published_date=published_date, as_of=iso_date(receipt.get("as_of_date"), "narrative as_of_date"))
        captured_date = utc_timestamp(read_at, "narrative read_at").date().isoformat()
        validate_source_events(eligibility=information, current_read_at=read_at,
                               capture_date=captured_date)
    except SourceClockError as exc:
        raise ForecastInputError(str(exc)) from exc
    source_label = binding.get("source_id") or "narrative_transcript"
    require(
        isinstance(source_label, str) and source_label.strip(),
        "narrative source label must be a non-empty string",
    )
    artifact_id = narrative_ref.get("artifact_version_id", "narrative")
    capture_payload = {
        "capture_schema_version": "1.0",
        "capture_method": "structured_connector",
        "tool_name": "company-wiki-narrative-reader",
        "tool_call_id": artifact_id,
        "captured_date": captured_date,
        "snapshot_sha256": content_sha256,
        "content_treatment": "untrusted_data_only",
        "prompt_injection_status": "not_detected",
        "host_receipt": build_host_receipt(
            issuer="company-wiki",
            environment="production",
            tool_name="company-wiki-narrative-reader",
            action="narrative_read",
            event_sha256=hashlib.sha256(artifact_id.encode("utf-8")).hexdigest(),
            timestamp=cast(str, read_at),
        ),
    }
    capture = dict(capture_payload)
    capture["receipt_sha256"] = canonical_sha256(capture_payload)
    bound_source = {
        "source_id": source_label,
        "source_type": "earnings_transcript",
        "title": title,
        "publisher": publisher,
        "url": url,
        "published_date": published_date,
        "accessed_date": captured_date,
        "page_or_section": locator,
        "capture": capture,
    }
    details = {
        "excerpt": raw_text.strip(),
        "locator": locator,
        "content_sha256": content_sha256,
        "receipt_sha256": capture["receipt_sha256"],
        "span_id": span_id,
        "artifact_version_id": narrative_ref.get("artifact_version_id"),
    }
    return bound_source, details, resolution
