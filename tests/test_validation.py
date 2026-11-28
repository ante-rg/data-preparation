import csv
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import pytest
from gambling_research.config import COLUMNS, ValidationConfig
from gambling_research.loader import load_dataset, load_file
from gambling_research.normalization import normalize, money, timestamp
from gambling_research.validation import validate_file, validate_dataset


def write_history(tmp_path, rows, name="p.csv", columns=COLUMNS):
    path = tmp_path / name
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in columns})
    return path


def event(**changes):
    row = dict(player_id="001", event_id="e1", event_order="1", timestamp="2026-10-01T00:00:00Z", event_type="ROUND", game_id="g", bet_amount="2.10", win_amount="0", amount="", balance_after="10", funding_source="REAL")
    return row | changes


def check(tmp_path, rows):
    return validate_file(load_file(write_history(tmp_path, rows)), ValidationConfig())


def codes(report):
    return {x["code"]: x for x in report["findings"]}


def test_raw_preserved_and_exact_decimal(tmp_path):
    path = write_history(tmp_path, [event(), event(event_id="e2", event_order="2", amount="", bet_amount="0")])
    before = path.read_bytes()
    source = load_file(path)
    parsed = normalize(source.raw)
    assert source.raw.player_id.iloc[0] == "001"
    assert parsed.bet_amount.iloc[0] == Decimal("2.10")
    assert parsed.amount.iloc[0] is None
    assert source.raw.amount.iloc[0] == ""
    assert source.raw.bet_amount.iloc[0] == "2.10"
    assert source.sha256 == hashlib.sha256(before).hexdigest()
    assert path.read_bytes() == before


@pytest.mark.parametrize("value", ["", "bad", "NaN", "Infinity", "-Infinity"])
def test_invalid_money_is_not_zero(value):
    assert money(value) is None


def test_timestamp_requires_timezone():
    assert timestamp("2026-01-01T00:00:00") is None
    assert timestamp("2026-01-01T03:00:00+03:00").hour == 0


def test_duplicates_order_and_timestamps(tmp_path):
    r = check(tmp_path, [event(), event(event_order="3", timestamp="2026-09-30T00:00:00Z"), event(event_order="3")])
    found = codes(r)
    assert found["duplicate_event_id"]["count"] == 3
    assert found["event_order_gap"]["count"] == 1
    assert found["event_order_not_increasing"]["count"] == 1
    assert found["timestamp_reversal"]["count"] == 1
    assert found["duplicate_event_order"]["count"] == 2


def test_event_semantics_and_round_eligibility(tmp_path):
    r = check(tmp_path, [event(), event(event_id="e2", event_order="2", event_type="GameAction:bet"), event(event_id="e3", event_order="3", win_amount=""), event(event_id="e4", event_order="4", funding_source="UNKNOWN"), event(event_id="e5", event_order="5", event_type="UpdateFreebetsAwarded", amount="", balance_after="")])
    assert r["complete_rounds"] == 1
    found = codes(r)
    assert found["ambiguous_game_action"]["count"] == 1
    assert found["incomplete_or_invalid_round"]["count"] == 2
    assert "unknown_event_type" in found
    assert "missing_balance" in found


def test_financial_validation(tmp_path):
    r = check(tmp_path, [event(bet_amount="-1", win_amount="NaN", balance_after="-5"), event(event_order="2", event_type="DepositWithdraw", amount="oops"), event(event_order="3", event_type="FreeRound", win_amount="-2")])
    assert {"negative_bet_amount", "invalid_win_amount", "invalid_amount", "negative_balance", "negative_free_round_credit", "missing_or_invalid_DepositWithdraw_amount"} <= codes(r).keys()
    assert codes(r)["negative_balance"]["severity"] == "diagnostic"


def test_balance_diagnostics_do_not_infer_initial_wallet(tmp_path):
    r = check(tmp_path, [event(balance_after="999"), event(event_id="2", event_order="2", balance_after="996.90"), event(event_id="3", event_order="3", balance_after="1")])
    assert r["balance_comparable_transitions"] == 2
    assert codes(r)["balance_transition_mismatch"]["count"] == 1


def test_malformed_balance_preserves_rounds_and_excludes_adjacent_wallet_transitions(tmp_path):
    from gambling_research.eda.config import EDAConfig
    from gambling_research.eda.coverage import prepare

    write_history(tmp_path, [
        event(balance_after="12.10"),
        event(event_id="e2", event_order="2", balance_after="corrupted"),
        event(event_id="e3", event_order="3", balance_after="7.90"),
        event(event_id="e4", event_order="4", balance_after="5.80"),
    ])
    dataset = load_dataset(tmp_path)
    report = validate_dataset(dataset)
    history = report["players"][0]
    finding = codes(history)["invalid_balance_after"]
    assert finding["severity"] == "diagnostic"
    assert finding["examples"] == [
        {"csv_record": 3, "event_id": "e2", "event_order": "2", "balance_after": "corrupted"}
    ]
    assert history["balance_comparable_transitions"] == 1
    assert "balance_transition_mismatch" not in codes(history)
    views, _, _ = prepare(dataset, report, EDAConfig(), ValidationConfig())
    assert views[0].rounds.event_id.tolist() == ["e1", "e2", "e3", "e4"]
    assert views[0].events.balance_after.iloc[1] is None


