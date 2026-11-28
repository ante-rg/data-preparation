import csv
from decimal import Decimal
import json
from types import SimpleNamespace

import numpy as np
import pytest

from gambling_research.features import f4_data, f4_models, f4_pilot


def _account(key, split="discovery"):
    return SimpleNamespace(
        key=key, split=split, stratum=("p1", 1), index={"currency": "EUR"},
    )


def test_over_cap_pilot_stops_before_fitting_and_leaves_application_unopened(tmp_path, monkeypatch):
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    (baseline / "provenance.json").write_text('{"artifacts_sha256": {}}')
    stage = tmp_path / "bundle"
    stage.mkdir()
    discovery = tuple(_account(key) for key in ("a", "b", "c"))
    application = (_account("d", "application"),)
    panel = SimpleNamespace(discovery=discovery, application=application)
    opened, built = [], []

    def load(refs, validation, eda, identity):
        opened.extend(ref.key for ref in refs)
        assert refs == discovery
        return refs

    def build(accounts, scales, *, sensitivity):
        keys = {account.key for account in accounts}
        assert set(scales) == keys
        built.append(keys)
        return SimpleNamespace(lengths=(100_001,) * len(accounts))

    def forbidden(*args, **kwargs):
        pytest.fail("F4 attempted fitting, profiling or application after a blocked preflight")

    monkeypatch.setattr(f4_data, "read_panel", lambda *args: panel)
    monkeypatch.setattr(f4_data, "load_sequences", load)
    monkeypatch.setattr(f4_data, "fit_currency_scales", lambda accounts: {a.key: Decimal("1") for a in accounts})
    monkeypatch.setattr(f4_data, "build_batch", build)
    monkeypatch.setattr(f4_data, "coverage_summary", lambda batch: {"rows": sum(batch.lengths)})
    for name in ("_locked_profile", "_fold_fit", "_refit", "_apply"):
        monkeypatch.setattr(f4_pilot, name, forbidden)
    monkeypatch.setattr(f4_pilot, "_measure", lambda: {"cpu_seconds": 1.0, "peak_rss_bytes": 10_000})

    summary = f4_pilot._run(tmp_path, baseline, stage, tmp_path / "identity.sqlite3", None, None)
    assert summary["status"] == "blocked_emission_limit"
    assert not summary["fit_executed"] and not summary["subsampling_used"]
    assert summary["max_planned_fit_emissions"] == 300_003
    assert opened == ["a", "b", "c"]
    assert len(built) == 4
    assert {frozenset(value) for value in built[:-1]} == {frozenset(x) for x in ("ab", "ac", "bc")}
    assert built[-1] == {"a", "b", "c"}
    assert {path.name for path in stage.iterdir()} == {
        "observation_index.csv", "discovery_folds.csv", "fit_preflight.json", "summary.json", "provenance.json",
    }


def test_approved_subsample_applies_once_to_each_fit_partition(monkeypatch):
    from gambling_research.features import f4_sampling

    discovery = tuple(_account(key) for key in ("a", "b", "c"))
    sampled = []

    def build(accounts, scales, *, sensitivity):
        return SimpleNamespace(lengths=(100_001,) * len(accounts), keys=tuple(a.key for a in accounts))

    def sample(batch, accounts, limit):
        keys = tuple(a.key for a in accounts)
        assert batch.keys == keys
        assert limit == 200_000
        sampled.append(keys)
        return SimpleNamespace(lengths=(99_999, 100_001), keys=keys), {"hash": "constant"}

    monkeypatch.setattr(f4_data, "fit_currency_scales", lambda accounts: {"EUR": Decimal("1")})
    monkeypatch.setattr(f4_data, "build_batch", build)
    monkeypatch.setattr(f4_data, "coverage_summary", lambda batch: {"rows": sum(batch.lengths)})
    monkeypatch.setattr(f4_sampling, "sample_fit_batch", sample)
    plans, details = f4_pilot._partitions(discovery, False, sample_fit_sequences=True)
    assert len(plans) == len(sampled) == 4
    assert all(plan.modeled_rounds == 200_000 for plan in plans)
    assert all(row["sampling"] == {"hash": "constant"} and not row["exceeds_fit_cap"] for row in details)
    assert [row["unsampled_modeled_rounds"] for row in details] == [200_002] * 3 + [300_003]
    assert all({a.key for a in plan.validation_accounts}.isdisjoint(plan.batch.keys) for plan in plans)


