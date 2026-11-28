"""Execute serial Training-only profiles and verify their restricted publications."""
from collections import Counter
import json
from time import monotonic, process_time

import pyarrow.parquet as pq

from . import f3, f4
from .checkpoint import ResourceGuard, atomic_json, directory_bytes, restricted_directory
from .extract import FAMILY_TABLES, family_file, numerical_shard, strata
from .parity import pilot_freeze
from .profile_markers import profile_markers
from .publish import profile_release
from .release import ReleaseAccess, open_release
from .scope import OUTPUT, TrainingFitScope, fingerprint


def _f3_sensitivity(vocab, accounts, numerical, guard):
    result = {}
    for name in ("F3-B2", "F3-B4"):
        corresponding = f"{name}-S"
        counts = Counter()
        for shard in numerical:
            guard.check()
            for table in FAMILY_TABLES:
                base = pq.read_table(shard.directory / family_file(name, table))
                sensitivity = pq.read_table(shard.directory / family_file(corresponding, table))
                counts[table] += int(not base.equals(sensitivity, check_metadata=True))
        equal = not any(counts.values())
        token_report, modifiers, opportunities = Counter(), Counter(), Counter()
        modifier_opportunities = {policy: {kind: Counter() for kind in ("present", "unavailable")}
                                  for policy in ("primary", "sensitivity")}
        for checkpoint in accounts.values():
            tokens = f3.read_tokens(checkpoint.directory / "f3_tokens.json.gz")
            evidence = f3.sensitivity_pair(vocab[name], vocab[corresponding], tokens, equal_scoring=equal)
            token_report.update(changed_tokens=evidence["changed_tokens"], retained_tokens=evidence["retained_tokens"])
            modifiers.update(evidence["added_modifiers"])
            opportunities.update(evidence["changed_modifier_opportunities"])
            for policy, by_kind in evidence["modifier_opportunities"].items():
                for kind, amounts in by_kind.items():
                    modifier_opportunities[policy][kind].update(amounts)
        result[name] = evidence | dict(token_report) | {"added_modifiers": dict(modifiers),
            "changed_modifier_opportunities": dict(opportunities), "unequal_shards_by_table": dict(counts),
            "modifier_opportunities": modifier_opportunities}
    return result


def _f2_profile(accounts, numerical, new_keys):
    totals, eligibility = Counter(), Counter()
    cost, f01_cost = {}, {}
    new = set(new_keys)
    for key, checkpoint in accounts.items():
        work = checkpoint.record["evidence"]
        f2 = work["f2"]
        for field, value in f2.items():
            if isinstance(value, (int, float)):
                totals[field] = max(totals[field], value) if field.startswith("max_") else totals[field] + value
        for item in f2["eligibility"]:
            eligibility[f"{item['policy']}/{item['signal']}/{item['status']}"] += item["runs"]
        for stage, resource in work["resources"].items():
            cost.setdefault(stage, {"new": Counter(), "reused": Counter()})["new" if key in new else "reused"].update(resource)
        for stage, resource in work["f01"].items():
            if isinstance(resource, dict):
                f01_cost.setdefault(stage, Counter()).update(resource)
            elif isinstance(resource, int):
                f01_cost[stage] = f01_cost.get(stage, 0) + resource
    derive, sizes = {}, Counter()
    for stage in numerical:
        for variant, telemetry in stage.record["evidence"]["resources"].items():
            if variant.startswith("F2-"):
                derive.setdefault(variant, Counter()).update(telemetry)
        for path in stage.directory.glob("F2-*.parquet"):
            sizes[path.name.split(".")[0]] += path.stat().st_size
    return {"statistics": dict(totals), "eligibility": dict(eligibility),
            "cache_bytes": sum((stage.directory / "f2_runs.parquet").stat().st_size for stage in numerical),
            "derivation_resources": derive, "variant_bytes": dict(sizes)}, cost, f01_cost


