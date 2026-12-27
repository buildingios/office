"""Офис агентов: http://127.0.0.1:4747 (порт меняется через OFFICE_PORT). Доступен только с этого компьютера."""
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
EVENTS = os.path.join(HERE, "events.jsonl")
PORT = int(os.environ.get("OFFICE_PORT", "4747"))
# доска любого проекта GitHub: OFFICE_BOARD_OWNER / OFFICE_BOARD_REPO / OFFICE_BOARD_NUMBER
BOARD_OWNER = os.environ.get("OFFICE_BOARD_OWNER", "buildingios")
BOARD_REPO = os.environ.get("OFFICE_BOARD_REPO", "sales-rep-app")
BOARD_NUMBER = int(os.environ.get("OFFICE_BOARD_NUMBER", "2"))
ROLES = ("developer", "tester", "reviewer")
SLOTS = 2
STALE = 20 * 60  # сборка может молчать до 10 минут, дольше 20 значит сессию закрыли
BOARD_EVERY = 60

board = {"items": [], "error": None, "at": 0}
board_lock = threading.Lock()
prs = {"items": [], "error": None, "at": 0}
prs_lock = threading.Lock()
QUEUE = os.path.join(HERE, "queue.jsonl")
PRS_EVERY = 90


def append_jsonl(path, record):
    with open(path, "a", encoding="utf-8") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")


def refresh_prs():
    """Открытые pull request'ы репозитория доски, обновляются в фоне."""
    if time.time() - prs["at"] < PRS_EVERY or not prs_lock.acquire(blocking=False):
        return

    def load():
        try:
            out = subprocess.run(
                ["gh", "pr", "list", "-R", f"{BOARD_OWNER}/{BOARD_REPO}",
                 "--json", "number,title,author,updatedAt", "--limit", "10"],
                capture_output=True, text=True, timeout=30, check=True,
            ).stdout
            prs["items"] = [
                {"number": r["number"], "title": r["title"], "author": r["author"]["login"],
                 "updated": r["updatedAt"][:16].replace("T", " ")}
                for r in json.loads(out)
            ]
            prs["error"] = None
        except Exception:
            prs["error"] = "Список PR не отвечает"
        finally:
            prs["at"] = time.time()
            prs_lock.release()

    threading.Thread(target=load, daemon=True).start()


def read_events():
    try:
        with open(EVENTS, encoding="utf-8") as source:
            lines = source.readlines()[-4000:]
    except FileNotFoundError:
        return []
    events = []
    for line in lines:
        try:
            events.append(json.loads(line))
        except ValueError:
            pass  # строка ещё дописывается
    return events


def build_state(events, now):
    agents, feed = {}, []
    manager = {"active": False, "text": "Ждёт команду /work", "ts": None, "issue": None}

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
            manager.update(active=False, text="Ждёт команду /work", ts=ts, issue=None)
        elif not e["agent"]:
            if kind == "PreToolUse":
                manager.update(active=True, text=e["text"], ts=ts, issue=e["issue"])
                say("manager", e["issue"], e["text"], ts)
            elif kind == "UserPromptSubmit":
                manager.update(active=True, text="Разбирает задание", ts=ts, issue=None)
            elif kind == "Stop":
                manager.update(active=False, text="Ждёт команду /work", ts=ts, issue=None)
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
        manager.update(active=False, text="Ждёт команду /work")
    if not manager["active"] and working:
        manager["text"] = "Ждёт, пока агенты закончат"

    staff = []
    for role in ROLES:
        for slot in range(SLOTS):
            found = next((a for a in working if a["role"] == role and a["slot"] == slot), None)
            keys = ("issue", "text", "ts", "since")
            staff.append({"role": role, "slot": slot, "active": bool(found), **{k: found[k] if found else None for k in keys}})
    return {"now": now, "manager": manager, "staff": staff, "feed": feed[-60:][::-1]}


QUERY = '''
query($owner: String!, $number: Int!, $endCursor: String) {
  user(login: $owner) { projectV2(number: $number) {
    items(first: 100, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes {
        status: fieldValueByName(name: "Status") { ... on ProjectV2ItemFieldSingleSelectValue { name } }
        content { ... on Issue { number title state } }
      }
    }
  } }
}'''


def refresh_board():
    """Обновляет доску sales-rep-app (проект 2) в фоне, пока страница открыта."""
    if time.time() - board["at"] < BOARD_EVERY or not board_lock.acquire(blocking=False):
        return

    def load():
        try:
            out = subprocess.run(
                ["gh", "api", "graphql", "--paginate", "--slurp", "-F", f"owner={BOARD_OWNER}",
                 "-F", f"number={BOARD_NUMBER}", "-f", f"query={QUERY}"],
                capture_output=True, text=True, timeout=30, check=True,
            ).stdout
            items = []
            for page in json.loads(out):
                for node in page["data"]["user"]["projectV2"]["items"]["nodes"]:
                    content = node.get("content") or {}
                    if content.get("state") == "OPEN":
                        items.append({
                            "number": content["number"], "title": content["title"],
                            "status": (node.get("status") or {}).get("name") or "Без колонки",
                        })
            board["items"] = items
            board["error"] = None
        except Exception:
            board["error"] = "Доска GitHub не отвечает"
        finally:
            board["at"] = time.time()
            board_lock.release()

    threading.Thread(target=load, daemon=True).start()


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
            refresh_board()
            refresh_prs()
            state = build_state(read_events(), time.time())
            state["board"] = {"items": board["items"], "error": board["error"], "loaded": board["at"] > 0}
            state["prs"] = {"items": prs["items"], "error": prs["error"], "loaded": prs["at"] > 0}
            return self.reply(200, "application/json", json.dumps(state, ensure_ascii=False).encode())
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
        if self.path.split("?")[0] != "/note":
            return self.reply(404, "text/plain", b"")
        try:
            length = int(self.headers.get("Content-Length") or 0)
            data = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self.reply(400, "text/plain", b"bad json")
        role = str(data.get("role") or "developer")[:20]
        issue = int(data.get("issue") or 0) or None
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


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
