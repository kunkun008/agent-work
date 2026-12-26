"""Several assistants write at once while the network is slow. Only the upload may wait, never the cards."""
import contextlib
from pathlib import Path
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from devices import BASE, DeviceTest  # noqa: E402

# Git runs this before each upload: count it, then hang until the test lets it go (or gives up after 20 seconds).
HANG = b"""#!/bin/sh
cat >/dev/null
echo x >> ../uploads
n=0
while [ ! -e ../go ] && [ $n -lt 400 ]; do sleep 0.05; n=$((n+1)); done
"""


class SlowNetwork(DeviceTest):
    def setUp(self):
        super().setUp()
        self.cards = [self.new(slug) for slug in ("one", "two", "three", "four")]
        hook = self.a / ".git/hooks/pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_bytes(HANG)
        hook.chmod(0o755)

    def start(self, tid, words):
        run = subprocess.Popen([sys.executable, "-B", "-I", str(BASE / "tools/tm.py"), "write", tid, "log", words],
                               cwd=self.a, env={**self.env, "TM_ROOT": str(self.a)}, encoding="utf-8",
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(run.wait)
        self.addCleanup(run.stdout.close)
        return run

    def until(self, ready):
        end = time.monotonic() + 15
        while not ready():
            self.assertLess(time.monotonic(), end, "等不到预期的状态")
            time.sleep(0.02)

    def uploads(self):
        with contextlib.suppress(FileNotFoundError):
            return len((self.top / "uploads").read_text().split())
        return 0

    def hanging(self):
        """A writer whose upload is stuck. Its card is already saved, and it says so before the upload ends."""
        run = self.start(self.cards[0], "第一个写的")
        self.assertIn("已写入", run.stdout.readline())
        self.until(lambda: self.uploads() == 1)
        self.assertIsNone(run.poll())
        return run

    def release(self, *runs):
        (self.top / "go").touch()
        for run in runs:
            out = run.stdout.read()
            self.assertEqual(run.wait(), 0, out)
            self.assertNotIn("还没同步", out)

    def remote(self, tid):
        return self.git(self.a, "show", "origin/main:" + self.path(tid))

    def test_a_stuck_upload_keeps_nobody_from_reading_and_writing(self):
        first, tid = self.hanging(), self.cards[1]
        out = self.tm(self.a, "write", tid, "log", "第二个写的", TM_LOCK_TIMEOUT="0.2")
        self.assertIn("已写入", out)
        self.assertIn("还没同步", out)
        self.assertIn("第二个写的", self.git(self.a, "show", "HEAD:" + self.path(tid)))
        self.assertIn("第二个写的", self.tm(self.a, "brief", tid, "--log", "1"))
        self.assertIn("别处正在推送", self.tm(self.a, "sync", code=4, TM_LOCK_TIMEOUT="0.2"))
        self.release(first)
        self.assertNotIn("第二个写的", self.remote(tid))
        self.tm(self.a, "sync")
        self.assertIn("第二个写的", self.remote(tid))

    def test_everyone_who_waited_shares_the_next_upload(self):
        first = self.hanging()
        rest = [self.start(tid, "排队时写的") for tid in self.cards[1:]]
        self.until(lambda: self.git(self.a, "log", "--format=%s").count("日志") == 4)
        self.release(first, *rest)
        self.assertEqual(self.uploads(), 2)
        for tid in self.cards[1:]:
            self.assertIn("排队时写的", self.remote(tid))


if __name__ == "__main__":
    unittest.main()
