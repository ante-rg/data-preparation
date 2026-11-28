"""Bounded descriptive F4 experiment on the frozen full-history panel."""

from __future__ import annotations

import argparse
import csv
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import PackageNotFoundError, version
from itertools import combinations
import json
from math import log, sqrt
from multiprocessing import get_context
from pathlib import Path
import platform
import resource
from statistics import fmean, median, stdev
import sys
from tempfile import TemporaryDirectory

import numpy as np

from ..config import ValidationConfig
from ..eda.config import EDAConfig
from ..eda.report import safe_target
from ..identity import EventIdentityRegistry
from . import f4_data, f4_models
from .publication import file_sha256


MAX_EMISSIONS = 200_000
MAX_MEMORY_BYTES = 2 * 1024**3
MAX_CPU_SECONDS = 2 * 60 * 60
MAX_ITERATIONS = 150
SEEDS = (47, 103, 211, 389, 701)
MODEL_GRID = (("hmm", 1), ("hmm", 2), ("hmm", 3), ("hmm", 4), ("gmm", 2), ("gmm", 3), ("gmm", 4))
MIN_USABLE_MULTISTATE = 3
MIN_POSTERIOR_MASS = 0.01
MIN_SUPPORT_ACCOUNTS = 10
MIN_DECODED_AGREEMENT = 0.80

SETTINGS = {
    "model_grid": MODEL_GRID,
    "seeds": SEEDS,
    "max_em_iterations": MAX_ITERATIONS,
    "min_usable_multistate_starts": MIN_USABLE_MULTISTATE,
    "min_validation_posterior_mass": MIN_POSTERIOR_MASS,
    "min_validation_support_accounts": MIN_SUPPORT_ACCOUNTS,
    "validation_account_contribution": "at least one decoded modeled round in the state",
    "min_median_aligned_pairwise_decoded_agreement": MIN_DECODED_AGREEMENT,
    "agreement_denominator": "validation modeled rounds, then median over aligned start pairs",
    "max_modeled_emissions_per_fit": MAX_EMISSIONS,
    "max_peak_rss_bytes": MAX_MEMORY_BYTES,
    "max_cpu_seconds": MAX_CPU_SECONDS,
    "matching_gmm_gain_gate": "paired mean account gain minus one standard error strictly positive",
}


@dataclass(frozen=True)
class FitPartition:
    """One prespecified fitting partition and its fit-only pre-centering batch."""

    name: str
    fit_accounts: tuple
    validation_accounts: tuple
    currency_scales: dict
    batch: object

    @property
    def modeled_rounds(self) -> int:
        return sum(self.batch.lengths)


def _json_write(path: Path, value) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def _csv_write(path: Path, columns, rows) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(columns)
        writer.writerows(rows)


def _progress(phase: str, **values) -> None:
    print(json.dumps({"f4_phase": phase, **values}, sort_keys=True), file=sys.stderr, flush=True)


def _model_name(kind: str, k: int) -> str:
    return f"{kind}_{k}"


def _se(value: list[float]) -> float | None:
    return stdev(value) / sqrt(len(value)) if len(value) >= 2 else None


def _mean_summary(scores: dict[str, dict]) -> dict:
    account_means = [row["log_likelihood_per_round"] for row in scores.values()]
    round_count = sum(row["modeled_rounds"] for row in scores.values())
    total = sum(row["log_likelihood"] for row in scores.values())
    return {
        "accounts": len(account_means),
        "modeled_rounds": round_count,
        "account_macro_log_likelihood_per_round": fmean(account_means) if account_means else None,
        "account_macro_standard_error": _se(account_means),
        "pooled_log_likelihood": total if round_count else None,
        "pooled_log_likelihood_per_round": total / round_count if round_count else None,
    }


