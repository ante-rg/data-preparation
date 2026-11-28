"""Population adapters retain exact common alignment, projection and cache behavior."""

from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pandas as pd
import pytest

pa = pytest.importorskip("pyarrow")

from gambling_research.behavioral.config import BehavioralConfig
from gambling_research.eda.coverage import prepare_player_view
from gambling_research.features import f2_session_cache
from gambling_research.features.common_data import ACCOUNT_NAMESPACE, ResearchIdentity, prepare_common_account
from gambling_research.features.fixed_fx import FixedFXSnapshot
from gambling_research.normalization import normalize
from gambling_research.population.f012 import (
    F2_RUN_SCHEMA,
    derive_f2,
    extract_f01,
    extract_f2_account,
    open_f2_shard,
    project_f1_control,
    publish_f2_shard,
    representation_dictionary,
)
from test_activity_topology import EDA, VALIDATION

ROOT = Path(__file__).resolve().parents[1]
SECOND = 1_000_000_000
GAP_NS = 3_600 * SECOND
START = pd.Timestamp("2026-01-01T00:00:00Z")
FX = FixedFXSnapshot.load(ROOT / "config/fx_eur_nbk_2026-11-26_v1.toml")
CONFIG = BehavioralConfig.load(ROOT / "config/behavioral.toml")
COMMON = sha256(b"synthetic common shard").hexdigest()
SOURCE = sha256(b"synthetic locked source").hexdigest()
PACE = "REAL_inter_round_seconds__PD_PeriodicityWang_th0_01"
STAKE = "REAL_stake__PD_PeriodicityWang_th0_01"


def _account(player, rows):
    records = []
    for index, (seconds, game, stake, payout, funding) in enumerate(rows):
        records.append({
            "player_id": player, "event_id": f"{player}-{index}", "event_order": str(index + 1),
            "timestamp": (START + pd.Timedelta(seconds, unit="s")).isoformat(),
            "event_type": "ROUND" if game else "DepositWithdraw",
            "game_id": game, "bet_amount": stake, "win_amount": payout,
            "funding_source": funding, "amount": "" if game else "7", "balance_after": "",
        })
    view = prepare_player_view(f"{player}.csv", player, "EUR", normalize(pd.DataFrame(records)), VALIDATION, EDA,
                               record_numbers=list(range(2, len(records) + 2)))
    prepared = prepare_common_account(
        view, source_package="p1", namespace=ACCOUNT_NAMESPACE, currency_status="known",
        fx=FX, identity=ResearchIdentity(b"population-f012" * 3),
    )
    return view, prepared


def _f01(player, rows):
    view, prepared = _account(player, rows)
    return extract_f01(view, prepared, fx=FX, config=CONFIG, gaming_gap_ns=GAP_NS)


def test_f0_and_both_f1_representations_project_exact_coverage_and_features():
    result = _f01("a", [
        (0, "first", "2", "0", "REAL"),
        (5, "second", "3", "3", "REAL"),
        (10, "second", "4", "8", "BONUS"),
        (7200, "", "", "", ""),
    ])
    f0 = result.f0["states"].to_pylist()
    control = result.f1_control
    control_states = control["states"].to_pylist()
    game_states = result.f1_game["states"].to_pylist()
    assert [(row["REAL_rounds"], row["REAL_net_gambling_result_eur"]) for row in f0] == [
        (2, Decimal("-2.00")), (0, Decimal("0.00")),
    ]
    assert control_states[0]["REAL_losing_rounds"] == 1
    assert control_states[0]["REAL_loss_complete"] == 0
    coverage = result.f1_game["state_coverage"].to_pylist()
    assert coverage[0]["REAL_game_adjacent_cross_game_mean_delta_eur"] == 1
    assert coverage[0]["REAL_game_adjacent_cross_game_mean_relative_delta"] == 0.5
    assert game_states[0]["REAL_game_adjacent_cross_game_primary_increase_fraction"] == 1
    assert game_states[1]["REAL_game_adjacent_cross_game_primary_increase_fraction"] is None
    assert control["state_coverage"]["financial_only"].to_pylist() == [False, True]
    assert [result.f0[name].num_columns - 2 for name in ("states", "transitions")] == [66, 117]
    assert [control[name].num_columns - 2 for name in ("states", "transitions")] == [156, 213]
    assert [result.f1_game[name].num_columns - 2 for name in ("states", "transitions")] == [177, 240]
    assert result.telemetry["f1_projection_avoided_typed_bytes"] == sum(table.nbytes for table in control.values())
    for name, table in control.items():
        dictionary = representation_dictionary("F1/session-behavior-v1")["tables"][name]
        assert table.schema.names == [row["name"] for row in dictionary["fields"]]
        assert [str(field.type) for field in table.schema] == [row["physical_type"] for row in dictionary["fields"]]
        assert table.equals(result.f1_game[name].select(table.column_names), check_metadata=True)
    with pytest.raises(ValueError, match="game-aware F1 schema"):
        project_f1_control(result.f1_game | {"states": control["states"]})