def test_malformed_unused_money_and_bonus_amount_are_nonblocking(tmp_path):
    from gambling_research.eda.coverage import blocking_errors

    report = check(tmp_path, [
        event(amount="unused"),
        event(event_id="e2", event_order="2", event_type="UpdateBonusBalance",
              bet_amount="unused", win_amount="", amount="unknown"),
    ])
    found = codes(report)
    assert found["invalid_unused_amount"]["count"] == 1
    assert found["invalid_unused_bet_amount"]["count"] == 1
    assert found["missing_or_invalid_UpdateBonusBalance_amount"]["count"] == 1
    assert blocking_errors(report) == []


@pytest.mark.parametrize("field", ["player_id", "event_id", "game_id"])
def test_required_identifiers_cannot_be_whitespace(tmp_path, field):
    report = check(tmp_path, [event(**{field: " \t "})])
    assert report["complete_rounds"] == 0
    finding = codes(report)[f"missing_{field}"]
    assert finding["severity"] == "error"
    assert finding["examples"][0][field] == " \t "


def test_nonblank_identifiers_are_matched_as_original_strings(tmp_path):
    report = check(tmp_path, [
        event(player_id=" 001", event_id="e1", game_id="g "),
        event(player_id=" 001", event_id=" e1", event_order="2", game_id="g"),
    ])
    assert report["player_ids"] == [" 001"]
    assert report["complete_rounds"] == 2
    assert "duplicate_event_id" not in codes(report)


def test_unknown_event_breaks_balance_comparison(tmp_path):
    r = check(tmp_path, [event(), event(event_id="2", event_order="2", event_type="BalanceCorrection", balance_after="500")])
    assert r["balance_comparable_transitions"] == 0


def test_missing_schema_and_malformed_files(tmp_path):
    path = write_history(tmp_path, [], columns=["player_id"])
    assert "missing_columns" in codes(validate_file(load_file(path), ValidationConfig()))
    path.write_text("player_id,player_id\n1,2\n")
    assert "malformed_structure" in codes(validate_file(load_file(path), ValidationConfig()))
    path.write_bytes(b"\xff")
    assert load_file(path).structural_issues[0]["code"] == "csv_parse_error"


def test_malformed_record_locations(tmp_path):
    path = write_history(tmp_path, [event(), event(event_id="")])
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], "bad,width", *lines[1:]]) + "\n")
    report = validate_file(load_file(path), ValidationConfig())
    assert codes(report)["missing_event_id"]["examples"][0]["csv_record"] == 4


def test_metadata_separated_and_manifest_checked(tmp_path):
    write_history(tmp_path, [event()])
    (tmp_path / "account_currency.csv").write_text("file,player_id,currency\np.csv,001,EUR\n")
    (tmp_path / "issues.csv").write_text("file,reason\np.csv,review\n")
    (tmp_path / "manifest.json").write_text(json.dumps({"files": [{"file": "p.csv", "events": 2, "sha256": "wrong"}]}))
    ds = load_dataset(tmp_path)
    assert len(ds.files) == 1
    report = validate_dataset(ds)
    assert report["players"][0]["currency"] == "EUR"
    assert "Manifest mismatch: p.csv" in report["metadata_issues"]


def test_no_post_exclusion_error(tmp_path):
    r = check(tmp_path, [event(event_type="selfexclusevOn"), event(event_id="2", event_order="2")])
    assert not any("exclusion" in c for c in codes(r))


def test_supplied_dataset_integration():
    raw = Path(__file__).parents[1] / "data/raw"
    if not (raw / "manifest.json").exists():
        pytest.skip("Research data not bundled")
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in raw.iterdir() if p.is_file()}
    from gambling_research.loader import HistoryFiles
    ds = load_dataset(raw)
    ds.files = HistoryFiles([p for p in ds.files.paths if p.parent == raw], raw)
    report = validate_dataset(ds)
    assert report["overall"]["events"] == 49973
    assert report["overall"]["event_types"]["ROUND"] == 49621
    assert not report["metadata_issues"]
    assert all(all(p["manifest_checks"].values()) for p in report["players"])
    assert before == {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in raw.iterdir() if p.is_file()}


def test_free_round_uses_observed_win_field_and_mixed_is_complete(tmp_path):
    r = check(tmp_path, [event(funding_source="MIXED"), event(event_id="2", event_order="2", event_type="FreeRound", bet_amount="", win_amount="5", amount="", balance_after="15")])
    assert r["complete_rounds"] == 1
    assert codes(r)["mixed_funding_unsplit"]["count"] == 1
    assert "missing_or_invalid_FreeRound_win_amount" not in codes(r)
    assert "balance_transition_mismatch" not in codes(r)


def test_report_output_cannot_modify_raw(tmp_path, monkeypatch):
    from gambling_research.cli import main
    monkeypatch.setattr("sys.argv", ["validate", "--raw", str(tmp_path), "--out", str(tmp_path / "reports")])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert not (tmp_path / "reports").exists()
