"""Reconstruct account exposure and construct a split from verified metadata only."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
import os
from pathlib import Path

from audit.f2_coverage_sensitivity import candidates
from audit.session_architecture_preflight import (
    BASELINE, OUTCOME, PACKAGES, RAW, ROOT, exposure_rosters, package_inputs,
)
from audit.session_preflight_oracle import selection as preflight_audit_selection
from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity
from gambling_research.features.common_split import (
    AdmittedRoster, ExposureInventory, RosterAccount, allocate_splits,
    canonical_json, create_identity_key, exposure_payload, publish_locked_split,
    read_identity_key, split_summary,
)
from gambling_research.features.export import package_catalog
from gambling_research.features.publication import file_sha256


PREFLIGHT = "reports/session_preflight/statistics.json"
PREFLIGHT_SHA256 = "8675aaa79b0d72f5f741c4bb90f8369a0f5912fe7b54d5548f6a20bbe6118186"
PREFLIGHT_AUDIT = "reports/session_preflight/independent_verification.json"
PREFLIGHT_AUDIT_SHA256 = "a4e90fc8daca000126c6fc1b37e134528af0137d0afda0cfd8373758ad3f421f"
SMOKE_EVIDENCE = "reports/session_foundation/common_split_smoke_evidence.json"
_SMOKE_REASON = "Session preflight integration smoke"


def _json(path, expected_sha256=None):
    content = path.read_bytes()
    if expected_sha256 is not None and sha256(content).hexdigest() != expected_sha256:
        raise ValueError(f"Verified metadata has changed: {path.name}")
    return json.loads(content)


def _csv_rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        yield from csv.DictReader(stream)


def _hashes(*names):
    return {name: file_sha256(ROOT / name) for name in names}


def _validation_path(package):
    return f"reports/v4/{package}/validation.json"


def _load_roster(identity):
    preflight = _json(ROOT / PREFLIGHT, PREFLIGHT_SHA256)
    if file_sha256(ROOT / PREFLIGHT_AUDIT) != PREFLIGHT_AUDIT_SHA256:
        raise ValueError("Verified population preflight evidence has changed")
    evidence = preflight["provenance"]["source_and_evidence_sha256"]
    if _hashes(*evidence) != evidence:
        raise ValueError("Preflight source or evidence fingerprints have changed")
    baseline = _json(BASELINE, evidence[BASELINE.relative_to(ROOT).as_posix()])
    snapshot = baseline["raw_input_sha256"]
    if (baseline["history_mode"] != "full_history" or baseline["accounts"] != 10_000
            or baseline["packages"] != list(PACKAGES)):
        raise ValueError("Expected the verified full-history v4 baseline roster")
    _, lookup = package_catalog(RAW, PACKAGES)
    accounts = []
    reports_by_package = {}
    for package in PACKAGES:
        for name in ("README.md", "account_currency.csv"):
            if snapshot[f"{package}/{name}"] != file_sha256(RAW / package / name):
                raise ValueError("Current provider metadata differs from the verified v4 snapshot")
        reports, catalog = package_inputs(package, snapshot, lookup)
        validation_path = _validation_path(package)
        report = _json(ROOT / validation_path, evidence[validation_path])
        if reports != {row["file"]: row for row in report["players"]}:
            raise ValueError("Admission loaded conflicting validation metadata")
        reports_by_package[package] = report
        for relative_path, (provider_id, mapped) in catalog.items():
            report = reports[relative_path]
            accounts.append(RosterAccount(
                player_id=identity.player_id(ACCOUNT_NAMESPACE, provider_id),
                source_package=package, provider_id=provider_id,
                relative_path=relative_path, currency=mapped["currency"],
                currency_status=report["currency_status"], source_sha256=report["sha256"],
                recorded_activation=report["event_types"].get(OUTCOME, 0) > 0,
                file_size=mapped["path"].stat().st_size,
            ))
    counts = Counter(a.stratum for a in accounts)
    if counts != {("p1", False): 3884, ("p1", True): 648, ("p2", False): 5122, ("p2", True): 346}:
        raise ValueError("Canonical roster no longer agrees with verified preflight strata")
    if len({a.player_id for a in accounts}) != len(accounts):
        raise ValueError("Unified v4 roster has a duplicate research account")
    roster = AdmittedRoster(tuple(sorted(accounts, key=lambda a: a.player_id)),
                            sha256(canonical_json(snapshot)).hexdigest(),
                            dict(evidence) | _hashes(PREFLIGHT, PREFLIGHT_AUDIT))
    return roster, lookup, reports_by_package, preflight


def _legacy_timeline_paths(accounts):
    """Crosswalk only the published individual examples by account and operator network."""
    by_provider = {account.provider_id: account for account in accounts}
    result = {}
    for scope in ("full", "compact"):
        base = f"reports/{scope}"
        selected = set(_json(ROOT / base / "eda/provenance.json")["plotted_histories"])
        validation_rows = _json(ROOT / base / "validation.json")["players"]
        mapped = set()
        seen = set()
        for row in validation_rows:
            if row["file"] not in selected:
                continue
            seen.add(row["file"])
            if len(row["player_ids"]) != 1:
                raise ValueError("An individual legacy timeline has an ambiguous account mapping")
            account = by_provider.get(row["player_ids"][0])
            if account is not None:
                if Path(account.relative_path).parent.name != Path(row["file"]).parent.name:
                    raise ValueError("Matched legacy and v4 account IDs have contradictory networks")
                mapped.add(f"{account.source_package}/{account.relative_path}")
        if seen != selected:
            raise ValueError("A legacy timeline lacks matching validation metadata")
        result[f"Legacy {scope} EDA individual timelines"] = (
            mapped, _hashes(f"{base}/eda/provenance.json", f"{base}/validation.json"))
    return result


def _behavioral_audit_paths(summary, target):
    """The historical verifier consulted the first five unique files with a win trigger."""
    selected = set()
    for row in _csv_rows(summary):
        if int(row["win_triggers"]):
            selected.add(row["file"])
        if len(selected) == target:
            return selected
    raise ValueError("Cannot reconstruct the historical five-account behavioral sample")


def prepare_inputs(identity):
    """Prepare the roster and conservative exposure inventory without opening history CSVs."""
    roster, lookup, reports, preflight = _load_roster(identity)
    by_source = {f"{a.source_package}/{a.relative_path}": a.player_id for a in roster.accounts}
    recorded = exposure_rosters(lookup)
    original_counts = preflight["population"]["counts"]
    if any(len(paths) != original_counts[f"exposure/{reason}/accounts"] for reason, paths in recorded.items()):
        raise ValueError("Historical exposure selectors disagree with verified preflight counts")
    if len(set().union(*recorded.values())) != 580:
        raise ValueError("Historical preflight exposure union changed")
    evidence = {
        "F2 coverage sensitivity": ("audit/f2_coverage_sensitivity.py", "audit/f2_coverage_sensitivity.json"),
        "F2 topology audit": ("audit/sequence_topology_checks.py", "AUDIT_TIME_SERIES.md"),
        "Cutoff smoke audit": ("audit/real_cutoff_smoke.py", "AUDIT_REPORT.md"),
        "F0 F1 sampled audit": ("audit/prior_findings.py", "AUDIT_TIME_SERIES.md"),
        "F2 smoke audit": ("audit/time_series_smoke.py", "docs/research_decisions.md"),
        "EDA individual timelines": tuple(f"reports/v4/{pkg}/eda/provenance.json" for pkg in PACKAGES),
        "F3 v1": ("data/processed/f3_pilot/provenance.json", "data/processed/f3_pilot/observation_index.csv"),
        "F3 v2": ("data/processed/f3_v2/provenance.json", "data/processed/f3_v2/observation_index.csv"),
        "F4": ("data/processed/f4/provenance.json", "data/processed/f4/observation_index.csv"),
    }
    sources = {reason: (paths, _hashes(PREFLIGHT, *evidence[reason])) for reason, paths in recorded.items()}

    f2_seen = Counter()
    f2_export = set()
    for package, band, _, _, path in candidates():
        f2_seen[package, band] += 1
        if f2_seen[package, band] % 6 == 1:
            f2_export.add(path.relative_to(RAW).as_posix())
    if len(f2_export) != 40 or not f2_export <= recorded["F2 coverage sensitivity"]:
        raise ValueError("The bounded F2 exporter roster no longer reconciles")
    sources["F2 40-history export and cutoff oracle"] = (f2_export, _hashes(
        "audit/f2_v4_export_check.py", "audit/f2_coverage_sensitivity.py", "AUDIT_TIME_SERIES.md"))
    sources["Original F0/F1 behavioral and EDA oracle"] = (recorded["Cutoff smoke audit"], _hashes(
        "audit/behavior_oracle.py", "audit/eda_oracle.py", "AUDIT_REPORT.md"))

    preflight_audit = _json(ROOT / PREFLIGHT_AUDIT, PREFLIGHT_AUDIT_SHA256)["bounded_raw_replay"]
    recovered = _json(ROOT / SMOKE_EVIDENCE)
    smoke = recovered["preflight_integration_smoke"]
    behavioral = recovered["behavioral_eda_targeted_verifier"]
    if (smoke["selector"] != "first_validation_player_in_array_order_per_package" or smoke["exit_code"] != 0
            or behavioral["selector"] != "first_five_distinct_files_with_positive_win_triggers_in_each_behavioral_summary_csv"
            or behavioral["accounts_per_package"] != 5):
        raise ValueError("Recovered smoke selectors do not match the recorded execution")
    smoke_paths = set()
    for package, report in reports.items():
        validation_path = _validation_path(package)
        paths = {row["file"] for row in preflight_audit_selection(report)}
        if len(paths) != preflight_audit[package]["accounts"]:
            raise ValueError("Independent preflight oracle roster no longer reconciles")
        sources[f"Independent session preflight oracle {package}"] = (
            {f"{package}/{path}" for path in paths},
            _hashes(PREFLIGHT_AUDIT, "audit/session_preflight_oracle.py", validation_path),
        )

        eda_provenance = f"reports/v4/{package}/eda/provenance.json"
        actual_plotted = {f"{package}/{path}" for path in _json(ROOT / eda_provenance)["plotted_histories"]}
        if actual_plotted != {path for path in recorded["EDA individual timelines"] if path.startswith(f"{package}/")}:
            raise ValueError("Historical EDA plot selection differs from the generated artifact roster")
        base = f"reports/v4/{package}/behavioral"
        examples = list(_csv_rows(ROOT / base / "examples.csv"))
        if len(examples) != _json(ROOT / base / "provenance.json")["example_rows"]:
            raise ValueError("Historical behavioral EDA examples are incomplete")
        if any(lookup[package, row["player_id"]]["file"] != row["file"] for row in examples):
            raise ValueError("Historical behavioral examples disagree with canonical account mapping")
        sources[f"Behavioral EDA individual examples {package}"] = (
            {f"{package}/{row['file']}" for row in examples},
            _hashes(f"{base}/examples.csv", f"{base}/provenance.json"),
        )
        summary_path = f"{base}/summary.csv"
        sampled = _behavioral_audit_paths(ROOT / summary_path, behavioral["accounts_per_package"])
        sources[f"Independent behavioral EDA sample {package}"] = (
            {f"{package}/{path}" for path in sampled}, _hashes(summary_path, SMOKE_EVIDENCE),
        )

        first = report["players"][0]
        observed = smoke["output_by_package"][package]
        if observed["accounts"] != 1 or first["rows"] != observed["source_rows"]:
            raise ValueError("Recovered preflight smoke membership disagrees with the verified validation order")
        smoke_paths.add(f"{package}/{first['file']}")
    sources[_SMOKE_REASON] = (smoke_paths, _hashes(SMOKE_EVIDENCE, "audit/session_architecture_preflight.py",
                                                  *(_validation_path(package) for package in PACKAGES)))

    sources.update(_legacy_timeline_paths(roster.accounts))
    inventory = ExposureInventory(
        {reason: frozenset(by_source[path] for path in paths) for reason, (paths, _) in sources.items()},
        {reason: hashes for reason, (_, hashes) in sources.items()},
    )
    return roster, inventory


def write_restricted_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(canonical_json(payload))


def _check_output(path):
    if not path.resolve().is_relative_to((ROOT / "data/processed").resolve()):
        raise ValueError("Split outputs and the identity key must reside under ignored data/processed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    key = commands.add_parser("create-key")
    key.add_argument("--key", required=True, type=Path)
    for name in ("inventory", "lock"):
        command = commands.add_parser(name)
        command.add_argument("--key", required=True, type=Path)
        command.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    _check_output(args.key)
    if args.command == "create-key":
        args.key.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        create_identity_key(args.key)
        return

    _check_output(args.out)
    identity = ResearchIdentity(read_identity_key(args.key))
    roster, inventory = prepare_inputs(identity)
    if args.command == "lock":
        locked = publish_locked_split(args.out, roster, inventory, identity=identity)
        print(json.dumps({"manifest_sha256": locked.manifest_sha256, **locked.manifest["summary"]}, sort_keys=True))
        return

    assignment = allocate_splits(roster.accounts, inventory.exposed_accounts)
    summary = {
        "dataset_fingerprint": roster.dataset_fingerprint,
        "exposure_accounts": len(inventory.exposed_accounts),
        "reason_account_counts": {reason: len(ids) for reason, ids in inventory.accounts_by_reason.items()},
        "unresolved": list(inventory.unresolved),
        "feasibility_counts_only": split_summary(roster.accounts, assignment),
    }
    payload = exposure_payload(inventory)
    write_restricted_json(args.out, payload | {"summary": summary})
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
