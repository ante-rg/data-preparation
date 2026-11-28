import csv
import hashlib
import json
from decimal import Decimal
from pathlib import Path
import pytest
from gambling_research.config import ValidationConfig
from gambling_research.eda.config import EDAConfig
from gambling_research.eda.report import build_tables, safe_target, snapshot
from gambling_research.loader import load_dataset
from gambling_research.validation import validate_dataset
from test_validation import event, write_history


def dataset(tmp_path, rows):
    raw = tmp_path / "raw"
    raw.mkdir(exist_ok=True)
    write_history(raw, rows)
    (raw / "account_currency.csv").write_text("file,player_id,currency\np.csv,001,EUR\n")
    (raw / "issues.csv").write_text("file,reason\n")
    return raw, load_dataset(raw)


def analyze(ds, config=EDAConfig()):
    cfg = ValidationConfig()
    validation = validate_dataset(ds, cfg)
    return build_tables(ds, validation, config, cfg)


def rounds_at(minutes):
    from datetime import datetime, timedelta, timezone
    base = datetime(2026, 10, 1, tzinfo=timezone.utc)
    return [event(event_id=f"e{i}", event_order=str(i+1), timestamp=(base+timedelta(minutes=n)).isoformat())
            for i,n in enumerate(minutes)]


def test_financial_scopes_and_exact_arithmetic(tmp_path):
    rows = [event(bet_amount="0.10", win_amount="0.30"),
            event(event_id="2", event_order="2", funding_source="BONUS", bet_amount="2", win_amount="0"),
            event(event_id="3", event_order="3", funding_source="MIXED", bet_amount="1", win_amount="1"),
            event(event_id="4", event_order="4", event_type="DepositWithdraw", amount="10"),
            event(event_id="5", event_order="5", event_type="DepositWithdraw", amount="-3"),
            event(event_id="6", event_order="6", event_type="FreeRound", bet_amount="", win_amount="5"),
            event(event_id="7", event_order="7", event_type="UpdateBonusBalance", amount="4"),
            event(event_id="8", event_order="8", event_type="UpdateBonusBalance", amount="-2")]
    _, ds = dataset(tmp_path, rows)
    _, tables = analyze(ds)
    real = next(r for r in tables["round_financials"] if r["funding_source"] == "REAL")
    assert real["net_gambling_result"] == Decimal("0.20")
    assert real["std_stake_sample"] is None
    assert len(tables["round_financials"]) == 3
    tx = tables["transactions"][0]
    assert (tx["deposit_count"], tx["deposit_amount"], tx["withdrawal_amount"]) == (1,Decimal(10),Decimal(3))
    assert (tx["bonus_credit"],tx["bonus_debit"],tx["free_round_bonus_credit"]) == (Decimal(4),Decimal(2),Decimal(5))


def test_session_threshold_and_singletons(tmp_path):
    _, ds = dataset(tmp_path, rounds_at([0,10,40,71]))
    _, tables = analyze(ds, EDAConfig(export_event_intervals=True))
    sensitivity = {r["gap_minutes"]: r for r in tables["session_sensitivity"]}
    assert [sensitivity[g]["sessions"] for g in [15,30,60]] == [3,2,1]
    sessions = [r for r in tables["sessions"] if r["gap_minutes"] == 30]
    assert sessions[0]["duration_seconds"] == 40*60
    assert sessions[1]["duration_seconds"] == 0
    assert sessions[1]["rounds_per_elapsed_minute"] is None
    assert len(tables["round_intervals"]) == 3


def test_ambiguous_event_and_missing_orders_break_continuity(tmp_path):
    rows = rounds_at([0,1,2,3])
    rows[1]["event_type"] = "GameAction:bet"
    rows[3]["event_order"] = "6"
    _, ds = dataset(tmp_path, rows)
    _, tables = analyze(ds)
    assert all(r["sessions"] == 3 for r in tables["session_sensitivity"])
    assert tables["gap_summary"][0]["included_pairs"] == 0
    assert tables["exclusions"][0]["reason"] == "ambiguous_game_action"


def test_exclusive_window_and_future_append_invariance(tmp_path):
    rows = rounds_at([0,10,20])
    raw, ds = dataset(tmp_path, rows)
    config = EDAConfig(observation_start="2026-10-01T00:00:00Z", observation_end="2026-10-01T00:20:00Z")
    _, before = analyze(ds, config)
    write_history(raw, rows + [rounds_at([100])[0] | dict(event_id="future",event_order="4")])
    _, after = analyze(load_dataset(raw), config)
    for name in ["round_financials","transactions","sessions","session_financials","daily_activity","gap_summary","window_coverage","window_financials"]:
        assert before[name] == after[name]
    assert before["coverage"][0]["eligible_rounds"] == 2


