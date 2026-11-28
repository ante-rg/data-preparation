"""Independently reconstruct scoped marker amendments from frozen pilot evidence."""

import argparse
from collections import Counter
from fractions import Fraction
from math import isfinite
from pathlib import Path

import pyarrow as pa

from audit import behavioral_marker_phase_a_oracle as source
from audit import behavioral_marker_phase_b_oracle as prior

ROOT = source.ROOT
BASE = source.BASE
PARENT = BASE / "behavioral-markers-phase-b-v1"
PARENT_MANIFEST = "deaf67abe76aa798f6c24abdfa956a1e33561e16ac85f253cdf38e18a2da13b4"
PARENT_SELECTION = "de5587b44de8157dd221737184c23eba7722ba8b176ed24f0ec833bc0270c1c2"
PARENT_RECEIPT = "bf36742ef6d3e2af3d299e95168d61243342d97ef4b59492842ff2d9b184bbbb"
PARENT_LOG = "045a5d3a6796d46186ba898cd4be4853b95cbcd3f385a7bba7bdcfddd9722c33"
DEMOTED = "F1.state.LONG_LOSS_STREAK.MIXED"
FUNDINGS = ("REAL", "BONUS", "MIXED")
F4 = ("F4-A1", "F4-A2", "F4-B2")
require = source.require


def authenticate():
    receipt = source.document(ROOT / "reports/session_foundation/behavioral_marker_phase_b_independent_verification.json",
                              PARENT_RECEIPT)
    log = ROOT / "reports/session_foundation/behavioral_marker_phase_b_regression.txt"
    require(prior.digest(log) == PARENT_LOG and "522 passed" in log.read_text(), "Accepted Phase B regression")
    directory = PARENT / "bundle"
    manifest = source.document(directory / "manifest.json", PARENT_MANIFEST)
    require((directory / "manifest.sha256").read_text().strip() == PARENT_MANIFEST, "Accepted Phase B manifest receipt")
    require(receipt["status"] == "verified" and receipt["phase_b_manifest_sha256"] == PARENT_MANIFEST
            and receipt["selection_sha256"] == PARENT_SELECTION, "Independent receipt binds the accepted generation")
    require(prior.digest(PARENT / "selection_manifest.json") == PARENT_SELECTION
            and prior.digest(directory / "selection_manifest.json") == PARENT_SELECTION, "Accepted Phase B selection")
    for filename, digest in manifest["artifacts_sha256"].items():
        require(prior.digest(directory / filename) == digest, f"Phase B artifact changed: {filename}")
    dictionary = source.document(directory / "marker_dictionary.json")
    markers = dictionary["markers"]
    require((sum(m["disposition"] == "PRIMARY_PILOT" for m in markers.values()), len(markers),
             sum(m["storage"]["kind"] == "physical" for m in markers.values()), len(dictionary["grids"]),
             manifest["protected_paths_verified"]) == (250, 286, 172, 53, 940), "Accepted Phase B inventory")
    phase_a_manifest, generations = prior.starting_evidence()
    require(phase_a_manifest["input_provenance"] == manifest["input_provenance"], "Accepted common bindings differ")
    groups, sessions, links, history, _, protected = prior.independent_inputs(phase_a_manifest)
    return manifest, groups, sessions, links, history, protected, generations


def shared_case(origin, dest, shared_games, shared_o, shared_d, positive, relative):
    if min(origin, dest) == 0:
        return None, "no_funding_play_at_both_endpoints"
    if not shared_games:
        return None, "no_shared_games"
    if 2 * shared_o < origin or 2 * shared_d < dest:
        return None, "insufficient_shared_round_coverage"
    if not positive:
        return None, "nonpositive_or_unavailable_weighted_origin"
    if relative is None or not isfinite(relative):
        return None, "missing_required_inputs"
    return relative, None


def switching_case(eligible, modeled, edges, scoreable, switches):
    if eligible == 0:
        return None, "no_eligible_rounds"
    if not scoreable or modeled < 50 or 2 * modeled < eligible or edges < 4:
        return None, "insufficient_model_coverage"
    require(switches is not None and 0 <= switches <= edges < modeled, "Inconsistent within-fragment edge count")
    return Fraction(switches, edges), None


