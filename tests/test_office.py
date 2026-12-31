import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import hook  # noqa: E402
import office  # noqa: E402
import server  # noqa: E402


def tool(name="Read", agent="", kind="", **data):
    return {"hook_event_name": "PreToolUse", "session_id": "s", "agent_id": agent, "agent_type": kind,
            "tool_name": name, "tool_input": data}


def state(records, now):
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "events.jsonl")
        with open(path, "w", encoding="utf-8") as out:
            out.writelines(json.dumps(r) + "\n" for r in records if r)
            out.write('{"ts": 1, "eve')  # недописанная строка
        with mock.patch.object(server, "EVENTS", path):
            return server.build_state(server.read_events(), now)


def busy(result):
    return [(a["role"], a["slot"]) for a in result["staff"] if a["active"]]


class HookTest(unittest.TestCase):
    def test_issue_is_not_a_colour(self):
        self.assertIsNone(hook.issue_of({"file_path": "a.css", "new_string": "color:#23303a"}))
        self.assertIsNone(hook.issue_of({"command": "echo '#23303a'"}))
        self.assertEqual(hook.issue_of({"prompt": "Сделай #46"}), 46)
        self.assertEqual(hook.issue_of({"command": "git push origin feature/12-login"}), 12)

    def test_any_subagent_gets_a_role(self):
        roles = [hook.role_of(n) for n in ("general-purpose", "Explore", "qa", "security-reviewer", "")]
        self.assertEqual(roles, ["developer", "developer", "tester", "reviewer", ""])

    def test_contents_are_not_saved(self):
        event = tool("Bash", command="curl -H 'Authorization: SECRET'", description="Запрос")
        self.assertNotIn("SECRET", json.dumps(hook.make_record(event, "claude", 1)))

    def test_main_claude_session_with_agent_flag_is_manager(self):
        self.assertEqual(hook.make_record(tool(kind="developer"), "claude", 1)["agent"], "")


class StateTest(unittest.TestCase):
    def test_claude_agent_leaves_the_desk(self):
        start = hook.make_record(tool(agent="a", kind="tester"), "claude", 10)
        stop = hook.make_record({"hook_event_name": "SubagentStop", "session_id": "s", "agent_id": "a",
                                 "agent_type": "tester"}, "claude", 11)
        self.assertEqual(busy(state([start], 12)), [("tester", 0)])
        self.assertEqual(busy(state([start, stop], 12)), [])

    def test_zcode_agent_leaves_after_return_or_stop(self):
        start = hook.make_record(tool(kind="developer"), "zcode", 10)
        back = hook.make_record({"hook_event_name": "PostToolUse", "session_id": "s", "tool_name": "Agent",
                                 "tool_input": {"subagent_type": "developer"}}, "zcode", 11)
        stop = hook.make_record({"hook_event_name": "Stop", "session_id": "s"}, "zcode", 11)
        self.assertEqual(busy(state([start], 12)), [("developer", 0)])
        self.assertEqual(busy(state([start, back], 12)), [])
        self.assertEqual(busy(state([start, stop], 12)), [])

    def test_claude_background_agent_survives_stop(self):
        start = hook.make_record(tool(agent="a", kind="developer"), "claude", 10)
        stop = hook.make_record({"hook_event_name": "Stop", "session_id": "s"}, "claude", 11)
        self.assertEqual(busy(state([start, stop], 12)), [("developer", 0)])

    def test_more_agents_than_desks(self):
        records = [hook.make_record(tool(agent=str(n), kind="Explore"), "claude", 10) for n in range(3)]
        self.assertEqual(state(records, 12)["extra"], 1)

    def test_columns(self):
        names = ["Todo", "In Progress", "In review", "Ready for test", None, "Done"]
        self.assertEqual([server.column_of(n) for n in names], ["ready", "doing", "review", "review", "ready", "hidden"])


class ConnectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = temp.name
        quiet = mock.patch("builtins.print")
        quiet.start()
        self.addCleanup(quiet.stop)

    def round_trip(self, parts, original, zcode):
        path = os.path.join(self.project, *parts)
        office.write_json(path, original)
        office.connect(self.project, zcode)
        first = office.read_json(path)
        office.connect(self.project, zcode)
        self.assertEqual(office.read_json(path), first)
        self.assertNotEqual(first, original)
        office.disconnect(self.project)
        return office.read_json(path)

    def test_claude_keeps_foreign_settings(self):
        original = {"permissions": {"allow": ["Bash(ls)"]},
                    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say done"}]}]}}
        self.assertEqual(self.round_trip((".claude", "settings.local.json"), original, False), original)

    def test_zcode_keeps_foreign_settings(self):
        original = {"mcp": {"a": 1}, "hooks": {"enabled": True, "events": {
            "PreToolUse": [{"matcher": "Write", "hooks": [{"type": "process", "command": "node", "args": ["x.js"]}]}]}}}
        self.assertEqual(self.round_trip((".zcode", "config.json"), original, True), original)

    def test_broken_settings_are_not_touched(self):
        path = os.path.join(self.project, ".claude", "settings.local.json")
        os.makedirs(os.path.dirname(path))
        with open(path, "w") as out:
            out.write("{broken")
        with self.assertRaises(SystemExit):
            office.connect(self.project, False)
        with open(path) as source:
            self.assertEqual(source.read(), "{broken")

    def test_installed_command_records_an_event(self):
        office.connect(self.project, False)
        config = office.read_json(os.path.join(self.project, ".claude", "settings.local.json"))
        handler = config["hooks"]["PreToolUse"][0]["hooks"][0]
        line = [handler["command"], *handler["args"]] if "args" in handler else ["sh", "-c", handler["command"]]
        events = os.path.join(self.project, "лента.jsonl")
        payload = json.dumps(tool("Read", file_path="/tmp/привет.py"), ensure_ascii=False).encode("utf-8")
        subprocess.run(line, input=payload, env={**os.environ, "OFFICE_EVENTS": events}, check=True, cwd=self.project)
        with open(events, encoding="utf-8") as source:
            self.assertEqual(json.loads(source.read())["text"], "Читает привет.py")

    def test_path_with_spaces_is_recognised(self):
        with mock.patch.object(office, "HOOK", "/tmp/my office/hook.py"):
            self.assertTrue(office.is_ours({"command": "python3 " + shlex.quote("/tmp/my office/hook.py")}))


class LiveTest(unittest.TestCase):
    """Запуск и остановка настоящего сервера через office.py."""

    def launch(self, **extra):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        env = {k: v for k, v in os.environ.items() if not k.startswith("OFFICE_")}
        self.env = {**env, "OFFICE_PORT": str(self.port), "OFFICE_NO_OPEN": "1",
                    "OFFICE_EVENTS": os.path.join(temp.name, "events.jsonl"),
                    "OFFICE_CONFIG": os.path.join(temp.name, "config.json"), **extra}
        self.addCleanup(self.office, "stop")
        self.office("start")

    def office(self, *args):
        subprocess.run([sys.executable, os.path.join(ROOT, "office.py"), *args], env=self.env, check=True,
                       stdout=subprocess.DEVNULL, timeout=30)

    def ask(self, path, body=None, **headers):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", body,
                                         {k.replace("_", "-"): v for k, v in headers.items()})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=5) as reply:
                return reply.status, reply.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, b""

    def test_fresh_office(self):
        self.launch()
        for path in ("/", "/lite", "/vendor/three.module.js"):
            self.assertEqual(self.ask(path)[0], 200)
        data = json.loads(self.ask("/state")[1])
        self.assertFalse(data["connected"])
        self.assertFalse(data["board"]["configured"])
        self.assertIsNone(data["board"]["error"])
        self.assertEqual(self.ask("/state", Host="evil.example")[0], 403)
        self.assertEqual(self.ask("/note", b"{}", Content_Type="application/json")[0], 404)
        self.office("stop")
        for _ in range(20):
            try:
                self.ask("/health")
            except OSError:
                return
            time.sleep(0.1)
        self.fail("сервер не остановился")

    def test_busy_port_is_reported(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            env = {**os.environ, "OFFICE_PORT": str(other.getsockname()[1]), "OFFICE_NO_OPEN": "1"}
            result = subprocess.run([sys.executable, os.path.join(ROOT, "office.py")], env=env, capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        self.assertIn("занят", result.stderr.decode("utf-8"))

    def test_note_only_from_own_page(self):
        self.launch(OFFICE_ASSIGN="1")
        own, kind = f"http://127.0.0.1:{self.port}", "application/json"
        self.assertEqual(self.ask("/note", b"{}", Origin="https://evil.example", Content_Type=kind)[0], 403)
        self.assertEqual(self.ask("/note", b"{}", Content_Type=kind)[0], 403)
        self.assertEqual(self.ask("/note", b"{}", Origin=own, Content_Type="text/plain")[0], 403)
        self.assertEqual(self.ask("/note", b'{"issue":"abc"}', Origin=own, Content_Type=kind)[0], 400)


if __name__ == "__main__":
    unittest.main()
