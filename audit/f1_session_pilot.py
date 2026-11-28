"""Publish the session F1 matrices on the pinned, existing Training roster."""

import argparse
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import resource
from time import monotonic, process_time

from audit.common_session_pilot import EDA_PATH, FX_PATH, FX_SHA256, ROOT, VALIDATION_PATH, _load_training_view
from audit.f0_session_pilot import (
    COMMON_ROOT, EXPECTED_EVENTS, EXPECTED_FINANCIAL_ONLY, EXPECTED_ROUNDS, EXPECTED_ROWS, EXPECTED_TRANSITIONS,
    ROSTER_SHA256, _by_account, _read_inputs,
)
from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features.f1_financial import FINANCIAL_COVERAGE, FINANCIAL_FEATURES, summarize_financial
from gambling_research.features.f1_inputs import FUNDINGS, SECOND_NS, prepare_f1_inputs
from gambling_research.features.f1_legacy_mapping import legacy_mapping
from gambling_research.features.f1_readiness import analyze_f1
from gambling_research.features.f1_state_core import PLAY_COVERAGE, PLAY_FEATURES, summarize_play
from gambling_research.features.f1_transition import TRANSITION_COVERAGE, extract_transitions, transition_features
from gambling_research.features.family_publication import encode_table, publish_family, read_family
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.publication import feature_bundle_directory, file_sha256


VERSION = "session-behavior-v1"
F0_SHA256 = "a1f942f9327cabbab69e399023f50110ceee3cb9aff192f0de283844ba8a0e64"
BEHAVIOR_PATH = ROOT / "config/behavioral.toml"
STATE_FEATURES = PLAY_FEATURES | FINANCIAL_FEATURES
STATE_COVERAGE = PLAY_COVERAGE | FINANCIAL_COVERAGE | {
    "financial_only": {"type": "bool", "unit": "flag", "nullable": False,
                       "definition": "Common activity session with financial activity and no eligible round."},
}
TRANSITION_FEATURES = transition_features(STATE_FEATURES)
TABLE_SPECS = {
    "states": ("session_id", STATE_FEATURES), "transitions": ("transition_id", TRANSITION_FEATURES),
    "state_coverage": ("session_id", STATE_COVERAGE), "transition_coverage": ("transition_id", TRANSITION_COVERAGE),
}


def _verify_f0_checkpoint():
    directory = feature_bundle_directory(COMMON_ROOT / "f0-pilot-v1-verified")
    manifest = (directory / "provenance.json").read_bytes()
    if sha256(manifest).hexdigest() != F0_SHA256:
        raise ValueError("F1 requires the accepted F0 checkpoint")
    for name, expected in json.loads(manifest)["artifacts_sha256"].items():
        if file_sha256(directory / name) != expected:
            raise ValueError("Accepted F0 artifact fingerprint differs")


def _mapping():
    directory = feature_bundle_directory(ROOT / "data/processed/features")
    contents = (directory / "feature_dictionary.json").read_bytes()
    fingerprint = sha256(contents).hexdigest()
    manifest = json.loads((directory / "provenance.json").read_text())
    if fingerprint != manifest["artifacts_sha256"]["feature_dictionary.json"]:
        raise ValueError("Frozen legacy dictionary hash differs")
    return legacy_mapping(json.loads(contents), fingerprint, STATE_FEATURES, STATE_COVERAGE, TRANSITION_FEATURES)


def calculate_account(view, tables, *, fx, config, gaming_gap_ns, observe_within=None, observe_cross=None):
    sessions, context = prepare_f1_inputs(view, tables["sessions"], tables["gaming_blocks"], tables["context"],
                                          tables["session_links"], gaming_gap_ns=gaming_gap_ns)
    states, coverage, terminals = [], [], {}
    for session, common in zip(sessions, tables["sessions"], strict=True):
        play = summarize_play(session, fx=fx, currency=view.currency, horizon=config.response_horizon_rounds,
                              win_multiple=config.large_win_gross_stake_multiple)
        financial, diagnostics = summarize_financial(session, play.financial_evidence, fx=fx, currency=view.currency,
                                                     observe_relation=observe_within)
        ids = {"player_id": session.player_id, "session_id": session.session_id}
        states.append(ids | play.features | financial)
        coverage.append(ids | play.coverage | diagnostics | {"financial_only": common["financial_only"]})
        terminals[session.session_id] = play.terminal
        for funding in FUNDINGS:
            if play.coverage[f"{funding}_eligible_rounds"] != common[f"{funding.lower()}_round_count"]:
                raise ValueError("F1 funding-specific gaming scope differs from the common session")
    transitions, transition_coverage = extract_transitions(sessions, states, terminals, tables["session_links"], context,
                                                           fx=fx, currency=view.currency, state_fields=STATE_FEATURES,
                                                           observe_relation=observe_cross)
    return {"states": states, "state_coverage": coverage, "transitions": transitions,
            "transition_coverage": transition_coverage}


