from dataclasses import asdict, dataclass
from pathlib import Path
import math
import tomllib
from ..normalization import timestamp


@dataclass(frozen=True)
class EDAConfig:
    session_gap_minutes: tuple[float, ...] = (15, 30, 60)
    primary_session_gap_minutes: float = 30
    max_player_plots: int = 20
    report_row_limit: int = 50
    observation_start: str = ""
    observation_end: str = ""

    def __post_init__(self) -> None:
        for name in ("max_player_plots", "report_row_limit"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if not self.session_gap_minutes or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x <= 0 for x in self.session_gap_minutes):
            raise ValueError("Session gaps must be finite positive numbers")
        if len(set(self.session_gap_minutes)) != len(self.session_gap_minutes):
            raise ValueError("Session gaps must be unique")
        if self.primary_session_gap_minutes not in self.session_gap_minutes:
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
        if "session_gap_minutes" in values:
            values["session_gap_minutes"] = tuple(values["session_gap_minutes"])
        return cls(**values)

    def to_dict(self) -> dict:
        return asdict(self)
