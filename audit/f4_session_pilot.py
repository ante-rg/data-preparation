"""Run the authenticated, bounded session F4 experiment."""

from argparse import ArgumentParser
from hashlib import sha256
from importlib.metadata import version
import json
from math import floor
import os
from pathlib import Path
import platform
import resource
from time import monotonic

import numpy as np
import pandas as pd

from audit.common_session_pilot import EDA_PATH, FX_PATH, FX_SHA256, ROOT, VALIDATION_PATH, _load_training_view
from audit.f0_session_pilot import (
    COMMON_ROOT, COMMON_SHA256, EXPECTED_EVENTS, EXPECTED_FINANCIAL_ONLY, EXPECTED_ROUNDS,
    EXPECTED_ROWS, EXPECTED_TRANSITIONS, ROSTER_SHA256, SPLIT_SHA256, _by_account, _read_inputs,
)
from audit.f2_session_pilot import _binding, _json_bytes, _write_result
from audit.f3_session_pilot import _accounts, _partition, _verify_baseline, _verify_payloads
from audit.game_stake_pilot import F2_DERIVATION_SHA256
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.features import f4_data, f4_models, f4_pilot, f4_sampling
from gambling_research.features import f4_session_data as emissions, f4_session_fit as fitting
from gambling_research.features import f4_session_matrices as matrices
from gambling_research.features.f4_session_analysis import (
    compare_conditionals, frozen_analysis, common_state_count_comparison,
)
from gambling_research.features.family_publication import publish_family, read_family
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.features.publication import _writer_lock, feature_bundle_directory, file_sha256


VERSION = "session-hmm-v1"
OUTPUT = COMMON_ROOT / "f4-session-v1"
CONTRACT = ROOT / "docs/f4_session_contract.md"
F3_ROOT = COMMON_ROOT / "f3-session-v1"
F3_FROZEN = "2653a04021c9f48666026a8e6a118827d9afcbd6910e4ba24af5d1b086696eb7"
F3_COMPARISON = "0a70b2df81a71aa5dec6d27e740c7a9552b2551a7b205cd59394d604856c6fef"
F3_SPLIT = "ad4476dd00129c6025da9f794d23fdc63157ae62e5401f37bbc80ece862c8bec"
LEGACY_F4 = "8f6405babcedd5b586aec2d36a4d5c6507fda4ac0f4a45ea3227e276417be190"
VARIANTS = {"F4-A1": ("A", "native"), "F4-A2": ("A", "eur"), "F4-B1": ("B", "native"), "F4-B2": ("B", "eur")}
PINS = {"pyarrow": "26.0.1", "hmmlearn": "0.3.3", "scipy": "1.16.3", "scikit-learn": "1.7.2",
        "joblib": "1.5.2", "threadpoolctl": "3.6.0"}


def _read(path):
    return json.loads(path.read_bytes())


def _digest(data):
    return sha256(_json_bytes(data)).hexdigest()


def _assert_digest(path, expected):
    if file_sha256(path) != expected:
        raise ValueError(f"Fingerprint differs for {path.name}")


