"""Hand-derived checks for discovery isolation and frozen activity-session motifs."""

from collections import Counter
from dataclasses import dataclass

import pytest

from gambling_research.features.f3_session_mining import discovery_accounts, score_session, split_accounts
from gambling_research.features.f3_v2_mining import discover_v2, select_v2
from gambling_research.features.f3_v2_tokens import Token


LOSS = "ROUND_LOSS_REAL"
WIN = "ROUND_WIN_REAL"
DEPOSIT = "DEPOSIT"
WITHDRAWAL = "WITHDRAWAL"
CONTIGUOUS = {"max_skips": 0, "max_seconds": None}
BOUNDED = {"max_skips": 2, "max_seconds": 1800}


@dataclass(frozen=True)
class Account:
    key: str
    stratum: tuple[str, int]


def _roster():
    return [
        Account(f"{package}-{band}-{ordinal:02}", (package, band))
        for package in ("p1", "p2")
        for band in range(5)
        for ordinal in range(24)
    ]


def _base(*events):
    return events, -1, ""


def _fragment(*events):
    return tuple(Token(event, 0, position) for position, event in enumerate(events))


def _values(score):
    return (score.presence, score.count, score.frequency, score.structural_starts,
            score.evaluable_starts, score.unresolved_starts)


def test_internal_split_preserves_package_and_size_strata_and_rejects_changes():
    roster = _roster()
    split = split_accounts(roster)
    assert split == split_accounts(reversed(roster))
    assert Counter(split.values()) == {"discovery": 192, "application": 48}
    application = Counter(account.stratum for account in roster if split[account.key] == "application")
    assert [[application[package, band] for band in range(5)] for package in ("p1", "p2")] == [
        [5, 5, 5, 5, 4], [5, 5, 5, 5, 4],
    ]
    key = next(iter(discovery_accounts(roster, split)))
    with pytest.raises(ValueError, match="frozen Training roster"):
        discovery_accounts(roster, split | {key: "application"})
    with pytest.raises(ValueError, match="Duplicate account"):
        split_accounts([*roster, roster[0]])


def test_discovery_support_and_portfolio_are_frozen_before_application_scoring():
    roster = _roster()
    split = split_accounts(roster)
    discovery = discovery_accounts(roster, split)
    histories = {}
    for key in split:
        if key not in discovery:
            histories[key] = (_fragment(WITHDRAWAL, DEPOSIT, WITHDRAWAL),)
        else:
            histories[key] = (
                _fragment(LOSS, WIN, LOSS), _fragment(LOSS, WIN),
                _fragment(LOSS, DEPOSIT), _fragment(DEPOSIT, DEPOSIT),
            )
    evidence = discover_v2({key: histories[key] for key in discovery},
                           **CONTIGUOUS, extended=False)
    ranking = select_v2(evidence)
    portfolio = select_v2(evidence, portfolio=True)
    assert ranking == portfolio == tuple(sorted((
        _base(LOSS, WIN), _base(WIN, LOSS), _base(LOSS, WIN, LOSS), _base(LOSS, DEPOSIT),
        _base(DEPOSIT, DEPOSIT),
    )))
    assert all(evidence.masks[pattern].bit_count() == 192 for pattern in ranking)
    assert _base(WITHDRAWAL, DEPOSIT) not in evidence.masks
    with pytest.raises(ValueError, match="discovery accounts"):
        select_v2(evidence, subset=set(split))
    sample = next(key for key in split if key not in discovery)
    scores, _ = score_session(histories[sample], ranking, **CONTIGUOUS, extended=False)
    assert all(_values(score) == (0, 0, 0.0, 3 - len(pattern[0]) + 1, 3 - len(pattern[0]) + 1, 0)
               for pattern, score in zip(ranking, scores, strict=True))


