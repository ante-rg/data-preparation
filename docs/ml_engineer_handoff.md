# ML Engineer handoff

## Published datasets

The published feature handoff is `data/processed/`. Copy it with its internal symlinks and [set up Python and the reader](../README.md#environment). The [final dataset index](../data/processed/population/final-release/fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a/manifest.json) gives partition-relative release paths and manifest digests. Each release has its own access scope and uses the same approved Training freeze.

| Partition | Accounts | States | Eligible transitions |
| --- | ---: | ---: | ---: |
| `train` | 7,000 | 64,432 | 56,498 |
| `validation` | 1,500 | 13,869 | 12,155 |
| `internal_test` | 1,500 | 14,260 | 12,544 |

Use `player_id` to group observations by research account. It is a pseudonymous identifier. States use ordered `(player_id, session_id)` keys. Transitions use `(player_id, transition_id)`. The [Common Data Layer supplement](#common-data-layer-supplement) supplies session times, link endpoints, split membership and separately restricted administrative outcomes.

## Common Data Layer supplement

Install the sanitized `common-only-v2` component for each authorized partition. It preserves Common observation keys, session and context timestamps, link endpoints, structural eligibility, gaming-block coverage and locked split membership. Keep coverage and F1 history in their existing release views. The original Common-only supplement disclosed recorded activation counts through account and interval reconciliation and must be replaced. [Replacement paths, projected schema and integrity checks](common_delivery.md)

The separate outcome grant still governs recorded administrative activations. A missing record conveys absence in the supplied history and does not establish outcome-free follow-up or clinical status. The original feature releases, outcome artifacts and provenance remain immutable.

## Session-count reconciliation

Session Architecture Preflight counted 108,917 sessions with conservative continuity barriers splitting the activity clock. The approved production `activity-v1` rule uses eligible rounds and nonzero deposits or withdrawals, starts a session after a qualifying gap strictly greater than 60 minutes, and keeps source-order discontinuities as hard breaks. Technical, administrative and ambiguous non-qualifying rows do not independently split the activity clock. Conservative boundaries still govern gaming blocks and transition eligibility.

| Quantity | Preflight | Final |
| --- | ---: | ---: |
| Activity sessions or state rows | 108,917 | 92,561 |
| Adjacent candidates | 98,917 | 82,561 |
| Candidates across barriers | 17,720 | 1,364 |
| Eligible transitions | 81,197 | 81,197 |

The approved boundary change accounts for all 16,356 fewer sessions and adjacent candidates. Account, event and round totals reconcile at 10,000, 28,518,941 and 28,328,471. Across all 626 Common shards, each ordered session key matched its published state grid. Comparing the endpoints of eligible links to Common found **1,592 published states with no eligible transition** (1,083 Training, 255 Validation and 254 Internal Test). The state grid includes 1,176 financial-only and 4,884 single-event sessions, including 18 and 50 respectively with no eligible transition. [Preflight census](session_architecture_preflight.md) · [Approved boundary policy](research_decisions.md#approved-session-architecture-foundation)

## Feature and marker inventory

| Family | Primary representation | Alternatives |
| --- | --- | --- |
| F0 conventional aggregated statistics | `F0/session-aggregates-v1` | |
| F1 hand-crafted behavior | `F1/session-behavior-game-aware-v1` | `F1/session-behavior-v1` original control |
| F2 automated time-series features | `F2-A2` | `F2-A1`, `F2-A3`, `F2-B1`, `F2-B2`, `F2-B3` |
| F3 sequential pattern mining | `F3-A2` | `F3-A1`, `F3-A4`, `F3-B2`, `F3-B4`, `F3-B2-S`, `F3-B4-S` |
| F4 hidden Markov models | `F4-A2` | `F4-A1`, `F4-B2` |

The original F1 control and both F3 sensitivities are independently addressable exact projections with control evidence. The reader returns ordered keys, values, a dictionary and provenance per batch. Dictionaries define field names, units, algorithms, types and nullability. Use them for monetary units, elapsed time, ratios, motif identity and state order. The release manifest retains these dictionaries and pins the F3 vocabularies, F4 models and scaling transforms, F2 cache, marker registry and coverage evidence. [Portfolio and definitions](population_representation_plan.json) · [Reader contract](population_pipeline_contract.md#verified-release-reader)

Numerical null means unavailable or undefined under the field's declared support rules. Zero is a defined value. Marker 1 indicates an evaluable positive result, 0 an evaluable negative result and null an unevaluable result. Coverage records applicability, opportunities and supporting evidence. A gap in recorded events cannot establish inactivity or verified coverage. Join on named observation keys. Arrow key fields can differ in declared nullability between numerical and marker coverage grids even when their ordered values match.

Each partition exposes 234 marker columns using the same 56 Training-calibrated thresholds. The [excluded definitions artifact](../data/processed/population/final-release/fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a/excluded-marker-definitions.json) preserves 18 deferred pilot model-state identities and 48 definitions without numerical sources. These definitions have no scored columns. Historical F1 destination opportunities have a separate history role. Their grids carry the observation key plus `comparison_ordinal` and preserve point-of-reference context.

F4-A1, A2 and B2 are two-state models fit on Training with the approved whole-fragment cap of 3M emissions. The fitted samples have zero MIXED support, A1 has native reference limitations, and fold 3 lacks TRY × REAL fitting representation. Inference in unsupported funding scopes remains unvalidated. Statistical states and behavioral markers do not carry clinical meaning. [F4 coverage and freeze evidence](full_training_execution_plan.md#training-candidate-freeze-review)

## Python example

Run from the repository root with the environment in [README](../README.md). The [working example](../examples/read_population.py) accepts a locked partition. Replace an ID with the corresponding alternative from the table to select it.

```python
from examples.read_population import REPRESENTATIONS, open_partition

partition = "validation"
release = open_partition(partition)
for family, representation in (REPRESENTATIONS | {"F2": "F2-B1"}).items():
    for scope in ("state", "transition"):
        sample = next(release.read_features(family, representation, scope, partition))
        quality = next(release.read_coverage(family, representation, scope, partition))
        assert sample.keys.equals(quality.keys)
        # Iterate all batches to materialize the full selected view.

baseline = REPRESENTATIONS["F0"]
marker = next(release.read_markers("F0", baseline, "state", partition))
support = next(release.read_coverage("F0", baseline, "marker/state", partition))
assert marker.keys.to_pylist() == support.keys.to_pylist()
history = next(release.read_history("f1-destination-opportunity-v1", "destination_history/within_deposit", partition))
```

The release reader can fully verify all partitions from the handoff tree. An authorized Data Engineering reproducer can restore the private checkpoints and replay a prepared shard under the original bindings. The held-out scores use only the frozen Training dependencies. [Replay, continuation and fresh extraction](population_workflows.md)

## Handoff verification

After cleanup, full reader verification passed for all three immutable partition manifests and their frozen dependencies. The archive was temporarily unavailable during the 567-test regression, the partition reader examples and a frozen replay of one 12-account Validation shard. That replay matched 75 numerical and 86 marker or marker-coverage tables. The documented frozen application command also resumed both finished partitions under the same manifest hashes. [Full read-back](../data/archive/processed/population/training-logs/handoff-release-verification.log) · [Smoke replay](../data/archive/processed/population/training-logs/handoff-smoke.log) · [Regression](../data/archive/processed/population/training-logs/handoff-regression.log)

## Prospective ML work

**ML Engineer handoff is ready** with the verified frozen release and Common-only v2. **Supervised predictive training remains pending.** AUD-01, AUD-02 and AUD-11 require additional provider evidence and an approved ML research protocol.

The published observations describe complete supplied histories. Construct a prospective cohort with explicit index times, half-open observation windows, prediction horizons, and eligible follow-up before fitting predictive models. The ML Engineer owns target construction and ascertainment, window and horizon design, downstream preprocessing, feature selection, model training and comparative evaluation.

- **AUD-01** addresses prediction-time leakage and unequal follow-up in full-history designs. Set outcome-independent cutoffs and group all rows from an account in evaluation.
- **AUD-02** addresses as-of availability for retrospectively completed withdrawals, combined rounds, funding assignments and reconciliation. Require availability evidence or restrict prospective inputs.
- **AUD-11** addresses eligibility, label ascertainment and follow-up coverage. The administrative activation and filename convention describe different evidence.

Compare all five standalone feature families on the same eligible observations, target, split and tuning protocol. Any later inner cross-validation must fit learned preprocessing, imputation, feature selection and any learned representation used in that evaluation within each fold's Training portion. The population freeze was learned from the entire locked Training partition. It is the fixed reference for the two locked holdouts. [Historical audit and evidence](../AUDIT_REPORT.md) · [Reconciliation and verification record](full_training_execution_plan.md#final-frozen-publication)
