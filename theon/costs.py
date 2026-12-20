"""Where an agent run's tokens went, read from the worker's own .jsonl logs.

Cost follows turns times context: every turn re-reads what the session holds, and page
images are what it mostly holds.  So the numbers that explain a bill are the turns, the
tokens read from cache (the context carried from turn to turn), and how many images the
agent opened (zooms, contact sheets, whole pages).  `theon cost` prints them per run.

Claude Code's stream-json log is read; a log in another form (Codex) gives what it can.
"""
from __future__ import annotations

import json
import re
from pathlib import Path


def summarize(log: Path) -> dict:
    out = {"log": log.name, "turns": None, "cost_usd": None, "input": 0, "cache_write": 0, "cache_read": 0,
           "output": 0, "zooms": 0, "sheets": 0, "pagetext": 0, "images_read": 0, "other_tools": 0,
           "peak_context": 0}
    try:
        lines = log.read_text(errors="replace").splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result":
            u = ev.get("usage") or {}
            out.update(turns=ev.get("num_turns"), cost_usd=ev.get("total_cost_usd"),
                       input=int(u.get("input_tokens") or 0),
                       cache_write=int(u.get("cache_creation_input_tokens") or 0),
                       cache_read=int(u.get("cache_read_input_tokens") or 0),
                       output=int(u.get("output_tokens") or 0))
        elif ev.get("type") == "assistant":
            msg = ev.get("message") or {}
            u = msg.get("usage") or {}
            context = sum(int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens",
                                                       "cache_read_input_tokens"))
            out["peak_context"] = max(out["peak_context"], context)
            for block in msg.get("content") or []:
                if not (isinstance(block, dict) and block.get("type") == "tool_use"):
                    continue
                inp = block.get("input") or {}
                cmd = str(inp.get("command") or "")
                path = str(inp.get("file_path") or "")
                if re.search(r"\bscan zoom\b", cmd):
                    out["zooms"] += 1
                elif re.search(r"\bscan sheet\b", cmd):
                    out["sheets"] += 1
                elif re.search(r"\bscan pagetext\b", cmd):
                    out["pagetext"] += 1
                elif path.lower().endswith((".png", ".jpg", ".jpeg", ".pdf")):
                    out["images_read"] += 1
                else:
                    out["other_tools"] += 1
    return out


def table(rows: list[dict]) -> str:
    if not rows:
        return "no logs"
    head = ("| run | turns | cost | cache read | cache write | output | peak context | zooms | sheets | images read |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    k = lambda n: f"{n / 1000:.0f}k" if n else "0"
    body = [f"| {r['log'][:70]} | {r['turns'] if r['turns'] is not None else '?'} | "
            f"{'$%.2f' % r['cost_usd'] if r['cost_usd'] is not None else '?'} | {k(r['cache_read'])} | "
            f"{k(r['cache_write'])} | {k(r['output'])} | {k(r['peak_context'])} | {r['zooms']} | {r['sheets']} | "
            f"{r['images_read']} |" for r in rows]
    cost = sum(r["cost_usd"] or 0 for r in rows)
    turns = sum(r["turns"] or 0 for r in rows)
    foot = (f"\n{len(rows)} run(s): ${cost:.2f}, {turns} turns, {k(sum(r['cache_read'] for r in rows))} tokens "
            f"read from cache, {sum(r['zooms'] for r in rows)} zooms.")
    return "\n".join([head, *body]) + foot
