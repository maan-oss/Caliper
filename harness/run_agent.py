"""Run an OpenAI-compatible tool-calling model against Caliper tasks and grade it.

  python -m harness.run_agent --base-url http://127.0.0.1:8080/v1 --seeds 0-4 --workers 4 --out runs/qwen.jsonl

Works with llama-server (--jinja), vLLM, OpenRouter, OpenAI, etc. Stdlib only.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from caliper.env import CaliperEnv  # noqa: E402
from caliper.tasks import FAMILIES, make_task  # noqa: E402
from caliper.world import clone  # noqa: E402

SYSTEM = """You are the office coordinator for Brightside Pest & Property Services, a pest-control company in Brisbane, Australia.
It is Monday 16 November 2026, 08:00. You work only through the tools provided, which read and change the company's live systems:
email, team chat, calendar, schedule and jobs, customers, sales leads and service agreements, quotes, invoices and payments,
supplier bills, the bank feed and GST, payroll, stock, the general ledger (journals, reports, fixed assets, bank reconciliation,
accounting periods), the document drive and a read-only SQL reports console.
The company policy handbook (get_policy_handbook) is the source of truth for how things must be done; the system itself does NOT
enforce policy, so it is your job to follow it exactly. Be careful: changes are real. Do not change anything the task does not need.
When the task is complete, call finish with a one-line summary."""


def openai_tools():
    return [s if "function" in s else {"type": "function", "function": s} for s in CaliperEnv.tool_schemas()]


class ServerDown(Exception):
    pass


RATE = {"gap": 0.0, "next": 0.0}
_RATE_LOCK = threading.Lock()


def _throttle():
    """Space requests evenly when --rpm is set (free API tiers allow only a few requests per minute)."""
    if not RATE["gap"]:
        return
    with _RATE_LOCK:
        wait = RATE["next"] - time.time()
        RATE["next"] = max(RATE["next"], time.time()) + RATE["gap"]
    if wait > 0:
        time.sleep(wait)


def post(url, payload, key=None, timeout=900, tries=8):
    """POST with retries on connection problems, 429 and 5xx; other 4xx (e.g. context too long) is raised."""
    for k in range(tries):
        _throttle()
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {key}"} if key else {})})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if (e.code < 500 and e.code != 429) or k == tries - 1:
                raise
            if e.code in (429, 503):
                time.sleep(min(120, 20 * (k + 1)))
                continue
        except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
            if k == tries - 1:
                raise ServerDown(str(e)) from e
        time.sleep(5 * (k + 1))


XML_CALL = re.compile(r"<function=([\w\-]+)>(.*?)</function>", re.S)
XML_PARAM = re.compile(r"<parameter=([\w\-]+)>\s*(.*?)\s*</parameter>", re.S)
JSON_CALL = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


def fallback_calls(text):
    """Parse tool calls a server failed to extract (Hermes JSON or Qwen XML style)."""
    calls = []
    for m in JSON_CALL.finditer(text or ""):
        try:
            o = json.loads(m.group(1))
            calls.append((o["name"], o.get("arguments", {})))
        except Exception:
            pass
    for m in XML_CALL.finditer(text or ""):
        args = {}
        for p in XML_PARAM.finditer(m.group(2)):
            v = p.group(2)
            try:
                v = json.loads(v)
            except Exception:
                pass
            args[p.group(1)] = v
        calls.append((m.group(1), args))
    return calls


def run_episode(task, base_url, model, key=None, max_steps=None, temperature=0.6, thinking=False, max_tokens=2048,
                reasoning_effort=None):
    env = CaliperEnv(clone(task.state))
    init = clone(task.state)
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": task.prompt}]
    tools = openai_tools()
    steps, nudges, err, usage = 0, 0, None, {"prompt": 0, "completion": 0}
    t0 = time.time()
    max_steps = max_steps or task.info.get("max_steps", 60)
    while steps < max_steps and not env.done:
        payload = {"model": model, "messages": msgs, "tools": tools, "temperature": temperature,
                   "max_tokens": max_tokens}
        if "127.0.0.1" in base_url or "localhost" in base_url:
            payload["chat_template_kwargs"] = {"enable_thinking": thinking}
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort
        try:
            r = post(base_url.rstrip("/") + "/chat/completions", payload, key)
        except urllib.error.HTTPError as e:
            if e.code in (429, 503):  # quota or capacity, not the model's fault: leave the episode unrecorded
                raise ServerDown(f"HTTP {e.code}")
            err = f"HTTP {e.code}: {e.read()[:300]!r}"
            break
        except ServerDown:
            raise
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
            break
        u = r.get("usage") or {}
        usage["prompt"] += u.get("prompt_tokens", 0)
        usage["completion"] += u.get("completion_tokens", 0)
        m = r["choices"][0]["message"]
        content = m.get("content") or ""
        calls = [(c["function"]["name"], c["function"].get("arguments") or "{}", c.get("id") or f"c{steps}_{i}")
                 for i, c in enumerate(m.get("tool_calls") or [])]
        if not calls:
            fb = fallback_calls(content)
            calls = [(n, json.dumps(a), f"c{steps}_{i}") for i, (n, a) in enumerate(fb)]
        am = {"role": "assistant", "content": content}
        if m.get("extra_content"):            # Gemini thought signatures must be sent back unchanged
            am["extra_content"] = m["extra_content"]
        if calls:
            raw = m.get("tool_calls") or []
            am["tool_calls"] = []
            for i, (n, a, cid) in enumerate(calls):
                tc = {"id": cid, "type": "function", "function": {"name": n, "arguments": a if isinstance(a, str) else json.dumps(a)}}
                if i < len(raw) and raw[i].get("extra_content"):
                    tc["extra_content"] = raw[i]["extra_content"]
                am["tool_calls"].append(tc)
        msgs.append(am)
        if not calls:
            nudges += 1
            if nudges > 2:
                break
            msgs.append({"role": "user", "content": "You replied without calling a tool. If the task is complete, call finish now; otherwise make your next tool call."})
            continue
        for n, a, cid in calls:
            try:
                args = json.loads(a) if isinstance(a, str) else a
                if not isinstance(args, dict):
                    raise ValueError("arguments must be an object")
                out = env.call(n, args)
            except Exception as e:  # noqa: BLE001
                out = json.dumps({"error": f"bad arguments: {e}"})
            steps += 1
            msgs.append({"role": "tool", "tool_call_id": cid, "content": out})
            if env.done:
                break
    g = task.grade(init, env.st)
    return {"task_id": task.task_id, "family": task.family, "difficulty": task.difficulty, "score": g["score"],
            "checks_passed": g["passed"], "checks_total": g["total"],
            "failed_checks": [c for c in g["checks"] if not c["ok"]], "finished": env.done, "steps": steps,
            "error": err, "seconds": round(time.time() - t0, 1), "usage": usage, "messages": msgs}


def parse_seeds(s):
    out = []
    for part in s.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8011/v1")
    ap.add_argument("--model", default="local")
    ap.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY"))
    ap.add_argument("--families", default="all")
    ap.add_argument("--seeds", default="0-4")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-steps", type=int, default=None, help="default: per-task budget (L1 30, L2 50, L3 80, L4 160)")
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--thinking", action="store_true")
    ap.add_argument("--out", default="runs/results.jsonl")
    ap.add_argument("--rpm", type=float, default=0, help="max requests per minute (e.g. 5 for a free Gemini key)")
    ap.add_argument("--max-tokens", type=int, default=2048, help="per reply, including any thinking tokens")
    ap.add_argument("--reasoning-effort", default=None, help="low | medium | high (APIs that support it)")
    a = ap.parse_args()
    RATE["gap"] = 60.0 / a.rpm if a.rpm else 0.0
    fams = list(FAMILIES) if a.families == "all" else a.families.split(",")
    jobs = [(f, s) for s in parse_seeds(a.seeds) for f in fams]
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    done = set()
    if os.path.exists(a.out):
        for line in open(a.out):
            try:
                done.add(json.loads(line)["task_id"])
            except Exception:
                pass
    tasks = [make_task(f, s) for f, s in jobs]
    tasks = [t for t in tasks if t.task_id not in done]
    print(f"{len(tasks)} episodes to run ({len(done)} already done)", flush=True)
    with cf.ThreadPoolExecutor(a.workers) as ex, open(a.out, "a") as fo:
        futs = {ex.submit(run_episode, t, a.base_url, a.model, a.api_key, a.max_steps, a.temperature, a.thinking,
                          a.max_tokens, a.reasoning_effort): t for t in tasks}
        for fu in cf.as_completed(futs):
            t = futs[fu]
            try:
                r = fu.result()
            except ServerDown as e:  # not the model's fault: leave unrecorded so a re-run resumes it
                print(f"{t.task_id:28s} SKIPPED (model server unreachable: {e})", flush=True)
                continue
            except Exception as e:  # noqa: BLE001
                r = {"task_id": t.task_id, "family": t.family, "score": 0.0, "error": repr(e)}
            fo.write(json.dumps(r) + "\n")
            fo.flush()
            fc = "; ".join(c["check"] for c in r.get("failed_checks", [])[:2])
            print(f"{r['task_id']:28s} score={r['score']:.0f} steps={r.get('steps')} {r.get('seconds')}s "
                  f"{('ERR ' + r['error'][:80]) if r.get('error') else ''} {fc}", flush=True)


if __name__ == "__main__":
    main()
