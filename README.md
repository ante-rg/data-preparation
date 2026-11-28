# Behavioral risk research in online gambling

The verified retrospective population release covers **10,000 locked accounts**, **92,561 activity-session states** and **81,197 eligible adjacent transitions**. Each partition has 19 numerical representations, 234 published marker columns and the same 56 Training-calibrated thresholds. The release supports responsible-gambling research and harm prevention.

[ML Engineer handoff](docs/ml_engineer_handoff.md) · [Final dataset index](data/processed/population/final-release/fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a/manifest.json) · [Release and verification record](docs/full_training_execution_plan.md#final-frozen-publication) · [Research archive](artifacts/README.md)

## Environment

Run from the repository root with Python 3.12.16. Create an environment for a fresh checkout.

```bash
python3.12 -m venv .venv-population
population_python=.venv-population/bin/python
"$population_python" -m pip install -r requirements-research.txt -e '.[dev,common,f4]'
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
```

The private Data Engineering workspace can reuse `data/archive/processed/session_common/.f4-session-venv/bin/python` as `population_python`.

Use `gambling_research.runtime` for pipeline commands so pandas uses the recorded string storage.

## Read and verify

```bash
"$population_python" -m gambling_research.runtime examples.read_population train
for partition in train validation internal_test; do
  "$population_python" -m gambling_research.runtime examples.read_population "$partition" --verify
done
```

The example opens one indexed partition, reads each family on both observation scopes, and retrieves markers and coverage separately. Readers authenticate the release and dependency digests. [Python example and data contract](docs/ml_engineer_handoff.md#python-example)

## Data layout

- `data/processed/` is the published feature handoff. It contains the three final releases and the final index, including the verification receipt, freeze approval and deferred or excluded definitions. Preserve each release's internal `.current` symlink when copying the tree.
- `data/archive/` is owner-only Data Engineering storage for provider inputs, Common shards and outcomes, split and identity material, approved recovery checkpoints, verification evidence and the pinned environment. The `data/raw` symlink preserves the locked provider paths. Retained private report exports live under `data/archive/reports/`.

The [ML Engineer handoff](docs/ml_engineer_handoff.md#prospective-ml-work) describes the separate requirements for a point-in-time cohort and outcome data.

## Prepare the p1/p2 inputs

Use the original `data/raw/p1` and `data/raw/p2` paths, with each package's `README.md`, `account_currency.csv` and `csv/<NetID>/<UserID>[SE].csv` layout. Place validation output in the private archive. Preserve the existing owner-only split and identity material under `data/archive/processed/session_common/`. The population runner authenticates each source history against the locked roster before admission.

```bash
umask 077
for package in p1 p2; do
  "$population_python" -m gambling_research.runtime gambling_research.cli validate \
    --raw "data/raw/$package" --config config/validation_v4.toml \
    --out "data/archive/provider-validation/$package"
done
```

A replacement corpus requires a new dataset scope, authenticated roster and split, and explicit decisions about whether to transfer or fit vocabularies, models, transforms and thresholds. The existing freeze authorizes the recorded corpus. [p1 provider contract](data/raw/p1/README.md) · [p2 provider contract](data/raw/p2/README.md)

## Generate or resume the approved datasets

The generation, independent artifact audit and bounded replay commands use the original checkpoint paths. In the private workspace, restore the required paths from the `data/archive/processed/` mirror to `data/processed/` before running them. For a full recovery, `cp -an data/archive/processed/. data/processed/` copies the archived paths without replacing release files. This makes `data/processed/` a private working tree until the recovery paths are separated again.

Use the accepted Training base checkpoints, original private split and identity material, and approved F4 review. For frozen held-out application alone, start at `apply-freeze` with the verified Training release and its restored metadata. Reissuing the same command resumes compatible checkpoints. Use a retained matching source snapshot and accepted evidence when rebuilding a missing pre-approval Training stage. Raw CSVs alone cannot reproduce the exact frozen release.

```bash
population() {
  "$population_python" -m gambling_research.runtime gambling_research.population "$@"
}
population finalize-training \
  --plan-sha256 cfaafea0d38b3258984974455b4bd0a76cad5a8c97179fbb0f532ba80735b77d \
  --review-sha256 c000b6476c11acb293556ab76d722929d077299cc906714ca960e181f1386a05
population apply-freeze \
  --freeze-sha256 fd20d19df0220ccdb319a82df10ce41998ba10f059397de20eb8db3fcaffa26a
"$population_python" -m gambling_research.runtime audit.frozen_dataset_verification
```

The final verification command checks the partition publications and writes the final index. A bounded reproduction of one prepared Validation shard is available with `"$population_python" -m gambling_research.runtime audit.frozen_dataset_smoke`. [Recovery and production resource record](docs/full_training_execution_plan.md)

## Repository layout

| Path | Contents |
| --- | --- |
| `src/gambling_research/` | Provider admission, Common data, numerical kernels, marker scoring and release readers |
| `audit/` | Shared extraction helpers, split evidence tools and verification utilities |
| `config/`, `tests/` | Pinned policies and retained regression coverage |
| `docs/`, `examples/` | Component contracts, release record and working reader example |
| `artifacts/` | Historical research decisions, aggregate findings and verification evidence |

The release contains retrospective full-history observations. Prospective window design, point-in-time availability and outcome ascertainment remain open under AUD-01, AUD-02 and AUD-11. [ML Engineer responsibilities and limitations](docs/ml_engineer_handoff.md#prospective-ml-work)
