"""Publish the owner-approved marker amendments as an immutable Phase B overlay."""

import argparse
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow.parquet as pq

from audit import behavioral_marker_phase_b, marker_candidates_f01, marker_candidates_f234
from audit.marker_phase_a_inputs import BASE, ROOT, authenticate, verify_files
from gambling_research.features import marker_publication as publication
from gambling_research.features.publication import _writer_lock, file_sha256


VERSION = "behavioral-markers-phase-b-amended-v1"
BASE_MARKER = BASE / "behavioral-markers-phase-b-v1"
BASE_BINDING = {
    "manifest_sha256": "deaf67abe76aa798f6c24abdfa956a1e33561e16ac85f253cdf38e18a2da13b4",
    "selection_sha256": "de5587b44de8157dd221737184c23eba7722ba8b176ed24f0ec833bc0270c1c2",
    "independent_receipt_sha256": "bf36742ef6d3e2af3d299e95168d61243342d97ef4b59492842ff2d9b184bbbb",
}
RECEIPT = ROOT / "reports/session_foundation/behavioral_marker_phase_b_independent_verification.json"
POLICY = ROOT / "docs/behavioral_marker_policy_amendment.json"
REMOVED = "F1.state.LONG_LOSS_STREAK.MIXED"
ORIGINAL_COUNTS = {"primary_pilot_definitions": 250, "logical_markers": 286,
                   "observation_grids": 53, "physical": 172, "f3_reference": 72,
                   "f3_pilot_alias": 36, "occupancy_alias": 6}
AMENDED_COUNTS = ORIGINAL_COUNTS | {
    "primary_pilot_definitions": 264, "logical_markers": 300, "physical": 186,
}


def _inventory(markers, grids):
    return {
        "logical_markers": len(markers),
        "primary_pilot_definitions": sum(d["disposition"] == "PRIMARY_PILOT" for d in markers.values()),
        "observation_grids": len(grids),
    } | Counter(d["storage"]["kind"] for d in markers.values())


def _approved_promotions(policy):
    if (policy["version"] != VERSION or policy["scope"] != "locked_training_pilot"
            or policy["accepted_phase_b"] != BASE_BINDING or policy["population_calibration_changed"]
            or set(policy["demotions"]) != {REMOVED}):
        raise ValueError("Policy is outside the approved Phase B amendment")
    f1, f4 = (policy["promotions"][family] for family in ("F1", "F4"))
    expected_f1 = {
        "representation": "F1/session-behavior-game-aware-v1", "funding": ["REAL", "BONUS", "MIXED"],
        "observation_scope": "transition", "eligible_common_links_only": True,
        "weighting": "fixed_origin_weights_within_shared_games", "minimum_shared_games": 1,
        "minimum_shared_round_share_each_endpoint": 0.5, "positive_weighted_origin_required": True,
        "retained_sensitivity_shared_round_shares": [0.0, 0.8], "preserve_unrestricted_comparison": True,
        "rule_thresholds": {
            "GAME_CONTROLLED_STAKE_DECREASE": {"operator": "<=", "threshold": -0.25},
            "GAME_CONTROLLED_STAKE_INCREASE": {"operator": ">=", "threshold": 0.25},
        },
    }
    expected_f4 = {
        "representations": ["F4-A1", "F4-A2", "F4-B2"], "funding": "PUBLISHED_CROSS_FUNDING_AGGREGATE",
        "minimum_modeled_rounds_each_endpoint": 50, "minimum_modeled_eligible_fraction_each_endpoint": 0.5,
        "minimum_modeled_edges_each_endpoint": 4, "within_fragment_edges_only": True, "bind_exact_frozen_model": True,
        "rule_thresholds": {
            "HIGH_STATE_SWITCHING": {"scope": "state", "operator": ">=", "threshold": 0.1},
            "STATE_SWITCHING_DECREASE": {"scope": "transition", "operator": "<=", "threshold": -0.1},
            "STATE_SWITCHING_INCREASE": {"scope": "transition", "operator": ">=", "threshold": 0.1},
        },
    }
    expected_demotion = {"disposition": "deferred_until_full_training_evidence", "operator": ">=", "threshold": 1,
                         "retain_descriptive_pilot_evidence": True, "funding_scope": "MIXED",
                         "pool_other_funding": False}
    if f1 != expected_f1 or f4 != expected_f4 or policy["demotions"][REMOVED] != expected_demotion:
        raise ValueError("Amendment policy does not match the approved funding, support or directional rules")
    return {
        f"F1-GAME.transition.{concept}.{funding}.share50": rule
        for concept, rule in f1["rule_thresholds"].items()
        for funding in f1["funding"]
    } | {
        f"{variant}.{rule['scope']}.{concept}.{f4['funding'].lower()}.min50rounds.halfcoverage": rule
        for variant in f4["representations"] for concept, rule in f4["rule_thresholds"].items()
    }


