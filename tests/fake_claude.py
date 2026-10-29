#!/usr/bin/env python3
"""Sahte `claude` komutu: stream-json olayları üretir; argümanları FAKE_CLAUDE_LOG dosyasına yazar.

Mesaja göre davranış: "uzun" → 60 sn bekler (durdurma testi), "giriş" → giriş hatası.
--resume kayip → "No conversation found" hatası.
"""
import json
import os
import sys
import time

args = sys.argv[1:]
msg = sys.stdin.read()
log = os.environ.get("FAKE_CLAUDE_LOG")
if log:
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps({"args": args, "msg": msg, "cwd": os.getcwd()}, ensure_ascii=False) + "\n")


def emit(ev):
    print(json.dumps(ev, ensure_ascii=False), flush=True)


resume = args[args.index("--resume") + 1] if "--resume" in args else None
sid = resume or "sess-1"
if resume == "kayip":
    emit({"type": "result", "is_error": True, "result": "No conversation found with session ID: kayip"})
    sys.exit(1)
emit({"type": "system", "subtype": "init", "session_id": sid})
if "giriş" in msg:
    emit({"type": "result", "is_error": True, "result": "Not logged in · Please run /login", "session_id": sid})
    sys.exit(1)
emit({"type": "assistant", "session_id": sid, "message": {"content": [
    {"type": "tool_use", "name": "Read", "input": {"file_path": os.path.join(os.getcwd(), "_AutoEdit", "state.json")}}]}})
if "uzun" in msg:
    time.sleep(60)
answer = f"Tamam: {msg.strip()[:40]}"
emit({"type": "assistant", "session_id": sid, "message": {"content": [{"type": "text", "text": answer}]}})
emit({"type": "result", "is_error": False, "result": answer, "session_id": sid})
