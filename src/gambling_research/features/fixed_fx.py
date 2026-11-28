"""Offline conversion to a fixed nominal EUR scale for retrospective research."""

from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal, DecimalException, Inexact, InvalidOperation, MAX_EMAX, MIN_EMIN, Overflow
from hashlib import sha256
from pathlib import Path
import re
import tomllib
from types import MappingProxyType
from typing import Literal, Mapping


_CURRENCY_CODE = re.compile(r"[A-Za-z]{3}")
ConversionStatus = Literal[
    "converted", "missing_currency", "invalid_currency", "unsupported_currency",
    "missing_amount", "invalid_amount", "unrepresentable_amount",
]


@dataclass(frozen=True, slots=True)
class FXConversion:
    native_amount: Decimal | None
    native_currency: str | None
    eur_amount: Decimal | None
    status: ConversionStatus


@dataclass(frozen=True, slots=True)
class FixedFXSnapshot:
    """Load the local snapshot once and reuse the instance across conversions."""

    version: str
    rate_date: date
    retrieved_on_utc: date
    source: str
    source_url: str
    fingerprint: str
    rates: Mapping[str, Decimal]

    @classmethod
    def load(cls, path: Path) -> "FixedFXSnapshot":
        content = path.read_bytes()
        data = tomllib.loads(content.decode("utf-8"))
        if type(data.get("schema_version")) is not int or data["schema_version"] != 1:
            raise ValueError("Unsupported FX snapshot schema version")
        if data.get("reference_currency") != "EUR" or data.get("direction") != "eur_per_native_unit":
            raise ValueError("FX snapshot must quote EUR per one native currency unit")

        for key in ("version", "source", "source_url"):
            if not isinstance(data.get(key), str) or not data[key].strip():
                raise ValueError(f"FX snapshot requires {key}")
        for key in ("rate_date", "retrieved_on_utc"):
            if type(data.get(key)) is not date:
                raise ValueError(f"FX snapshot requires a calendar date for {key}")

        table = data.get("rates")
        if not isinstance(table, dict):
            raise ValueError("FX snapshot requires a rate table")
        rates = {}
        for currency, value in table.items():
            if not _CURRENCY_CODE.fullmatch(currency) or currency != currency.upper():
                raise ValueError(f"Invalid FX snapshot currency code {currency!r}")
            if not isinstance(value, str):
                raise ValueError(f"Rate for {currency} must be decimal text")
            try:
                rate = Decimal(value)
            except InvalidOperation as exc:
                raise ValueError(f"Invalid decimal rate for {currency}") from exc
            if not rate.is_finite() or rate <= 0:
                raise ValueError(f"Rate for {currency} must be finite and strictly positive")
            rates[currency] = rate
        if rates.get("EUR") != Decimal("1"):
            raise ValueError("EUR coefficient must equal exactly 1")

        return cls(data["version"], data["rate_date"], data["retrieved_on_utc"], data["source"],
                   data["source_url"], sha256(content).hexdigest(), MappingProxyType(rates))

    def convert(self, amount: Decimal | None, currency: str | None) -> FXConversion:
        """Scale a normalized amount without modifying it or using its event time.

        Currency issues take precedence when both the amount and currency are
        unusable. Non-Decimal monetary inputs must be normalized by the caller.
        """
        if amount is not None and not isinstance(amount, Decimal):
            raise TypeError("FX conversion expects a normalized Decimal amount or None")
        if currency is None:
            return FXConversion(amount, currency, None, "missing_currency")
        if not isinstance(currency, str):
            return FXConversion(amount, None, None, "invalid_currency")
        code = currency.strip()
        if not code:
            return FXConversion(amount, currency, None, "missing_currency")
        if not _CURRENCY_CODE.fullmatch(code):
            return FXConversion(amount, currency, None, "invalid_currency")
        rate = self.rates.get(code.upper())
        if rate is None:
            return FXConversion(amount, currency, None, "unsupported_currency")
        if amount is None:
            return FXConversion(amount, currency, None, "missing_amount")
        if not amount.is_finite():
            return FXConversion(amount, currency, None, "invalid_amount")
        if rate == 1:
            return FXConversion(amount, currency, amount, "converted")

        # The sum of the operand digit counts suffices for an exact product.
        # Trap exponent-limit rounding independently of the caller's context.
        context = Context(prec=len(amount.as_tuple().digits) + len(rate.as_tuple().digits),
                          Emin=MIN_EMIN, Emax=MAX_EMAX, clamp=0,
                          traps=[Inexact, InvalidOperation, Overflow])
        try:
            result = context.multiply(amount, rate)
        except DecimalException:
            return FXConversion(amount, currency, None, "unrepresentable_amount")
        return FXConversion(amount, currency, result, "converted")
