"""Офис агентов: http://127.0.0.1:4747 (порт меняется через OFFICE_PORT). Доступен только с этого компьютера."""
import json
import os
import socketserver
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
EVENTS = os.environ.get("OFFICE_EVENTS") or os.path.join(HERE, "events.jsonl")
PORT = int(os.environ.get("OFFICE_PORT", "4747"))
CONFIG = os.environ.get("OFFICE_CONFIG") or os.path.join(HERE, "config.json")
# Выдача заданий кликом пока выключена: очередь queue.jsonl ещё никто не разбирает
ASSIGN = os.environ.get("OFFICE_ASSIGN") == "1"
ROLES = ("developer", "tester", "reviewer")
SLOTS = 2
STALE = 20 * 60  # сборка может молчать до 10 минут, дольше 20 значит сессию закрыли
BOARD_EVERY = 60
TAIL = 1024 * 1024  # читаем только конец ленты, она растёт бесконечно
COLUMNS = {
    "ready": ("ready", "backlog", "todo", "to do", "no status"),
    "doing": ("in progress", "testing", "doing"),
    "hidden": ("done", "closed"),
}

board = {"items": [], "error": None, "at": 0, "key": None}
board_lock = threading.Lock()
prs = {"items": [], "error": None, "at": 0, "key": None}
prs_lock = threading.Lock()
QUEUE = os.path.join(HERE, "queue.jsonl")
PRS_EVERY = 90