def test_empty_profile_is_a_gate_before_discovery_cv(tmp_path, monkeypatch):
    baseline = tmp_path / "baseline"
    baseline.mkdir()
    (baseline / "provenance.json").write_text('{"artifacts_sha256": {}}')
    stage = tmp_path / "bundle"
    stage.mkdir()
    discovery = tuple(_account(key) for key in ("a", "b", "c"))
    panel = SimpleNamespace(discovery=discovery, application=(_account("d", "application"),))
    details = [{"modeled_rounds": 100, "unsampled_modeled_rounds": 100, "exceeds_fit_cap": False}]

    monkeypatch.setattr(f4_data, "read_panel", lambda *args: panel)
    monkeypatch.setattr(f4_data, "load_sequences", lambda refs, *args: refs)
    monkeypatch.setattr(f4_pilot, "_partitions", lambda *args, **kwargs: ([], details))
    monkeypatch.setattr(f4_pilot, "_locked_profile", lambda *args: {"status": "empty_profile", "modeled_rounds": 0})
    monkeypatch.setattr(f4_pilot, "_fold_fit", lambda *args: pytest.fail("Pilot continued after empty profile"))
    summary = f4_pilot._run(tmp_path, baseline, stage, tmp_path / "identity.sqlite3", None, None)
    assert summary["status"] == "blocked_profile"
    assert not summary["fit_executed"]
    assert summary["application"] is None
    assert (stage / "provenance.json").is_file()


def test_discovery_fold_checkpoints_cover_same_batched_candidates(tmp_path, monkeypatch):
    scaler = f4_data.Scaler(np.array([0.0]), np.array([1.0]), np.array([False]))
    train = SimpleNamespace(lengths=(6,), signals=("stake",))
    valid = SimpleNamespace(lengths=(5,), signals=("stake",))
    plans = [f4_pilot.FitPartition(
        f"fold_{i}", (_account("train"),), (_account(f"valid{i}"),), {"EUR": Decimal("1")}, train,
    ) for i in range(3)]
    seen = []

    def evaluate(kind, k, fit_batch, validation_batch):
        assert fit_batch is train and validation_batch is valid
        seen.append((kind, k))
        return {"stable": False, "starts": []}, {}

    monkeypatch.setattr(f4_data, "fit_scaler", lambda batch: scaler)
    monkeypatch.setattr(f4_data, "apply_scaler", lambda batch, transform: batch)
    monkeypatch.setattr(f4_data, "build_batch", lambda *args, **kwargs: valid)
    monkeypatch.setattr(f4_data, "coverage_summary", lambda batch: {"modeled_rounds": sum(batch.lengths)})
    monkeypatch.setattr(f4_pilot, "_evaluate_candidate", evaluate)
    performance = {}
    compared, selected = f4_pilot._fold_fit(plans, False, tmp_path, performance)
    assert seen == list(f4_pilot.MODEL_GRID) * 3
    assert selected["reason"] == "no_stable_hmm"
    assert set(performance["folds"]) == {plan.name for plan in plans}
    for plan in plans:
        payload = json.loads((tmp_path / f"discovery_{plan.name}_checkpoint.json").read_text())
        assert payload["fold"] == plan.name and set(payload["candidates"]) == set(compared)
        assert payload["transform_and_coverage"]["validation_modeled_rounds"] == 5


def _model_grid(scores):
    report = {}
    by_fold = {}
    for kind, k in f4_pilot.MODEL_GRID:
        name = f"{kind}_{k}"
        values = scores.get(name, ())
        by_fold[name] = [
            {f"acc{i}": {"modeled_rounds": 10 + i, "log_likelihood": score * (10 + i),
                        "log_likelihood_per_round": score}} for i, score in enumerate(values)
        ] if values else [{}, {}, {}]
        report[name] = [{"stable": bool(values), "starts": []} for _ in range(3)]
    return report, by_fold


def test_discovery_one_se_and_paired_gain_gates():
    scores = {
        "hmm_1": (1.0, 2.0, 3.0), "hmm_2": (6.0, 5.0, 4.0),
        "hmm_3": (6.7, 5.1, 4.1), "gmm_2": (5.0, 4.0, 3.0),
    }
    compared, selected = f4_pilot._choose(*_model_grid(scores))
    assert (selected["best_stable_states"], selected["one_se_choice"], selected["selected_states"]) == (3, 2, 2)
    assert compared["hmm_2"]["matched_gmm_gain"]["gain_minus_one_se"] == 1.0

    scores["gmm_2"] = (4.0, 4.0, 6.0)
    compared, selected = f4_pilot._choose(*_model_grid(scores))
    assert selected["selected_states"] is None
    assert selected["reason"] == "no_positive_paired_gain_after_one_se"
    assert compared["hmm_2"]["matched_gmm_gain"]["mean_paired_gain_per_round"] == pytest.approx(1 / 3)


