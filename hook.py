"""Хук Claude Code и ZCode: дописывает действие агента в events.jsonl офиса.

Подключается командой `python3 office.py connect <папка проекта>`. Никогда не мешает
самой работе: все ошибки глушит. Содержимое файлов, команд и запросов не сохраняет,
только короткое описание действия.
"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("OFFICE_EVENTS") or os.path.join(HERE, "events.jsonl")
EVENTS = ("PreToolUse", "UserPromptSubmit", "Stop", "SubagentStart", "SubagentStop", "SessionEnd")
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
    (r"manage\.py test|gradlew|pytest|(npm|yarn|pnpm|go|cargo) (run )?test", "Гоняет тесты"),
]
ISSUE = re.compile(r"\bissue-(\d{1,6})\b|feature/(\d{1,6})-|gh issue \w+ (\d{1,6})\b"
                   r"|tracker\.sh \w+ (\d{1,6})\b|(?<![\w&#/])#(\d{1,5})\b")


def role_of(agent_type):
    """Любой субагент получает место в офисе: по имени, а незнакомый садится к разработчикам."""
    name = (agent_type or "").lower()
    if not name:
        return ""
    if re.search(r"review|audit|security", name):
        return "reviewer"
    if re.search(r"test|\bqa\b|verif", name):
        return "tester"
    return "developer"


def issue_of(data):
    # Содержимое файлов не смотрим: там «#23303a» — цвет, а не задача
    text = "\n".join(str(data.get(k) or "") for k in ("command", "description", "prompt", "file_path"))
    found = ISSUE.search(text)
    return int(next(g for g in found.groups() if g)) if found else None


def describe(tool, data):
    name = os.path.basename((data.get("file_path") or "").replace("\\", "/"))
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
    if tool in ("Grep", "Glob"):
        return "Ищет по коду"
    if tool in ("WebSearch", "WebFetch"):
        return "Ищет в интернете"
    if tool in ("Agent", "Task"):
        return "Зовёт " + CALLS.get(role_of(data.get("subagent_type")), "помощника")
    if tool == "SendMessage":
        return "Передаёт замечания"
    if tool == "SubagentHandback":
        return "Сдаёт результат"
    return f"Инструмент {tool}"


def make_record(event, source, now):
    name = event.get("hook_event_name") or event.get("event") or ""
    tool = event.get("tool_name") or ""
    data = event.get("tool_input")
    data = data if isinstance(data, dict) else {}
    session = event.get("session_id") or event.get("session") or ""
    agent = event.get("agent_id") or ""
    kind = event.get("agent_type") or event.get("subagent_type") or ""
    role = role_of(kind) if agent else ""

    if source == "zcode":
        if name in ("PostToolUse", "PostToolUseFailure") and tool in ("Agent", "Task"):
            # События «субагент закончил» в ZCode нет, видно только возврат из вызова
            return {"ts": now, "event": "AgentReturned", "session": session, "agent": "",
                    "role": role_of(data.get("subagent_type")) or "developer", "issue": None, "source": source}
        if not agent and re.search(r"develop|test|review", kind.lower()):
            # agent_id ZCode не обещает: различаем субагентов по сессии и имени
            agent, role = f"{session}:{kind}", role_of(kind)
        if name == "Stop" and agent:
            name = "SubagentStop"
    if name not in EVENTS:
        return None
    record = {"ts": now, "event": name, "session": session, "agent": agent, "role": role,
              "issue": issue_of(data), "source": source}
    if name == "PreToolUse":
        record["text"] = describe(tool, data)[:120]
    return record


def run(source="claude"):
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        record = make_record(event, source, time.time())
        if record:
            with open(OUT, "a", encoding="utf-8") as out:
                out.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


if __name__ == "__main__":
    run("zcode" if "zcode" in sys.argv[1:] else "claude")
