"""Finished files on a card: where they are, and which of them travel with the library."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from devices import DeviceTest  # noqa: E402

SECRET = "password" + "=Zx9kLm2Qw8Rt5Yp\n"


class Outputs(DeviceTest):
    def setUp(self):
        super().setUp()
        self.env["TM_DEVICE"] = "书房电脑"
        self.tid = self.new()

    def remote(self, path):
        return self.git(self.a, "show", "origin/main:" + path)

    def files(self):
        return self.git(self.a, "ls-tree", "-r", "--name-only", "origin/main").splitlines()

    def test_a_text_output_travels_with_the_card(self):
        self.put(self.a, "bots/甲/审计报告.md", "第一版\n")
        self.assertIn("随库同步", self.tm(self.a, "out", self.tid, "bots/甲/审计报告.md", "--note", "审计报告"))
        self.second()
        self.assertEqual(self.text(self.b, "bots/甲/审计报告.md"), "第一版\n")
        brief = self.tm(self.b, "brief", self.tid)
        self.assertIn("成品：\n  - bots/甲/审计报告.md｜审计报告｜随库同步\n", brief)
        body = self.text(self.b, self.path(self.tid))
        self.assertLess(body.index("## 摘要"), body.index("## 成品"))
        self.assertLess(body.index("## 成品"), body.index("## 用户决定"))
        for words, args in (("写卡时\n", ("write", self.tid, "log", "改了报告")), ("同步时\n", ("sync",))):
            self.put(self.a, "bots/甲/审计报告.md", words)
            self.assertNotIn("没有同步", self.tm(self.a, *args))
            self.assertEqual(self.remote("bots/甲/审计报告.md"), words)
        self.tm(self.b, "sync")
        self.put(self.b, "bots/甲/审计报告.md", "乙设备改的\n")
        self.settle()
        self.assertEqual(self.text(self.a, "bots/甲/审计报告.md"), "乙设备改的\n")

    def test_the_same_path_keeps_one_line(self):
        self.put(self.a, "docs/a.md", "正文\n")
        self.tm(self.a, "out", self.tid, "docs/a.md", "--note", "旧说明")
        self.tm(self.a, "out", self.tid, str(self.a / "docs/a.md"), "--note", "新说明")
        self.tm(self.a, "out", self.tid, "docs/a.md")
        listed = self.tm(self.a, "out", self.tid)
        self.assertEqual(listed.count("docs/a.md"), 1)
        self.assertIn("新说明", listed)
        self.assertIn("命中[成品]", self.tm(self.a, "find", "新说明"))
        self.assertNotIn("历史资料", self.tm(self.a, "brief", self.tid, "--full"))

    def test_what_does_not_fit_git_only_leaves_its_place(self):
        outside = self.top / "成片.mp4"
        outside.write_bytes(b"\xff\x00")
        (self.a / "bots/x").mkdir(parents=True)
        (self.a / "bots/x/封面.png").write_bytes(b"\x89PNG\xff")
        self.put(self.a, "bots/x/大文件.csv", "一" * 200_000)
        self.put(self.a, "bots/x/secret.md", SECRET)
        self.put(self.a, "bots/x/private.md", "公开\n<private>不公开</private>\n")
        self.put(self.a, "private/diary.md", "本人不想同步的文件夹\n")
        self.put(self.a, ".gitignore", self.text(self.a, ".gitignore") + "private/\n")
        for path in (str(outside), "bots/x", "bots/x/封面.png", "bots/x/大文件.csv", "bots/x/secret.md", "bots/x/private.md", "private/diary.md"):
            with self.subTest(path=path):
                self.assertIn("仅在 书房电脑", self.tm(self.a, "out", self.tid, path))
        self.assertIn("在其他电脑", self.tm(self.a, "out", self.tid, r"L:\视频\成片.mp4"))
        self.assertIn("链接", self.tm(self.a, "out", self.tid, "https://example.com/post/1", "--note", "发布页"))
        self.assertFalse([name for name in self.files() if name.startswith(("bots/", "private/"))])
        self.second()
        brief = self.tm(self.b, "brief", self.tid, TM_DEVICE="笔记本")
        self.assertIn("bots/x/封面.png｜-｜仅在 书房电脑\n", brief)
        outside.unlink()
        self.assertIn("成片.mp4｜-｜仅在 书房电脑（本机没有这份文件）", self.tm(self.a, "brief", self.tid))
        self.assertIn("登记的成品在本机找不到", self.tm(self.a, "check"))

    def test_private_outputs_stay_here_even_when_registered_again(self):
        self.put(self.a, "bots/x/合同.md", "只给本人看\n")
        self.tm(self.a, "out", self.tid, "bots/x/合同.md", "--private")
        out = self.tm(self.a, "out", self.tid, "bots/x/合同.md", "--note", "合同")
        self.assertIn("私密，仅在 书房电脑", out)
        self.tm(self.a, "write", self.tid, "log", "再写一条")
        self.tm(self.a, "sync")
        self.assertNotIn("bots/x/合同.md", self.files())
        self.put(self.a, "bots/x/报告.md", "已经同步过\n")
        self.tm(self.a, "out", self.tid, "bots/x/报告.md")
        self.assertIn("以前的版本还在", self.tm(self.a, "out", self.tid, "bots/x/报告.md", "--private"))
        self.put(self.a, "bots/x/报告.md", "后来的内容\n")
        self.tm(self.a, "sync")
        self.assertEqual(self.remote("bots/x/报告.md"), "已经同步过\n")

    def test_a_synced_output_that_gains_a_secret_is_held_back(self):
        self.put(self.a, "bots/x/报告.md", "干净\n")
        self.tm(self.a, "out", self.tid, "bots/x/报告.md")
        self.put(self.a, "bots/x/报告.md", SECRET)
        for args in (("write", self.tid, "log", "再写一条"), ("sync",)):
            self.assertIn("bots/x/报告.md", self.tm(self.a, *args))
            self.assertEqual(self.remote("bots/x/报告.md"), "干净\n")
        self.assertIn("bots/x/报告.md", self.tm(self.a, "check", code=1))

    def test_refusals_write_nothing(self):
        self.put(self.a, "bots/x/报告.md", "正文\n")
        before = self.text(self.a, self.path(self.tid))
        for args in (("bots/x/没有.md",), (self.path(self.tid),), (".git/config",), ("bots/x/报告.md", "--note", SECRET.strip()),
                     ("https://example.com/sub/" + "a1B2c3D4e5F6g7H8",), ("bots/x/报告.md", "--remove"), ("--note", "没写路径")):
            with self.subTest(args=args):
                self.tm(self.a, "out", self.tid, *args, code=2)
        self.assertEqual(self.text(self.a, self.path(self.tid)), before)

    def test_removing_the_line_keeps_the_file(self):
        self.put(self.a, "bots/x/报告.md", "正文\n")
        self.assertIn("已登记", self.tm(self.a, "out", self.tid, "bots/x/报告.md", "--as", "乙"))
        self.tm(self.a, "out", self.tid, "bots/x/报告.md", "--remove", "--as", "乙", code=2)
        (self.a / "bots/x/报告.md").rename(self.a / "bots/x/新名.md")
        self.tm(self.a, "out", self.tid, "bots/x/报告.md", "--remove")
        self.assertIn("还没有登记成品", self.tm(self.a, "out", self.tid))
        self.assertNotIn("## 成品", self.text(self.a, self.path(self.tid)))
        self.assertTrue((self.a / "bots/x/新名.md").exists())

    def test_a_card_document_is_not_registered_twice(self):
        self.tm(self.a, "doc", self.tid, "方案")
        self.assertIn("已经是这张卡的方案文档，不用再登记，会随卡同步", self.tm(self.a, "out", self.tid, f"docs/{self.tid}/plan.md"))
        self.assertIn("还没有登记成品", self.tm(self.a, "out", self.tid))

    def test_a_document_in_the_output_folder_travels_too(self):
        page = "bots/x/方案.md"
        self.put(self.a, page, "第一版\n")
        self.assertNotIn("看不到", self.tm(self.a, "doc", self.tid, "方案", "--file", page))
        self.assertEqual(self.remote(page), "第一版\n")
        self.put(self.a, page, "第二版\n")
        self.tm(self.a, "write", self.tid, "log", "改了方案")
        self.assertEqual(self.remote(page), "第二版\n")
        # Registered before this worked: the card names it, Git never got it.
        for command in (("doc", self.tid, "方案"), ("out", self.tid, page)):
            with self.subTest(command=command[0]):
                self.git(self.a, "rm", "-q", "--cached", page)
                self.git(self.a, "commit", "-qm", "as it used to be")
                self.tm(self.a, "sync")
                self.assertNotIn(page, self.files())
                self.assertIn(f"看不到 {page}（再运行一次 doc {self.tid} 方案", self.tm(self.a, "check"))
                self.tm(self.a, *command)
                self.assertEqual(self.remote(page), "第二版\n")
                self.assertNotIn(page, self.tm(self.a, "check"))

    def test_a_document_that_must_stay_here_is_not_pushed_or_nagged_about(self):
        self.put(self.a, ".gitignore", self.text(self.a, ".gitignore") + "private/\n")
        for kind, page, why in (("方案", "bots/x/方案.md", "含 <private> 内容"), ("记录", "private/日记.md", "被 .gitignore 排除")):
            with self.subTest(page=page):
                self.put(self.a, page, "公开\n<private>不公开</private>\n" if "bots" in page else "本人不想同步的文件夹\n")
                self.assertIn("其他设备看不到", self.tm(self.a, "doc", self.tid, kind, "--file", page))
                self.assertIn(f"但不会同步：{why}", self.tm(self.a, "out", self.tid, page))
                self.assertNotIn(page, self.files())
                self.assertNotIn("看不到", self.tm(self.a, "check"))

    def test_it_says_why_a_file_stays_here(self):
        (self.a / "bots/x").mkdir(parents=True)
        (self.a / "bots/x/封面.png").write_bytes(b"\x89PNG\xff")
        self.put(self.a, "bots/x/大文件.csv", "一" * 200_000)
        self.assertIn("：不是文字文件）", self.tm(self.a, "out", self.tid, "bots/x/封面.png"))
        self.assertIn("：超过 512 KB）", self.tm(self.a, "out", self.tid, "bots/x/大文件.csv"))

    def test_light_and_finished_cards(self):
        light = self.new("light", "--light")
        self.put(self.a, "bots/x/报告.md", "正文\n")
        self.tm(self.a, "out", light, "bots/x/报告.md", "--note", "报告")
        self.assertNotIn("## 用户决定", self.text(self.a, self.path(light)))
        self.tm(self.a, "close", light, "--done", "--summary", "完成", "--expect-version", self.version(self.a, light))
        self.assertIn("bots/x/报告.md｜报告｜随库同步", self.tm(self.a, "brief", light))
        self.put(self.a, "bots/x/补充.md", "结案后补登记\n")
        self.tm(self.a, "out", light, "bots/x/补充.md")
        self.assertIn("补充.md", self.git(self.a, "show", "origin/main:" + self.path(light, archive=True)))

    def test_two_devices_register_on_the_same_card(self):
        self.second()
        for where, name in ((self.a, "甲"), (self.b, "乙")):
            self.put(where, f"bots/{name}/成品.md", name + "\n")
            self.offline(where, "out", self.tid, f"bots/{name}/成品.md", "--note", name + "的成品")
        self.tm(self.a, "sync")
        self.settle()
        for where in (self.a, self.b):
            for name in ("甲", "乙"):
                self.assertEqual(self.text(where, f"bots/{name}/成品.md"), name + "\n")
                self.assertIn(name + "的成品", self.tm(where, "out", self.tid))

    def test_a_different_local_copy_is_set_aside_not_overwritten(self):
        self.second()
        self.put(self.b, "bots/x/报告.md", "乙设备自己的旧稿\n")
        self.put(self.a, "bots/x/报告.md", "甲设备的成品\n")
        self.tm(self.a, "out", self.tid, "bots/x/报告.md")
        out = self.tm(self.b, "sync")
        self.assertEqual(self.text(self.b, "bots/x/报告.md"), "甲设备的成品\n")
        spare = [p for p in (self.b / "bots/x").iterdir() if p.name != "报告.md"]
        self.assertEqual([p.read_text(encoding="utf-8") for p in spare], ["乙设备自己的旧稿\n"])
        self.assertIn(spare[0].name, out)

    def test_a_conflict_on_an_output_reaches_its_card(self):
        self.put(self.a, "bots/x/报告.md", "旧\n")
        self.tm(self.a, "out", self.tid, "bots/x/报告.md")
        self.second()
        for where, words in ((self.a, "甲改的\n"), (self.b, "乙改的\n")):
            self.put(where, "bots/x/报告.md", words)
            self.tm(where, "sync")
        self.assertIn("bots/x/报告.md", self.tm(self.b, "brief", self.tid).split("留言")[1])


if __name__ == "__main__":
    unittest.main()
