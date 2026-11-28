"""Training-only F4 preparation, bounded fit profiling, and frozen inference."""

from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal
from gzip import GzipFile, open as gzip_open
from hashlib import sha256
from itertools import pairwise
import json
from pathlib import Path
import resource
from time import monotonic, process_time
from types import SimpleNamespace

import numpy as np

from .scope import TrainingFitScope
from ..features import f4_data, f4_models, f4_pilot, f4_sampling
from ..features import f4_session_data as emissions
from ..features import f4_session_fit as fitting
from ..features import f4_session_matrices as matrices


POLICIES = {"F4-A1": ("A", "native"), "F4-A2": ("A", "eur"), "F4-B2": ("B", "eur")}
PILOT_MODELS = {
    "F4-A1": "8571569f293d1f1f6ff85dff242395dc61a8eb52a0d60ce3e5a630a44a6b0fc9",
    "F4-A2": "11ef4986f9241f7152eb9fb792073131ee58bbcc80e4a18d4a4c258b5ad08deb",
    "F4-B2": "75ecca64663d63f207ae9f27e9c87c2a5da4d7bb619d1e1a61ad94938a5fd312",
}
_MAX_PROFILE_CPU_SECONDS = 7200
_ARRAY_FIELDS = {"round_positions", "source_positions", "time_ns", "elapsed_seconds", "annotations"}
_MONEY_FIELDS = {"native_stakes", "native_net", "eur_stakes", "eur_net"}


def _clock():
    return monotonic(), process_time()


def _elapsed(start):
    return {"wall_seconds": monotonic() - start[0], "cpu_seconds": process_time() - start[1]}


@dataclass(frozen=True, slots=True)
class FrozenModelBinding:
    variant: str
    sha256: str
    lifetime: str
    _raw: bytes

    def decode(self):
        return fitting.decode_frozen(json.loads(self._raw))

    @property
    def states(self):
        return json.loads(self._raw)["selected_states"]

    @property
    def state_order(self):
        return json.loads(self._raw)["state_order"]


def read_frozen(path, expected_sha256, variant, *, fit_scope=None):
    """Authenticate accepted frozen bytes and their declared representation and lifetime."""
    policy = POLICIES[variant]
    raw = Path(path).read_bytes()
    if sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("Frozen F4 model digest differs")
    payload = json.loads(raw)
    fitting.decode_frozen(payload)
    transform = payload["transform"]
    if policy != (transform["sequence_policy"], transform["monetary_policy"]):
        raise ValueError("F4 frozen model policy differs from the requested variant")
    if expected_sha256 == PILOT_MODELS[variant]:
        lifetime = "pilot"
        if fit_scope is not None:
            raise ValueError("The compatibility model cannot stand in for a new Training fit")
    else:
        if (not isinstance(fit_scope, TrainingFitScope)
                or payload.get("bound_inputs", {}).get("fit_scope_sha256") != fit_scope.sha256):
            raise ValueError("F4 learned artifact is outside the authenticated fitting scope")
        lifetime = "temporary_profile" if fit_scope.temporary else "training"
        if payload["bound_inputs"].get("lifetime") != lifetime:
            raise ValueError("F4 learned artifact lifetime is inconsistent with the fitting scope")
    return FrozenModelBinding(variant, expected_sha256, lifetime, raw)


def prepare_account(view, tables, fx, stratum):
    """Extract compatible account-local block evidence once from admitted common input."""
    player, = tables["players"]
    return emissions.prepare_account(view, player["player_id"], stratum, tables["sessions"],
                                     tables["gaming_blocks"], fx)


def _wire(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, tuple):
        return [_wire(item) for item in value]
    return value


def _write_record(stream, value, names):
    data = {name: _wire(getattr(value, name)) for name in names}
    stream.write(json.dumps(data, separators=(",", ":"), allow_nan=False).encode() + b"\n")


