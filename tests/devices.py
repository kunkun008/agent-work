"""Two clones of one private repository, driven only through the command line."""
import datetime
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BASE = Path(__file__).resolve().parent.parent


class DeviceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("TM_", "GIT_"))}
        self.env.update(TM_ACTOR="甲", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, HOME=str(self.top),
                        **{f"GIT_{who}_{key}": value for who in ("AUTHOR", "COMMITTER")
                           for key, value in (("NAME", "t"), ("EMAIL", "t@localhost"))})
        self.a, self.b = self.top / "a", self.top / "b"
        self.git(self.top, "init", "-q", "--bare", "-b", "main", "origin.git")
        self.git(self.top, "clone", "-q", "origin.git", "a")
        self.put(self.a, ".gitignore", "bots/\n.tm*\n__pycache__/\n")
        self.put(self.a, "AGENTS.md", "# 示例入口\n")
        self.git(self.a, "checkout", "-q", "-b", "main") if self.git(self.a, "branch", "--show-current").strip() != "main" else None
        self.git(self.a, "add", "-A")
        self.git(self.a, "commit", "-qm", "base")
        self.git(self.a, "push", "-q", "origin", "main")

    def git(self, where, *args):
        r = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=where, env=self.env, capture_output=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def put(self, where, path, text):
        (where / path).parent.mkdir(parents=True, exist_ok=True)
        (where / path).write_bytes(text.encode())

    def text(self, where, path):
        return (where / path).read_text(encoding="utf-8")

    def tool(self, where, script, *args, code=0, **env):
        r = subprocess.run([sys.executable, "-B", "-I", str(BASE / "tools" / script), *args], cwd=where,
                           env={**self.env, "TM_ROOT": str(where), **env}, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r.stdout + r.stderr

    def tm(self, where, *args, **kw):
        return self.tool(where, "tm.py", *args, **kw)

    def offline(self, where, *args, **kw):
        """Write a card while the remote cannot be reached, the way a laptop on a train would."""
        url = self.git(where, "remote", "get-url", "origin").strip()
        self.git(where, "remote", "set-url", "origin", str(self.top / "nowhere"))
        try:
            return self.tm(where, *args, **kw)
        finally:
            self.git(where, "remote", "set-url", "origin", url)

    def new(self, slug="dns", *args):
        tid = f"net-20261220-{slug}"
        self.tm(self.a, "new", "--id", tid, "--title", f"事项 {slug}", "--next", "旧步骤", *args)
        return tid

    def second(self):
        self.git(self.top, "clone", "-q", "origin.git", "b")
        return self.b

    def version(self, where, tid):
        return self.tm(where, "brief", tid).split("version: ")[1].split()[0]

    def path(self, tid, archive=False):
        return f"tasks/net/{'archive/' + self.year() if archive else 'active'}/{tid}.md"

    def year(self):
        return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y")

    def settle(self):
        """Both devices sync until neither has anything left, then must hold the same commit."""
        out = self.tm(self.b, "sync") + self.tm(self.a, "sync")
        self.assertEqual(self.git(self.a, "rev-parse", "HEAD"), self.git(self.b, "rev-parse", "HEAD"))
        for where in (self.a, self.b):
            self.tm(where, "check")
        return out
