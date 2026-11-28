"""Independently check the bounded Phase B marker publication against accepted observations."""

import argparse
from collections import Counter, defaultdict
from hashlib import file_digest
import json
from pathlib import Path
import re
import resource
import shutil
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq

from audit import behavioral_marker_phase_a_oracle as phase_a

ROOT = phase_a.ROOT
BASE = phase_a.BASE
REVIEWED = BASE / "behavioral-markers-phase-a-reviewed-v1"
ORIGINAL = BASE / "behavioral-markers-phase-a-v1"
RECEIPT = ROOT / "reports/session_foundation/behavioral_marker_phase_a_independent_verification.json"
RECEIPT_PIN = "46eddd4cba86c8ad18f319cbf2c5206c50a0286d89907c2eed8a9cf74e0aff10"
ORIGINAL_PIN = "4845ee5ba8057cb783a22f0f3a0524746df8e038aedf5d4e14c798a48a6d2a14"
DISPOSITIONS = {"PRIMARY_PILOT", "SENSITIVITY", "ALIAS", "DEFERRED", "UNSUPPORTED", "REDUNDANT"}
PARTITION_COUNTS = {"discovery": (192, 1733, 1510), "application": (48, 350, 297)}
SOURCE_VARIANTS = {"F0/session-aggregates-v1": "F0", "F1/session-behavior-v1": "F1",
                   "F1/session-behavior-game-aware-v1": "F1-GAME"}
require = phase_a.require


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def starting_evidence():
    """Verify both Phase A snapshots without running the Phase A experiment again."""
    checked = {}
    receipt = phase_a.document(RECEIPT, RECEIPT_PIN)
    manifests = ((ORIGINAL, ORIGINAL_PIN), (REVIEWED, receipt["verified_aggregate_manifest_sha256"]))
    for root, pin in manifests:
        manifest = phase_a.document(root / "aggregate" / "manifest.json", pin)
        freeze = root / "frozen_candidates.json"
        require(digest(freeze) == manifest["frozen_candidates_sha256"], "Phase A freeze bytes changed")
        for name, metadata in manifest["artifacts"].items():
            path = root / "aggregate" / name
            require(digest(path) == metadata["sha256"] and path.stat().st_size == metadata["bytes"],
                    f"Phase A artifact bytes changed: {root.name}/{name}")
        checked[root.name] = {"manifest_sha256": pin, "freeze_sha256": digest(freeze),
                              "aggregate_payloads": len(manifest["artifacts"])}
    require(digest(REVIEWED / "frozen_candidates.json") == receipt["verified_freeze_sha256"], "Phase A receipt binds freeze")
    require((manifest["definitions"], manifest["executable_definitions"], manifest["candidate_rules"],
             manifest["cooccurrence_pairs"], manifest["protected_paths_verified"]) == (621, 606, 6056, 54616, 922),
            "Phase A aggregate cardinalities differ")
    test_log = ROOT / "reports/session_foundation/behavioral_marker_phase_a_regression.txt"
    require(digest(test_log) == "ad6d6359ed84db02573e86f179af7bf8b73930247d79977f26f3825fa268c2a6"
            and "508 passed" in test_log.read_text(), "Phase A combined regression differs")
    return manifest, checked


def independent_inputs(manifest):
    groups, _, sessions, links, _, _, history, freeze, protected = phase_a.authenticate(REVIEWED / "aggregate", manifest)
    for group, counts in PARTITION_COUNTS.items():
        members = groups[group]
        actual = (len(members), sum(row["player_id"] in members for row in sessions),
                  sum(row["player_id"] in members for row in links))
        require(actual == counts, f"Wrong {group} account/session/link counts")
    return groups, sessions, links, history, freeze, protected


def selection_rows(document):
    """Select the single complete mapping of Phase A IDs regardless of JSON wrapper."""
    coverage = [value for value in document.values() if isinstance(value, dict)
                and len(value) == 621 and all(isinstance(entry, dict) and "disposition" in entry
                                             for entry in value.values())]
    require(len(coverage) == 1, "Missing complete Phase A selection crosswalk")
    return coverage[0]