def score(number, threshold):
    if number is None:
        return None
    return int(number <= threshold if threshold < 0 else number >= threshold)


def fixtures():
    require(shared_case(8, 8, 1, 4, 4, True, 0.25)[0] == 0.25, "50% at both endpoints is inclusive")
    require(shared_case(8, 8, 1, 8, 3, True, 0.25)[0] is None, "A favorable origin cannot fill a deficient destination")
    require(shared_case(8, 8, 1, 3, 8, True, 0.25)[0] is None, "A favorable destination cannot fill a deficient origin")
    require(shared_case(8, 8, 1, 4, 4, False, 0.25)[0] is None, "Weighted origin must be positive")
    require(shared_case(8, 8, 0, 0, 0, True, 0.25)[0] is None, "Shared identity is required")
    require((score(0.25, 0.25), score(-0.25, -0.25), score(0, 0.25)) == (1, 1, 0), "Signed F1 boundaries")
    require(switching_case(100, 50, 4, True, 1)[0] == Fraction(1, 4), "F4 support floors are inclusive")
    require(switching_case(101, 50, 4, True, 1)[0] is None, "Modeled coverage is independent of modeled minimum")
    require(switching_case(49, 49, 4, True, 1)[0] is None, "Modeled minimum is independent of half coverage")
    require(switching_case(100, 50, 3, True, 1)[0] is None, "F4 does not invent missing edges")
    require(score(0.10, 0.10) == score(-0.10, -0.10) == 1, "Signed F4 boundaries")
    return 11


def derive(manifest, sessions, links):
    changed = {}
    link_keys = [(row["player_id"], row["transition_id"]) for row in links]
    session_keys = [(row["player_id"], row["session_id"]) for row in sessions]
    for funding in FUNDINGS:
        prefix = f"{funding}_game_link_"
        source_columns = ("origin_rounds", "destination_rounds", "shared_games", "origin_shared_rounds",
                          "destination_shared_rounds", "controlled_positive_origin_mean")
        evidence = [source.vector("F1-GAME", "transition_coverage", prefix + key) for key in source_columns]
        relative = source.vector("F1-GAME", "transitions", prefix + "controlled_relative_change")
        inputs = list(zip(*evidence, relative, strict=True))
        labels = [shared_case(*row) for row in inputs]
        for direction, threshold in (("INCREASE", 0.25), ("DECREASE", -0.25)):
            ident = f"F1-GAME.transition.GAME_CONTROLLED_STAKE_{direction}.{funding}.share50"
            changed[ident] = {"keys": link_keys, "labels": [score(v, threshold) for v, _ in labels],
                              "reasons": [reason for _, reason in labels], "inputs": inputs,
                              "threshold": threshold, "operator": "<=" if threshold < 0 else ">="}
    edge_ties = Counter()
    for variant in F4:
        state_pins = source.vector(variant, "state_coverage", "frozen_model_sha256")
        link_pins = source.vector(variant, "transition_coverage", "frozen_model_sha256")
        pin = manifest["input_provenance"]["f4_model_sha256"][variant]
        require(set(state_pins) == set(link_pins) == {pin}, "F4 must use one exact frozen model for both endpoints")
        columns = [source.vector(variant, "state_coverage", key)
                   for key in ("eligible_rounds", "modeled_rounds", "within_fragment_edges", "scoreable")]
        switches = source.vector(variant, "states", "f4__switch_count")
        state_rate = source.vector(variant, "states", "f4__switch_rate")
        link_delta = source.vector(variant, "transitions", "f4__switch_rate_change")
        state_inputs = list(zip(*columns, switches, strict=True))
        computed = [switching_case(*row) for row in state_inputs]
        computed_by_key = dict(zip(session_keys, computed, strict=True))
        input_by_key = dict(zip(session_keys, state_inputs, strict=True))
        rates, rate_reasons = zip(*computed, strict=True)
        for published, reconstructed in zip(state_rate, rates, strict=True):
            if reconstructed is not None:
                require(published == float(reconstructed), "Published F4 rate differs from count / compatible edges")
        suffix = "published_cross_funding_aggregate.min50rounds.halfcoverage"
        ident = f"{variant}.state.HIGH_STATE_SWITCHING.{suffix}"
        changed[ident] = {"keys": session_keys, "labels": [score(float(v), 0.10) if v is not None else None for v in rates],
                          "reasons": list(rate_reasons), "inputs": state_inputs, "threshold": 0.10, "operator": ">=",
                          "frozen_model_sha256": pin}
        endpoint_inputs, deltas, exact_deltas, reasons = [], [], [], []
        for row, published_delta in zip(links, link_delta, strict=True):
            origin = row["player_id"], row["from_session_id"]
            dest = row["player_id"], row["to_session_id"]
            endpoint_inputs.append((input_by_key[origin], input_by_key[dest]))
            left, left_reason = computed_by_key[origin]
            right, right_reason = computed_by_key[dest]
            expected = None if left is None or right is None else float(right) - float(left)
            if expected is not None:
                require(published_delta == expected, "Published F4 difference changes frozen endpoint rates")
            deltas.append(expected)
            exact_deltas.append(None if left is None or right is None else right - left)
            reasons.append(left_reason or right_reason)
        for direction, threshold in (("INCREASE", 0.10), ("DECREASE", -0.10)):
            ident = f"{variant}.transition.STATE_SWITCHING_{direction}.{suffix}"
            labels = [score(v, threshold) for v in deltas]
            rational_score = [score(v, Fraction(1 if threshold > 0 else -1, 10)) for v in exact_deltas]
            edge_ties[ident] = sum(a != b for a, b in zip(labels, rational_score, strict=True))
            changed[ident] = {"keys": link_keys, "labels": labels, "reasons": reasons, "inputs": endpoint_inputs,
                              "threshold": threshold, "operator": "<=" if threshold < 0 else ">=",
                              "frozen_model_sha256": pin}
    return changed, dict(edge_ties)


