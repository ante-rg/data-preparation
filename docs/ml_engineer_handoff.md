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

The standalone supplement is staged locally under `data/archive/ml-common-delivery/`. Install the authorized components under `data/ml-common/` beside the feature handoff. Copy `reference/` once, then copy the `common/` directory for each partition named in the access grant. Deliver the corresponding `outcomes/` directory only under its separate outcome grant. Keep each component in access-controlled storage and use owner-only permissions when staging or extracting it. Apply the same partition restriction as the corresponding feature release, including Internal Test.

### Minimum files and purpose

| File | Purpose |
| --- | --- |
| `players.parquet` | Pseudonymous account key, provider package, native currency metadata and observed history bounds. |
| `sessions.parquet` | Session key and ordinal, UTC start and last activity, source-order tie breakers, boundary witnesses and observed support. |
| `session_links.parquet` | Adjacent candidate links, origin and destination session keys, gaps, structural eligibility and continuity diagnostics. |
| `context.parquet` | Recorded non-extending events and their assignment to sessions, candidate links or extract edges. |
| `gaming_blocks.parquet` | Within-session funding and continuity blocks, with observed round support and boundary evidence. |
| `splits.parquet` | Locked account-grouped assignment for this partition. Use as split metadata. |
| `outcomes.parquet` | Recorded administrative self-exclusion activations and ascertainment fields, for separately authorized target design. |
| Schema, contracts and integrity files | The field dictionary and provider-v4 READMEs define the data. Each component has a checksum list. The original Common binding and shard manifests establish its release provenance. |

Feature and marker coverage and F1 destination history are already in the feature release. The Common tables retain recorded clocks, source order and null availability fields. A null means evidence is unavailable. A recorded history bound, continuity witness or missing activation cannot establish verified coverage, outcome-free follow-up or clinical status.

### Exact source and destination paths

The paths below are repository-relative. The owner-stage root is `data/archive/ml-common-delivery/`. The recipient root is `data/ml-common/` with the same relative paths. Use the original four-digit shard names.

| Partition | Source state directory | Shards |
| --- | --- | --- |
| `train` | `data/archive/processed/population/full-training/cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d/` | `shard-0000`–`shard-0437` |
| `validation` | `data/archive/processed/population/validation/e7eb77e67e5bf2d9e854577a12719fd8c87aad31e4ed0718f21b4e605b953a56/` | `shard-0000`–`shard-0093` |
| `internal_test` | `data/archive/processed/population/internal_test/9c013aba9369598f7b2f66696520e0b19af74f9e3d15aa41d8c4c6ac0c2ea7a6/` | `shard-0000`–`shard-0093` |

| Source | Relative destination |
| --- | --- |
| `<source state>/common/<shard>/{players,sessions,session_links,context,gaming_blocks}.parquet` | `<partition>/common/tables/<shard>/`, with the same filenames |
| `<source state>/common/<shard>/splits.parquet` | `<partition>/common/splits/<shard>/splits.parquet` |
| `<source state>/common-binding.json` | `<partition>/common/common-binding.json` |
| `<source state>/common/<shard>/outcomes.parquet` | `<partition>/outcomes/tables/<shard>/outcomes.parquet` |
| `<source state>/common/<shard>/checkpoint.json` | `<partition>/outcomes/integrity/<shard>/checkpoint.json` |
| `data/archive/processed/session_common/pilot-v1/common/.generations/0f947cc3492f4bce8aa2c119aa75c450/schema_dictionary.json` | `reference/schema_dictionary.json` |
| `data/raw/p1/README.md` and `data/raw/p2/README.md` | `reference/provider-v4/p1/README.md` and `reference/provider-v4/p2/README.md` |
| Checksum list generated from the verified contents of each component | `reference/SHA256SUMS`, `<partition>/common/SHA256SUMS` and `<partition>/outcomes/SHA256SUMS` |

The shared dictionary matches the current Common field registry and the schema pinned by all three partitions. The original shard manifests carry outcome counts and digests, so they travel with the outcome grant. The Common-only checksums cover the topology and split payloads independently. [Common field and role contract](session_common_contract.md)

```text
data/ml-common/
├── reference/
│   ├── SHA256SUMS
│   ├── schema_dictionary.json
│   └── provider-v4/{p1,p2}/README.md
└── {train,validation,internal_test}/
    ├── common/
    │   ├── SHA256SUMS
    │   ├── common-binding.json
    │   ├── tables/<shard>/{players,sessions,session_links,context,gaming_blocks}.parquet
    │   └── splits/<shard>/splits.parquet
    └── outcomes/
        ├── SHA256SUMS
        ├── tables/<shard>/outcomes.parquet
        └── integrity/<shard>/checkpoint.json
```

