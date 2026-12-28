# Input Construction (Schema 3.6)

Building a schema 3.6 input from scratch is the slowest part of forecasting — a
real 2026-07-30 exercise took 23 fail-fast rounds before the input validated.
Analysis of those failures: field-name/shape mistakes 65%, cross-reference
integrity 26%, hash self-consistency 9%. This page lists the conventions that
bite, the hash ring, and the helper tools that cut round-trips to 2-4.

## Helper tools (recommended order)

1. `scripts/generate_input_template.py` — emit a field-correct skeleton with
   FIXME placeholders (`--name`, `--base-year`, `--forecast-years`,
   `--segments`, `--currency`, `--unit`, `--output`).
2. Fill in business values and source excerpts; replace every `FIXME`.
3. `scripts/lint_input.py <file>` — collect-all static pre-flight. Reports every
   field-shape, reference-integrity, hash-staleness, and aggregate-weight problem
   in one pass (does not fail fast). Exit 0 when clean, exit 2 on any finding.
4. `scripts/fix_hashes.py <file>` — recompute and sync all input-side hashes in
   place. `--check` reports drift without writing (CI-friendly, exit 2 on drift);
   `--dry-run` previews changes.
5. `python scripts/revenue_forecast.py <file> --validate-only` — full engine
   validation. Add `--verbose` to report every input violation in one grouped
   pass instead of failing on the first.

## Counter-intuitive naming conventions

Each row below has caused real build failures; none is guessable from the field
name alone.

| Convention | Intuitive (wrong) | Correct |
|---|---|---|
| Capture version field | `schema_version` | `capture_schema_version` |
| Capture date field | `capture_date` | `captured_date` |
| Prompt-injection status (optional) | `none_detected` | `not_reviewed` / `not_detected` / `detected_and_ignored` |
| Historical target_id | `history_2022` | `historical_revenue:2022` |
| Recognition target_id | `recognition_policy` | `recognition:segmentName` |
| Recognition support_type | `rationale_support` | `policy_support` |
| Sensitivity field | `shock` | `shock_type` |
| percentage_point parameter | `down_value` / `up_value` | `shock_value` (positive) |
| `derived_fact` | `x0` / `x1` / `formula` only | also requires `input_parameter_ids` |
| `not_available` communication | `rationale` only | also `conclusion` / `checked_date` / `search_description` |
| `source.capture` object | ad-hoc keys | `captured_date` + `snapshot_sha256` required; 8 optional metadata keys |

A present `source.capture` object requires only the 2 core fields:
`captured_date` and `snapshot_sha256`. All 8 ceremony/attestation fields
(`capture_schema_version`, `capture_method`, `tool_name`, `tool_call_id`,
`content_treatment`, `prompt_injection_status`, `host_receipt`,
`receipt_sha256`) are optional and validated only when present — both minimal
2-key captures and 9/10-key CWP captures are accepted. Unknown ad-hoc keys are
flagged by `lint_input.py`. Secondary external sources (rank > 1) may omit
`capture` entirely and stay `unverified_external`.

## Engine enum quick-reference

These values are enforced by `scripts/revenue_core.py`. The guard test
`tests/test_input_construction_consistency.py` asserts the bullet lists below
stay aligned with the source constants, so edit both together.

- `TIME_BASES`: `annual`, `point_in_time`
- `PARAMETER_DIMENSIONS`: `revenue`, `quantity`, `ratio`, `revenue_per_unit`, `activity`, `revenue_per_activity`, `monetary_balance`, `area`, `revenue_per_area`, `backlog`, `coverage_units`, `reserve_volume`
- `MONETARY_DIMENSIONS`: `revenue`, `revenue_per_unit`, `revenue_per_activity`, `monetary_balance`, `revenue_per_area`, `backlog`
- `GROWTH_DRIVER_PERSISTENCE`: `multi_year_structural`, `cyclical`, `temporary`, `uncertain`
- `GROWTH_DRIVER_INFERENCE_DISTANCES`: `direct`, `one_step`, `analogical`, `contrary`
- `GROWTH_DRIVER_COUNTEREVIDENCE_STATUSES`: `found`, `searched_none_found`, `data_gap`