def write_account(path, account):
    """Persist exact unscaled money and typed source-local arrays for reusable fit inputs."""
    with Path(path).open("xb") as raw, GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as stream:
        _write_record(stream, account, (k for k in emissions.SessionAccount.__dataclass_fields__ if k != "blocks"))
        for block in account.blocks:
            _write_record(stream, block, emissions.SessionBlock.__dataclass_fields__)


def _decimal(value):
    return Decimal(value) if value is not None else None


def _decode_block(payload):
    for name in _ARRAY_FIELDS:
        dtype = {"elapsed_seconds": np.float64, "annotations": np.int32}.get(name, np.int64)
        payload[name] = np.asarray(payload[name], dtype=dtype)
    for name in _MONEY_FIELDS:
        payload[name] = tuple(map(_decimal, payload[name]))
    for name in ("game_boundaries", "fx_status"):
        payload[name] = tuple(payload[name])
    size = len(payload["round_positions"])
    if (not size or any(len(payload[k]) != size for k in _ARRAY_FIELDS | _MONEY_FIELDS | {"fx_status"})
            or payload["annotations"].shape != (size, len(f4_data.ANNOTATION_FIELDS))
            or any(a >= b for a, b in pairwise(payload["source_positions"]))
            or any(a > b for a, b in pairwise(payload["time_ns"]))
            or any(not 0 < offset < size for offset in payload["game_boundaries"])):
        raise ValueError("Invalid ordered F4 block evidence")
    return emissions.SessionBlock(**payload)


def read_account(path, *, metadata_only=False):
    with gzip_open(path, "rb") as stream:
        payload = json.loads(next(stream))
        payload["stratum"] = tuple(payload["stratum"])
        payload["sessions"] = tuple(payload["sessions"])
        for name in ("positive_stake_median", "eur_positive_stake_median"):
            payload[name] = _decimal(payload[name])
        blocks = () if metadata_only else tuple(_decode_block(json.loads(line)) for line in stream)
    if not metadata_only and sum(len(block.round_positions) for block in blocks) != payload["round_count"]:
        raise ValueError("F4 account evidence does not reconcile with the normalized round count")
    return emissions.SessionAccount(**payload, blocks=blocks)


def _frozen_inference(account, frozen):
    policy, monetary = POLICIES[frozen.variant]
    hmm, gmm, refs, scaler = frozen.decode()
    batch, session_coverage = emissions.build_batch((account,), refs, policy=policy, monetary=monetary)
    scaled = f4_data.apply_scaler(batch, scaler)
    return batch, session_coverage, f4_models.score_model(hmm, scaled.X, scaled.lengths), gmm


def score(common, account, frozen):
    """Apply the exact authenticated model and scaler without any fit capability."""
    started = _clock()
    batch, session_coverage, inference, _ = _frozen_inference(account, frozen)
    values = matrices.build_matrices(common, batch, inference, frozen.states, session_coverage, frozen.sha256)
    return (*values, {"modeled_emissions": sum(batch.lengths), "sequences": len(batch.lengths),
                      "maximum_fragment_length": max(batch.lengths, default=0), **_elapsed(started)})


def _fit_metadata(fit_scope, load_account, load_metadata=None):
    if not isinstance(fit_scope, TrainingFitScope):
        raise PermissionError("F4 fitting requires an explicitly authenticated TrainingFitScope")
    keys = fit_scope.ordered_accounts
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("F4 requires a unique ordered Training fit roster")
    loader = load_metadata or load_account
    accounts = []
    for key in keys:
        account = loader(key)
        if account.key != key:
            raise PermissionError("F4 evidence is outside the exact Training fitting roster")
        accounts.append(replace(account, blocks=()))
    folds = f4_data.make_folds(accounts)
    if not all(folds):
        raise ValueError("F4 needs three nonempty account-grouped folds")
    return tuple(accounts), folds


