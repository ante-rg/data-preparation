# Data extraction report

## Scope

We extracted the financial event history of 10,000 casino accounts from the operator database (Fundist) and delivered one CSV per account. The sample has 1,000 self-excluded (SE) accounts. It was delivered in two packages: package 1 (p1) with 4,532 accounts (652 SE) and package 2 (p2) with 5,468 accounts (348 SE). Every package has an `account_currency.csv` and a README with the column rules.

## Extraction approach

**1. No ready balance.** The source has no single balance per event. Real and bonus money are kept separately, and many records change the balance without an amount. We calculated `balance_after` (REAL + BONUS) for every row. All 10,000 files have a complete balance with no empty or negative values. Where the source has a gap in the balance, we added a `balance_reconciliation` row (1,250 in p1, 1,329 in p2). This shows clearly which rows are ours and which come from the source.

**2. No game rounds in the database.** The database stores bets and wins as separate game actions, linked only by the provider's round key. We merged them into one `ROUND` row with `bet_amount` and `win_amount` (295,407 rounds in p1, 71,717 in p2). Bets with no win get `win_amount` 0.00. We also added `funding_source` (REAL, BONUS or MIXED) for every bet.

**3. Empty technical rows.** Bonus updates, wallet actions, terminal events and zero free-spin bets were not useful for analysis. We merged 578,194 rows that changed the balance but had no amount into the previous money row. We removed rows that have no money and no balance change.

**4. Withdrawals.** A withdrawal appears in the source as a reserve, a release, a cancellation or a correction. A completed withdrawal now gives one `DepositWithdraw` row at the moment of the request. A cancelled withdrawal gives a `WithdrawalReserved` / `WithdrawalCancelled` pair that nets to 0. Cases that do not fit this rule (535 in p1, 622 in p2) are kept as in the source and listed in the README.

**5. Bonuses and currencies.** We restored bonus expiries, which the first version did not show. Every account has its currency in `account_currency.csv`, with the basis for each value; where needed, it was taken from the operator's user profiles.

**6. Account selection.** Accounts with very long histories (over 300,000 events) were replaced with lighter accounts from the same base. The sample stays at 10,000 accounts and 1,000 SE.

## Versions

| Version | Change |
|---|---|
| v1 | First full extraction, 10,000 accounts |
| v2 | Rules aligned with the agreed sample: no empty balances, bonus expiries restored, withdrawals simplified |
| v3 | Empty balance-changing rows merged |
| v4 (final) | Bets and wins merged into `ROUND`, technical rows removed |

v4 did not change any money totals or final balances compared with v3. The packages are published in the GitHub release `tsi-100-v1` with SHA-256 digests.

[p1 package README](provider-v4/p1/README.md) · [p2 package README](provider-v4/p2/README.md) · [Release tsi-100-v1](https://github.com/ante-rg/ante-research/releases/tag/tsi-100-v1) · [Data engineering report](data_engineering_report.md)
