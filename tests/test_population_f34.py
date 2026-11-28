from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pytest

from gambling_research.features import f4_data, f4_models, f4_pilot, f4_sampling
from gambling_research.features.f3_session_tokens import SessionTokens
from gambling_research.features.f3_v2_tokens import Token
from gambling_research.features.f4_session_data import SessionAccount, SessionBlock, build_batch
from gambling_research.features.f4_session_fit import PreparedFit, _json_bytes
from gambling_research.population import f3, f4, training
from gambling_research.population.scope import TrainingFitScope


def _key(name):
    return sha256(name.encode()).hexdigest()


def _scope(keys):
    return TrainingFitScope(_key("dataset"), tuple(keys), _key("split"), _key("scope"), "synthetic", True)


def _token(base, position, *, items=(), unknown=()):
    return Token(base, 123, position, items, unknown)


def test_f3_support_counts_independent_accounts_and_dynamic_schema(tmp_path):
    accounts = [(_key(f"account-{i}"), ("p1", i % 5)) for i in range(11)]
    first, second = _token("ROUND_WIN_REAL", 2), _token("DEPOSIT", 3)
    population = {}
    for i, (key, _) in enumerate(accounts):
        fragment = (first, second) if i < 10 else (_token("ROUND_LOSS_REAL", 2), second)
        repeats = tuple(fragment for _ in range(45 if i == 10 else 1))
        population[key] = {_key(f"session-{i}"): SessionTokens(repeats, repeats, {})}
    scope = _scope(key for key, _ in accounts)
    vocabularies, reports = f3.discover(accounts, population.__getitem__, fit_scope=scope, output=tmp_path,
                                        binding={"fit": scope.sha256})
    baseline = vocabularies["F3-A2"]
    assert baseline.lifetime == "temporary_profile"
    assert [(item["tokens"], item["support_accounts"]) for item in baseline.vocabulary] == [
        (["ROUND_WIN_REAL", "DEPOSIT"], 10),
    ]
    assert reports["base-contiguous"]["eligible_accounts"] == 11
    assert reports["base-contiguous"]["candidates"] == 2
    assert len(reports["base-contiguous"]["stability"]["F3-A2"]["replicates"]) == 10
    assert f3.sensitivity_pair(vocabularies["F3-B2"], vocabularies["F3-B2-S"], population[accounts[0][0]])[
        "classification"
    ] == "exact_structural_scoring_equivalence"

    key = accounts[0][0]
    session = next(iter(population[key]))
    common = SimpleNamespace(tables={
        "sessions": pa.table({"player_id": [key], "session_id": [session], "financial_only": [False]}),
        "session_links": pa.table({"player_id": pa.array([], pa.string()),
                                   "transition_id": pa.array([], pa.string()),
                                   "from_session_id": pa.array([], pa.string()),
                                   "to_session_id": pa.array([], pa.string()),
                                   "structurally_eligible": pa.array([], pa.bool_())}),
    })
    specs, tables, _ = f3.score(common, population[key], baseline)
    assert len(specs["states"][1]) == 3
    assert tables["states"]["p001_presence"].to_pylist() == [1]
    assert tables["states"]["p001_count"].to_pylist() == [1]
    assert tables["states"]["p001_frequency"].to_pylist() == [1.0]

    resumed, reports = f3.discover(accounts, lambda _: pytest.fail("verified job must be reused"),
                                    fit_scope=scope, output=tmp_path, binding={"fit": scope.sha256})
    assert all(job["reused"] for job in reports.values())
    assert resumed["F3-A2"].sha256 == baseline.sha256
    with pytest.raises(PermissionError, match="exact ordered"):
        f3.discover(accounts[1:], lambda _: pytest.fail("read before access rejection"),
                    fit_scope=scope, output=tmp_path, binding={})
    with pytest.raises(ValueError, match="once"):
        f3.accumulate([key, key], lambda _: pytest.fail("duplicates must fail before reading"),
                      f3.POLICIES["F3-A2"])
    checkpoint = tmp_path / "base-contiguous.json"
    edited = json.loads(checkpoint.read_bytes())
    edited["payload"]["eligible_accounts"] += 1
    checkpoint.write_text(json.dumps(edited))
    with pytest.raises(ValueError, match="checkpoint integrity"):
        f3.discover(accounts, lambda _: pytest.fail("corruption must fail before reading"),
                    fit_scope=scope, output=tmp_path, binding={"fit": scope.sha256})