def _verified_inputs(output):
    cached_binding, _, _ = _verify_baseline()
    identity, locked, common, roster = _read_inputs()
    if cached_binding != _binding(locked, common, roster):
        raise ValueError("Accepted F2 and common bindings differ")
    fx = FixedFXSnapshot.load(FX_PATH)
    if fx.fingerprint != FX_SHA256:
        raise ValueError("Accepted FX fingerprint differs")
    for name, digest in (("frozen_vocabularies", F3_FROZEN), ("comparative_analysis", F3_COMPARISON),
                         ("internal_split", F3_SPLIT)):
        _assert_digest(F3_ROOT / f"{name}.json", digest)
    _assert_digest(ROOT / "reports/session_foundation/f3_session_comparison.json", F3_COMPARISON)
    comparison = _read(F3_ROOT / "comparative_analysis.json")
    if set(comparison["representations"]) != {
        f"F3-{policy}{index}{suffix}" for policy in ("A", "B")
        for index in range(1, 5) for suffix in (("",) if policy == "A" else ("", "-S"))
    }:
        raise ValueError("Accepted F3 comparison lacks the twelve retained alternatives")
    f3_manifests = {}
    for name, record in comparison["representations"].items():
        directory = feature_bundle_directory(F3_ROOT / name)
        if directory.name != record["generation"]:
            raise ValueError("Accepted F3 active generation differs")
        f3_manifests[name] = _verify_payloads(directory, record["manifest_sha256"])
    paired = ("vocabulary.json", "states.parquet", "transitions.parquet",
              "state_coverage.parquet", "transition_coverage.parquet")
    for variant in ("F3-B1", "F3-B2", "F3-B3", "F3-B4"):
        first, second = [f3_manifests[name]["artifacts_sha256"] for name in (variant, variant + "-S")]
        if any(first[name] != second[name] for name in paired):
            raise ValueError("F3 sensitivity pair no longer has identical numerical and vocabulary payloads")
    _verify_payloads(ROOT / "data/processed/f4", LEGACY_F4)
    accounts = _accounts(locked, roster)
    assignments, discovery_keys, partition = _partition(output, accounts)
    if partition != F3_SPLIT:
        raise ValueError("F4 requires the accepted F3 partition")
    discovery = [a for a in accounts if a.key in discovery_keys]
    folds = f4_data.make_folds(discovery)
    if [len(fold) for fold in folds] != [64, 64, 64] or set().union(*map(set, folds)) != discovery_keys:
        raise ValueError("Invalid grouped discovery folds")
    fold_pin = _write_result(output / "folds.json", {"internal_split_sha256": partition, "folds": folds})
    prior = cached_binding["accepted_family_sha256"] | {
        "F2_derivation": F2_DERIVATION_SHA256, "F3_frozen": F3_FROZEN, "F3_comparison": F3_COMPARISON,
        "game_stake": comparison["binding"]["preserved_reference_sha256"]["game_stake"], "legacy_F4": LEGACY_F4,
        **{name: row["manifest_sha256"] for name, row in comparison["representations"].items()},
    }
    binding = {
        "version": VERSION, "common_generation": {"id": common.manifest["generation_id"], "sha256": COMMON_SHA256},
        "locked_split_sha256": SPLIT_SHA256, "training_roster_sha256": ROSTER_SHA256,
        "internal_split_sha256": partition, "folds_sha256": fold_pin, "fx_snapshot_sha256": fx.fingerprint,
        "ordered_training_source_sha256": cached_binding["ordered_training_source_sha256"],
        "preserved_reference_sha256": prior,
    }
    return identity, locked, common, fx, accounts, assignments, folds, binding


def _sources():
    features = ROOT / "src/gambling_research/features"
    paths = [
        Path(__file__).resolve(), CONTRACT, EDA_PATH, FX_PATH, VALIDATION_PATH,
        ROOT / "pyproject.toml", ROOT / "requirements-research.txt",
        *(ROOT / f"audit/{name}.py" for name in (
            "common_session_pilot", "f0_session_pilot", "f2_session_pilot", "f3_session_pilot", "game_stake_pilot")),
        *(features / f"{name}.py" for name in (
            "f4_data", "f4_features", "f4_sampling", "f4_models", "f4_pilot", "f4_session_data", "f4_session_fit",
            "f4_session_matrices", "f4_session_analysis", "fixed_fx", "f2_session_signals",
            "common_data", "common_parquet", "common_split", "family_publication", "publication", "extraction")),
        *(ROOT / f"src/gambling_research/{name}.py" for name in (
            "loader", "normalization", "validation", "identity", "eda/coverage", "eda/sessions")),
        *(ROOT / "data/raw" / package / "README.md" for package in ("p1", "p2")),
    ]
    return {str(path.relative_to(ROOT)): file_sha256(path) for path in paths}


def _fit_sources(output, current):
    path = output / "source_fingerprints.json"
    if not path.exists():
        return current
    previous = _read(path)
    if previous == current:
        return previous
    receipt = _read(output / "checkpoint_compatibility.json")
    changed = {
        "audit/f4_session_pilot.py", "src/gambling_research/features/f4_session_analysis.py",
    }
    if (receipt["scope"] != "frozen application JSON round-count serialization"
            or set(previous) != set(current)
            or {name for name in current if previous[name] != current[name]} != changed
            or receipt["fit_source_fingerprints_sha256"] != _digest(previous)
            or receipt["publication_source_fingerprints_sha256"] != _digest(current)):
        raise ValueError("Checkpoint source changes exceed the verified F4 application correction")
    for name in sorted(changed):
        _assert_digest(output / "prepublication_sources" / Path(name).name, previous[name])
    for name in ("discovery_comparison", "freeze_summary"):
        _assert_digest(output / f"{name}.json", receipt[f"{name}_sha256"])
    return previous


