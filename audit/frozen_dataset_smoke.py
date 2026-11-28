"""Reproduce one existing Validation shard from prepared checkpoints and the approved freeze."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pyarrow.parquet as pq

from examples.read_population import INDEX_SHA256, POPULATION
from gambling_research.population.application import _score_frozen_markers, _training_inputs
from gambling_research.population.checkpoint import StageCheckpoint
from gambling_research.population.extract import AccountEvidence, numerical_shard
from gambling_research.population.plan import code_fingerprints
from gambling_research.population.scope import APPROVED_TRAINING_FREEZE, DatasetScope, load_lock, pinned_json


def main():
    index = pinned_json(POPULATION / "final-release" / APPROVED_TRAINING_FREEZE / "manifest.json", INDEX_SHA256)
    entry = index["partitions"]["validation"]
    state = (POPULATION / entry["release"]).parent
    plan_sha = entry["plan_sha256"]
    plan = pinned_json(state.parent / "plans" / f"{plan_sha}.json", plan_sha)
    if code_fingerprints() != plan["code"]:
        raise ValueError("Current production source differs from the frozen application plan")
    scope_fields = {**plan["scope"], "accounts": tuple(plan["scope"]["accounts"])}
    scope = DatasetScope(**scope_fields)
    identity, locked = load_lock()
    _, _, _, _, _, _, vocab, models, catalog, expected, _, rules, registry = _training_inputs(
        locked, APPROVED_TRAINING_FREEZE)
    evidence = AccountEvidence(POPULATION, scope, locked, identity, plan, freeze_sha256=APPROVED_TRAINING_FREEZE)
    # The final shard is the smallest and has the same frozen schema as the other shards.
    common_name = f"shard-{len(plan['shards']) - 1:04d}"
    release_manifest = pinned_json(state / "restricted-release/.current/manifest.json", entry["manifest_sha256"])
    common_record = release_manifest["dependencies"]["common-binding"]
    binding = pinned_json(state / "common-binding.json", common_record["sha256"])
    common = StageCheckpoint.open(state / "common" / common_name, expected_sha256=dict(binding["shards"])[common_name])
    members = common.record["evidence"]["accounts"]

    def compare_files(reproduced, accepted):
        files = list(reproduced.directory.glob("*.parquet"))
        for file in files:
            if not pq.read_table(file).equals(pq.read_table(accepted / file.name), check_metadata=True):
                raise ValueError(f"Frozen reproduction differs for {file.name}")
        return len(files)

    with TemporaryDirectory(prefix="population-frozen-smoke-") as scratch:
        output = Path(scratch)
        numerical, _ = numerical_shard(output / common_name, {"approved_smoke": plan_sha},
                                       common, [evidence.read(key) for key in members], vocab, models)
        scores, = _score_frozen_markers(output / "markers", [common], [numerical], vocab, models, catalog,
                                       expected, rules, registry, SimpleNamespace(check=lambda: None))
        features = compare_files(numerical, state / "numerical" / common_name)
        markers = compare_files(scores, state / "markers/scoring" / common_name)
    print(f"Validation shard reproduced for {len(members)} accounts with {features} numerical and {markers} marker/coverage tables")


if __name__ == "__main__":
    main()
