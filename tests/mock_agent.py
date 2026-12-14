"""End-to-end harness test with a scripted "model".

A tiny OpenAI-compatible server replays the reference solver's tool calls one at a time (the task id is passed as the
model name). Running the real harness against it must score 1.0 on every family; this proves the harness, the
tool schemas and the grader agree. A second pass makes the scripted model stop halfway and must score 0.

  python tests/mock_agent.py [seed]
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from caliper.env import CaliperEnv  # noqa: E402
from caliper.tasks import FAMILIES, make_task  # noqa: E402
from caliper.world import clone  # noqa: E402
from harness.run_agent import run_episode  # noqa: E402

SCRIPTS = {}


def record(task):
    env = CaliperEnv(clone(task.state))
    calls, real = [], env.call
    env.call = lambda n, a: (calls.append((n, dict(a))), real(n, a))[1]
    task.oracle(env)
    return calls


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        script = SCRIPTS[body["model"]]
        k = sum(1 for m in body["messages"] if m["role"] == "assistant")
        if k < len(script):
            n, a = script[k]
            msg = {"role": "assistant", "content": "",
                   "tool_calls": [{"id": f"call_{k}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}]}
        else:
            msg = {"role": "assistant", "content": "All done."}
        out = json.dumps({"choices": [{"message": msg, "finish_reason": "tool_calls"}],
                          "usage": {"prompt_tokens": 1, "completion_tokens": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def main():
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    srv = ThreadingHTTPServer(("127.0.0.1", 8077), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:8077/v1"
    ok = half0 = 0
    for fam in FAMILIES:
        t = make_task(fam, seed)
        calls = record(t)
        SCRIPTS[t.task_id] = calls
        r = run_episode(t, url, t.task_id)
        writes = [i for i, (n, _) in enumerate(calls) if not n.startswith(("get_", "list_", "read_", "search_", "finish"))]
        cut = writes[len(writes) // 2] if len(writes) > 1 else 0
        SCRIPTS[t.task_id + "/half"] = calls[:cut] + [("finish", {"summary": "done"})]
        h = run_episode(t, url, t.task_id + "/half")
        ok += r["score"] == 1.0
        half0 += h["score"] == 0.0
        print(f"{t.task_id:28s} full={r['score']:.0f} steps={r['steps']:3d} | stopped-halfway={h['score']:.0f} "
              f"partial={h['checks_passed']}/{h['checks_total']}", flush=True)
    srv.shutdown()
    print(f"\nscripted full run: {ok}/{len(FAMILIES)} score 1   |   stopped halfway: {half0}/{len(FAMILIES)} score 0")


if __name__ == "__main__":
    main()
