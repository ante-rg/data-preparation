"""Review natural fit coverage from authenticated Training emission checkpoints."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import resource
from time import monotonic, process_time

from gambling_research.features.publication import file_sha256
from gambling_research.population import f4
from gambling_research.population.checkpoint import atomic_json, restricted_directory
from gambling_research.population.plan import apply_native_thread_limit, execution_scope
from gambling_research.population.scope import OUTPUT, TrainingFitScope, fingerprint, load_lock, pinned_json


CAPS = (1_000_000, 2_000_000, 3_000_000, 4_000_000)


def authenticated_emissions(state, plan, scope):
    preliminary = json.loads((state / "training-preliminary.json").read_bytes())
    binding = pinned_json(state / "common-binding.json", preliminary["common"]["common_sha256"])
    root = OUTPUT / "account-evidence" / fingerprint(plan["account_inputs"])
    result = {}
    for (shard, expected), group in zip(binding["shards"], plan["shards"], strict=True):
        path = state / "common" / shard / "checkpoint.json"
        common = pinned_json(path, expected)
        members = []
        for account in group:
            manifest = (root / account / "checkpoint.json").read_bytes()
            checkpoint = json.loads(manifest)
            if checkpoint["status"] != "complete" or checkpoint["evidence"]["account"] != account:
                raise ValueError("Prepared account evidence differs from Training membership")
            members.append((account, sha256(manifest).hexdigest()))
            path = root / account / "f4_emissions.json.gz"
            if path.is_symlink() or file_sha256(path) != checkpoint["files"][path.name]:
                raise ValueError("Prepared F4 emission digest differs")
            result[account] = path
        if common["binding"] != fingerprint({"plan": state.name, "shard": shard, "scope": scope.sha256,
                                              "accounts": members}):
            raise ValueError("Prepared emissions differ from the accepted common checkpoint")
    if tuple(result) != scope.accounts:
        raise ValueError("Prepared emission roster differs from complete Training")
    return result, pinned_json(state / "f4-coverage/coverage.json", preliminary["f4_coverage_sha256"])


def summarize(batch, identities, currencies, cap):
    selected = f4.f4_sampling._select(batch, identities, cap)
    summary = f4.f4_sampling._sampling_summary(batch, currencies, identities, selected, cap)
    available_cells = Counter((currencies[key], funding) for key, funding in {item[:2] for item in identities})
    retained_cells = Counter((currencies[key], funding) for key, funding in {
        identities[index][:2] for index in selected
    })
    for currency, row in summary["by_currency"].items():
        row.update(available_accounts=sum(r["available_sequences"] > 0 for key, r in summary["by_observation"].items()
                                          if currencies[key] == currency),
                   retained_accounts=sum(r["retained_sequences"] > 0 for key, r in summary["by_observation"].items()
                                         if currencies[key] == currency))
    del summary["by_observation"], summary["by_sequence_length"]
    summary["account_coverage"] = summary["retained_accounts"] / summary["available_accounts"]
    summary["missing_currencies"] = [name for name, row in summary["by_currency"].items()
                                     if row["available_rounds"] and not row["retained_rounds"]]
    summary["missing_funding"] = [name for name, row in summary["by_funding"].items()
                                   if row["available_rounds"] and not row["retained_rounds"]]
    summary["currency_funding_account_counts"] = [
        [currency, funding, count, retained_cells[currency, funding]]
        for (currency, funding), count in sorted(available_cells.items())
    ]
    return summary


def run(plan_sha, output):
    start = monotonic(), process_time()
    state = OUTPUT / "full-training" / plan_sha
    plan = pinned_json(state.parent / "plans" / f"{plan_sha}.json", plan_sha)
    _, locked = load_lock()
    scope, _ = execution_scope("full-training", locked)
    if scope.sha256 != plan["scope_sha256"]:
        raise ValueError("Accepted Training scope differs")
    approved = TrainingFitScope.from_scope(scope, locked)
    paths, baseline = authenticated_emissions(state, plan, scope)

    def load(key, *, metadata_only=False):
        return f4.read_account(paths[key], metadata_only=metadata_only)

    accounts, folds = f4._fit_metadata(approved, load, lambda key: load(key, metadata_only=True))
    held_keys = {f"fold_{index}": frozenset(keys) for index, keys in enumerate(folds, 1)}
    held_keys["final"] = frozenset()
    samples = {}
    for variant, (policy, monetary) in f4.POLICIES.items():
        for name, held in held_keys.items():
            owners = tuple(owner for owner in accounts if owner.key not in held)
            refs = f4.emissions.fit_references(owners, monetary)
            batch, identities, _ = f4._scan(owners, load, refs, policy, monetary, None)
            batch.coverage.clear()
            currencies = {owner.key: owner.currency for owner in owners}
            replay = summarize(batch, identities, currencies, 200_000)
            if any(replay[field] != baseline[variant][name][field] for field in
                   ("selection_sha256", "totals", "available_accounts", "retained_accounts", "by_currency", "by_funding")):
                raise ValueError("Structural replay differs from the accepted 200k coverage checkpoint")
            samples[variant, name] = batch, identities, currencies
        print(f"{variant}: replayed structural evidence for all four fits", flush=True)

    result = {"plan_sha256": plan_sha, "fit_scope_sha256": approved.sha256, "roster_accounts": len(paths),
              "sampling_sha256": file_sha256(Path(f4.f4_sampling.__file__)),
              "caps": {}, "recommended_cap": None}
    for cap in CAPS:
        variants = {variant: {name: summarize(*samples[variant, name], cap) for name in held_keys}
                    for variant in f4.POLICIES}
        criteria = {}
        for variant, fits in variants.items():
            rows = fits.values()
            overall = sum(row["retained_accounts"] for row in rows) / sum(row["available_accounts"] for row in rows)
            criteria[variant] = {"overall_account_coverage": overall,
                                 "minimum_account_coverage": min(row["account_coverage"] for row in rows),
                                 "final_account_coverage": fits["final"]["account_coverage"],
                                 "all_available_currencies_and_funding_represented": not any(
                                     row["missing_currencies"] or row["missing_funding"] for row in rows)}
        result["caps"][cap] = {"variants": variants, "criteria": criteria}
        if all(row["overall_account_coverage"] >= .95 and row["minimum_account_coverage"] >= .90
               and row["all_available_currencies_and_funding_represented"] for row in criteria.values()):
            result["recommended_cap"] = cap
            break
    result["measured_review_resources"] = {"wall_seconds": monotonic() - start[0], "cpu_seconds": process_time() - start[1],
                                           "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024}
    atomic_json(output, result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan-sha256", required=True)
    args = parser.parse_args()
    if len(args.plan_sha256) != 64 or any(c not in "0123456789abcdef" for c in args.plan_sha256):
        parser.error("Expected the accepted Training plan digest")
    directory = restricted_directory(OUTPUT / "training-logs")
    with apply_native_thread_limit():
        run(args.plan_sha256, directory / "f4-cap-review.json")
