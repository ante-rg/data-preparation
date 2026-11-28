# Common-only delivery v2

Replace the original Common-only supplement and any copies of it with `common-only-v2`. Stage root `data/archive/ml-common-delivery-v2/` maps to recipient root `data/ml-common/`. Copy `reference/` and the `<partition>/common/` components listed in the recipient's access grant. Keep owner-only storage. Training, Validation and Internal Test remain separately authorized.

## Disclosure and projection

The original account reconciliation is exact. Subtract the number of rows in `context.parquet` and the sum of `sessions.qualifying_event_count` from `players.source_event_count`, grouped by `player_id`. The remainder is the exact number of recorded self-exclusion activations. The presence of a row in the separate outcome table can therefore be inferred from a positive remainder. This calculation does not establish clinical status or complete ascertainment.

Dropping the account total alone leaves a second route. The inclusive `first_event_position` to `last_event_position` span, minus that session's qualifying activity and context, gives the count inside the session. The strict span between `session_links.from_event_position` and `to_event_position`, minus the link's context, gives the intersession count. Visible edge positions and raw history bounds also expose information about hidden rows at the extract edges. Provider source-order endpoints can substitute for positions across uninterrupted runs.

The derivative drops the columns below and keeps the remaining values, schemas for retained fields, row order, keys and split rows. It also drops numeric continuity segment IDs, which count source breaks. It keeps the recorded activity and context clocks, session ordinals, boundary witnesses, eligibility and coarse continuity diagnostics. These remain retrospective diagnostics.

| Table | Omitted columns |
| --- | --- |
| `players` | `source_event_count`, `first_recorded_utc`, `last_recorded_utc` |
| `sessions` | `first_event_position`, `last_event_position`, `first_source_order`, `last_source_order`, `left_witness_position`, `right_witness_position`, `first_continuity_segment`, `last_continuity_segment` |
| `session_links` | `from_event_position`, `to_event_position`, `from_source_order`, `to_source_order`, `destination_right_witness_position` |
| `gaming_blocks` | `first_round_position`, `last_round_position`, `first_round_source_order`, `last_round_source_order`, `continuity_segment` |
| `context` | `source_position`, `source_order`, `continuity_segment` |

The correction addresses deterministic reconstruction from Common source reconciliation. It does not establish de-identification or prospective availability. Keep the original Common binding, source artifacts and shard manifests in restricted custody. The derivative manifest carries the original Common binding and feature release digests as provenance. The derivative has its own schema and file digests.

## Contents and paths

```text
data/ml-common/
├── reference/
│   ├── SHA256SUMS
│   ├── schema_dictionary.json
│   └── provider-v4/{p1,p2}/README.md
└── {train,validation,internal_test}/
    └── common/
        ├── SHA256SUMS
        ├── manifest.json
        ├── tables/<shard>/{players,sessions,session_links,context,gaming_blocks}.parquet
        └── splits/<shard>/splits.parquet
```

The source files came from `data/archive/ml-common-delivery/<partition>/common/`, with the same table and split filenames. That restricted bundle preserves the byte-exact inputs from the following original state directories.

| Partition | Original state directory under `data/archive/processed/population/` | Shards |
| --- | --- | --- |
| `train` | `full-training/cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d/` | `shard-0000`–`shard-0437` |
| `validation` | `validation/e7eb77e67e5bf2d9e854577a12719fd8c87aad31e4ed0718f21b4e605b953a56/` | `shard-0000`–`shard-0093` |
| `internal_test` | `internal_test/9c013aba9369598f7b2f66696520e0b19af74f9e3d15aa41d8c4c6ac0c2ea7a6/` | `shard-0000`–`shard-0093` |

The shared reference contains the projected field dictionary and byte-exact provider contracts. The repository also carries both contracts. [p1 provider contract](provider-v4/p1/README.md) · [p2 provider contract](provider-v4/p2/README.md)

### Separately granted outcome component

The original `data/archive/ml-common-delivery/<partition>/outcomes/` remains the source for separately granted outcomes. Its authorized install destination is `data/ml-common/<partition>/outcomes/`, with separate access controls. Its `tables/<shard>/outcomes.parquet` records administrative activations and its `integrity/<shard>/checkpoint.json` authenticates those bytes against the original publication. Those shard manifests contain outcome counts and remain with the outcome grant. Their Common table digests apply to the original tables. Keep outcome rows and split metadata outside predictor matrices.

## Verify and join

The four Common-only components contain **83,849,967 bytes (79.97 MiB)** before transport or filesystem overhead.

| Component | Bytes | SHA-256 of `SHA256SUMS` |
| --- | ---: | --- |
| `reference` | 49,045 | `7384f8fbe5aa92f83243eb3a39829dd1c9bec6e0785d658b219f60b57cf518df` |
| `train/common` | 58,383,981 | `865c6ff9e49e1b45f5688aed8ce72f43576f0a48e5c18902f73fe82098ed2fbc` |
| `validation/common` | 12,549,438 | `c526fed324368194445e9f5ec824f9402355443ce63d6df4200e7552ad7e249a` |
| `internal_test/common` | 12,867,503 | `dccbb7e55468c7e3f8491fe7266087488d67ad5446be3a135eb6e44e141be6ac` |

For separately authorized outcome delivery, the original `SHA256SUMS` pins are below.

| Component | SHA-256 of `SHA256SUMS` |
| --- | --- |
| `train/outcomes` | `a37dd3c248cfb450636e37c7d30efba1dd420ffbfb777fda6d5e42c14d1f3708` |
| `validation/outcomes` | `e9053e3df91044501cac1daff00274928e4de57070bea07298756b7f1aee8969` |
| `internal_test/outcomes` | `616446d5f54f4214c5a544a26da847a2f02d46950d2cc1294da651f11b124ab7` |

For each authorized component, verify its checksum list against the table, then verify its files. For each Common component, `manifest.json` also pins the derivative schema dictionary and the upstream feature manifest.

```bash
component=reference
expected=7384f8fbe5aa92f83243eb3a39829dd1c9bec6e0785d658b219f60b57cf518df
(
  cd "data/ml-common/$component" &&
  printf '%s  SHA256SUMS\n' "$expected" | sha256sum --check --strict --quiet - &&
  sha256sum --check --strict --quiet SHA256SUMS
)
```

Use the released feature reader's shard name to open the matching Common tables.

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

Match transition predictors on `(player_id, transition_id)` with `structurally_eligible` links. Join the origin and destination to `sessions` using `(player_id, from_session_id)` and `(player_id, to_session_id)` against `(player_id, session_id)`. Keep context, gaming-block diagnostics and published feature and marker coverage in their declared roles.