def _partitions(discovery, sensitivity: bool, *, sample_fit_sequences=False) -> tuple[list[FitPartition], list[dict]]:
    """Compute all exact fit sizes before model fitting and discard batches if blocked."""
    by_key = {account.key: account for account in discovery}
    validation_folds = f4_data.make_folds(discovery)
    assigned = [key for fold in validation_folds for key in fold]
    if (len(validation_folds) != 3 or any(not fold for fold in validation_folds) or
            len(assigned) != len(by_key) or set(assigned) != set(by_key)):
        raise ValueError("F4 discovery folds must be a complete disjoint three-way partition")
    groups = []
    for number, keys in enumerate(validation_folds, 1):
        keys = set(keys)
        groups.append((f"fold_{number}", tuple(a for a in discovery if a.key not in keys),
                       tuple(a for a in discovery if a.key in keys)))
    groups.append(("final_discovery", tuple(discovery), ()))

    plans, details = [], []
    for name, fit_accounts, validation_accounts in groups:
        scales = f4_data.fit_currency_scales(fit_accounts)
        batch = f4_data.build_batch(fit_accounts, scales, sensitivity=sensitivity)
        unsampled_count = sum(batch.lengths)
        unsampled_coverage = f4_data.coverage_summary(batch)
        sampling = None
        if sample_fit_sequences:
            from .f4_sampling import sample_fit_batch

            batch, sampling = sample_fit_batch(batch, fit_accounts, limit=MAX_EMISSIONS)
        plan = FitPartition(name, fit_accounts, validation_accounts, scales, batch)
        count = plan.modeled_rounds
        details.append({
            "partition": name, "fit_accounts": len(fit_accounts), "validation_accounts": len(validation_accounts),
            "modeled_rounds": count, "sequence_count": len(batch.lengths),
            "unsampled_modeled_rounds": unsampled_count,
            "exceeds_unsampled_fit_cap": unsampled_count > MAX_EMISSIONS,
            "supported_currencies": sorted(scales), "exceeds_fit_cap": count > MAX_EMISSIONS,
            "coverage": unsampled_coverage if sampling is None else f4_data.coverage_summary(batch),
            "unsampled_coverage": unsampled_coverage, "sampling": sampling,
        })
        if count > MAX_EMISSIONS:
            plans.clear()
        if not any(row["exceeds_fit_cap"] for row in details):
            plans.append(plan)
    return plans, details


def _partition_rows(discovery, folds):
    locations = {key: number for number, fold in enumerate(folds, start=1) for key in fold}
    return ((account.key, locations[account.key], *account.stratum) for account in discovery)


def _account_scores(batch, inference) -> tuple[dict[str, dict], dict]:
    """Summarize likelihood and support without creating edges between fragments."""
    n_by_key = Counter()
    ll_by_key = Counter()
    assigned_keys = [set() for _ in range(inference.posterior.shape[1])]
    offset = 0
    for sequence, length, likelihood in zip(
        batch.sequences, batch.lengths, inference.sequence_log_likelihoods, strict=True,
    ):
        key = sequence.key
        stop = offset + length
        n_by_key[key] += length
        ll_by_key[key] += float(likelihood)
        for state in np.unique(inference.states[offset:stop]):
            assigned_keys[int(state)].add(key)
        offset = stop
    if offset != len(inference.states) or offset != len(inference.posterior) or not offset:
        raise ValueError("F4 score lengths do not match the inferred rows")
    scores = {
        key: {"modeled_rounds": count, "log_likelihood": ll_by_key[key],
              "log_likelihood_per_round": ll_by_key[key] / count}
        for key, count in n_by_key.items()
    }
    return scores, {
        "posterior_mass": [float(x) for x in inference.posterior.mean(axis=0)],
        "contributing_accounts": [len(keys) for keys in assigned_keys],
    }


def _seed_fit(kind: str, k: int, X: np.ndarray, lengths, seed: int, max_iter: int, *, emission_limit=MAX_EMISSIONS):
    if not 0 < len(X) <= emission_limit:
        raise ValueError("F4 fit has no modeled emissions or exceeds the approved cap")
    return f4_models.fit_candidate(kind, k, X, lengths, seed, max_iter=max_iter, emission_limit=emission_limit)


