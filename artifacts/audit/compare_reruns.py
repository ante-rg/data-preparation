"""Compare completed rerun artifacts against the supplied v4 artifacts."""
from pathlib import Path
import json
import sys

from raw_reconciliation import digest

root = Path(sys.argv[1])
for package in ('p1', 'p2'):
    stored = Path('reports/v4') / package
    validation = root / f'eda-{package}' / 'validation.json'
    print(package, 'validation JSON content identical:',
          json.loads(validation.read_text()) == json.loads((stored/'validation.json').read_text()))
    for label, directory in [('eda', 'eda'), ('behavior', 'behavioral')]:
        rerun = root / f'{label}-{package}' / directory
        prior = stored / directory
        current = json.loads((rerun/'provenance.json').read_text())
        before = json.loads((prior/'provenance.json').read_text())
        print(package, label, 'raw hashes match:', current['raw_input_sha256'] == before['raw_input_sha256'])
        files = [f for f in current['artifacts'] if f != 'provenance.json']
        different = [f for f in files if not (prior/f).exists() or digest(rerun/f) != digest(prior/f)]
        print(package, label, len(files), 'artifacts compared, differing:', different)
rerun = root / 'features'
current = json.loads((rerun/'provenance.json').read_text())
before = json.loads(Path('data/processed/features/provenance.json').read_text())
print('Features:', current['observations'], 'rows. Identical source/config and artifact hashes:',
      all(current[k] == before[k] for k in ('raw_input_sha256','source_code_sha256','artifacts_sha256',
                                          'feature_configuration','validation_configuration','eda_configuration',
                                          'behavioral_configuration')))
