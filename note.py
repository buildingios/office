"""Заметка менеджера для офиса (127.0.0.1:4747): дописывает событие в .claude/office/events.jsonl.

    note.py start РОЛЬ ISSUE AGENT [текст]   — агент сел за работу
    note.py stop  РОЛЬ AGENT                 — агент закончил
    note.py manager ТЕКСТ                    — действие менеджера
"""
import json
import os
import sys
import time

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "events.jsonl")


def main():
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    kind, rest = args[0], args[1:]
    now = time.time()
    if kind == "start":
        role, issue, agent = rest[0], int(rest[1]), rest[2]
        record = {"ts": now, "event": "SubagentStart", "session": agent, "agent": agent,
                  "role": role, "issue": issue, "text": " ".join(rest[3:]) or "Садится за работу"}
    elif kind == "stop":
        role, agent = rest[0], rest[1]
        record = {"ts": now, "event": "SubagentStop", "session": agent, "agent": agent,
                  "role": role, "issue": None}
    elif kind == "manager":
        record = {"ts": now, "event": "PreToolUse", "session": "manager", "agent": "",
                  "role": "", "issue": None, "text": " ".join(rest)[:120]}
    else:
        raise SystemExit(__doc__)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "a", encoding="utf-8") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")


main()