def test_f3_sensitivity_edit_roundtrip_and_inference_classification(tmp_path):
    first = _token("ROUND_WIN_REAL", 2)
    right = _token("ROUND_LOSS_REAL", 3)
    changed = replace(right, items=("STAKE_INCREASE",))
    tokens = {"session": SessionTokens(((first, right),), ((first, changed),), {"eligible_rounds": 2})}
    path = tmp_path / "tokens.json.gz"
    f3.write_tokens(path, tokens)
    assert f3.read_tokens(path) == tokens

    row = {"id": "p001", "tokens": [first.base, right.base], "modifier_position": 1,
           "modifier": "STAKE_INCREASE", "category": "round_only"}
    left = f3.FrozenVocabulary.bind("F3-B2", [row], _key("primary"), "temporary_profile")
    right = f3.FrozenVocabulary.bind("F3-B2-S", [row], _key("sensitivity"), "temporary_profile")
    evidence = f3.sensitivity_pair(left, right, tokens, equal_scoring=False)
    assert evidence["classification"] == "identical_motifs_with_potentially_different_scoring"
    assert evidence["changed_tokens"] == 1
    assert evidence["added_modifiers"] == {"STAKE_INCREASE": 1}
    empty = f3.FrozenVocabulary.bind("F3-B2-S", [], _key("sensitivity"), "temporary_profile")
    assert f3.sensitivity_pair(left, empty, tokens)["classification"] == "distinct_learned_vocabularies"


def _account(number, rounds=8):
    key, session, block = (_key(f"{name}-{number}") for name in ("account", "session", "block"))
    pos = np.arange(rounds, dtype=np.int64)
    stake = Decimal(1 + number % 3)
    net = tuple(Decimal((number + i) % 3 - 1) for i in range(rounds))
    return SessionAccount(key, "EUR", ("p1", number % 5), rounds, rounds, stake, stake, "converted", (session,), (
        SessionBlock(session, block, "REAL", pos, pos + 2, pos * 10**9, np.array([0.0] + [1.0] * (rounds - 1)),
                     (), np.zeros((rounds, len(f4_data.ANNOTATION_FIELDS)), dtype="int32"), (stake,) * rounds, net,
                     (stake,) * rounds, net, ("converted",) * rounds),
    ))


def _common(account):
    block, = account.blocks
    return SimpleNamespace(tables={
        "sessions": pa.table({"player_id": [account.key], "session_id": [block.session_id],
                              "eligible_round_count": [account.round_count], "gaming_block_count": [1],
                              "financial_only": [False],
                              "last_activity_utc": pa.array(block.time_ns[-1:], pa.timestamp("ns", "UTC"))}),
        "gaming_blocks": pa.table({"player_id": [account.key], "session_id": [block.session_id],
                                   "block_id": [block.block_id], "round_count": [account.round_count],
                                   "funding_source": ["REAL"]}),
        "session_links": pa.table({"player_id": pa.array([], pa.string()),
                                   "transition_id": pa.array([], pa.string()),
                                   "from_session_id": pa.array([], pa.string()),
                                   "to_session_id": pa.array([], pa.string()),
                                   "structurally_eligible": pa.array([], pa.bool_())}),
    })


def test_f4_frozen_dynamic_k_binding_and_account_roundtrip(tmp_path, monkeypatch):
    account = _account(0)
    path = tmp_path / "account.json.gz"
    f4.write_account(path, account)
    stored = f4.read_account(path)
    assert stored.blocks[0].native_stakes == account.blocks[0].native_stakes
    assert stored.blocks[0].annotations.dtype == account.blocks[0].annotations.dtype
    np.testing.assert_array_equal(stored.blocks[0].time_ns, account.blocks[0].time_ns)
    assert f4.read_account(path, metadata_only=True) == replace(account, blocks=())
    scope = _scope([account.key])
    k = 3
    probabilities = np.array([.2, .3, .5])
    means = np.array([[0, 0, 0], [1, 1, 1], [2, 2, 2]], dtype=float)
    base = dict(means=means, variances=np.ones((k, 3)), initial=probabilities)
    hmm = f4_models.FrozenModel("hmm", **base, transition=np.repeat(probabilities[None, :], k, axis=0))
    gmm = f4_models.FrozenModel("gmm", **base)
    payload = {"schema_version": "f4-session-frozen-v1", "selected_states": k,
               "state_order": "lexicographic_emission_means_then_variances",
               "hmm": hmm.to_dict(), "gmm": gmm.to_dict(),
               "transform": {"currency_scales": {"EUR": "1"}, "center": [0, 0, 0], "scale": [1, 1, 1],
                             "zero_iqr": [False, False, False], "signals": f4_data.SIGNALS, "sensitivity": False,
                             "sequence_policy": "A", "monetary_policy": "eur"},
               "bound_inputs": {"fit_scope_sha256": scope.sha256, "lifetime": "temporary_profile"}}
    model_path = tmp_path / "model.json"
    raw = _json_bytes(payload)
    model_path.write_bytes(raw)
    digest = sha256(raw).hexdigest()
    model = f4.read_frozen(model_path, digest, "F4-A2", fit_scope=scope)
    assert model.states == 3 and model.lifetime == "temporary_profile"

    with pytest.raises(ValueError, match="policy"):
        f4.read_frozen(model_path, digest, "F4-B2", fit_scope=scope)
    with pytest.raises(ValueError, match="scope"):
        f4.read_frozen(model_path, digest, "F4-A2", fit_scope=_scope(["different"]))
    monkeypatch.setattr(f4.emissions, "fit_references", lambda *_: pytest.fail("frozen scored via fitting"))
    specs, values, evidence = f4.score(_common(stored), stored, model)
    assert len(specs["states"][1]) == 34
    assert values["state_coverage"]["frozen_model_sha256"].to_pylist() == [digest]
    assert values["states"]["f4__state_3_occupancy"][0].as_py() > 0
    assert evidence["modeled_emissions"] == account.round_count - 1


