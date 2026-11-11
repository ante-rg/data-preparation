from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
import tomllib

COLUMNS = ("player_id", "event_id", "event_order", "timestamp", "event_type", "game_id",
           "bet_amount", "win_amount", "amount", "balance_after", "funding_source")

@dataclass(frozen=True)
class ValidationConfig:
    required_columns: tuple[str, ...] = COLUMNS
    known_event_types: tuple[str, ...] = ("ROUND", "DepositWithdraw", "UpdateBonusBalance", "FreeRound", "selfexclusevOn", "GameAction:bet", "GameAction:win")
    funding_sources: tuple[str, ...] = ("REAL", "BONUS", "MIXED")
    balance_tolerance: Decimal = Decimal("0.01")
    expected_order_start: int = 1
    example_limit: int = 10

    def __post_init__(self):
        if not self.balance_tolerance.is_finite() or self.balance_tolerance < 0:
            raise ValueError("balance_tolerance must be finite and nonnegative")
        if self.example_limit < 1:
            raise ValueError("example_limit must be positive")

    @classmethod
    def load(cls, path: Path):
        with path.open("rb") as handle:
            values = tomllib.load(handle)
        for key in ("required_columns", "known_event_types", "funding_sources"):
            if key in values:
                values[key] = tuple(values[key])
        if "balance_tolerance" in values:
            values["balance_tolerance"] = Decimal(values["balance_tolerance"])
        return cls(**values)
