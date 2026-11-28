from dataclasses import asdict, dataclass
from pathlib import Path
import math
import tomllib
from ..normalization import timestamp


@dataclass(frozen=True)
class EDAConfig:
    session_gap_minutes: tuple[float, ...] = (15, 30, 60)
    primary_session_gap_minutes: float | None = None
    export_event_intervals: bool = False
    additional_continuity_break_types: tuple[str, ...] = ()
    descriptive_window_days: tuple[int, ...] = (7, 14, 30)
    max_player_plots: int = 20
    report_row_limit: int = 50
    observation_start: str = ""
    observation_end: str = ""

    def __post_init__(self) -> None:
        if any(not isinstance(x,str) or not x for x in self.additional_continuity_break_types) or len(set(self.additional_continuity_break_types)) != len(self.additional_continuity_break_types):
            raise ValueError("additional_continuity_break_types must contain unique nonempty strings")
        if not isinstance(self.export_event_intervals, bool):
            raise ValueError("export_event_intervals must be boolean")
        if len(set(self.descriptive_window_days)) != len(self.descriptive_window_days) or any(isinstance(x,bool) or not isinstance(x,int) or x<=0 for x in self.descriptive_window_days):
            raise ValueError("descriptive_window_days must contain unique positive integers")
        for name in ("max_player_plots", "report_row_limit"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if not self.session_gap_minutes or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x <= 0 for x in self.session_gap_minutes):
            raise ValueError("Session gaps must be finite positive numbers")
        if len(set(self.session_gap_minutes)) != len(self.session_gap_minutes):
            raise ValueError("Session gaps must be unique")
        if self.primary_session_gap_minutes is not None and self.primary_session_gap_minutes not in self.session_gap_minutes:
            raise ValueError("Primary gap must appear in session_gap_minutes")
        for name in ("observation_start", "observation_end"):
            value = getattr(self, name)
            if not isinstance(value, str) or (value and timestamp(value) is None):
                raise ValueError(f"{name} must be an explicit timezone-aware timestamp or empty")
        if self.observation_start and self.observation_end and timestamp(self.observation_start) >= timestamp(self.observation_end):
            raise ValueError("observation_start must precede observation_end")

    @classmethod
    def load(cls, path: Path) -> "EDAConfig":
        with path.open("rb") as handle:
            values = tomllib.load(handle)
        for name in ("session_gap_minutes", "descriptive_window_days", "additional_continuity_break_types"):
            if name in values:
                values[name] = tuple(values[name])
        return cls(**values)

    def to_dict(self) -> dict:
        return asdict(self)
