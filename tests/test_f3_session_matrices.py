"""Hand-derived F3 matrix expectations on synthetic common observations."""

from types import SimpleNamespace

import pytest

pa = pytest.importorskip("pyarrow")

from gambling_research.features import family_publication
from gambling_research.features.f3_session_matrices import build_matrices, table_specs
from gambling_research.features.f3_v2_mining import Score
from test_common_parquet import fx
from test_family_publication import META, common


ACCOUNT, OTHER_ACCOUNT = "0" * 64, "9" * 64
SESSION_IDS = [str(index) * 64 for index in range(1, 7)]
LINK_IDS = [label * 64 for label in "abcde"]
VOCABULARY = [
    {"id": "p001", "tokens": ["DEPOSIT", "WITHDRAWAL"], "modifier": None,
     "modifier_position": None, "category": "financial_only", "discovery_support_accounts": 12},
    {"id": "p002", "tokens": ["ROUND_WIN_REAL", "ROUND_LOSS_REAL"], "modifier": "GAME_SWITCH",
     "modifier_position": 1, "category": "round_only", "discovery_support_accounts": 10},
]


def _score(presence=None, count=None, frequency=None, *, structural=0, unresolved=0):
    return Score(
        presence=presence, count=count, frequency=frequency, session_support=None,
        structural_starts=structural, evaluable_starts=structural - unresolved, unresolved_starts=unresolved,
        eligible_sessions=0, evaluable_sessions=0, matched_sessions=0,
    )


def _synthetic_common():
    sessions = [
        {"player_id": ACCOUNT if index < 5 else OTHER_ACCOUNT, "session_id": session,
         "financial_only": index == 0}
        for index, session in enumerate(SESSION_IDS)
    ]
    links = [
        {"player_id": ACCOUNT, "transition_id": link, "structurally_eligible": index < 4,
         "from_session_id": origin, "to_session_id": destination}
        for index, (link, origin, destination) in
        enumerate(zip(LINK_IDS, SESSION_IDS[:-1], SESSION_IDS[1:], strict=True))
    ]
    return SimpleNamespace(tables={"sessions": pa.Table.from_pylist(sessions),
                                   "session_links": pa.Table.from_pylist(links)})


def test_ordered_predictors_and_coverage_for_confirmed_and_unresolved_starts():
    absent = _score(0, 0, 0.0, structural=4)
    positive = _score(1, 2, 0.5, structural=4)
    incomplete_positive = _score(1, 2, 0.5, structural=5, unresolved=1)
    unresolved = _score(None, 0, 0.0, structural=3, unresolved=2)
    no_structure = _score()
    incomparable = _score(structural=2, unresolved=2)
    scores = dict(reversed(list(zip(SESSION_IDS, [
        (absent, incomparable), (incomplete_positive, positive), (absent, positive),
        (unresolved, no_structure), (no_structure, unresolved), (absent, absent),
    ], strict=True))))
    diagnostic = {
        session: {"retained_events": index + 2} for index, session in enumerate(SESSION_IDS)
    }
    specs, tables = build_matrices(_synthetic_common(), VOCABULARY, scores, diagnostic)
    assert specs == table_specs(VOCABULARY)
    states, transitions = tables["states"], tables["transitions"]
    assert states["session_id"].to_pylist() == SESSION_IDS
    assert transitions["transition_id"].to_pylist() == LINK_IDS[:4]
    assert states.num_columns == 2 + 3 * len(VOCABULARY)
    assert transitions.num_columns == 2 + 4 * len(VOCABULARY)

    assert states["p001_presence"].to_pylist() == [0, 1, 0, None, None, 0]
    assert states["p001_count"].to_pylist() == [0, 2, 0, 0, None, 0]
    assert states["p001_frequency"].to_pylist() == [0.0, 0.5, 0.0, 0.0, None, 0.0]
    assert transitions["p001_appearance"].to_pylist() == [1, 0, None, None]
    assert transitions["p001_disappearance"].to_pylist() == [0, 1, None, None]
    assert transitions["p001_count_change"].to_pylist() == [2, -2, 0, None]
    assert transitions["p001_frequency_change"].to_pylist() == [0.5, -0.5, 0.0, None]
    assert transitions["p002_count_change"].to_pylist() == [None, 0, None, None]

    state_coverage = tables["state_coverage"]
    assert state_coverage["session_id"].to_pylist() == SESSION_IDS
    assert state_coverage["financial_only"].to_pylist() == [True, False, False, False, False, False]
    assert state_coverage["retained_events"].to_pylist() == [2, 3, 4, 5, 6, 7]
    assert state_coverage["p001_structural_starts"].to_pylist() == [4, 5, 4, 3, 0, 4]
    assert state_coverage["p001_evaluable_starts"].to_pylist() == [4, 4, 4, 1, 0, 4]
    assert state_coverage["p001_unresolved_starts"].to_pylist() == [0, 1, 0, 2, 0, 0]
    assert state_coverage["p001_count_is_lower_bound"].to_pylist() == [False, True, False, True, False, False]
    assert state_coverage["p002_count_is_lower_bound"].to_pylist()[0] is False
    assert state_coverage["patterns_with_available_presence"].to_pylist() == [1, 2, 2, 0, 0, 2]
    assert state_coverage["patterns_with_available_frequency"].to_pylist() == [1, 2, 2, 1, 1, 2]

    transition_coverage = tables["transition_coverage"]
    assert transition_coverage["transition_id"].to_pylist() == LINK_IDS[:4]
    assert transition_coverage["p001_presence_endpoints"].to_pylist() == [3, 3, 1, 0]
    assert transition_coverage["p001_count_endpoints"].to_pylist() == [3, 3, 3, 1]
    assert transition_coverage["p001_frequency_endpoints"].to_pylist() == [3, 3, 3, 1]
    assert transition_coverage["p001_count_lower_bound_endpoints"].to_pylist() == [2, 1, 2, 1]
    assert transition_coverage["p001_origin_unresolved_starts"].to_pylist() == [0, 1, 0, 2]
    assert transition_coverage["p001_destination_unresolved_starts"].to_pylist() == [1, 0, 2, 0]
    assert transition_coverage["patterns_with_available_presence_pair"].to_pylist() == [1, 2, 0, 0]
    assert transition_coverage["patterns_with_available_count_pair"].to_pylist() == [1, 2, 1, 0]


