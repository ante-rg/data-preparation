"""Targeted check of the frozen discovery profile and stratified subsampling."""
import csv, hashlib, json
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

from gambling_research.features.f3_v2_pilot import _profile_sample, _stability_subsets


def rows(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def check(profile, bundle):
    identity = {r["observation_id"]: r for r in rows(bundle / "observation_index.csv")}
    groups = defaultdict(list)
    for row in rows(bundle / "split_assignments.csv"):
        key = row["observation_id"]
        if row["split"] == "discovery":
            groups[(identity[key]["source_package"], int(row["size_band"]))].append(key)
    sample = [SimpleNamespace(stratum=stratum, key=key) for stratum, keys in groups.items() for key in keys]

    def rank(seed, key):
        return hashlib.sha256(seed.encode() + b":" + key.encode()).hexdigest(), key

    expected_profile = {min(keys, key=lambda key: rank("f3-v2-profile-v1", key)) for keys in groups.values()}
    assert len(expected_profile) == len(groups) == 10 and _profile_sample(sample) == expected_profile
    manifest = json.loads((profile / "provenance.json").read_text())
    assert manifest["profile_sample_sha256"] == hashlib.sha256(json.dumps(sorted(expected_profile)).encode()).hexdigest()

    # Rank leftover quota units with integer remainders of 4 * strata size / 5.
    target = 154
    allocated = {key: len(keys) * 4 // 5 for key, keys in groups.items()}
    remainder_order = sorted(groups, key=lambda key: (allocated[key] * 5 - len(groups[key]) * 4, key))
    for key in remainder_order[:target - sum(allocated.values())]:
        allocated[key] += 1
    sampled = _stability_subsets(sample)
    for replicate, got in enumerate(sampled):
        expected = set().union(*(set(sorted(group, key=lambda key: rank(f"f3-v2-stability-v1:{replicate}", key))[:allocated[stratum]])
                                 for stratum, group in groups.items()))
        assert len(got) == len(expected) == target and got == expected
        assert Counter(stratum for stratum, keys in groups.items() for key in keys if key in got) == allocated
    print({"frozen_profile_strata_verified": len(groups), "exact_discovery_subsample_assignments": len(sampled),
           "accounts_per_subsample": target})


if __name__ == "__main__":
    import sys
    check(Path(sys.argv[1]), Path(sys.argv[2]))