def _fit_starts(kind: str, k: int, batch, *, seeds: tuple[int, ...] | None = None, max_iter=MAX_ITERATIONS,
                emission_limit=MAX_EMISSIONS):
    if seeds is None:
        seeds = SEEDS[:1] if k == 1 else SEEDS
    if not 0 < sum(batch.lengths) <= emission_limit:
        raise ValueError("F4 fit has no modeled emissions or exceeds the approved cap")
    X = batch.X
    fitted, log_rows = [], []
    for seed in seeds:
        options = {} if emission_limit == MAX_EMISSIONS else {"emission_limit": emission_limit}
        fit = _seed_fit(kind, k, X, batch.lengths, seed, max_iter, **options)
        row = {
            "seed": seed, "backend": fit.backend, "iterations": fit.iterations, "usable": fit.usable,
            "reason": fit.reason, "train_log_likelihood": _finite_value(fit.train_log_likelihood),
            "train_log_likelihood_trace": [_finite_value(value) for value in fit.trace],
            "train_bic": None,
        }
        if fit.usable:
            if fit.model is None or row["train_log_likelihood"] is None:
                raise ValueError("Usable F4 fit lacks a finite final fitted objective")
            row["train_bic"] = fit.model.parameter_count * log(len(X)) - 2 * fit.train_log_likelihood
            fitted.append((seed, fit))
        log_rows.append(row)
    return fitted, log_rows


def _finite_value(value):
    return float(value) if value is not None and np.isfinite(value) else None


def _winner(fitted):
    seed, fit = max(fitted, key=lambda pair: (pair[1].train_log_likelihood, -pair[0]))
    return seed, f4_models.canonicalize_states(fit.model)


def _evaluate_candidate(kind, k, fit_batch, validation_batch) -> tuple[dict, dict]:
    """Run one fold candidate and score only fit-usable starts on validation."""
    if not sum(fit_batch.lengths) or not sum(validation_batch.lengths):
        return {"stable": False, "reasons": ["empty_fitting_or_validation_batch"], "starts": []}, {}
    fitted, starts = _fit_starts(kind, k, fit_batch)
    required = 1 if k == 1 else MIN_USABLE_MULTISTATE
    report = {"starts": starts, "fit_usable_starts": len(fitted), "required_usable_starts": required,
              "stable": False, "reasons": []}
    if len(fitted) < required:
        report["reasons"].append("insufficient_converged_starts")
    if not fitted:
        return report, {}

    seed, reference = _winner(fitted)
    report["winner_seed"] = seed
    report["winner_parameters"] = reference.to_dict()
    X = validation_batch.X
    decoded, all_means, support_by_seed = [], [], []
    winner_scores, winner_support = {}, None
    for start_seed, fit in fitted:
        aligned = reference if start_seed == seed else f4_models.permute_states(
            fit.model, f4_models.align_states(reference, fit.model),
        )
        inference = f4_models.score_model(aligned, X, validation_batch.lengths)
        scores, support = _account_scores(validation_batch, inference)
        all_means.append({"seed": start_seed, **_mean_summary(scores)})
        support_by_seed.append({"seed": start_seed, "aligned_parameters": aligned.to_dict(), **support})
        decoded.append((start_seed, inference.states))
        if start_seed == seed:
            winner_scores, winner_support = scores, support
    agreements = [{"seeds": [a, b], "agreement": float(np.mean(s == t))}
                  for (a, s), (b, t) in combinations(decoded, 2)]
    agreement = median(row["agreement"] for row in agreements) if agreements else None
    if k > 1 and (agreement is None or agreement < MIN_DECODED_AGREEMENT):
        report["reasons"].append("insufficient_aligned_decoded_agreement")
    if any(x < MIN_POSTERIOR_MASS for x in winner_support["posterior_mass"]):
        report["reasons"].append("insufficient_validation_posterior_mass")
    if any(x < MIN_SUPPORT_ACCOUNTS for x in winner_support["contributing_accounts"]):
        report["reasons"].append("insufficient_validation_account_support")
    report.update(
        stable=not report["reasons"], winner_support=winner_support,
        validation=_mean_summary(winner_scores), validation_by_start=all_means,
        validation_support_by_start=support_by_seed, pairwise_decoded_agreement=agreements,
        median_decoded_agreement=agreement,
    )
    return report, winner_scores


