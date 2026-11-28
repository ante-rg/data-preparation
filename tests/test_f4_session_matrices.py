from collections import Counter
from dataclasses import replace
from hashlib import sha256
from math import log
from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pytest

from gambling_research.features.f4_data import ANNOTATION_FIELDS, Batch, FUNDING
from gambling_research.features.f4_models import Inference
from gambling_research.features.f4_session_data import SessionSequence
from gambling_research.features.f4_session_matrices import (
    _STATE_COUNTS, _build_transition, analyze_variant, build_matrices, legacy_mapping, table_specs,
)


def _key(label):
    return sha256(label.encode()).hexdigest()


def _session(number, player, rounds, blocks, last_activity_ns, *, financial=False):
    return {
        "session_id": _key(f"session-{number}"),
        "player_id": player,
        "eligible_round_count": rounds,
        "gaming_block_count": blocks,
        "financial_only": financial,
        "last_activity_utc": last_activity_ns,
    }


def _block(label, session, rounds, funding):
    return {"block_id": _key(label), "session_id": session["session_id"], "player_id": session["player_id"],
            "round_count": rounds, "funding_source": funding}


def _sequence(block, begin, end):
    rounds = np.arange(begin, end, dtype=np.int64)
    return SessionSequence(
        block["player_id"], block["funding_source"], np.ones((len(rounds), 3)), rounds, rounds + 2,
        rounds * 10**9, np.zeros((len(rounds), len(ANNOTATION_FIELDS)), dtype=np.int64),
        block["session_id"], block["block_id"],
    )


def _link(label, origin, destination, eligible):
    return {"transition_id": _key(label), "player_id": origin["player_id"], "from_session_id": origin["session_id"],
            "to_session_id": destination["session_id"], "structurally_eligible": eligible}


def _coverage(currency, by_funding, last_eligible):
    columns = (*_STATE_COUNTS, *ANNOTATION_FIELDS)
    counts = Counter(dict.fromkeys(columns, 0))
    funding = {name: dict.fromkeys(columns, 0) | by_funding.get(name, {}) for name in FUNDING}
    for row in funding.values():
        counts.update(row)
    return dict(counts, currency=currency, by_funding=funding, fx_status_counts={},
                last_eligible_round_position=last_eligible,
                last_eligible_time_ns=None if last_eligible is None else last_eligible * 10**9)


@pytest.fixture
def panel():
    account, other = _key("account"), _key("other")
    first = _session(1, account, 15, 2, 14 * 10**9 + 123)
    second = _session(2, account, 6, 1, 20 * 10**9)
    financial = _session(3, account, 0, 0, 23 * 10**9, financial=True)
    short = _session(4, other, 1, 1, 0)
    session_rows = [first, second, financial, short]
    sessions = pa.Table.from_pylist(session_rows)
    sessions = sessions.set_column(
        5, "last_activity_utc", sessions["last_activity_utc"].cast(pa.timestamp("ns", "UTC")),
    )
    blocks = [
        _block("real", first, 7, "REAL"),
        _block("bonus", first, 8, "BONUS"),
        _block("real-second", second, 6, "REAL"),
        _block("mixed-short", short, 1, "MIXED"),
    ]
    interactions = [_link("both", first, second, True), _link("one", second, financial, True),
                    _link("excluded", first, financial, False)]
    common = SimpleNamespace(tables={"sessions": sessions, "gaming_blocks": pa.Table.from_pylist(blocks),
                                     "session_links": pa.Table.from_pylist(interactions)})
    batch = Batch((_sequence(blocks[0], 1, 7), _sequence(blocks[1], 8, 13), _sequence(blocks[2], 16, 21)), {})
    posterior = np.array([[.8, .2]] * 6 + [[.2, .8]] * 5 + [[.8, .2]] * 5)
    paths = np.array([0, 1, 1, 0, 0, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0])
    inference = Inference(np.array([-12., -10., -10.]), posterior, paths)
    coverage = {
        first["session_id"]: _coverage("EUR", {
            "REAL": dict(eligible_rounds=7, source_blocks=1, compatible_pairs=6, policy_fragments=1,
                         valid_fragments=1, warmup_rounds=1, sequences=1, modeled_rounds=6),
            "BONUS": dict(eligible_rounds=8, source_blocks=1, compatible_pairs=7, policy_fragments=1,
                          valid_fragments=1, unscorable_rounds=2, warmup_rounds=1, sequences=1, modeled_rounds=5),
        }, 14),
        second["session_id"]: _coverage("EUR", {
            "REAL": dict(eligible_rounds=6, source_blocks=1, compatible_pairs=5, policy_fragments=1,
                         valid_fragments=1, warmup_rounds=1, sequences=1, modeled_rounds=5),
        }, 20),
        financial["session_id"]: _coverage("EUR", {}, None),
        short["session_id"]: _coverage("MXN", {
            "MIXED": dict(eligible_rounds=1, source_blocks=1, policy_fragments=1,
                          valid_fragments=1, warmup_rounds=1, short_fragments=1),
        }, 0),
    }
    return common, batch, inference, coverage, {account: "discovery", other: "application"}


