from dataclasses import replace
from decimal import Decimal
import json
from types import SimpleNamespace

import numpy as np
import pytest

from gambling_research.features import f4_data, f4_models, f4_pilot, f4_sampling
from gambling_research.features import f4_session_fit as fit
from gambling_research.features.f4_session_data import SessionSequence


def _sequence(key, block, positions, offset=0.0):
    n = len(positions)
    return SessionSequence(
        key, "REAL", np.column_stack((np.arange(n) + offset, np.arange(n) * 2, np.zeros(n))),
        np.arange(n), np.asarray(positions), np.arange(n) * 1_000_000_000,
        np.zeros((n, len(f4_data.ANNOTATION_FIELDS)), dtype=int), f"session-{key}", block,
    )


def _batch(accounts, *sequences):
    coverage = {}
    for account in accounts:
        selected = [s for s in sequences if s.key == account.key]
        rounds = sum(len(s.X) for s in selected)
        counts = f4_data._empty_counts()
        counts.update(eligible_rounds=rounds, modeled_rounds=rounds, sequences=len(selected))
        by_funding = {key: f4_data._empty_counts() for key in f4_data.FUNDING}
        by_funding["REAL"] = counts.copy()
        coverage[account.key] = {"currency": account.currency, **counts, "by_funding": by_funding}
    return f4_data.Batch(sequences, coverage)


def _account(key, currency="EUR", native="2", eur="2", fx="converted"):
    return SimpleNamespace(key=key, currency=currency, positive_stake_median=Decimal(native),
                           eur_positive_stake_median=Decimal(eur), fx_currency_status=fx)


def _prepare(accounts, batch, monetary="native"):
    return fit.prepare_fit(batch, accounts, {"EUR": Decimal(2)}, policy="A", monetary=monetary,
                           reference_support={"EUR": len(accounts)})


def test_matched_references_have_identical_fitting_accounts_and_independent_medians():
    accounts = [_account(str(i), "USD", str(i * 2), str(i)) for i in range(1, 6)]
    accounts += [_account("rare", "MXN", "400", "20")]
    accounts += [_account(f"unusable-{i}", "GBP", "1", "999", fx="unsupported") for i in range(5)]
    references, evidence = fit.matched_references(accounts)
    assert evidence["accounts"] == ["1", "2", "3", "4", "5"]
    assert evidence["reference_support"] == {"native": {"USD": 5}, "eur": {"EUR": 5}}
    assert references == {"native": {"USD": Decimal(6)}, "eur": {"EUR": Decimal(3)}}


def test_matched_whole_sequences_use_every_source_position_and_share_sample(monkeypatch):
    accounts = (_account("A"), _account("B"))
    a = _sequence("A", "a", [1, 2, 4, 6, 10], offset=2)
    disjoint = _sequence("A", "a", [20, 22, 24, 27, 30])
    b = _sequence("B", "b", [1, 2, 3, 4, 5], offset=12)
    native = _batch(accounts, a, disjoint, b)
    eur = _batch(accounts, replace(a, X=a.X + 30),
                 replace(disjoint, source_positions=np.array([20, 22, 24, 28, 30])),
                 replace(b, X=b.X + 30))
    left, right, evidence = fit.match_batches(native, eur)
    assert evidence["matched_rounds"] == 10
    assert evidence["matched_accounts"] == 2
    assert evidence["left_available_rounds"] == evidence["right_available_rounds"] == 15
    assert left.coverage["A"]["unmatched_rounds"] == right.coverage["A"]["unmatched_rounds"] == 5
    assert native.coverage["A"]["modeled_rounds"] == 10
    assert list(left.sequences) == [a, b]
    sample = f4_sampling.sample_fit_batch
    monkeypatch.setattr(f4_sampling, "sample_fit_batch", lambda batch, accounts: sample(batch, accounts, limit=6))
    native_fit, eur_fit = _prepare(accounts, left), _prepare(accounts, right, "eur")
    assert native_fit.train.lengths == eur_fit.train.lengths == (5,)
    assert native_fit.evidence["sample_identity_fields"][-1] == "source_positions_sha256"
    assert native_fit.evidence["sample_identities"] == eur_fit.evidence["sample_identities"]
    assert native_fit.evidence["sample_identities_sha256"] == eur_fit.evidence["sample_identities_sha256"]
    assert native_fit.evidence["sampling"]["selection_sha256"] == eur_fit.evidence["sampling"]["selection_sha256"]
    np.testing.assert_array_equal(eur_fit.scaler.center, native_fit.scaler.center + 30)
    np.testing.assert_array_equal(eur_fit.scaler.scale, [2, 4, 1])
    np.testing.assert_array_equal(native_fit.train.X, eur_fit.train.X)


