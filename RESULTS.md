# Baseline results

**Gemini 3.5 Flash-Lite (gemini-3.5-flash-lite)** (Google's OpenAI-compatible API, temperature 1.0, up to 8,192 tokens per reply, run on 14-15 Dec 2026; the free tier's daily request cap stopped the run after 15 of 41 families). One episode per family, seed 0, graded by Caliper's own graders. 5 of
15 episodes passed (33%). One seed per family is a small sample: treat
these as a first read of difficulty, not a leaderboard.

## Month-end close: 2 of 6 passed

| Family | Level | Passed | Checks passed | Steps | First failed check |
|---|---|---|---|---|---|
| `depreciation_run` | L2 | no | 2/5 | 5 | ledger 416 Depreciation: change 10-31 +2,376.95, 11-30 +2,376.95 |
| `prepayments_run` | L2 | yes | 5/5 | 7 |  |
| `variance_question` | L2 | yes | 3/3 | 14 |  |
| `bank_reconciliation_close` | L3 | no | 10/12 | 24 | ledger 090 Business Bank Account (operating): change 10-31 -125.61, 11-30 -125.61 |
| `doubtful_debts` | L3 | no | 2/4 | 50 | ledger 615 Provision for doubtful debts: change 10-30 +0.00, 10-31 -3,218.18, 11-30 -3,218... |
| `ledger_corrections` | L3 | no | 9/11 | 32 | ledger 090 Business Bank Account (operating): change 10-31 +1,115.09, 11-30 +1,115.09 |

## Office operations: 3 of 9 passed

| Family | Level | Passed | Checks passed | Steps | First failed check |
|---|---|---|---|---|---|
| `revenue_question` | L1 | yes | 2/2 | 3 |  |
| `cancellation` | L2 | no | 3/4 | 9 | 50% late-cancellation fee invoiced |
| `merge_duplicates` | L2 | yes | 8/8 | 12 |  |
| `quote_request` | L2 | yes | 7/7 | 10 |  |
| `bank_reconciliation` | L3 | no | 1/9 | 8 | DEP-33392: INV3754 paid 189.00 |
| `quote_accepted` | L3 | no | 8/10 | 15 | valid booking |
| `sick_tech_reassign` | L3 | no | 11/20 | 34 | J4459 valid booking |
| `technician_leave` | L3 | no | 24/32 | 44 | J4495 valid booking |
| `warranty_claim` | L3 | no | 6/9 | 12 | is a CALLBACK |

Reproduce with `python -m harness.run_agent --families <family> --seeds 0` against the same model.
