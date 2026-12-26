"""Search, brief and the opening stay short in a large library, and say what they leave out."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v24_lookup import Library, page  # noqa: E402
from test_v22_setup_and_raw import WorkspaceTest  # noqa: E402


class ManyCards(Library):
    def card(self, name, title, *, day="2026-12-01", status="active", step="看一眼", body="内容", decision="", limit=""):
        tid = f"demo-20261201-{name}"
        self.write(f"tasks/demo/active/{tid}.md",
                   f"---\nid: {tid}\ntitle: {title}\ndomain: demo\nstatus: {status}\nowner: 示例执行员\n"
                   f"updated: {day} 10:00 示例执行员\nnext: {step}\nkb: none\nsettle: none\n---\n\n## 摘要\n{body}\n\n"
                   f"## 用户决定\n{decision}\n\n## 注意事项\n{limit}\n\n## 日志\n")
        return tid

    def test_cards_about_the_word_come_before_cards_that_mention_it(self):
        passing = self.card("a", "周末计划", day="2026-12-09", body="顺便看看灯塔")
        decided = self.card("b", "旅行", decision="- [1] 2026-12-01 甲：【原话 · 对话】去灯塔")
        old = self.card("c", "灯塔展", day="2026-12-02")
        new = self.card("d", "灯塔模型", day="2026-12-03")
        out = self.find("灯塔")
        places = [out.index(tid) for tid in (new, old, decided, passing)]
        self.assertEqual(places, sorted(places))

    def test_a_common_word_is_capped_and_counted(self):
        for n in range(40):
            self.card(f"n{n:02}", f"普通事项{n}", body="提到灯塔")
        main = self.card("z", "灯塔展")
        out = self.find("灯塔")
        self.assertEqual(out.count("命中["), 8)
        listed = [line for line in out.splitlines() if line.removeprefix("- ").startswith("demo-20261201-")]
        self.assertEqual(len(listed), 18)
        self.assertLess(out.index(main), out.index("demo-20261201-n"))
        self.assertIn("共命中 41 张卡", out)
        self.assertIn("还有 23 张没列出", out)
        self.assertLess(len(out), 4000)
        self.assertEqual(self.find("灯塔", "--full").count("命中["), 41)
        self.assertEqual(self.find().count("普通事项"), 40)

    def test_pages_are_only_named_when_a_card_answers(self):
        for n in range(5):
            self.write(f"knowledge/生活/灯塔{n}.md", page("灯塔", f"# 灯塔{n}\n\n灯塔的细节。"))
        self.assertEqual(self.find("灯塔").count("命中[正文]"), 5)
        self.card("a", "灯塔展")
        out = self.find("灯塔")
        self.assertNotIn("命中[正文]", out)
        self.assertEqual(out.count("knowledge/生活/灯塔"), 3)
        self.assertIn("另有 2 页", out)

    def test_a_filtered_search_without_a_card_says_pages_were_not_searched(self):
        self.assertIn("没查知识库", self.find("--domain", "demo", "豆浆"))
        self.card("a", "豆浆机")
        self.assertNotIn("没查知识库", self.find("--domain", "demo", "豆浆"))

    def test_limits_come_before_the_summary_and_documents(self):
        tid = self.card("a", "灯塔展", body="很长的说明" * 300, limit="- [1] 2026-12-01 甲：【原话 · 对话】不要公开地址")
        self.write("docs/x.md", "内容\n")
        self.run_cli("tm.py", "out", tid, "docs/x.md", "--note", "说明书")
        out = self.run_cli("tm.py", "brief", tid).stdout
        self.assertEqual(out.count("不要公开地址"), 1)
        self.assertLess(out.index("不要公开地址"), out.index("成品："))
        self.assertLess(out.index("不要公开地址"), 700)

    def test_the_opening_keeps_every_group_and_its_total(self):
        for status in ("active", "waiting", "parked"):
            for n in range(30):
                self.card(f"{status}{n}", "很长的标题" * 8, status=status, step="很长的下一步" * 20)
        out = self.run_cli("tm.py", "start").stdout
        for words in ("正在做（30）", "等回复（30）", "搁置（30）"):
            self.assertIn(words, out)
        self.assertEqual(out.count("……另有"), 3)

    def test_the_opening_leaves_project_and_device_pages_to_the_cards(self):
        self.write("knowledge/项目/灯塔展.md", page("展览", "# 灯塔展\n\n海边。"))
        out = self.run_cli("tm.py", "start").stdout
        self.assertIn("生活/早饭.md", out)
        self.assertNotIn("书房电脑.md", out)
        self.assertNotIn("灯塔展.md", out)
        self.assertIn("另有 2 页没列", out)
        self.assertIn("knowledge/项目/灯塔展.md", self.find("海边"))


class Unreadable(Library):
    def test_a_broken_page_is_reported_everywhere(self):
        (self.kb / "生活/坏页.md").write_bytes("豆浆".encode("gbk"))
        for out in (self.find("豆浆"), self.find("潜水艇"), self.run_cli("tm.py", "start").stdout):
            self.assertIn("1 个知识页读不出来", out)
            self.assertIn("坏页.md", out)
        result = self.run_cli("kb_lint.py", str(self.kb), code=1)
        self.assertIn("坏页.md 读不出来", result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        (self.kb / "生活/坏页.md").unlink()
        self.assertNotIn("读不出来", self.find("豆浆"))


class History(Library):
    def test_an_empty_history_points_back_to_the_cards(self):
        out = self.run_cli("context.py", "read", "早饭", "--as-of", "2026-12-20").stdout
        self.assertIn("不等于当时没有决定", out)
        self.assertIn("--full", out)


class LongTrace(WorkspaceTest):
    def test_a_long_trace_names_the_rest(self):
        self.setup_cli("--knowledge", "off", "--raw", "on")
        ids = [f"demo:thread#{n:08}" for n in range(12)]
        rows = [dict(id=i, source_app="demo", topic="t", thread_id=f"th{n}", ts=f"2026-12-01T10:{n:02}:00+08:00",
                     speaker="user", text=f"第{n}句" + "很长" * 700) for n, i in enumerate(ids)]
        self.write("raw/demo/2026-12.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
        tid = self.new_card("shop", "--summary", "出处 " + "；".join(ids))
        short = self.run_cli("tm.py", "trace", tid).stdout
        self.assertLess(len(short), 11000)
        self.assertIn("处原文没展开", short)
        for i in ids:
            self.assertIn(i, short)
        self.assertNotIn("没展开。", self.run_cli("tm.py", "trace", tid, "--full").stdout)


class HookCheck(WorkspaceTest):
    def test_a_codex_hook_without_the_size_limit_is_out_of_date(self):
        self.setup_cli("--knowledge", "cards", "--raw", "off", "--entry-scope", "global")
        target = self.root / "codex/hooks.json"
        target.parent.mkdir()
        self.run_cli("setup.py", "--attach-hook", str(target))
        self.assertIn("自动送入正常", self.run_cli("setup.py", "--verify").stdout)
        data = json.loads(target.read_text(encoding="utf-8"))
        del data["hooks"]["SessionStart"][0]["hooks"][0]["additionalContextLimit"]
        target.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("已过期", self.run_cli("setup.py", "--verify", code=1).stdout)


if __name__ == "__main__":
    unittest.main()
