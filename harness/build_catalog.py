"""Write catalog/tasks.jsonl: N sample instances per family (any seed works; this is just a fixed public sample).

  python harness/build_catalog.py [seeds_per_family]
"""
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from caliper.tasks import FAMILIES, make_task  # noqa: E402

n = int(sys.argv[1]) if len(sys.argv) > 1 else 20
rows = []
for fam in FAMILIES:
    for s in range(n):
        t = make_task(fam, s)
        row = {"task_id": t.task_id, "family": fam, "difficulty": t.difficulty, "world_seed": t.info["world_seed"],
               "max_steps": t.info["max_steps"], "prompt": t.prompt}
        if "variant" in t.info:
            row["variant"] = t.info["variant"]
        if "parts" in t.info:
            row["parts"] = t.info["parts"]
        rows.append(row)
out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "catalog", "tasks.jsonl")
with open(out, "w") as f:
    for r in rows:
        f.write(json.dumps(r) + "\n")
c = Counter(r["difficulty"] for r in rows)
print(len(rows), "tasks", dict(sorted(c.items())))
