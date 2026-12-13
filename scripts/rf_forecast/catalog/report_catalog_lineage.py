"""Read-only, report-bound numeric lineage and captured-source projections.

No collection, registration, source repair or forecast calculation lives here.
The catalog first performs its existing strong immutable publication checks.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import re
from decimal import Decimal, InvalidOperation
from math import isfinite
from typing import Any
from urllib.parse import urlsplit

from rf_forecast.contracts.evidence import canonical_sha256
from rf_forecast.catalog.report_catalog_calculations import node_ids, project_calculation
from rf_forecast.catalog.report_catalog_common import SOURCE_REF_FIELDS, CatalogError, assert_pathless, need
from rf_forecast.catalog.report_catalog_repository import CatalogRepository

TRACE_SCHEMA = "rf-calculation-trace/1"
SNAPSHOT_SCHEMA = "rf-source-snapshot/1"
SHA = re.compile(r"^[a-f0-9]{64}$")
TOKEN = re.compile(r"^rfsnap1-[a-f0-9]{64}$")


def decimal(value: Any) -> str:
    need(
        not isinstance(value, bool) and isinstance(value, (int, float)),
        "lineage amount is not numeric",
    )
    try:
        number = Decimal(str(value))
        need(number.is_finite(), "lineage amount is not finite")
        return format(number, "f")
    except InvalidOperation as exc:
        raise CatalogError(
            "lineage_evidence_mismatch", "lineage amount is invalid"
        ) from exc


def index(rows: Any, key: str) -> dict[str, dict]:
    need(isinstance(rows, list), "lineage collection is not an array")
    result: dict[str, dict] = {}
    for row in rows:
        need(isinstance(row, dict), "lineage entry is not an object")
        ident = row.get(key)
        # A real segment-table identifier can be arbitrarily long; only the
        # non-empty unique-string contract decides acceptance (2026-11-02 R7).
        need(
            isinstance(ident, str) and bool(ident) and ident not in result,
            "lineage identifier is absent or duplicate",
        )
        result[ident] = row
    return result


def snapshot_id(report: dict, source: dict) -> str | None:
    capture = source.get("capture")
    if (
        not isinstance(capture, dict)
        or not SHA.fullmatch(str(capture.get("snapshot_sha256")))
        or not SHA.fullmatch(str(capture.get("receipt_sha256")))
    ):
        return None
    body = "\0".join(
        [
            "revenue-forecast:source-snapshot:1",
            report["report_id"],
            source["source_id"],
            capture["snapshot_sha256"],
            capture["receipt_sha256"],
        ]
    )
    return "rfsnap1-" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def locator(claim: dict) -> dict:
    raw = claim.get("locator")
    excerpt = claim.get("excerpt")
    # Native locators and verbatim table excerpts carry their full text; only
    # the non-empty-string contract decides acceptance (2026-11-02 R7).
    need(
        isinstance(raw, str)
        and bool(raw)
        and isinstance(excerpt, str)
        and bool(excerpt),
        "claim locator or excerpt is missing",
    )
    assert isinstance(raw, str) and isinstance(excerpt, str)
    # Only an explicit single physical-page marker is navigable. Never turn
    # printed page numbers, page ranges or arbitrary prose into physical pages.
    match = re.match(r"^PDF physical([1-9][0-9]{0,3})(?=[\s,;:.]|$)", raw)
    if match:
        suffix = raw[match.end() :]
        repeated = re.search(r"\bphysical(?:\s+pages?)?\s*[0-9]", suffix, re.IGNORECASE)
        span = re.match(
            r"^\s*(?:[\[(]\s*)?(?:[-\u2010-\u2015\u2212~\u301c]+|\.{2,}|(?:to|through|until|thru)(?=\s|[0-9(\[])|\u81f3|\u5230)",
            suffix,
            re.IGNORECASE,
        )
        listed = re.match(
            r"^\s*(?:[\[(]\s*)?(?:[,;\uFF0C\uFF1B/&+\u3001]|and(?=\s|[0-9(\[]))\s*(?:(?:PDF\s+)?physical(?:\s+pages?)?\s*|pages?\s*)?[\[(]?\s*[0-9]",
            suffix,
            re.IGNORECASE,
        )
        if repeated or span or listed:
            match = None
    return {
        "kind": "page" if match else "section",
        "value": match.group(1) if match else raw,
        "page_kind": "physical" if match else None,
        "excerpt": excerpt,
    }


class Sources:
    def __init__(self, repository: CatalogRepository, report: dict, result: dict):
        self.repository, self.report = repository, report
        # Native result.sources adds normalized source_rank. Capture seals bind
        # the original registered input SourceRecord, not that enriched view.
        original = result.get("input_document")
        if not isinstance(original, dict) or canonical_sha256(original) != report.get(
            "input_sha256"
        ):
            original = repository.read_report_input(report)
        need(
            canonical_sha256(original) == report.get("input_sha256"),
            "source input anchor differs",
        )
        self.source_index = index(original.get("sources", []), "source_id")
        self.cache: dict[str, dict] = {}
        self.bodies: dict[str, bytes] = {}

    def get(self, source_id: str) -> dict:
        if source_id in self.cache:
            return self.cache[source_id]
        need(source_id in self.source_index, "claim source is absent from exact report")
        source = self.source_index[source_id]
        capture = (
            source.get("capture") if isinstance(source.get("capture"), dict) else {}
        )
        assert isinstance(capture, dict)
        content_sha = capture.get("snapshot_sha256")
        receipt_sha = capture.get("receipt_sha256")
        need(
            content_sha is None or SHA.fullmatch(str(content_sha)),
            "source capture content hash is invalid",
        )
        need(
            receipt_sha is None or SHA.fullmatch(str(receipt_sha)),
            "source capture receipt hash is invalid",
        )
        output = {
            "source_id": source_id,
            "title": source.get("title"),
            "source_type": source.get("source_type"),
            "publisher": source.get("publisher"),
            "url": source.get("url"),
            "published_date": source.get("published_date"),
            "accessed_date": source.get("accessed_date"),
            "content_sha256": content_sha if SHA.fullmatch(str(content_sha)) else None,
            "capture_receipt_sha256": receipt_sha
            if SHA.fullmatch(str(receipt_sha))
            else None,
            "binding_state": "partial",
            "missing_reason": "source_original_binding_unavailable",
            "source_ref": None,
            "source_snapshot_id": None,
            "original_format": "unavailable",
            "note": "Original source binding is unavailable; no replacement is fetched.",
        }
        wiki = source.get("company_wiki_trace")
        ref = wiki.get("source_ref") if isinstance(wiki, dict) else None
        if isinstance(ref, dict):
            need(
                set(ref) == SOURCE_REF_FIELDS
                and ref.get("schema_version") == "2.0"
                and SHA.fullmatch(str(ref.get("content_sha256")))
                and type(ref.get("byte_size")) is int
                and ref["byte_size"] > 0
                and all(
                    isinstance(ref.get(key), str) and bool(ref[key])
                    for key in ("document_id", "source_id", "mime_type")
                ),
                "source has an invalid complete CWP reference",
            )
            if content_sha is not None:
                need(
                    ref.get("content_sha256") == content_sha,
                    "CWP reference differs from its captured source hash",
                )
            output["content_sha256"] = ref["content_sha256"]
            if content_sha is not None and output["capture_receipt_sha256"] is not None:
                output.update(
                    binding_state="available",
                    missing_reason=None,
                    source_ref=copy.deepcopy(ref),
                    original_format="cwp_document",
                    note="Immutable CWP six-field reference; physical locations are claim-declared. Current CWP reading policy still applies on open.",
                )
        elif (
            source.get("source_type") == "company_release"
            and output["content_sha256"]
            and output["capture_receipt_sha256"]
        ):
            body = self.repository.read_retained_source(self.report, source)
            if body is not None:
                self.bodies[source_id] = body
                output.update(
                    binding_state="available",
                    missing_reason=None,
                    source_snapshot_id=snapshot_id(self.report, source),
                    original_format="captured_markdown",
                    note="Complete tool-returned Markdown captured for this report; not publisher HTML, not signed host attestation. Render as untrusted plain text.",
                )
        self.cache[source_id] = output
        return output


def public_pathless(value: Any) -> None:
    """Only typed URL metadata may be an HTTP citation, never a file locator."""

    def _validate_public_url(url: Any) -> None:
        need(
            isinstance(url, str)
            and bool(re.fullmatch(r"https?://[^\s<>\"'\\]+", url, flags=re.I)),
            "source URL is not a public HTTP citation",
        )
        try:
            parsed = urlsplit(url)
            need(
                bool(parsed.hostname)
                and parsed.username is None
                and parsed.password is None
                and (parsed.port is None or 0 < parsed.port <= 65535),
                "source URL authority is invalid",
            )
        except ValueError as exc:
            raise CatalogError(
                "lineage_evidence_mismatch", "source URL authority is invalid"
            ) from exc

    def mask(root: Any) -> Any:
        sentinel: list[Any] = [None]
        pending: list[tuple[Any, Any, Any]] = [(sentinel, 0, root)]
        while pending:
            parent, slot, item = pending.pop()
            if isinstance(item, float):
                need(isfinite(item), "lineage contains a nonfinite number")
                parent[slot] = item
            elif isinstance(item, list):
                out_list: list[Any] = [None] * len(item)
                parent[slot] = out_list
                for idx in range(len(item) - 1, -1, -1):
                    pending.append((out_list, idx, item[idx]))
            elif isinstance(item, dict):
                out_dict: dict[Any, Any] = {}
                parent[slot] = out_dict
                for key, child in reversed(list(item.items())):
                    if key == "url" and child is not None:
                        _validate_public_url(child)
                        out_dict[key] = ""
                    else:
                        pending.append((out_dict, key, child))
            else:
                parent[slot] = item
        return sentinel[0]

    assert_pathless(mask(value))


def _anchors(record: dict) -> None:
    need(
        record.get("status") in {"validated", "published"}
        and SHA.fullmatch(str(record.get("input_sha256")))
        and SHA.fullmatch(str(record.get("result_sha256"))),
        "this report has no supported immutable input/result lineage",
        "lineage_unavailable",
    )


def get_source_snapshot(
    repository: CatalogRepository, record: dict, result: dict, requested: str
) -> dict:
    _anchors(record)
    need(
        isinstance(requested, str) and TOKEN.fullmatch(requested),
        "snapshot ID must be an opaque report-bound token",
        "invalid_id",
    )
    sources = Sources(repository, record, result)
    matches = [
        source
        for source in sources.source_index.values()
        if source.get("source_type") == "company_release"
        and snapshot_id(record, source) == requested
    ]
    need(len(matches) == 1, "snapshot is absent from this exact report", "not_found")
    source = matches[0]
    public = sources.get(source["source_id"])
    need(
        public["original_format"] == "captured_markdown"
        and public["source_snapshot_id"] == requested,
        "registered captured source is unavailable",
        "lineage_unavailable",
    )
    body = sources.bodies[source["source_id"]]
    value = {
        "schema_version": SNAPSHOT_SCHEMA,
        "report_id": record["report_id"],
        "snapshot_id": requested,
        "source_id": source["source_id"],
        "input_sha256": record["input_sha256"],
        "result_sha256": record["result_sha256"],
        "content_sha256": hashlib.sha256(body).hexdigest(),
        "byte_size": len(body),
        "media_type": "text/markdown",
        "content_base64url": base64.urlsafe_b64encode(body).decode("ascii").rstrip("="),
        "source": public,
        "note": "Retained complete captured Markdown, not raw publisher HTML. No live request or repair performed.",
    }
    public_pathless(value)
    return value


def get_calculation_trace(
    repository: CatalogRepository, record: dict, result: dict, revision: str, requested: str
) -> dict:
    _anchors(record)
    valid_nodes = set(node_ids(result))
    need(
        requested in valid_nodes,
        "calculation node is absent from this exact report",
        "node_not_found",
    )
    parameters = index(result.get("parameter_trace", []), "parameter_id")
    claims = index(result.get("evidence_claims", []), "claim_id")
    sources = Sources(repository, record, result)
    nodes: dict[str, dict] = {}
    bindings: list[dict] = []
    parameter_rows: dict[str, dict] = {}
    claim_rows: dict[str, dict] = {}
    source_rows: dict[str, dict] = {}
    reasons: set[str] = set()
    years = list(result.get("forecast_years", []))

    def add_parameter(root_pid: str) -> bool:
        in_stack: set[str] = set()
        frames: list[tuple[Any, ...]] = [("enter", root_pid)]
        while frames:
            frame = frames.pop()
            phase = frame[0]
            if phase == "enter":
                pid: str = frame[1]
                need(
                    pid not in in_stack,
                    "parameter dependency cycle is invalid",
                    "lineage_evidence_mismatch",
                )
                if pid in parameter_rows:
                    continue
                need(pid in parameters, "bound parameter is absent")
                row = parameters[pid]
                kind = row.get("kind")
                dependencies = (
                    row.get("input_parameter_ids", []) if kind == "derived_fact" else []
                )
                need(
                    isinstance(dependencies, list),
                    "parameter dependencies are not ordered IDs",
                )
                declared_claims = row.get("claim_ids", [])
                need(isinstance(declared_claims, list), "parameter claim IDs are invalid")
                initial_conditional = kind in {
                    "management_guidance",
                    "analyst_assumption",
                    "scenario_stress",
                }
                public = {
                    key: row.get(key)
                    for key in (
                        "parameter_id",
                        "kind",
                        "unit",
                        "currency",
                        "scale",
                        "period",
                        "period_start",
                        "period_end",
                        "scenario",
                        "time_basis",
                        "dimension",
                        "definition",
                        "rationale",
                        "formula",
                    )
                }
                public.update(
                    value=decimal(row.get("value")),
                    input_parameter_ids=list(dependencies),
                    claim_ids=list(declared_claims),
                    is_conditional=False,
                )
                parameter_rows[pid] = public
                in_stack.add(pid)
                frames.append(
                    ("exit", pid, row, kind, dependencies, declared_claims, initial_conditional)
                )
                for dep in reversed(dependencies):
                    frames.append(("enter", dep))
            else:
                _, pid, row, kind, dependencies, declared_claims, initial_conditional = frame
                in_stack.remove(pid)
                conditional = initial_conditional or any(
                    parameter_rows[dep]["is_conditional"] for dep in dependencies
                )
                parameter_rows[pid]["is_conditional"] = conditional
                if kind != "derived_fact" and not declared_claims:
                    reasons.add("parameter_claims_unavailable:" + pid)
                for cid in declared_claims:
                    need(cid in claims, "bound claim is absent")
                    claim = claims[cid]
                    need(
                        claim.get("target_type") == "parameter"
                        and claim.get("target_id") == pid,
                        "claim does not target its bound parameter",
                    )
                    sid = claim.get("source_id")
                    need(
                        isinstance(sid, str) and sid in row.get("source_ids", []),
                        "claim source is not declared by its parameter",
                    )
                    assert isinstance(sid, str)
                    source = sources.get(sid)
                    need(
                        claim.get("excerpt_sha256")
                        == hashlib.sha256(claim["excerpt"].encode("utf-8")).hexdigest(),
                        "claim excerpt hash differs",
                    )
                    need(
                        claim.get("content_sha256") == source["content_sha256"]
                        and claim.get("capture_receipt_sha256")
                        == source["capture_receipt_sha256"],
                        "claim hashes differ from its exact source",
                    )
                    if source["original_format"] == "captured_markdown":
                        need(
                            claim["excerpt"] in sources.bodies[sid].decode("utf-8"),
                            "claim excerpt is absent from captured source",
                        )
                    if source["binding_state"] != "available":
                        reasons.add("source_original_unavailable:" + sid)
                    public_claim = {
                        key: claim.get(key)
                        for key in (
                            "claim_id",
                            "target_type",
                            "target_id",
                            "source_id",
                            "support_type",
                            "excerpt_sha256",
                            "content_sha256",
                            "capture_receipt_sha256",
                            "verification_status",
                            "verified_date",
                            "unit",
                            "period",
                            "evidence_role",
                        )
                    }
                    public_claim.update(
                        native_locator=claim["locator"],
                        locator=locator(claim),
                        extracted_value=decimal(claim["extracted_value"])
                        if claim.get("extracted_value") is not None
                        else None,
                    )
                    claim_rows[cid], source_rows[sid] = public_claim, source
        return parameter_rows[root_pid]["is_conditional"]

    def attach(
        node: dict,
        position: int,
        name: str,
        pids: list[str],
        children: list[str],
        missing: str | None,
    ) -> None:
        bindings.append(
            {
                "node_id": node["node_id"],
                "input_index": position,
                "input_name": name,
                "parameter_ids": pids,
                "calculation_node_ids": children,
                "missing_reason": missing,
            }
        )
        provenance = node["inputs"][position]["provenance"]
        if missing:
            reasons.add(missing + ":" + node["node_id"] + ":" + str(position))
            provenance["missing_reason"] = missing
            return
        provenance.update(quality="owner_validated_binding", missing_reason=None)
        if pids:
            row = parameter_rows[pids[0]]
            provenance["kind"] = (
                "fact"
                if row["kind"] == "reported_fact"
                else "calculation"
                if row["kind"] == "derived_fact"
                else "assumption"
            )
            direct = [claim_rows[cid] for cid in row["claim_ids"]]
            direct_sources = {
                claim["source_id"]: source_rows[claim["source_id"]] for claim in direct
            }
            provenance["source_refs"] = [
                copy.deepcopy(source["source_ref"])
                for source in direct_sources.values()
                if source["source_ref"] is not None
            ]
            provenance["locator"] = (
                copy.deepcopy(direct[0]["locator"]) if len(direct) == 1 else None
            )

    def add_node(root_nid: str) -> None:
        in_stack: set[str] = set()
        # Each frame: [nid, node, parts, scenario, year, pos, pending_child]
        frames: list[list[Any]] = []

        def push_node(nid: str) -> None:
            need(
                nid not in in_stack,
                "calculation dependency cycle is invalid",
                "lineage_evidence_mismatch",
            )
            if nid in nodes:
                return
            need(nid in valid_nodes, "child calculation is absent")
            node = copy.deepcopy(
                project_calculation(record, result, revision, nid)["calculation"]
            )
            nodes[nid] = node
            in_stack.add(nid)
            parts = nid.split(":")
            scenario, year = parts[-2], int(parts[-1])
            frames.append([nid, node, parts, scenario, year, 0, None])

        push_node(root_nid)
        while frames:
            frame = frames[-1]
            nid, node, parts, scenario, year, pos, pending_child = frame
            if pending_child is not None:
                c_pos, c_name, child, is_consolidated, c_item = pending_child
                frame[6] = None
                if is_consolidated:
                    child_output = nodes[child].get("output")
                    need(
                        child_output is not None
                        and Decimal(child_output["number"]["value"])
                        == Decimal(c_item["number"]["value"]),
                        "aggregate input differs from its child output",
                    )
                attach(node, c_pos, c_name, [], [child], None)
                frame[5] = c_pos + 1
                continue

            if pos < len(node["inputs"]):
                item = node["inputs"][pos]
                name = item["name"]
                pids: list[str] = []
                missing = None
                if parts[0] == "consolidated":
                    bridges = result["consolidated_forecast"][scenario].get(
                        "segment_bridge", []
                    )
                    if pos < len(bridges):
                        matches = [
                            i
                            for i, segment in enumerate(result["segments"])
                            if segment.get("name") == bridges[pos].get("name")
                        ]
                        if len(matches) == 1:
                            child = f"segment:{matches[0]}:{scenario}:{year}"
                            frame[6] = (pos, name, child, True, item)
                            push_node(child)
                            continue
                        missing = "aggregate_segment_binding_unavailable"
                    else:
                        missing = "adjustment_lineage_unavailable"
                else:
                    segment = result["segments"][int(parts[1])]
                    detail = segment["scenarios"][scenario]
                    if name == "previous_revenue":
                        position = years.index(year)
                        if position:
                            child = f"segment:{parts[1]}:{scenario}:{years[position - 1]}"
                            frame[6] = (pos, name, child, False, item)
                            push_node(child)
                            continue
                        if isinstance(segment.get("base_revenue_parameter_id"), str):
                            pids = [segment["base_revenue_parameter_id"]]
                        else:
                            missing = "base_revenue_parameter_binding_unavailable"
                    else:
                        ids = detail.get("driver_parameter_ids", {}).get(name)
                        if isinstance(ids, list) and len(ids) == len(years):
                            pids = [ids[years.index(year)]]
                        else:
                            missing = "default_or_driver_parameter_binding_unavailable"
                    for pid in pids:
                        add_parameter(pid)
                        parameter = parameters[pid]
                        expected_year = (
                            years[years.index(year) - 1]
                            if name == "previous_revenue" and years.index(year)
                            else result.get("base_year")
                            if name == "previous_revenue"
                            else year
                        )
                        need(
                            parameter.get("period") == f"FY{expected_year}"
                            and parameter.get("scenario") in {None, "all", scenario},
                            "parameter period or scenario differs from its input",
                        )
                        need(
                            Decimal(decimal(parameter["value"]))
                            == Decimal(item["number"]["value"]),
                            "parameter value differs from its input",
                        )
                attach(node, pos, name, pids, [], missing)
                frame[5] = pos + 1
                continue

            frames.pop()
            in_stack.remove(nid)
            own = [b for b in bindings if b["node_id"] == nid]
            child_incomplete = any(
                nodes[c]["trace_state"] != "available"
                for b in own
                for c in b["calculation_node_ids"]
            )
            if node.get("output") is None or not node.get("expression"):
                reasons.add(node.get("missing_reason") or "native_calculation_unavailable")
            else:
                # The node carries a summary. Every affected input retains its own reason.
                missing_bindings = dict.fromkeys(
                    b["missing_reason"] for b in own if b["missing_reason"]
                )
                node.update(
                    trace_state="partial"
                    if missing_bindings or child_incomplete
                    else "available",
                    missing_reason=";".join(missing_bindings)
                    if missing_bindings
                    else "child_lineage_partial"
                    if child_incomplete
                    else None,
                )

    add_node(requested)
    value = {
        "schema_version": TRACE_SCHEMA,
        "report_id": record["report_id"],
        "node_id": requested,
        "input_sha256": record["input_sha256"],
        "result_sha256": record["result_sha256"],
        "catalog_revision": revision,
        "state": "unavailable"
        if nodes[requested].get("output") is None
        else "partial"
        if reasons
        else "available",
        "missing_reasons": sorted(reasons),
        "nodes": list(nodes.values()),
        "bindings": bindings,
        "parameters": list(parameter_rows.values()),
        "claims": list(claim_rows.values()),
        "sources": list(source_rows.values()),
    }
    public_pathless(value)
    return value
