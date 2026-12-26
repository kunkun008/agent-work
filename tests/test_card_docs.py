"""Card documents: one matter keeps one document per kind."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v22_setup_and_raw import WorkspaceTest  # noqa: E402


class CardDocs(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.tid = self.card("job")

    def card(self, slug, *args):
        out = self.run_cli("tm.py", "new", "--id", f"misc-20261224-{slug}", "--title", "筛选岗位 " + slug, "--next", "试用", *args)
        self.assertIn("已开", out.stdout)
        return f"misc-20261224-{slug}"

    def doc(self, *args, **kw):
        r = self.run_cli("tm.py", "doc", *args, **kw)
        return r.stdout + r.stderr

    def read_card(self, tid=None):
        return (self.root / f"tasks/misc/active/{tid or self.tid}.md").read_text(encoding="utf-8")

    def test_second_request_returns_the_same_file_and_keeps_its_text(self):
        self.assertIn("已新建调研文档", self.doc(self.tid, "调研"))
        path = self.root / f"docs/{self.tid}/research.md"
        path.write_text("# 自由写法\n\n方案乙最合适\n", encoding="utf-8")
        before = self.snapshot()
        for alias in ("调研", "research"):
            self.assertIn(f"已有调研文档，直接更新这一份：docs/{self.tid}/research.md", self.doc(self.tid, alias))
        self.assertEqual(self.snapshot(), before)
        self.assertIn("已新建方案文档", self.doc(self.tid, "方案"))
        self.assertEqual(len(list((self.root / "docs").rglob("*.md"))), 2)

    def test_parallel_requests_create_one_document(self):
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.doc(self.tid, "排障"), range(4)))
        self.assertEqual(sum("已新建" in r for r in results), 1)
        self.assertEqual(sum("已有排障文档" in r for r in results), 3)

    def test_register_existing_file_untouched_and_refuse_a_second(self):
        old = self.write("bots/a/report.md", "旧报告\n")
        self.assertIn("已登记调研文档：bots/a/report.md", self.doc(self.tid, "调研", "--file", "bots/a/report.md"))
        self.assertEqual(old.read_text(encoding="utf-8"), "旧报告\n")
        self.write("bots/a/report-v2.md", "又一份\n")
        self.assertIn("不要另开一份", self.doc(self.tid, "调研", "--file", "bots/a/report-v2.md", code=2))
        other = self.card("other")
        self.assertIn(f"已登记在 {self.tid} 下", self.doc(other, "调研", "--file", "bots/a/report.md", code=2))

    def test_brief_and_find_reach_the_document(self):
        self.doc(self.tid, "调研")
        (self.root / f"docs/{self.tid}/research.md").write_text("只写在文档里的词：青瓷鲸\n", encoding="utf-8")
        self.assertIn(f"调研：docs/{self.tid}/research.md", self.run_cli("tm.py", "brief", self.tid).stdout)
        found = self.run_cli("tm.py", "find", "青瓷鲸").stdout
        self.assertIn(self.tid, found)
        self.assertIn("命中[文档·调研]", found)

    def test_link_survives_card_writes_and_archiving(self):
        self.doc(self.tid, "记录")
        self.run_cli("tm.py", "write", self.tid, "log", "有进展")
        version = self.run_cli("tm.py", "brief", self.tid).stdout.splitlines()[0].split()[1]
        self.run_cli("tm.py", "close", self.tid, "--expect-version", version, "--done", "--summary", "完成，已核对")
        self.assertIn("记录：docs/", self.doc(self.tid))
        self.assertIn("已有记录文档", self.doc(self.tid, "记录"))
        self.assertIn("已归档", self.doc(self.tid, "方案", code=2))

    def test_missing_file_is_reported_and_can_be_pointed_again(self):
        self.doc(self.tid, "调研")
        old = self.root / f"docs/{self.tid}/research.md"
        new = self.root / "docs/moved.md"
        old.rename(new)
        self.assertIn("本机找不到", self.doc(self.tid, "调研", code=2))
        self.assertIn("本机找不到", self.doc(self.tid))
        self.assertIn("登记的文档在本机找不到", self.run_cli("tm.py", "check").stdout)
        self.assertIn("已登记", self.doc(self.tid, "调研", "--file", "docs/moved.md"))

    def test_rejections_write_nothing(self):
        outside = self.root.parent / "outside.md"
        secret = "password" + "=" + "Zx9kLm2Qw8Rt5Yp"
        self.write("bots/s.md", secret + "\n")
        self.write("bots/x.txt", "x\n")
        before = self.snapshot()
        for args in (("周报",), ("调研", "--file", str(outside)), ("调研", "--file", "../outside.md"),
                     ("调研", "--file", f"tasks/misc/active/{self.tid}.md"), ("调研", "--file", "bots/x.txt"),
                     ("调研", "--file", "bots"), ("调研", "--file", "bots/s.md"), ("调研", "--file", "docs/a;b.md"),
                     ("调研", "--as", "别的助手")):
            with self.subTest(args=args):
                self.doc(self.tid, *args, code=2)
        self.assertEqual(self.snapshot(), before)

    def test_anything_else_goes_to_notes(self):
        first = self.doc(self.tid, "其他")
        self.assertIn("记录文档", first)
        for word in ("记录", "other", "notes"):
            self.assertIn("直接更新这一份", self.doc(self.tid, word))
        self.assertIn("拿不准就放记录", self.run_cli("tm.py", "doc", self.tid, "周报", code=2).stderr)

    def test_related_card_is_hinted(self):
        self.doc(self.tid, "调研")
        child = self.card("child", "--related", self.tid)
        self.assertIn(f"关联卡 {self.tid} 已有调研文档", self.doc(child, "调研"))

    def test_git_commits_documents_and_respects_ignored_ones(self):
        env = dict(self.env)
        env.pop("TM_NO_GIT")
        env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@localhost", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@localhost")
        git = lambda *a: subprocess.run(["git", "-C", str(self.root), *a], env=env, capture_output=True, text=True, check=True).stdout
        self.write(".gitignore", "bots/\nprivate/\n.tm*\n__pycache__/\n")
        git("init", "-q"); git("add", "-A"); git("commit", "-qm", "base")
        self.doc(self.tid, "调研", env=env)
        self.assertIn("其他设备看不到", self.doc(self.tid, "记录", "--file", "private/n.md", env=env))
        path = self.root / f"docs/{self.tid}/research.md"
        path.write_text("随卡提交\n", encoding="utf-8")
        self.run_cli("tm.py", "write", self.tid, "log", "有结论", env=env)
        self.assertEqual(git("show", f"HEAD:docs/{self.tid}/research.md"), "随卡提交\n")
        path.write_text("更新后的结论\n", encoding="utf-8")
        self.run_cli("tm.py", "sync", env=env)
        self.assertEqual(git("status", "--porcelain"), "")
        self.assertEqual(git("show", f"HEAD:docs/{self.tid}/research.md"), "更新后的结论\n")
        self.assertNotIn("private/", git("ls-files"))
        path.write_text("password" + "=" + "Zx9kLm2Qw8Rt5Yp\n", encoding="utf-8")
        self.assertIn("未提交", self.run_cli("tm.py", "write", self.tid, "log", "再记一条", env=env).stdout)
        self.assertIn("再记一条", git("show", f"HEAD:tasks/misc/active/{self.tid}.md"))
        self.assertIn("未提交", self.run_cli("tm.py", "sync", env=env).stdout)
        self.assertNotIn("password", git("show", f"HEAD:docs/{self.tid}/research.md"))


if __name__ == "__main__":
    unittest.main()
