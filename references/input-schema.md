# Revenue forecast input schema (engine 4.1.0)

## 1. Identity

Require canonical `schema_version="3.7"` (or the supported opt-in 3.8 extension), company, `as_of_date`, currency, scale in
`unit`, fiscal-year end, base year, consecutive forecast years, sources,
evidence claims, parameters, history, segments, reported-total parameter ID,
nine-dimension research coverage, a causal growth-driver tree,
management-communication coverage, and a management-target ledger. Earlier
schemas are legacy read-only within their documented compatibility pairs.
Engine 4.1.0 changes calculations and validation without changing the canonical
schema number; use the pinned emitting runtime for old snapshots when required,
and create a new input/forecast version for the upgraded methodology.
The optional top-level `disconfirming_indicators` list contains overall or
company-level watch items. It is independent of each
`growth_driver_tree.drivers[].falsifiers` list, which records conditions that
would contradict that specific driver. The engine does not derive one list from
the other: an empty top-level list does not mean modeled drivers lack
falsifiers. `data_gaps` separately records missing or uncertain inputs.

Use `pre_revenue=true` only when reported and segment base revenue are zero.
A genuinely pre-revenue company may use an empty history.

**Draft / formal.** `run_forecast(data, mode="formal")` (default) enforces all
hard gates; `mode="draft"` records unresolved data gaps as structured
limitations and sets `formal_output_mode="draft"` in the publication receipt.
invest-\* consumers must reject draft artifacts.

**Custom research dimensions.** Appended after the nine core dimensions are
accepted by both the input and output validators. Each custom dimension must
be a non-empty, unique string; null, empty, or duplicate names are rejected.

**Management communication search receipts.** Each of the six categories must
be checked or explicitly marked unavailable/inapplicable. A `not_available`
declaration requires a `search_event` with `query_scope`, `query_time`,
`event_ids`, `generated_by`, and `event_sha256`. A `not_applicable`
declaration carries a `reason_code`. Without a host-signed search receipt the
declaration is an honour-system assertion.

**Sensitivity completeness.** An opt-in gate (`require_sensitivity_completeness`)
enforces that every base-scenario assumption/stress parameter is either
sensitivity-tested or carries a structured exclusion (`sensitivity_exclusions`)
with `reason` and `rationale`.

**Filing acquisition.** Use the standalone `filing-fetch` skill
(`filing_fetch_client.resolve_filing`) to obtain a capture-ready handle.

**Model-aware skeleton.** `generate_input_template.py` accepts repeatable
`--segment-model SEGMENT=MODEL` selections. Each segment name must appear in
`--segments`, each model must be registered, and a segment cannot be selected
twice. For example:

```powershell
python scripts/generate_input_template.py --name "Example Company" --base-year 2025 --forecast-years 2026 2027 --segments Software Equipment --segment-model Software=subscription_arr_bridge --segment-model Equipment=installed_base_aftermarket --output input.json
```

Unselected segments retain the helper's default model. Generated values,
excerpts, metadata and hashes are placeholders, not usable forecast evidence.
Fill and reconcile them, then run linting, hash synchronization and full
validation as described in [input-construction.md](input-construction.md).

## 2. Evidence claims

Every source first carries the capture object defined in `compliance-contract.md`. Its whole-source `snapshot_sha256` must equal each linked claim's `content_sha256`; each claim also carries `capture_receipt_sha256` equal to the source capture receipt.

Every claim requires:

```json
{
  "claim_id": "claim_units_2026_base",
  "source_id": "capacity_release",
  "target_type": "parameter",
  "target_id": "units_2026_base",
  "support_type": "rationale_support",
  "locator": "Commissioning table, row 4",
  "excerpt": "Short passage opened and checked by the research agent.",
  "excerpt_sha256": "<sha256 of trimmed excerpt>",
  "content_sha256": "<sha256 of retrieved source artifact>",
  "capture_receipt_sha256": "<sha256 of source capture receipt>",
  "verification_status": "opened_and_checked",
  "verified_by": "research-agent-id",
  "verified_date": "2026-07-12"
}
```

`reported_fact` and `management_guidance` require an `exact_value` claim whose
extracted value, unit, and period match the parameter. Source-linked assumptions
(`analyst_assumption`, `scenario_stress`) **must** have at least one
`rationale_support` claim — an `exact_value` alone is not sufficient. Source
horizon is enforced: a source whose `covers_until` precedes a forecast year
that references it is rejected at input validation. Historical revenue,
recognition policies, scenario probabilities, growth-driver evidence nodes, and
actual revenue use their dedicated target types.

## 3. Parameters