def _combine_scores(parts: list[dict]) -> dict:
    merged = {}
    for part in parts:
        if merged.keys() & part.keys():
            raise ValueError("F4 account appeared in multiple discovery validation folds")
        merged.update(part)
    return merged


def _paired_gain(hmm: dict, gmm: dict) -> dict | None:
    if not hmm or hmm.keys() != gmm.keys() or any(
        hmm[key]["modeled_rounds"] != gmm[key]["modeled_rounds"] for key in hmm
    ):
        return None
    differences = [hmm[k]["log_likelihood_per_round"] - gmm[k]["log_likelihood_per_round"] for k in hmm]
    average, se = fmean(differences), _se(differences)
    lower = average - se if se is not None else None
    return {"accounts": len(differences), "mean_paired_gain_per_round": average,
            "paired_standard_error": se, "gain_minus_one_se": lower, "passes": lower is not None and lower > 0}


def _choose(fold_reports: dict, validation_scores: dict) -> tuple[dict, dict]:
    candidates, merged = {}, {}
    for kind, k in MODEL_GRID:
        name = _model_name(kind, k)
        folds = fold_reports[name]
        scores = _combine_scores(validation_scores[name])
        merged[name] = scores
        stable = len(folds) == 3 and all(fold["stable"] for fold in folds)
        candidates[name] = {
            "stable": stable, "validation": _mean_summary(scores),
            "folds_with_defined_scores": sum(bool(part) for part in validation_scores[name]),
            "fold_winner_train_bic": [
                next((row["train_bic"] for row in f["starts"] if row["seed"] == f.get("winner_seed")), None)
                for f in folds
            ],
            "folds": folds,
        }
    for k in range(2, 5):
        name, other = _model_name("hmm", k), _model_name("gmm", k)
        candidates[name]["matched_gmm_gain"] = _paired_gain(merged[name], merged[other])

    stable_hmms = [k for k in range(1, 5) if candidates[_model_name("hmm", k)]["stable"]]
    selection = {"selected_states": None, "one_se_choice": None, "best_stable_states": None, "reason": None}
    if not stable_hmms:
        selection["reason"] = "no_stable_hmm"
        return candidates, selection
    summary = {k: candidates[_model_name("hmm", k)]["validation"] for k in stable_hmms}
    best = max(stable_hmms, key=lambda k: (summary[k]["account_macro_log_likelihood_per_round"], -k))
    cutoff = (summary[best]["account_macro_log_likelihood_per_round"] -
              summary[best]["account_macro_standard_error"])
    k = min(k for k in stable_hmms if summary[k]["account_macro_log_likelihood_per_round"] >= cutoff)
    selection.update(best_stable_states=best, one_se_choice=k, one_se_cutoff=cutoff)
    if k == 1:
        selection["reason"] = "one_state_within_one_se"
    elif not candidates[_model_name("gmm", k)]["stable"]:
        selection["reason"] = "matched_gmm_not_stable"
    else:
        gain = candidates[_model_name("hmm", k)]["matched_gmm_gain"]
        if gain is None or not gain["passes"]:
            selection["reason"] = "no_positive_paired_gain_after_one_se"
        else:
            selection.update(selected_states=k, reason="stable_temporal_gain")
    return candidates, selection


def _scaler_payload(scaler, currency_scales: dict, sensitivity: bool, signals) -> dict:
    return {
        "currency_scales": {currency: str(value) for currency, value in sorted(currency_scales.items())},
        "center": np.asarray(scaler.center).tolist(),
        "scale": np.asarray(scaler.scale).tolist(),
        "zero_iqr": np.asarray(scaler.zero_iqr, dtype=bool).tolist(),
        "signals": list(signals),
        "sensitivity": sensitivity,
    }


def _currency_scales(payload: dict) -> dict:
    from decimal import Decimal

    return {currency: Decimal(value) for currency, value in payload["currency_scales"].items()}