def _runtime():
    common = dict(line.split("==") for line in (ROOT / "requirements-research.txt").read_text().splitlines()
                  if line and not line.startswith("#"))
    expected = common | PINS
    verified = {name: version(name) for name in expected}
    if verified != expected or platform.python_version() != "3.12.16":
        raise ValueError("Use the isolated Python 3.12.16 environment with pinned dependencies")
    kernel = f4_models._accelerator()
    if kernel is None:
        raise ValueError("Pinned compiled F4 kernels are required")
    result = f4_models.fit_candidate("hmm", 2, np.random.default_rng(47).normal(size=(120, 3)),
                                     (40, 40, 40), 47, max_iter=10)
    if result.train_log_likelihood is None or not np.isfinite(result.train_log_likelihood):
        raise ValueError("Compiled HMM smoke fit failed")
    return {"python": platform.python_version(), "packages": verified, "compiled_backend": result.backend,
            "compiled_kernel_sha256": file_sha256(Path(kernel.__file__))}


def _load(accounts, identity, locked, common, fx):
    by_account = {name: _by_account(common.tables[name]) for name in ("sessions", "gaming_blocks")}
    players = {row["player_id"]: row for row in common.tables["players"].to_pylist()}
    validation, eda = ValidationConfig.load(VALIDATION_PATH), EDAConfig.load(EDA_PATH)
    result = []
    for account in accounts:
        key = account.key
        view, _, _ = _load_training_view(locked, key, identity, validation, eda)
        player = players[key]
        if (len(view.events), len(view.rounds)) != (player["source_event_count"], player["eligible_round_count"]):
            raise ValueError("Admitted event and round counts differ from the common Training generation")
        result.append(emissions.prepare_account(
            view, key, account.stratum, by_account["sessions"][key], by_account["gaming_blocks"][key], fx,
        ))
    return tuple(result)


def _split(population, validation_keys):
    val = set(validation_keys)
    fit = tuple(account for account in population if account.key not in val)
    held = tuple(account for account in population if account.key in val)
    if {account.key for account in held} != val:
        raise ValueError("Fold validation accounts must be a subset of discovery")
    return fit, held


def _batch(accounts, refs, policy, monetary):
    return emissions.build_batch(accounts, refs, policy=policy, monetary=monetary)


def _population_inputs(fit, held, policy):
    native, eur = [emissions.fit_references(fit, monetary) for monetary in ("native", "eur")]
    for monetary, refs in (("native", native), ("eur", eur)):
        train, train_sessions = _batch(fit, refs, policy, monetary)
        val, _ = _batch(held, refs, policy, monetary)
        yield "natural-" + monetary, refs, train, val, train_sessions, None
    match_refs, reference_evidence = fitting.matched_references(fit)
    monetary_order = ("native", "eur")
    train_matches = fitting.match_batches(*[
        _batch(fit, match_refs[monetary], policy, monetary)[0] for monetary in monetary_order
    ])
    val_matches = fitting.match_batches(*[
        _batch(held, match_refs[monetary], policy, monetary)[0] for monetary in monetary_order
    ])
    for index, monetary in enumerate(monetary_order):
        yield ("matched-" + monetary, match_refs[monetary], train_matches[index], val_matches[index], None,
               {"fit": train_matches[2], "validation": val_matches[2], "reference_evidence": reference_evidence})


def _structure(batch):
    totals = f4_data.coverage_summary(batch)
    fields = ("compatible_pairs", "game_switches", "game_boundaries", "policy_fragments",
              "valid_fragments", "missing_emission_boundaries", "unusable_fx_rounds")
    for name in fields:
        totals["totals"][name] = sum(row.get(name, 0) for row in batch.coverage.values())
    return totals


def _preflight(output, discovery, folds, binding):
    path = output / "structural_preflight.json"
    if path.exists():
        report = _read(path)
        if report["binding"] != binding:
            raise ValueError("Preflight checkpoint binding differs")
        return report
    report = {"binding": binding, "partitions": {}}
    for name, keys in [(f"fold_{i}", keys) for i, keys in enumerate(folds, 1)] + [("final", ())]:
        fit, val = _split(discovery, keys)
        scope = {}
        for policy in ("A", "B"):
            if name == "final":
                inputs = (
                    ("natural-" + m, refs, *_batch(fit, refs, policy, m)[:1], None, None, None)
                    for m in ("native", "eur") for refs in [emissions.fit_references(fit, m)]
                )
            else:
                inputs = _population_inputs(fit, val, policy)
            for group, refs, train, held, _, match in inputs:
                monetary = group.split("-")[1]
                _, retained = f4_sampling.sample_fit_batch(train, fit)
                scope[policy + "-" + group] = {
                    "fitting_accounts": len(fit), "validation_accounts": len(val),
                    "supported_references": {key: str(value) for key, value in refs.items()},
                    "reference_account_support": (emissions.reference_support(fit, monetary) if match is None else
                                                  match["reference_evidence"]["reference_support"][monetary]),
                    "available_fit": _structure(train), "retention": retained,
                    "validation": _structure(held) if held is not None else None, "matching": match,
                }
        report["partitions"][name] = scope
    _write_result(path, report)
    return report