def _base_generation(pilot):
    pins = {
        BASE_MARKER / "bundle/manifest.json": BASE_BINDING["manifest_sha256"],
        BASE_MARKER / "selection_manifest.json": BASE_BINDING["selection_sha256"],
        BASE_MARKER / "bundle/selection_manifest.json": BASE_BINDING["selection_sha256"],
        RECEIPT: BASE_BINDING["independent_receipt_sha256"],
    }
    verify_files(pins)
    receipt = publication.read_json(RECEIPT)
    if (receipt["status"] != "verified" or receipt["phase_b_manifest_sha256"] != BASE_BINDING["manifest_sha256"]
            or receipt["selection_sha256"] != BASE_BINDING["selection_sha256"] or receipt["material_findings"]):
        raise ValueError("Independent Phase B receipt does not authenticate the accepted publication")
    base = publication._read_generation(BASE_MARKER / "bundle", pilot,
                                        expected_manifest_sha256=BASE_BINDING["manifest_sha256"])
    if (_inventory(base.dictionary["markers"], base.dictionary["grids"]) != ORIGINAL_COUNTS
            or len(pilot.provenance["family_manifests"]) != 24 or base.manifest["protected_paths_verified"] != 940):
        raise ValueError("Phase B manifest inventory differs from the accepted review baseline")
    protected = pins | {BASE_MARKER / "bundle" / name: digest
                        for name, digest in base.manifest["artifacts_sha256"].items()}
    protected[BASE_MARKER / "bundle/manifest.sha256"] = file_sha256(BASE_MARKER / "bundle/manifest.sha256")
    return base, protected


def _f1_descriptors(inputs, policy):
    source = inputs["F1-GAME"]
    for funding in policy["promotions"]["F1"]["funding"]:
        for definition, values in marker_candidates_f01._game_links(
            source["transition"], source["transition_coverage"], funding,
        ):
            if definition["marker_id"].endswith(".share50"):
                yield definition, values


def _f4_descriptors(inputs, policy):
    for variant in policy["promotions"]["F4"]["representations"]:
        identity = marker_candidates_f234._model_identity(inputs[variant])
        for scope, direction in (("state", "upper"), ("transition", "upper"), ("transition", "lower")):
            yield marker_candidates_f234._f4_hypothesis(
                inputs, variant, identity, scope, direction=direction, minimum_rounds=50, half_coverage=True,
            )