def _fold_fit(partitions, sensitivity: bool, stage: Path, performance: dict) -> tuple[dict, dict]:
    reports = {_model_name(kind, k): [] for kind, k in MODEL_GRID}
    scores = {name: [] for name in reports}
    transforms = {}
    performance["folds"] = {}
    for partition in partitions:
        cpu_start = _measure()["cpu_seconds"]
        scaler = f4_data.fit_scaler(partition.batch) if partition.modeled_rounds else None
        if scaler is None:
            train = validation = partition.batch
        else:
            train = f4_data.apply_scaler(partition.batch, scaler)
            validation = f4_data.apply_scaler(f4_data.build_batch(
                partition.validation_accounts, partition.currency_scales, sensitivity=sensitivity,
            ), scaler)
        transforms[partition.name] = {
            "transform": _scaler_payload(scaler, partition.currency_scales, sensitivity, train.signals)
            if scaler is not None else None,
            "validation_accounts": len(partition.validation_accounts),
            "validation_modeled_rounds": sum(validation.lengths),
            "validation_coverage": f4_data.coverage_summary(validation) if scaler is not None else None,
        }
        for kind, k in MODEL_GRID:
            name = _model_name(kind, k)
            report, values = _evaluate_candidate(kind, k, train, validation)
            reports[name].append({"fold": partition.name, **report})
            scores[name].append(values)
        _json_write(stage / f"discovery_{partition.name}_checkpoint.json", {
            "fold": partition.name,
            "candidates": {name: rows[-1] for name, rows in reports.items()},
            "transform_and_coverage": transforms[partition.name],
        })
        usage = _measure()
        performance["folds"][partition.name] = {
            "cpu_seconds": usage["cpu_seconds"] - cpu_start,
            "worker_peak_rss_bytes_so_far": usage["peak_rss_bytes"],
        }
        _progress("fold_completed", fold=partition.name, fit_rounds=sum(train.lengths),
                  validation_rounds=sum(validation.lengths),
                  stable_candidates=sum(reports[name][-1]["stable"] for name in reports),
                  **performance["folds"][partition.name])
    _json_write(stage / "discovery_transforms.json", transforms)
    _csv_write(stage / "discovery_account_scores.csv",
               ("candidate", "fold", "observation_id", "modeled_rounds", "log_likelihood", "log_likelihood_per_round"),
               ((name, f"fold_{fold}", key, value["modeled_rounds"], value["log_likelihood"],
                 value["log_likelihood_per_round"])
                for name, parts in scores.items() for fold, part in enumerate(parts, start=1)
                for key, value in sorted(part.items())))
    return _choose(reports, scores)


def _locked_profile(discovery, sensitivity: bool) -> dict:
    """Run a small, deterministic K=4 operation check, outside selection."""
    by_stratum = {}
    for account in discovery:
        by_stratum.setdefault(account.stratum, []).append(account)
    sample = tuple(
        min(accounts, key=lambda a: (sha256(f"f4-profile-v1:{a.key}".encode()).digest(), a.key))
        for _, accounts in sorted(by_stratum.items())
    )
    scales = f4_data.fit_currency_scales(sample)
    batch = f4_data.build_batch(sample, scales, sensitivity=sensitivity)
    if not sum(batch.lengths):
        return {"accounts": len(sample), "modeled_rounds": 0, "status": "empty_profile"}
    scaler = f4_data.fit_scaler(batch)
    batch = f4_data.apply_scaler(batch, scaler)
    checked = {}
    for kind in ("hmm", "gmm"):
        _, rows = _fit_starts(kind, 4, batch, seeds=SEEDS[:1], max_iter=10)
        checked[kind] = rows[0]
    status = "profiled" if all(job["train_log_likelihood"] is not None for job in checked.values()) else "failed_profile"
    return {"accounts": len(sample), "modeled_rounds": sum(batch.lengths),
            "status": status, "scope": "one fixed K=4 start for 10 iterations, outside selection",
            "subset_sha256": sha256("\n".join(sorted(a.key for a in sample)).encode()).hexdigest(),
            "jobs": checked}