### Verify and open

The complete supplement contains **103,386,681 bytes (98.60 MiB)** of file content, before transport or filesystem overhead. Each component can be verified independently using its checksum-list SHA-256 below.

| Component | Bytes | SHA-256 of `SHA256SUMS` |
| --- | ---: | --- |
| `reference` | 66,384 | `d6af23d37554e44195f6eed43adf5fc7a14710c6a48b00132b5fc8cb71f3e0e7` |
| `train/common` | 69,098,765 | `58f63c0b10afecf869d714069471ea11f06fd416b95b0ab6557525be19afe117` |
| `train/outcomes` | 2,909,464 | `a37dd3c248cfb450636e37c7d30efba1dd420ffbfb777fda6d5e42c14d1f3708` |
| `validation/common` | 14,846,819 | `affd0adcc99255b504cf24466c3e526eefba2491aa46a221753d035411c36df9` |
| `validation/outcomes` | 617,954 | `e9053e3df91044501cac1daff00274928e4de57070bea07298756b7f1aee8969` |
| `internal_test/common` | 15,218,510 | `5094cc7cb49b4dfedee0856bf34c358907e1697302f7d4fb78fed16ca0133615` |
| `internal_test/outcomes` | 628,785 | `616446d5f54f4214c5a544a26da847a2f02d46950d2cc1294da651f11b124ab7` |

Repeat this checksum command for each authorized component, using its digest from the table.

```bash
component=reference
expected=d6af23d37554e44195f6eed43adf5fc7a14710c6a48b00132b5fc8cb71f3e0e7
(
  cd "data/ml-common/$component" &&
  printf '%s  SHA256SUMS\n' "$expected" | sha256sum --check --strict --quiet - &&
  sha256sum --check --strict --quiet SHA256SUMS
)
```

For release provenance, the partition feature manifest pins `common-binding.json` as the `common-binding` dependency. Its `shards` entries pin the corresponding original shard manifests, whose `files` entries pin the Parquet bytes. The checksum lists can be checked with the supplement alone.

Open a matching Common shard using the feature reader's shard name.

```python
from pathlib import Path

import pyarrow.parquet as pq

from examples.read_population import REPRESENTATIONS, open_partition

partition = "train"
release = open_partition(partition)
batch = next(release.read_features("F0", REPRESENTATIONS["F0"], "state", partition))
common = Path("data/ml-common") / partition / "common"
sessions = pq.read_table(common / "tables" / batch.shard / "sessions.parquet")
assert sessions.select(["player_id", "session_id"]).equals(batch.keys)
splits = pq.read_table(common / "splits" / batch.shard / "splits.parquet")
```

For transition predictors, match `(player_id, transition_id)` to strictly eligible links. Join each endpoint to the session index on `player_id` and its `from_session_id` or `to_session_id`. Keep ineligible links available for continuity diagnostics. Under a separate outcome grant, read `<partition>/outcomes/tables/<shard>/outcomes.parquet` and use its `player_id` and recorded UTC timestamp in target construction. Keep outcome records and split assignment outside predictor matrices.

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

The published observations describe complete supplied histories. Construct a prospective cohort with explicit index times, half-open observation windows, prediction horizons, and eligible follow-up before fitting predictive models. The ML Engineer owns target construction and ascertainment, window and horizon design, downstream preprocessing, feature selection, model training and comparative evaluation.

- **AUD-01** addresses prediction-time leakage and unequal follow-up in full-history designs. Set outcome-independent cutoffs and group all rows from an account in evaluation.
- **AUD-02** addresses as-of availability for retrospectively completed withdrawals, combined rounds, funding assignments and reconciliation. Require availability evidence or restrict prospective inputs.
- **AUD-11** addresses eligibility, label ascertainment and follow-up coverage. The administrative activation and filename convention describe different evidence.

Compare all five standalone feature families on the same eligible observations, target, split and tuning protocol. Any later inner cross-validation must fit learned preprocessing, imputation, feature selection and any learned representation used in that evaluation within each fold's Training portion. The population freeze was learned from the entire locked Training partition. It is the fixed reference for the two locked holdouts. [Historical audit and evidence](../AUDIT_REPORT.md) · [Reconciliation and verification record](full_training_execution_plan.md#final-frozen-publication)
