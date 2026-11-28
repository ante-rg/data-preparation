"""Fit session F4 with legacy gates and recoverable candidate checkpoints."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import process_time

import numpy as np

from . import f4_data, f4_models, f4_pilot, f4_sampling


SESSION_MODEL_GRID = (f4_pilot.MODEL_GRID[0], ("gmm", 1), *f4_pilot.MODEL_GRID[1:])


@dataclass(frozen=True, slots=True)
class PreparedFit:
    train: f4_data.Batch
    scaler: f4_data.Scaler | None
    evidence: dict


def _json_bytes(value):
    return (json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")


def _digest(value):
    return sha256(_json_bytes(value)).hexdigest()


def _matrix_digest(matrix, dtype):
    data = np.ascontiguousarray(matrix, dtype=dtype)
    return sha256(data).hexdigest()


def _sequence_identity(sequence):
    positions = np.asarray(sequence.source_positions)
    if (positions.ndim != 1 or len(positions) != len(sequence.X) or not len(positions)
            or not np.issubdtype(positions.dtype, np.integer) or positions[0] < 0
            or not np.all(positions[1:] > positions[:-1])):
        raise ValueError("F4 sequence source positions must strictly increase and align with emissions")
    return (sequence.key, sequence.session_id, sequence.block_id, sequence.funding,
            int(positions[0]), int(positions[-1]), len(positions), _matrix_digest(positions, "<i8"))


def _sequence_identities(batch):
    identities = [_sequence_identity(sequence) for sequence in batch.sequences]
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate F4 source sequence identity")
    return identities


def matched_references(accounts):
    """Estimate native and EUR references on the same authorized fitting account pool."""
    from .f4_session_data import fit_references, reference_support

    native = fit_references(accounts, "native")
    shared = tuple(account for account in accounts
                   if account.currency in native and account.fx_currency_status == "converted")
    references = {monetary: fit_references(shared, monetary) for monetary in ("native", "eur")}
    return references, {
        "accounts": [account.key for account in shared],
        "accounts_sha256": _digest([account.key for account in shared]),
        "reference_support": {monetary: reference_support(shared, monetary) for monetary in references},
    }


def match_batches(left, right):
    """Intersect complete equivalent sequences without changing either sequence topology."""
    left_ids, right_ids = _sequence_identities(left), _sequence_identities(right)
    if set(left.coverage) != set(right.coverage) or left.signals != right.signals:
        raise ValueError("Matched monetary batches must declare the same accounts and emission definitions")
    common = set(left_ids) & set(right_ids)
    ordered = [key for key in left_ids if key in common]
    if ordered != [key for key in right_ids if key in common]:
        raise ValueError("Common F4 sequences disagree on source order")
    left_sequences = tuple(sequence for key, sequence in zip(left_ids, left.sequences, strict=True) if key in common)
    right_sequences = tuple(sequence for key, sequence in zip(right_ids, right.sequences, strict=True) if key in common)
    matched_left, matched_right = (
        f4_data.Batch(sequences, f4_sampling._coverage_after_sampling(batch, sequences), batch.signals)
        for batch, sequences in ((left, left_sequences), (right, right_sequences))
    )
    for batch in (matched_left, matched_right):
        for row in batch.coverage.values():
            for counts in (row, *row["by_funding"].values()):
                for suffix in ("rounds", "sequences"):
                    counts[f"unmatched_{suffix}"] = counts.pop(f"subsampled_out_{suffix}")
    return matched_left, matched_right, {
        "method": "intersection_of_exact_ordered_whole_source_sequences",
        "matched_accounts": len({key[0] for key in common}),
        "matched_rounds": sum(matched_left.lengths),
        "matched_sequences": len(ordered),
        "left_available_rounds": sum(left.lengths),
        "right_available_rounds": sum(right.lengths),
        "left_available_sequences": len(left_ids),
        "right_available_sequences": len(right_ids),
        "sequence_identities_sha256": _digest(ordered),
    }


def prepare_fit(available, fit_accounts, references, *, policy, monetary, reference_support=None):
    """Sample one fitting input and estimate the robust scaler only on that sample."""
    retained, sample = f4_sampling.sample_fit_batch(available, fit_accounts)
    ids = _sequence_identities(retained)
    available_ids = ids if retained is available else _sequence_identities(available)
    scaler = f4_data.fit_scaler(retained) if ids else None
    if scaler is None:
        train = retained
        transform = None
    else:
        train = f4_data.apply_scaler(retained, scaler)
        transform = f4_pilot._scaler_payload(scaler, references, False, train.signals)
        transform.update(sequence_policy=policy, monetary_policy=monetary)
    evidence = {
        "sequence_policy": policy,
        "monetary_policy": monetary,
        "reference_support": reference_support,
        "supported_references": {key: str(value) for key, value in sorted(references.items())},
        "transform": transform,
        "available": f4_data.coverage_summary(available),
        "sampling": sample,
        "sample_identity_fields": [
            "player_id", "session_id", "block_id", "funding", "first_source_position",
            "last_source_position", "modeled_rounds", "source_positions_sha256",
        ],
        "sample_identities": ids,
        "sample_identities_sha256": _digest(ids),
        "available_sequence_identities": available_ids,
        "available_sequence_identities_sha256": _digest(available_ids),
        "standardized_emissions_sha256": _matrix_digest(train.X, "<f8"),
    }
    return PreparedFit(train, scaler, evidence)


def _atomic_write(path, value):
    raw = _json_bytes(value)
    with NamedTemporaryFile(dir=path.parent, prefix=".writing-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temporary.unlink(missing_ok=True)
    return sha256(raw).hexdigest()


def _checkpoint(path, binding, compute):
    """Pin the fit context and detect edited or incomplete resume evidence."""
    expected_binding = _digest(binding)
    if path.exists():
        record = json.loads(path.read_bytes())
        if (record.get("binding_sha256") != expected_binding
                or record.get("payload_sha256") != _digest(record.get("payload"))):
            raise ValueError(f"F4 checkpoint integrity mismatch for {path.name}")
        return record["payload"]
    payload = compute()
    _atomic_write(path, {
        "binding_sha256": expected_binding, "payload_sha256": _digest(payload), "payload": payload,
    })
    return json.loads(_json_bytes(payload))


def _checked_compute(path, binding, compute, guard):
    def measure():
        if guard is not None:
            guard()
        started = process_time()
        payload = compute()
        return {**payload, "cpu_seconds": process_time() - started}

    result = _checkpoint(path, binding, measure)
    if guard is not None:
        guard()
    return result


def evaluate_fold(directory, fold_name, prepared, validation, binding, *, guard=None):
    """Fit the legacy candidate grid against one complete held-out fold."""
    if prepared.train.coverage.keys() & validation.coverage.keys():
        raise ValueError("F4 validation accounts must be disjoint from fitting accounts")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    validation = f4_data.apply_scaler(validation, prepared.scaler) if prepared.scaler is not None else validation
    valid = {
        "coverage": f4_data.coverage_summary(validation),
        "accounts": sorted(validation.coverage),
        "sequence_identities_sha256": _digest(_sequence_identities(validation)),
        "emissions_sha256": _matrix_digest(validation.X, "<f8"),
    }
    partition = {"run": binding, "fold": fold_name, "fit": prepared.evidence, "validation": valid}
    fit_binding = _digest(partition)
    _checkpoint(directory / "inputs.json", fit_binding, lambda: partition)
    candidates, scores, timings = {}, {}, {}
    for kind, k in SESSION_MODEL_GRID:
        name = f4_pilot._model_name(kind, k)

        def run_candidate():
            report, account_scores = f4_pilot._evaluate_candidate(kind, k, prepared.train, validation)
            return {"report": {"fold": fold_name, **report}, "scores": account_scores}

        result = _checked_compute(directory / f"{name}.json", (fit_binding, name), run_candidate, guard)
        candidates[name] = result["report"]
        scores[name] = result["scores"]
        timings[name] = result["cpu_seconds"]
    return _checkpoint(directory / "completed.json", fit_binding, lambda: {
        "fold": fold_name,
        "fit": prepared.evidence,
        "validation": valid,
        "candidates": candidates,
        "account_scores": scores,
        "candidate_cpu_seconds": timings,
        "measured_candidate_cpu_seconds": sum(timings.values()),
    })


def choose_discovery(folds):
    """Apply the approved one-SE and paired temporal-gain selection exactly."""
    if len(folds) != f4_data.N_FOLDS or len({fold["fold"] for fold in folds}) != f4_data.N_FOLDS:
        raise ValueError("F4 selection requires exactly three distinct discovery folds")
    validation_sets = [set(fold["validation"]["accounts"]) for fold in folds]
    if len(set().union(*validation_sets)) != sum(map(len, validation_sets)):
        raise ValueError("F4 discovery validation folds must be account-disjoint")
    names = [f4_pilot._model_name(kind, k) for kind, k in f4_pilot.MODEL_GRID]
    reports = {name: [fold["candidates"][name] for fold in folds] for name in names}
    scores = {name: [fold["account_scores"][name] for fold in folds] for name in names}
    candidates, selection = f4_pilot._choose(reports, scores)
    one_component_folds = [fold["candidates"]["gmm_1"] for fold in folds]
    one_component_scores = f4_pilot._combine_scores([fold["account_scores"]["gmm_1"] for fold in folds])
    gain = f4_pilot._paired_gain(f4_pilot._combine_scores(scores["hmm_1"]), one_component_scores)
    candidates["gmm_1"] = {
        "status": "closed_form_one_component_reference",
        "stable": all(fold["stable"] for fold in one_component_folds),
        "validation": f4_pilot._mean_summary(one_component_scores),
        "folds": one_component_folds,
    }
    candidates["hmm_1"]["matched_gmm_gain"] = gain
    return candidates, selection


def _final_kind(kind, states, train, *, emission_limit=None):
    options = {} if emission_limit is None else {"emission_limit": emission_limit}
    fitted, starts = f4_pilot._fit_starts(kind, states, train, **options)
    result = {"starts": starts, "usable_starts": len(fitted), "winner": None, "reasons": []}
    if len(fitted) < f4_pilot.MIN_USABLE_MULTISTATE:
        result["reasons"].append("insufficient_converged_starts")
    if fitted:
        seed, winner = f4_pilot._winner(fitted)
        inference = f4_models.score_model(winner, train.X, train.lengths)
        _, support = f4_pilot._account_scores(train, inference)
        result.update(winner_seed=seed, winner=winner.to_dict(), fitting_support=support)
        if any(mass < f4_pilot.MIN_POSTERIOR_MASS for mass in support["posterior_mass"]):
            result["reasons"].append("insufficient_final_posterior_mass")
        if any(count < f4_pilot.MIN_SUPPORT_ACCOUNTS for count in support["contributing_accounts"]):
            result["reasons"].append("insufficient_final_account_support")
    return result


def refit(directory, prepared, states, binding, *, guard=None, emission_limit=None):
    """Refit and freeze the selected pair only when both final fitting gates pass."""
    if isinstance(states, bool) or states not in (2, 3, 4):
        raise ValueError("F4 final refit requires an eligible selected multistate count")
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    partition = {"run": binding, "states": states, "fit": prepared.evidence}
    fit_binding = _digest(partition)
    _checkpoint(directory / "inputs.json", fit_binding, lambda: partition)
    records = {}
    result = {"status": "inconclusive", "reason": "empty_final_fit", "frozen": None, "models": records,
              "fit": prepared.evidence}
    path = directory / "frozen_models.json"
    if prepared.scaler is not None:
        for kind in ("hmm", "gmm"):
            records[kind] = _checked_compute(
                directory / f"{kind}.json", (fit_binding, kind),
                lambda: _final_kind(kind, states, prepared.train, emission_limit=emission_limit), guard,
            )
        if all(not record["reasons"] for record in records.values()):
            frozen = {
                "schema_version": "f4-session-frozen-v1",
                "selected_states": states,
                "state_order": "lexicographic_emission_means_then_variances",
                "hmm": records["hmm"]["winner"],
                "gmm": records["gmm"]["winner"],
                "transform": prepared.evidence["transform"],
                "reference_support": prepared.evidence["reference_support"],
                "fit_sample_sha256": prepared.evidence["sample_identities_sha256"],
                "standardized_emissions_sha256": prepared.evidence["standardized_emissions_sha256"],
                "fit_binding_sha256": fit_binding,
                "bound_inputs": binding,
            }
            expected = _digest(frozen)
            decode_frozen(frozen)
            if path.exists():
                read_frozen(path, expected)
            else:
                _atomic_write(path, frozen)
            result.update(status="frozen", reason="final_convergence_and_support_passed",
                          frozen=frozen, frozen_sha256=expected)
        else:
            result["reason"] = "final_convergence_or_support_failed"
    if result["status"] != "frozen" and path.exists():
        raise ValueError("Inconclusive F4 fit has a conflicting frozen model")
    return _checkpoint(directory / "completed.json", fit_binding, lambda: result)


def decode_frozen(payload):
    """Validate and reconstruct one canonical frozen session model and transform."""
    hmm, gmm = (f4_models.FrozenModel.from_dict(payload[kind]) for kind in ("hmm", "gmm"))
    spec = payload["transform"]
    references = f4_pilot._currency_scales(spec)
    scaler = f4_data.Scaler(np.asarray(spec["center"], dtype=float), np.asarray(spec["scale"], dtype=float),
                            np.asarray(spec["zero_iqr"]))
    d = len(f4_data.SIGNALS)
    if (payload["schema_version"] != "f4-session-frozen-v1"
            or payload["state_order"] != "lexicographic_emission_means_then_variances"
            or hmm.kind != "hmm" or gmm.kind != "gmm"
            or hmm.k != gmm.k or hmm.k != payload["selected_states"] or hmm.k not in (2, 3, 4)
            or any(model.means.shape[1] != d or model.to_dict() != f4_models.canonicalize_states(model).to_dict()
                   for model in (hmm, gmm))
            or tuple(spec["signals"]) != f4_data.SIGNALS or spec["sensitivity"] is not False
            or spec["sequence_policy"] not in ("A", "B") or spec["monetary_policy"] not in ("native", "eur")
            or (spec["monetary_policy"] == "eur" and set(references) != {"EUR"})
            or not references or any(not value.is_finite() or value <= 0 for value in references.values())
            or any(vector.shape != (d,) for vector in (scaler.center, scaler.scale, scaler.zero_iqr))
            or not np.isfinite(scaler.center).all() or not np.isfinite(scaler.scale).all()
            or np.any(scaler.scale <= 0) or scaler.zero_iqr.dtype != bool
            or np.any(scaler.scale[scaler.zero_iqr] != 1)):
        raise ValueError("Invalid frozen F4 session model or transformation")
    return hmm, gmm, references, scaler


def read_frozen(path, expected_sha256):
    """Read and verify the exact frozen bytes before application."""
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("Frozen F4 session model fingerprint mismatch")
    payload = json.loads(raw)
    decode_frozen(payload)
    return payload
