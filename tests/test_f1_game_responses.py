"""Hand-derived game-conditioned trigger windows and financial endpoint cases."""

from decimal import Decimal

import pytest

pytest.importorskip("pyarrow")

from gambling_research.features.f1_financial import summarize_financial
from gambling_research.features.f1_game_responses import (
    LINK_FINANCIAL_COVERAGE,
    STATE_RESPONSE_COVERAGE,
    STATE_RESPONSE_FEATURES,
    describe_link_financial,
    describe_state_responses,
)
from gambling_research.features.f1_inputs import Round, Session, SourceEvent
from gambling_research.features.f1_state_core import summarize_play
from gambling_research.features.f1_transition import extract_transitions
from gambling_research.features.family_publication import encode_table
from test_f1_session import FX, GAP, SECOND, TABLE_SPECS


def _round(position, stake, payout=None, *, funding="REAL", block="b", segment=0):
    stake = Decimal(stake)
    return Round(position, position * SECOND, segment, funding, stake,
                 Decimal(payout) if payout is not None else stake, block)


def _event(position, kind, *, segment=0):
    if kind == "deposit":
        return SourceEvent(position, position * SECOND, segment, "DepositWithdraw", Decimal("5"))
    return SourceEvent(position, position * SECOND, segment, "UpdateBonusBalance", Decimal("3"), "balance_credit")


def _session(key, blocks, events=()):
    entries = sorted([*events, *(round_ for block in blocks for round_ in block)], key=lambda row: row.position)
    return Session("a" * 64, key * 64, entries[0].position, entries[-1].position, entries[0].segment,
                   entries[-1].segment, "elapsed_gap", "elapsed_gap", GAP, blocks, events)


def _control(session, *, horizon=10, currency="EUR"):
    play = summarize_play(session, fx=FX, currency=currency, horizon=horizon, win_multiple=Decimal(10))
    finances, diagnostics = summarize_financial(session, play.financial_evidence, fx=FX, currency=currency)
    return play.features | finances, play.coverage | diagnostics, play.terminal


def _describe(session, games, *, horizon=10, currency="EUR"):
    original, coverage, terminal = _control(session, horizon=horizon, currency=currency)
    result, observed_terminal, pairs = describe_state_responses(
        session, games, fx=FX, currency=currency, horizon=horizon, win_multiple=Decimal(10),
        original=original, original_coverage=coverage,
    )
    assert observed_terminal == terminal
    assert set(result) == set(STATE_RESPONSE_FEATURES) | set(STATE_RESPONSE_COVERAGE)
    for specs in (STATE_RESPONSE_FEATURES, STATE_RESPONSE_COVERAGE):
        key = {"player_id": session.player_id, "session_id": session.session_id}
        encode_table("session_id", specs, [key | {name: result[name] for name in specs}])
    return result, pairs


def test_strict_response_stops_at_first_switch_and_counts_returns_as_composition():
    rounds = tuple(_round(i, stake, "20" if i == 0 else None) for i, stake in enumerate((2, 3, 1, 7)))
    session = _session("b", (rounds,))
    row, _ = _describe(session, dict(enumerate(("A", "A", "B", "A"))))
    prefix = "REAL_game_win_"
    assert row[prefix + "unrestricted_partial"] == row[prefix + "strict_partial"] == 1
    assert row[prefix + "unrestricted_partial_relative_mean"] == pytest.approx(5 / 6)
    assert row[prefix + "strict_partial_relative_mean"] == pytest.approx(1 / 2)
    assert row[prefix + "strict_complete_relative_mean"] is None
    assert row[prefix + "strict_partial_vs_unrestricted_relative_difference_mean"] == pytest.approx(-1 / 3)
    assert row[prefix + "post_switches_mean"] == 2
    assert row[prefix + "post_distinct_games_mean"] == 2
    assert row[prefix + "post_trigger_game_share_mean"] == pytest.approx(2 / 3)