def profile_scope(args, scope, plan, directory, locked, resources, state, binding, common, accounts,
                  common_report):
    if scope.purpose not in {"p480", "p960"}:
        raise PermissionError("Profile execution requires a bounded Training profile grant")
    profile_path = state / "profile-summary.json"
    if profile_path.exists():
        verified = verify_scope(directory, scope, plan)
        return json.loads(profile_path.read_bytes()) | {"verified_on_resume": verified}
    fit = TrainingFitScope.from_scope(scope, locked)
    account_strata = strata(locked)
    roster = [(key, account_strata[key]) for key in scope.accounts]
    stage_binding = {"plan": fingerprint(plan), "common": binding.sha256, "fit_scope": fit.sha256}
    timing = monotonic(), process_time()

    def load_tokens(key):
        return f3.read_tokens(accounts[key].directory / "f3_tokens.json.gz")

    def load_emissions(key, *, metadata_only=False):
        return f4.read_account(accounts[key].directory / "f4_emissions.json.gz", metadata_only=metadata_only)

    f3_output = restricted_directory(state / "f3-discovery")
    with ResourceGuard(directory / "resource-f3.json", resources, "f3", spill=f3_output) as guard:
        vocab, discovery = f3.discover(roster, load_tokens, fit_scope=fit, output=f3_output, binding=stage_binding,
                                      guard=guard.check, wall_seconds=resources.f3_wall_seconds,
                                      rss_bytes=resources.worker_rss_bytes)
    f4_output = restricted_directory(state / "f4-profile")
    with ResourceGuard(OUTPUT / "resource-f4.json", resources, "f4", spill=f4_output, scope=scope.purpose) as guard:
        f4_profile = f4.profile(
            fit, load_emissions, output=f4_output, binding=stage_binding, guard=guard.check,
            optimizer=scope.purpose == "p480",
            load_metadata=lambda key: load_emissions(key, metadata_only=True), cpu_limit_seconds=resources.f4_cpu_seconds,
        )
    _, models = pilot_freeze()
    numerical = []
    with ResourceGuard(directory / "resource-numerical.json", resources, "frozen_application") as guard:
        for shard in common:
            guard.check()
            group = shard.record["evidence"]["accounts"]
            checkpoint, _ = numerical_shard(state / "numerical" / shard.directory.name,
                stage_binding | {"common_shard": shard.sha256,
                                 "vocabularies": {name: frozen.sha256 for name, frozen in vocab.items()},
                                 "f4_timing_references": {name: frozen.sha256 for name, frozen in models.items()}},
                shard, [accounts[key] for key in group], vocab, models)
            numerical.append(checkpoint)
        sensitivity = _f3_sensitivity(vocab, accounts, numerical, guard)

    marker_root = restricted_directory(state / "markers")
    with ResourceGuard(directory / "resource-markers.json", resources, "marker_profile", spill=marker_root / "spill") as guard:
        marker_result = profile_markers(marker_root, binding, fit, roster, common, numerical, vocab, guard)
    with ResourceGuard(directory / "resource-publication.json", resources, "restricted_publication",
                       spill=state / "restricted-release") as guard:
        publication = profile_release(state, scope, plan, binding, common, numerical, accounts, vocab, models,
                                      marker_result, guard)

    new_keys = common_report.get("new_keys", ())
    f2_report, costs, f01_cost = _f2_profile(accounts, numerical, new_keys)
    common_report = {key: value for key, value in common_report.items() if key != "new_keys"}
    result = {
        "status": "verified_restricted_profile", "scope": scope.purpose, "release_eligible": False,
        "common": common_report, "account_local_stage_resources": costs, "f01": f01_cost,
        "f2": f2_report, "f3": {"discovery": discovery, "sensitivity": sensitivity,
                               "vocabulary_widths": {name: len(frozen.vocabulary) for name, frozen in vocab.items()}},
        "f4": f4_profile | {"frozen_application": "accepted pilot timing reference",
                           "scientific_model_selection_completed": False},
        "markers": marker_result[-1], "publication": publication,
        "working_generation_bytes": directory_bytes(state),
        "wall_seconds_after_common": monotonic() - timing[0], "cpu_seconds_after_common": process_time() - timing[1],
    }
    atomic_json(profile_path, result)
    return result


def verify_scope(directory, scope, plan, *, expected_sha256=None):
    state = directory / fingerprint(plan)
    if scope.purpose == "pilot":
        from .parity import require_gate
        result = require_gate(OUTPUT, plan)
        gate = json.loads((OUTPUT / "parity-gate.json").read_bytes())
        if ((expected_sha256 is not None and expected_sha256 != gate["sha256"])
                or result["plan_sha256"] != fingerprint(plan)):
            raise ValueError("The accepted parity receipt corresponds to a different digest or plan")
        return result
    record = json.loads((state / "release-receipt.json").read_bytes())
    if expected_sha256 is not None and expected_sha256 != record["release_sha256"]:
        raise ValueError("Pinned release digest differs from the profile receipt")
    access = ReleaseAccess(scope.dataset, scope.partition, scope.purpose, scope.roster_sha256, record["freeze_sha256"])
    release = open_release(state / "restricted-release", expected_sha256=record["release_sha256"], access_scope=access)
    result = release.verify()
    return {"status": "verified", "scope": scope.purpose, "release_sha256": record["release_sha256"],
            "key_counts": result["keys"], "view_count": len(result["views"])}