def _score_promotions(pilot, approved, policy, readiness, selection):
    records, registry, scores, evidence, details = {}, {}, {}, {}, {}
    crosswalk = {}
    for source_id, part in selection["phase_a_definitions"].items():
        for item in (part, *part.get("additional", ())):
            ident = item.get("definition_updates", {}).get("marker_id", source_id)
            if ident in approved and item.get("rule") is not None:
                crosswalk[ident] = (source_id, item)

    for definition, values in (*_f1_descriptors(pilot.inputs, policy), *_f4_descriptors(pilot.inputs, policy)):
        ident = definition["marker_id"]
        evidence_id = f"{ident}/0"
        proof = readiness["sensitivity"][evidence_id]
        source_id, selection_item = crosswalk[ident]
        rule = proof["rule"]
        if (any(rule[k] != approved[ident][k] for k in ("operator", "threshold"))
                or rule["candidate_id"] != selection_item["rule"]["candidate_id"]):
            raise ValueError(f"Published sensitivity rule does not match the approval: {ident}")
        score, counts = behavioral_marker_phase_b._scores(values, rule, pilot)
        if counts != proof["counts"]:
            raise ValueError(f"Promoted marker does not match Phase B sensitivity counts: {ident}")
        scope = definition["scope"]
        keys = publication.observation_keys(pilot, scope)
        if not publication.key_table(values.index).equals(keys):
            raise ValueError(f"Promoted marker is outside its common observation grid: {ident}")

        representation = definition["representation"]
        source = pilot.provenance["family_manifests"]["F1-GAME" if definition["family"] == "F1" else representation]
        rule_id = f"{ident}/owner-amendment-v1"
        updates = selection_item.get("definition_updates", {})
        f4 = definition["family"] == "F4"
        support = ({"minimum_modeled_rounds_each_endpoint": 50, "minimum_modeled_eligible_fraction_each_endpoint": 0.5,
                    "minimum_modeled_edges_each_endpoint": 4, "within_fragment_edges_only": True}
                   if f4 else {"minimum_shared_round_share_each_endpoint": 0.5,
                               "minimum_shared_games": 1, "positive_weighted_origin_required": True,
                               "weighting": "fixed_origin_weights_within_shared_games"})
        if f4 and definition["frozen_model_sha256"] != pilot.provenance["f4_model_sha256"][representation]:
            raise ValueError(f"Promoted switching marker does not bind the frozen model: {ident}")
        diagnostics = {name: definition.pop(name) for name in ("null_reasons", "support_evidence")}
        records[ident] = definition | updates | {
            "definition_version": VERSION, "approval_status": "owner_approved_pilot_amendment",
            "phase_a_marker_id": source_id, "phase_b_sensitivity_id": evidence_id,
            "observation_scope": scope, "grid": publication.grid_identity(representation, scope),
            "disposition": "PRIMARY_PILOT", "rule_id": rule_id,
            "operator": rule["operator"], "threshold": rule["threshold"],
            "support": support, "full_training_recalibration_required": False,
            "source_publication_sha256": source, "storage": {"kind": "physical", "column": ident},
        }
        registry[rule_id] = {
            "rule_id": rule_id, "version": VERSION, "type": rule["class"],
            "threshold": rule["threshold"], "operator": rule["operator"], "units": definition["units"],
            "calibration_status": "fixed_pilot_policy", "partition_sha256": pilot.provenance["partition_sha256"],
            "source_publication_sha256": source, "support": support,
            "frozen_model_sha256": records[ident].get("frozen_model_sha256"),
            "phase_b_sensitivity_id": evidence_id, "phase_b_sensitivity_rule_id": rule["candidate_id"],
            "full_training_recalibration_required": False,
        }
        scores[ident], evidence[ident] = score, diagnostics
        details[ident] = {"counts": counts, "phase_b_sensitivity_id": evidence_id}
    if set(records) != set(approved):
        raise ValueError("Promoted marker inventory differs from the approved rules")
    return records, registry, scores, evidence, details


def _merged_dictionary(base, delta, promoted):
    markers = dict(base.dictionary["markers"])
    markers.pop(REMOVED)
    if markers.keys() & promoted.keys() or REMOVED in promoted:
        raise ValueError("Marker amendment may only add approved markers and demote the MIXED streak")
    grids = {}
    for grid, layout in base.dictionary["grids"].items():
        new = delta.get(grid)
        grids[grid] = layout | {
            "markers": [ident for ident in layout["markers"] if ident != REMOVED] + (new["markers"] if new else []),
            "phase_b_manifest_sha256": BASE_BINDING["manifest_sha256"],
            "delta_values_path": new["values_path"] if new else None,
            "delta_coverage_path": new["coverage_path"] if new else None,
        }
    return {"version": VERSION, "markers": markers | promoted, "grids": grids}


def _verified_grid(source, artifacts, layout, values, coverage):
    names, key_names = layout["markers"], source["keys"]
    keys = values.select(key_names)
    labels = pq.read_table(artifacts[layout["values_path"]])
    evidence = pq.read_table(artifacts[layout["coverage_path"]])
    if (layout["keys"] != key_names or layout["observations"] != len(keys)
            or layout["representation"] != source["representation"] or layout["scope"] != source["scope"]
            or labels.column_names != [*key_names, *names] or evidence.column_names != labels.column_names
            or not labels.select(key_names).equals(keys) or not evidence.select(key_names).equals(keys)):
        raise ValueError("Amendment grid is not aligned to the authenticated base")
    for ident in names:
        publication.validate_scores(labels.schema.field(ident), labels[ident])
        if evidence[ident].type != publication.STATUS or evidence[ident].null_count:
            raise ValueError(f"Amended marker has invalid coverage schema: {ident}")
        for label, status in zip(labels[ident].to_pylist(), evidence[ident].to_pylist(), strict=True):
            expected = "unresolved" if label is None else "present" if label else "evaluated_absence"
            if (status["evaluability"] != expected or status["null_reasons"] is None
                    or (label is None) != bool(status["null_reasons"])):
                raise ValueError(f"Amended marker coverage disagrees with its nullable score: {ident}")
        values = values.append_column(labels.schema.field(ident), labels[ident])
        coverage = coverage.append_column(evidence.schema.field(ident), evidence[ident])
    return values, coverage