def test_bounded_matching_counts_distinct_overlapping_starts_and_exact_elapsed_hops():
    limit = 1_800_000_000_000
    fragment = (Token(LOSS, 0, 1), Token(LOSS, 0, 2), Token(WIN, limit, 4),
                Token(WIN, limit + 1, 5))
    patterns = (_base(LOSS, WIN), _base(LOSS, WIN, WIN))
    scores, diagnostics = score_session((fragment,), patterns, **BOUNDED, extended=False)
    assert tuple(map(_values, scores)) == ((1, 2, 2 / 3, 3, 3, 0), (1, 2, 1.0, 2, 2, 0))
    assert diagnostics["time_pruned_edges"] == 2
    scores, _ = score_session((fragment,), patterns, **CONTIGUOUS, extended=False)
    assert tuple(map(_values, scores)) == ((1, 1, 1 / 3, 3, 3, 0), (1, 1, 1 / 2, 2, 2, 0))


def test_missing_game_tie_and_pace_are_independent_for_same_base_pattern():
    fragment = (
        Token(LOSS, 0, 0),
        Token(WIN, 1, 1, (), ("GAME", "PACE")),
        Token(LOSS, 3, 2),
        Token(WIN, 3, 3, ("GAME_SWITCH", "PACE_TIE"), ("STAKE",)),
    )
    base = (LOSS, WIN)
    patterns = tuple((base, 1, item) for item in ("GAME_SWITCH", "PACE_TIE", "PACE_FASTER", "STAKE_STABLE"))
    scores, _ = score_session((fragment,), patterns, **CONTIGUOUS, extended=True)
    assert tuple(map(_values, scores)) == (
        (1, 1, 1 / 2, 3, 2, 1),
        (1, 1, 1 / 3, 3, 3, 0),
        (None, 0, 0.0, 3, 2, 1),
        (None, 0, 0.0, 3, 2, 1),
    )
    evidence = discover_v2({"sample": (fragment,)}, **CONTIGUOUS, extended=True)
    assert set(evidence.masks) == {
        _base(LOSS, WIN),
        ((LOSS, WIN), 1, "GAME_SWITCH"),
        ((LOSS, WIN), 1, "PACE_TIE"),
        _base(WIN, LOSS),
        _base(LOSS, WIN, LOSS),
        _base(WIN, LOSS, WIN),
        ((WIN, LOSS, WIN), 2, "GAME_SWITCH"),
        ((WIN, LOSS, WIN), 2, "PACE_TIE"),
        _base(LOSS, WIN, LOSS, WIN),
        ((LOSS, WIN, LOSS, WIN), 3, "GAME_SWITCH"),
        ((LOSS, WIN, LOSS, WIN), 3, "PACE_TIE"),
    }


def test_confirmed_bounded_alternative_wins_and_fragments_never_join():
    switched = ((LOSS, WIN), 1, "GAME_SWITCH")
    fragment = (Token(LOSS, 1, 0), Token(WIN, 2, 1, (), ("GAME",)),
                Token(WIN, 3, 2, ("GAME_SWITCH",)))
    scores, _ = score_session((fragment,), (switched,), **BOUNDED, extended=True)
    assert _values(scores[0]) == (1, 1, 1 / 2, 2, 2, 0)
    scores, _ = score_session((fragment[:2],), (switched,), **CONTIGUOUS, extended=True)
    assert _values(scores[0]) == (None, None, None, 1, 0, 1)
    scores, _ = score_session((fragment[:1], fragment[1:]), (switched,), **BOUNDED, extended=True)
    assert _values(scores[0]) == (0, 0, 0.0, 1, 1, 0)
    scores, _ = score_session((fragment[:1], fragment[1:2]), (switched,), **BOUNDED, extended=True)
    assert _values(scores[0]) == (None, None, None, 0, 0, 0)


def test_game_switch_requires_extended_single_modifier_grammar():
    fragment = _fragment(LOSS, WIN)
    with pytest.raises(ValueError, match="optional requirement"):
        score_session((fragment,), (((LOSS, WIN), 1, "GAME_SWITCH"),), **CONTIGUOUS, extended=False)
    with pytest.raises(ValueError, match="optional requirement"):
        score_session((fragment,), (((LOSS, WIN), 1, "GAME_SWITCH+STAKE_INCREASE"),),
                      **CONTIGUOUS, extended=True)
