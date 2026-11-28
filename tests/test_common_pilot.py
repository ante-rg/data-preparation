"""Pilot selection and source-access constraints on synthetic inputs."""

from types import SimpleNamespace

import pytest

pytest.importorskip("pyarrow")

from audit import common_session_pilot as pilot
from gambling_research.features.activity_topology import prepare_activity_topology
from test_activity_topology import EDA, MINUTE, VALIDATION, prepared, round_at


def _lock(reverse=False):
    keys = [(package, n) for package in ("p1", "p2") for n in range(12)]
    if reverse:
        keys.reverse()
    rows = {}
    accounts = {}
    for package, n in keys:
        key = f"{package}-{n}"
        split = {1: "validation", 10: "internal_test"}.get(n, "train")
        rows[key] = {"player_id": key, "split": split}
        accounts[key] = SimpleNamespace(source_package=package, file_size=n)
    return SimpleNamespace(rows=rows, accounts=accounts)


def test_pilot_selection_is_input_order_independent_and_training_only():
    roster = _lock()
    selected = pilot.select_training(roster, 10)

    assert selected == pilot.select_training(_lock(reverse=True), 10)
    assert len(set(selected)) == 10
    assert {roster.accounts[key].source_package for key in selected} == {"p1", "p2"}
    assert all(roster.rows[key]["split"] == "train" for key in selected)
    assert len(pilot.select_training(roster, 240)) == 20
    with pytest.raises(ValueError, match="Pilot size"):
        pilot.select_training(roster, 241)


@pytest.mark.parametrize("key", ["p1-1", "p1-10", "not-in-lock"])
def test_pilot_refuses_nontraining_before_any_raw_file_is_opened(monkeypatch, key):
    monkeypatch.setattr(pilot, "load_file", lambda _: pytest.fail("Opened a non-Training history"))

    with pytest.raises(ValueError, match="locked Training split"):
        pilot._load_training_view(_lock(), key, None, None, None)


def test_comparator_preserves_gaming_while_removing_technical_activity_boundary():
    view = prepared([
        round_at(0),
        (10 * MINUTE, "BalanceCorrection", "", "1.00"),
        round_at(20 * MINUTE),
        (100 * MINUTE, "DepositWithdraw", "", "5.00"),
    ])
    accepted = prepare_activity_topology(view)

    assert pilot._compare_preflight(view, accepted, VALIDATION, EDA) == {
        "conservative_sessions": 3,
        "activity_v1_sessions": 2,
        "identical_gaming_blocks": 2,
        "affected_accounts": 1,
        "removed_activity_boundaries": 1,
        "removed_boundaries_with/BalanceCorrection": 1,
    }


def test_end_to_end_synthetic_pilot_reconciles_and_keeps_outcomes_separate(tmp_path, monkeypatch):
    identity = pilot.ResearchIdentity(bytes(range(32)))
    key = identity.player_id(pilot.ACCOUNT_NAMESPACE, "synthetic-player")
    view = prepared([
        round_at(1),
        round_at(MINUTE),
        (30 * MINUTE, "UpdateBonusBalance", "", "7.50"),
        (90 * MINUTE, "DepositWithdraw", "", "5.00"),
        (90 * MINUTE, "selfexclusevOn", "", ""),
    ])
    item = SimpleNamespace(source_package="p1", file_size=512, currency_status="known", currency="EUR")
    split = {"player_id": key, "split": "train", "split_version": "synthetic-v1"}
    lock = SimpleNamespace(rows={key: split}, accounts={key: item}, manifest_sha256="1" * 64,
                           manifest={"dataset_fingerprint": "2" * 64, "split_version": "synthetic-v1"})
    monkeypatch.setattr(pilot, "_load_training_view", lambda *_: (view, item, split))

    stats = pilot.run_pilot(lock, identity, tmp_path / "pilot")

    assert stats["row_counts"] == {"players": 1, "sessions": 2, "gaming_blocks": 1, "session_links": 1,
                                   "context": 1, "outcomes": 1, "splits": 1}
    assert stats["statistics"]["source_events"] == 5
    assert stats["statistics"]["two_event_sessions"] == 1
    assert stats["statistics"]["financial_only_sessions"] == 1
    assert stats["statistics"]["structurally_eligible_links"] == 1
    assert stats["statistics"]["bonus_related_events"] == {"balance_credit": 1}
    assert stats["checks"]["topology_projection_reconciliation"] == "passed"
