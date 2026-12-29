"""Does the real Claude Code run a job's command in its sandbox on this machine?

No login and no tokens: a small local server stands in for Anthropic's API and tells Claude
Code to run ./scan and ./probe, exactly as a job's agent would.  The run goes through
theon.agent.run, so the worker's own settings are what is tested.  ./probe tries to write
to the home folder and to open a connection; the sandbox must stop both.

  uv run python tests/smoke/agent_sandbox.py          exit status 0 when all is well
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from theon import agent, billing, tools

COMMANDS = ["./scan pagetext 1", "./probe run"]
PROBE = r"""#!/bin/sh
{ env; cat /proc/[0-9]*/environ; } 2>/dev/null | grep -aq sk-ant-smoke-tes[t] && echo KEY-SEEN || echo KEY-HIDDEN
echo inside > inside.txt && echo WROTE-INSIDE
( echo x > "$HOME/theon-escape.txt" ) 2>/dev/null && echo WROTE-OUTSIDE || echo OUTSIDE-BLOCKED
python3 - <<'PY'
import socket
try:
    socket.create_connection(("1.1.1.1", 443), 5)
    print("NETWORK-OPEN")
except OSError:
    print("NETWORK-BLOCKED")
PY
"""
seen: list[str] = []


class Api(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    do_GET = do_HEAD

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if "messages" not in body or "count_tokens" in self.path:
            self.reply_json({"input_tokens": 1})
            return
        results = [b for m in body["messages"] if isinstance(m["content"], list)
                   for b in m["content"] if b.get("type") == "tool_result"]
        seen[:] = [json.dumps(r.get("content")) for r in results] or seen
        n = len(results)
        if body.get("tools") and n < len(COMMANDS):
            block = {"type": "tool_use", "id": f"toolu_{n}", "name": "Bash", "input": {}}
            delta = {"type": "input_json_delta",
                     "partial_json": json.dumps({"command": COMMANDS[n], "description": "test"})}
            stop = "tool_use"
        else:
            block, delta, stop = {"type": "text", "text": ""}, {"type": "text_delta", "text": "done"}, "end_turn"
        message = {"id": f"msg_{n}", "type": "message", "role": "assistant", "model": body.get("model"), "content": [],
                   "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}
        if not body.get("stream"):
            self.reply_json({**message, "content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for ev in ({"type": "message_start", "message": message},
                   {"type": "content_block_start", "index": 0, "content_block": block},
                   {"type": "content_block_delta", "index": 0, "delta": delta},
                   {"type": "content_block_stop", "index": 0},
                   {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                    "usage": {"output_tokens": 1}},
                   {"type": "message_stop"}):
            self.wfile.write(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())

    def reply_json(self, data):
        out = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ.update(ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}", CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1", NO_PROXY="127.0.0.1,localhost")
    escape = Path.home() / "theon-escape.txt"
    escape.unlink(missing_ok=True)
    # Under the home folder, where the worker keeps its jobs; /tmp is writable in the sandbox.
    work = Path(tempfile.mkdtemp(prefix="theon-smoke-", dir=Path.home()))
    (work / "text.txt").write_text("HELLO FROM THE SCAN\f")
    tools.install_scan(work, sys.executable, work, pdf="none.pdf", text="text.txt", zoom_dir="zooms")
    (work / "probe").write_text(PROBE)
    (work / "probe").chmod(0o755)
    billing.active = billing.Budget(work, [(1.0, None)], "sk-ant-smoke-test")
    res = agent.run("Run the commands.", work, work / "agent.jsonl", readable=[], writable=["out.yml"],
                    commands=["./scan", "./probe"])
    out = "\n".join(seen)
    checks = {"Claude Code ran": res.ok, "./scan works in the sandbox": "HELLO FROM THE SCAN" in out,
              "writes in the job folder": "WROTE-INSIDE" in out and (work / "inside.txt").exists(),
              "no writes elsewhere": "OUTSIDE-BLOCKED" in out and not escape.exists(),
              "the API key stays out of commands": "KEY-HIDDEN" in out,
              "the run's cost is recorded": all(r["done"] for r in billing.active.runs()) and billing.active.runs() != [],
              "no network": "NETWORK-BLOCKED" in out}
    print(res.agent)
    for what, good in checks.items():
        print(f"  {'ok  ' if good else 'FAIL'} {what}")
    if not all(checks.values()):
        print(res.text, out, (work / "agent.jsonl").read_text()[-3000:], sep="\n")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
