# Research archive

The [root README](../README.md) is the operational entry point. This archive records the experiments, decisions and verification that led to the final release.

| Location | What it preserves |
| --- | --- |
| `root/` | Historical README, [research roadmap](root/research_roadmap.md) and audit reports |
| `docs/` | Session preflight, bounded experiment reports, scientific decisions, coverage reviews and [research timeline](docs/research_status.md) |
| `audit/` | Superseded standalone oracles and profiling runners |
| `source/` | [Source-only snapshot](source/original-training-source.tar.gz) of the original Training plan implementation and its [SHA-256 checksum](source/original-training-source.sha256) |

The [path index](path-index.json) maps historical paths. Some documents describe the original checkout and refer to superseded payloads. P480 and P960 aggregate findings and release identities remain in the [profiling report](docs/population_profiling_report.md). Replaying archived scripts may require the original checkout and inputs.

Published releases live in `data/processed/`. Historical replay instructions are for the data owner. The ML Engineer delivery intentionally excludes raw histories, private identity and split-lock material, historical extraction checkpoints, and owner-only audit logs and row-level verification evidence. Retained private evidence is stored under the Git-ignored `data/archive/` tree. [Historical replay workflow](../docs/population_workflows.md#historical-replay-and-continuation)

## Representation decisions

The session preflight evaluated conservative activity boundaries and round-only comparators. The owner approved the qualifying-activity topology for state observations while retaining conservative gaming and transition checks. Earlier full-history pilots and sample-size profiles established parity and coverage, with a fixed population split and separate final fitting.

The final portfolio keeps the F0 baseline, both F1 definitions, all six F2 weighting and segmentation variants, seven F3 variants and three successful F4 variants. F3-A4 preserves bounded gaps with category coverage, where A3's global ranking produced only round motifs in the pilot. F3-B2 preserves the extended-token contrast with more behavioral scope than B1. Global-ranked B3 had the highest pilot redundancy. B1-S and B3-S share their primary representations' historical disposition. B2-S and B4-S remain exact projections after whole-Training and held-out equivalence checks. F4-B1 was inconclusive under the matched-GMM stability gate. Unsupported marker identities remain deferred or excluded from scoring. [Original representation review](../docs/final_feature_representation_review.md) · [Owner decisions](../docs/research_decisions.md) · [Final results](../docs/full_training_execution_plan.md#final-frozen-publication)

Production retains the source tree, all modules reached through runtime or test imports, the fingerprinted pilot-named helpers, required reports and contract files, and all regression tests. The current preparation and release commands do not load archived runners.