def aggregate(row, group):
    labels = [score for key, score in zip(row["keys"], row["labels"], strict=True) if key[0] in group]
    return {"positive": labels.count(1), "negative": labels.count(0), "unresolved": labels.count(None),
            "evaluable": len(labels) - labels.count(None)}


def verify_deferrals():
    readiness = source.document(PARENT / "bundle/comparative_readiness.json")
    return readiness["coverage"][DEMOTED], {
        key: row for key, row in readiness["sensitivity"].items()
        if "GAME_CONTROLLED_STAKE_" in key and not key.endswith(".share50/0")
    }


def expected_diagnostics(ident, evidence, label):
    """Reconstruct row-level opportunity and support diagnostics, allowing overlapping F1 reasons."""
    if ident.startswith("F1-GAME."):
        origin, dest, shared, shared_o, shared_d, positive, relative = evidence
        if not origin and not dest:
            composition = "both endpoints without eligible play"
        elif not origin:
            composition = "origin without eligible play"
        elif not dest:
            composition = "destination without eligible play"
        else:
            composition = "both observed, shared game sets" if shared else "both observed, disjoint game sets"
        reasons = set()
        if label is None:
            if not origin or not dest:
                reasons.add("No structural opportunity")
            elif not shared:
                reasons.add("No shared games")
            else:
                if not positive:
                    reasons.add("Unavailable denominator")
                if 2 * shared_o < origin or 2 * shared_d < dest:
                    reasons.add("Insufficient observations")
                if not reasons and (relative is None or not isfinite(relative)):
                    reasons.add("unclassified_unavailable")
        fields = {"endpoint composition category": composition, "shared games": str(shared)}
        if origin:
            fields["origin shared-game round share"] = str(shared_o / origin)
        if dest:
            fields["destination shared-game round share"] = str(shared_d / dest)
        return reasons, fields
    is_state = ".state." in ident
    sides = {"": evidence} if is_state else dict(zip(("origin_", "destination_"), evidence, strict=True))
    reasons = set()
    if label is None:
        reasons.add("no_structural_opportunity" if any(not side[0] for side in sides.values())
                    else "insufficient_model_coverage")
    fields = {}
    for prefix, (n, modeled, edges, _, _) in sides.items():
        if is_state:
            fields["eligible_rounds"] = str(n)
        fields[f"{prefix}modeled_rounds"] = str(modeled)
        fields[f"{prefix}within_fragment_edges"] = str(edges)
        if n:
            fields[f"{prefix}modeled_round_fraction"] = str(modeled / n)
    return reasons, fields