def test_f1_history_has_past_only_reference_and_future_append_invariance():
    prefix = [(i, "history", "2", "2", "REAL") for i in range(21)]
    prefix.extend((30 + i, "other", "4", "4", "REAL") for i in range(10))
    prefix.extend((60 + i, "history", "3", "3", "REAL") for i in range(10))
    before = _f01("a", prefix)
    after = _f01("a", prefix + [(7200, "history", "500", "500", "REAL")])
    left, right = before.history.to_pylist()
    assert (left["origin_position"], left["destination_position"], left["first_observed_game_visit"]) == (20, 21, True)
    assert (right["origin_position"], right["destination_position"], right["prior_count"]) == (30, 31, 21)
    assert right["prior_median_eur"] == 2
    assert right["rounds_10_median_eur"] == 3
    assert right["rounds_10_delta_from_prior_median_eur"] == 1
    assert before.history.equals(after.history, check_metadata=True)
    assert before.f1_game["states"].equals(after.f1_game["states"].slice(0, 1), check_metadata=True)


def _catch22_history():
    return [(i * i, "first" if i < 20 else "second", str(1 + (i * 13) % 11), str((i * 7) % 19), "REAL")
            for i in range(38)]


def test_f2_computes_one_backend_call_per_shared_eligible_run(monkeypatch):
    calls = []
    estimate = f2_session_cache._catch22

    def observed(values):
        calls.append(len(values))
        return estimate(values)

    monkeypatch.setattr(f2_session_cache, "_catch22", observed)
    view, common = _account("a", _catch22_history())
    evidence = extract_f2_account(view, common, source_sha256=SOURCE)
    assert evidence.runs.schema.equals(F2_RUN_SCHEMA, check_metadata=True)
    assert evidence.statistics["total_requests"] == 14
    assert evidence.statistics["unique_runs"] == 13
    assert evidence.statistics["catch22_calls"] == 5
    assert evidence.statistics["reused_catch22_calls"] == 1
    assert sorted(calls) == [37, 37, 38, 38, 38]
    pace = [row for row in evidence.runs.to_pylist() if row["signal"] == "inter_round_seconds"]
    assert len(pace) == 1 and pace[0]["policies"] == ["A", "B"]
    assert pace[0]["first_position"] == 1 and pace[0]["predecessor_position"] == 0
    for weight in (1, 2, 3):
        a = derive_f2(common, evidence.runs, f"F2-A{weight}")
        b = derive_f2(common, evidence.runs, f"B{weight}")
        assert a["states"][STAKE][0].as_py() is not None
        assert b["states"][STAKE][0].as_py() is None
        assert a["states"][PACE].equals(b["states"][PACE])
        assert a["state_coverage"][f"contributing_runs__{STAKE}"][0].as_py() == 1
        assert b["state_coverage"][f"contributing_runs__{STAKE}"][0].as_py() == 0
    assert len(calls) == 5


def test_f2_cache_shards_verify_bindings_and_derive_the_same_ordered_values(tmp_path):
    accounts = []
    for player, rows in (("a", _catch22_history()), ("b", [(7200, "", "", "", "")])):
        view, common = _account(player, rows)
        source = sha256(player.encode()).hexdigest()
        accounts.append((common, extract_f2_account(view, common, source_sha256=source)))
    ordered_sources = [(record.player_id, record.source_sha256) for _, record in accounts]
    directory = tmp_path / "cache"
    verified = publish_f2_shard(directory, (row for _, row in accounts),
                                common_sha256=COMMON, ordered_sources=ordered_sources)
    assert verified.table.equals(pa.concat_tables([record.runs for _, record in accounts]), check_metadata=True)
    joined = {name: [row for common, _ in accounts for row in common.tables[name]]
              for name in ("sessions", "session_links")}
    for variant in ("A2", "B3"):
        all_tables = derive_f2(joined, verified.table, variant)
        separate = [derive_f2(common, record.runs, variant) for common, record in accounts]
        for name, table in all_tables.items():
            assert table.equals(pa.concat_tables([tables[name] for tables in separate]), check_metadata=True)
    with pytest.raises(ValueError, match="common and source binding"):
        open_f2_shard(directory, common_sha256=SOURCE, ordered_sources=ordered_sources,
                      expected_manifest_sha256=verified.manifest_sha256)
    with pytest.raises(ValueError, match="common and source binding"):
        open_f2_shard(directory, common_sha256=COMMON, ordered_sources=reversed(ordered_sources),
                      expected_manifest_sha256=verified.manifest_sha256)
    with pytest.raises(ValueError, match="ordered shard sources"):
        publish_f2_shard(tmp_path / "wrong", (row for _, row in accounts),
                         common_sha256=COMMON, ordered_sources=reversed(ordered_sources))
    runs = directory / "runs.parquet"
    runs.write_bytes(runs.read_bytes() + b"corruption")
    with pytest.raises(ValueError, match="SHA-256"):
        open_f2_shard(directory, common_sha256=COMMON, ordered_sources=ordered_sources,
                      expected_manifest_sha256=verified.manifest_sha256)