def verify_crosswalk(rows, definitions):
    require(rows.keys() == definitions.keys(), "The selection crosswalk omits or adds Phase A candidates")
    results = Counter(entry["disposition"] for entry in rows.values())
    require(results.keys() <= DISPOSITIONS, "Unknown selection disposition")
    for ident, entry in rows.items():
        require(bool(entry.get("reason")), f"Selection reason absent: {ident}")
        if ident.startswith("F3.state."):
            require(entry["disposition"] == "UNSUPPORTED", f"Unsupported unary F3 candidate promoted: {ident}")
        if ident.startswith("F4-B1."):
            require(entry["disposition"] in {"DEFERRED", "UNSUPPORTED"}, "Inconclusive F4-B1 selected")
    omitted = [ident for ident in rows if ".CROSS_GAME_STAKE_" in ident and ident.endswith(".primary.min5pairs")]
    require(len(omitted) == 4, "Four five-pair source mappings expected")
    return dict(results), omitted


def verify_precise_policy(definition, source_id, rule):
    concept = definition["concept_id"]
    threshold, comparator = rule["threshold"], rule["operator"]
    family, scope = definition["family"], definition["scope"]
    if family == "F0" and scope == "state":
        if concept == "LONG_SESSION":
            require((threshold, comparator) == (5400, ">="), "Long session must be inclusive at 90 minutes")
        elif concept in {"HIGH_STAKE", "HIGH_PLAY_INTENSITY"}:
            require((rule.get("weighting"), rule.get("percentile"), comparator) == ("account", 90, ">"),
                    f"{concept} must be strict equal-account P90")
            if concept == "HIGH_STAKE":
                require(".median" in source_id and definition["funding"] in {"REAL", "BONUS", "MIXED"},
                        "High stake requires a funding-specific nominal EUR median")
    if family == "F0" and scope == "transition" and ("FROM_PREVIOUS" in concept):
        expected = (-0.25, "<=") if "DECREASE" in concept else (0.25, ">=")
        require((threshold, comparator) == expected and source_id.endswith(".relative"),
                f"{concept} requires a signed 25% relative change")
    if family == "F0" and concept.startswith("SESSION_DURATION_"):
        expected = [(-900, "<="), (-0.25, "<=")] if concept.endswith("DECREASE") else [(900, ">="), (0.25, ">=")]
        axes = [(row["value"], row["operator"]) for row in rule["joint_thresholds"]]
        require(axes == expected, "Duration comparison requires both the 15-minute and 25% bands")
    if family == "F1" and concept == "LOSS_STREAK":
        require((threshold, comparator) == (10, ">="), "Observed loss streak must be inclusive at ten")
    if family == "F1" and concept == "LONG_LOSS_STREAK":
        require(isinstance(threshold, (int, float)) and threshold == int(threshold)
                and (rule.get("weighting"), rule.get("percentile"), comparator) == ("account", 90, ">="),
                "Population loss streak must be inclusive integer equal-account P90")
    if family == "F1" and "ESCALATION" in source_id and ".min1" in source_id:
        require("ESCALATION" not in concept and (threshold, comparator) == (0, ">"),
                "Mean stake response should describe a strict positive mean change")
    if family == "F1" and concept == "GAME_COMPOSITION_SHIFT":
        require(threshold == 0 and comparator in {"==", "<="}, "Composition shift requires disjoint played sets")
    if family == "F1" and concept.startswith("CROSS_GAME_STAKE_"):
        expected = [(-1, "<="), (-0.50, "<=")] if concept.endswith("DECREASE") else [(1, ">="), (0.50, ">=")]
        axes = [(row["value"], row["operator"]) for row in rule["joint_thresholds"]]
        require(axes == expected, "Cross-game stake movement requires the signed EUR 1 and 50% bands")
    if family == "F2":
        expected_band = (10, "<") if "DECREASE" in concept else (90, ">")
        require((rule.get("percentile"), comparator) == expected_band and rule.get("weighting") == "account",
                f"F2 population rule uses the wrong signed equal-account tail: {source_id}")
        require(not (rule.get("stability") or {}).get("flags") and definition["funding"] != "MIXED",
                f"Unstable or unsupported F2 calibration promoted: {source_id}")
    if family == "F4" and "STATE_OCCUPANCY" in concept:
        expected = ((0.75, ">=") if scope == "state" else (-0.10, "<=") if "DECREASE" in concept else (0.10, ">="))
        require((threshold, comparator) == expected and definition["minimum_modeled_rounds"] == 50
                and definition["minimum_eligible_round_fraction"] == 0.5 and definition["frozen_model_sha256"],
                "Occupancy requires the exact frozen state, 50 modeled rounds and 50% coverage")
    if family == "F0" and scope == "history":
        require(".prior5.absolute" in source_id and (threshold, comparator) == (0, ">"),
                "Session history requires a strict above-median difference after five earlier eligible sessions")