def _read_overlay(directory, base, *, expected_manifest_sha256=None):
    manifest_path, receipt = directory / "manifest.json", directory / "manifest.sha256"
    if directory.is_symlink() or manifest_path.is_symlink() or receipt.is_symlink():
        raise ValueError("Amendment generation must use regular files")
    digest = file_sha256(manifest_path)
    if receipt.read_text().strip() != digest or (expected_manifest_sha256 and digest != expected_manifest_sha256):
        raise ValueError("Amendment manifest fingerprint differs")
    manifest = publication.read_json(manifest_path)
    if (manifest["version"] != VERSION or manifest["base_phase_b"] != BASE_BINDING
            or manifest["input_provenance"] != base.manifest["input_provenance"]):
        raise ValueError("Amendment generation does not match the Phase B pilot")
    artifacts = {name: publication._read_file(directory, name, pin)
                 for name, pin in manifest["artifacts_sha256"].items()}
    if {path.name for path in directory.iterdir()} != set(artifacts) | {"manifest.json", "manifest.sha256"}:
        raise ValueError("Unexpected amendment generation inventory")

    policy = publication.read_json(artifacts["registry_amendment.json"])
    approved = _approved_promotions(policy)
    delta = publication.read_json(artifacts["marker_dictionary_delta.json"])
    threshold = publication.read_json(artifacts["threshold_registry_delta.json"])
    markers, delta_grids = delta["markers"], delta["grids"]
    if (delta["version"] != VERSION or threshold["version"] != VERSION
            or delta["demoted_markers"] != [REMOVED]
            or threshold["demoted_rule_ids"] != [base.dictionary["markers"][REMOVED]["rule_id"]]
            or set(markers) != set(approved) or set(threshold["rules"]) != {row["rule_id"] for row in markers.values()}
            or not delta_grids.keys() <= base.dictionary["grids"].keys()
            or Counter(ident for layout in delta_grids.values() for ident in layout["markers"]) != Counter(approved.keys())):
        raise ValueError("Amended dictionary or rule inventory differs from the authorized changes")
    provenance = base.manifest["input_provenance"]
    for grid, layout in delta_grids.items():
        for ident in layout["markers"]:
            row, expected = markers[ident], approved[ident]
            rule = threshold["rules"][row["rule_id"]]
            if (row["grid"] != grid or any(row[k] != expected[k] or rule[k] != expected[k]
                                          for k in ("threshold", "operator"))
                    or row["storage"] != {"kind": "physical", "column": ident}
                    or row["source_publication_sha256"] != provenance["family_manifests"][
                        "F1-GAME" if row["family"] == "F1" else row["representation"]]
                    or rule["source_publication_sha256"] != row["source_publication_sha256"]
                    or (row["family"] == "F4" and rule["frozen_model_sha256"] != provenance["f4_model_sha256"][
                        row["representation"]])):
                raise ValueError(f"Amended rule differs from its threshold or frozen source: {ident}")

    dictionary = _merged_dictionary(base, delta_grids, markers)
    if _inventory(dictionary["markers"], dictionary["grids"]) != AMENDED_COUNTS or manifest["active_catalog"] != AMENDED_COUNTS:
        raise ValueError("Amended catalog inventory differs")
    values, coverage = base.values.copy(), base.coverage.copy()
    removed_grid = base.dictionary["markers"][REMOVED]["grid"]
    values[removed_grid] = values[removed_grid].drop_columns([REMOVED])
    coverage[removed_grid] = coverage[removed_grid].drop_columns([REMOVED])
    for grid, layout in delta_grids.items():
        values[grid], coverage[grid] = _verified_grid(
            base.dictionary["grids"][grid], artifacts, layout, values[grid], coverage[grid],
        )
    return publication.MarkerBundle(manifest, dictionary, values, coverage)