def test_f4_bounded_sampling_matches_approved_sampler_and_fold_isolation(monkeypatch):
    accounts = [_account(i, rounds=9 if i == 0 else 6) for i in range(12)]
    roster = {account.key: account for account in accounts}
    scope = _scope(roster)
    metadata, folds = f4._fit_metadata(scope, roster.__getitem__)
    fit_owners = tuple(account for account in metadata if account.key not in folds[0])
    keys = {account.key for account in fit_owners}

    def only_fit(key):
        assert key in keys
        return roster[key]

    monkeypatch.setattr(f4_data, "EMISSION_LIMIT", 15)
    prepared, refs, _ = f4._prepare_fit(fit_owners, only_fit, policy="A", monetary="eur", guard=None)
    all_fit = [roster[key] for key in roster if key in keys]
    batch, _ = build_batch(all_fit, refs, policy="A", monetary="eur")
    retained, expected = f4_sampling.sample_fit_batch(batch, all_fit, limit=15)
    assert prepared.evidence["sampling"] == expected
    assert set(prepared.train.coverage) == keys
    assert 0 < sum(prepared.train.lengths) <= 15
    expected_scaled = f4_data.apply_scaler(retained, f4_data.fit_scaler(retained))
    np.testing.assert_array_equal(prepared.train.X, expected_scaled.X)
    assert prepared.train.lengths == expected_scaled.lengths
    assert not set(folds[0]) & keys


def test_training_structural_coverage_counts_all_folds_and_recovers(tmp_path, monkeypatch):
    roster = {account.key: account for account in (_account(i, rounds=8) for i in range(12))}
    fit = replace(_scope(roster), purpose="full-training", temporary=False)
    monkeypatch.setattr(f4_data, "EMISSION_LIMIT", 13)
    seen = set()

    def load(key, *, metadata_only=False):
        seen.add(key)
        return roster[key]

    report = training.structural_coverage(fit, load, None, tmp_path, {"fit": fit.sha256})
    assert seen == set(roster)
    assert set(report) == {"F4-A1", "F4-A2", "F4-B2"}
    for variant in report.values():
        assert set(variant) == {"fold_1", "fold_2", "fold_3", "final"}
        for name, fit_summary in variant.items():
            size = 12 if name == "final" else 8
            assert fit_summary["fitting_accounts"] == fit_summary["available_accounts"] == size
            assert fit_summary["held_accounts"] == 12 - size
            assert fit_summary["retained_accounts"] == 1
            assert fit_summary["totals"]["available_rounds"] == 7 * size
            assert fit_summary["totals"]["retained_rounds"] == 7
            assert fit_summary["by_currency"]["EUR"]["retained_accounts"] == 1

    def metadata(key, *, metadata_only=False):
        assert metadata_only, "A completed structural checkpoint rescanned modeled emissions"
        return roster[key]

    assert training.structural_coverage(fit, metadata, None, tmp_path, {"fit": fit.sha256}) == report


def test_f4_streamed_complete_held_gate_matches_legacy():
    from tempfile import TemporaryDirectory
    from pathlib import Path

    accounts = [_account(i) for i in range(17)]
    fit, held = accounts[:5], accounts[5:]
    refs = {"EUR": Decimal(2)}
    train_batch, _ = build_batch(fit, refs, policy="A", monetary="eur")
    held_batch, _ = build_batch(held, refs, policy="A", monetary="eur")
    prepared = PreparedFit(train_batch, None, {})
    expected = f4_pilot._evaluate_candidate("hmm", 1, train_batch, held_batch)
    roster = {a.key: a for a in held}
    with TemporaryDirectory() as scratch:
        path = Path(scratch)
        evidence = f4._held_evidence(path, held, roster.__getitem__, refs, "A", "eur", None, None)
        streamed = f4._evaluate_streamed("hmm", 1, prepared, evidence, path, None)
    assert streamed == expected