def test_candidates_share_fit_input_and_resume_after_interruption(tmp_path, monkeypatch):
    train_account, evaluation_account = _account("a"), _account("b")
    seq = _sequence("a", "train", list(range(5)))
    val_seq = _sequence("b", "valid", list(range(10)), offset=1000)
    batch = _batch([train_account], seq)
    validation = _batch([evaluation_account], val_seq)
    prepared = _prepare([train_account], batch)
    calls = []
    fail = True

    def evaluate(kind, k, train, valid):
        calls.append((kind, k))
        assert train is prepared.train
        assert valid.lengths == (10,)
        assert valid.X[0, 0] == 499
        if (kind, k) == ("gmm", 1) and fail:
            raise RuntimeError("interrupted")
        return {"stable": False, "starts": []}, {}

    monkeypatch.setattr(f4_pilot, "_evaluate_candidate", evaluate)
    with pytest.raises(RuntimeError, match="interrupted"):
        fit.evaluate_fold(tmp_path, "fold_1", prepared, validation, {"source": "pin"})
    assert (tmp_path / "hmm_1.json").exists()
    assert not (tmp_path / "gmm_1.json").exists()
    assert not (tmp_path / "completed.json").exists()
    fail = False
    resumed = fit.evaluate_fold(tmp_path, "fold_1", prepared, validation, {"source": "pin"})
    assert calls == [*fit.SESSION_MODEL_GRID[:2], *fit.SESSION_MODEL_GRID[1:]]
    assert resumed["validation"]["accounts"] == ["b"]
    assert resumed["fit"]["transform"]["center"] == [2.0, 4.0, 0.0]
    assert resumed["validation"]["coverage"]["totals"]["modeled_rounds"] == 10
    assert fit.evaluate_fold(tmp_path, "fold_1", prepared, validation, {"source": "pin"}) == resumed
    assert calls.count(("hmm", 1)) == 1
    changed_validation = _batch([evaluation_account], replace(val_seq, X=val_seq.X + 1))
    with pytest.raises(ValueError, match="inputs.json"):
        fit.evaluate_fold(tmp_path, "fold_1", prepared, changed_validation, {"source": "pin"})
    with pytest.raises(ValueError, match="disjoint"):
        fit.evaluate_fold(tmp_path, "fold_1", prepared, batch, {"source": "pin"})
    corrupt = tmp_path / "hmm_1.json"
    value = json.loads(corrupt.read_bytes())
    value["payload"]["report"]["stable"] = True
    corrupt.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="hmm_1.json"):
        fit.evaluate_fold(tmp_path, "fold_1", prepared, validation, {"source": "pin"})


