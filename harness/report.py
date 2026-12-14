"""Summarise a results.jsonl: pass rate per family and per difficulty."""
import collections, json, sys
rows = [json.loads(l) for l in open(sys.argv[1])]
by = collections.defaultdict(list)
for r in rows:
    by[r["family"]].append(r["score"])
print(f"{'family':24s} pass   n")
for f, s in sorted(by.items()):
    print(f"{f:24s} {100*sum(s)/len(s):5.1f}% {len(s)}")
tot = [r["score"] for r in rows]
print(f"{'ALL':24s} {100*sum(tot)/len(tot):5.1f}% {len(tot)}")
fails = collections.Counter(c["check"].split(" ",1)[-1] if c["check"][:1] in "TJQIC" and c["check"][1:2].isdigit() else c["check"]
                            for r in rows for c in r.get("failed_checks", []))
print("\nmost common failed checks:")
for k, v in fails.most_common(15):
    print(f"  {v:3d}  {k}")