def _batch_for_account(load_account, key, refs, policy, monetary):
    account = load_account(key)
    if account.key != key:
        raise PermissionError("F4 evidence belongs to another account")
    return emissions.build_batch((account,), refs, policy=policy, monetary=monetary)[0]


def _scan(owners, load_account, refs, policy, monetary, guard):
    """Collect lightweight whole-fragment metadata without retaining unsampled emissions."""
    sequences, lengths, coverage, identities, full_ids = [], [], {}, [], []
    for owner in owners:
        if guard:
            guard()
        batch = _batch_for_account(load_account, owner.key, refs, policy, monetary)
        coverage.update(batch.coverage)
        for seq, length in zip(batch.sequences, batch.lengths, strict=True):
            identities.append(f4_sampling._key(seq))
            full_ids.append(fitting._sequence_identity(seq))
            lengths.append(length)
            sequences.append(SimpleNamespace(key=seq.key, funding=seq.funding))
    if len(set(identities)) != len(identities):
        raise ValueError("Duplicate whole-sequence identity in F4 source evidence")
    return SimpleNamespace(lengths=tuple(lengths), sequences=sequences, coverage=coverage,
                           signals=f4_data.SIGNALS), tuple(identities), tuple(full_ids)


def _prepare_fit(owners, load_account, *, policy, monetary, guard, emission_limit=None):
    """Use the exact accepted sampler on descriptors and materialize retained fragments only."""
    started = _clock()
    refs = emissions.fit_references(owners, monetary)
    support = emissions.reference_support(owners, monetary)
    reference_resources = _elapsed(started)
    started = _clock()
    available, identities, all_ids = _scan(owners, load_account, refs, policy, monetary, guard)
    scan_resources = _elapsed(started)
    started = _clock()
    limit = f4_data.EMISSION_LIMIT if emission_limit is None else emission_limit
    included = f4_sampling._select(available, identities, limit)
    expected = [all_ids[index] for index in range(len(all_ids)) if index in included]
    selected_ids = {identities[index] for index in included}
    selected_accounts = {identity[0] for identity in selected_ids}
    retained = []
    for owner in owners:
        if owner.key not in selected_accounts:
            continue
        if guard:
            guard()
        batch = _batch_for_account(load_account, owner.key, refs, policy, monetary)
        retained.extend(sequence for sequence in batch.sequences if f4_sampling._key(sequence) in selected_ids)
    actual = list(map(fitting._sequence_identity, retained))
    if actual != expected:
        raise ValueError("F4 sequence replay differs from the authenticated modeled inputs")
    summary = f4_sampling._sampling_summary(available, {account.key: account.currency for account in owners},
                                            identities, included, limit)
    selected_coverage = (
        available.coverage if len(included) == len(identities)
        else f4_sampling._coverage_after_sampling(available, tuple(retained))
    )
    sample = f4_data.Batch(tuple(retained), selected_coverage)
    selection_resources = _elapsed(started)
    started = _clock()
    scaler = f4_data.fit_scaler(sample) if retained else None
    train = f4_data.apply_scaler(sample, scaler) if scaler is not None else sample
    transform = None if scaler is None else f4_pilot._scaler_payload(scaler, refs, False, train.signals)
    if transform is not None:
        transform.update(sequence_policy=policy, monetary_policy=monetary)
    available_coverage = f4_data.coverage_summary(available)
    available_coverage["totals"].update({name: sum(row[name] for row in available.coverage.values())
                                         for name in emissions._EXTRA_COUNTS})
    available_coverage["maximum_fragment_length"] = max(available.lengths, default=0)
    evidence = {
        "sequence_policy": policy, "monetary_policy": monetary, "reference_support": support,
        "supported_references": {key: str(value) for key, value in sorted(refs.items())},
        "transform": transform, "available": available_coverage, "sampling": summary,
        "sample_identities_sha256": fitting._digest(actual),
        "available_sequence_identities_sha256": fitting._digest(all_ids),
        "standardized_emissions_sha256": fitting._matrix_digest(train.X, "<f8"),
    }
    resources = {"references": reference_resources, "natural_emissions_and_fragments": scan_resources,
                 "sampling_and_retained_replay": selection_resources, "robust_fit_transform": _elapsed(started)}
    return fitting.PreparedFit(train, scaler, evidence), refs, resources


