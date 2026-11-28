from datetime import date
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import tomllib

import pytest

from gambling_research.features.fixed_fx import FixedFXSnapshot


ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "config" / "fx_eur_nbk_2026-11-26_v1.toml"
SHA256 = "e4b5e238cdbd4c9f6d64b73ab8fd33b9a68047a1190d18d17f12781ba165e02b"


@pytest.fixture(scope="module")
def snapshot():
    return FixedFXSnapshot.load(PATH)


def test_snapshot_provenance_covers_the_verified_currency_roster(snapshot):
    data = tomllib.loads(PATH.read_text(encoding="utf-8"))
    preflight = json.loads((ROOT / "reports/session_preflight/statistics.json").read_text(encoding="utf-8"))
    counts = preflight["population"]["counts"]
    currencies = {k.split("/")[1] for k in counts if k.startswith("currencies/") and k.endswith("/players")}
    assert set(snapshot.rates) == currencies and len(currencies) == 15
    assert snapshot.version == "eur-nbk-2026-11-26-v1"
    assert snapshot.fingerprint == sha256(PATH.read_bytes()).hexdigest() == SHA256
    assert snapshot.rate_date == date(2026, 11, 26)
    assert snapshot.retrieved_on_utc == date(2026, 11, 25)
    assert "National Bank of Kazakhstan" in snapshot.source
    assert snapshot.source_url.startswith("https://nationalbank.kz/")

    rounding = Context(prec=data["coefficient_precision"], rounding=ROUND_HALF_EVEN)
    quotes = data["published_quotes"]
    assert quotes["IDR"]["units"] == 1_000
    assert quotes["EUR"] == {"units": 1, "kzt": "501.54"}
    bridge = Fraction(quotes["EUR"]["kzt"])
    for code, rate in snapshot.rates.items():
        quote = quotes.get(code, {"units": 1, "kzt": "1"})
        expected = Fraction(quote["kzt"]) / (quote["units"] * bridge)
        assert rate == rounding.divide(Decimal(expected.numerator), Decimal(expected.denominator))


def test_eur_identity_and_precise_signed_amounts(snapshot):
    amount = Decimal("1234567890.123456789012345678901234567891")
    for native in (amount, amount.copy_negate(), Decimal("0.000"), Decimal("-0.000")):
        identity = snapshot.convert(native, "EUR")
        assert identity.status == "converted"
        assert identity.eur_amount is identity.native_amount is native

        with localcontext() as context:
            context.prec = 4
            context.Emax = 9
            scaled = snapshot.convert(native, "CAD")
        assert scaled.status == "converted"
        assert scaled.native_amount is native
        assert scaled.eur_amount.is_signed() == native.is_signed()
        assert Fraction(scaled.eur_amount) == Fraction(native) * Fraction(snapshot.rates["CAD"])


def test_uses_eur_per_native_unit_and_preserves_relative_changes(snapshot):
    # The published rate represents 25.04 KZT for a lot of 1,000 IDR.
    assert snapshot.convert(Decimal("1000"), "IDR").eur_amount == Decimal(
        "0.04992622722016190134386090840212147000"
    )
    before = Decimal("37.5")
    after = Decimal("41.25")
    scaled_before = snapshot.convert(before, "PLN").eur_amount
    scaled_after = snapshot.convert(after, "PLN").eur_amount
    assert Fraction(scaled_after) / Fraction(scaled_before) == Fraction(after) / Fraction(before)


@pytest.mark.parametrize(("amount", "currency", "status"), [
    (Decimal("8.00"), None, "missing_currency"),
    (Decimal("0"), " ", "missing_currency"),
    (Decimal("8.00"), "US$", "invalid_currency"),
    (Decimal("8.00"), "uſd", "invalid_currency"),
    (Decimal("0"), "GBP", "unsupported_currency"),
    (None, "EUR", "missing_amount"),
    (Decimal("NaN"), "EUR", "invalid_amount"),
    (Decimal("Infinity"), "USD", "invalid_amount"),
])
def test_unusable_input_keeps_native_amount_and_reports_status(snapshot, amount, currency, status):
    result = snapshot.convert(amount, currency)
    assert result.status == status
    assert result.native_amount is amount and result.eur_amount is None


def test_snapshot_reuse_is_independent_of_event_time_and_snapshot_file_changes(tmp_path, snapshot):
    copy = tmp_path / "fx.toml"
    copy.write_bytes(PATH.read_bytes())
    frozen = FixedFXSnapshot.load(copy)
    assert frozen.fingerprint == snapshot.fingerprint
    copy.write_text("This file is no longer a snapshot.", encoding="utf-8")
    with pytest.raises(TypeError):
        frozen.rates["USD"] = Decimal("100")
    events = [(date(2023, 3, 1), Decimal("2.50"), " usd "), (date(2090, 3, 1), Decimal("2.50"), " usd ")]
    expected = snapshot.convert(*events[0][1:])
    assert expected.status == "converted"
    assert [frozen.convert(amount, code) for _, amount, code in events] == [expected, expected]


@pytest.mark.parametrize("coefficient", ['"bad"', '"0"', '"-0.6"', '"NaN"', '"sNaN"', '"Infinity"', '"-Infinity"', "0.6"])
def test_invalid_coefficients_are_rejected(tmp_path, coefficient):
    path = tmp_path / "fx.toml"
    text = PATH.read_text(encoding="utf-8")
    path.write_text(text.replace('EUR = "1"', f"EUR = {coefficient}"), encoding="utf-8")
    with pytest.raises(ValueError, match="rate|Rate"):
        FixedFXSnapshot.load(path)


def test_snapshot_rejects_reciprocal_direction_and_nonidentity_eur(tmp_path):
    path = tmp_path / "fx.toml"
    text = PATH.read_text(encoding="utf-8")
    path.write_text(text.replace("eur_per_native_unit", "native_units_per_eur"), encoding="utf-8")
    with pytest.raises(ValueError, match="EUR per one native currency unit"):
        FixedFXSnapshot.load(path)
    path.write_text(text.replace('EUR = "1"', 'EUR = "2"'), encoding="utf-8")
    with pytest.raises(ValueError, match="EUR coefficient must equal exactly 1"):
        FixedFXSnapshot.load(path)
