"""Measure bounded profile read-back and scope-wide sensitivity from verified artifacts."""

import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, process_time

import pyarrow.parquet as pq

from gambling_research.population import f3
from gambling_research.population.checkpoint import StageCheckpoint, atomic_json
from gambling_research.population.extract import F2_VARIANTS, strata
from gambling_research.population.release import ReleaseAccess, open_release
from gambling_research.population.scope import OUTPUT, fingerprint, load_lock, make_scope, pinned_json


def _read_checkpoint(scope, plan, locked, key, groups):
    item = locked.accounts[key]
    context = plan["account_inputs"]
    binding = {"inputs": context, "account": key, "source_sha256": item.source_sha256,
               "source_bytes": item.file_size, "stratum": groups[key], "currency": item.currency,
               "membership": locked.rows[key]}
    path = OUTPUT / "account-evidence" / fingerprint(context) / key
    if key not in scope.accounts or not path.is_dir():
        raise ValueError("Missing exact authorized account checkpoint")
    return StageCheckpoint.open(path, binding)


def sensitivity_counts(scope, plan, locked):
    """Read each verified account token checkpoint once and count both token policies."""
    groups = strata(locked)
    present = {"primary": Counter(), "sensitivity": Counter()}
    unavailable = {"primary": Counter(), "sensitivity": Counter()}
    added = Counter()
    changed_opportunities = Counter()
    tokens, changed = 0, 0
    for key in scope.accounts:
        account = _read_checkpoint(scope, plan, locked, key, groups)
        evidence = f3.read_tokens(account.directory / "f3_tokens.json.gz")
        for session in evidence.values():
            for left, right in zip(session.primary, session.sensitivity, strict=True):
                for base, sensitivity in zip(left, right, strict=True):
                    if (base.base, base.timestamp_ns, base.source_position) != (
                            sensitivity.base, sensitivity.timestamp_ns, sensitivity.source_position):
                        raise ValueError("Sensitivity changed retained source order or base token")
                    tokens += 1
                    changed += base != sensitivity
                    added.update(set(sensitivity.items) - set(base.items))
                    changed_opportunities.update(set(sensitivity.unknown) ^ set(base.unknown))
                    present["primary"].update(base.items)
                    present["sensitivity"].update(sensitivity.items)
                    unavailable["primary"].update(base.unknown)
                    unavailable["sensitivity"].update(sensitivity.unknown)
    return {
        "retained_tokens": tokens, "changed_tokens": changed, "added_modifiers": dict(added),
        "changed_modifier_opportunities": dict(changed_opportunities),
        "modifier_opportunities": {policy: {"present": dict(present[policy]), "unavailable": dict(unavailable[policy])}
                                   for policy in present},
    }


def readback(release):
    started = monotonic(), process_time()
    control_bytes = 0
    with TemporaryDirectory(prefix="population-f1-size-") as temporary:
        destination = Path(temporary) / "control.parquet"
        for scope in ("state", "transition"):
            for reader in (release.read_features, release.read_coverage):
                for batch in reader("F1", "F1/session-behavior-v1", scope, "train"):
                    table = batch.keys
                    for field in batch.values.schema:
                        table = table.append_column(field, batch.values[field.name])
                    pq.write_table(table, destination, row_group_size=8192, version="2.6", compression="zstd")
                    control_bytes += destination.stat().st_size

    pinned = pinned_json(release.directory / "manifest.json", release.manifest_sha256)
    f1_game_bytes, f2_bytes = 0, Counter()
    for key, record in pinned["views"].items():
        role, family, representation, _, _ = json.loads(key)
        if role not in {"features", "coverage"}:
            continue
        size = sum((release.directory / entry["path"]).stat().st_size for entry in record.get("shards", ()))
        if representation == "F1/session-behavior-game-aware-v1":
            f1_game_bytes += size
        if family == "F2":
            f2_bytes[representation] += size
    f1 = {"projected_control_equivalent_compressed_bytes": control_bytes, "game_aware_compressed_bytes": f1_game_bytes,
          "wall_seconds": monotonic() - started[0], "cpu_seconds": process_time() - started[1]}
    f2 = {}
    for variant in F2_VARIANTS:
        start = monotonic(), process_time()
        counts = {}
        for scope in ("state", "transition"):
            for role, reader in (("features", release.read_features), ("coverage", release.read_coverage)):
                counts[f"{scope}/{role}"] = sum(batch.keys.num_rows for batch in reader("F2", variant, scope, "train"))
        f2[variant] = {"wall_seconds": monotonic() - start[0], "cpu_seconds": process_time() - start[1],
                       "release_bytes": f2_bytes[variant], "rows": counts}
    return f1, f2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", choices=("p480", "p960"), required=True)
    parser.add_argument("--plan-sha256", required=True)
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    import re
    if not re.fullmatch(r"[0-9a-f]{64}", args.plan_sha256):
        parser.error("Expected an exact plan digest")
    _, locked = load_lock()
    scope, _ = make_scope(args.scope, locked)
    root = OUTPUT / scope.purpose
    plan = pinned_json(root / "plans" / f"{args.plan_sha256}.json", args.plan_sha256)
    if plan["scope_sha256"] != scope.sha256:
        raise ValueError("Measurement plan differs from the authenticated scope")
    state = root / args.plan_sha256
    receipt = json.loads((state / "release-receipt.json").read_bytes())
    access = ReleaseAccess(scope.dataset, "train", scope.purpose, scope.roster_sha256, receipt["freeze_sha256"])
    release = open_release(state / "restricted-release", expected_sha256=args.manifest_sha256, access_scope=access)
    evidence = sensitivity_counts(scope, plan, locked)
    f1, f2 = readback(release)
    result = {"scope": scope.purpose, "plan_sha256": args.plan_sha256, "release_sha256": args.manifest_sha256,
              "f3_scope_wide_sensitivity": evidence, "f1": f1, "f2_verified_readback": f2}
    atomic_json(state / "supplemental-profile-measurements.json", result)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
