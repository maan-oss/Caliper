---
title: Caliper Back-Office Gym
colorFrom: green
colorTo: gray
sdk: docker
pinned: false
app_port: 8000
tags: [openenv, agents, tool-use, enterprise]
---

# Caliper (OpenEnv)

The office of a simulated 14-person pest-control business (Brightside Pest & Property Services, Brisbane): 12 connected
apps on one database (email, chat, calendar, schedule, customers, CRM, invoices, supplier bills, bank and GST, payroll,
stock, documents and a SQL console), for training and evaluating tool-using agents. 11 task families,
unlimited seeded instances, binary state-diff rewards.

**Episode:** `reset(family=..., task_seed=...)` returns the task prompt, a system prompt and 69 tool schemas. Each `step`
is one tool call `{"tool": "<name>", "arguments": {...}}` and returns its JSON result. The episode ends when the agent
calls `finish` (or after the task's step budget: 30, 50, 80, 160 or 250 calls by level); the final reward is 1.0 only
if every required effect happened and nothing else in the company database changed.

```bash
uvicorn caliper_env.server.app:app --host 0.0.0.0 --port 8000      # or: docker build -t caliper-env -f server/Dockerfile .
```

Families: price_update, balance_question, reschedule, phishing, meeting_scheduling, chat_report, bill_matching, clarify_and_book, depreciation_run, prepayments_run, variance_question.

With verifiers: `vf-run @ verifiers/caliper.toml` (uses the built-in OpenEnv taskset).