def test_complete_followup_can_have_no_strict_followup_or_shared_game():
    rounds = tuple(_round(i, "2", "0" if i == 10 else None) for i in range(21))
    session = _session("b", (rounds,))
    row, _ = _describe(session, {i: "A" if i <= 10 else "B" for i in range(21)})
    prefix = "REAL_game_loss_"
    assert row[prefix + "unrestricted_complete"] == 1
    assert row[prefix + "strict_complete"] == 0
    assert row[prefix + "strict_partial"] == 0
    assert row[prefix + "strict_zero"] == 1
    assert row[prefix + "unrestricted_complete_relative_mean"] == 0
    assert row[prefix + "strict_complete_relative_mean"] is None
    assert row[prefix + "matched_prepost_no_shared_games"] == 1
    assert row[prefix + "prepost_shared_pre_share_mean"] == row[prefix + "prepost_shared_post_share_mean"] == 0
    assert row[prefix + "matched_prepost_relative_mean"] is None
    assert row[prefix + "strict_followup_vs_unrestricted_relative_count"] == 0


def test_fixed_origin_weights_can_reverse_unrestricted_change_direction():
    stakes = [1] * 8 + [10] * 2 + [2] + ["0.5"] * 2 + [9] * 8
    games = dict(enumerate(["A"] * 8 + ["B"] * 2 + ["A"] + ["A"] * 2 + ["B"] * 8))
    session = _session("b", (tuple(_round(i, stake, "20" if i == 10 else None) for i, stake in enumerate(stakes)),))
    row, _ = _describe(session, games)
    prefix = "REAL_game_win_"
    assert row[prefix + "unrestricted_prepost_eur_mean"] == pytest.approx(7.3 - 2.8)
    assert row[prefix + "matched_prepost_eur_mean"] == pytest.approx(2.2 - 2.8)
    assert row[prefix + "matched_prepost_relative_mean"] == pytest.approx(-3 / 14)
    assert row[prefix + "matched_prepost_vs_unrestricted_eur_opposite_sign"] == 1
    assert row[prefix + "matched_prepost_vs_unrestricted_eur_difference_mean"] == pytest.approx(-5.1)
    assert row[prefix + "matched_prepost_vs_unrestricted_eur_magnitude_difference_mean"] == pytest.approx(-3.9)
    assert row[prefix + "prepost_shared_games_mean"] == 2
    assert row[prefix + "prepost_distinct_games_mean"] == 2
    assert row[prefix + "prepost_equal_composition"] == 0
    assert row[prefix + "shared_game_eur_mean"] == pytest.approx((-0.5 - 1) / 2)
    assert row[prefix + "strict_prepost_windows"] == 0


@pytest.mark.parametrize("stake,baseline_change", ((0, 2), (1, 1)))
def test_uninterrupted_paired_windows_separate_zero_pre_denominator_from_eur(stake, baseline_change):
    rounds = tuple(
        _round(i, stake if i < 10 else 2, "20" if i == 10 else None)
        for i in range(21)
    )
    session = _session("b", (rounds,))
    row, _ = _describe(session, dict.fromkeys(range(21), "A"))
    prefix = "REAL_game_win_"
    assert row[prefix + "strict_complete_relative_mean"] == 0
    assert row[prefix + "strict_prepost_windows"] == row[prefix + "matched_prepost_windows"] == 1
    assert row[prefix + "matched_prepost_eur_mean"] == baseline_change
    assert row[prefix + "matched_prepost_positive_denominator"] == int(stake > 0)
    assert row[prefix + "matched_prepost_relative_mean"] == (1 if stake else None)
    assert row[prefix + "prepost_equal_composition"] == 1


def test_trigger_responses_keep_funding_and_conservative_blocks_separate():
    rounds = (
        (_round(0, 2, 0),),
        (_round(2, 5, block="c", segment=1),),
        (_round(3, 7, 70, block="d", segment=1, funding="BONUS"),),
        (_round(4, 7, block="e", segment=1, funding="MIXED"),),
    )
    session = _session("b", rounds)
    row, _ = _describe(session, {0: "A", 2: "A", 3: "A", 4: "A"})
    assert row["REAL_game_loss_unrestricted_zero"] == row["REAL_game_loss_strict_zero"] == 1
    assert row["BONUS_game_win_unrestricted_zero"] == row["BONUS_game_win_strict_zero"] == 1
    assert row["MIXED_game_win_triggers"] == 0


