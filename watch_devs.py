"""Мост на время текущей сессии: следит за worktree разработчиков и пишет их действия в events.jsonl офиса.

Хук из .zcode/config.json подхватится в будущих сессиях ZCode; сейчас разработчики уже
запущены, поэтому их шаги видно по git: правит файлы, коммитит, пушит, гоняет тесты.
"""
import json
import os
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "events.jsonl")
DEVS = [
    {"agent": "dev47", "issue": 47, "role": "developer", "path": "/Users/k.kh/Projects/sales-rep-office/w47"},
    {"agent": "dev48", "issue": 48, "role": "developer", "path": "/Users/k.kh/Projects/sales-rep-office/w48"},
]


def git(path, *args):
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True).stdout.strip()


def tests_running(path):
    out = subprocess.run(["pgrep", "-fl", "manage.py test"], capture_output=True, text=True).stdout
    return os.path.basename(path) in out


def emit(agent, issue, role, text):
    rec = {"ts": time.time(), "event": "SubagentStart", "session": agent, "agent": agent,
           "role": role, "issue": issue, "text": text[:120]}
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


state = {d["agent"]: {"files": None, "commit": None, "pushed": None, "tests": None} for d in DEVS}
while True:
    for d in DEVS:
        st = state[d["agent"]]
        files = git(d["path"], "status", "--porcelain")
        commit = git(d["path"], "log", "--oneline", "origin/develop..HEAD", "-1")
        branch = git(d["path"], "rev-parse", "--abbrev-ref", "HEAD")
        pushed = (git(d["path"], "rev-parse", "origin/" + branch) == git(d["path"], "rev-parse", "HEAD")) if branch.startswith("feature/") else False
        testing = tests_running(d["path"])
        if testing != st["tests"] and testing:
            emit(d["agent"], d["issue"], d["role"], "Гоняет сборку и тесты")
        elif commit != st["commit"] and commit:
            emit(d["agent"], d["issue"], d["role"], "Коммитит: " + commit.split("\n")[0])
        elif files != st["files"] and files:
            emit(d["agent"], d["issue"], d["role"], "Пишет " + os.path.basename(files.strip().split("\n")[-1].split()[-1]))
        elif pushed != st["pushed"] and pushed:
            emit(d["agent"], d["issue"], d["role"], "Открывает PR")
        st.update(files=files, commit=commit, pushed=pushed, tests=testing)
    time.sleep(25)