def _profile_candidates(prepared, held, guard):
    from itertools import product

    results = {}
    if prepared.scaler is None:
        return results
    values = prepared.train.X
    lengths = prepared.train.lengths
    backend = f4_models._accelerator()
    for kind, k in product(("hmm", "gmm"), range(1, 5)):
        if len(values) < k:
            continue
        if guard:
            guard()
        started = _clock()
        model = f4_models._initial_model(kind, k, values, f4_pilot.SEEDS[0])
        initialization = _elapsed(started)
        started = _clock()
        iteration_count = 0 if k == 1 else 3
        native = backend if kind == "hmm" and k > 1 else None
        if k == 1:
            f4_models._evaluate(model, values, lengths, native, expected_edges=kind == "hmm")
        else:
            for _ in range(iteration_count):
                inference, edges = f4_models._evaluate(model, values, lengths, native, expected_edges=kind == "hmm")
                model = f4_models._update(model, values, lengths, inference, edges)
        iteration_timing = _elapsed(started)
        scoring_rows, seq_count = 0, 0
        read_cpu, score_cpu = 0.0, 0.0
        started = _clock()
        for _, path, sequences, _, digest in held:
            if guard:
                guard()
            phase = process_time()
            with path.open("rb") as stream:
                held_values = np.load(stream, allow_pickle=False)
            if fitting._matrix_digest(held_values, "<f8") != digest:
                raise ValueError("Held-fold F4 emissions changed during profiling")
            read_cpu += process_time() - phase
            phase = process_time()
            f4_models.score_model(model, held_values, sequences)
            score_cpu += process_time() - phase
            scoring_rows += len(held_values)
            seq_count += len(sequences)
        results[f"{kind}_{k}"] = {
            "initialization": initialization, "em_updates": iteration_count, "updates": iteration_timing,
            "complete_held_fold_application": _elapsed(started), "held_emissions": scoring_rows,
            "held_readback_cpu_seconds": read_cpu, "held_inference_cpu_seconds": score_cpu,
            "held_fragments": seq_count, "fitting_emissions": len(values), "seed": f4_pilot.SEEDS[0],
            "model_payload_bytes": len(fitting._json_bytes(model.to_dict())),
        }
    return results


def _coverage_from_scan(owners, load_account, refs, policy, monetary, guard):
    started = _clock()
    inventory, _, _ = _scan(owners, load_account, refs, policy, monetary, guard)
    summary = f4_data.coverage_summary(inventory)
    summary["totals"].update({name: sum(row[name] for row in inventory.coverage.values())
                              for name in emissions._EXTRA_COUNTS})
    return summary | {"maximum_fragment_length": max(inventory.lengths, default=0),
                      "resources": _elapsed(started)}


