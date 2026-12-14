"""Write a RESULTS.md table from one or more results.jsonl files (one model).

  python -m harness.results_md "Model name" "settings line" out.md runs/a.jsonl [runs/b.jsonl ...]
"""
import json
import sys

CLOSE = ["depreciation_run", "prepayments_run", "variance_question", "bank_reconciliation_close", "expense_accruals",
         "wages_accrual", "doubtful_debts", "ledger_corrections", "month_end_close"]


def main(model, settings, out, paths, public=None):
    rows = {}
    for p in paths:
        for ln in open(p):
            r = json.loads(ln)
            rows.setdefault(r["task_id"], r)
    rows = list(rows.values())
    if public is not None:
        rows = [r for r in rows if r["family"] in public]
    lv = {"L1": 1, "L2": 2, "L3": 3, "L4": 4, "L5": 5}

    def why(r):
        if r.get("error"):
            return "stopped: " + r["error"][:60]
        f = r.get("failed_checks") or []
        if not f:
            return ""
        c = f[0]["check"]
        return (c[:90] + "...") if len(c) > 90 else c

    def table(sel):
        sel = sorted(sel, key=lambda r: (lv.get(r.get("difficulty"), 9), r["family"]))
        out = ["| Family | Level | Passed | Checks passed | Steps | First failed check |", "|---|---|---|---|---|---|"]
        for r in sel:
            out.append(f"| `{r['family']}` | {r.get('difficulty', '')} | {'yes' if r['score'] == 1 else 'no'} | "
                       f"{r.get('checks_passed', '')}/{r.get('checks_total', '')} | {r.get('steps', '')} | "
                       f"{why(r).replace('|', '/')} |")
        return "\n".join(out)

    close = [r for r in rows if r["family"] in CLOSE]
    ops = [r for r in rows if r["family"] not in CLOSE]
    tot = sum(r["score"] for r in rows)
    text = f"""# Baseline results

**{model}** ({settings}). One episode per family, seed 0, graded by Caliper's own graders. {int(tot)} of
{len(rows)} episodes passed ({100 * tot / max(1, len(rows)):.0f}%). One seed per family is a small sample: treat
these as a first read of difficulty, not a leaderboard.

## Month-end close: {int(sum(r['score'] for r in close))} of {len(close)} passed

{table(close)}

## Office operations: {int(sum(r['score'] for r in ops))} of {len(ops)} passed

{table(ops)}

Reproduce with `python -m harness.run_agent --families <family> --seeds 0` against the same model.
"""
    open(out, "w").write(text)
    print(text)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:])