```json
{
  "parameter_id": "units_2026_base",
  "kind": "analyst_assumption",
  "value": 120.0,
  "unit": "thousand units",
  "period": "FY2026",
  "dimension": "quantity",
  "time_basis": "annual",
  "definition": "base-case deliverable units",
  "scenario": "base",
  "rationale": "Commissioned capacity and customer schedules support the assumption",
  "source_ids": ["capacity_release"],
  "claim_ids": ["claim_units_2026_base"]
}
```

Periods must match `FYyyyy` exactly. Accepted dimensions are `revenue`, `quantity`, `ratio`, `revenue_per_unit`, `activity`, `revenue_per_activity`, `monetary_balance`, `area`, `revenue_per_area`, `backlog`, `coverage_units`, and `reserve_volume`. Monetary dimensions also require company-matching `currency` and `scale`. `time_basis` is `annual` or `point_in_time`; on opt-in schemas 3.9/3.10 it may also be `period_flow` with `period_start`/`period_end` (3.9: 3/6/12 whole months; 3.10: any real finite window inside the fiscal year — see [dated-contribution.md](dated-contribution.md)).

For `derived_fact`, use `x0...xn` in a restricted arithmetic formula and list inputs in that order. The engine recomputes the formula and rejects a conflicting stored value.

## 4. History and base

Historical records require value, year, source IDs, and exact-value claim IDs. Years cannot exceed the base year and must be consecutive. Reported total, segment bases, signed base adjustments, and historical base revenue must reconcile.

## 5. Segments, scenarios, and recognition

Each segment contains the same model in low/base/high and one parameter-ID series per driver. Recognition requires timing, trigger, gross/net presentation, matching `modeled_presentation`, and recognition-policy claim IDs.

- Point-in-time `modeled_as_recognized`: modeled revenue is recognized directly.
- Published aggregates may use `timing: mixed` and/or `presentation: mixed` with `modeled_as_recognized` and any registered revenue model in all scenarios. `modeled_presentation` must still match. Require a nonempty `aggregation_boundary` and recognition-policy claims explaining the component policies and unavailable split. These annual totals are already recognized: do not supply progress, lag, carry-in, or a second gross/net conversion. Use the ordinary single-policy fields when the underlying component is disclosed.
- Point-in-time `lagged_activity`: supply `lag_years` and scenario carry-in parameter IDs.
- Over-time (`modeled_as_recognized`): `progress_parameter_ids` and `progress_measure` are optional when the segment's model already outputs recognized revenue (e.g., annual subscription or data services). When applying a percentage-of-completion progress factor, supply both `progress_measure` and low/base/high annual `progress_parameter_ids`; recognized revenue equals modeled revenue times progress.

`project_backlog` also requires `base_backlog_parameter_id`; `delivery_pipeline` requires `base_orders_parameter_id`. First forecast-year opening balances must match these base facts.

Six extensions require model-specific base anchors: `base_arr_parameter_id`,
`base_installed_units_parameter_id`, `base_stores_parameter_id`,
`base_aum_parameter_id`, `base_unserved_market_parameter_id`, or
`base_inventory_parameter_id`, as appropriate. Use the exact mapping and
driver dimensions in [extended-models.md](extended-models.md). The model-aware
template emits these fields; do not substitute the segment's base revenue
for an operating stock.

## 6. Adjustments

Forecast adjustments contain name, accepted category, and low/base/high annual revenue-parameter IDs. Eliminations and disposals are non-positive; acquisitions are non-negative.

## 6A. Cross-segment revenue constraints

`revenue_constraints` is optional and defaults to an empty list. Constraints run in declared list order after accounting recognition and before company aggregation. Every constraint requires a unique `constraint_id`, an exact `type`, a non-empty `rationale`, known segment names, and registered annual parameters for every low/base/high year. Unknown fields fail closed.

### Shared sum cap

```json
{
  "constraint_id": "shared_capacity_cap",
  "type": "sum_cap",
  "segments": ["Equipment", "Subscription"],
  "allocation": "proportional",
  "scenario_parameter_ids": {
    "low": ["cap_low_2026", "cap_low_2027"],
    "base": ["cap_base_2026", "cap_base_2027"],
    "high": ["cap_high_2026", "cap_high_2027"]
  },
  "rationale": "Both curves consume one measured external capacity ceiling."
}
```

Cap parameters use dimension `revenue` and must be non-negative. `proportional` scales the currently effective constrained segments only when their sum exceeds the cap. `fixed_weights` additionally requires:

```json
"weight_parameter_ids": {
  "Equipment": {"low": ["..."], "base": ["..."], "high": ["..."]},
  "Subscription": {"low": ["..."], "base": ["..."], "high": ["..."]}
}
```