def verify_rule_reference(ident, source_id, rule, candidates, raw, groups):
    """Check a reused candidate and independently estimate selected account-weighted cuts."""
    if rule.get("class") == "population":
        sample = [(key[0], value) for key, value in raw.items() if key[0] in groups["discovery"]
                  and phase_a.conditional(value, rule["conditioning"])]
        expected = phase_a.estimates(sample, [rule["percentile"]])[rule["weighting"]][str(rule["percentile"])]
        require(rule["threshold"] == expected, f"Wrong discovery calibration for {ident}")
    original_rule = candidates.get(rule.get("candidate_id"))
    if original_rule is not None:
        require(original_rule["marker_id"] == source_id, f"Phase A rule belongs to a different definition: {ident}")
        for field in ("operator", "threshold", "conditioning", "weighting", "percentile", "class"):
            require(original_rule.get(field) == rule.get(field), f"Reused value changed for {ident}/{field}")
    return original_rule


def resolved_labels(raw, rule, *, unresolved_short_runs=None):
    result = {}
    for (key, value) in raw.items():
        outcome = phase_a.label(value, rule)
        if outcome is False and unresolved_short_runs is not None and unresolved_short_runs[key]:
            outcome = None
        result[key] = None if outcome is None else int(outcome)
    return result


def selected_readiness(labels, groups):
    reductions = {}
    for name, selected in groups.items():
        rows = {key: value for key, value in labels.items() if key[0] in selected}
        reductions[name] = {}
        for field, value in (("positive", 1), ("negative", 0), ("unresolved", None)):
            matching = [key for key, score in rows.items() if score == value]
            reductions[name][field] = len(matching)
            reductions[name][field + "_accounts"] = len({key[0] for key in matching})
        reductions[name]["total"] = len(rows)
        present = Counter(key[0] for key, score in rows.items() if score == 1)
        evaluable = Counter(key[0] for key, score in rows.items() if score is not None)
        num_evaluable = sum(evaluable.values())
        reductions[name]["accounts"] = len({key[0] for key in rows})
        reductions[name]["evaluable"] = num_evaluable
        reductions[name]["evaluable_accounts"] = len(evaluable)
        reductions[name]["evaluability"] = num_evaluable / len(rows) if rows else None
        reductions[name]["positive_prevalence"] = sum(present.values()) / num_evaluable if num_evaluable else None
        reductions[name]["equal_account_positive_prevalence"] = (
            sum(present[key] / count for key, count in evaluable.items()) / len(evaluable) if evaluable else None
        )
    return reductions


def independent_chronology():
    """Check future append on fixed observations using the independent Phase A fixtures."""
    return phase_a.synthetic_chronology()


def hand_cases():
    import numpy as np
    import pandas as pd

    from audit.behavioral_marker_phase_a import Marker
    from audit.behavioral_marker_phase_b import _scores
    from audit.marker_phase_b_f01 import adapt

    index = pd.MultiIndex.from_tuples([("discovery", "one"), ("discovery", "two"),
                                      ("application", "one"), ("application", "two"),
                                      ("application", "three")], names=["player_id", "session_id"])
    pilot = SimpleNamespace(discovery={"discovery"}, application={"application"})
    series = pd.Series([0.24999999, 0.25, None, -0.25, 0], index=index)
    for operator, threshold, expected in ((">=", 0.25, [0, 1, -1, 0, 0]),
                                           ("<=", -0.25, [0, 0, -1, 1, 0]),
                                           (">", 0, [1, 1, -1, 0, 0])):
        actual, diagnostics = _scores(series, {"operator": operator, "threshold": threshold}, pilot)
        require(actual.tolist() == expected and diagnostics["application"]["unresolved"] == 1,
                "Hand-derived threshold boundary and unavailable denominator")
    coverage = pd.DataFrame({"REAL_left_censored_loss_runs": [0, 0, 1, 0, 0],
                             "REAL_right_censored_loss_runs": [1, 1, 0, 0, 0]}, index=index)
    marker = Marker({"funding": "REAL"}, pd.Series([10, 9, 9, 0, np.nan], index=index),
                    {"null_reasons": {}, "support_evidence": {}})
    pilot.inputs = {"F1": {"state_coverage": coverage}}
    rule = {"operator": ">=", "threshold": 10}
    censored = adapt("F1.state.LOSS_STREAK.REAL", marker, pilot, rule)
    actual, _ = _scores(censored.values, rule, pilot)
    require(actual.tolist() == [1, -1, -1, 0, -1], "Hand-derived left- and right-censored loss outcomes")
    modified = series.copy()
    modified.loc["application"] = [9, 10, 20]
    _, original = _scores(series, rule, pilot)
    _, changed = _scores(modified, rule, pilot)
    require(original["discovery"] == changed["discovery"] and original["application"] != changed["application"],
            "Hand-derived separation when application changes")
    return 5