def test_matrices_reuse_legacy_summaries_on_independent_session_fragments(panel):
    common, batch, inference, coverage, _ = panel
    model = _key("frozen-model")
    specs, tables = build_matrices(common, batch, inference, 2, coverage, model)
    assert specs == table_specs(2)
    assert [len(table_specs(k)["states"][1]) for k in range(1, 5)] == [12, 22, 34, 48]
    assert tables["states"]["session_id"].equals(common.tables["sessions"]["session_id"])
    assert tables["transitions"]["transition_id"].to_pylist() == [_key("both"), _key("one")]

    first, second, financial, short = tables["states"].to_pylist()
    assert first["f4__state_1_occupancy"] == pytest.approx(5.8 / 11)
    assert first["f4__state_1_final_probability"] == .2
    assert first["f4__switch_count"] == 3
    assert first["f4__switch_rate"] == pytest.approx(3 / 9)
    assert first["f4__state_1_to_2"] == pytest.approx(2 / 3)
    assert first["f4__state_2_to_1"] == pytest.approx(1 / 6)
    assert first["f4__state_2_dwell_runs"] == 3
    assert first["f4__state_2_dwell_mean_rounds"] == pytest.approx(8 / 3)
    assert first["f4__state_2_complete_dwell_mean_rounds"] == 2
    assert first["f4__state_2_left_censored_runs"] == 1
    assert first["f4__state_2_right_censored_runs"] == 2
    assert first["f4__mean_posterior_entropy"] == pytest.approx(-(.8 * log(.8) + .2 * log(.2)))
    assert first["f4__log_likelihood_per_round"] == -2
    assert second["f4__state_2_dwell_runs"] == 0
    assert second["f4__state_2_to_1"] is None
    assert second["f4__switch_count"] == second["f4__switch_rate"] == 0
    for unscored in (financial, short):
        assert all(unscored[name] is None for name in specs["states"][1])

    first_c, second_c, financial_c, short_c = tables["state_coverage"].to_pylist()
    assert first_c["frozen_model_sha256"] == model
    assert first_c["modeled_rounds"] == 11
    assert first_c["within_fragment_edges"] == 9
    assert first_c["final_round_offset"] == 2
    assert first_c["final_activity_offset_seconds"] == 2.000000123
    assert not first_c["terminal_eligible_round_modeled"]
    assert second_c["terminal_eligible_round_modeled"]
    assert second_c["final_activity_offset_seconds"] == 0
    assert financial_c["financial_only"] and not financial_c["scoreable"]
    assert not short_c["financial_only"] and short_c["mixed_short_fragments"] == 1
    assert short_c["terminal_eligible_round_modeled"] is None

    both, one = tables["transitions"].to_pylist()
    both_c, one_c = tables["transition_coverage"].to_pylist()
    assert both["f4__switch_count_change"] == -3
    assert both["f4__state_1_occupancy_change"] == pytest.approx(.8 - 5.8 / 11)
    assert both["f4__log_likelihood_per_round_change"] == 0
    assert both["f4__state_2_to_1_change"] is None
    assert both_c["f4__state_2_to_1_endpoints"] == 1
    assert one["f4__switch_count_change"] is None
    assert one_c["origin_scoreable"] and not one_c["destination_scoreable"]
    assert one_c["available_feature_pairs"] == 0