def load_config():
    """Настройки из config.json (пишет office.py board), переменные окружения главнее."""
    try:
        with open(CONFIG, encoding="utf-8-sig") as source:
            saved = json.load(source)
    except (OSError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    env = os.environ.get
    owner = env("OFFICE_BOARD_OWNER") or saved.get("owner")
    repo = env("OFFICE_BOARD_REPO") or saved.get("repo")
    if repo and "/" not in repo:
        repo = f"{owner}/{repo}" if owner else None
    try:
        number = int(env("OFFICE_BOARD_NUMBER") or saved.get("number") or 0)
    except (TypeError, ValueError):
        number = 0
    return {"title": env("OFFICE_TITLE") or saved.get("title") or "Офис агентов",
            "owner": owner, "number": number, "repo": repo}


def column_of(status):
    name = (status or "no status").strip().lower()
    return next((column for column, names in COLUMNS.items() if name in names), "review")


def gh(*args):
    for attempt in range(3):  # связь с GitHub иногда рвётся на ровном месте
        try:
            out = subprocess.run(["gh", *args], capture_output=True, encoding="utf-8", timeout=30, check=True).stdout
            return json.loads(out)
        except subprocess.CalledProcessError:
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


def refresh(cache, lock, key, every, load, failure):
    """Обновляет кэш в фоне: по времени или сразу, если сменились настройки."""
    if not lock.acquire(blocking=False):
        return
    if cache["key"] == key and time.time() - cache["at"] < every:
        lock.release()
        return
    if cache["key"] != key:
        cache.update(items=[], error=None, at=0, key=key)

    def work():
        try:
            cache.update(items=load(), error=None)
        except FileNotFoundError:
            cache["error"] = "Для доски установите GitHub CLI (gh)"
        except Exception:
            cache["error"] = failure
        finally:
            cache["at"] = time.time()
            lock.release()

    threading.Thread(target=work, daemon=True).start()


def append_jsonl(path, record):
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")


def refresh_prs(config):
    """Открытые pull request'ы репозитория."""
    repo = config["repo"]
    if not repo:
        return

    def load():
        rows = gh("pr", "list", "-R", repo, "--json", "number,title,author,updatedAt", "--limit", "10")
        return [{"number": r["number"], "title": r["title"], "author": (r.get("author") or {}).get("login") or "ghost",
                 "updated": r["updatedAt"][:16].replace("T", " ")} for r in rows]

    refresh(prs, prs_lock, repo, PRS_EVERY, load, "Список PR не отвечает")


def read_events():
    try:
        with open(EVENTS, "rb") as source:
            size = source.seek(0, os.SEEK_END)
            source.seek(max(0, size - TAIL))
            lines = source.read().split(b"\n")
    except FileNotFoundError:
        return []
    if size > TAIL:
        lines = lines[1:]  # первая строка обрезана посередине
    events = []
    for line in lines[-4000:]:
        try:
            event = json.loads(line)
            events.append({"session": "", "agent": "", "role": "", "issue": None, "text": "", "source": "",
                           **event, "event": event["event"], "ts": float(event["ts"])})
        except (ValueError, KeyError, TypeError):
            pass  # строка ещё дописывается
    return events


def build_state(events, now):
    agents, feed = {}, []
    manager = {"active": False, "text": "Ждёт задание", "ts": None, "issue": None}

    def say(who, issue, text, ts):
        feed.append({"who": who, "issue": issue, "text": text, "ts": ts})

    def release(agent, ts):
        if agent["active"]:
            agent.update(active=False, text="Закончил", ts=ts)

    for e in events:
        kind, ts = e["event"], e["ts"]
        for agent in agents.values():
            if ts - agent["ts"] > STALE:
                release(agent, ts)
        if kind == "SessionEnd":
            for agent in agents.values():
                if agent["session"] == e["session"]:
                    release(agent, ts)
            manager.update(active=False, text="Ждёт задание", ts=ts, issue=None)
        elif kind == "AgentReturned":
            # Кто именно вернулся, ZCode не говорит: берём того, кто молчит дольше всех
            done = [a for a in agents.values() if a["active"] and a["session"] == e["session"] and a["role"] == e["role"]]
            if done:
                agent = min(done, key=lambda a: a["ts"])
                release(agent, ts)
                say(agent["role"], agent["issue"], "Закончил", ts)
        elif not e["agent"]:
            if kind == "PreToolUse":
                manager.update(active=True, text=e["text"], ts=ts, issue=e["issue"])
                say("manager", e["issue"], e["text"], ts)
            elif kind == "UserPromptSubmit":
                manager.update(active=True, text="Разбирает задание", ts=ts, issue=None)
            elif kind == "Stop":
                if e["source"] == "zcode":  # ответ готов, значит и субагенты закончили
                    for agent in agents.values():
                        if agent["session"] == e["session"]:
                            release(agent, ts)
                manager.update(active=False, text="Ждёт задание", ts=ts, issue=None)
        elif e["role"] in ROLES:
            agent = agents.get(e["agent"])
            if kind == "SubagentStop":
                if agent and agent["active"]:
                    release(agent, ts)
                    say(agent["role"], agent["issue"], "Закончил", ts)
                continue
            if kind not in ("SubagentStart", "PreToolUse"):
                continue
            if not agent:
                agent = agents[e["agent"]] = {"role": e["role"], "session": e["session"], "issue": None, "active": False, "slot": None}
            if not agent["active"]:
                busy = {a["slot"] for a in agents.values() if a["active"] and a["role"] == agent["role"]}
                agent.update(active=True, since=ts, slot=next(i for i in range(len(busy) + 1) if i not in busy))
            agent["ts"] = ts
            agent["issue"] = e["issue"] or agent["issue"]
            agent["text"] = e.get("text") or "Садится за работу"
            say(agent["role"], agent["issue"], agent["text"], ts)

    for agent in agents.values():
        if now - agent["ts"] > STALE:
            release(agent, now)
    working = [a for a in agents.values() if a["active"]]
    if manager["active"] and now - manager["ts"] > STALE:
        manager.update(active=False, text="Ждёт задание")
    if not manager["active"] and working:
        manager["text"] = "Ждёт, пока агенты закончат"

    staff = []
    for role in ROLES:
        for slot in range(SLOTS):
            found = next((a for a in working if a["role"] == role and a["slot"] == slot), None)
            keys = ("issue", "text", "ts", "since")
            staff.append({"role": role, "slot": slot, "active": bool(found), **{k: found[k] if found else None for k in keys}})
    return {"now": now, "manager": manager, "staff": staff, "feed": feed[-60:][::-1],
            "extra": sum(a["slot"] >= SLOTS for a in working), "connected": bool(events)}


QUERY = '''
query($owner: String!, $number: Int!, $endCursor: String) {
  repositoryOwner(login: $owner) { ... on ProjectV2Owner { projectV2(number: $number) {
    items(first: 100, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
        content { ... on Issue { number title state } }
      }
    }
  } } }
}'''


def refresh_board(config):
    """Открытые задачи доски GitHub Projects, личной или организации."""
    owner, number = config["owner"], config["number"]
    if not owner or not number:
        return

    def load():
        items = []
        for page in gh("api", "graphql", "--paginate", "--slurp", "-f", f"owner={owner}",
                       "-F", f"number={number}", "-f", f"query={QUERY}"):
            for node in page["data"]["repositoryOwner"]["projectV2"]["items"]["nodes"]:
                content = node.get("content") or {}
                column = column_of((node.get("status") or {}).get("name"))
                if content.get("state") == "OPEN" and column != "hidden":
                    items.append({"number": content["number"], "title": content["title"], "column": column})
        return items

    refresh(board, board_lock, (owner, number), BOARD_EVERY, load, "Доска GitHub не отвечает: проверьте вход в gh")


def snapshot(cache, configured):
    if not configured:
        return {"items": [], "error": None, "loaded": False, "configured": False}
    return {"items": cache["items"], "error": cache["error"], "loaded": cache["at"] > 0, "configured": True}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        # Чужой сайт не должен прочитать состояние через подменённый DNS
        if self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return self.reply(403, "text/plain", b"")
        path = self.path.split("?")[0]
        if path == "/":
            with open(os.path.join(HERE, "index.html"), "rb") as page:
                return self.reply(200, "text/html; charset=utf-8", page.read())
        if path == "/state":
            config = load_config()
            refresh_board(config)
            refresh_prs(config)
            state = build_state(read_events(), time.time())
            state["title"] = config["title"]
            state["assign"] = ASSIGN
            state["board"] = snapshot(board, config["owner"] and config["number"])
            state["prs"] = snapshot(prs, config["repo"])
            return self.reply(200, "application/json", json.dumps(state, ensure_ascii=False).encode())
        if path == "/health":
            return self.reply(200, "application/json", json.dumps({"office": True, "pid": os.getpid()}).encode())
        if path == "/lite":
            with open(os.path.join(HERE, "lite.html"), "rb") as page:
                return self.reply(200, "text/html; charset=utf-8", page.read())
        if path.startswith("/vendor/") and path.endswith(".js"):
            name = os.path.basename(path)
            full = os.path.join(HERE, "vendor", name)
            if os.path.isfile(full):
                with open(full, "rb") as source:
                    return self.reply(200, "text/javascript", source.read())
        self.reply(404, "text/plain", b"")

    def do_POST(self):
        if self.headers.get("Host") not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
            return self.reply(403, "text/plain", b"")
        if not ASSIGN or self.path.split("?")[0] != "/note":
            return self.reply(404, "text/plain", b"")
        # Задания принимаем только с самой страницы офиса, а не с чужого сайта в соседней вкладке
        if (self.headers.get("Origin") not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}")
                or self.headers.get_content_type() != "application/json"):
            return self.reply(403, "text/plain", b"")
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 10_000:
                return self.reply(413, "text/plain", b"")
            data = json.loads(self.rfile.read(length) or b"{}")
            issue = int(data.get("issue") or 0) or None
        except Exception:
            return self.reply(400, "text/plain", b"bad json")
        role = str(data.get("role") or "developer")[:20]
        text = str(data.get("text") or "")[:200]
        record = {"ts": time.time(), "event": "PreToolUse", "session": "web", "agent": "", "role": "",
                  "issue": issue, "text": f"Задание ({role}): {text or 'без описания'}"[:120]}
        append_jsonl(EVENTS, record)
        append_jsonl(QUEUE, {"ts": time.time(), "role": role, "issue": issue, "text": text})
        return self.reply(200, "application/json", json.dumps({"ok": True}).encode())

    def reply(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # в Windows иначе два сервера сядут на один порт

    def server_bind(self):
        # Без HTTPServer.server_bind: он ищет имя компьютера в DNS и может зависнуть на полминуты
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


if __name__ == "__main__":
    Server(("127.0.0.1", PORT), Handler).serve_forever()
