"""Minimal OpenAI-compatible /v1/chat/completions server on Hugging Face transformers (single stream).

For GPUs where vLLM's attention kernels are slow (e.g. Turing T4). Keeps the KV cache of the previous request and
reuses the longest common token prefix, so each agent turn only prefills the new tokens.
Tool calls are parsed from Hermes/Qwen-style <tool_call>{...}</tool_call> blocks.

  python harness/hf_server.py --model /content/models/qwen3-4b --port 8011
"""
import argparse
import json
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, DynamicCache

TOOL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


class Engine:
    def __init__(self, path, dtype=torch.float16):
        self.tok = AutoTokenizer.from_pretrained(path)
        self.model = AutoModelForCausalLM.from_pretrained(path, dtype=dtype, device_map="cuda",
                                                          attn_implementation="sdpa").eval()
        self.cache, self.cache_ids = None, []
        self.lock = threading.Lock()

    def chat(self, messages, tools=None, max_tokens=1024, temperature=0.7, top_p=0.8):
        msgs = []
        for m in messages:
            m = dict(m)
            if m.get("tool_calls"):
                m["tool_calls"] = [{"type": "function", "function": {
                    "name": c["function"]["name"],
                    "arguments": json.loads(c["function"]["arguments"]) if isinstance(c["function"]["arguments"], str)
                    else c["function"]["arguments"]}} for c in m["tool_calls"]]
            if m.get("content") is None:
                m["content"] = ""
            msgs.append(m)
        ids = self.tok.apply_chat_template(msgs, tools=tools, add_generation_prompt=True, tokenize=True,
                                           return_dict=False)
        if isinstance(ids, dict):
            ids = ids["input_ids"]
        with self.lock, torch.inference_mode():
            common = 0
            for a, b in zip(self.cache_ids, ids):
                if a != b:
                    break
                common += 1
            common = min(common, len(ids) - 1)
            if self.cache is None or common == 0:
                self.cache = DynamicCache()
                common = 0
            else:
                have = self.cache.get_seq_length()
                common = min(common, have)
                if have > common:
                    self.cache.crop(common - have)  # transformers>=5: negative = number of tokens to drop
            # chunked prefill: feed all but the last new token in 2048-token chunks so long contexts fit on a 16 GB GPU
            pos = common
            while len(ids) - 1 - pos > 0:
                end = min(pos + 2048, len(ids) - 1)
                chunk = torch.tensor([ids[pos:end]], device="cuda")
                self.model(input_ids=chunk, past_key_values=self.cache, use_cache=True,
                           cache_position=torch.arange(pos, end, device="cuda"), logits_to_keep=1)
                pos = end
            inp = torch.tensor([ids], device="cuda")
            out = self.model.generate(inp, past_key_values=self.cache, max_new_tokens=max_tokens,
                                      do_sample=temperature > 0, temperature=max(temperature, 1e-5), top_p=top_p,
                                      top_k=20, pad_token_id=self.tok.eos_token_id)
            gen = out[0, len(ids):].tolist()
            self.cache_ids = ids + gen
            torch.cuda.empty_cache()
        text = self.tok.decode(gen, skip_special_tokens=True)
        calls = []
        for i, mt in enumerate(TOOL_RE.finditer(text)):
            try:
                o = json.loads(mt.group(1))
                calls.append({"id": f"call_{uuid.uuid4().hex[:8]}", "type": "function",
                              "function": {"name": o["name"], "arguments": json.dumps(o.get("arguments", {}))}})
            except Exception:
                pass
        content = TOOL_RE.sub("", text).strip() if calls else text.strip()
        msg = {"role": "assistant", "content": content or None}
        if calls:
            msg["tool_calls"] = calls
        return msg, len(ids), len(gen), len(ids) - common


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--port", type=int, default=8011)
    a = ap.parse_args()
    eng = Engine(a.model)
    stats = {"req": 0, "gen": 0, "prefill": 0, "t": time.time()}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *x):
            pass

        def _send(self, code, obj):
            b = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path.startswith("/health"):
                return self._send(200, {"ok": True, **stats})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            try:
                msg, p, g, new = eng.chat(body["messages"], body.get("tools"), int(body.get("max_tokens") or 1024),
                                          float(body.get("temperature", 0.7)))
            except torch.cuda.OutOfMemoryError:
                torch.cuda.empty_cache()
                eng.cache, eng.cache_ids = None, []
                return self._send(400, {"error": {"message": "context too long for this GPU"}})
            stats["req"] += 1
            stats["gen"] += g
            stats["prefill"] += new
            self._send(200, {"id": uuid.uuid4().hex, "object": "chat.completion",
                             "choices": [{"index": 0, "message": msg, "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop"}],
                             "usage": {"prompt_tokens": p, "completion_tokens": g}})

    print("READY", flush=True)
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()


if __name__ == "__main__":
    main()
