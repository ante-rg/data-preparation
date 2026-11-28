"""Read or verify one partition of the published population from the repository root."""
import argparse
import json
from pathlib import Path

from gambling_research.population.release import ReleaseAccess, open_release
from gambling_research.population.scope import APPROVED_TRAINING_FREEZE, pinned_json

POPULATION = Path("data/processed/population")
INDEX_SHA256 = "e0bfc003f7ffd98d8cbfc01b185106ceb2ff0fc3b3dee6bb0f1bb356b09f4827"
REPRESENTATIONS = {
    "F0": "F0/session-aggregates-v1",
    "F1": "F1/session-behavior-game-aware-v1",
    "F2": "F2-A2",
    "F3": "F3-A2",
    "F4": "F4-A2",
}


def open_partition(partition):
    index = pinned_json(POPULATION / "final-release" / APPROVED_TRAINING_FREEZE / "manifest.json", INDEX_SHA256)
    entry = index["partitions"][partition]
    path = POPULATION / entry["release"]
    manifest = pinned_json(path / ".current/manifest.json", entry["manifest_sha256"])
    return open_release(path, expected_sha256=entry["manifest_sha256"],
                        access_scope=ReleaseAccess(**manifest["scope"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("partition", choices=("train", "validation", "internal_test"))
    parser.add_argument("--verify", action="store_true", help="Read and verify every published shard")
    args = parser.parse_args()
    release = open_partition(args.partition)
    if args.verify:
        report = release.verify()
        print(json.dumps({"partition": args.partition, "grids": len(report["keys"]),
                          "views": len(report["views"]), "manifest_sha256": release.manifest_sha256}))
        return
    for family, representation in REPRESENTATIONS.items():
        for scope in ("state", "transition"):
            batch = next(release.read_features(family, representation, scope, args.partition))
            coverage = next(release.read_coverage(family, representation, scope, args.partition))
            assert batch.keys.equals(coverage.keys)
            print(f"{family} {representation} {scope}: {batch.keys.num_rows} rows, {batch.values.num_columns} features")
    baseline = REPRESENTATIONS["F0"]
    markers = next(release.read_markers("F0", baseline, "state", args.partition))
    coverage = next(release.read_coverage("F0", baseline, "marker/state", args.partition))
    # Marker and coverage grids can declare different Arrow key nullability.
    assert markers.keys.to_pylist() == coverage.keys.to_pylist()
    print(f"F0 state markers: {markers.values.num_columns} columns with separate coverage")


if __name__ == "__main__":
    main()
