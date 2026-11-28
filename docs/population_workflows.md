# Population workflows

## Read the frozen handoff

Set up the pinned environment and run the per-partition examples from the repository root. Use the feature handoff with Common-only v2. Obtain the separate outcome grant and the applicable partition grant before accessing outcome data. [Environment and reader](../README.md#environment) · [ML Engineer handoff](ml_engineer_handoff.md) · [Common-only delivery](common_delivery.md)

## Historical replay and continuation

The published retrospective release is immutable. Historical continuation requires the original authenticated runtime, source snapshot, plan, approval and stage inputs. The owner-only archive holds the retained evidence. The prepared-shard smoke replay requires its original checkpoints. Follow the release record for historical commands and the exact freeze. [Accepted release record](full_training_execution_plan.md#terminal-execution-and-recovery)

## Fresh extraction

Fresh extraction is an owner-gated Data Engineering workflow. Start with the p1 and p2 provider-v4 packages, a complete reviewed exposure inventory, an authorized roster and locked split, and an approved plan. Keep the intake, identity material and output in a private workspace. [p1 contract](provider-v4/p1/README.md) · [p2 contract](provider-v4/p2/README.md) · [Population pipeline contract](population_pipeline_contract.md)

A fresh Training extraction produces F0–F2 and the Training inputs for F3/F4. A new fit, calibration or release requires separate owner decisions. The current frozen handoff uses its original approved Training artifacts. Supervised predictive work has separate provider-evidence and protocol gates. [Prospective ML readiness](ml_engineer_handoff.md#prospective-ml-work)
