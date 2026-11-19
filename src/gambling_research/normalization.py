"""Derived parsing only: raw strings, timestamps and row order stay untouched."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re
import pandas as pd

MONEY_COLUMNS = ("bet_amount", "win_amount", "amount", "balance_after")

def money(value: str) -> Decimal | None:
    try:
        result = Decimal(value)
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError):
        return None

def order(value: str) -> int | None:
    return int(value) if re.fullmatch(r"[0-9]+", value) else None

def timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        # No timezone guessing for later datasets.
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except ValueError:
        return None

def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """Return a separate typed view; invalid/missing values become None, never zero."""
    result = raw.copy(deep=True)
    for name, parser in [(c, money) for c in MONEY_COLUMNS] + [("event_order", order), ("timestamp", timestamp)]:
        if name in raw:
            result[name] = pd.Series([parser(x) for x in raw[name]], index=raw.index, dtype=object)
    return result


def complete_round_mask(typed: pd.DataFrame, funding_sources: tuple[str, ...]) -> pd.Series:
    """Shared ROUND eligibility for validation and downstream analysis."""
    return (typed.event_type.eq("ROUND")
            & typed.bet_amount.map(lambda v: v is not None and v >= 0)
            & typed.win_amount.map(lambda v: v is not None and v >= 0)
            & typed.game_id.ne("") & typed.funding_source.isin(funding_sources))