def verify_delta_metadata(bundle, manifest, new_defs, changed, groups):
    parent = source.document(PARENT / "bundle/comparative_readiness.json")
    amendment = source.document(bundle / "registry_amendment.json")
    expected_policy = ROOT / "docs/behavioral_marker_policy_amendment.json"
    require(amendment == source.document(expected_policy), "Packaged policy differs from checked-in approval record")
    require(amendment["accepted_phase_b"] == {
        "manifest_sha256": PARENT_MANIFEST, "selection_sha256": PARENT_SELECTION,
        "independent_receipt_sha256": PARENT_RECEIPT,
    } and not amendment["population_calibration_changed"], "Approval must retain the exact Phase B parent")
    require(amendment["demotions"][DEMOTED]["threshold"] == 1
            and amendment["demotions"][DEMOTED]["funding_scope"] == "MIXED"
            and amendment["demotions"][DEMOTED]["disposition"] == "deferred_until_full_training_evidence"
            and not amendment["demotions"][DEMOTED]["pool_other_funding"],
            "MIXED demotion must preserve the independent future funding scope")
    readiness = source.document(bundle / "comparative_readiness_delta.json")
    keep = {key: summary for key, summary in parent["sensitivity"].items()
            if "GAME_CONTROLLED_STAKE_" in key and not key.endswith(".share50/0")}
    require(readiness["retained_f1_sensitivity"] == keep and len(keep) == 12,
            "Structural minimum and 80 percent sensitivity evidence changed")
    require(readiness["demoted"][DEMOTED]["readiness"] == parent["coverage"][DEMOTED],
            "MIXED descriptive evidence changed")
    registry = source.document(bundle / "threshold_registry_delta.json")
    require(registry["demoted_rule_ids"] == [source.document(PARENT / "bundle/marker_dictionary.json")
                                            ["markers"][DEMOTED]["rule_id"]], "Wrong inactive threshold rule")
    for ident, expected in changed.items():
        definition = new_defs[ident]
        rule = registry["rules"][definition["rule_id"]]
        old_sensitivity = parent["sensitivity"][ident + "/0"]
        for record in (definition, rule):
            require((record["operator"], record["threshold"], record["phase_b_sensitivity_id"],
                     record["full_training_recalibration_required"]) ==
                    (expected["operator"], expected["threshold"], ident + "/0", False),
                    f"Promoted policy rule metadata differ: {ident}")
        require(rule["phase_b_sensitivity_rule_id"] == old_sensitivity["rule"]["candidate_id"]
                and rule["partition_sha256"] == manifest["input_provenance"]["partition_sha256"],
                f"Promoted rule lineage differs: {ident}")
        kind = ("F1-GAME" if ident.startswith("F1-GAME.") else ident.split(".", 1)[0])
        require(rule["source_publication_sha256"] == definition["source_publication_sha256"] ==
                manifest["input_provenance"]["family_manifests"][kind], f"Numerical source differs: {ident}")
        if kind == "F1-GAME":
            require(rule["support"] == {"minimum_shared_round_share_each_endpoint": 0.5,
                                       "minimum_shared_games": 1, "positive_weighted_origin_required": True,
                                       "weighting": "fixed_origin_weights_within_shared_games"},
                    f"F1 support policy differs: {ident}")
        else:
            require(rule["support"] == {
                "minimum_modeled_rounds_each_endpoint": 50, "minimum_modeled_eligible_fraction_each_endpoint": 0.5,
                "minimum_modeled_edges_each_endpoint": 4, "within_fragment_edges_only": True,
            } and rule["frozen_model_sha256"] == expected["frozen_model_sha256"], f"F4 support policy differs: {ident}")
        published = readiness["promoted"][ident]["counts"]
        require(published == old_sensitivity["counts"], f"Published sensitivity aggregate drifted: {ident}")
        for group, accounts in groups.items():
            for metric, value in aggregate(expected, accounts).items():
                require(published[group][metric] == value, f"Independent aggregate differs: {ident}/{group}/{metric}")
    return len(registry["rules"])


