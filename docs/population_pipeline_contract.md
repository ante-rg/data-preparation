# Population pipeline contract

The population entry point uses the accepted provider v4 contracts, fixed 26 November 2026 EUR conversion, and retrospective `activity-v1` topology. State keys are ordered `(player_id, session_id)`. Transition keys are ordered `(player_id, transition_id)` for structurally eligible adjacent links. Every account belongs to one shard and carries its complete witnessed chronology. [Common contract](session_common_contract.md) · [Owner-approved portfolio](population_representation_plan.json)

## Plans and grants

- `DatasetScope` binds dataset and provider versions, exact ordered roster, lock, partition, purpose, raw roots, output root, namespace, FX and topology. `AccessGrant` requires exact scope, account membership and stage permission. Frozen application grants also require the exact approved Training freeze.
- `RawOpener` validates membership and research identity before resolving a source path. It opens through directory descriptors with no symlink traversal inside the package, checks the locked size and SHA-256, and sends the same authenticated bytes to the accepted CSV parser. `apply-freeze` authenticates the original freeze and learned dependency bytes before admitting a held-out account.
- `plan` authenticates the split and amended marker manifest and writes a restricted ordered roster and a content-addressed plan before reading histories. P480 is an exact prefix of P960 and contains the accepted pilot. Expansion balances package by Training file-size quintile, with the largest account per package included explicitly. The execution grant is derived from these frozen rosters.
- `CommonBinding` pins shard manifests, ordered keys, roster, source fingerprints, split, schema, topology, FX, code and runtime. Common uses typed Parquet and 8,192-row groups. Account-local calculations share one admitted view. SQLite checks global event and common observation identity. Outcomes and split evidence remain under the restricted common checkpoint tree.
- `TrainingFitScope` governs discovery, reference estimation and calibration. F3 freezes the ordered vocabulary and matching policy. F4 freezes native or EUR transforms and model state order at actual K. `FrozenBinding` checks learned artifact bytes and refuses temporary dependencies for final use. The bounded profile measures F4 scientific fitting costs and publishes frozen-application timing reference matrices using exactly the accepted pilot models.
- `RepresentationPlan` specifies the 17 recommended and alternative representations and two conditional variants, schema factories and dependencies. The final partitions each expose the original F1 control and both conditional F3 variants as exact ordered projections. All three projections pass comparison to separately calculated controls. [Representation plan](population_representation_plan.json)

## Commands and recovery

Use the [pinned environment](../README.md#environment) and the [production recovery commands](full_training_execution_plan.md#terminal-execution-and-recovery). The accepted pilot parity checkpoint remains a dependency of `run --stage training`. `verify` authenticates an existing pinned plan and its generation without opening raw histories.

Reissue the identical command with the same plan after interruption. Completed checkpoints bind stage inputs and payload hashes. Changed code or configuration produces a new plan. F3 discovery, F4 fitting and marker thresholds are scoped to the exact fit roster. A global writer lock serializes active executors. Checkpoints require a local POSIX filesystem with directory fsync and advisory locking.

Complete Training used the approved 3M-emission, 4 GiB and eight-hour F4 budget. P480 and P960 aggregate findings and manifest identities remain in the profiling report. Their generated payloads were removed. [Historical profiling evidence](../artifacts/docs/population_profiling_report.md) · [Measured production resources](full_training_execution_plan.md#measured-production-resources)

## Verified release reader

Resolve the partition path and manifest SHA-256 from the [final index](full_training_execution_plan.md#final-frozen-publication). Each partition has a distinct `ReleaseAccess` scope and uses the same approved freeze SHA-256. The original Training manifest and freeze are retained byte for byte. The holdout manifests carry the separate owner approval dependency and their own Common and F2 cache identities.

```python
from gambling_research.population.release import open_release

release = open_release(path, expected_sha256=release_digest, access_scope=authorized_scope)
for shard in release.read_features("F2", "F2-A2", "state", "train"):
    keys = shard.keys
    predictors = shard.values
    dictionary = shard.dictionary
    provenance = shard.provenance
```

The reader checks generation, partition, access role, freeze, dependency files, hashes, key order, type, and marker value domain. Use `read_coverage` for diagnostics, `read_markers` for nullable indicators, and `read_history` for destination opportunities. Marker coverage uses the `marker/<observation-scope>` scope. A history example is namespace `f1-destination-opportunity-v1` and scope `destination_history/adjacent_switch`. The reader emits typed batches in shard/roster order. Evidence from different roles or families stays separate. F1 control can be read using `F1/session-behavior-v1` with the same state/transition scopes.

Calibrated marker rules equalize account weight over each eligible descriptor slice and use the approved left-inverse empirical CDF. Registry provenance records eligibility, zeros, ties, stability, screened rules and unresolved learned bindings. Missing F3 motifs are unsupported in the scoped vocabulary. F4 marker state identities require a model-binding decision and a two-state occupancy alias requires equal values and evaluability under the same K=2 model. [Marker policy](behavioral_marker_contract.md) · [Final frozen application](full_training_execution_plan.md#final-frozen-publication)