def open_amended_markers(directory, *, expected_manifest_sha256=None):
    """Authenticate both immutable generations and return the active marker grids."""
    base, _ = _base_generation(authenticate())
    return _read_overlay(Path(directory) / "bundle", base, expected_manifest_sha256=expected_manifest_sha256)


def run(out):
    directory = Path(out).expanduser().resolve()
    if (directory.parent != BASE or not directory.name.startswith("behavioral-markers-phase-b-amended-")
            or directory == BASE_MARKER):
        raise ValueError("Choose a dedicated restricted marker-amendment destination")
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.stat().st_mode & 0o077:
        raise ValueError("Amendment destination must be owner-only")

    with _writer_lock(directory):
        if {entry.name for entry in directory.iterdir()} - {"bundle", ".publication.lock"}:
            raise ValueError("Choose an empty marker-amendment destination")
        policy = publication.read_json(POLICY)
        approved = _approved_promotions(policy)
        _, _, _, protected = behavioral_marker_phase_b.phase_a_evidence()
        pilot = authenticate()
        base, bound = _base_generation(pilot)
        protected |= pilot.protected | bound
        destination = directory / "bundle"
        if destination.exists():
            bundle = _read_overlay(destination, base)
            verify_files(protected)
            return bundle.manifest

        readiness = publication.read_json(BASE_MARKER / "bundle/comparative_readiness.json")
        selection = publication.read_json(BASE_MARKER / "bundle/selection_manifest.json")
        records, registry, scores, evidence, details = _score_promotions(pilot, approved, policy, readiness, selection)
        demoted = base.dictionary["markers"][REMOVED]
        binds = {ident: row for ident, row in readiness["sensitivity"].items()
                 if row["marker_id"].startswith("F1-GAME.transition.GAME_CONTROLLED_STAKE_")
                 and not row["marker_id"].endswith(".share50")}
        with TemporaryDirectory(prefix=".amendment-", dir=directory) as temporary:
            stage = Path(temporary) / "bundle"
            stage.mkdir(mode=0o700)
            layouts = behavioral_marker_phase_b._write_tables(stage, records, scores, evidence, details, pilot)
            dictionary = _merged_dictionary(base, layouts, records)
            counts = defaultdict(Counter)
            for row in dictionary["markers"].values():
                counts[row["representation"]][row["disposition"]] += 1
                counts[row["representation"]][row["observation_scope"]] += 1
            documents = {
                "registry_amendment.json": policy,
                "marker_dictionary_delta.json": {"version": VERSION, "markers": records, "grids": layouts,
                                                 "demoted_markers": [REMOVED]},
                "threshold_registry_delta.json": {"version": VERSION, "rules": registry,
                                                  "demoted_rule_ids": [demoted["rule_id"]]},
                "comparative_readiness_delta.json": {
                    "version": VERSION, "promoted": details, "retained_f1_sensitivity": binds,
                    "demoted": {REMOVED: {"policy": policy["demotions"][REMOVED],
                                         "readiness": readiness["coverage"][REMOVED]}},
                    "active_by_representation": dict(counts),
                },
            }
            for name, doc in documents.items():
                behavioral_marker_phase_b._write_json(stage / name, doc)
            manifest = {
                "version": VERSION, "base_phase_b": BASE_BINDING, "input_provenance": pilot.provenance,
                "active_catalog": _inventory(dictionary["markers"], dictionary["grids"]),
                "promoted_markers": len(records), "demoted_markers": 1,
                "protected_paths_verified": len(protected),
                "code_sha256": file_sha256(Path(__file__)),
                "artifacts_sha256": {path.name: file_sha256(path) for path in sorted(stage.iterdir())},
            }
            behavioral_marker_phase_b._write_json(stage / "manifest.json", manifest)
            (stage / "manifest.sha256").write_text(file_sha256(stage / "manifest.json") + "\n")
            _read_overlay(stage, base)
            verify_files(protected)
            stage.replace(destination)
        return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.out)
    print({"generation": result["version"], "active_catalog": result["active_catalog"],
           "protected_paths_verified": result["protected_paths_verified"]})


if __name__ == "__main__":
    main()
