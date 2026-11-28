import pytest

from gambling_research.identity import EventIdentityRegistry


def test_identity_distinguishes_overlapping_windows_from_distinct_source_records(tmp_path):
    with EventIdentityRegistry(tmp_path / "events.sqlite") as registry:
        registry.add_account("a", "p1/a.csv")
        registry.add_events("p1/a.csv", [("alpha", 2), ("beta", 3)])
        registry.add_events("p1/a.csv", [("beta", 3), ("gamma", 4)])
        with pytest.raises(ValueError, match=r"Duplicate event_id 'beta'.*p1/a.csv record 3.*p1/a.csv record 5"):
            registry.add_events("p1/a.csv", [("beta", 5)])


def test_identity_rejects_cross_history_event_even_at_same_record_number(tmp_path):
    with EventIdentityRegistry(tmp_path / "events.sqlite") as registry:
        registry.add_account("a", "p1/a.csv")
        registry.add_account("b", "p2/b.csv")
        registry.add_events("p1/a.csv", [("event", 2)])
        registry.add_events("p2/b.csv", [(" event", 2)])
        with pytest.raises(ValueError, match=r"Duplicate event_id 'event'.*p1/a.csv record 2.*p2/b.csv record 3"):
            registry.add_events("p2/b.csv", [("event", 3)])


def test_identity_rejects_repeated_player_across_packages(tmp_path):
    with EventIdentityRegistry(tmp_path / "events.sqlite") as registry:
        registry.add_account("001", "p1/a.csv")
        registry.add_account("001", "p1/a.csv")
        with pytest.raises(ValueError, match="Player ID '001' appears in multiple histories"):
            registry.add_account("001", "p2/b.csv")
