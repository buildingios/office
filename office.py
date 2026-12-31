"""Офис агентов: запуск и настройка. Работает на macOS, Linux и Windows, нужен только Python 3.8+.

    python3 office.py                      открыть офис
    python3 office.py demo                 открыть офис с выдуманными данными
    python3 office.py stop                 закрыть офис
    python3 office.py connect ПАПКА        подключить проект с Claude Code
    python3 office.py connect ПАПКА --zcode    подключить проект с ZCode
    python3 office.py disconnect ПАПКА     убрать подключение (и Claude Code, и ZCode)
    python3 office.py board ССЫЛКА [--repo ВЛАДЕЛЕЦ/РЕПО] [--title НАЗВАНИЕ]
                                           подключить доску GitHub Projects
"""
import argparse
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
HOOK = os.path.join(HERE, "hook.py")
CONFIG = os.environ.get("OFFICE_CONFIG") or os.path.join(HERE, "config.json")
LOG = os.path.join(HERE, "office.log")
PORT = int(os.environ.get("OFFICE_PORT", "4747"))
URL = f"http://127.0.0.1:{PORT}"
CLAUDE_EVENTS = ("UserPromptSubmit", "PreToolUse", "SubagentStart", "SubagentStop", "Stop", "SessionEnd")
ZCODE_EVENTS = ("UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop")