def _profile(output, discovery, binding, preflight, remaining):
    path = output / "resource_profile.json"
    if path.exists():
        report = _read(path)
        if report["binding"] != binding:
            raise ValueError("Profile checkpoint binding differs")
        if report["estimated_cpu_seconds"] >= remaining and not (output / "discovery_comparison.json").exists():
            # Resumed fits use the hard remaining-process budget. A full-run estimate is conservative.
            if not any(output.glob("fit-*/fold_*/*.json")):
                raise RuntimeError("Profile estimate exceeds the remaining approved CPU budget")
        return report
    sample = tuple(
        min((a for a in discovery if a.stratum == stratum),
            key=lambda a: (sha256(f"f4-profile-v1:{a.key}".encode()).digest(), a.key))
        for stratum in sorted({a.stratum for a in discovery})
    )
    jobs = {}
    cpu = 0.0
    for policy in ("A", "B"):
        for group, refs, train, _, _, _ in _population_inputs(sample, (), policy):
            prepared = fitting.prepare_fit(train, sample, refs, policy=policy, monetary=group.split("-")[1])
            size = sum(prepared.train.lengths)
            if not size:
                raise RuntimeError("The fixed discovery-only profile has no eligible emissions")
            phases = {}
            for kind in ("hmm", "gmm"):
                started = f4_pilot._measure()["cpu_seconds"]
                _, rows = f4_pilot._fit_starts(kind, 4, prepared.train, seeds=f4_pilot.SEEDS[:1], max_iter=10)
                duration = f4_pilot._measure()["cpu_seconds"] - started
                if rows[0]["train_log_likelihood"] is None:
                    raise RuntimeError("The discovery-only fit profile produced no finite objective")
                # Upper estimate: every planned start uses 150 iterations at K=4,
                # with additional allowance for validation scoring and overhead.
                candidate_rounds = [
                    f[f"{policy}-{group}"]["retention"]["totals"]["retained_rounds"]
                    for name, f in preflight["partitions"].items() if name != "final"
                ]
                prediction = duration / size * 15 * 16 * sum(candidate_rounds)
                if group.startswith("natural"):
                    final = preflight["partitions"]["final"][f"{policy}-{group}"]["retention"]["totals"]
                    prediction += duration / size * 15 * 5 * final["retained_rounds"]
                cpu += prediction
                phases[kind] = {"observed_cpu_seconds": duration, "projected_cpu_seconds": prediction, "start": rows[0]}
            jobs[f"{policy}-{group}"] = {"modeled_rounds": size, "jobs": phases}
    report = {"binding": binding, "discovery_accounts": len(sample),
              "profile_accounts_sha256": _digest([a.key for a in sample]), "jobs": jobs,
              "estimated_cpu_seconds": 1.35 * cpu + 120, **f4_pilot._measure()}
    _write_result(path, report)
    if report["estimated_cpu_seconds"] >= remaining:
        raise RuntimeError("Profile estimate exceeds the remaining approved CPU budget")
    return report


def _variant_inputs(policy, group):
    population, monetary = group.split("-")
    variant = f"F4-{policy}{1 if monetary == 'native' else 2}"
    return variant, population, monetary


def _models(fold, k):
    pair = tuple(fold["candidates"][f"{kind}_{k}"].get("winner_parameters") for kind in ("hmm", "gmm"))
    return tuple(f4_models.FrozenModel.from_dict(params) for params in pair) if all(pair) else None


def _compare_segmentation(validation_batches, fold_results):
    matched = {}
    for suffix in ("1", "2"):
        left, right = f"F4-A{suffix}", f"F4-B{suffix}"
        counts = {}
        for k in range(1, 5):
            first, second = _models(fold_results[left], k), _models(fold_results[right], k)
            counts[str(k)] = (
                compare_conditionals((validation_batches[left], *first), (validation_batches[right], *second),
                                     left_label=left, right_label=right)
                if first and second else {"reason": "one_or_both_policies_lack_a_usable_matched_pair"}
            )
        matched[f"{left}:{right}"] = counts
    return matched


