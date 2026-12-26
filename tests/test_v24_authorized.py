"""Another assistant carries out what the user asked for, on a card it does not own."""
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from devices import DeviceTest  # noqa: E402

WORDS = "本人原话：“这件事结案吧”，本轮对话"


class Authorized(DeviceTest):
    def setUp(self):
        super().setUp()
        self.tid = self.new()
        self.env["TM_ACTOR"] = "新助手"

    def test_closing_needs_the_users_words_and_keeps_the_owner(self):
        close = ("close", self.tid, "--expect-version", self.version(self.a, self.tid), "--done", "--summary", "已恢复")
        refused = self.tm(self.a, *close, code=2)
        self.assertIn("--authorized", refused)
        self.assertIn("甲", refused)
        self.tm(self.a, *close, "--authorized", " ", code=2)
        self.assertTrue((self.a / self.path(self.tid)).is_file())
        self.tm(self.a, *close, "--authorized", WORDS)
        card = self.text(self.a, self.path(self.tid, archive=True))
        self.assertIn("owner: 甲\n", card)
        self.assertIn("status: done\n", card)
        self.assertIn(f"新助手：授权代更 改状态或结案 · {WORDS}", card)
        self.assertIn("已恢复", card)

    def test_an_owner_needs_no_extra_words(self):
        self.tm(self.a, "close", self.tid, "--expect-version", self.version(self.a, self.tid), "--done", "--as", "甲",
                "--authorized", WORDS)
        self.assertNotIn("授权代更", self.text(self.a, self.path(self.tid, archive=True)))

    def test_a_stale_version_still_stops_an_authorized_change(self):
        old = self.version(self.a, self.tid)
        self.tm(self.a, "write", self.tid, "log", "又查了一次", "--as", "甲")
        self.tm(self.a, "close", self.tid, "--expect-version", old, "--done", "--authorized", WORDS, code=2)

    def test_documents_and_outputs(self):
        self.assertIn("--authorized", self.tm(self.a, "doc", self.tid, "方案", code=2))
        self.assertFalse((self.a / f"docs/{self.tid}/plan.md").exists())
        self.tm(self.a, "doc", self.tid, "方案", "--authorized", WORDS)
        self.assertTrue((self.a / f"docs/{self.tid}/plan.md").is_file())
        self.tm(self.a, "out", self.tid, "https://example.com/a")
        self.assertIn("--authorized", self.tm(self.a, "out", self.tid, "https://example.com/a", "--remove", code=2))
        self.tm(self.a, "out", self.tid, "https://example.com/a", "--remove", "--authorized", WORDS)
        card = self.text(self.a, self.path(self.tid))
        self.assertIn(f"授权代更 新增文档 · {WORDS}", card)
        self.assertIn(f"授权代更 取消成品登记 · {WORDS}", card)
        self.assertIn("owner: 甲\n", card)

    def test_an_unread_note_can_be_confirmed_first(self):
        self.tm(self.a, "note", self.tid, "建议再测一天")
        note = next((self.a / "tasks").rglob("inbox/*/*.md"), None) or next((self.a / "tasks").rglob("*新助手*.md"), None)
        note = note or next(p for p in (self.a / "tasks").rglob("*.md") if "建议再测一天" in p.read_text(encoding="utf-8"))
        close = lambda: ("close", self.tid, "--expect-version", self.version(self.a, self.tid), "--done", "--authorized", WORDS)
        self.assertIn("未消化留言", self.tm(self.a, *close(), code=2))
        self.assertIn("--authorized", self.tm(self.a, "note", self.tid, "--ack", note.name, code=2))
        self.tm(self.a, "note", self.tid, "--ack", note.name, "--authorized", WORDS)
        self.assertFalse(note.exists())
        self.assertIn(f"授权代更 确认留言 · {WORDS} · {note.name}", self.text(self.a, self.path(self.tid)))
        self.tm(self.a, *close())
        self.assertEqual(self.git(self.a, "status", "--porcelain").strip(), "")

    def test_a_password_in_the_reason_is_refused(self):
        secret = "password" + "=Zx9kLm2Qw8Rt5Yp"
        before = self.text(self.a, self.path(self.tid))
        self.tm(self.a, "close", self.tid, "--expect-version", self.version(self.a, self.tid), "--done",
                "--authorized", secret, code=2)
        self.assertEqual(self.text(self.a, self.path(self.tid)), before)


class GuessedCommand(DeviceTest):
    def test_log_works_the_way_assistants_first_try_it(self):
        tid = self.new()
        self.tm(self.a, "log", tid, "复查过一次", "--as", "甲")
        self.tm(self.a, "log", tid, "--as", "甲", "又查了一次")
        card = self.text(self.a, self.path(tid))
        self.assertIn("甲：复查过一次", card)
        self.assertIn("甲：又查了一次", card)
        self.assertIn("usage: tm.py write", self.tm(self.a, "log", "--help"))


class DocumentDates(DeviceTest):
    def test_a_fresh_clone_shows_when_a_document_was_written(self):
        tid = self.new()
        self.tm(self.a, "doc", tid, "方案")
        plan = f"docs/{tid}/plan.md"
        self.env.update(GIT_AUTHOR_DATE="2026-03-01T10:00:00+08:00", GIT_COMMITTER_DATE="2026-03-01T10:00:00+08:00")
        self.put(self.a, plan, "三月写的方案\n")
        self.tm(self.a, "write", tid, "log", "方案写好了")
        del self.env["GIT_AUTHOR_DATE"], self.env["GIT_COMMITTER_DATE"]
        self.second()
        self.assertIn(f"{plan}（更新 2026-03-01 10:00）", self.tm(self.b, "brief", tid))
        self.put(self.b, plan, "今天改过\n")
        self.assertNotIn("更新 2026-03-01", self.tm(self.b, "brief", tid))

    def test_an_earlier_edit_is_not_dated_by_a_later_commit(self):
        tid = self.new()
        self.tm(self.a, "doc", tid, "方案")
        plan = f"docs/{tid}/plan.md"
        self.put(self.a, plan, "上个月写的\n")
        os.utime(self.a / plan, (1_760_000_000, 1_760_000_000))
        self.tm(self.a, "write", tid, "log", "现在才提交")
        self.assertIn("更新 2025-10-09", self.tm(self.a, "brief", tid))


if __name__ == "__main__":
    unittest.main()
