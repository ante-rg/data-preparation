"""Publish session F0 for the accepted 240-account Training pilot."""

import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import resource
from time import monotonic, process_time

from audit.common_session_pilot import EDA_PATH, FX_PATH, FX_SHA256, ROOT, VALIDATION_PATH, _load_training_view
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.common_data import ResearchIdentity
from gambling_research.features.common_parquet import read_common
from gambling_research.features.common_split import read_identity_key, read_locked_split
from gambling_research.features.f0_legacy_mapping import legacy_mapping
from gambling_research.features.f0_readiness import analyze_f0
from gambling_research.features.f0_state import STATE_COVERAGE_FIELDS, STATE_FEATURES, extract_account
from gambling_research.features.f0_transition import (
    TRANSITION_COVERAGE_FIELDS, TRANSITION_FEATURES, extract_transitions,
)
from gambling_research.features.family_publication import encode_table, publish_family, read_family
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.publication import feature_bundle_directory, file_sha256


COMMON_ROOT = ROOT / "data/processed/session_common"
COMMON_SHA256 = "3be7c4088b64cdd0121662113b99e6789756a687bc8ac7d9c6a52cfbd0108cec"
SPLIT_SHA256 = "d97d005609a6cdf2617f9fab9da5dec4062a19d4d54a7f19f59c57d9a2aa72c6"
ROSTER_SHA256 = "8f7ad96a0ba742050cc575afa6e7444d087cb2206857f1c9c9afdbcaaae0b46d"
FAMILY_VERSION = "session-aggregates-v1"
EXPECTED_ROWS = {"players": 240, "sessions": 2083, "gaming_blocks": 3231, "session_links": 1843}
EXPECTED_EVENTS = 697_402
EXPECTED_ROUNDS = 693_343
EXPECTED_FINANCIAL_ONLY = 19
EXPECTED_TRANSITIONS = 1807
TABLE_SPECS = {
    "states": ("session_id", STATE_FEATURES),
    "transitions": ("transition_id", TRANSITION_FEATURES),
    "state_coverage": ("session_id", STATE_COVERAGE_FIELDS),
    "transition_coverage": ("transition_id", TRANSITION_COVERAGE_FIELDS),
}


def _validate_training_membership(common, locked, player_ids):
    if common.manifest["scope"]["kind"] != "training_only_pilot":
        raise ValueError("F0 pilot requires the common Training-only scope")
    observed = common.tables["players"]["player_id"].to_pylist()
    if observed != player_ids or len(set(player_ids)) != len(player_ids):
        raise ValueError("The common account order differs from the accepted pilot roster")
    membership = common.tables["splits"].to_pylist()
    if [row["player_id"] for row in membership] != player_ids or any(
        row["split"] != "train" or locked.rows.get(row["player_id"]) != row for row in membership
    ):
        raise ValueError("Every accepted F0 pilot account must be in locked Training")


def _read_inputs():
    identity = ResearchIdentity(read_identity_key(COMMON_ROOT / "identity.key"))
    locked = read_locked_split(COMMON_ROOT / "split-v1", identity=identity, expected_manifest_sha256=SPLIT_SHA256)
    pilot = COMMON_ROOT / "pilot-v1"
    common = read_common(pilot / "common")
    if file_sha256(common.directory / "provenance.json") != COMMON_SHA256:
        raise ValueError("F0 pilot requires the accepted common generation")
    roster_bytes = (pilot / "pilot_roster.json").read_bytes()
    if sha256(roster_bytes).hexdigest() != ROSTER_SHA256:
        raise ValueError("F0 pilot requires the accepted roster")
    roster = json.loads(roster_bytes)
    if (roster["split_manifest_sha256"] != locked.manifest_sha256
            or common.manifest["split_manifest"]["sha256"] != locked.manifest_sha256):
        raise ValueError("The roster and common generation must reference the accepted split")
    player_ids = roster["selected_player_ids"]
    _validate_training_membership(common, locked, player_ids)
    if any(common.tables[name].num_rows != count for name, count in EXPECTED_ROWS.items()):
        raise ValueError("Common observation counts differ from the accepted pilot")
    return identity, locked, common, player_ids


def _by_account(table):
    accounts = defaultdict(list)
    for row in table.to_pylist():
        accounts[row["player_id"]].append(row)
    return accounts


def _extract_rows(identity, locked, common, player_ids, *, fx):
    grouped = {name: _by_account(common.tables[name])
               for name in ("sessions", "gaming_blocks", "context", "session_links")}
    validation = ValidationConfig.load(VALIDATION_PATH)
    eda = EDAConfig.load(EDA_PATH)
    rows = {name: [] for name in TABLE_SPECS}
    events = 0
    eligible_rounds = 0
    for key in player_ids:
        view, _, _ = _load_training_view(locked, key, identity, validation, eda)
        events += len(view.events)
        eligible_rounds += len(view.rounds)
        states, coverage = extract_account(view, grouped["sessions"][key], grouped["gaming_blocks"][key],
                                           grouped["context"][key], fx)
        transitions, link_coverage = extract_transitions(states, grouped["session_links"][key])
        rows["states"].extend(states)
        rows["state_coverage"].extend(coverage)
        rows["transitions"].extend(transitions)
        rows["transition_coverage"].extend(link_coverage)

    if (events, eligible_rounds) != (EXPECTED_EVENTS, EXPECTED_ROUNDS):
        raise ValueError("Source event and eligible round totals differ from the accepted pilot")
    if len(rows["states"]) != EXPECTED_ROWS["sessions"] or len(rows["transitions"]) != EXPECTED_TRANSITIONS:
        raise ValueError("F0 state and eligible transition counts differ from the accepted pilot")
    if sum(row["financial_only"] for row in rows["state_coverage"]) != EXPECTED_FINANCIAL_ONLY:
        raise ValueError("F0 financial-only sessions differ from the accepted pilot")
    for row, source in zip(rows["states"], common.tables["sessions"].to_pylist(), strict=True):
        if (row["player_id"], row["session_id"]) != (source["player_id"], source["session_id"]):
            raise ValueError("F0 calculation order differs from the common session order")
        for funding in ("REAL", "BONUS", "MIXED"):
            if row[f"{funding}_rounds"] != source[f"{funding.lower()}_round_count"]:
                raise ValueError("F0 funding counts differ from the common session eligibility")
    return rows