def verify_grid(table, keys, expected_labels):
    columns = [column for column in table.column_names if column not in keys]
    require(set(columns) == expected_labels.keys(), "A marker grid has the wrong logical column inventory")
    actual_keys = list(zip(*(table[column].to_pylist() for column in keys), strict=True))
    require(len(set(actual_keys)) == len(actual_keys), "Duplicate marker observation key")
    checks = 0
    for ident in columns:
        field = table.schema.field(ident)
        values = table[ident].to_pylist()
        require(field.type == pa.int8() and field.nullable, f"Invalid Parquet marker field type: {ident}")
        require(set(values) <= {None, 0, 1}, f"Invalid marker indicator: {ident}")
        expected = expected_labels[ident]
        require(list(expected) == actual_keys, f"Wrong ordered observation grid for {ident}")
        expected_values = list(expected.values())
        require(values == expected_values, f"Independent marker mismatches for {ident}: "
                f"{sum(actual != wanted for actual, wanted in zip(values, expected_values, strict=True))}")
        checks += len(values)
    return checks


def independent_f3_fields(definition, source_id, labels, manifest):
    variant, scope = source_id.split(".")[:2]
    published = phase_a.directory(variant)
    provenance = manifest["input_provenance"]
    source_column = definition["source"].split(";", 1)[0].split(".", 1)[1]
    table = "states" if scope == "state" else "transitions"
    require(phase_a.vector(variant, table, source_column) == list(labels.values()),
            f"Existing F3 column differs from independent reconstruction: {source_id}")
    vocabulary = phase_a.document(published / "vocabulary.json", provenance["f3_vocabulary_sha256"][variant])
    require(definition["motif"] in vocabulary and definition["vocabulary_sha256"]
            == provenance["f3_vocabulary_sha256"][variant], f"F3 motif identity differs: {source_id}")
    binding = definition["storage"]
    if binding["kind"] == "f3_pilot_alias":
        binding = binding["source"]
    config = phase_a.document(published / "provenance.json")["configuration"]
    require(binding["variant"] == variant and binding["family"] == "F3" and binding["scope"] == scope
            and binding["source_column"] == source_column and binding["motif"] == definition["motif"]
            and binding["vocabulary_sha256"] == provenance["f3_vocabulary_sha256"][variant]
            and binding["frozen_vocabulary_set_sha256"] == provenance["f3_freeze_sha256"]
            and binding["publication_sha256"] == provenance["family_manifests"][variant]
            and binding["tokenization_configuration"] == config
            and binding["token_policy"] == config["token_policy"] and binding["matching_policy"] == config["matching"],
            f"F3 reference binding differs from the exact publication: {source_id}")


def expected_f4_definition(source, phase_b_definition):
    """Adapt the independent Phase A calculation to the owner-approved model floors."""
    return source | {
        "minimum_modeled_rounds": phase_b_definition["minimum_modeled_rounds"],
        "minimum_eligible_round_fraction": phase_b_definition["minimum_eligible_round_fraction"],
    }


def censoring_flags(definition, raw):
    if definition["family"] != "F1" or definition["concept_id"] not in {"LOSS_STREAK", "LONG_LOSS_STREAK"}:
        return None
    funding = definition["funding"]
    left, right = (phase_a.vector("F1", "state_coverage", f"{funding}_{side}_censored_loss_runs")
                   for side in ("left", "right"))
    return {key: bool(a or b) for key, a, b in zip(raw, left, right, strict=True)}