Binding rules (kept backtick-sparse on the bullet lines above so the guard can parse them):

- No `fiscal_year` time basis exists, and no `growth_rate` parameter dimension exists — express a growth rate as a `ratio`.
- Currency/scale: a parameter whose dimension is in `MONETARY_DIMENSIONS` must carry `currency` equal to the top-level `currency` and `scale` equal to the top-level `unit`.
- A historical-revenue claim `unit` must be exactly `{currency} {unit}` (for example `USD million`, `RMB 100M`), not the bare unit.
- Growth-driver tree: `horizon` is an object `{start_year, end_year}` (ints); each `segment_attribution` weight lies in `[-1, 1]` excluding zero (negative = quantified headwind) and all weights for a segment reconcile to 1.0; evidence lives in `evidence_nodes`, and every evidence claim has `target_type` `growth_driver` with `target_id` equal to either the node's `evidence_id` or the parent `driver_id`, and `support_type` `rationale_support`.
- Recognition: a segment's `modeled_presentation` must equal its `presentation`, and `basis_claim_ids` must reference a `recognition_policy` claim (support_type `policy_support`).
- Sensitivity: a test may shock a parameter only if that parameter is referenced by the **base** scenario — low/high-only parameters are rejected.

## Dated period flows (schema 3.9 opt-in)

Half-year and quarter revenue flows must not wear the `annual` label. Schema 3.9
(engine 4.2.0) adds the explicit typed basis; 3.7/3.8 reject it unchanged:

- Set `schema_version` to `3.9` (e.g. `generate_input_template.py --schema 3.9`).
- On the flow parameter: `time_basis: "period_flow"` plus `period_start` and
  `period_end` (strict `YYYY-MM-DD`, start strictly before end).
- The dates must lie inside the fiscal-year window implied by `fiscal_year_end`
  for the parameter's `FYyyyy` label — this is what makes a flow crossing
  calendar years (e.g. an October–March half under a 03-31 FYE) expressible.
- The covered window must be 3, 6 or 12 whole months. The amount belongs to
  exactly that window: never multiply by 2 to "annualize"; compose H1+H2 into
  the annual figure with an explicit derived fact (`x0+x1`), keeping currency
  and scale identical.
- `period_start`/`period_end` on any `annual` or `point_in_time` parameter are
  rejected in every schema, so the new fields cannot ride along on old inputs.
- Point-in-time stocks (subscriber counts, backlog balances) keep
  `time_basis: "point_in_time"` and carry no period dates.
- If the true start date cannot be evidenced from the filing, do not fabricate
  one — the flow cannot be typed `period_flow` yet; keep it out until the
  window is proven.

## Dated consolidated contributions (schema 3.10 opt-in)

An acquisition post-control contribution (control date mid-period) or any other
real short window must not be widened to a half year to fit the 3.9 month rule.
Schema 3.10 (engine 4.3.0) admits any real finite inclusive window; 3.9 keeps
its 3/6/12 rule and 3.7/3.8 keep rejecting the dated fields:

- Set `schema_version` to `3.10` (e.g. `generate_input_template.py --schema 3.10`).
- `period_start <= period_end` (a same-day flow is legal), strict `YYYY-MM-DD`,
  still inside the fiscal-year window of the parameter's `FYyyyy` label.
- A cross-fiscal-year amount must be split into per-FY parameters by its real
  source or an explicit estimate — never clip the dates and keep the whole
  amount.
- The amount belongs only to the written window: no x2/x12/day annualization
  anywhere. Compose a full year through explicit derived sums.
- A derived `period_flow`, or an `annual` derived wrapper with a dated ancestor,
  must preserve its actual nonzero formula inputs and their original temporal
  lineage. Every contributing input window stays inside the result window.
  A full-year bridge needs complete coverage or a rationale for a real perimeter
  gap. A rationale may explain disjoint business scopes or residual subtraction,
  but cannot relocate a 2026 amount into 2027 or add H1 and its own Q2. Renaming
  a derived output does not erase the original input identity/scope. Group total
  and included subsidiary revenue cannot be added; reconstruct a documented
  residual first. Stock/rate inputs alone do not establish a recognized flow.
  Derived annual aliases follow the same actual unit/period ancestry, including
  ratios and inverse-period conversions; use genuine annual ARPU/turnover or a
  native stock-flow model rather than changing metadata.