def _extract(identity, locked, common, accounts, fx, config):
    by_account = {name: _by_account(common.tables[name])
                  for name in ("sessions", "gaming_blocks", "context", "session_links")}
    validation, eda = ValidationConfig.load(VALIDATION_PATH), EDAConfig.load(EDA_PATH)
    gaming_gap_ns = int(Decimal(str(common.manifest["topology"]["gaming_gap_minutes"])) * 60 * SECOND_NS)
    rows = {name: [] for name in TABLE_SPECS}
    samples = []
    event_count = round_count = 0
    for account in accounts:
        view, _, _ = _load_training_view(locked, account, identity, validation, eda)
        event_count += len(view.events)
        round_count += len(view.rounds)
        calculated = calculate_account(
            view, {name: grouped[account] for name, grouped in by_account.items()}, fx=fx, config=config,
            gaming_gap_ns=gaming_gap_ns,
            observe_within=lambda *values: samples.append(("within", account, *values)),
            observe_cross=lambda *values: samples.append(("cross", account, *values)),
        )
        for name in rows:
            rows[name].extend(calculated[name])
    if (event_count, round_count, len(rows["states"]), len(rows["transitions"]),
            sum(row["financial_only"] for row in rows["state_coverage"])) != (
                EXPECTED_EVENTS, EXPECTED_ROUNDS, EXPECTED_ROWS["sessions"], EXPECTED_TRANSITIONS, EXPECTED_FINANCIAL_ONLY
            ):
        raise ValueError("F1 source and observation counts differ from the accepted pilot")
    return rows, samples


def run_f1(directory):
    started, cpu = monotonic(), process_time()
    if directory.exists() or directory.is_symlink():
        raise ValueError("Choose a new F1 destination")
    _verify_f0_checkpoint()
    identity, locked, common, accounts = _read_inputs()
    fx, config = FixedFXSnapshot.load(FX_PATH), BehavioralConfig.load(BEHAVIOR_PATH)
    if fx.fingerprint != FX_SHA256 or config.loss_to_deposit_mode != "next_deposit":
        raise ValueError("F1 requires the accepted FX and next-deposit semantics")
    mapping = _mapping()
    rows, samples = _extract(identity, locked, common, accounts, fx, config)
    tables = {name: encode_table(*TABLE_SPECS[name], values) for name, values in rows.items()}
    del rows
    analysis = analyze_f1(tables, STATE_FEATURES, TRANSITION_FEATURES, samples)
    module_dir = ROOT / "src/gambling_research/features"
    sources = [Path(__file__).resolve(), ROOT / "audit/common_session_pilot.py", ROOT / "audit/f0_session_pilot.py",
               VALIDATION_PATH, EDA_PATH, FX_PATH, BEHAVIOR_PATH, *sorted(module_dir.glob("f1_*.py")),
               module_dir / "family_publication.py", module_dir / "f0_readiness.py", module_dir / "monetary_export.py"]
    publish_family(directory, common, TABLE_SPECS, tables, metadata={
        "family": "F1", "family_version": VERSION,
        "configuration": {"behavior": config.to_dict(), "fx_version": fx.version, "fx_sha256": fx.fingerprint},
        "source_fingerprints": {path.relative_to(ROOT).as_posix(): file_sha256(path) for path in sources}
        | {"legacy_feature_dictionary": mapping["legacy_dictionary_sha256"], "training_roster": ROSTER_SHA256,
           "accepted_f0_checkpoint": F0_SHA256},
    }, documents={"legacy_mapping.json": mapping, "analysis.json": analysis})
    bundle = read_family(directory, common, TABLE_SPECS)
    if any(not table.equals(bundle.tables[name], check_metadata=True) for name, table in tables.items()):
        raise ValueError("F1 read-back differs from staged tables")
    stats = {
        "family": "F1", "version": VERSION, "account_count": len(accounts), "scope": "training_only_pilot",
        "source_events": EXPECTED_EVENTS, "eligible_rounds": EXPECTED_ROUNDS,
        "state_features": len(STATE_FEATURES), "transition_features": len(TRANSITION_FEATURES),
        "rows": {name: table.num_rows for name, table in tables.items()},
        "family_manifest_sha256": file_sha256(bundle.directory / "provenance.json"),
        "artifact_bytes": {path.name: path.stat().st_size for path in bundle.directory.iterdir()},
        "resources": {"wall_seconds": monotonic() - started, "cpu_seconds": process_time() - cpu,
                      "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},
    }
    (directory / "run_statistics.json").write_text(json.dumps(stats, sort_keys=True, indent=2) + "\n")
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out, processed = args.out.resolve(), (ROOT / "data/processed").resolve()
    if out == processed or not out.is_relative_to(processed):
        parser.error("Use an ignored processed-data destination")
    print(json.dumps(run_f1(out), sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