def profile(fit_scope, load_account, *, output, binding, guard=None, optimizer=False, load_metadata=None,
            cpu_limit_seconds=_MAX_PROFILE_CPU_SECONDS):
    """Profile natural retained fit workloads and optional limited K=1–4 cost probes.

    The optimizer probes use three updates and one initialization; they never
    select scientific models, freeze candidates, or update another fit's state.
    """
    from tempfile import TemporaryDirectory

    if not isinstance(fit_scope, TrainingFitScope) or not fit_scope.temporary:
        raise PermissionError("F4 cost profiling requires a temporary Training fit scope")
    if not 0 < cpu_limit_seconds <= _MAX_PROFILE_CPU_SECONDS:
        raise ValueError("F4 profile CPU budget must be positive and at most two CPU hours")
    output = Path(output)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    accounts, folds = _fit_metadata(fit_scope, load_account, load_metadata)
    first = set(folds[0])
    held = tuple(account for account in accounts if account.key in first)
    fit = tuple(account for account in accounts if account.key not in first)
    result = {"status": "computational_profile", "fold_sizes": [len(fold) for fold in folds], "variants": {}}
    cumulative = 0.0
    started = process_time()

    def within_budget():
        if cumulative + process_time() - started > cpu_limit_seconds:
            raise RuntimeError("F4 exceeded its cumulative profiling CPU limit")
        if guard:
            guard()

    for variant, (policy, monetary) in POLICIES.items():
        # Use one representative complete capped fold for model cost probes.
        run_probe = optimizer and variant == "F4-A2"
        inputs = {"run": binding, "fit_scope_sha256": fit_scope.sha256, "fitting_keys": [a.key for a in fit],
                  "held_keys": [a.key for a in held], "variant": variant, "optimizer": run_probe,
                  "lifetime": "temporary_profile", "cpu_limit_seconds": cpu_limit_seconds}
        checkpoint = output / f"{variant}.json"
        reused = checkpoint.exists()

        def compute():
            start = _clock()
            prepared, refs, resources = _prepare_fit(fit, load_account, policy=policy, monetary=monetary,
                                                      guard=within_budget)
            held_evidence = _coverage_from_scan(held, load_account, refs, policy, monetary, within_budget)
            probe = {}
            if run_probe and prepared.scaler is not None:
                with TemporaryDirectory(dir=output, prefix=".profile-held-") as temp:
                    stage = _clock()
                    inventory = _held_evidence(Path(temp), held, load_account, refs, policy, monetary,
                                               prepared.scaler, within_budget)
                    probe["held_staging"] = _elapsed(stage) | {
                        "bytes": sum(path.stat().st_size for _, path, _, _, _ in inventory),
                    }
                    probe["optimizer"] = _profile_candidates(prepared, inventory, within_budget)
            within_budget()
            return {"fit": prepared.evidence, "fit_resources": resources, "held": held_evidence, **probe,
                    "variant": variant, "lifetime": "temporary_profile",
                    "peak_rss_bytes": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024,
                    "resources": _elapsed(start)}

        result["variants"][variant] = fitting._checkpoint(checkpoint, inputs, compute)
        if reused:
            cumulative += result["variants"][variant]["resources"]["cpu_seconds"]
        result["variants"][variant].update(reused=reused, checkpoint_bytes=checkpoint.stat().st_size)
        within_budget()
    result["total_cpu_seconds_including_reuse"] = cumulative + process_time() - started
    return result


def _held_evidence(path, owners, load_account, refs, policy, monetary, scaler, guard):
    """Stage complete scaled held fragments in order, one account at a time."""
    inventory = []
    for index, owner in enumerate(owners):
        if guard:
            guard()
        batch = _batch_for_account(load_account, owner.key, refs, policy, monetary)
        if scaler is not None:
            batch = f4_data.apply_scaler(batch, scaler)
        if not batch.lengths:
            continue
        destination = path / f"{index:05d}.npy"
        with destination.open("xb") as stream:
            np.save(stream, batch.X, allow_pickle=False)
        inventory.append((owner.key, destination, batch.lengths,
                          fitting._digest(tuple(map(fitting._sequence_identity, batch.sequences))),
                          fitting._matrix_digest(batch.X, "<f8")))
    return inventory