def test_errors_block_history_but_wallet_diagnostics_do_not(tmp_path):
    raw, ds = dataset(tmp_path, rounds_at([0,1]))
    views, _ = analyze(ds)
    assert len(views) == 1
    write_history(raw, [event(timestamp="invalid")])
    views, tables = analyze(load_dataset(raw))
    assert not views
    assert "invalid_timestamp" in tables["exclusions"][0]["reason"]


def test_bad_metadata_blocks_analysis(tmp_path):
    raw, ds = dataset(tmp_path, [event()])
    (raw / "account_currency.csv").write_text("file,player_id,currency\np.csv,001,EUR\np.csv,001,BRL\n")
    views, tables = analyze(load_dataset(raw))
    assert not views
    assert "currency mapping" in tables["exclusions"][0]["reason"]


def test_no_rounds_and_empty_observation_window(tmp_path):
    _, ds = dataset(tmp_path, [event(event_type="selfexclusevOn", bet_amount="", win_amount="")])
    views, tables = analyze(ds)
    assert len(views) == 1
    assert not tables["round_financials"]
    assert all(r["sessions"] == 0 for r in tables["session_sensitivity"])
    _, tables = analyze(ds, EDAConfig(observation_end="2026-09-01T00:00:00Z"))
    assert tables["coverage"][0]["first_event_utc"] is None
    assert tables["coverage"][0]["window_events"] == 0


@pytest.mark.parametrize("kwargs", [dict(session_gap_minutes=(0,)),dict(session_gap_minutes=(float("nan"),)),dict(observation_end="2026-01-01"),dict(observation_start="2026-11-01T00:00:00Z",observation_end="2026-10-01T00:00:00Z")])
def test_bad_configuration(kwargs):
    with pytest.raises(ValueError):
        EDAConfig(**kwargs)


def test_symlink_and_raw_output_protection(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(raw, target_is_directory=True)
    for path in (raw / "eda", alias / "summary.md"):
        with pytest.raises(ValueError):
            safe_target(path, raw)


def test_cli_revalidates_and_exports_without_mutating_raw(tmp_path,monkeypatch):
    from gambling_research.cli import main
    raw, _ = dataset(tmp_path, rounds_at([0,10,40]))
    original = snapshot(raw)
    out = tmp_path / "reports"
    out.mkdir()
    (out / "validation.json").write_text('{"stale":true}')
    monkeypatch.setattr("sys.argv", ["validate", "all", "--raw",str(raw),"--out",str(out)])
    main()
    assert snapshot(raw) == original
    validation = json.loads((out / "validation.json").read_text())
    provenance = json.loads((out / "eda/provenance.json").read_text())
    assert validation["overall"]["events"] == 3
    assert provenance["raw_input_sha256"] == original
    assert provenance["eligible_rounds"] == 3
    for name in provenance["artifacts"]:
        assert (out / "eda" / name).is_file()
    assert (out / "eda/figures/overview.png").stat().st_size > 1000
    with (out / "eda/tables/round_financials.csv").open() as f:
        records = list(csv.DictReader(f))
    assert Decimal(records[0]["total_wagered"]) == Decimal("6.30")


def test_financial_events_do_not_extend_round_sessions(tmp_path):
    rows = rounds_at([0,20,40])
    rows[1].update(event_type="DepositWithdraw", amount="5", bet_amount="", win_amount="")
    _, ds = dataset(tmp_path, rows)
    _, tables = analyze(ds)
    assert next(r for r in tables["session_sensitivity"] if r["gap_minutes"] == 30)["sessions"] == 2
    assert tables["daily_activity"][0]["deposits"] == 1


def test_currencies_and_player_ids_are_never_pooled(tmp_path):
    raw, _ = dataset(tmp_path, [event()])
    write_history(raw, [event(player_id="002",event_id="other",bet_amount="100")], name="q.csv")
    (raw / "account_currency.csv").write_text("file,player_id,currency\np.csv,001,EUR\nq.csv,002,BRL\n")
    _, tables = analyze(load_dataset(raw))
    financials = {r["currency"]:r["total_wagered"] for r in tables["round_financials"]}
    assert financials == {"EUR":Decimal("2.10"),"BRL":Decimal(100)}
    assert len(tables["transactions"]) == 2
