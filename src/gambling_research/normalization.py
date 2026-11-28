"""Derived parsing only: raw strings, timestamps and row order stay untouched."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import re
import pandas as pd

MONEY_COLUMNS = ("bet_amount", "win_amount", "amount", "balance_after")
_SUBMICROSECOND_CLOCK = re.compile(r"[.,]([0-9]{7,})(?=Z|[+-])")
_FRACTIONAL_OFFSET = re.compile(r"([+-])[0-9:]+[.,]([0-9]+)$")
_UTC_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)

def money(value: str) -> Decimal | None:
    try:
        result = Decimal(value)
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError):
        return None

def order(value: str) -> int | None:
    return int(value) if re.fullmatch(r"[0-9]+", value) else None


def _fraction_nanoseconds(digits: str) -> int:
    if digits[9:].strip("0"):
        raise ValueError("Timestamp cannot be represented at nanosecond precision")
    return int(digits[:9].ljust(9, "0"))


def timestamp(value: str) -> datetime | None:
    """Parse an explicit offset and retain all representable fractional seconds."""
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return None
        utc = parsed.astimezone(timezone.utc)
        if "." not in value and "," not in value:
            return utc

        # datetime keeps only the microseconds. Recover the unparsed clock and
        # offset portions before expressing the instant in UTC.
        clock = _SUBMICROSECOND_CLOCK.search(value)
        correction = _fraction_nanoseconds(clock[1]) % 1000 if clock else 0
        fractional_offset = _FRACTIONAL_OFFSET.search(value)
        if fractional_offset:
            offset_microseconds = abs(parsed.utcoffset()).microseconds
            remaining = _fraction_nanoseconds(fractional_offset[2]) - offset_microseconds * 1000
            correction += remaining if fractional_offset[1] == "-" else -remaining
        if correction == 0:
            return utc
        if correction % 1000 == 0:
            return utc + timedelta(microseconds=correction // 1000)

        delta = utc - _UTC_EPOCH
        nanoseconds = ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 1000 + correction
        if pd.Timestamp.min.value <= nanoseconds <= pd.Timestamp.max.value:
            return pd.Timestamp(nanoseconds, unit="ns", tz=timezone.utc)
    except (ValueError, OverflowError):
        return None
    return None

def normalize(raw: pd.DataFrame) -> pd.DataFrame:
    """Return a separate typed view; invalid/missing values become None, never zero."""
    result = raw.copy(deep=True)
    for name, parser in [(c, money) for c in MONEY_COLUMNS] + [("event_order", order), ("timestamp", timestamp)]:
        if name in raw:
            result[name] = pd.Series([parser(x) for x in raw[name]], index=raw.index, dtype=object)
    return result


def present_identifiers(values: pd.Series) -> pd.Series:
    """Require a nonblank identifier, without transforming its exact source value."""
    return values.str.strip().ne("").fillna(False)


def complete_round_mask(typed: pd.DataFrame, funding_sources: tuple[str, ...]) -> pd.Series:
    """Shared ROUND eligibility for validation and downstream analysis."""
    return (typed.event_type.eq("ROUND")
            & typed.bet_amount.map(lambda v: v is not None and v >= 0)
            & typed.win_amount.map(lambda v: v is not None and v >= 0)
            & present_identifiers(typed.player_id) & present_identifiers(typed.event_id)
            & present_identifiers(typed.game_id) & typed.funding_source.isin(funding_sources))