def verify_coverage(table, keys, expected_labels):
    require(set(table.column_names) == {*keys, *expected_labels}, "Coverage inventory differs from marker matrix")
    actual_keys = list(zip(*(table[key].to_pylist() for key in keys), strict=True))
    for ident, labels in expected_labels.items():
        require(list(labels) == actual_keys, f"Coverage rows do not preserve ordered keys: {ident}")
        for value, summary in zip(labels.values(), table[ident].to_pylist(), strict=True):
            expected = {1: "present", 0: "evaluated_absence", None: "unresolved"}[value]
            require(summary is not None and summary["evaluability"] == expected,
                    f"Incorrect coverage status: {ident}")
            require(value is not None or bool(summary["null_reasons"]), f"Unclassified unresolved observation: {ident}")
    return len(actual_keys) * len(expected_labels)


def grids_by_scope(sessions, links, history):
    result = {
        "state": [(row["player_id"], row["session_id"]) for row in sessions],
        "transition": [(row["player_id"], row["transition_id"]) for row in links],
    }
    result["session_history"] = result["state"]
    for scope in sorted({row["scope"] for row in history}):
        result[f"destination_history/{scope}"] = [
            (row["player_id"], row["observation_id"], row["comparison_ordinal"])
            for row in history if row["scope"] == scope
        ]
    return result


def build_expected(dictionary, registry, candidates, definitions, groups, sessions, links, history):
    raw = phase_a.independently_derived(definitions, sessions, links, history)
    markers = dictionary["markers"]
    strengthened = {}
    for ident, definition in markers.items():
        original = definition["phase_a_marker_id"]
        if definition["family"] == "F4":
            strengthened[original] = expected_f4_definition(definitions[original], definition)
    raw.update(phase_a.independently_derived(strengthened, sessions, links, history))
    ordered = grids_by_scope(sessions, links, history)
    reference_counts, labels, tables = 0, {}, defaultdict(dict)
    statistics = {}
    for ident, definition in markers.items():
        source_id = definition["phase_a_marker_id"]
        rule = registry["rules"][definition["rule_id"]]
        rule = rule | {"class": rule["type"], "conditioning": rule["calibration_slice"],
                       "candidate_id": rule["phase_a_rule_id"]}
        require(rule["partition_sha256"] == phase_a.PARTITION_PIN, f"Wrong discovery partition: {ident}")
        verify_precise_policy(definition, source_id, rule)
        original = verify_rule_reference(ident, source_id, rule, candidates, raw[source_id], groups)
        # A referenced numerical candidate can be a support ancestor of a new fixed combination.
        # Its threshold is comparable while its observation totals need separate evaluation.
        exact_support = original is not None and (
            definition["family"] != "F4" or definition["minimum_modeled_rounds"]
            == definitions[source_id]["minimum_modeled_rounds"])
        censoring = censoring_flags(definition, raw[source_id])
        computed = resolved_labels(raw[source_id], rule, unresolved_short_runs=censoring)
        keys = ordered[definition["observation_scope"]]
        require(set(keys) == computed.keys(), f"Source descriptor keys differ from {ident}")
        labels[ident] = {key: computed[key] for key in keys}
        actual_counts = selected_readiness(labels[ident], groups)
        if exact_support and censoring is None:
            for partition, counts in actual_counts.items():
                phase_a.compare_reductions(original[partition], counts, f"Phase A reconciliation {ident}/{partition}")
            reference_counts += 1
        for partition, members in groups.items():
            actual_counts[partition]["threshold_ties"] = sum(
                key[0] in members and value == rule["threshold"] and computed[key] is not None
                for key, value in raw[source_id].items()
            )
        tables[definition["grid"]][ident] = labels[ident]
        statistics[ident] = actual_counts
    return labels, tables, statistics, reference_counts


