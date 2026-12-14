"""Re-grade saved episodes with the current graders by replaying their tool calls (tools are deterministic).

  python -m harness.regrade runs/in.jsonl runs/out.jsonl
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from caliper.env import CaliperEnv  # noqa: E402
from caliper.tasks import make_task  # noqa: E402
from caliper.world import clone  # noqa: E402


def regrade(r):
    t = make_task(r["family"], int(r["task_id"].rsplit("-", 1)[1]))
    env = CaliperEnv(clone(t.state))
    for m in r.get("messages", []):
        for c in m.get("tool_calls") or []:
            if env.done:
                break
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except Exception:
                continue
            env.call(c["function"]["name"], args if isinstance(args, dict) else {})
    g = t.grade(t.state, env.st)
    return {**r, "score": g["score"], "checks_passed": g["passed"], "checks_total": g["total"],
            "failed_checks": [c for c in g["checks"] if not c["ok"]]}


if __name__ == "__main__":
    rows = [json.loads(x) for x in open(sys.argv[1])]
    with open(sys.argv[2], "w") as fo:
        for r in rows:
            n = regrade(r)
            if n["score"] != r["score"]:
                print(f"{r['task_id']}: {r['score']} -> {n['score']}")
            fo.write(json.dumps(n) + "\n")