def health():
    """pid запущенного офиса или None, если на порту отвечает не он."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(URL + "/health", timeout=2) as reply:
            data = json.load(reply)
        return data["pid"] if data.get("office") else None
    except Exception:
        return None


def port_free():
    # Пробуем занять порт сами: Windows на соединение со свободным портом отвечает слишком долго
    with socket.socket() as probe:
        option = socket.SO_EXCLUSIVEADDRUSE if os.name == "nt" else socket.SO_REUSEADDR
        probe.setsockopt(socket.SOL_SOCKET, option, 1)
        try:
            probe.bind(("127.0.0.1", PORT))
        except OSError:
            return False
    return True


def start(page="/", show=True):
    pid = health()
    if not pid:
        if not port_free():
            raise SystemExit(f"Порт {PORT} занят другой программой. Выберите другой через переменную OFFICE_PORT.")
        options = {"start_new_session": True}
        if os.name == "nt":
            options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
        with open(LOG, "w", encoding="utf-8") as log:
            subprocess.Popen([sys.executable, os.path.join(HERE, "server.py")],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, **options)
        deadline = time.monotonic() + 15
        while not pid and time.monotonic() < deadline:
            time.sleep(0.25)
            pid = health()
    if not pid:
        raise SystemExit(f"Офис не запустился, подробности в {LOG}")
    if show and not os.environ.get("OFFICE_NO_OPEN"):
        webbrowser.open(URL + page)
    print(URL + page)


def stop():
    pid = health()
    if not pid:
        print("Офис не запущен")
        return
    os.kill(pid, signal.SIGTERM)
    print("Офис закрыт")


def read_json(path):
    try:
        with open(path, encoding="utf-8-sig") as source:
            data = json.load(source)
    except FileNotFoundError:
        return {}
    except ValueError as error:
        raise SystemExit(f"Не могу разобрать {path}: {error}. Файл не изменён.")
    if not isinstance(data, dict):
        raise SystemExit(f"В {path} ожидался объект JSON. Файл не изменён.")
    return data


def write_json(path, data):
    path = os.path.realpath(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    draft = path + ".office-tmp"
    with open(draft, "w", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")
    if os.path.exists(path):
        os.chmod(draft, os.stat(path).st_mode & 0o777)
    os.replace(draft, path)


def is_ours(handler):
    line = " ".join([str(handler.get("command") or ""), *map(str, handler.get("args") or [])])
    return HOOK in line or shlex.quote(HOOK) in line


def without_ours(events):
    """Убирает только хуки этого офиса, чужие оставляет как были."""
    result = {}
    for name, groups in events.items():
        kept = []
        for group in groups:
            handlers = group.get("hooks", [])
            rest = [h for h in handlers if not is_ours(h)]
            if rest or not handlers:
                kept.append({**group, "hooks": rest} if len(rest) != len(handlers) else group)
        if kept or not groups:
            result[name] = kept
    return result


def claude_handler():
    if os.name == "nt":  # без оболочки: там может быть и Git Bash, и PowerShell
        return {"type": "command", "command": sys.executable, "args": [HOOK], "timeout": 5}
    return {"type": "command", "command": f"{shlex.quote(sys.executable)} {shlex.quote(HOOK)}", "timeout": 5}


def connect(project, zcode):
    if not os.path.isdir(project):
        raise SystemExit(f"Нет такой папки: {project}")
    if zcode:
        path = os.path.join(project, ".zcode", "config.json")
        config = read_json(path)
        hooks = config.setdefault("hooks", {})
        hooks["enabled"] = True
        events = hooks["events"] = without_ours(hooks.get("events") or {})
        for name in ZCODE_EVENTS:
            group = {"hooks": [{"type": "process", "command": sys.executable, "args": [HOOK, "zcode"], "timeoutMs": 5000}]}
            if name.startswith("PostToolUse"):
                group["matcher"] = "Agent|Task"
            events.setdefault(name, []).append(group)
    else:
        path = os.path.join(project, ".claude", "settings.local.json")
        config = read_json(path)
        events = config["hooks"] = without_ours(config.get("hooks") or {})
        for name in CLAUDE_EVENTS:
            events.setdefault(name, []).append({"hooks": [claude_handler()]})
    write_json(path, config)
    print(f"Подключено: {path}")
    print("Перезапустите ZCode и подтвердите доверие к хукам проекта." if zcode
          else "Перезапустите Claude Code в этом проекте.")
    try:
        ignored = subprocess.run(["git", "-C", project, "check-ignore", "-q", path], capture_output=True).returncode
        if ignored == 1:
            print("Внимание: в файле пути этого компьютера, не добавляйте его в git.")
    except OSError:
        pass


def disconnect(project):
    found = False
    for parts, nested in (((".claude", "settings.local.json"), False), ((".zcode", "config.json"), True)):
        path = os.path.join(project, *parts)
        config = read_json(path)
        hooks = config.get("hooks") or {}
        before = (hooks.get("events") or {}) if nested else hooks
        after = without_ours(before)
        if after == before:
            continue
        if nested:
            hooks["events"] = after
        elif after:
            config["hooks"] = after
        else:
            del config["hooks"]
        write_json(path, config)
        print(f"Отключено: {path}")
        found = True
    if not found:
        print("Офис к этому проекту не подключён")


def board(link, repo, title):
    match = re.search(r"github\.com/(?:users|orgs)/([\w.-]+)/projects/(\d+)", link) or re.fullmatch(r"([\w.-]+)/(\d+)", link)
    if not match:
        raise SystemExit("Нужна ссылка вида https://github.com/users/ИМЯ/projects/1 или короткая запись ИМЯ/1")
    if repo and not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise SystemExit("Репозиторий указывайте как ВЛАДЕЛЕЦ/РЕПО")
    config = read_json(CONFIG)
    config.update(owner=match[1], number=int(match[2]))
    if repo:
        config["repo"] = repo
    if title:
        config["title"] = title
    write_json(CONFIG, config)
    print(f"Доска: {match[1]}, проект {match[2]}. Офис подхватит её сам.")
    print("Если доска не откроется: gh auth login, затем gh auth refresh -s read:project")


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    for name in ("start", "demo", "stop"):
        commands.add_parser(name)
    plug = commands.add_parser("connect")
    plug.add_argument("project")
    plug.add_argument("--zcode", action="store_true")
    commands.add_parser("disconnect").add_argument("project")
    link = commands.add_parser("board")
    link.add_argument("link")
    link.add_argument("--repo")
    link.add_argument("--title")
    args = parser.parse_args()
    if args.command == "stop":
        stop()
    elif args.command == "connect":
        connect(os.path.abspath(os.path.expanduser(args.project)), args.zcode)
    elif args.command == "disconnect":
        disconnect(os.path.abspath(os.path.expanduser(args.project)))
    elif args.command == "board":
        board(args.link, args.repo, args.title)
    else:
        start("/?demo" if args.command == "demo" else "/")


if __name__ == "__main__":
    main()