def verify_storage(bundle, publication, dictionary, expected, manifest_a):
    checked, cells, physical_cells, coverage_cells = Counter(), 0, 0, 0
    for grid, spec in dictionary["grids"].items():
        values = publication.read(spec["representation"], spec["scope"])
        coverage = publication.read(spec["representation"], spec["scope"], coverage=True)
        cells += verify_grid(values, spec["keys"], expected[grid])
        coverage_cells += verify_coverage(coverage, spec["keys"], expected[grid])
        physical = set()
        if spec["values_path"]:
            source = pq.read_table(bundle / spec["values_path"])
            physical = set(source.column_names) - set(spec["keys"])
            physical_cells += verify_grid(source, spec["keys"], {key: expected[grid][key] for key in physical})
        intended = {ident for ident in spec["markers"] if dictionary["markers"][ident]["storage"]["kind"] == "physical"}
        require(physical == intended, f"Physical output duplicates aliased columns or omits physical columns: {grid}")
    expected_by_id = {ident: values for values in expected.values() for ident, values in values.items()}
    for ident, definition in dictionary["markers"].items():
        binding = definition["storage"]
        kind = binding["kind"]
        checked[kind] += 1
        if definition["family"] == "F3":
            require(kind in {"f3_reference", "f3_pilot_alias"}, f"F3 predictor physically duplicated: {ident}")
            independent_f3_fields(definition, definition["phase_a_marker_id"], expected_by_id[ident], manifest_a)
        if kind.endswith("_alias"):
            require(expected_by_id[ident] == expected_by_id[binding["target_marker_id"]],
                    f"Alias fails independent cell equivalence: {ident}")
    return {"storage_inventory": dict(checked), "independent_marker_cells": cells,
            "physical_marker_cells": physical_cells, "independent_coverage_cells": coverage_cells,
            "ordered_grids": len(expected)}


def verify_registry(selection, dictionary, registry, manifest_a):
    rules = registry["rules"]
    definitions = dictionary["markers"]
    require(definitions.keys() == selection["logical_catalog"].keys(), "Publication changed the frozen logical inventory")
    require(set(rules) == {definition["rule_id"] for definition in definitions.values()}, "Threshold rules and dictionary differ")
    for ident, definition in definitions.items():
        rule = rules[definition["rule_id"]]
        frozen = selection["logical_catalog"][ident]
        for field in ("marker_id", "concept_id", "phase_a_marker_id", "selection_reason", "operator", "threshold",
                      "minimum_evidence", "positive_rule", "negative_rule", "null_conditions", "full_training_recalibration_required"):
            require(frozen[field] == definition[field], f"Published marker differs from the pre-application freeze: {ident}/{field}")
        variant = SOURCE_VARIANTS.get(definition["representation"], definition["representation"])
        provenance = manifest_a["input_provenance"]
        require(rule["source_publication_sha256"] == provenance["family_manifests"][variant],
                f"Registry binds the wrong numerical representation: {ident}")
        population = rule["type"] == "population"
        require(rule["full_training_recalibration_required"] == population,
                f"Pilot and final calibration status are conflated: {ident}")
        if population:
            require(rule["quantile_estimator"] == "Left inverse empirical CDF. Each contributing account has total weight "
                    "one within the conditioning slice; rows within account divide it equally. Inclusive cumulative "
                    "mass comparison uses exact integer arithmetic. Tied values share the same cutoff.",
                    f"Incorrect equal-account calibration contract: {ident}")
        if definition["family"] == "F4":
            require(definition["frozen_model_sha256"] == provenance["f4_model_sha256"][variant]
                    and definition["frozen_model_state"] in {1, 2},
                    f"Registry uses the wrong frozen latent state: {ident}")
    return len(rules)


def verify_corruption_rejection(bundle, manifest):
    from gambling_research.features.marker_publication import _read_generation

    # Preserve access restrictions and corrupt only a scratch copy. Supply the known
    # pilot identity because the artifact check must trigger before opening any data table.
    with TemporaryDirectory(prefix="ante-marker-b-audit-") as temporary:
        staged = Path(temporary) / "bundle"
        shutil.copytree(bundle, staged)
        path = staged / "marker_dictionary.json"
        path.write_bytes(path.read_bytes() + b"\n")
        try:
            _read_generation(staged, SimpleNamespace(provenance=manifest["input_provenance"]))
        except ValueError as error:
            require("fingerprint" in str(error) and path.name in str(error),
                    "The fingerprint check did not report the corrupted payload")
        else:
            raise RuntimeError("Tampered marker dictionary was accepted")
    return 1


