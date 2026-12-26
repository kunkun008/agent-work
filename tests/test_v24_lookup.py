"""What an assistant can find: keyword search over cards and knowledge, and the opening screen."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from devices import DeviceTest  # noqa: E402
from test_v22_setup_and_raw import WorkspaceTest  # noqa: E402


def page(summary, body, aliases="[]", updated="2026-12-20", status="current"):
    return f'---\nsummary: "{summary}"\naliases: {aliases}\nstatus: {status}\nupdated: {updated}\n---\n\n{body}\n'


class Library(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.setup_cli("--knowledge", "cards")
        self.write("knowledge/生活/早饭.md", page("早上吃什么", "# 早饭\n\n豆浆不加糖，配一个茶叶蛋。", '["早餐"]'))
        self.write("knowledge/设备/书房电脑.md", page("书房那台的配置", "# 书房电脑\n\n旁边常放一杯豆浆。"))
        self.write("knowledge/档案/档案-早饭.md", page("早饭的细节和出处", "# 档案-早饭\n\n- 2026-12-01 豆浆来自楼下。"))

    def find(self, *args):
        return self.run_cli("tm.py", "find", *args).stdout


class Search(Library):
    def test_a_fact_that_is_only_in_the_knowledge_base_is_found(self):
        out = self.find("早餐")
        self.assertIn("知识库", out)
        self.assertIn("knowledge/生活/早饭.md", out)
        self.assertIn("早上吃什么", out)
        self.assertIn("2026-12-20", out)
        self.assertIn("（未找到匹配的任务卡）", out)
        self.assertIn("豆浆不加糖", self.find("加糖"))

    def test_titles_come_first_and_short_pages_come_before_the_archive(self):
        self.write("knowledge/生活/豆浆.md", page("怎么煮", "# 做法\n\n泡一夜。"))
        out = self.find("豆浆")
        places = [out.index(name) for name in ("knowledge/生活/豆浆.md", "knowledge/生活/早饭.md",
                                                "knowledge/设备/书房电脑.md", "knowledge/档案/档案-早饭.md")]
        self.assertEqual(places, sorted(places))

    def test_cards_and_pages_are_listed_together_with_their_origin(self):
        card = self.new_card("milk", "--summary", "豆浆机要不要换")
        out = self.find("豆浆")
        self.assertLess(out.index(card), out.index("knowledge/生活/早饭.md"))
        self.assertNotIn("未找到", out)

    def test_two_words_in_quotes_are_two_words(self):
        card = self.new_card("milk", "--summary", "豆浆机要不要换")
        self.assertIn(card, self.find("要换 豆浆"))
        self.assertIn("豆浆不加糖", self.find("茶叶蛋 豆浆"))

    def test_questions_about_cards_only_stay_with_cards(self):
        for args in ((), ("--domain", "demo", "豆浆"), ("--owner", "示例执行员", "豆浆"), ("--tag", "x", "豆浆"),
                     ("--parked", "豆浆"), ("--opportunity", "豆浆 上新")):
            self.assertNotIn("knowledge/", self.find(*args), args)

    def test_generated_and_hidden_pages_do_not_drown_the_answer(self):
        for name in ("首页.md", "目录.md", "更新记录.md", "AGENTS.md", ".obsidian/x.md", ".agent-work/x.md"):
            self.write("knowledge/" + name, "豆浆\n")
        self.write("knowledge/生活/生活.md", "---\ntype: map\nupdated: 2026-12-20\n---\n# 生活\n- [[早饭]]：豆浆\n")
        out = self.find("豆浆")
        self.assertIn("knowledge/生活/早饭.md", out)
        for name in ("首页", "目录.md｜", "更新记录", "AGENTS", ".obsidian", ".agent-work", "生活/生活.md"):
            self.assertNotIn(name, out)

    def test_a_long_list_is_cut_and_says_so(self):
        for n in range(20):
            self.write(f"knowledge/生活/杯子{n}.md", page("杯子", f"# 杯子{n}\n\n第 {n} 个。"))
        out = self.find("杯子")
        self.assertEqual(out.count("knowledge/生活/杯子"), 8)
        self.assertIn("另有 12 页", out)

    def test_a_replaced_statement_is_not_offered_as_the_answer(self):
        self.write("knowledge/生活/早饭.md", page("早上吃什么", "- `[已替代/撤回]` 豆浆加两勺糖。\n- 豆浆不加糖。"))
        out = self.find("豆浆")
        self.assertIn("豆浆不加糖", out)
        self.assertNotIn("加两勺糖", out)
        self.write("knowledge/生活/早饭.md", page("早上吃什么", "- `[已替代/撤回]` " + "很早以前的说法，" * 20 + "豆浆加两勺糖。"))
        self.assertIn("已替代", self.find("两勺糖"))
        self.write("knowledge/生活/早饭.md", page("早上吃什么", "豆浆加两勺糖。", status="outdated"))
        self.assertIn("outdated", self.find("两勺糖"))

    def test_when_not_every_word_matches_the_closest_items_are_marked_as_such(self):
        card = self.new_card("trip", "--summary", "周末去海边露营")
        out = self.find("早餐", "露营")
        self.assertIn("（未找到匹配的任务卡）", out)
        self.assertIn("只对上一部分", out)
        self.assertIn(card, out)
        self.assertIn("knowledge/生活/早饭.md", out)
        self.assertNotIn("只对上一部分", self.find("早餐"))

    def test_a_long_phrase_still_leads_to_the_page(self):
        out = self.find("早餐习惯")
        self.assertIn("只对上一部分", out)
        self.assertIn("knowledge/生活/早饭.md", out)

    def test_finding_nothing_names_what_was_searched(self):
        out = self.find("潜水艇")
        self.assertIn("（未找到匹配的任务卡）", out)
        self.assertIn("搜不到不等于没有", out)
        self.assertIn("knowledge/目录.md", out)

    def test_a_missing_or_disabled_knowledge_base_is_said(self):
        import shutil
        shutil.rmtree(self.kb)
        self.assertIn("本机没有知识库", self.find("豆浆"))
        (self.root / ".tm-local.json").unlink()
        self.assertIn("本机没有知识库", self.find("豆浆"))

    def test_a_library_without_a_knowledge_base_is_not_nagged(self):
        import shutil
        shutil.rmtree(self.kb)
        self.setup_cli("--knowledge", "off", "--change-defaults")
        out = self.find("豆浆")
        self.assertNotIn("本机没有知识库", out)
        self.assertIn("没开知识库", out)

    def test_an_unreadable_page_does_not_stop_the_search(self):
        (self.kb / "生活/坏页.md").write_bytes(b"\xff\xfe\x00")
        self.write("knowledge/生活/没写完.md", "---\nsummary: 豆浆\n")
        self.assertIn("knowledge/生活/早饭.md", self.find("豆浆"))

    def test_an_english_library_works_the_same_way(self):
        import shutil
        shutil.rmtree(self.kb)
        self.setup_cli("--knowledge", "cards", "--lang", "English", "--change-defaults")
        self.write("knowledge/Life/Breakfast.md", page("What I eat in the morning", "# Breakfast\n\nSoy milk, no sugar."))
        self.write("knowledge/Archive/Archive-Breakfast.md", page("Sources", "Soy milk from downstairs."))
        out = self.find("soy")
        self.assertLess(out.index("Life/Breakfast.md"), out.index("Archive-Breakfast.md"))
        self.assertIn("knowledge/Index.md", self.find("submarine"))


class Opening(Library):
    def start(self, code=0, **env):
        return self.run_cli("tm.py", "start", code=code, env={**self.env, **env})

    def current(self):
        return (self.root / "tasks/CURRENT.md").read_text(encoding="utf-8")

    def test_the_current_list_follows_every_write(self):
        main = self.new_card("shop", "--tags", "主线")
        doing = self.new_card("tent")
        waiting = self.new_card("ticket", "--status", "waiting")
        parked = self.new_card("piano", "--status", "parked")
        text = self.current()
        heads = [text.index(h) for h in ("## 主线", main, "## 正在做", doing, "## 等回复", waiting, "## 搁置", parked)]
        self.assertEqual(heads, sorted(heads))
        self.assertEqual(text.count(main), 1)
        self.assertIn("核对样例", text)
        version = self.run_cli("tm.py", "brief", doing).stdout.split("version: ")[1].split()[0]
        self.run_cli("tm.py", "write", doing, "summary", "先放着", "--status", "parked", "--expect-version", version)
        text = self.current()
        self.assertLess(text.index("## 搁置"), text.index(doing))
        self.assertIn("不代表现在授权", text)

    def test_a_withdrawn_step_is_not_shown_as_current(self):
        card = self.new_card("tent")
        version = self.run_cli("tm.py", "brief", card).stdout.split("version: ")[1].split()[0]
        self.run_cli("tm.py", "write", card, "decisions", "--kind", "原话", "--source", "对话", "--expect-version", version, "算了，这个别做了")
        self.assertNotIn("核对样例", self.current())
        self.assertNotIn("核对样例", self.start().stdout)

    def test_start_shows_who_what_and_where_in_one_go(self):
        self.write("knowledge/全局速览.md", page("一屏", "# 全局速览\n\n- 我住在海边。"))
        self.run_cli("kb_lint.py", str(self.kb), "--write", code=1)
        card = self.new_card("shop", "--tags", "主线")
        before = self.snapshot()
        out = self.start().stdout
        self.assertEqual(self.snapshot(), before)
        for words in ("我住在海边", card, "生活/早饭.md：早上吃什么", "搜不到不等于没有", "不等于现在同意"):
            self.assertIn(words, out)
        self.assertNotIn("档案-早饭", out)
        self.assertNotIn("summary:", out)

    def test_start_stays_short_in_a_busy_library(self):
        for n in range(40):
            self.write(f"tasks/demo/active/demo-20261220-c{n}.md",
                       self.card_text(f"demo-20261220-c{n}", ("active", "waiting", "parked")[n % 3]))
        self.run_cli("tm.py", "check")
        out = self.start().stdout
        self.assertLess(len(out), 9000)
        self.assertIn("另有", out)

    def card_text(self, tid, status):
        return (f"---\nid: {tid}\ntitle: {'很长的标题' * 6}\ndomain: demo\nstatus: {status}\nowner: 示例执行员\n"
                f"updated: 2026-12-20 10:00 示例执行员\nnext: {'很长的下一步' * 40}\nkb: none\nsettle: none\n---\n\n## 摘要\n内容\n\n## 用户决定\n\n## 注意事项\n\n## 日志\n")

    def test_start_says_what_is_missing(self):
        import shutil
        shutil.rmtree(self.kb)
        result = self.start()
        self.assertIn("本机没有知识库", result.stdout)
        self.assertNotIn("还没初始化", result.stdout + result.stderr)
        (self.root / ".tm-local.json").unlink()
        self.assertIn("还没初始化", self.start().stdout)

    def test_start_still_opens_when_a_card_is_broken(self):
        self.write("knowledge/全局速览.md", page("一屏", "- 我住在海边。"))
        self.write("tasks/demo/active/demo-20261220-broken.md", "坏了\n")
        out = self.start().stdout
        self.assertIn("我住在海边", out)
        self.assertIn("tools/tm.py check", out)

    def test_commands_on_a_fresh_clone_point_to_setup(self):
        card = self.new_card("shop")
        (self.root / ".tm-local.json").unlink()
        for args in (("find", "示例"), ("brief", card)):
            self.assertIn("还没初始化", self.run_cli("tm.py", *args).stderr)
        self.assertIn("SETUP.md", self.run_cli("tm.py", "brief", card).stderr)


class KnowledgeElsewhere(WorkspaceTest):
    def test_a_folder_outside_the_library_is_shown_with_its_full_path(self):
        with tempfile.TemporaryDirectory() as folder:
            place = Path(folder).resolve() / "笔记"
            self.setup_cli("--knowledge", "cards", "--raw", "off", "--kb-root", place.as_posix())
            (place / "关于我/口味.md").write_text(
                "---\nsummary: 爱吃什么\naliases: []\nstatus: current\nupdated: 2026-12-20\n---\n\n# 口味\n\n- 爱吃麻酱\n", encoding="utf-8")
            for command in (("find", "麻酱"), ("find", "麻酱 火锅"), ("start",)):
                self.assertIn(place.as_posix(), self.run_cli("tm.py", *command).stdout)


class CurrentListAcrossDevices(DeviceTest):
    def test_the_list_is_rebuilt_when_two_devices_join(self):
        one = self.new("one")
        self.tm(self.a, "sync")
        self.second()
        two = "net-20261220-two"
        self.offline(self.b, "new", "--id", two, "--title", "乙的事项", "--next", "乙的步骤")
        self.tm(self.a, "write", one, "log", "甲又记了一笔")
        self.settle()
        for where in (self.a, self.b):
            text = self.text(where, "tasks/CURRENT.md")
            self.assertIn(one, text)
            self.assertIn(two, text)
            self.assertEqual(self.git(where, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
