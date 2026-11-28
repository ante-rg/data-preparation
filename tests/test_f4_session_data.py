"""Source alignment and hand-derived F4 session emission regressions."""

from dataclasses import replace
from decimal import Decimal, localcontext
from math import asinh, log1p

import numpy as np
import pytest

from gambling_research.features.f4_data import ANNOTATION_FIELDS, apply_scaler, fit_scaler
from gambling_research.features.f4_sampling import sample_fit_batch
from gambling_research.features.f4_session_data import build_batch, fit_references, prepare_account, reference_support

from test_f2_session_signals import FX, SECOND_NS, _event_at, _fixture, _round_at


def _prepare(view, tables):
    return prepare_account(view, tables["players"][0]["player_id"], ("p1", 0), tables["sessions"],
                           tables["gaming_blocks"], FX)


def _build(account, *, policy="A", monetary="native", references=None):
    if references is None:
        references = {"EUR": Decimal(2)}
    return build_batch((account,), references, policy=policy, monetary=monetary)


def test_boundaries_recompute_pace_for_each_game_run_and_omit_finance_from_emissions():
    rows = [_round_at(i * SECOND_NS) for i in range(6)]
    rows += [_event_at(10 * SECOND_NS, "DepositWithdraw", "12")]
    rows += [_round_at((10 + i // 2) * SECOND_NS, game="B", stake="0", payout="0") for i in range(6)]
    rows += [_round_at((20 + i) * SECOND_NS, stake="6", payout="8") for i in range(6)]
    account = _prepare(*_fixture(rows))
    batch_a, coverage_a = _build(account)
    batch_b, coverage_b = _build(account, policy="B")
    assert batch_a.lengths == (17,)
    assert batch_b.lengths == (5, 5, 5)
    assert [sequence.round_positions.tolist() for sequence in batch_b.sequences] == [
        list(range(1, 6)), list(range(7, 12)), list(range(13, 18)),
    ]
    assert [sequence.source_positions[0] for sequence in batch_b.sequences] == [3, 10, 16]
    assert len({sequence.block_id for sequence in batch_b.sequences}) == 1
    assert len({sequence.session_id for sequence in batch_b.sequences}) == 1
    np.testing.assert_allclose(batch_a.X[5], [0, 0, log1p(5)])
    np.testing.assert_allclose(batch_b.sequences[0].X[0], [log1p(1), asinh(-1), log1p(1)])
    np.testing.assert_array_equal(batch_b.sequences[1].X[0], [0, 0, 0])
    np.testing.assert_allclose(batch_b.sequences[2].X[0], [log1p(3), asinh(1), log1p(1)])
    assert batch_a.sequences[0].annotations[:, ANNOTATION_FIELDS.index("deposit_events")].sum() == 1
    assert sum(sequence.annotations.sum() for sequence in batch_b.sequences) == 0
    a, b = (next(iter(coverage.values())) for coverage in (coverage_a, coverage_b))
    assert (a["compatible_pairs"], a["game_switches"], a["game_boundaries"], a["warmup_rounds"]) == (17, 2, 0, 1)
    assert (b["compatible_pairs"], b["game_switches"], b["game_boundaries"], b["warmup_rounds"]) == (17, 2, 2, 3)
    assert (b["last_eligible_round_position"], b["last_eligible_source_position"]) == (17, 20)
    retained, summary = sample_fit_batch(batch_b, (account,), limit=11)
    assert retained.lengths == (5, 5)
    assert sample_fit_batch(batch_b, (account,), limit=11)[1]["selection_sha256"] == summary["selection_sha256"]
    assert apply_scaler(retained, fit_scaler(retained)).sequences[0].session_id == account.sessions[0]


def test_financial_sessions_funding_and_conservative_boundaries_remain_separate():
    rows = [_event_at(0, "DepositWithdraw", "10")]
    rows += [_round_at((4000 + i) * SECOND_NS) for i in range(6)]
    rows += [_event_at(4006 * SECOND_NS, "BalanceCorrection", "1")]
    rows += [_round_at((4007 + i) * SECOND_NS) for i in range(5)]
    rows += [_round_at((4012 + i) * SECOND_NS, funding="BONUS") for i in range(6)]
    rows += [_round_at(4018 * SECOND_NS, funding="MIXED")]
    view, tables = _fixture(rows)
    account = _prepare(view, tables)
    batch, coverage = _build(account)
    empty, gaming = [coverage[row["session_id"]] for row in tables["sessions"]]
    assert len(coverage) == 2 and empty["eligible_rounds"] == 0
    assert empty["modeled_rounds"] == 0 and empty["last_eligible_round_position"] is None
    assert batch.lengths == (5, 5)
    assert [sequence.funding for sequence in batch.sequences] == ["REAL", "BONUS"]
    assert [sequence.round_positions.tolist() for sequence in batch.sequences] == [list(range(1, 6)), list(range(12, 17))]
    assert gaming["source_blocks"] == 4
    assert gaming["warmup_rounds"] == 4 and gaming["short_fragments"] == 2 and gaming["short_fragment_rounds"] == 4
    assert gaming["eligible_rounds"] == 18 and gaming["last_eligible_round_position"] == 17
    assert gaming["by_funding"]["MIXED"]["eligible_rounds"] == 1
    bad = [tables["gaming_blocks"][0] | {"last_round_source_order": 99}, *tables["gaming_blocks"][1:]]
    with pytest.raises(ValueError, match="Common gaming block"):
        _prepare(view, tables | {"gaming_blocks": bad})


def test_missing_and_unrepresentable_emissions_reset_the_warmup():
    rows = [_round_at(i * SECOND_NS) for i in range(20)]
    account = _prepare(*_fixture(rows))
    original = account.blocks[0]
    native_net = list(original.native_net)
    native_net[6] = None
    native_net[13] = Decimal("1e-1000")
    native_net[14] = Decimal("1e1000")
    block = replace(original, native_net=tuple(native_net))
    batch, records = _build(replace(account, blocks=(block,)))
    assert batch.lengths == (5, 5)
    assert [sequence.round_positions.tolist() for sequence in batch.sequences] == [
        [1, 2, 3, 4, 5], [8, 9, 10, 11, 12],
    ]
    row = records[account.sessions[0]]
    assert row["unscorable_rounds"] == 3 and row["missing_emission_boundaries"] == 2
    assert row["warmup_rounds"] == 3 and row["short_fragment_rounds"] == 4 and row["modeled_rounds"] == 10
    assert row["last_eligible_time_ns"] - batch.sequences[-1].time_ns[-1] == 7 * SECOND_NS


def test_eur_conversion_preserves_exact_signed_native_net_and_no_export_rounding():
    rows = [_round_at(i * SECOND_NS, stake="0.03", payout="0.02") for i in range(6)]
    view, tables = _fixture(rows)
    with localcontext(prec=3):
        account = _prepare(replace(view, currency="BRL"), tables)
    rate = Decimal("0.1546835745902619930613709773896399")
    assert account.blocks[0].native_net[1] == Decimal("-0.01")
    with localcontext(prec=80):
        assert account.blocks[0].eur_net[1] == Decimal("-0.01") * rate
        assert account.eur_positive_stake_median == Decimal("0.03") * rate
    batch, rows = _build(account, monetary="eur", references={"EUR": Decimal(1)})
    np.testing.assert_allclose(batch.X[0], [log1p(0.03 * float(rate)), asinh(-0.01 * float(rate)), log1p(1)])
    assert rows[account.sessions[0]]["fx_status_counts"] == {"converted": 6}


def test_reference_support_is_fit_only_and_unusable_fx_is_explicit():
    view, tables = _fixture([_round_at(i * SECOND_NS) for i in range(6)])
    template = _prepare(view, tables)
    rare = _prepare(replace(view, currency="MXN"), tables)
    invalid_fx = _prepare(replace(view, currency="GBP"), tables)
    fit = tuple(replace(template, key=f"e-{i}", positive_stake_median=Decimal(i),
                        eur_positive_stake_median=Decimal(i)) for i in range(1, 6))
    fit += (replace(rare, key="mxn-one"),)
    assert fit_references(fit, "native") == {"EUR": Decimal(3)}
    assert reference_support(fit, "native") == {"EUR": 5, "MXN": 1}
    assert fit_references(fit, "eur") == {"EUR": Decimal("2.5")}
    assert reference_support(fit, "eur") == {"EUR": 6}
    for policy in ("A", "B"):
        native, details = _build(rare, policy=policy, references=fit_references(fit, "native"))
        assert native.lengths == () and details[rare.sessions[0]]["unsupported_currency_rounds"] == 6
        pooled, details = _build(rare, policy=policy, monetary="eur", references=fit_references(fit, "eur"))
        assert pooled.lengths == (5,) and not details[rare.sessions[0]]["unusable_fx_rounds"]
        unsupported, details = _build(invalid_fx, policy=policy, monetary="eur", references=fit_references(fit, "eur"))
        assert unsupported.lengths == () and details[invalid_fx.sessions[0]]["unusable_fx_rounds"] == 6
        assert details[invalid_fx.sessions[0]]["fx_status_counts"] == {"unsupported_currency": 6}