def test_readiness_separates_partitions_and_keeps_constant_and_null_features(panel):
    common, batch, inference, coverage, assignments = panel
    _, tables = build_matrices(common, batch, inference, 2, coverage, _key("model"))
    readiness = analyze_variant(tables, assignments)["partitions"]
    assert readiness["all"]["states"]["rows"] == 4
    assert readiness["all"]["states"]["scoreable_accounts"] == 1
    assert readiness["all"]["states"]["by_currency"]["MXN"]["eligible_rounds"] == 1
    assert readiness["all"]["states"]["by_funding"]["BONUS"]["modeled_rounds"] == 5
    assert readiness["all"]["states"]["features"]["f4__switch_count"]["zero"] == 1
    assert readiness["discovery"]["transitions"]["endpoint_bit_counts"]["f4__switch_count_change"] == {
        "0": 0, "1": 1, "2": 0, "3": 1,
    }
    assert len(readiness["application"]["states"]["all_null_columns"]) == 22
    assert readiness["application"]["transitions"]["rows"] == 0
    assert "f4__log_likelihood_per_round" in readiness["all"]["states"]["constant_columns"]
    assert set(legacy_mapping(2)["legacy_features"]) == set(tables["states"].column_names[2:]) - {"f4__switch_count"}


def test_reject_malformed_alignment_model_identity_and_inference(panel):
    common, batch, inference, coverage, _ = panel
    with pytest.raises(ValueError, match="SHA-256"):
        build_matrices(common, batch, inference, 2, coverage, "not-a-digest")
    with pytest.raises(ValueError, match="session keys"):
        build_matrices(common, batch, inference, 2, {}, _key("model"))
    bad_fragment = replace(batch.sequences[0], round_positions=np.arange(0, 6))
    with pytest.raises(ValueError, match="fragment coordinates"):
        build_matrices(common, Batch((bad_fragment, *batch.sequences[1:]), {}), inference, 2, coverage, _key("m"))
    bad_inference = Inference(np.array([np.nan, -10., -10.]), inference.posterior, inference.states)
    with pytest.raises(ValueError, match="Invalid HMM inference"):
        build_matrices(common, batch, bad_inference, 2, coverage, _key("m"))


def test_adjacent_differences_reject_nonfinite_arithmetic_and_mixed_models():
    origin, destination = "origin", "destination"
    link = {"player_id": "player", "transition_id": "link", "from_session_id": origin, "to_session_id": destination}
    states = {origin: {"player_id": "player", "feature": -1e308},
              destination: {"player_id": "player", "feature": 1e308}}
    coverage = {key: dict(
        frozen_model_sha256="same", scoreable=True, financial_only=False, modeled_rounds=5, within_fragment_edges=4,
        available_features=1, final_round_offset=0, final_activity_offset_seconds=0.,
        terminal_eligible_round_modeled=True,
    ) for key in (origin, destination)}
    with pytest.raises(FloatingPointError, match="nonfinite"):
        _build_transition(link, states, coverage, ["feature"])
    coverage[destination]["frozen_model_sha256"] = "other"
    with pytest.raises(ValueError, match="same frozen model"):
        _build_transition(link, states, coverage, ["feature"])