def test_zero_size_vocabulary_keeps_common_rows():
    empty = {session: () for session in SESSION_IDS}
    _, tables = build_matrices(_synthetic_common(), [], empty)
    assert tables["states"].num_columns == 2
    assert tables["transitions"].num_columns == 2
    assert tables["states"].num_rows == len(SESSION_IDS)
    assert tables["transitions"].num_rows == 4
    assert tables["state_coverage"]["patterns_with_available_presence"].to_pylist() == [0] * 6
    assert tables["state_coverage"]["retained_events"].null_count == 6


def test_session_keys_width_and_link_endpoint_errors():
    synthetic = _synthetic_common()
    scores = {session: [_score(), _score()] for session in SESSION_IDS}
    with pytest.raises(ValueError, match="exactly the common session keys"):
        build_matrices(synthetic, VOCABULARY, scores | {"f" * 64: [_score(), _score()]})
    with pytest.raises(ValueError, match="diagnostics must cover exactly"):
        build_matrices(synthetic, VOCABULARY, scores, {})
    with pytest.raises(ValueError, match="zip"):
        build_matrices(synthetic, VOCABULARY, scores | {SESSION_IDS[0]: []})
    with pytest.raises(ValueError, match="partition into evaluable and unresolved"):
        invalid = Score(None, None, None, None, 3, 0, 1, 0, 0, 0)
        build_matrices(synthetic, VOCABULARY, scores | {SESSION_IDS[0]: [invalid, _score()]})
    with pytest.raises(ValueError, match="Duplicate frozen"):
        table_specs([VOCABULARY[0], VOCABULARY[0]])

    links = synthetic.tables["session_links"]
    column = links.schema.get_field_index("structurally_eligible")
    synthetic.tables["session_links"] = links.set_column(column, "structurally_eligible", pa.array([True] * 5))
    with pytest.raises(ValueError, match="link account"):
        build_matrices(synthetic, VOCABULARY, scores)


def test_matrices_round_trip_through_verified_family_publication(tmp_path, common):
    session_ids = common.tables["sessions"]["session_id"].to_pylist()
    source_scores = {
        key: [_score(0, 0, 0.0, structural=1), _score(1, 1, 1.0, structural=1)] for key in session_ids
    }
    specs, tables = build_matrices(common, VOCABULARY, source_scores)
    destination = tmp_path / "f3_family"
    published = family_publication.publish_family(
        destination, common, specs, tables, metadata=META,
        documents={"vocabulary.json": VOCABULARY, "analysis.json": {"scope": "synthetic"}},
    )
    verified = family_publication.read_family(destination, common, specs)
    assert verified.directory == published
    assert verified.documents["vocabulary.json"] == VOCABULARY
    assert verified.tables["states"]["session_id"].to_pylist() == session_ids
    for document, table in verified.tables.items():
        assert table.equals(tables[document])
    definitions = verified.dictionary["tables"]["states"]["fields"][2:]
    assert len(definitions) == 3 * len(VOCABULARY)
    assert definitions[0]["tokens"] == ["DEPOSIT", "WITHDRAWAL"]
    assert definitions[-1]["modifier"] == "GAME_SWITCH"
    assert all("discovery_support_accounts" not in field for field in definitions)