def _evaluate_streamed(kind, k, prepared, held, scratch, guard, *, emission_limit=None):
    """Apply complete held-fold gates without keeping the held emission matrix in memory."""
    from itertools import combinations
    from statistics import median

    count = sum(sum(lengths) for _, _, lengths, _, _ in held)
    if not prepared.train.lengths or not count:
        return {"stable": False, "reasons": ["empty_fitting_or_validation_batch"], "starts": []}, {}
    options = {} if emission_limit is None else {"emission_limit": emission_limit}
    fitted, starts = f4_pilot._fit_starts(kind, k, prepared.train, **options)
    required = 1 if k == 1 else f4_pilot.MIN_USABLE_MULTISTATE
    report = {"starts": starts, "fit_usable_starts": len(fitted), "required_usable_starts": required,
              "stable": False, "reasons": []}
    reasons = report["reasons"]
    if len(fitted) < required:
        reasons.append("insufficient_converged_starts")
    if not fitted:
        return report, {}

    seed, reference = f4_pilot._winner(fitted)
    report.update(winner_seed=seed, winner_parameters=reference.to_dict())
    posterior_path = scratch / "posterior.bin"
    decoded_path = scratch / "decoded.bin"
    decoded = np.memmap(decoded_path, mode="w+", dtype="uint8", shape=(len(fitted), count))
    all_means, support_by_seed = [], []
    winner_scores, winner_support = {}, None
    try:
        for index, (start_seed, fit) in enumerate(fitted):
            aligned = reference if start_seed == seed else f4_models.permute_states(
                fit.model, f4_models.align_states(reference, fit.model),
            )
            scores, account_support = {}, np.zeros(k, dtype=np.int64)
            posterior = np.memmap(posterior_path, mode="w+", dtype="float64", shape=(count, k))
            offset = 0
            for key, path, lengths, _, digest in held:
                if guard:
                    guard()
                with path.open("rb") as stream:
                    values = np.load(stream, allow_pickle=False)
                if fitting._matrix_digest(values, "<f8") != digest:
                    raise ValueError("Held-fold F4 emissions changed during fitting")
                inference = f4_models.score_model(aligned, values, lengths)
                stop = offset + len(values)
                posterior[offset:stop] = inference.posterior
                decoded[index, offset:stop] = inference.states
                account_batch = SimpleNamespace(lengths=lengths, sequences=[SimpleNamespace(key=key)] * len(lengths))
                per_account, support = f4_pilot._account_scores(account_batch, inference)
                scores.update(per_account)
                account_support += support["contributing_accounts"]
                offset = stop
            if offset != count:
                raise ValueError("Held-fold F4 score length differs from the complete evidence")
            support = {"posterior_mass": [float(value) for value in posterior.mean(axis=0)],
                       "contributing_accounts": account_support.tolist()}
            del posterior
            all_means.append({"seed": start_seed, **f4_pilot._mean_summary(scores)})
            support_by_seed.append({"seed": start_seed, "aligned_parameters": aligned.to_dict(), **support})
            if start_seed == seed:
                winner_scores, winner_support = scores, support
        agreements = []
        for left, right in combinations(range(len(fitted)), 2):
            matches = sum(np.count_nonzero(decoded[left, start:start + 8192] == decoded[right, start:start + 8192])
                          for start in range(0, count, 8192))
            agreements.append({"seeds": [fitted[left][0], fitted[right][0]], "agreement": float(matches / count)})
    finally:
        del decoded
        posterior_path.unlink(missing_ok=True)
        decoded_path.unlink(missing_ok=True)

    agreement = median(row["agreement"] for row in agreements) if agreements else None
    if k > 1 and (agreement is None or agreement < f4_pilot.MIN_DECODED_AGREEMENT):
        reasons.append("insufficient_aligned_decoded_agreement")
    if any(x < f4_pilot.MIN_POSTERIOR_MASS for x in winner_support["posterior_mass"]):
        reasons.append("insufficient_validation_posterior_mass")
    if any(x < f4_pilot.MIN_SUPPORT_ACCOUNTS for x in winner_support["contributing_accounts"]):
        reasons.append("insufficient_validation_account_support")
    report.update(stable=not reasons, winner_support=winner_support, validation=f4_pilot._mean_summary(winner_scores),
                  validation_by_start=all_means, validation_support_by_start=support_by_seed,
                  pairwise_decoded_agreement=agreements, median_decoded_agreement=agreement)
    return report, winner_scores