def test_choose_discovery_keeps_legacy_stability_and_paired_gate():
    # State 3 has better held-out likelihood, but fails one HMM stability
    # gate. State 2 gains exactly 0.5 nats per round over its matched GMM.
    fold_jobs = []
    baselines = {"hmm_1": -5, "gmm_1": -5, "hmm_2": -4, "gmm_2": -4.5,
                 "hmm_3": -2, "gmm_3": -2.5, "hmm_4": -4.1, "gmm_4": -4.4}
    for index in range(3):
        accounts = [f"fold{index}-a", f"fold{index}-b"]
        candidates, scores = {}, {}
        for candidate, ll in baselines.items():
            candidates[candidate] = {"starts": [], "stable": (index, candidate) != (1, "hmm_3")}
            scores[candidate] = {
                key: {"log_likelihood_per_round": ll, "log_likelihood": 5 * ll, "modeled_rounds": 5}
                for key in accounts
            }
        fold_jobs.append({"fold": str(index), "validation": {"accounts": accounts},
                          "candidates": candidates, "account_scores": scores})
    candidates, selected = fit.choose_discovery(fold_jobs)
    assert selected["selected_states"] == 2
    assert selected["one_se_cutoff"] == -4
    assert selected["reason"] == "stable_temporal_gain"
    assert not candidates["hmm_3"]["stable"]
    assert candidates["hmm_1"]["matched_gmm_gain"]["mean_paired_gain_per_round"] == 0
    assert candidates["hmm_2"]["matched_gmm_gain"]["gain_minus_one_se"] == 0.5
    fold_jobs[1]["validation"]["accounts"].append("fold0-a")
    with pytest.raises(ValueError, match="account-disjoint"):
        fit.choose_discovery(fold_jobs)


def test_refit_freeze_authenticates_canonical_models_and_checks_final_support(tmp_path, monkeypatch):
    accounts = [_account(f"account-{i}") for i in range(10)]
    sequences = [
        replace(
            _sequence(account.key, f"block-{i}", list(range(10))),
            X=np.column_stack(([-2] * 5 + [2] * 5, np.zeros(10), np.zeros(10))),
        ) for i, account in enumerate(accounts)
    ]

    def starts(kind, k, batch):
        assert batch is expected_train
        transition = [[0.9, 0.1], [0.1, 0.9]] if kind == "hmm" else None
        model = f4_models.FrozenModel(kind, [[1, 0, 0], [-1, 0, 0]], np.full((2, 3), 0.05),
                                     [0.5, 0.5], transition)
        fitted = f4_models.FitResult(model, (-77.0,), True, "converged", 3, "test")
        return [(seed, fitted) for seed in f4_pilot.SEEDS[:3]], [{"seed": seed} for seed in f4_pilot.SEEDS]

    monkeypatch.setattr(f4_pilot, "_fit_starts", starts)
    prepared = _prepare(accounts, _batch(accounts, *sequences))
    expected_train = prepared.train
    # Symmetric emissions give each state half the mass and a decoded
    # contribution from every fitting account. The winner reverses input labels.
    result = fit.refit(tmp_path / "good", prepared, 2, {"selection": "pin"})
    assert result["status"] == "frozen"
    path = tmp_path / "good/frozen_models.json"
    payload = fit.read_frozen(path, result["frozen_sha256"])
    hmm, gmm, references, scaler = fit.decode_frozen(payload)
    assert hmm.means[:, 0].tolist() == gmm.means[:, 0].tolist() == [-1, 1]
    assert references == {"EUR": Decimal(2)}
    np.testing.assert_array_equal(scaler.center, [0, 0, 0])
    assert result["models"]["hmm"]["fitting_support"]["contributing_accounts"] == [10, 10]
    assert result["models"]["hmm"]["fitting_support"]["posterior_mass"] == pytest.approx([0.5, 0.5])
    assert fit.refit(tmp_path / "good", prepared, 2, {"selection": "pin"}) == result
    with pytest.raises(ValueError, match="fingerprint"):
        fit.read_frozen(path, "0" * 64)
    with pytest.raises(ValueError, match="Invalid frozen"):
        fit.decode_frozen({**payload, "hmm": f4_models.permute_states(hmm, [1, 0]).to_dict()})

    small = _prepare(accounts[:9], _batch(accounts[:9], *sequences[:9]))
    expected_train = small.train
    rejected = fit.refit(tmp_path / "small", small, 2, {"selection": "pin"})
    assert rejected["status"] == "inconclusive"
    assert rejected["models"]["hmm"]["reasons"] == ["insufficient_final_account_support"]
    assert not (tmp_path / "small/frozen_models.json").exists()
