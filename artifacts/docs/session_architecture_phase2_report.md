# Session architecture foundation, Phase 2 fixed FX

26 November 2026

Phase 1 is accepted. Phase 2 adds a frozen EUR snapshot and a standalone Decimal converter for later session feature work. [Research checkpoint](research_status.md#session-architecture-foundation-phase-2-checkpoint)

## Snapshot and coverage

Snapshot `eur-nbk-2026-11-26-v1` covers **all 15 documented currencies**, including RUB, KZT and UAH. It uses the National Bank of Kazakhstan's official daily reference table for **26 November 2026**, retrieved on **25 November 2026 UTC**, when the publisher's local date was already 26 November. One publisher covers the full roster. [Official daily rates](https://nationalbank.kz/en/exchangerates/ezhednevnye-oficialnye-rynochnye-kursy-valyut) · [Publisher methodology](https://nationalbank.kz/en/news/suraqtar)

The snapshot stores each source quote in KZT and its lot size. Divide the quoted KZT amount by the lot size and by **501.54 KZT per EUR** to obtain EUR per native unit. The IDR quote uses a lot of 1,000. KZT uses the KZT identity leg, and EUR has an exact coefficient of 1. Coefficients are frozen once at 34 significant decimal digits with round-half-to-even. The source quotes in the file allow reconstruction even after the live rate table advances. [Snapshot](../config/fx_eur_nbk_2026-11-26_v1.toml)

Snapshot SHA-256 `e4b5e238cdbd4c9f6d64b73ab8fd33b9a68047a1190d18d17f12781ba165e02b`.

## Conversion contract

Load the snapshot once per run and reuse the immutable instance. Its fingerprint hashes the exact bytes used at load. The component validates the versioned schema, EUR direction, provenance dates and finite positive coefficients. Conversions preserve the native amount and currency separately from the EUR amount. Decimal multiplication uses enough precision for an exact product with the frozen coefficient. It preserves positive, negative and signed zero amounts, with no cent quantization or dependence on caller Decimal precision. EUR returns the original Decimal. [Converter](../src/gambling_research/features/fixed_fx.py)

```python
from decimal import Decimal
from pathlib import Path

from gambling_research.features.fixed_fx import FixedFXSnapshot

fx = FixedFXSnapshot.load(Path("config/fx_eur_nbk_2026-11-26_v1.toml"))
result = fx.convert(Decimal("12.345"), "PLN")
```

Supply normalized `Decimal` values or `None`. Currency lookup accepts three ASCII letters with surrounding whitespace and ignores case. Missing, malformed and unsupported currencies each return a distinct status and a null EUR amount. Missing and nonfinite amounts and products outside the Decimal representation limits also have explicit statuses. A zero in an unsupported currency stays an observed native zero with null EUR. An input of the wrong monetary type raises `TypeError`. Conversion uses no event timestamp, network request or rate refresh.

The common scale is nominal and retrospective. The coefficients carry the publisher's quote and rounding limitations. Historical valuation, purchasing power and point-in-time availability require separate evidence. AUD-01, AUD-02 and AUD-11 remain open.

## Verification and scope

The focused suite passed **21 tests** covering source-quote reconstruction, all 15 codes, provenance, identity, signed and high-precision values, reciprocal direction, constant relative changes, snapshot reuse, event-time independence and invalid rates or inputs. [Focused tests](../tests/test_fixed_fx.py)

```bash
.venv312/bin/python -m pytest -q -p no:cacheprovider tests/test_fixed_fx.py
```

**Independent verification passed.** The auditor matched all 14 published KZT quotes and lot sizes, derived all 15 coefficients with rational arithmetic, and checked 60 signed and high-precision conversions, 15 relative changes, 11 invalid inputs and 18 invalid snapshots. The converter reused the loaded snapshot with socket access and file reads blocked. No significant findings remained. [Independent verification](../reports/session_foundation/fixed_fx_independent_verification.json)

Phase 2 is implemented and verified. It leaves family integration and data publication for later authorization. The work used the existing currency census and synthetic amounts. The accepted Phase 1 source and evidence fingerprints matched. Phase 3 requires owner authorization.