def fit(variant, fit_scope, load_account, *, output, binding, guard=None, load_metadata=None, approved_samples=None):
    """Use the complete account-grouped scientific selection and accepted final refit gates.

    A candidate scores every available held-fold fragment. A failed gate yields
    an inconclusive result without producing a learned artifact.
    """
    from tempfile import TemporaryDirectory

    policy, monetary = POLICIES[variant]
    accounts, folds = _fit_metadata(fit_scope, load_account, load_metadata)
    limit = None
    if approved_samples is not None:
        limit = f4_models.TRAINING_FIT_EMISSIONS
        if fit_scope.temporary or any(sample["emission_limit"] != limit for sample in approved_samples.values()):
            raise PermissionError("The reviewed 3M emission cap requires complete locked Training")
    output = Path(output)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    lifetime = "temporary_profile" if fit_scope.temporary else "training"
    context = {"run": binding, "fit_scope_sha256": fit_scope.sha256, "variant": variant,
               "folds": folds, "lifetime": lifetime}

    def prepare(owners, name):
        prepared, refs, resources = _prepare_fit(owners, load_account, policy=policy, monetary=monetary,
                                                 guard=guard, emission_limit=limit)
        if approved_samples is not None:
            expected = approved_samples[name]
            selected = prepared.evidence["sampling"]
            if any(selected[key] != expected[key] for key in ("selection_sha256", "totals", "by_funding")):
                raise ValueError("F4 fitting sample differs from its approved structural coverage")
        return prepared, refs, resources

    def select_and_refit():
        reports = []
        for index, fold in enumerate(folds, 1):
            fold_name = f"fold_{index}"
            destination = output / fold_name
            destination.mkdir(mode=0o700, exist_ok=True)
            val = set(fold)
            owners = tuple(account for account in accounts if account.key not in val)
            held = tuple(account for account in accounts if account.key in val)
            assert not {account.key for account in owners} & val

            def evaluate():
                prepared, refs, resources = prepare(owners, fold_name)
                with TemporaryDirectory(dir=destination, prefix=".held-") as tmp:
                    scratch = Path(tmp)
                    inventory = _held_evidence(scratch, held, load_account, refs, policy, monetary, prepared.scaler,
                                               guard)
                    validation = {"accounts": [account.key for account in held],
                                  "account_emissions": [[key, lengths, identities, digest]
                                                        for key, _, lengths, identities, digest in inventory]}
                    fold_inputs = {"fit": prepared.evidence, "validation": validation, "run": context}
                    candidates, scores = {}, {}
                    for kind, states in fitting.SESSION_MODEL_GRID:
                        name = f4_pilot._model_name(kind, states)

                        def candidate():
                            started = _clock()
                            report, per_account = _evaluate_streamed(kind, states, prepared, inventory, scratch, guard,
                                                                     emission_limit=limit)
                            return {"report": {"fold": fold_name, **report}, "scores": per_account,
                                    "resources": _elapsed(started)}

                        if guard:
                            guard()
                        result = fitting._checkpoint(destination / f"{name}.json", (name, fold_inputs), candidate)
                        candidates[name], scores[name] = result["report"], result["scores"]
                    return {"fold": fold_name, "fit": prepared.evidence, "fit_resources": resources,
                            "validation": validation, "account_scores": scores, "candidates": candidates}

            reports.append(fitting._checkpoint(destination / "fold.json", context, evaluate))
        candidates, selection = fitting.choose_discovery(reports)
        result = {"scientific_selection": selection, "candidates": candidates,
                  "lifetime": lifetime, "status": "inconclusive"}
        states = selection.get("selected_states")
        if states is not None:
            prepared, _, resources = prepare(accounts, "final")
            final = fitting.refit(output / "final", prepared, states, context, guard=guard, emission_limit=limit)
            result.update(status=final["status"], final=final, final_fit_resources=resources)
        return result

    return fitting._checkpoint(output / "selection.json", context, select_and_refit)