def _refit(partition, k: int, sensitivity: bool, stage: Path) -> dict | None:
    scaler = f4_data.fit_scaler(partition.batch)
    batch = f4_data.apply_scaler(partition.batch, scaler)
    models, records = {}, {}
    for kind in ("hmm", "gmm"):
        fitted, log_rows = _fit_starts(kind, k, batch)
        records[kind] = {"usable_starts": len(fitted), "starts": log_rows}
        if len(fitted) >= MIN_USABLE_MULTISTATE:
            seed, models[kind] = _winner(fitted)
            records[kind]["winner_seed"] = seed
    _json_write(stage / "final_refit.json", records)
    if len(models) != 2:
        return None
    payload = {
        "hmm": models["hmm"].to_dict(), "gmm": models["gmm"].to_dict(),
        "transform": _scaler_payload(scaler, partition.currency_scales, sensitivity, batch.signals),
    }
    _json_write(stage / "frozen_models.json", payload)
    return payload


def _apply(panel, stage: Path, validation, eda, identity) -> dict:
    """Score application from the serialized, immutable model and transform."""
    from .f4_features import write_features

    frozen_path = stage / "frozen_models.json"
    frozen_sha = file_sha256(frozen_path)
    payload = json.loads(frozen_path.read_text(encoding="utf-8"))
    params = payload["transform"]
    scaler = f4_data.Scaler(np.asarray(params["center"]), np.asarray(params["scale"]),
                            np.asarray(params["zero_iqr"], dtype=bool))
    application = f4_data.load_sequences(panel.application, validation, eda, identity)
    batch = f4_data.apply_scaler(f4_data.build_batch(
        application, _currency_scales(params), sensitivity=params["sensitivity"],
    ), scaler)
    if list(batch.signals) != params["signals"]:
        raise ValueError("F4 application signals differ from the frozen transform")
    coverage = f4_data.coverage_summary(batch)
    _json_write(stage / "application_coverage.json", batch.coverage)
    models = {kind: f4_models.FrozenModel.from_dict(payload[kind]) for kind in ("hmm", "gmm")}
    if not sum(batch.lengths):
        blank = f4_models.Inference(np.empty(0), np.empty((0, models["hmm"].k)), np.empty(0, dtype=int))
        write_features(stage, application, batch, blank, models["hmm"])
        if file_sha256(frozen_path) != frozen_sha:
            raise ValueError("F4 frozen artifacts changed during application scoring")
        return {**coverage, "status": "empty_application", "frozen_sha256": frozen_sha}

    X = batch.X
    hmm_inference = f4_models.score_model(models["hmm"], X, batch.lengths)
    gmm_inference = f4_models.score_model(models["gmm"], X, batch.lengths)
    hmm_scores, state_support = _account_scores(batch, hmm_inference)
    gmm_scores, _ = _account_scores(batch, gmm_inference)
    write_features(stage, application, batch, hmm_inference, models["hmm"])
    _csv_write(stage / "application_account_scores.csv",
               ("candidate", "observation_id", "modeled_rounds", "log_likelihood", "log_likelihood_per_round"),
               ((kind, key, value["modeled_rounds"], value["log_likelihood"], value["log_likelihood_per_round"])
                for kind, scores in (("hmm", hmm_scores), ("gmm", gmm_scores))
                for key, value in sorted(scores.items())))
    if file_sha256(frozen_path) != frozen_sha:
        raise ValueError("F4 frozen artifacts changed during application scoring")
    return {
        **coverage, "status": "scored", "frozen_sha256": frozen_sha,
        "hmm": _mean_summary(hmm_scores), "gmm": _mean_summary(gmm_scores),
        "paired_gain": _paired_gain(hmm_scores, gmm_scores), "hmm_state_support": state_support,
    }


def _read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _baseline_unchanged(baseline: Path, original: str) -> None:
    manifest = baseline / "provenance.json"
    if file_sha256(manifest) != original:
        raise ValueError("F4 frozen input manifest changed during the run")
    for name, digest in _read_json(manifest)["artifacts_sha256"].items():
        if Path(name).name != name or file_sha256(baseline / name) != digest:
            raise ValueError("F4 frozen reference artifact changed during the run")


def _source_hashes():
    root = Path(__file__).parents[1]
    return {path.relative_to(root).as_posix(): file_sha256(path)
            for path in sorted(root.rglob("*.py"))}


