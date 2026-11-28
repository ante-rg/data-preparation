"""Revise bounded profile dictionary provenance while preserving immutable scores."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from time import monotonic, process_time

from gambling_research.features.publication import CURRENT, GENERATIONS, _replace_link, _writer_lock, file_sha256
from gambling_research.population.checkpoint import ResourceConfig, ResourceGuard, StageCheckpoint, atomic_json
from gambling_research.population.profile_markers import scoped_marker_dictionary
from gambling_research.population.publish import f2_cache_inventory
from gambling_research.population.release import ReleaseAccess, _artifact_name, _verified, open_release
from gambling_research.population.scope import OUTPUT, document_bytes, fingerprint, load_lock, make_scope, pinned_json


def revise_profile(scope, plan, original_digest, resources):
    state = OUTPUT / scope.purpose / fingerprint(plan)
    output = state / "restricted-release"
    receipt_path = state / "release-receipt.json"
    previous_path = state / "release-receipt-before-dictionary-correction.json"
    revision_path = state / "release-revision.json"
    previous = json.loads((previous_path if previous_path.exists() else receipt_path).read_bytes())
    if previous["release_sha256"] != original_digest:
        raise ValueError("Revision requires the exact previously verified profile release")
    access = ReleaseAccess(scope.dataset, scope.partition, scope.purpose, scope.roster_sha256, previous["freeze_sha256"])
    if revision_path.exists():
        revision = json.loads(revision_path.read_bytes())
        release = open_release(output, expected_sha256=revision["release_sha256"], access_scope=access)
        release.verify()
        return revision

    # Resolve by explicit old manifest even if a crash occurred after activating the new generation.
    generations = output / GENERATIONS
    matches = [folder for folder in generations.iterdir() if folder.is_dir()
               and file_sha256(folder / "manifest.json") == original_digest]
    if len(matches) != 1:
        raise ValueError("The original immutable generation is missing or ambiguous")
    release = open_release(matches[0], expected_sha256=original_digest, access_scope=access)
    manifest = pinned_json(release.directory / "manifest.json", original_digest)
    registry_record = manifest["dependencies"]["marker-registry"]
    with _verified(release.directory, registry_record) as stream:
        registry = json.load(stream)
    rules = registry["rules"]
    binding_doc = json.loads((state / "common-binding.json").read_bytes())
    common_sha256 = manifest["provenance"]["common_sha256"]
    if fingerprint(binding_doc) != common_sha256:
        raise ValueError("The common binding differs from the published profile")
    numerical = []
    for name, _ in binding_doc["shards"]:
        path = state / "numerical" / name
        numerical.append(StageCheckpoint.open(path, expected_sha256=file_sha256(path / "checkpoint.json")))
    if fingerprint([checkpoint.sha256 for checkpoint in numerical]) != registry["source_bindings"]["numerical"]:
        raise ValueError("The numerical checkpoints differ from the profile marker source binding")
    cache = f2_cache_inventory(common_sha256, numerical)

    payloads = list(manifest["dependencies"].values())
    dictionary_updates = set()
    for grid in manifest["keys"].values():
        payloads.extend(grid["shards"])
    for identity, entry in manifest["views"].items():
        role, family, representation, observation_scope, _ = json.loads(identity)
        payloads.extend(entry.get("shards", ()))
        if family == "F2":
            entry["dependencies"] = sorted(set(entry["dependencies"]) | {"f2-cache-inventory"})
        if role == "markers" or (role == "coverage" and observation_scope.startswith("marker/")):
            prior = entry["dictionary"]
            if any(identifier in rules and not rules[identifier]["usable"] for identifier in prior):
                raise ValueError("Published marker includes a screened population rule")
            entry["dictionary"] = scoped_marker_dictionary(prior, rules, registry_record["sha256"])
            dictionary_updates.update(set(prior) & rules.keys())
            if family == "F3" and representation in manifest["dependencies"]:
                entry["dependencies"] = sorted(set(entry["dependencies"]) | {representation})
    if dictionary_updates != {identifier for identifier, rule in rules.items() if rule["usable"]}:
        raise ValueError("The revised dictionaries do not cover all scored calibrated rules")

    cache_bytes = document_bytes(cache)
    cache_sha = sha256(cache_bytes).hexdigest()
    manifest["dependencies"]["f2-cache-inventory"] = {"path": "dependencies/f2-cache-inventory", "sha256": cache_sha}
    revision_identity = {"supersedes_release_sha256": original_digest, "revised_marker_rules": len(dictionary_updates),
                         "f2_cache_inventory_sha256": cache_sha}
    manifest["provenance"].update(revision_identity)
    manifest["generation_id"] = fingerprint(revision_identity)[:32]
    # The verified reader binds the raw canonical manifest bytes, not its formatting.
    payload = document_bytes(manifest)
    revised_digest = sha256(payload).hexdigest()
    begin = monotonic(), process_time()
    with _writer_lock(output), ResourceGuard(state / "profile-revision-resources.json", resources,
                                             "profile_metadata_revision", spill=output) as guard:
        with TemporaryDirectory(prefix=".profile-revision-", dir=output) as temporary:
            target = Path(temporary) / manifest["generation_id"]
            target.mkdir(mode=0o700)
            for entry in payloads:
                guard.check()
                with _verified(release.directory, entry) as source:
                    path = target.joinpath(*_artifact_name(entry["path"]))
                    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
                    with path.open("xb") as destination:
                        shutil.copyfileobj(source, destination)
            (target / "dependencies/f2-cache-inventory").write_bytes(cache_bytes)
            (target / "manifest.json").write_bytes(payload)
            verified = open_release(target, expected_sha256=revised_digest, access_scope=access).verify()
            immutable = generations / manifest["generation_id"]
            if immutable.exists():
                open_release(immutable, expected_sha256=revised_digest, access_scope=access).verify()
            else:
                target.rename(immutable)
            _replace_link(f"{GENERATIONS}/{manifest['generation_id']}", output / CURRENT, Path(temporary))
            if not previous_path.exists():
                atomic_json(previous_path, previous)
            record = {"release_sha256": revised_digest, "freeze_sha256": previous["freeze_sha256"], "temporary": True,
                      "view_count": len(verified["views"]), "grids": len(verified["keys"]),
                      "bytes": sum(path.stat().st_size for path in immutable.rglob("*") if path.is_file()),
                      "wall_seconds": monotonic() - begin[0], "cpu_seconds": process_time() - begin[1],
                      **revision_identity}
            atomic_json(receipt_path, record)
            atomic_json(revision_path, record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("p480", "p960"), required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{64}", args.plan_sha256):
        parser.error("Expected the exact bounded plan digest")
    _, locked = load_lock()
    scope, _ = make_scope(args.scope, locked)
    path = OUTPUT / scope.purpose / "plans" / f"{args.plan_sha256}.json"
    plan = pinned_json(path, args.plan_sha256)
    if plan["scope_sha256"] != scope.sha256:
        raise PermissionError("Stored profile plan differs from the authorized scope")
    record = revise_profile(scope, plan, args.manifest_sha256, ResourceConfig(**plan["resources"]))
    print(json.dumps(record, sort_keys=True))


if __name__ == "__main__":
    main()