def _legacy_mapping():
    source = feature_bundle_directory(ROOT / "data/processed/features")
    legacy = (source / "feature_dictionary.json").read_bytes()
    digest = sha256(legacy).hexdigest()
    manifest = json.loads((source / "provenance.json").read_text(encoding="utf-8"))
    if digest != manifest["artifacts_sha256"]["feature_dictionary.json"]:
        raise ValueError("Legacy F0 dictionary failed preserved artifact verification")
    return legacy_mapping(json.loads(legacy), digest, STATE_FEATURES, STATE_COVERAGE_FIELDS)


def _provenance(mapping, fx):
    source_dir = ROOT / "src/gambling_research/features"
    files = [
        Path(__file__).resolve(), ROOT / "audit/common_session_pilot.py", VALIDATION_PATH, EDA_PATH, FX_PATH,
        *(source_dir / name for name in ("f0_state.py", "f0_transition.py", "family_publication.py",
                                         "f0_legacy_mapping.py", "f0_readiness.py", "monetary_export.py",
                                         "fixed_fx.py", "publication.py")),
    ]
    return {
        "family": "F0", "family_version": FAMILY_VERSION,
        "configuration": {"scope": "locked Training pilot", "fx_snapshot_version": fx.version,
                          "fx_snapshot_sha256": fx.fingerprint, "funding_categories": ["REAL", "BONUS", "MIXED"],
                          "state_features": 66, "absolute_changes": 66, "relative_changes": 51},
        "source_fingerprints": {path.relative_to(ROOT).as_posix(): file_sha256(path) for path in files}
        | {"legacy_feature_dictionary": mapping["legacy_dictionary_sha256"], "common_pilot_roster": ROSTER_SHA256},
    }


def run_f0(directory):
    started, cpu_started = monotonic(), process_time()
    if directory.exists() or directory.is_symlink():
        raise ValueError("Choose a new F0 pilot destination")
    identity, locked, common, player_ids = _read_inputs()
    fx = FixedFXSnapshot.load(FX_PATH)
    if fx.fingerprint != FX_SHA256:
        raise ValueError("F0 pilot requires the accepted FX snapshot bytes")
    if len(STATE_FEATURES) != 66 or len(TRANSITION_FEATURES) != 117:
        raise ValueError("Published widths must follow the authorized F0 contract")

    mapping = _legacy_mapping()
    rows = _extract_rows(identity, locked, common, player_ids, fx=fx)
    tables = {name: encode_table(key, fields, rows[name]) for name, (key, fields) in TABLE_SPECS.items()}
    del rows
    analysis = analyze_f0(tables, STATE_FEATURES, TRANSITION_FEATURES)
    publish_family(directory, common, TABLE_SPECS, tables, metadata=_provenance(mapping, fx),
                   documents={"legacy_mapping.json": mapping, "analysis.json": analysis})
    bundle = read_family(directory, common, TABLE_SPECS)
    if any(not table.equals(bundle.tables[name], check_metadata=True) for name, table in tables.items()):
        raise ValueError("Verified F0 read-back differs from the serialized matrices")
    result = {
        "family": "F0", "version": FAMILY_VERSION, "scope": "training_only_pilot",
        "account_count": len(player_ids), "source_events": EXPECTED_EVENTS, "eligible_rounds": EXPECTED_ROUNDS,
        "common_manifest_sha256": COMMON_SHA256, "locked_split_manifest_sha256": SPLIT_SHA256,
        "family_manifest_sha256": file_sha256(bundle.directory / "provenance.json"),
        "state_features": len(STATE_FEATURES), "transition_features": len(TRANSITION_FEATURES),
        "rows": {name: table.num_rows for name, table in bundle.tables.items()},
        "artifact_bytes": {path.name: path.stat().st_size for path in sorted(bundle.directory.iterdir())},
        "artifact_sha256": bundle.manifest["artifacts_sha256"],
        "resources": {"wall_seconds": monotonic() - started, "cpu_seconds": process_time() - cpu_started,
                      "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},
    }
    (directory / "run_statistics.json").write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New restricted directory under data/processed")
    args = parser.parse_args()
    output = args.out.resolve()
    root = (ROOT / "data/processed").resolve()
    if output == root or not output.is_relative_to(root):
        parser.error("The destination must be under the ignored processed-data directory")
    print(json.dumps(run_f0(output), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