def verify_docs():
    names = {
        "README.md": ("## Behavioral marker Phase B", "audit.behavioral_marker_phase_b", "open_markers"),
        "README_AGENTS.md": ("Phase B", "Comparative evaluation", "five primary comparisons"),
        "docs/behavioral_marker_contract.md": ("read_markers", "int8", "1,807", "2,083", "append",
                                              "full-Training", "minimum-edge"),
        "docs/behavioral_marker_implementation_report.md": ("Phase B", "verification"),
        "docs/research_status.md": ("Phase B", "Phase A | Master research agent | Accepted"),
        "docs/research_decisions.md": ("Accepted marker Phase A and authorized Phase B", "AUD-01", "AUD-02", "AUD-11"),
    }
    local_links = set()
    for name in names:
        path = ROOT / name
        require(path.is_file(), f"Phase B documentation missing: {name}")
        content = path.read_text()
        for phrase in names[name]:
            require(phrase.casefold() in content.casefold(), f"Phase B documentation omits {phrase}: {name}")
        for href in re.findall(r"\]\(([^)\s]+)\)", content):
            target = href.split("#", 1)[0]
            if not target or "://" in target or "phase-b" not in target and "behavioral_marker_" not in target:
                continue
            resolved = (path.parent / target).resolve()
            pending = "behavioral_marker_phase_b_independent_verification.json"
            require(resolved.is_file() or resolved.name == pending, f"Broken Phase B documentation path: {target}")
            local_links.add((name, href))
    return {"documents": list(names), "local_reference_count": len(local_links)}


def verify_readiness(bundle, dictionary, labels, counts, groups):
    readiness = phase_a.document(bundle / "comparative_readiness.json")
    rows = readiness["coverage"]
    require(rows.keys() == counts.keys(), "Comparable readiness omits logical markers")
    for ident, independent in counts.items():
        for group, values in independent.items():
            phase_a.compare_reductions(rows[ident]["counts"][group], values, f"Phase B readiness {ident}/{group}")
    recorded = readiness["primary_counts"]
    definitions = dictionary["markers"]
    observed = {(row["family"], row["representation"], row["scope"], row["funding"]): row["markers"]
                for row in recorded}
    expected = Counter((row["family"], row["representation"], row["observation_scope"], row["funding"])
                       for row in definitions.values() if row["disposition"] == "PRIMARY_PILOT")
    require(observed == expected, "Grouped primary counts differ from the dictionary")
    band = {"operator": "==", "threshold": 1}
    overlaps = readiness["overlap"]["reported_pairs"]
    for pair in overlaps:
        left, right = labels[pair["left"]], labels[pair["right"]]
        members = groups[pair["partition"]]
        metrics = phase_a.pair_expected(left, right, band, band, members)
        phase_a.compare_reductions(pair, metrics, "Primary overlap")
        require(pair["identical_including_nulls"] == all(score == right[key] for key, score in left.items()
                                                        if key[0] in members), "Equal-coverage comparison differs")
    return len(overlaps)


def verify_support_comparisons(bundle, definitions, groups, sessions, links, history):
    evidence = phase_a.document(bundle / "comparative_readiness.json")["sensitivity"]
    chosen = {ident: definition for ident, definition in definitions.items()
              if "GAME_CONTROLLED_STAKE_" in ident or ident.endswith(".min5pairs")}
    derived = phase_a.independently_derived(chosen, sessions, links, history)
    for ident, raw in derived.items():
        observed = evidence[f"{ident}/0"]
        if "GAME_CONTROLLED_STAKE_" in ident:
            expected = (-0.25, "<=") if "DECREASE" in ident else (0.25, ">=")
            require((observed["rule"]["threshold"], observed["rule"]["operator"]) == expected,
                    "Game-controlled link sensitivity uses the wrong 25% band")
        for name, expected in selected_readiness(resolved_labels(raw, observed["rule"]), groups).items():
            phase_a.compare_reductions(observed["counts"][name], expected, f"Support sensitivity {ident}/{name}")

    switching = 0
    for variant in ("F4-A1", "F4-A2", "F4-B2"):
        eligible, modeled, edges, scoreable = [
            phase_a.vector(variant, "state_coverage", field)
            for field in ("eligible_rounds", "modeled_rounds", "within_fragment_edges", "scoreable")
        ]
        switches = phase_a.vector(variant, "states", "f4__switch_count")
        for minimum in (1, 4):
            state = {}
            for row, n, used, fragments, scored, changes in zip(sessions, eligible, modeled, edges, scoreable, switches,
                                                                 strict=True):
                key = row["player_id"], row["session_id"]
                enough = scored and n > 0 and used >= 50 and used * 2 >= n and fragments >= minimum
                state[key] = changes / fragments if enough else None
            transition = {}
            for row in links:
                player = row["player_id"]
                before = state[player, row["from_session_id"]]
                after = state[player, row["to_session_id"]]
                transition[player, row["transition_id"]] = None if before is None or after is None else after - before
            suffix = ".positiveedges" if minimum == 1 else ""
            for scope, concept, raw, band in (
                ("state", "HIGH_STATE_SWITCHING", state, (0.10, ">=")),
                ("transition", "STATE_SWITCHING_INCREASE", transition, (0.10, ">=")),
                ("transition", "STATE_SWITCHING_DECREASE", transition, (-0.10, "<=")),
            ):
                ident = f"{variant}.{scope}.{concept}.published_cross_funding_aggregate.min50rounds.halfcoverage{suffix}"
                observed = evidence[f"{ident}/0"]
                rule = observed["rule"]
                require((rule["threshold"], rule["operator"]) == band, f"Wrong modeled switching band: {ident}")
                for name, expected in selected_readiness(resolved_labels(raw, rule), groups).items():
                    phase_a.compare_reductions(observed["counts"][name], expected, f"Switching support {ident}/{name}")
                switching += 1
    return {"modeled_edge_floor_comparisons": switching, "other_support_comparisons": len(derived)}