def _discovery(output, discovery, folds, binding, preflight):
    path = output / "discovery_comparison.json"
    if path.exists():
        result = _read(path)
        if result["binding"] != binding:
            raise ValueError("Discovery comparison binding differs")
        for relative, digest in result["fold_checkpoints_sha256"].items():
            _assert_digest(output / relative, digest)
        return result

    natural, matched = ({variant: [] for variant in VARIANTS} for _ in range(2))
    segmentation = {}
    for i, keys in enumerate(folds, 1):
        fold_name = f"fold_{i}"
        fit, held = _split(discovery, keys)
        validation_batches, fold_results = {}, {}
        for policy in ("A", "B"):
            for group, refs, train, val, _, matching in _population_inputs(fit, held, policy):
                variant, population, monetary = _variant_inputs(policy, group)
                expected = preflight["partitions"][fold_name][f"{policy}-{group}"]["retention"]
                support = (emissions.reference_support(fit, monetary) if matching is None else
                           matching["reference_evidence"]["reference_support"][monetary])
                prepared = fitting.prepare_fit(train, fit, refs, policy=policy, monetary=monetary,
                                               reference_support=support)
                if prepared.evidence["sampling"]["selection_sha256"] != expected["selection_sha256"]:
                    raise ValueError("Candidate fitting sample differs from structural preflight")
                directory = output / f"fit-{variant}-{population}" / fold_name
                evidence = fitting.evaluate_fold(
                    directory, fold_name, prepared, val,
                    binding | {"variant": variant, "population": population, "matching": matching},
                )
                target = natural if population == "natural" else matched
                target[variant].append(evidence)
                if target is natural:
                    validation_batches[variant], fold_results[variant] = (
                        f4_data.apply_scaler(val, prepared.scaler) if prepared.scaler is not None else val, evidence,
                    )
                print(f"Completed {variant} {population} {fold_name}", flush=True)
        for left, right in (("F4-A1", "F4-A2"), ("F4-B1", "F4-B2")):
            a, b = matched[left][-1]["fit"], matched[right][-1]["fit"]
            if a["sample_identities_sha256"] != b["sample_identities_sha256"]:
                raise ValueError("Matched monetary candidate inputs do not share an exact sample")
        segmentation[fold_name] = _compare_segmentation(validation_batches, fold_results)
        _write_result(output / f"{fold_name}_matched_segmentation.json", segmentation[fold_name])
    currency = {
        f"policy_{policy}": common_state_count_comparison(matched[f"F4-{policy}1"], matched[f"F4-{policy}2"])
        for policy in ("A", "B")
    }
    summaries = {}
    for scope, variants in (("natural", natural), ("matched_monetary_refits", matched)):
        for variant, evidence in variants.items():
            candidates, selection = fitting.choose_discovery(evidence)
            summaries.setdefault(scope, {})[variant] = {"candidates": candidates, "selection": selection}
    checkpoints = {
        str(path.relative_to(output)): file_sha256(path)
        for path in sorted(output.glob("fit-*/fold_*/*.json"))
    }
    result = {"binding": binding, **summaries, "matched_currency_gains_by_common_state_count": currency,
              "matched_segmentation_gains_by_fold_and_common_state_count": segmentation,
              "fold_checkpoints_sha256": checkpoints}
    _write_result(path, result)
    return result


def _freeze(output, discovery, binding, comparison, preflight):
    path = output / "freeze_summary.json"
    comparison_pin = file_sha256(output / "discovery_comparison.json")
    final_binding = binding | {"discovery_comparison_sha256": comparison_pin}
    result = {"binding": final_binding, "variants": {}}
    for variant, (policy, monetary) in VARIANTS.items():
        selection = comparison["natural"][variant]["selection"]
        states = selection["selected_states"]
        status = {"selection": selection, "status": "inconclusive", "reason": selection["reason"]}
        if states is not None:
            directory = output / f"fit-{variant}-natural" / "final"
            refs = emissions.fit_references(discovery, monetary)
            batch, _ = _batch(discovery, refs, policy, monetary)
            prepared = fitting.prepare_fit(batch, discovery, refs, policy=policy, monetary=monetary,
                                           reference_support=emissions.reference_support(discovery, monetary))
            expected = preflight["partitions"]["final"][f"{policy}-natural-{monetary}"]["retention"]
            if prepared.evidence["sampling"]["selection_sha256"] != expected["selection_sha256"]:
                raise ValueError("Final fitting sample differs from structural preflight")
            response = fitting.refit(directory, prepared, states, final_binding | {"variant": variant})
            status.update(status=response["status"], reason=response["reason"])
            if response["status"] == "frozen":
                status.update(frozen_sha256=response["frozen_sha256"],
                              frozen_path=str((directory / "frozen_models.json").relative_to(output)),
                              fit_sample_sha256=response["fit"]["sample_identities_sha256"])
            else:
                status["refit_reasons_by_family"] = {kind: record["reasons"]
                                                     for kind, record in response["models"].items()}
            status["refit_evidence_sha256"] = file_sha256(directory / "completed.json")
        result["variants"][variant] = status
        print(f"{variant} {status['status']} ({status['reason']})", flush=True)
    _write_result(path, result)
    return result