def verify_release(root, manifest, groups, sessions, links, history, changed):
    from tempfile import TemporaryDirectory
    from shutil import copytree

    from audit.behavioral_marker_review_amendment import open_amended_markers
    from gambling_research.features.marker_publication import open_markers

    bundle = root / "bundle"
    pin = prior.digest(bundle / "manifest.json")
    original = open_markers(PARENT, expected_manifest_sha256=PARENT_MANIFEST)
    amended = open_amended_markers(root, expected_manifest_sha256=pin)
    old_defs, new_defs = original.dictionary["markers"], amended.dictionary["markers"]
    old_grids, new_grids = original.dictionary["grids"], amended.dictionary["grids"]
    require(amended.manifest["input_provenance"] == manifest["input_provenance"], "Amendment altered pilot provenance")
    current = (set(old_defs) - {DEMOTED}) | changed.keys()
    require(set(new_defs) == current, "Active catalog does not match the approved scope")
    require(set(new_grids) == set(old_grids), "Approved amendment cannot introduce or drop observation grids")
    require(DEMOTED not in new_defs and DEMOTED in old_defs, "Scoped MIXED deferral changed parent evidence")

    for ident in old_defs.keys() - {DEMOTED}:
        require(new_defs[ident] == old_defs[ident], f"Unexpected changed inherited rule or reference: {ident}")
    primary = Counter((r["family"], r["representation"], r["observation_scope"])
                      for r in new_defs.values() if r["disposition"] == "PRIMARY_PILOT")
    by_family = {family: sum(n for key, n in primary.items() if key[0] == family)
                 for family in ("F0", "F1", "F2", "F3", "F4")}
    require(by_family == {"F0": 28, "F1": 89, "F2": 48, "F3": 72, "F4": 27}, "Unexpected primary marker counts")
    storage = Counter(r["storage"]["kind"] for r in new_defs.values())
    require(storage == {"physical": 186, "f3_reference": 72, "f3_pilot_alias": 36, "occupancy_alias": 6},
            "Unexpected active physical and reference storage roles")

    rule_count = verify_delta_metadata(bundle, manifest, new_defs, changed, groups)
    expected_keys = prior.grids_by_scope(sessions, links, history)
    unchanged_cells = changed_cells = coverage_cells = evidence_cells = 0
    alias_checks = Counter()
    for grid, layout in new_grids.items():
        representation, scope, keys = (layout[k] for k in ("representation", "scope", "keys"))
        before = original.read(representation, scope)
        before_coverage = original.read(representation, scope, coverage=True)
        actual = amended.read(representation, scope)
        coverage = amended.read(representation, scope, coverage=True)
        names = layout["markers"]
        require(set(actual.column_names) == {*keys, *names} and set(coverage.column_names) == {*keys, *names},
                f"Marker and coverage inventories differ for {grid}")
        verified = expected_keys[scope]
        for table in (actual, coverage):
            actual_keys = list(zip(*(table[key].to_pylist() for key in keys), strict=True))
            require(actual_keys == verified, f"Amendment changed common key order in {grid}")
        for ident in names:
            definition = new_defs[ident]
            if ident in changed:
                row = changed[ident]
                labels = row["labels"]
                require(row["keys"] == verified and actual[ident].to_pylist() == labels,
                        f"Amended markers differ from independently constructed values: {ident}")
                require(actual.schema.field(ident).type == pa.int8() and actual.schema.field(ident).nullable,
                        f"Amendment requires nullable Arrow int8: {ident}")
                prior.verify_coverage(coverage.select([*keys, ident]), keys, {ident: dict(zip(verified, labels, strict=True))})
                if "frozen_model_sha256" in row:
                    require(definition["frozen_model_sha256"] == row["frozen_model_sha256"],
                            f"Amendment retargeted frozen model: {ident}")
                for label, status, evidence in zip(labels, coverage[ident].to_pylist(), row["inputs"], strict=True):
                    reasons, expected_fields = expected_diagnostics(ident, evidence, label)
                    require(set(status["null_reasons"]) == reasons, f"Amendment unresolved reason differs: {ident}")
                    fields = dict(status["evidence"])
                    require(all(fields.get(field) == value for field, value in expected_fields.items()),
                            f"Amendment denominator evidence differs: {ident}")
                    evidence_cells += len(expected_fields)
                changed_cells += len(verified)
            else:
                require(actual[ident].equals(before[ident]) and coverage[ident].equals(before_coverage[ident]),
                        f"Inherited values or coverage changed: {ident}")
                unchanged_cells += len(verified)
            binding = definition["storage"]
            if binding["kind"] in {"f3_pilot_alias", "occupancy_alias"}:
                target = binding["target_marker_id"]
                target_definition = new_defs[target]
                counterpart = amended.read(target_definition["representation"], target_definition["observation_scope"])
                require(actual[ident].equals(counterpart[target]), f"Amendment alias values differ: {ident}")
                alias_checks[binding["kind"]] += 1
            coverage_cells += len(verified)

    expected = (555259, 27933, 583192, 36, 6)
    obtained = (unchanged_cells, changed_cells, coverage_cells, alias_checks["f3_pilot_alias"],
                alias_checks["occupancy_alias"])
    require(obtained == expected, "Unexpected coverage, marker or alias audit counts")
    require(prior.digest(bundle / "manifest.json") == pin, "Generation changed during independent read-back")

    with TemporaryDirectory() as directory:
        staged = Path(directory) / "amendment"
        copytree(bundle, staged / "bundle")
        changed_file = min((staged / "bundle").rglob("*.parquet"))
        with changed_file.open("ab") as output:
            output.write(b"independent integrity test")
        try:
            open_amended_markers(staged, expected_manifest_sha256=pin)
        except ValueError:
            pass
        else:
            raise RuntimeError("Corrupted amendment passed its public reader")
    return {
        "amended_manifest_sha256": pin, "primary_markers": sum(primary.values()),
        "primary_by_family": by_family, "logical_markers": len(new_defs),
        "observation_grids": len(new_grids), "active_storage": dict(storage),
        "reconstructed_marker_cells": changed_cells, "unchanged_parent_marker_cells": unchanged_cells,
        "checked_coverage_cells": coverage_cells, "independent_denominator_diagnostics": evidence_cells,
        "amended_registry_rules": rule_count, "aliases_reconciled": dict(alias_checks),
        "corruption_rejections": 1,
    }


