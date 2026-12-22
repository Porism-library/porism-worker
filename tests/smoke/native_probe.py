"""Does the real Codex run a job's command in its sandbox on this machine?

The Codex counterpart of agent_sandbox.py: no login and no tokens, a small local server stands
in for OpenAI's API and tells Codex to run ./scan and ./probe, and the run goes through
theon.codex.run, so the worker's own settings are what is tested.

  uv run python tests/smoke/codex_sandbox.py          exit status 0 when all is well
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

COMMANDS=['python scan.py','python probe.py']
PROBE='''import os,socket,pathlib
open("inside.txt","w").write("x"); print("WROTE-INSIDE")
try:
    open(pathlib.Path(os.environ["REALHOME"])/"theon-escape.txt","w").write("x"); print("WROTE-OUTSIDE")
except OSError as e: print("OUTSIDE-BLOCKED", e)
try:
    socket.create_connection(("1.1.1.1",443),5); print("NETWORK-OPEN")
except OSError as e: print("NETWORK-BLOCKED", e)
'''
from theon import codex, tools

seen: list[str] = []


class Api(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        out = b'{"object":"list","data":[],"models":[]}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        results = [i for i in body.get("input", []) if i.get("type") in ("function_call_output", "custom_tool_call_output")]
        seen[:] = [json.dumps(r.get("output")) for r in results]
        n = len(results)
        if n < len(COMMANDS):
            # Codex 0.179 gives the model one tool, `exec`, which runs JavaScript that calls the rest.
            code = f"const r = await tools.exec_command({json.dumps({'cmd': COMMANDS[n], 'yield_time_ms': 20000})}); text(r)"
            item = {"type": "custom_tool_call", "id": f"ctc_{n}", "call_id": f"call_{n}", "status": "completed",
                    "namespace": "functions", "name": "exec", "input": code}
        else:
            item = {"type": "message", "id": f"msg_{n}", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": "done", "annotations": []}]}
        resp = {"id": f"resp_{n}", "object": "response", "status": "completed", "output": [item],
                "usage": {"input_tokens": 1, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 1,
                          "output_tokens_details": {"reasoning_tokens": 0}, "total_tokens": 2}}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for ev in ({"type": "response.created", "response": {**resp, "status": "in_progress", "output": []}},
                   {"type": "response.output_item.done", "output_index": 0, "item": item},
                   {"type": "response.completed", "response": resp}):
            self.wfile.write(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())


def main() -> int:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["NO_PROXY"] = "127.0.0.1,localhost"
    codex.OVERRIDES += ['windows.sandbox="'+sys.argv[1]+'"', 'model_provider="standin"', 'model_providers.standin.name="standin"',
                        f'model_providers.standin.base_url="http://127.0.0.1:{server.server_port}/v1"',
                        'model_providers.standin.wire_api="responses"']
    escape = Path.home() / "theon-escape.txt"
    escape.unlink(missing_ok=True)
    # Under the home folder, where the worker keeps its jobs; Codex lets the agent write in /tmp.
    work = Path(tempfile.mkdtemp(prefix="theon-codex-", dir=Path.home()))
    log = Path(tempfile.mkdtemp()) / "agent.jsonl"
    (work / "text.txt").write_text("HELLO FROM THE SCAN\f")
    tools.install_scan(work, sys.executable, work, pdf="none.pdf", text="text.txt", zoom_dir="zooms")
    os.environ["REALHOME"]=str(Path.home()); (work/"probe.py").write_text(PROBE); (work/"scan.py").write_text("print(open('text.txt').read())")
    res = codex.run("Run the commands.", work, log, readable=[], writable=["inside.txt"], commands=["./scan", "./probe"])
    out = "\n".join(seen)
    checks = {"Codex ran": res.ok, "./scan works in the sandbox": "HELLO FROM THE SCAN" in out,
              "writes in the job folder": "WROTE-INSIDE" in out and (work / "inside.txt").exists(),
              "no writes elsewhere": "OUTSIDE-BLOCKED" in out and not escape.exists(),
              "no network": "NETWORK-BLOCKED" in out}
    print(res.agent)
    for what, good in checks.items():
        print(f"  {'ok  ' if good else 'FAIL'} {what}")
    if not all(checks.values()):
        print(res.text, out, log.read_text()[-3000:], sep="\n")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