def _coverage(batch, session_coverage, common, assignments, game):
    links = [row for row in common.tables["session_links"].to_pylist() if row["structurally_eligible"]]
    owner = {row["session_id"]: row["player_id"] for row in common.tables["sessions"].to_pylist()}
    ready = {key for key, row in session_coverage.items() if row["modeled_rounds"]}
    actual = _structure(batch)["totals"]
    expected = (EXPECTED_ROUNDS, EXPECTED_ROWS["gaming_blocks"], game["overall"]["adjacent_pairs"],
                game["overall"]["game_changes"])
    if tuple(actual[field] for field in ("eligible_rounds", "source_blocks", "compatible_pairs", "game_switches")) != expected:
        raise ValueError("F4 coverage differs from authenticated common and game-aware topology")
    for funding, ref in game["funding"].items():
        rows = [row["by_funding"][funding] for row in batch.coverage.values()]
        if (sum(row["compatible_pairs"] for row in rows), sum(row["game_switches"] for row in rows)) != (
                ref["adjacent_pairs"], ref["game_changes"]):
            raise ValueError("F4 funding topology differs from the game-aware reference")
    if len(owner) != EXPECTED_ROWS["sessions"] or set(owner) != set(session_coverage) or len(links) != EXPECTED_TRANSITIONS:
        raise ValueError("F4 structure does not span all ordered common observations")
    if sum(row["eligible_rounds"] == 0 for row in session_coverage.values()) != EXPECTED_FINANCIAL_ONLY:
        raise ValueError("F4 financial-only coverage differs from common")
    result = {}
    for scope in ("discovery", "application", "all"):
        keys = {key for key, p in assignments.items() if scope == "all" or p == scope}
        selected = {sid: row for sid, row in session_coverage.items() if owner[sid] in keys}
        cov = {key: row for key, row in batch.coverage.items() if key in keys}
        scope_batch = f4_data.Batch((), cov, batch.signals)
        stats = _structure(scope_batch)
        rows = [link for link in links if link["player_id"] in keys]
        stats.update(sessions=len(selected), scoreable_sessions=len(selected.keys() & ready), adjacent_links=len(rows),
                     scoreable_links=sum(link["from_session_id"] in ready and link["to_session_id"] in ready
                                         for link in rows))
        result[scope] = stats
    return result


def _publish(output, common, variant, configuration, provenance, frozen, status, analysis, specs, tables):
    directory = output / variant
    document = {
        "analysis.json": analysis,
        "legacy_mapping.json": matrices.legacy_mapping(frozen["selected_states"]),
        "frozen_models.json": frozen,
        "transformations.json": frozen["transform"],
    }
    metadata = provenance | {"family": variant, "family_version": VERSION, "configuration": configuration,
                             "fitted_artifact_dependencies": {
                                 **provenance["fitted_artifact_dependencies"],
                                 "frozen_model": status["frozen_sha256"],
                                 "fit_sample": status["fit_sample_sha256"],
                                 "refit_evidence": status["refit_evidence_sha256"],
                             }}
    if not (directory / ".current").exists():
        publish_family(directory, common, specs, tables, metadata=metadata, documents=document)
    loaded = read_family(directory, common, specs)
    if any(loaded.documents[name] != json.loads(_json_bytes(value)) for name, value in document.items()):
        raise ValueError("Published F4 documents differ from the authenticated application evidence")
    if any(not loaded.tables[name].equals(table) for name, table in tables.items()):
        raise ValueError("Published F4 payload differs from the reconstructed table")
    if loaded.tables["states"].num_rows != EXPECTED_ROWS["sessions"] or loaded.tables["transitions"].num_rows != EXPECTED_TRANSITIONS:
        raise ValueError("Published F4 row counts differ from the common keys")
    if _digest(loaded.documents["frozen_models.json"]) != status["frozen_sha256"]:
        raise ValueError("Published F4 model payload differs from the authenticated freeze")
    return {"generation": loaded.directory.name, "manifest_sha256": file_sha256(loaded.directory / "provenance.json"),
            "predictors": len(specs["states"][1]), "artifact_bytes": {
                path.name: path.stat().st_size for path in sorted(loaded.directory.iterdir())}}


