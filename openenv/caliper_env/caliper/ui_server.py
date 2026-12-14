"""Browser UI mode: serves the Brightside Office web app on top of the same engine and graders.

  python -m caliper.ui_server --family quote_request --seed 3 --port 8800

Agents (computer-use / browser) operate the app at http://host:8800/. Every UI action goes through the same tool
functions as API mode, so task graders apply unchanged. Harness-only endpoints live under /admin/<token>/ :
  GET  task    -> prompt + task id          POST grade  -> grader result
  POST reset   -> restore initial state     POST answer -> {"answer": "..."} for question tasks
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .env import CaliperEnv
from .tasks import make_task
from .world import ZONES, clone

HERE = os.path.dirname(os.path.abspath(__file__))
UI_DIR = os.path.join(HERE, "ui")
BLOCKED_IN_UI = {"submit_answer", "finish"}


class Session:
    def __init__(self, family, seed):
        self.lock = threading.Lock()
        self.task = make_task(family, seed)
        self.reset()

    def reset(self):
        self.init = clone(self.task.state)
        self.env = CaliperEnv(clone(self.task.state))


def make_handler(sess: Session, token: str):
    class H(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="application/json"):
            data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def log_message(self, *a):
            pass

        def do_GET(self):
            p = self.path.split("?")[0]
            st = sess.env.st
            if p in ("/", "/index.html"):
                return self._send(200, open(os.path.join(UI_DIR, "index.html"), "rb").read(), "text/html; charset=utf-8")
            if p == "/api/meta":
                return self._send(200, {"company": st["meta"]["company"], "today": st["meta"]["today"],
                                        "now": st["meta"]["now"],
                                        "unread": sum(1 for e in st["inbox"].values() if not e["read"]),
                                        "draft_bills": sum(1 for b in st.get("bills", {}).values() if b["status"] == "draft"),
                                        "zones": ZONES})
            if p == "/api/bas":
                return self._send(200, {"bas": sorted(st.get("bas", {}).values(), key=lambda x: x["id"])})
            if p == "/api/reconciliations":
                return self._send(200, {"reconciliations": sorted(st.get("reconciliations", {}).values(),
                                                                  key=lambda x: (x["month"], x["id"]), reverse=True)})
            if p == "/api/sent":
                return self._send(200, {"emails": sorted(st["outbox"].values(), key=lambda e: e.get("sent", ""), reverse=True)})
            if p == "/api/purchase-orders":
                return self._send(200, {"purchase_orders": list(st["purchase_orders"].values())})
            if p == f"/admin/{token}/task":
                t = sess.task
                return self._send(200, {"task_id": t.task_id, "family": t.family, "prompt": t.prompt})
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            p = self.path.split("?")[0]
            if p == "/api/call":
                body = self._json()
                name = body.get("name")
                if name in BLOCKED_IN_UI:
                    return self._send(400, {"error": "not available"})
                with sess.lock:
                    out = sess.env.call(name, body.get("args") or {})
                return self._send(200, out)
            if p == f"/admin/{token}/grade":
                with sess.lock:
                    return self._send(200, sess.task.grade(sess.init, sess.env.st))
            if p == f"/admin/{token}/reset":
                with sess.lock:
                    sess.reset()
                return self._send(200, {"ok": True})
            if p == f"/admin/{token}/answer":
                with sess.lock:
                    sess.env.st["answers"].append(str(self._json().get("answer", "")))
                return self._send(200, {"ok": True})
            return self._send(404, {"error": "not found"})

    return H


def serve(family, seed, port=8800, host="127.0.0.1", token=None):
    token = token or secrets.token_hex(8)
    sess = Session(family, seed)
    srv = ThreadingHTTPServer((host, port), make_handler(sess, token))
    return srv, sess, token


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", required=True)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--port", type=int, default=8800)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--token", default=None)
    a = ap.parse_args()
    srv, sess, token = serve(a.family, a.seed, a.port, a.host, a.token)
    print(f"Brightside Office on http://{a.host}:{a.port}/  task={sess.task.task_id}")
    print(f"admin: /admin/{token}/task  /admin/{token}/grade  /admin/{token}/reset  /admin/{token}/answer")
    srv.serve_forever()


if __name__ == "__main__":
    main()
