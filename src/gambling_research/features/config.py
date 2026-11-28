from dataclasses import asdict,dataclass
from pathlib import Path
import math,tomllib


@dataclass(frozen=True)
class FeatureConfig:
    history_mode: str = "full_history"
    window_days: tuple[int,...]=(7,14,30)
    session_gap_minutes: tuple[float,...]=(15,30,60)
    funding_sources: tuple[str,...]=('REAL','BONUS','MIXED')
    time_series_enabled: bool = False
    catch22_min_length: int = 24

    def __post_init__(self):
        if self.history_mode not in ("full_history","explicit_cutoff"):
            raise ValueError("history_mode must be full_history or explicit_cutoff")
        if not self.window_days or len(set(self.window_days))!=len(self.window_days) or any(isinstance(x,bool) or not isinstance(x,int) or x<1 for x in self.window_days):
            raise ValueError('window_days must be unique positive integers')
        if not self.session_gap_minutes or len(set(self.session_gap_minutes))!=len(self.session_gap_minutes) or any(isinstance(x,bool) or not isinstance(x,(int,float)) or not math.isfinite(x) or x<=0 for x in self.session_gap_minutes):
            raise ValueError('Session gaps must be unique positive finite numbers')
        if not self.funding_sources or len(set(self.funding_sources))!=len(self.funding_sources) or any(x not in ('REAL','BONUS','MIXED') for x in self.funding_sources):
            raise ValueError('Use distinct REAL/BONUS/MIXED funding categories')
        if not isinstance(self.time_series_enabled, bool):
            raise ValueError('time_series_enabled must be a boolean')
        if type(self.catch22_min_length) is not int or self.catch22_min_length < 8:
            raise ValueError('catch22_min_length must be an integer of at least 8')

    @classmethod
    def load(cls,path: Path):
        with path.open('rb') as handle:values=tomllib.load(handle)
        return cls(**{k:tuple(v) if k in ('window_days','session_gap_minutes','funding_sources') else v for k,v in values.items()})

    def to_dict(self):return asdict(self)