def test_interrupted_f3_discovery_reuses_completed_policy(tmp_path):
    keys = tuple(_key(f"roster-{i}") for i in range(10))
    accounts = [(key, ("p2", 1)) for key in keys]
    fit_scope = _scope(keys)
    tokens = (_token("ROUND_WIN_REAL", 2), _token("ROUND_LOSS_REAL", 3))
    observations = {"session": SessionTokens((tokens,), (tokens,), {})}
    count = 0

    def interrupt(_):
        nonlocal count
        count += 1
        if count == len(keys) + 1:
            raise InterruptedError
        return observations

    settings = dict(fit_scope=fit_scope, output=tmp_path, binding={"test": "restart"})
    with pytest.raises(InterruptedError):
        f3.discover(accounts, interrupt, **settings)
    completed = tmp_path / "base-contiguous.json"
    original = completed.read_bytes()
    assert not (tmp_path / "base-bounded-gap.json").exists()
    _, reports = f3.discover(accounts, lambda _: observations, **settings)
    assert reports["base-contiguous"]["reused"] and completed.read_bytes() == original
    assert not reports["base-bounded-gap"]["reused"]


def test_interrupted_f4_probe_reuses_completed_variant(tmp_path, monkeypatch):
    accounts = tuple(_account(i) for i in range(12))
    roster = {account.key: account for account in accounts}
    fit_scope = _scope(roster)
    original = f4._prepare_fit

    def interrupt(*args, **kwargs):
        if kwargs["monetary"] == "eur":
            raise InterruptedError
        return original(*args, **kwargs)

    settings = dict(output=tmp_path, binding={"test": "restart"})
    monkeypatch.setattr(f4, "_prepare_fit", interrupt)
    with pytest.raises(InterruptedError):
        f4.profile(fit_scope, roster.__getitem__, **settings)
    completed = tmp_path / "F4-A1.json"
    checkpoint = completed.read_bytes()
    assert not (tmp_path / "F4-A2.json").exists()
    monkeypatch.setattr(f4, "_prepare_fit", original)
    report = f4.profile(fit_scope, roster.__getitem__, optimizer=True, **settings)
    assert report["variants"]["F4-A1"]["reused"] and completed.read_bytes() == checkpoint
    assert not report["variants"]["F4-A2"]["reused"]
    assert set(report["variants"]["F4-A2"]["optimizer"]) == {
        f"{kind}_{k}" for kind in ("hmm", "gmm") for k in range(1, 5)
    }
    assert report["variants"]["F4-A2"]["optimizer"]["hmm_4"]["held_emissions"] == 28
    assert report["status"] == "computational_profile"
    assert all(item["lifetime"] == "temporary_profile" for item in report["variants"].values())


def test_paired_profile_telemetry_accumulates_all_accounts(monkeypatch):
    from types import SimpleNamespace
    from gambling_research.population import integration

    def describe(primary, sensitivity, tokens, *, equal_scoring):
        count = tokens
        return {"retained_tokens": count, "changed_tokens": count - 1,
                "added_modifiers": {"STAKE_INCREASE": count - 1},
                "changed_modifier_opportunities": {},
                "modifier_opportunities": {
                    "primary": {"present": {"STAKE_STABLE": 1}, "unavailable": {}},
                    "sensitivity": {"present": {"STAKE_STABLE": 1, "STAKE_INCREASE": count - 1}, "unavailable": {}},
                }}

    class NumberDirectory:
        def __init__(self, value):
            self.value = value

        def __truediv__(self, _):
            return self.value

    monkeypatch.setattr(integration.f3, "read_tokens", lambda path: path)
    monkeypatch.setattr(integration.f3, "sensitivity_pair", describe)
    accounts = {key: SimpleNamespace(directory=NumberDirectory(value))
                for key, value in (("first", 2), ("second", 3))}
    vocab = dict.fromkeys(["F3-B2", "F3-B2-S", "F3-B4", "F3-B4-S"])
    report = integration._f3_sensitivity(vocab, accounts, [], SimpleNamespace(check=lambda: None))
    for pair in report.values():
        assert pair["retained_tokens"] == 5
        assert pair["changed_tokens"] == 3
        assert pair["modifier_opportunities"]["primary"]["present"]["STAKE_STABLE"] == 2
        assert pair["modifier_opportunities"]["sensitivity"]["present"]["STAKE_INCREASE"] == 3