def test_account_worker_completion_order_does_not_change_ordered_f012():
    from concurrent.futures import ThreadPoolExecutor
    from gambling_research.population.scope import shards

    histories = {"a": _catch22_history(), "b": [(0, "A", "1", "0", "REAL"), (7200, "", "", "", "")]}

    def work(player):
        view, common = _account(player, histories[player])
        families = extract_f01(view, common, fx=FX, config=CONFIG, gaming_gap_ns=GAP_NS)
        f2_cache = extract_f2_account(view, common, source_sha256=sha256(player.encode()).hexdigest())
        return player, (families.f0, families.f1_game, derive_f2(common, f2_cache.runs, "F2-A2"))

    ordered = tuple(histories)
    serial = dict(work(player) for player in ordered)
    with ThreadPoolExecutor(max_workers=2) as pool:
        scheduled = dict(pool.map(work, reversed(ordered)))
    for family in range(3):
        for name in ("states", "transitions", "state_coverage", "transition_coverage"):
            expected = pa.concat_tables([serial[player][family][name] for player in ordered])
            fragments = []
            for group in shards(ordered, 1):
                fragments.append(pa.concat_tables([scheduled[player][family][name] for player in group]))
            actual = pa.concat_tables(fragments)
            assert actual.equals(expected, check_metadata=True)


@pytest.mark.parametrize("operation", ["common", "f01", "f2"])
def test_account_evidence_recovers_after_kernel_interruption(tmp_path, monkeypatch, operation):
    from types import SimpleNamespace
    from gambling_research.population import extract
    from gambling_research.population.checkpoint import StageCheckpoint

    view, prepared = _account("a", _catch22_history())
    player = prepared.tables["players"][0]["player_id"]
    item = SimpleNamespace(provider_id="a", currency="EUR", currency_status="known", source_package="p1",
                           source_sha256=SOURCE)
    runner = object.__new__(extract.AccountEvidence)
    runner.freeze_sha256 = None
    runner.opener = SimpleNamespace(open=lambda *_, **__: (None, item))
    runner.scope = SimpleNamespace(namespace=ACCOUNT_NAMESPACE, topology=("activity-v1", 60, 60))
    runner.identity = ResearchIdentity(b"population-f012" * 3)
    runner.fx, runner.behavioral, runner.validation, runner.eda = FX, CONFIG, VALIDATION, EDA
    runner.locked = SimpleNamespace(rows={player: {"player_id": player, "split": "train", "split_version": "fixture"}})
    runner.strata = {player: ("p1", 0)}
    monkeypatch.setattr(extract, "prepare_history", lambda *_: view)

    checkpoint = tmp_path / "account"
    execute = lambda scratch: runner._produce(player, scratch)
    module, function = {"common": (extract, "prepare_common_account"),
                        "f01": (extract.f012, "extract_f01"), "f2": (extract.f012, "extract_f2_account")}[operation]

    def interrupt(*args, **kwargs):
        raise InterruptedError(operation)

    with monkeypatch.context() as patch:
        patch.setattr(module, function, interrupt)
        with pytest.raises(InterruptedError, match=operation):
            StageCheckpoint.run(checkpoint, {"account": player}, execute)
    assert not checkpoint.exists()
    result, reused = StageCheckpoint.run(checkpoint, {"account": player}, execute)
    assert not reused and result.record["evidence"]["eligible_rounds"] == 38
    assert result.record["evidence"]["f2"]["catch22_calls"] == 5
    _, reused = StageCheckpoint.run(checkpoint, {"account": player}, interrupt)
    assert reused
