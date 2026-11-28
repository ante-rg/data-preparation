"""Final export precision for designated absolute EUR aggregates."""

from decimal import (
    Context, Decimal, InvalidOperation, MAX_EMAX, MIN_EMIN, Overflow,
    ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP,
)


EUR_DECIMAL_PRECISION = 38
EUR_DECIMAL_SCALE = 2
_CENT = Decimal("0.01")
_ROUNDING = {
    "total_stake": ROUND_CEILING,
    "total_gross_payout": ROUND_FLOOR,
    "total_deposits": ROUND_HALF_UP,
    "total_withdrawals": ROUND_HALF_UP,
    "net_result": ROUND_HALF_UP,
    "ggr": ROUND_HALF_UP,
    "ordinary": ROUND_HALF_UP,
}
_MAGNITUDES = {"total_stake", "total_gross_payout", "total_deposits", "total_withdrawals"}


def export_eur_aggregate(value: Decimal | None, quantity: str) -> Decimal | None:
    """Round an already-computed EUR aggregate for decimal128(38, 2) export.

    Supply positive withdrawal magnitudes. Net result and GGR must already
    have been calculated from unrounded inputs with opposite sign conventions.
    Null stays null, and numeric zero stays zero. Parquet decimal has no
    separate signed-zero encoding.
    """
    if quantity not in _ROUNDING:
        raise ValueError(f"Unknown EUR aggregate quantity: {quantity!r}")
    if value is None:
        return None
    if not isinstance(value, Decimal):
        raise TypeError("EUR aggregate export requires a Decimal or None")
    if not value.is_finite():
        raise ValueError("EUR aggregate must be finite")
    if quantity in _MAGNITUDES and value < 0:
        raise ValueError(f"{quantity} requires a nonnegative magnitude")

    context = Context(prec=EUR_DECIMAL_PRECISION, rounding=_ROUNDING[quantity],
                      Emin=MIN_EMIN, Emax=MAX_EMAX, traps=[InvalidOperation, Overflow])
    try:
        return context.quantize(value, _CENT)
    except (InvalidOperation, Overflow) as exc:
        raise OverflowError("EUR aggregate does not fit decimal128(38, 2) after rounding") from exc
