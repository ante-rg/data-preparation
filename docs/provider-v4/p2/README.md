# ANTE financial CSV — 5,468 accounts (348 self-excluded), v4, 2026-11-23

One CSV per account with its full financial event history. Use this version; it replaces v1, v2 and v3.

## Contents

- `csv/<NetID>/<UserID>.csv` — one file per account (`NetID` = `net_id`, `UserID` = `player_id`); `<UserID>SE.csv` — SE = self-excluded player.
- `account_currency.csv` — currency of every account: `file, net_id, player_id, currency, currency_basis`. `file` is the CSV path inside this folder.

## Columns

`player_id, event_id, event_order, timestamp, event_type, game_id, bet_amount, win_amount, amount, balance_after, funding_source`

- `timestamp` in UTC. Amounts in the account currency, two decimals, not converted to EUR. Do not add up amounts in different currencies.
- `balance_after` — available balance (REAL + BONUS) after the event. Never empty, never negative. Accounts with several wallets have no wallet column, so consecutive rows may show balances of different wallets.
- `funding_source` — on bets: `REAL`, `BONUS` or `MIXED` (both balances). Our calculation, not a source field. On other rows usually empty.

## How to count

- Bets: `bet_amount` (≥ 0) on `ROUND` and `GameAction:bet`. Wins: `win_amount` (full payout, stake included) on `ROUND`, `FreeRound` and `GameAction:win`.
- Deposits: `amount` > 0 on `DepositWithdraw`. Withdrawals: `amount` < 0 on `DepositWithdraw`. `WithdrawalReserved` / `WithdrawalCancelled` pairs are cancelled withdrawals and net to 0. For the 622 exceptions see Known limitations.
- Not player deposits or withdrawals: `BalanceCorrection`, `balance_reconciliation`, `UpdateBonusBalance`.
- Not included above: free bets (`GameAction:fbbet` / `fbwin`), `BetRefund`, `WithdrawalCorrection`, tournament and other passed-through types; their money is in `bet_amount`, `win_amount` or `amount` as in the source.

## Event types

- `ROUND` — bets and wins of one game round (`win_amount` 0.00 if the round has no win).
- `FreeRound` — free-spin win; usually one row per series of free spins (some are standalone, and the row may not directly follow the spins). The free spins themselves (bet 0.00) are not shown.
- `DepositWithdraw` — deposit (+) or withdrawal (−). A completed withdrawal is one row (−) at the time of the reserve (the request); for exceptions see Known limitations.
- `WithdrawalReserved` (−X) / `WithdrawalCancelled` (+X) — a withdrawal cancelled after other events happened; the pair nets to 0.
- `UpdateBonusBalance` — bonus award (+) or bonus expiry (−).
- `BalanceCorrection` — signed balance correction from the source; not a player deposit or withdrawal.
- `balance_reconciliation` — our computed row that closes a balance gap we cannot explain from the source; not a player action.
- `GameAction:win` — a game win whose bet is not in the same source round; `GameAction:bet` — bets not matched to a round, mostly without amount; `GameAction:fbbet` / `fbwin` — free bets.
- Other types (e.g. `BetRefund`, `WithdrawalCorrection`, `TournamentFee`, `TournamentPrize`, `FreeBetAwarded`) are passed through from the source with their amounts.
- Rows with no bet, win or amount (e.g. `selfexclusevOn` (source spelling), `FreeRoundChanged`) are status events and do not change the balance.

## Changes vs v3

- Separate `GameAction:bet` / `GameAction:win` rows of one source round are merged into one `ROUND` at the position of the round's last row: 71,717 new rounds, of them 5,211 bet + win and 66,506 bet only (`win_amount` 0.00).
- `FreeRoundBet` rows (bet 0.00) removed (133,474 rows); `FreeRound` rows are unchanged. 10 free-spin series without a `FreeRound` win were removed entirely.
- `GameAction:terminal` (16,307) and `WalletAction` (31) rows removed: no money, no balance change.
- Money totals and the final balance of every file are the same as in v3.

## Known limitations

- 622 withdrawals are not reduced to one `DepositWithdraw` row; they stay as in v1 (partial or overlapping reserves, open withdrawals, withdrawals without a reserve, a release followed by an unlinked withdrawal). The rule in How to count does not cover them exactly: their reserve or release may show only as a change in `balance_after`.
- `balance_after` may differ from the previous balance plus the row's amounts. The data is not fully reconciled per wallet. Cases:
  - rows that absorbed removed rows in v3
  - some withdrawal rows
  - rows next to removed internal transfers
  - 467 rounds with other money rows between their bet and win (their balance already includes the bet of the later `ROUND`)
  - 1,061 removed `FreeRoundBet` rows whose balance differed from the row before (the difference shows in the next row's balance step)
  - 5 files where removed rows ended the file (the final balance was moved onto the last row with an amount)
- 1,329 `balance_reconciliation` rows; the cause of the gaps they close is unknown.
- `player_id` and `net_id` are the operator's own IDs.