def _apply(output, common, discovery, application, assignments, freeze, binding, sources):
    pairs, predictions = {}, {}
    population = discovery + application
    game = _read(COMMON_ROOT / "game-stake-v1/reconciliation.json")
    results = {"binding": binding, "variants": {}}
    for variant, (policy, monetary) in VARIANTS.items():
        status = freeze["variants"][variant]
        configuration = {"sequence_policy": policy, "monetary_policy": monetary,
                         "signal_clock": "eligible_round", "warmup_rounds": 1,
                         "minimum_modeled_emissions": f4_data.MIN_MODELED_ROUNDS}
        frozen = hmm = None
        if status["status"] == "frozen":
            frozen = fitting.read_frozen(output / status["frozen_path"], status["frozen_sha256"])
            hmm, gmm, refs, scaler = fitting.decode_frozen(frozen)
        else:
            refs = emissions.fit_references(discovery, monetary)
        batch, per_session = _batch(population, refs, policy, monetary)
        structure = _coverage(batch, per_session, common, assignments, game)
        structural_path = output / f"{variant}-coverage.json"
        structural_pin = _write_result(structural_path, {
            "configuration": configuration, "binding": binding, "structural": structure,
            "accounts": batch.coverage, "sessions": per_session,
        })
        record = {"configuration": configuration, "status": status, "structural": structure,
                  "structural_evidence_sha256": structural_pin}
        if hmm is not None:
            scaled = f4_data.apply_scaler(batch, scaler)
            inference = f4_models.score_model(hmm, scaled.X, scaled.lengths)
            mixture = f4_models.score_model(gmm, scaled.X, scaled.lengths)
            analytics = frozen_analysis(scaled, hmm, gmm, inference, mixture, scaler, refs, assignments)
            record["model_analysis"] = analytics
            # Store partition-level matched evidence on genuine model sequences.
            for scope in ("discovery", "application"):
                sub = f4_data.Batch(tuple(seq for seq in scaled.sequences if assignments[seq.key] == scope),
                                    {}, scaled.signals)
                pairs[variant, scope] = (sub, hmm, gmm)
            specs, tables = matrices.build_matrices(
                common, batch, inference, frozen["selected_states"], per_session, status["frozen_sha256"],
            )
            readiness = matrices.analyze_variant(tables, assignments)
            record["readiness"] = {scope: {
                matrix: {field: table[field] for field in ("rows", "scoreable_rows", "scoreable_accounts")
                         if field in table}
                for matrix, table in report.items()
            } for scope, report in readiness["partitions"].items()}
            metadata = {
                "training_roster_sha256": ROSTER_SHA256, "fx_snapshot_sha256": FX_SHA256,
                "source_fingerprints": sources, "preserved_reference_sha256": binding["preserved_reference_sha256"],
                "fitted_artifact_dependencies": {
                    "internal_partition": F3_SPLIT, "discovery_folds": binding["folds_sha256"],
                    "discovery_comparison": freeze["binding"]["discovery_comparison_sha256"],
                    "structural_evidence": structural_pin,
                    "dependency_environment": binding["dependency_environment_sha256"],
                    "fitting_source_fingerprints": binding["source_fingerprints_sha256"],
                    "publication_source_fingerprints": _digest(sources),
                },
            }
            compatibility = output / "checkpoint_compatibility.json"
            if compatibility.exists():
                metadata["fitted_artifact_dependencies"]["checkpoint_compatibility"] = file_sha256(compatibility)
            predictions[variant] = (specs, tables, frozen, metadata, readiness)
        results["variants"][variant] = record

    results["selected_model_matched_comparisons"] = comparisons = {}
    for left, right in (("F4-A1", "F4-A2"), ("F4-B1", "F4-B2"), ("F4-A1", "F4-B1"), ("F4-A2", "F4-B2")):
        comparisons[f"{left}:{right}"] = {scope: (
            compare_conditionals(pairs[left, scope], pairs[right, scope], left_label=left, right_label=right)
            if (left, scope) in pairs and (right, scope) in pairs else
            {"reason": "one_or_both_variants_inconclusive"}
        ) for scope in ("discovery", "application")}
    application_pin = _write_result(output / "application_comparison.json", results)
    publications = {}
    for variant, (specs, tables, frozen, metadata, readiness) in predictions.items():
        record = results["variants"][variant]
        metadata["fitted_artifact_dependencies"]["application_comparison"] = application_pin
        documents = {"structure": record["structural"], "frozen": record["model_analysis"], "readiness": readiness,
                     "matched_selected_model_comparisons": {
                         label: result for label, result in comparisons.items() if variant in label.split(":")
                     }}
        publications[variant] = _publish(
            output, common, variant, record["configuration"], metadata, frozen, record["status"], documents, specs, tables,
        )
        print(f"Published {variant} with {publications[variant]['predictors']} state and change predictors", flush=True)
    _write_result(output / "publication_summary.json", {"binding": binding, "application_sha256": application_pin,
                                                        "published": publications})
    return results


