"""Contract checks for source access, published dependency verification and game analytics."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from audit.common_session_pilot import _load_training_view
from audit import f2_session_pilot as pilot
from gambling_research.features.f2_game_analysis import GameSwitchAnalysis


def _round(game_id, stake, seconds):
    return SimpleNamespace(game_id=game_id, stake=Decimal(stake), timestamp_ns=seconds * 1_000_000_000)


def test_game_analysis_scope_and_account_weights():
    analysis = GameSwitchAnalysis()
    analysis.observe_block("USD", {"funding_source": "REAL", "session_id": "s1"},
                           [_round("a", "0", 0), _round("a", "2", 1), _round("b", "6", 1), _round("b", "6", 3)])
    analysis.observe_block("USD", {"funding_source": "BONUS", "session_id": "s1"}, [_round("c", "1", 3)])
    analysis.finish_account([{"session_id": "s1"}, {"session_id": "financial"}])
    analysis.observe_block("JPY", {"funding_source": "REAL", "session_id": "s2"},
                           [_round("a", "1", 0), _round("b", "1", 8)])
    analysis.finish_account([{"session_id": "s2"}])
    output = analysis.report()
    overall = output["overall_counts"]
    assert (overall["adjacent_pairs"], overall["game_changes"]) == (4, 2)
    assert overall["equal_account_game_change_fraction"] == pytest.approx(2 / 3)
    assert (overall["affected_sessions"], overall["affected_accounts"]) == (2, 2)
    assert overall["distinct_games_per_session_histogram"] == {0: 1, 2: 1, 3: 1}
    real = output["funding"]["REAL"]
    assert real["same_game_sequence_length_histogram"] == {1: 2, 2: 2}
    assert real["adjacent_pair_groups"]["same_game"]["zero_denominator_exclusions"] == 1
    switches = real["adjacent_pair_groups"]["game_change"]
    assert switches["stake_changes"] == 1
    distributions = switches["distributions"]
    assert distributions["elapsed_seconds"]["equal_account_weighted"]["median"] == 0
    assert distributions["elapsed_seconds"]["record_weighted"]["median"] == 4
    assert distributions["absolute_native_stake_change_by_currency"]["USD"]["record_weighted"]["mean"] == 4
    assert distributions["absolute_native_stake_change_by_currency"]["JPY"]["record_weighted"]["mean"] == 0


@pytest.mark.parametrize("split", ["validation", "internal_test", None])
def test_training_admission_rejects_before_looking_up_history(split):
    # No accounts mapping, identity or loader input is present. Any attempted lookup would fail differently.
    locked = SimpleNamespace(rows={"account": {"player_id": "account", "split": split}})
    with pytest.raises(ValueError, match="locked Training"):
        _load_training_view(locked, "account", None, None, None)


def test_f2_read_requires_exact_cache_and_representation(monkeypatch):
    binding = {"scope": "training_only_pilot"}
    cache = SimpleNamespace(manifest_sha256="a" * 64,
                            manifest={"artifacts_sha256": {"runs.parquet": "b" * 64}, "input_binding": binding})
    manifest = {"family": "F2", "family_version": "session-catch22-v1-A1",
                "training_cache_dependency": pilot._cache_dependency(cache),
                "training_input_binding": binding,
                "configuration": pilot._variant_configuration("A1")}
    fake = SimpleNamespace(manifest=manifest)
    monkeypatch.setattr(pilot, "read_family", lambda *_: fake)
    assert pilot._read_bound_variant("A1", "A1", None, cache) is fake
    with pytest.raises(ValueError, match="authenticated"):
        pilot._verify_cache_binding(cache, {"scope": "training_profile"})
    manifest["training_cache_dependency"]["manifest_sha256"] = "c" * 64
    with pytest.raises(ValueError, match="verified cache dependency"):
        pilot._read_bound_variant("A1", "A1", None, cache)