Weight parameters use dimension `ratio`, are non-negative, cover every constrained segment exactly, and sum to one for every scenario/year. Never infer weights from historical mix.

### Linked ratio

```json
{
  "constraint_id": "service_attach_limit",
  "type": "linked_ratio",
  "source_segment": "Equipment",
  "target_segment": "Services",
  "relation": "maximum",
  "scenario_parameter_ids": {
    "low": ["attach_low_2026", "attach_low_2027"],
    "base": ["attach_base_2026", "attach_base_2027"],
    "high": ["attach_high_2026", "attach_high_2027"]
  },
  "rationale": "Services cannot exceed the source installed-base relationship."
}
```

Ratio parameters are non-negative. `maximum` caps the target at `source × ratio`; `exact` explicitly sets it to that amount and may increase or decrease the target. Source and target must differ. Use `exact` only when the identity is genuinely definitional.

### Segment elimination

```json
{
  "constraint_id": "internal_service_elimination",
  "type": "elimination",
  "segment_adjustment_parameter_ids": {
    "Services": {
      "low": ["elim_low_2026", "elim_low_2027"],
      "base": ["elim_base_2026", "elim_base_2027"],
      "high": ["elim_high_2026", "elim_high_2027"]
    }
  },
  "rationale": "Remove measured internal revenue from the segment before valuation."
}
```

Elimination parameters use dimension `revenue`, must be non-positive, and may not make a segment negative. Do not also include the same amount in `forecast_adjustments`.

## 7. Causal growth-driver tree

`growth_driver_tree.status` is `modeled` or `data_gap`. A data gap has no drivers and requires a rationale. A modeled tree contains one to ten roots; the report ranks at most five positive roots.

Each root requires a stable ID, concise title/thesis, two-to-eight-step causal chain, Base-path parameter IDs, segment attribution weights, in-horizon start/end years, persistence and rationale, checked evidence nodes, leading indicators, falsifiers, and counterevidence status/rationale. Evidence types are non-empty analyst-defined labels rather than an industry enum. `inference_distance` is `direct`, `one_step`, `analogical`, or `contrary`.

```json
{
  "status": "modeled",
  "drivers": [{
    "driver_id": "category_and_geography_expansion",
    "title": "Category and geography expansion broadens demand",
    "thesis": "New offers and distribution expand recognized product revenue.",
    "causal_chain": ["new offers and channels", "more eligible customers", "higher delivered volume", "recognized segment revenue"],
    "parameter_ids": ["units_2026_base", "units_2027_base"],
    "segment_attribution": [{"segment_name": "Products", "weight": 1.0}],
    "horizon": {"start_year": 2026, "end_year": 2027},
    "persistence": "multi_year_structural",
    "persistence_rationale": "The offer and distribution build-out spans the forecast horizon.",
    "evidence_nodes": [{
      "evidence_id": "checked_launch_and_channel_plan",
      "evidence_type": "company_execution",
      "inference_distance": "direct",
      "conclusion": "Checked plans support the modeled launch and channel timing.",
      "claim_ids": ["claim_checked_launch_and_channel_plan"]
    }],
    "leading_indicators": ["launch cadence", "active channels", "delivered units"],
    "falsifiers": ["launches or delivered units remain below the low case"],
    "counterevidence_status": "searched_none_found",
    "counterevidence_rationale": "Primary and independent sources were checked for delays and weak demand."
  }]
}
```

Within each root, a segment may appear once. Across all roots, weights for every segment must sum to one. A weight of zero is rejected, and each weight must lie in `[-1, 1]`. The sign of the computed allocation (segment increment × weight), not the weight alone, determines whether it is reported as a positive driver or headwind. This is analyst allocation, not identified causal effect; zero net segment growth can conceal offsetting mechanisms. Every mapped parameter must actually enter the Base forecast and be Base/shared. See `growth-driver-tree.md` for research and inference rules.

## 8. Scenario probabilities

Probabilities are optional. When supplied, require low/base/high values summing to one, a rationale, and `probability_claim_ids` targeting `scenario_probability`.

## 9. Sensitivities

The input field is `sensitivity_tests` (or `sensitivities` as an alias). Each test requires a `name` field; if omitted, the engine auto-generates it from `parameter_id`. Each base-referenced assumption can appear once. Supported shocks:

- `percent`, `percentage_point`, `basis_point`, or `absolute` with positive `shock_value`;

Sensitivity units are numeric contract units, not the free-text test name:

- `percent`: multiplicative fractional change. `shock_value=0.05` means +/-5% of the parameter: `v +/- abs(v) * 0.05`. It does not mean 5 percentage points.
- `percentage_point`: additive change to a ratio stored as a fraction. For growth `v=0.38`, +/-5 percentage points requires `shock_value=0.05`, giving requested values `0.33` and `0.43`. `shock_value=5.0` means +/-500 percentage points, even if the name says "5pp".
- `basis_point`: one basis point is 0.0001; `shock_value=50` requests an additive ratio change of 0.005.
- `absolute`: use the parameter's declared unit and scale.

Check the requested and effective up/down parameter values against the intended unit before accepting the result. Bounds/clamping do not correct a unit error. Recomputing the same malformed input only verifies arithmetic consistency; it cannot prove the free-text name or economic intent is correct.

- `range` or `discrete` with `down_value` and `up_value`.

The output records requested values, effective bounded values, and clamp flags. Use absolute/range shocks for zero-base parameters.

## 10. Theme and historical accuracy

Theme counterfactual IDs must be non-negative terminal-year revenue assumptions for low/base/high. Historical accuracy uses only complete `historical_accuracy_records` emitted by backtesting. Version 1.1 requires matching company/currency/unit/fiscal-year end, forecast and actuals information dates, snapshot/evaluation/backtest links, positive observation count and error/actual totals; the record must be available by the current forecast's `as_of_date`, and duplicate forecast origins are rejected. WAPE is pooled from absolute-error and absolute-actual totals, not averaged across percentages. Version 1.0 remains readable and hash-checked but receives no historical-accuracy credit.

The record hash proves payload integrity, not source authenticity or that an evaluation was actually performed. Retain the underlying immutable snapshot, sourced actuals and evaluation for reproduction. See [backtesting.md](backtesting.md) for exact fields, metrics, small-sample scoring and frozen A/B accuracy evaluation. The overall confidence score is an evidence/workflow indicator, not a probability of prediction success.

## 11. Management communication and targets

`management_communication_coverage` contains exactly the six categories defined in `management-targets.md`. Every record contains status, checked date, conclusion, source IDs and `material_revenue_target_ids`; unavailable/inapplicable records require a rationale.

`management_targets` contains the exact statement, raw target value/unit/currency/scale, source period label, materiality, commitment strength, scope, metric definition, perimeter status/notes, comparison direction, treatment, mapped parameter/scenario IDs, exact-value target claims, and rationale. Comparable targets also require a model-currency comparison value and normalization rationale.

Every target also requires `measurement_basis`, `measurement_periods`, and `measurement_rationale`:

- `annual_period` or `run_rate_at_period_end`: exactly one `FYyyyy` model period;
- `cumulative_periods`: at least two ordered, contiguous `FYyyyy` periods;
- `ambiguous`: no model periods, no comparison value or scenario mapping, and treatment `unmodeled_data_gap`.

Material comparable in-horizon targets require `modeled_scenario`,
`scenario_boundary`, or `independent_benchmark`. The independent treatment
requires all three mapped scenarios, used forecast parameter IDs,
`benchmark_rationale`, and `benchmark_claim_ids` carrying checked
`rationale_support` claims for the same `management_target` / `target_id`.
It reports all three attainment outcomes without requiring any to reach the
target. The optional output count `targets_independent_benchmarks` is present
when this treatment exists and these comparisons are not counted as unmodeled.

For a `run_rate_at_period_end` target to be comparable with annual revenue,
require `comparison_basis="annual_recognized_revenue"`,
`normalization_formula`, `normalization_parameter_ids`, and the existing
`normalization_rationale`. The restricted arithmetic formula receives the raw
target as `x0` and the verified registered parameters in list order as
`x1`, `x2`, etc. It must syntactically reference the raw target and every listed input, include
at least one evidence-backed conversion/timing parameter, and recompute to
`comparison_value`. A literal constant or a formula omitting `x0` fails the
syntax requirement; this does not prove algebraic dependence or economic
validity. The analyst must reject cancellations or ineffective factors and
verify the substantive role of every input. Preserve the original raw target
and measurement basis; the conversion changes the comparison amount only.

If no supported conversion is available, a run-rate target may honestly use
`unmodeled_data_gap` with `comparison_value=null` and no mapped parameters or
scenarios. Do not manufacture a conversion or force ARR into annual revenue
to pass a target gate. See [management-targets.md](management-targets.md) for
the complete treatment contract and research interpretation.


## Optional adopted-summary provenance

An evidence claim created from an explicit company-wiki `summary_use` also
keeps `narrative_summary_use` (`revenue-summary-provenance/1`) inside the native
input. See [summary adoption](summary-adoption.md) for its bounded complete
support/context closure, source-anchor distinction and publication semantics.
The parameter must actually use the claim; no source I/O is performed by the
calculation layer. Older claims without this field retain their behavior.