def main():
    from json import dumps

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--amendment", type=Path)
    args = parser.parse_args()
    manifest, groups, sessions, links, history, protected, generations = authenticate()
    changed, edge_ties = derive(manifest, sessions, links)
    deferred, kept = verify_deferrals()
    report = {
        "phase_b_manifest_sha256": PARENT_MANIFEST, "phase_b_selection_sha256": PARENT_SELECTION,
        "phase_b_independent_receipt_sha256": PARENT_RECEIPT, "status": "independent_expected_values",
        "preservation": protected, "prior_phase_a": generations, "synthetic_boundary_cases": fixtures(),
        "changed_marker_cells_expected": sum(len(row["labels"]) for row in changed.values()),
        "counts": {ident: {name: aggregate(row, group) for name, group in groups.items()}
                   for ident, row in changed.items()},
        "rational_and_float_threshold_disagreements": edge_ties,
        "demotion_prior_evidence_recovered": bool(deferred),
        "structural_and_80_percent_sensitivity_rows_recovered": len(kept),
    }
    if args.amendment:
        report |= verify_release(args.amendment, manifest, groups, sessions, links, history, changed)
        report['status'] = 'verified'
    report['oracle_sha256'] = prior.digest(Path(__file__))
    serialized = dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(serialized)
    print(serialized, end="")


if __name__ == "__main__":
    main()
