import csv
import json
from types import SimpleNamespace

import numpy as np
import pytest

from gambling_research.features.f4_data import ANNOTATION_FIELDS
from gambling_research.features.f4_features import write_features


def test_observation_summaries_keep_fragments_and_scoreability_separate(tmp_path):
    annotation = np.zeros((3, len(ANNOTATION_FIELDS)), dtype=int)
    annotation[1, ANNOTATION_FIELDS.index("deposit_events")] = 1
    first = SimpleNamespace(key="a", round_positions=[1, 2, 3], annotations=annotation)
    second = SimpleNamespace(key="a", round_positions=[7, 8],
                             annotations=np.zeros((2, len(ANNOTATION_FIELDS)), dtype=int))
    batch = SimpleNamespace(sequences=[first, second], lengths=(3, 2))
    inference = SimpleNamespace(
        posterior=np.array([[.8, .2], [.1, .9], [.5, .5], [.4, .6], [.2, .8]]),
        states=np.array([0, 1, 0, 1, 1]),
        sequence_log_likelihoods=(-5., -4.),
    )
    accounts = [SimpleNamespace(key="a", round_count=12), SimpleNamespace(key="b", round_count=3)]
    model = SimpleNamespace(k=2, means=np.zeros((2, 3)), variances=np.ones((2, 3)))

    write_features(tmp_path, accounts, batch, inference, model)

    with (tmp_path / "observation_features.csv").open(newline="") as stream:
        first_row, second_row = csv.DictReader(stream)
    assert first_row["observation_id"] == "a"
    assert float(first_row["f4__state_1_occupancy"]) == pytest.approx(2 / 5)
    assert float(first_row["f4__state_1_final_probability"]) == .2
    assert float(first_row["f4__switch_rate"]) == pytest.approx(2 / 3)
    assert float(first_row["f4__state_1_to_2"]) == 1
    assert float(first_row["f4__state_2_to_1"]) == .5
    assert float(first_row["f4__log_likelihood_per_round"]) == -1.8
    assert first_row["f4__state_1_complete_dwell_mean_rounds"] == ""
    assert float(first_row["f4__state_2_dwell_mean_rounds"]) == 1.5
    assert float(first_row["f4__state_2_complete_dwell_mean_rounds"]) == 1.
    assert first_row["f4__state_2_left_censored_runs"] == first_row["f4__state_2_right_censored_runs"] == "1"
    assert second_row.pop("observation_id") == "b"
    assert set(second_row.values()) == {""}
    with (tmp_path / "feature_coverage.csv").open(newline="") as stream:
        assert list(csv.DictReader(stream)) == [
            {"observation_id": "a", "modeled_rounds": "5", "within_fragment_edges": "3", "final_round_offset": "3"},
            {"observation_id": "b", "modeled_rounds": "0", "within_fragment_edges": "0", "final_round_offset": ""},
        ]
    profiles = json.loads((tmp_path / "state_profiles.json").read_text())
    assert profiles[1]["decoded_rounds"] == 3
    assert profiles[1]["observed_financial_annotations_by_decoded_round"]["deposit_events"] == 1