def verify_bundle(bundle, manifest_a, snapshots):
    from gambling_research.features.marker_publication import open_markers

    start = monotonic()
    groups, sessions, links, history, _, protected = independent_inputs(manifest_a)
    manifest_pin = digest(bundle / "manifest.json")
    publication = open_markers(bundle.parent, expected_manifest_sha256=manifest_pin)
    manifest, dictionary = publication.manifest, publication.dictionary
    artifacts = manifest["artifacts_sha256"]
    for path, pin in artifacts.items():
        require(digest(bundle / path) == pin, f"Phase B artifact does not match manifest: {path}")
    require(manifest["input_provenance"] == manifest_a["input_provenance"],
            "Phase B does not bind the same exact input population and family publications")
    selection = phase_a.document(bundle / "selection_manifest.json")
    registry = phase_a.document(bundle / "threshold_registry.json")
    rule_count = verify_registry(selection, dictionary, registry, manifest_a)
    rows = selection_rows(selection)
    definitions = phase_a.document(REVIEWED / "aggregate" / "marker_dictionary.json")["markers"]
    candidates = phase_a.document(REVIEWED / "aggregate" / "threshold_registry.json")["candidates"]
    dispositions, omitted = verify_crosswalk(rows, definitions)
    for ident in omitted:
        definition = definitions[ident]
        source = rows[ident]["definition_updates"]["source"]
        counter = f"{definition['funding']}_game_adjacent_cross_game_primary_unavailable"
        require(counter in source and any(name.startswith(counter + "_") for name in source),
                f"Five-comparable-pair traceability still omits one unavailable counter: {ident}")
    labels, expected, counts, reconciled = build_expected(
        dictionary, registry, candidates, definitions, groups, sessions, links, history
    )
    storage = verify_storage(bundle, publication, dictionary, expected, manifest_a)
    return {
        "status": "verified",
        "material_findings": [],
        "phase_a_generations": snapshots,
        "phase_b_manifest_sha256": manifest_pin,
        "selection_sha256": digest(bundle / "selection_manifest.json"),
        "oracle_sha256": digest(Path(__file__)),
        "independent_scope": {
            **protected, **storage, "phase_b_artifacts": len(artifacts), "selection_dispositions": dispositions,
            "verified_registry_rules": rule_count,
            "phase_a_same_support_reconciliations": reconciled,
            "five_pair_traceability_mappings": len(omitted), "logical_markers": len(labels),
            "reported_overlap_checks": verify_readiness(bundle, dictionary, labels, counts, groups),
            "support_comparison_checks": verify_support_comparisons(bundle, definitions, groups, sessions, links, history),
            "fixture_corruption_rejections": verify_corruption_rejection(bundle, manifest),
            "synthetic_append_cases": independent_chronology(), "hand_derived_scoring_cases": hand_cases(),
            "documentation": verify_docs(),
            "discovery_application_population": PARTITION_COUNTS,
        },
        "limitations": [
            "Published numerical descriptors and the verified destination-opportunity ledger supply observation evidence.",
            "Internal application accounts were previously explored within Training.",
            "No raw histories were opened. Complete split metadata was checked only for locked Training membership.",
            "The audit reused accepted family publications and ran no earlier family experiments.",
        ],
        "resources": {"wall_seconds": round(monotonic() - start, 3),
                      "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    manifest, snapshots = starting_evidence()
    if args.bundle is None:
        print(json.dumps(snapshots, indent=2, sort_keys=True))
        return
    report = verify_bundle(args.bundle.resolve(), manifest, snapshots)
    if args.out is not None:
        args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
