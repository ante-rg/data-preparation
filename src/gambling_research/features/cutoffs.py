"""Cutoffs are external research inputs, never inferred from future outcomes."""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import csv
from ..normalization import timestamp


@dataclass(frozen=True)
class Cutoff:
    source_package: str
    player_id: str
    cutoff_utc: datetime


def load_cutoffs(path: Path) -> list[Cutoff]:
    rows=[];seen=set()
    with path.open(encoding='utf-8-sig',newline='') as handle:
        reader=csv.DictReader(handle)
        if reader.fieldnames!=['source_package','player_id','cutoff_utc']:
            raise ValueError('Cutoff CSV columns must be source_package,player_id,cutoff_utc')
        for record,row in enumerate(reader,2):
            if None in row or any(v is None or not v.strip() for v in row.values()):
                raise ValueError(f'Cutoff record {record} has missing values; fill the prospective cutoff explicitly')
            parsed=timestamp(row['cutoff_utc'])
            if parsed is None:raise ValueError(f'Cutoff record {record} needs a timezone-aware datetime')
            item=Cutoff(row['source_package'],row['player_id'],parsed)
            key=(item.source_package,item.player_id,item.cutoff_utc)
            if key in seen:raise ValueError(f'Duplicate cutoff record {record}')
            seen.add(key);rows.append(item)
    if not rows:raise ValueError('No cutoffs supplied')
    return rows