@pytest.mark.parametrize("currency", ("EUR", "ZZZ"))
def test_within_financial_preserves_associations_and_only_uses_accepted_stake_endpoint(currency):
    rounds = (_round(0, 2, 0), _round(5, 3), _round(6, 2, 0))
    session = _session("b", (rounds,), tuple(_event(i, kind) for i, kind in (
        (1, "credit"), (2, "credit"), (3, "deposit"), (4, "credit"), (7, "deposit"),
    )))
    row, pairs = _describe(session, {0: "A", 5: "B", 6: "A"}, currency=currency)
    deposit, credit = "REAL_game_within_deposit_", "REAL_game_within_bonus_credit_"
    assert row[deposit + "association_count"] == row[credit + "association_count"] == 2
    assert row[deposit + "followup_count"] == row[deposit + "endpoint_count"] == 1
    assert row[credit + "followup_count"] == row[credit + "endpoint_count"] == 2
    assert row[deposit + "different_game_count"] == 1
    assert row[credit + "different_game_count"] == 2
    assert row[credit + "stake_relative_mean"] == pytest.approx(0.5)
    assert row[credit + "stake_eur_mean"] == (1 if currency == "EUR" else None)
    assert row[credit + "primary_increase_relative_pass"] == 2
    assert row[credit + "primary_increase_both"] == (2 if currency == "EUR" else 0)
    assert row[credit + "primary_increase_unavailable"] == (0 if currency == "EUR" else 2)
    assert [(kind, left.position, right.position) for kind, left, right, _ in pairs] == [
        ("bonus_credit", 0, 5), ("bonus_credit", 0, 5), ("deposit", 0, 5),
    ]


def _link(origin, destination, context, games):
    old_states, terminals = [], {}
    for session in (origin, destination):
        state, _, terminal = _control(session)
        old_states.append({"player_id": session.player_id, "session_id": session.session_id} | state)
        terminals[session.session_id] = terminal
    link_key = "d" * 64
    links = [{"transition_id": link_key, "player_id": origin.player_id, "from_session_id": origin.session_id,
              "to_session_id": destination.session_id, "structurally_eligible": True}]
    old_links, old_coverage = extract_transitions(
        (origin, destination), old_states, terminals, links, {link_key: context}, fx=FX, currency="EUR",
        state_fields=TABLE_SPECS["states"][1],
    )
    row, pairs = describe_link_financial(origin, destination, terminals[origin.session_id], context, games, fx=FX,
                                        currency="EUR", original=old_links[0], original_coverage=old_coverage[0])
    assert set(row) == set(LINK_FINANCIAL_COVERAGE)
    encode_table("transition_id", LINK_FINANCIAL_COVERAGE,
                 [{"player_id": origin.player_id, "transition_id": link_key} | row])
    return row, pairs


@pytest.mark.parametrize("destination_funding", (None, "BONUS", "REAL"))
def test_adjacent_link_preserves_prefix_resets_and_first_destination_round(destination_funding):
    origin = _session("b", ((_round(0, 2, 0),),))
    blocks = ()
    if destination_funding is not None:
        blocks = ((_round(5, 3, funding=destination_funding, block="c"),), (_round(6, 9, block="d"),))
    destination = _session("c", blocks, (_event(3, "deposit"), _event(4, "credit")))
    row, pairs = _link(origin, destination, (_event(1, "credit"), _event(2, "credit")), {0: "A", 5: "B", 6: "A"})
    deposit, credit = "REAL_game_cross_deposit_", "REAL_game_cross_bonus_credit_"
    assert row[deposit + "association_count"] == 1
    assert row[credit + "association_count"] == 2
    assert row[deposit + "followup_count"] == int(destination_funding is not None)
    assert row[credit + "followup_count"] == 2 * int(destination_funding is not None)
    assert row[deposit + "endpoint_count"] == int(destination_funding == "REAL")
    assert row[credit + "different_game_count"] == 2 * int(destination_funding == "REAL")
    assert row[credit + "stake_relative_mean"] == (0.5 if destination_funding == "REAL" else None)
    assert row["BONUS_game_cross_deposit_association_count"] is None
    assert len(pairs) == (3 if destination_funding == "REAL" else 0)
    assert {right.position for _, _, right, _ in pairs} == ({5} if destination_funding == "REAL" else set())


def test_original_trigger_parity_guard_rejects_different_control_counts():
    session = _session("b", ((_round(0, 2, 0),),))
    original, coverage, _ = _control(session)
    original["REAL_loss_triggers"] = 0
    with pytest.raises(ValueError, match="accepted original evidence for REAL_loss_triggers"):
        describe_state_responses(session, {0: "A"}, fx=FX, currency="EUR", horizon=10, win_multiple=Decimal(10),
                                 original=original, original_coverage=coverage)