- Estimates stay `analyst_assumption`/`scenario_stress`; a dated
  `reported_fact` needs its exact-value claim with `source_id`/locator (the
  control date's evidence lives there). Unknown source dates stay unknown.
- Name the perimeter change explicitly: feed the low/base/high forecast DAG
  through `forecast_adjustments` category `acquisition_contribution`
  (non-negative) or `disposal_contribution` (non-positive).

## Repairing an existing authored input (citation / role / kind)

Copying a sealed input and editing it in place is legitimate, but four things
must be true before the copy is allowed to stand as a new version.

1. **Never overwrite the sealed record.** New file, new `forecast_version`,
   and the old file keeps its bytes. Record the old file's SHA-256 and the new
   file's SHA-256 side by side; a diff that cannot name both is not a diff.
2. **Re-read every changed excerpt from the page bytes.** Recompute the
   contiguous offsets and `excerpt_sha256` from the verified page inventory, not
   from the previous input's excerpt string. A `fix_hashes.py` pass only makes
   the file self-consistent; it cannot tell you whether the excerpt describes
   the right business.
3. **Keep the arithmetic fixed while repairing roles.** If the repair is a
   citation/role/kind correction, the activity, price, FX and persistence values
   must stay exactly as they were, and the recomputed scenario totals must be
   bit-identical to the sealed output. Any numeric movement must then be
   explained as a separate, deliberate research decision. This is the cheapest
   available proof that a "repair" did not quietly become a re-forecast.
4. **Change the parameter kind when the semantics changed, not the number.**
   `reported_fact` -> `management_guidance` requires at least one source and an
   exact-value claim (the native contract already enforces this). Record
   explicitly that the parameter has no revenue-DAG consumer when it has none,
   so a reader cannot mistake a role correction for a forecast improvement.

Two traps to check explicitly:

- **Complete checked evidence and adopted quotes.** Retain the complete
  nonempty source excerpt and its hash; there is no separate character-count
  permission for manual or legacy claims. A published summary adopted through
  the narrative reader carries the selected source anchor in `excerpt` and the
  complete `narrative_summary_use` closure. Actual transport and task resource
  budgets belong to their owners, without another proof-size veto. Native
  validation checks exact anchor text, source/locator, support and
  context, and the actual parameter/formula dependency. A missing or fabricated
  proof never bypasses those checks. Do not clip the quote, split a source-owned
  card in RF, or remove a future/negative qualifier just to shorten it.
- **Diagnostic strings in enum fields.** A preparation or review package may
  invent a value such as `unknown_mechanism_no_role_fix`. It is a diagnostic
  label, not a member of the native `evidence_role` enum. Never write it into
  the input; use an existing legal role or omit the role.

### Keep derived explanations coherent before freezing a revised input

When a reviewed role, scope or scenario changes, use the shared authoring projection
before native validate/compute/snapshot: `python scripts/research_projection.py
--input <draft.json> --plan <reviewed-explanation-data.json> --output <new-input.json>`.
The plan contains reviewed context, scope-specific limitations and named scenario
component baselines; it is data, not another approval or native schema. The helper
updates explanations together, preserves claims/formulae/amounts, and does not infer
business truth from company names or keywords. Historical-only driver evidence cannot
retain a disclosed-ramp thesis; a conditional component requirement names its own
scenario and comparable baseline. A Base-only example must say Base-only. Native
validation and numerical output comparison still follow; unchanged confidence scores
are not proof that numerical values are unchanged.

The bridge names its actual parent parameter and an explicit `basis` in the reviewed
plan. A precursor operating path must say before a separate timing/recognition overlay
when applicable. Do not allocate a joint delay to unobserved components merely to
describe the stressed total; that component allocation remains unknown.

### Minimal repair ledger

For every touched claim, record: old source/locator/role/excerpt hash, new
source/locator/role/excerpt hash, physical page, contiguous span, target type and
id, the parameter edits it caused, the rationale, and the remaining limit. For
every untouched claim in the review set, record that it was verified unchanged
and why its existing role is correct. The ledger's row count must equal the
review set's cardinality; a ledger that only lists changes cannot show that
nothing was dropped.

## Mechanism evidence roles (schema 3.9 opt-in)

On schema 3.9 the growth-driver triangulation counts only nodes carrying at
least one `evidence_role: "mechanism_direction"` claim (two distinct evidence
types and two distinct sources still apply). History bases, financing
background, value ranges, conversion assumptions, recognition policies,
unroled excerpts and peer analogies stay disclosed in `evidence_nodes` but
never combine into `triangulated`. On 3.7/3.8 the legacy rule (peer analogies
excluded only) is preserved so previously published results stand. Roles never
raise the confidence score — they only stop fabricated triangulation.

## Hash ring (only 2 layers are recomputable)

The engine checks four SHA-256 fields. `fix_hashes.py` recomputes the two
computable layers and syncs the two copies; the snapshot hash is opaque
(produced by the capture tool) and is never overwritten.

| Field | How it is derived | `fix_hashes.py` |
|---|---|---|
| `source.capture.receipt_sha256` (optional) | `canonical_sha256(capture minus receipt_sha256)` | recomputes when present; leaves minimal captures minimal |
| `claim.excerpt_sha256` | `text_sha256(excerpt.strip())` | recomputes |
| `source.capture.snapshot_sha256` | opaque capture-tool fingerprint | leaves as-is (warns if not 64-hex) |
| `claim.content_sha256` | copy of its source capture's `snapshot_sha256` | syncs |
| `claim.capture_receipt_sha256` (optional) | copy of its source capture's `receipt_sha256` when present | syncs when present; clears stale values if source capture omits `receipt_sha256` |

`canonical_sha256(value)` = `json.dumps(value, ensure_ascii=False, sort_keys=True,
separators=(",", ":"))` encoded UTF-8, then SHA-256 hexdigest. `text_sha256(value)`
= SHA-256 of `value.strip()` encoded UTF-8. Both `fix_hashes.py` and
`lint_input.py` import these directly from `contracts.evidence`, so their
recomputed hashes match the engine byte-for-byte.

## Build script skeleton

A per-company `build_input.py` turns researched numbers into a validating
`input.json` without hand-writing thousands of lines of JSON. The shape below is
the reusable pattern (worked example: Alphabet). It is a skeleton, not a shared
framework — every company's data is different, so do not generalize it into a
library.

### Helpers (define once per company)

```python
import hashlib, json

CURRENCY, UNIT, AS_OF = "USD", "million", "2026-08-01"
MONETARY = {"revenue", "revenue_per_unit", "revenue_per_activity",
            "monetary_balance", "revenue_per_area", "backlog"}
sources = {s["source_id"]: s for s in json.load(open("sources_meta.json", encoding="utf-8"))["sources"]}
parameters, claims = [], []

def sha(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()

def add_param(pid, kind, value, unit, period, definition, dimension, scenario,
              source_ids=None, claim_ids=None, rationale=None, time_basis="annual"):
    p = {"parameter_id": pid, "kind": kind, "value": value, "unit": unit,
         "period": period, "definition": definition, "dimension": dimension,
         "time_basis": time_basis, "scenario": scenario,
         "source_ids": source_ids or [], "claim_ids": claim_ids or []}
    if dimension in MONETARY:                      # currency/scale rule
        p["currency"], p["scale"] = CURRENCY, unit
    if rationale:
        p["rationale"] = rationale
    parameters.append(p)
    return pid

def add_claim(cid, source_id, target_type, target_id, support, locator, excerpt,
              extracted_value=None, unit=None, period=None):
    c = {"claim_id": cid, "source_id": source_id, "target_type": target_type,
         "target_id": target_id, "support_type": support, "locator": locator,
         "excerpt": excerpt,
         "excerpt_sha256": sha(excerpt),                  # hash ring: recomputable
         "content_sha256": sources[source_id]["capture"]["snapshot_sha256"],   # copied
         "capture_receipt_sha256": sources[source_id]["capture"]["receipt_sha256"],  # copied
         "verification_status": "opened_and_checked",
         "verified_by": "research-agent-" + AS_OF, "verified_date": AS_OF}
    if extracted_value is not None:
        c.update(extracted_value=extracted_value, unit=unit, period=period)
    claims.append(c)
    return cid
```

### Naming conventions

- Base segment revenue parameter: `<seg>_base_rev` (dimension `revenue`, scenario `all`).
- Growth-rate parameter: `<seg>_<scenario>_<year>_g` (dimension `ratio`; `analyst_assumption` for base, `scenario_stress` for low/high).
- Historical revenue claim: `claim_hist_<year>_<src>`, `target_type` `historical_revenue`, `target_id` `historical_revenue:<year>`.
- Segment base claim: `claim_<seg>_base`, `target_type` `parameter`, `support_type` `exact_value`.
- Recognition policy claim: `claim_rec_<seg>`, `target_type` `recognition_policy`, `target_id` `recognition:<SegmentName>`, `support_type` `policy_support`.
- Growth-driver evidence claim: `claim_gd_<eid>`, `target_type` `growth_driver`, `target_id` `<evidence_id>` (or `<driver_id>`), `support_type` `rationale_support`.

### Build loops (in order)

1. **Sources** — register once in `sources_meta.json` (each with `capture`: required `captured_date` + `snapshot_sha256`, plus optional CWP/attestation metadata), load into `sources`.
2. **Historical revenue** — per year: `add_claim(target_type="historical_revenue", support="exact_value", extracted_value=…)`, append `{"year", "value", "claim_ids", "source_ids"}` to `historical_revenue`. Claim `unit` is `"{currency} {unit}"`.
3. **Segment base + reported total + rounding adjustment** — per segment: `add_claim` (`exact_value`) + `add_param` (`reported_fact`, `<seg>_base_rev`). Add `reported_total_revenue_parameter_id` and any `base_adjustment_parameter_ids` (`analyst_assumption` + `rationale_support`) so the segment sum reconciles to the reported total.
4. **Growth rates** — `for seg × year × scenario`: `add_param(<seg>_<scenario>_<year>_g, "ratio", …)`. Base rates come from research; low/high are multipliers or independent paths.
5. **Growth-driver evidence** — for each `evidence_nodes` entry: `add_claim(target_type="growth_driver", support="rationale_support")`.
6. **Recognition** — per segment: `add_claim("recognition_policy", "policy_support")`, set `recognition.basis_claim_ids`, and keep `modeled_presentation == presentation`.
7. **Assemble** the top-level document: `schema_version` 3.6, `currency`, `unit`, `fiscal_year_end`, `base_year`, `forecast_years`, `sources`, `parameters`, `evidence_claims`, `segments`, `reported_total_revenue_parameter_id`, `base_adjustment_parameter_ids`, `historical_revenue`, `research_coverage`, `management_communication_coverage`, `growth_driver_tree`, `management_targets`, `sensitivity_tests`, …

### Validate iteration (drive round-count down)

Run after every edit to `input.json`, not only at delivery:

1. `python scripts/lint_input.py input.json` — collect-all field/reference/hash/weight findings in one pass.
2. `python scripts/lint_input.py input.json --check-conclusion-facts --check-sensitivity-propagation` — opt-in advisory heuristics (prints `[advisory/...]` and exits 0 unless blocking structural/reference/hash findings also exist).
3. `python scripts/fix_hashes.py input.json` — recompute the two recomputable hash layers and sync the two copies.
4. `python scripts/revenue_forecast.py input.json --validate-only --verbose` — full engine validation, every violation grouped.
5. Repeat until clean, then drop `--validate-only` to emit `forecast.json` / `forecast.md`.


## Repository engineering tests

The `tests/` paths mentioned here are contributor instructions for the source repository. Tests and engineering tools are not shipped with the installed skill and are not required to run a forecast.
