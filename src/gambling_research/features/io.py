"""Load a verified, aligned feature generation."""
from contextlib import contextmanager
from hashlib import file_digest
from pathlib import Path
import json
import numpy as np
import pandas as pd
from .publication import feature_bundle_directory


def _bundle(directory):
    provenance = json.loads((directory / 'provenance.json').read_text())
    with _verified(directory, provenance, 'feature_dictionary.json') as handle:
        dictionary = json.load(handle)
    with _verified(directory, provenance, 'observation_index.csv') as handle:
        metadata = pd.read_csv(handle, dtype='string')
    return directory, provenance, dictionary, metadata


def _read_pinned_bundle(directory, consume):
    generation = feature_bundle_directory(directory)
    try:
        return consume(*_bundle(generation))
    except (OSError, ValueError):
        # A legacy flat read may overlap its first pointer-based publication.
        # Retry against the pinned generation only if migration occurred.
        if generation != directory:
            raise
        migrated = feature_bundle_directory(directory)
        if migrated == directory:
            raise
        return consume(*_bundle(migrated))


@contextmanager
def _verified(directory, provenance, filename):
    path = directory / filename
    expected = provenance['artifacts_sha256'].get(filename)
    error = f'Feature-bundle hash mismatch: {filename}'
    if expected is None:
        raise ValueError(error)
    # First migration may replace a flat path after verification. The open
    # descriptor keeps pointing at the same file across the atomic rename.
    with path.open('rb') as handle:
        if file_digest(handle, 'sha256').hexdigest() != expected:
            raise ValueError(error)
        handle.seek(0)
        yield handle


def _aligned_table(directory, filename, columns, provenance, metadata):
    with _verified(directory, provenance, filename) as handle:
        frame = pd.read_csv(handle, dtype={'observation_id': 'string'})
    if frame.columns.tolist() != ['observation_id', *columns]:
        raise ValueError(f'Unexpected feature schema: {filename}')
    if len(frame) != provenance['observations'] or len(metadata) != len(frame):
        raise ValueError('Observation count mismatch')
    if frame.observation_id.duplicated().any() or metadata.observation_id.duplicated().any():
        raise ValueError('Duplicate observation keys')
    if not frame.observation_id.equals(metadata.observation_id):
        raise ValueError('Observation alignment mismatch')
    return frame


def load_feature_set(directory: Path,name: str='combined'):
    """Return numeric predictors and context metadata as separate frames."""
    if name not in ('baseline','loss_deposit','win_response','time_series','combined'):
        raise ValueError('Unknown feature set')
    def read(generation, provenance, dictionary, metadata):
        if name not in dictionary['feature_sets']:
            raise ValueError(f'Feature set unavailable in this bundle: {name}')
        frame = _aligned_table(generation, name + '.csv', dictionary['feature_sets'][name], provenance, metadata)
        X=frame.drop(columns='observation_id').apply(pd.to_numeric,errors='raise')
        values=X.to_numpy(dtype=float)
        if not np.all(np.isfinite(values)|np.isnan(values)):raise ValueError('Nonfinite predictor values')
        return X,metadata

    return _read_pinned_bundle(directory, read)


def load_time_series_coverage(directory: Path):
    """Return catch22 diagnostics in observation index order, including the join key."""
    def read(generation, provenance, dictionary, metadata):
        if 'time_series_coverage' not in dictionary:
            raise ValueError('Time-series coverage is unavailable in this bundle')
        columns = dictionary['time_series_coverage']['columns']
        return _aligned_table(generation, 'time_series_coverage.csv', columns, provenance, metadata)

    return _read_pinned_bundle(directory, read)