def _run(output, phase, budget):
    runtime = _runtime()
    environment = _write_result(output / "dependency_verification.json", runtime)
    identity, lock, common, fx, roster, assignments, folds, binding = _verified_inputs(output)
    sources = _sources()
    fit_sources = _fit_sources(output, sources)
    binding |= {"source_fingerprints_sha256": _digest(fit_sources), "dependency_environment_sha256": environment}
    _write_result(output / "source_fingerprints.json", fit_sources)
    _write_result(output / "publication_source_fingerprints.json", sources)
    discovery = _load((a for a in roster if assignments[a.key] == "discovery"), identity, lock, common, fx)
    preflight = _preflight(output, discovery, folds, binding)
    print("Completed discovery-only structural preflight", flush=True)
    if phase == "preflight":
        return
    profile = _profile(output, discovery, binding, preflight, budget - f4_pilot._measure()["cpu_seconds"])
    print(f"Profile estimates {profile['estimated_cpu_seconds']:.1f} CPU seconds under maximum iterations", flush=True)
    if phase == "profile":
        return
    comparison = _discovery(output, discovery, folds, binding, preflight)
    freeze = _freeze(output, discovery, binding, comparison, preflight)
    application = _load((a for a in roster if assignments[a.key] == "application"), identity, lock, common, fx)
    if (len(discovery), len(application), sum(a.source_event_count for a in discovery + application),
            sum(a.round_count for a in discovery + application)) != (192, 48, EXPECTED_EVENTS, EXPECTED_ROUNDS):
        raise ValueError("The loaded pilot differs from the accepted account and round counts")
    _apply(output, common, discovery, application, assignments, freeze, binding, sources)
    _verified_inputs(output)


def _set_limit(limit, requested):
    prior = [value for value in resource.getrlimit(limit) if value != resource.RLIM_INFINITY]
    value = min(requested, *prior) if prior else requested
    resource.setrlimit(limit, (value, value))


def run(output, phase):
    output = Path(output).resolve()
    if (output.parent != COMMON_ROOT.resolve() or not output.name.startswith("f4-session-")
            or pd.options.mode.string_storage != "python"):
        raise ValueError("Use a dedicated restricted session F4 output and the Python pandas string backend")
    output.mkdir(mode=0o700, exist_ok=True)
    if output.stat().st_mode & 0o077:
        raise ValueError("F4 output directory must grant access only to its owner")
    with _writer_lock(output):
        attempts = [_read(path) for path in sorted(output.glob("resources-attempt-*.json"))]
        remaining = floor(f4_pilot.MAX_CPU_SECONDS - sum(row["cpu_seconds"] for row in attempts))
        if remaining < 1:
            raise RuntimeError("The approved CPU limit is exhausted")
        started = monotonic()
        # The parent records usage even when the worker is interrupted or hits
        # a kernel limit. Checkpoints remain available after a partial attempt.
        pid = os.fork()
        if pid == 0:
            try:
                _set_limit(resource.RLIMIT_AS, f4_pilot.MAX_MEMORY_BYTES)
                _set_limit(resource.RLIMIT_CPU, remaining)
                _run(output, phase, remaining)
            except BaseException:
                import traceback
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        try:
            _, status, usage = os.wait4(pid, 0)
        except KeyboardInterrupt:
            os.kill(pid, 15)
            _, status, usage = os.wait4(pid, 0)
        result = {
            "phase": phase, "exit_code": os.waitstatus_to_exitcode(status),
            "cpu_seconds": usage.ru_utime + usage.ru_stime,
            "peak_rss_bytes": usage.ru_maxrss * 1024, "elapsed_seconds": monotonic() - started,
            "cpu_budget_at_start": remaining, "memory_limit_bytes": f4_pilot.MAX_MEMORY_BYTES,
        }
        _write_result(output / f"resources-attempt-{len(attempts) + 1:03}.json", result)
        print(json.dumps(result, sort_keys=True), flush=True)
        return 0 if result["exit_code"] == 0 else 1


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    parser.add_argument("--phase", choices=("preflight", "profile", "all"), default="all")
    args = parser.parse_args()
    with pd.option_context("mode.string_storage", "python"):
        return run(args.out, args.phase)


if __name__ == "__main__":
    raise SystemExit(main())
