from pathlib import Path
from shutil import copyfile

from gambling_research.features import io, publication
from gambling_research.features.config import FeatureConfig
from gambling_research.features.export import export_features
from test_features import BC, EC, VC, package
from test_validation import event, write_history


def test_reader_keeps_verified_file_when_first_publication_replaces_its_path(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    source = package(raw, "p1", "001", rows=[event(bet_amount="2")])
    original = tmp_path / "original"
    config = FeatureConfig()
    export_features(raw, ["p1"], None, None, original, config, VC, EC, BC)

    flat = tmp_path / "flat"
    flat.mkdir()
    for artifact in publication.feature_bundle_directory(original).iterdir():
        copyfile(artifact, flat / artifact.name)
    write_history(
        source.parent,
        [event(bet_amount="9"), event(event_id="e2", event_order="2", bet_amount="9")],
        name=source.name,
    )

    read_csv = io.pd.read_csv
    migrated = False

    def migrate_before_parsing(file, **options):
        nonlocal migrated
        path = file if isinstance(file, Path) else Path(file.name)
        if path == flat / "baseline.csv" and not migrated:
            migrated = True
            export_features(raw, ["p1"], None, None, flat, config, VC, EC, BC)
        return read_csv(file, **options)

    monkeypatch.setattr(io.pd, "read_csv", migrate_before_parsing)
    predictors, metadata = io.load_feature_set(flat, "baseline")
    assert migrated
    assert predictors["baseline__REAL_total_wagered"].tolist() == [2] * 3
    assert metadata["observed_round_count"].tolist() == ["1"] * 3

    latest_predictors, latest_metadata = io.load_feature_set(flat, "baseline")
    assert latest_predictors["baseline__REAL_total_wagered"].tolist() == [18] * 3
    assert latest_metadata["observed_round_count"].tolist() == ["2"] * 3
    # The tied timestamps preserve observation keys, so checking keys alone would miss this race.
    assert latest_metadata.observation_id.equals(metadata.observation_id)