def test_one_state_inside_tolerance_is_inconclusive():
    values = {"hmm_1": (5.0, 5.0, 5.0), "hmm_2": (6.7, 5.1, 4.1), "gmm_2": (1.0, 1.0, 1.0)}
    _, selected = f4_pilot._choose(*_model_grid(values))
    assert selected["one_se_choice"] == 1
    assert selected["selected_states"] is None
    assert selected["reason"] == "one_state_within_one_se"


def test_scores_count_account_support_from_decoded_rounds_and_pool_fragments():
    batch = SimpleNamespace(sequences=[_account("a"), _account("b"), _account("a")], lengths=(2, 1, 2))
    inference = f4_models.Inference(
        np.array([-4.0, -1.0, -2.0]), np.array([[0.9, 0.1]] * 5), np.array([0, 0, 1, 0, 1]),
    )
    scores, support = f4_pilot._account_scores(batch, inference)
    assert scores["a"] == {"modeled_rounds": 4, "log_likelihood": -6.0, "log_likelihood_per_round": -1.5}
    assert scores["b"]["log_likelihood_per_round"] == -1.0
    assert support["posterior_mass"] == pytest.approx([0.9, 0.1])
    assert support["contributing_accounts"] == [1, 2]
    summary = f4_pilot._mean_summary(scores)
    assert summary["account_macro_log_likelihood_per_round"] == -1.25
    assert summary["pooled_log_likelihood_per_round"] == -1.4


def test_application_uses_persisted_transform_and_models_without_refitting(tmp_path, monkeypatch):
    signals = f4_data.SIGNALS
    means = np.zeros((2, len(signals)))
    variances = np.ones_like(means)
    hmm = f4_models.FrozenModel("hmm", means, variances, [0.5, 0.5], [[0.7, 0.3], [0.3, 0.7]])
    gmm = f4_models.FrozenModel("gmm", means, variances, [0.5, 0.5])
    scaler = f4_data.Scaler(np.zeros(len(signals)), np.ones(len(signals)), np.zeros(len(signals), dtype=bool))
    frozen_path = tmp_path / "frozen_models.json"
    f4_pilot._json_write(frozen_path, {
        "hmm": hmm.to_dict(), "gmm": gmm.to_dict(),
        "transform": f4_pilot._scaler_payload(scaler, {"EUR": Decimal("1.00")}, False, signals),
    })
    before = frozen_path.read_bytes()
    stamps = np.arange(6) * 1_000_000_000
    block = f4_data.RawBlock(
        "REAL", (Decimal("1"),) * 6, (Decimal("1"),) * 6,
        np.arange(6), np.arange(6) + 2, stamps,
        np.zeros((6, len(f4_data.ANNOTATION_FIELDS)), dtype=int),
    )
    real = f4_data.AccountSequences("a", "EUR", ("p1", 1), 6, Decimal("1"), (block,))
    unsupported = f4_data.AccountSequences("b", "USD", ("p2", 1), 6, Decimal("1"), (block,))
    loaded = []

    def load(refs, validation, eda, identity):
        assert frozen_path.read_bytes() == before
        loaded.extend(refs)
        return (real, unsupported)

    def forbidden(*args, **kwargs):
        pytest.fail("Application attempted to refit")

    monkeypatch.setattr(f4_data, "load_sequences", load)
    monkeypatch.setattr(f4_data, "fit_currency_scales", forbidden)
    monkeypatch.setattr(f4_data, "fit_scaler", forbidden)
    monkeypatch.setattr(f4_models, "fit_candidate", forbidden)
    outcome = f4_pilot._apply(SimpleNamespace(application=("a", "b")), tmp_path, None, None, None)
    assert loaded == ["a", "b"]
    assert frozen_path.read_bytes() == before
    assert outcome["accounts_with_modeled_rounds"] == 1
    assert outcome["totals"]["modeled_rounds"] == 5
    assert outcome["paired_gain"]["mean_paired_gain_per_round"] == pytest.approx(0)
    with (tmp_path / "observation_features.csv").open(newline="") as stream:
        features = list(csv.DictReader(stream))
    assert [row["observation_id"] for row in features] == ["a", "b"]
    assert not any(value for key, value in features[1].items() if key != "observation_id")
    assert json.loads((tmp_path / "application_coverage.json").read_text())["b"]["unsupported_currency_rounds"] == 6