def _runtime():
    versions = {}
    for name in ("numpy", "pandas", "scipy", "scikit-learn", "hmmlearn"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = None
    return {"python": platform.python_version(), "packages": versions}


def _measure():
    usage = resource.getrusage(resource.RUSAGE_SELF)
    return {"cpu_seconds": usage.ru_utime + usage.ru_stime,
            "peak_rss_bytes": usage.ru_maxrss * 1024}


def _run(raw_root, baseline, stage, identity_file, validation, eda, *,
         preflight_only=False, sensitivity=False, sample_fit_sequences=False):
    source_hashes = _source_hashes()
    baseline_hash = file_sha256(baseline / "provenance.json")
    panel = f4_data.read_panel(raw_root, baseline, validation, eda)
    _csv_write(stage / "observation_index.csv",
               ("observation_id", "split", "source_package", "size_band", "currency", "session_gap_minutes"),
               ((ref.key, ref.split, *ref.stratum, ref.index["currency"], 30)
                for ref in (*panel.discovery, *panel.application)))
    performance = {}
    with EventIdentityRegistry(identity_file) as identity:
        discovery = f4_data.load_sequences(panel.discovery, validation, eda, identity)
        folds = f4_data.make_folds(discovery)
        _csv_write(stage / "discovery_folds.csv", ("observation_id", "fold", "source_package", "size_band"),
                   _partition_rows(discovery, folds))
        plans, details = _partitions(discovery, sensitivity, sample_fit_sequences=sample_fit_sequences)
        _json_write(stage / "fit_preflight.json", details)
        blocked = any(row["exceeds_fit_cap"] for row in details)
        summary = {
            "scope": "descriptive, frozen full-history 30-minute F4 panel",
            "sensitivity": sensitivity, "settings": SETTINGS,
            "planned_discovery_accounts": len(panel.discovery),
            "planned_application_accounts": len(panel.application),
            "max_unsampled_fit_emissions": max(row["unsampled_modeled_rounds"] for row in details),
            "max_planned_fit_emissions": max(row["modeled_rounds"] for row in details),
            "status": "blocked_emission_limit" if blocked else "preflight_verified_pending_fit",
            "subsampling_authorized": sample_fit_sequences,
            "subsampling_used": any(row["modeled_rounds"] < row["unsampled_modeled_rounds"] for row in details),
            "fit_executed": False, "application": None, "selection": None,
        }
        _progress("preflight", maximum_fit_rounds=summary["max_planned_fit_emissions"],
                  maximum_unsampled_rounds=summary["max_unsampled_fit_emissions"],
                  status=summary["status"])
        if not blocked and not preflight_only:
            before = _measure()["cpu_seconds"]
            summary["profile"] = _locked_profile(discovery, sensitivity)
            profile_usage = _measure()
            performance["profile"] = {**profile_usage, "cpu_seconds": profile_usage["cpu_seconds"] - before}
            _progress("profile_completed", status=summary["profile"]["status"],
                      modeled_rounds=summary["profile"]["modeled_rounds"],
                      cpu_seconds=performance["profile"]["cpu_seconds"])
            if summary["profile"]["status"] != "profiled":
                summary["status"] = "blocked_profile"
            else:
                candidates, selection = _fold_fit(plans[:-1], sensitivity, stage, performance)
                summary.update(selection=selection, fit_executed=True)
                _json_write(stage / "discovery_comparison.json", candidates)
                k = selection["selected_states"]
                _progress("discovery_completed", reason=selection["reason"], selected_states=k)
                if k is None:
                    summary["status"] = "inconclusive_discovery"
                elif _refit(plans[-1], k, sensitivity, stage) is None:
                    summary.update(status="inconclusive_final_refit")
                    selection.update(selected_states=None, reason="final_refit_has_insufficient_converged_starts")
                else:
                    _progress("models_frozen", selected_states=k)
                    summary.update(status="selected_and_frozen", application=_apply(panel, stage, validation, eda, identity))
                    _progress("application_completed", status=summary["application"]["status"])

    _baseline_unchanged(baseline, baseline_hash)
    if source_hashes != _source_hashes():
        raise ValueError("F4 implementation changed during the run")
    _json_write(stage / "summary.json", summary)
    runtime = _measure()
    if runtime["cpu_seconds"] > MAX_CPU_SECONDS or runtime["peak_rss_bytes"] > MAX_MEMORY_BYTES:
        raise ValueError("F4 execution exceeded the approved resource limits")
    _json_write(stage / "provenance.json", {
        "schema_version": 1, "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "runtime_versions": _runtime(), "performance": {**runtime, **performance},
        "baseline_provenance_sha256": baseline_hash, "source_code_sha256": source_hashes,
        "artifacts_sha256": {path.name: file_sha256(path) for path in sorted(stage.iterdir())},
    })
    return summary


def _check_output(out: Path, raw_root: Path, baseline: Path):
    for protected in (raw_root, baseline, Path("data/processed/f3_v2"), Path("data/processed/f3_v2_profile"),
                      Path("data/processed/features"), Path("reports"), Path("audit")):
        safe_target(out, protected)
    if out.exists() or out.is_symlink():
        raise ValueError("F4 destination must be a new directory")


def _set_process_limits():
    for field, requested in ((resource.RLIMIT_AS, MAX_MEMORY_BYTES), (resource.RLIMIT_CPU, MAX_CPU_SECONDS)):
        soft, hard = resource.getrlimit(field)
        ceilings = [value for value in (soft, hard, requested) if value != resource.RLIM_INFINITY]
        new_limit = min(ceilings)
        resource.setrlimit(field, (new_limit, new_limit))


def _worker(stage, failure_file, raw_root, baseline, identity_file, validation, eda, options):
    try:
        _set_process_limits()
        _run(raw_root, baseline, stage, identity_file, validation, eda, **options)
    except (ValueError, OSError, RuntimeError, ImportError, MemoryError) as exc:
        # Keep account-level source values out of the public CLI and interrupted runs.
        failure_file.write_text(type(exc).__name__, encoding="utf-8")
        raise SystemExit(1) from None


@contextmanager
def _managed_worker(*args):
    worker = get_context("fork").Process(target=_worker, args=args)
    worker.start()
    try:
        yield worker
    finally:
        if worker.is_alive():
            worker.kill()
            worker.join()
        worker.close()


def run_pilot(raw_root: Path, baseline: Path, out: Path, validation, eda, *,
              preflight_only=False, sensitivity=False, sample_fit_sequences=False) -> dict:
    """Execute the isolated experiment and publish one coherent generation."""
    _check_output(out, raw_root, baseline)
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".f4-pilot-", dir=out.parent) as directory:
        scratch = Path(directory)
        stage, failure_file = scratch / "bundle", scratch / "failure.txt"
        stage.mkdir()
        options = {"preflight_only": preflight_only, "sensitivity": sensitivity,
                   "sample_fit_sequences": sample_fit_sequences}
        with _managed_worker(stage, failure_file, raw_root, baseline, scratch / "identity.sqlite3",
                             validation, eda, options) as worker:
            worker.join()
            if worker.exitcode:
                detail = failure_file.read_text() if failure_file.is_file() else f"exit status {worker.exitcode}"
                raise ValueError(f"F4 bounded run failed in isolated worker ({detail})")
        result = _read_json(stage / "summary.json")
        _check_output(out, raw_root, baseline)
        stage.rename(out)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--baseline", type=Path, default=Path("data/processed/f3_pilot"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--validation-config", type=Path, default=Path("config/validation_v4.toml"))
    parser.add_argument("--eda-config", type=Path, default=Path("config/eda_v4.toml"))
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--sensitivity", action="store_true", help="prepare the prespecified additional stake-change signal")
    parser.add_argument("--sample-whole-fit-sequences", action="store_true",
                        help="apply the approved deterministic whole-sequence fit sample")
    args = parser.parse_args()
    try:
        summary = run_pilot(args.raw_root, args.baseline, args.out,
                            ValidationConfig.load(args.validation_config), EDAConfig.load(args.eda_config),
                            preflight_only=args.preflight_only, sensitivity=args.sensitivity,
                            sample_fit_sequences=args.sample_whole_fit_sequences)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps({key: summary[key] for key in ("status", "max_planned_fit_emissions", "fit_executed")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
