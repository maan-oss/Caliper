"""Turn one or more results.jsonl files into CALIBRATION.md.

  python harness/calibration_md.py "Qwen3-8B (AWQ, no thinking)=runs/qwen3_8b.jsonl" [...] > CALIBRATION.md
"""
import collections
import json
import re
import sys

LEVEL = {}  # family -> level, filled from each result row's "difficulty"


def norm(check):
    return re.sub(r"\b(J|INV|Q|C|T|E|PO|PAY)\d+\b", "<id>", check)


def main():
    runs = []
    excluded = {}
    for arg in sys.argv[1:]:
        name, path = arg.split("=", 1)
        rows = [json.loads(l) for l in open(path)]
        for r in rows:
            LEVEL.setdefault(r["family"], r.get("difficulty", ""))
        infra = [r for r in rows if r.get("error") and "context too long" in r["error"]]
        excluded[name] = infra
        runs.append((name, [r for r in rows if r not in infra]))
    fams = sorted({r["family"] for _, rows in runs for r in rows}, key=lambda f: (LEVEL.get(f, "L9"), f))
    out = ["## Pass rates", ""]
    head = "| Family | Level | " + " | ".join(n for n, _ in runs) + " |"
    out += [head, "|" + "---|" * (2 + len(runs))]
    for f in fams:
        cells = []
        for _, rows in runs:
            s = [r["score"] for r in rows if r["family"] == f]
            cells.append(f"{100 * sum(s) / len(s):.0f}% ({int(sum(s))}/{len(s)})" if s else "—")
        out.append(f"| `{f}` | {LEVEL.get(f, '')} | " + " | ".join(cells) + " |")
    for lv in ("L1", "L2", "L3", "L4"):
        cells = []
        for _, rows in runs:
            s = [r["score"] for r in rows if LEVEL.get(r["family"]) == lv]
            cells.append(f"{100 * sum(s) / len(s):.0f}%" if s else "—")
        out.append(f"| **all {lv}** | | " + " | ".join(cells) + " |")
    cells = []
    for _, rows in runs:
        s = [r["score"] for r in rows]
        cells.append(f"**{100 * sum(s) / len(s):.1f}%** ({int(sum(s))}/{len(s)})")
    out.append("| **overall** | | " + " | ".join(cells) + " |")
    for name, rows in runs:
        steps = [r.get("steps", 0) for r in rows]
        errs = sum(1 for r in rows if r.get("error"))
        fin = sum(1 for r in rows if r.get("finished"))
        if excluded.get(name):
            out += ["", f"Not scored ({name}): " + ", ".join(r["task_id"] for r in excluded[name]) +
                    " (the conversation outgrew the test GPU's memory; an infrastructure limit, not a model failure)."]
        out += ["", f"## {name}", "",
                f"- Episodes: {len(rows)}; called `finish`: {fin}; harness/context errors: {errs}; "
                f"median tool calls: {sorted(steps)[len(steps) // 2] if steps else 0}",
                "- Most common failed checks:", ""]
        c = collections.Counter(norm(ch["check"]) for r in rows for ch in r.get("failed_checks", []))
        for k, v in c.most_common(12):
            out.append(f"  - {v} × {k}")
    print("\n".join(out))


if __name__ == "__main__":
    main()
