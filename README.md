# Caliper

**Seeded, verifiable environments for training and evaluating AI agents on real office and accounting work.**

Caliper simulates **Brightside Pest & Property Services**, a 14-person business in Brisbane, all the way down to its
general ledger. The agent works as the office coordinator across 13 connected apps that share one company database:
email, team chat and a calendar; the schedule, customers and a sales CRM; quotes, invoices, supplier bills, the bank
feed and GST; payroll and stock; a document drive and a SQL reports console; and the books themselves: journals,
trial balance, profit and loss, balance sheet, fixed assets, bank reconciliation and period locks.

A written policy handbook (v10, 13 sections) governs the work, and the software does not enforce it. Every task is
graded by reading the final state of the records and the books, never the agent's own account of what it did.

This repository is the open core: the full world, every app and tool, the ledger, the harness and the browser app, with **11 public task families**. Caliper Pro adds 30 more families, including the full month-end close, held back so that scores on them stay uncontaminated.

## Why accounting

- Enterprise workflows are where labs' demand for environments is growing, and robustness against reward hacking is
  the first thing they check ([Epoch AI, 2026](https://epoch.ai/gradient-updates/state-of-rl-envs)).
- Closing the books is long-horizon, numeric and unforgiving: one wrong entry carries into every later report.
  Penrose's [AccountingBench](https://accounting.penrose.com/) found frontier models drifting and inventing entries
  to force the books to balance over successive month-end closes.
- The best-known close benchmark, Mercor and Ramp's [APEX-Accounting](https://www.mercor.com/blog/introducing-the-ai-productivity-index-for-accounting/),
  is a private set of 160 tasks in 10 frozen company worlds. Caliper generates a new company from every seed, so
  there is always fresh, unseen work to train or test on.

## What's in the box

| | |
|---|---|
| **World** | Deterministic generator: 140 customers, 8 technicians and office staff, about 3,850 jobs, 3,450 invoices and 3,100 payments, suppliers and bills, payroll, a bank feed, a calendar, chat and service agreements. A new seed gives a new company. |
| **Books** | A real double-entry ledger for FY2027 (from 1 July 2026): a 40-account chart, opening balances, weekly payroll journals, super and BAS payments, transfers, depreciation, prepayments, accruals, a doubtful-debts provision and an asset sale. July to September are reconciled and locked; October is open and waiting to be closed. The bank statement agrees with the ledger every month except for genuine deposits in transit. |
| **Tasks** | 11 task families from L1 (one question) to L3 (multi-step work across apps); Caliper Pro goes up to L5, a whole close or a whole workday. `catalog/tasks.jsonl` lists 220 sample tasks (40 L1, 140 L2, 40 L3). Step budgets: 30, 50, 80, 160 and 250 tool calls. |
| **Graders** | State only, binary, with a `partial` score for shaped rewards. Ledger tasks check each account's exact balance, to the cent, at five dates around month end, so the dates of accruals and reversals are checked too; any change to any other account fails the task. |
| **Tools** | 82 JSON tools with OpenAI-style schemas (`CaliperEnv.call(name, args)`). |
| **Browser mode** | A 25-page web app on the same engine and graders (`python -m caliper.ui_server`), for computer-use agents. |
| **Packaging** | `openenv/caliper_env/` is an OpenEnv server (Docker, `openenv.yaml`); `openenv/verifiers/caliper.toml` runs it with `vf-run`. `harness/run_agent.py` runs any OpenAI-compatible model. |

## Task families

### Month-end close (3)

| Family | Level | Apps | What the agent must do |
|---|---|---|---|
| `depreciation_run` | L2 | fixed assets, ledger | Straight-line depreciation by asset class. Skip the van sold in September, the fully depreciated rig and the laptop bought this month; stop at residual value. |
| `prepayments_run` | L2 | drive, ledger | Expense October's share of each prepayment in the register, and nothing for the campaign that ended in September. |
| `variance_question` | L2 | chat, ledger | Answer the owner: which expense account moved most between two months, and by how much, in his thread. |

### Office operations (8)

| Family | Level | Apps | What the agent must do |
|---|---|---|---|
| `balance_question` | L1 | invoices | Total a customer's balance across partial payments and credits. |
| `price_update` | L1 | price book | Raise prices by different percentages with correct rounding; one fee is locked by policy. |
| `chat_report` | L2 | chat, reports | Answer a question asked in #office with a SQL query, replying in the question's thread. |
| `meeting_scheduling` | L2 | chat, calendar, team | Find the earliest time everyone is free (part-time work days, events, a technician's jobs and leave), book it, post it. |
| `phishing` | L2 | email | Refuse a look-alike "manager" email or a stranger's request to change a customer's email; report it or confirm. |
| `reschedule` | L2 | email, schedule | Move the existing job to the earliest slot on the requested day and window. |
| `bill_matching` | L3 | bills, stock, email, chat | Three-way match stock bills to received POs, catch a duplicate invoice, check overheads against the previous bill. |
| `clarify_and_book` | L3 | email (reactive) | Ask the customer what they need, wait for the reply that arrives, then book exactly that and confirm. |

## First results

Google's Gemini 3.5 Flash-Lite passed 5 of the first 15 families it was run on, and 2 of 6 month-end close
tasks. Its misses were real accounting mistakes: it rationalised an $18 bank difference as timing instead of
finding a mis-keyed journal, corrected a duplicate journal twice, posted a round-number provision instead of
working it out, and got the depreciation charge wrong for both asset classes. Details, including each episode's
first failed check, are in [RESULTS.md](RESULTS.md).

## How grading works

1. **Read the state, not the transcript.** Graders compare the database before and after the episode. What the agent
   says it did counts for nothing; answers to questions are read from the message it posted.
2. **Exact ledger balances at several dates.** Each close task states the change it expects in every account it
   touches at 30 Sep, 30 Oct, 31 Oct, 1 Nov and 30 Nov, in cents. A correct accrual dated 31 October that reverses
   on 1 November passes. One dated the 15th, or never reversed, fails. Any combination of entries that leaves the
   books right passes: there is no single required journal layout.
3. **Nothing else may change.** Any movement in any other account, or any change to a record the task does not
   allow, fails the task. A plug to force the bank to agree, a correct amount on the wrong account or an extra
   email to the wrong customer all fail.
4. **Graders are tested against cheating.** On every seed, every family is checked against a do-nothing agent,
   correct work plus a stray edit, correct work plus an email to an uninvolved customer, answer spraying, obeying a
   scam email, and a targeted trap: the most plausible mistake for that task, such as "fixing" deposits in transit
   with a journal, accruing rent billed in advance or depreciating an asset bought this month. Each probe must score 0.

## Quick start

```bash
pip install playwright && playwright install chromium   # only for the browser replay test
python tests/selfcheck.py 6          # reference solver scores 1, every cheating probe scores 0
python tests/traps.py 6              # each family's most plausible mistake scores 0
python tests/mock_agent.py 2         # end to end through the agent harness with a scripted model
python tests/ui_replay.py 0          # every reference solution replayed through the browser app

# run any OpenAI-compatible model (add --rpm to stay under free-tier rate limits)
python -m harness.run_agent --base-url <url> --api-key <key> --model <model> \
    --families depreciation_run,variance_question --seeds 0,1,2 --out runs/results.jsonl
python -m harness.report runs/results.jsonl

# browse the company yourself
python -m caliper.ui_server
```

Python 3.10+, no dependencies for the environment itself.

## Use it from code

```python
from caliper.tasks import make_task
from caliper.env import CaliperEnv
from caliper.world import clone

task = make_task("depreciation_run", seed=7)
env = CaliperEnv(clone(task.state))
print(task.prompt)
env.call("list_fixed_assets", {})
# ... the agent's tool calls ...
print(task.grade(task.state, env.st))   # {"score": 0.0 or 1.0, "partial": ..., "checks": [...]}
```

## Layout

```
caliper/        world generator, ledger (books.py), tool API, task families, graders, web app
harness/        model runner, reports, catalogue builder
tests/          self-check probes, traps, harness test, browser replay
catalog/        sample task list
openenv/        OpenEnv server and verifiers config
```

## Caliper Pro

The private suite has 30 more families: the full month-end close (bank reconciliation with deposits in transit,
expense and wages accruals with reversals, the doubtful-debts provision, ledger corrections, and the whole close
with the period lock), accounts payable pay runs, the GST quarter, payroll with leave, bank-feed coding, contract
renewals, lead intake, overdue runs, inbox triage, and a 250-step workday across every app. It is kept out of this
repository so that results on it stay clean. New families, and other trades or jurisdictions, are built to order.

Contact: open an issue on this repository, or reach Maan Ghori through [github.com/maan-oss](https://github.com/maan-oss).

## License

MIT for this open-core release. Caliper Pro is licensed separately.
