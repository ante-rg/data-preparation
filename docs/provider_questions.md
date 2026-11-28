# Questions for the data provider

These questions were prepared for the earlier pre-v4 dataset; no message has been sent to the provider. The current p1/p2 v4 README files and currency maps resolve several earlier points: missing bonus amounts and unknown currencies are no longer present. Retain this table as historical context; current unresolved issues chiefly concern wallet/withdrawal exceptions, residual standalone actions and coverage verification.

| Topic | Clarification needed | Current treatment |
|---|---|---|
| Missing bonus adjustments | Why do 216,496 UpdateBonusBalance events have no amount? Is an amount available from an authoritative source? | Preserve blanks, report validation errors, withhold full bonus credit/debit totals. Do not reconstruct from balances. |
| Standalone game actions | Which authoritative IDs link GameAction bet/win/terminal/freebet actions to logical rounds? Can they overlap existing ROUND events? | Preserve individual events and exclude them from complete-round calculations. |
| MainBet and FreeRoundBet | Are these separate wagers, bonus mechanisms, components of existing rounds or informational events? Which amounts and balances do they affect? | Unknown event types; no inferred wager or cash-flow accounting. |
| Financial/withdrawal actions | What do LockedWithdrawals, WalletAction, BetRefund, WithdrawalCorrection and UnattributedWithdrawalCorrection represent? Can they duplicate recorded transactions? | Unknown types; exclude from deposit/withdrawal totals rather than infer from names. |
| Reconciliation/correction records | Are balance_reconciliation and BalanceCorrection original events or derived adjustments? What do reservations and combined REAL/BONUS balances imply? | Wallet checks remain diagnostics; balances are not behavioral accounting inputs. |
| Currency | Can you supply an explicit player/file currency mapping and any currency changes over time? | New accounts remain UNKNOWN; monetary summaries stay per account. |
| Observation coverage | What extraction intervals and selection rules produced each history? Are there omitted periods/events, and why does each history end? | Recorded spans are unverified; empty periods do not establish inactivity. |
| MIXED funding | Is the REAL/BONUS split available for each mixed round? | Preserve MIXED as a separate category. |
| Self-exclusion | What activates this event, what durations apply, and are deactivations/expiry events recorded? | Show activations descriptively; subsequent activity is allowed and no diagnosis or final target definition is inferred. |

Folder names are retained as source grouping labels. Their project, jurisdiction and currency meanings are not assumed.
