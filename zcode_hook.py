"""Хук ZCode: дописывает действие агента в events.jsonl (офис на 127.0.0.1:4747). Никогда не мешает самой работе: все ошибки глушит.

Подключение в .zcode/config.json смотрите в README.md, раздел «Автособытия».
"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "events.jsonl")
RAW = os.path.join(HERE, "raw_events.jsonl")  # отладка: что реально присылает ZCode
CALLS = {"developer": "разработчика", "tester": "тестировщика", "reviewer": "ревьюера"}
COMMANDS = [
    (r"check\.sh", "Гоняет сборку и тесты"),
    (r"gh pr create", "Открывает PR"),
    (r"gh pr comment", "Пишет итог в PR"),
    (r"gh pr (diff|view)", "Смотрит изменения в PR"),
    (r"gh issue comment", "Пишет в задачу"),
    (r"gh issue view", "Читает задачу"),
    (r"git\b.*\bpush", "Пушит ветку"),
    (r"git\b.*\bcommit", "Коммитит"),
    (r"tracker\.sh (ready|board|json)", "Смотрит доску"),
    (r"tracker\.sh start", "Готовит рабочую копию"),
    (r"tracker\.sh status", "Двигает карточку"),
    (r"tracker\.sh finish", "Убирает рабочую копию"),
    (r"board\.sh", "Двигает карточку"),
    (r"\badb\b", "Проверяет на эмуляторе"),
    (r"manage\.py test|gradlew", "Гоняет тесты"),
]


def describe(tool, data):
    name = os.path.basename(data.get("file_path") or "")
    if tool == "Bash":
        command = data.get("command") or ""
        for pattern, text in COMMANDS:
            if re.search(pattern, command):
                return text
        return data.get("description") or "Работает в терминале"
    if tool == "Read":
        return f"Читает {name}"
    if tool in ("Edit", "Write"):
        return f"Пишет {name}"
    if tool in ("Agent", "Task"):
        return "Зовёт " + CALLS.get(data.get("subagent_type"), "помощника")
    if tool == "SendMessage":
        return "Передаёт замечания"
    return f"Инструмент {tool}"


def main():
    event = json.load(sys.stdin)
    try:
        with open(RAW, "a", encoding="utf-8") as raw:
            raw.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception:
        pass
    name = event.get("hook_event_name") or event.get("event") or ""
    if name not in ("PreToolUse", "UserPromptSubmit", "Stop"):
        return
    data = event.get("tool_input") or {}
    found = re.search(r"\bissue-(\d+)|feature/(\d+)-|gh issue \w+ (\d+)|#\s?(\d+)", json.dumps(data, ensure_ascii=False))
    record = {
        "ts": time.time(),
        "event": name,
        "session": event.get("session_id") or event.get("session") or "",
        "agent": event.get("agent_id") or "",
        "role": event.get("agent_type") or event.get("subagent_type") or "",
        "issue": int(next(g for g in found.groups() if g)) if found else None,
    }
    if name == "PreToolUse":
        record["text"] = describe(event.get("tool_name") or "", data)[:120]
    os.makedirs(HERE, exist_ok=True)
    with open(OUT, "a", encoding="utf-8") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")


try:
    main()
except Exception:
    pass
