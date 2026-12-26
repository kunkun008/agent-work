"""The knowledge base inside the private repository: only on request, and two devices may both work on it."""
import json
from pathlib import Path
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent / "tools")]
import kb_merge  # noqa: E402
import tm  # noqa: E402
from devices import BASE, DeviceTest  # noqa: E402

STAMP = "2026-12-26 12:00"
LEDGER = "knowledge/.agent-work/history.json"


def row(n, text="只喝手冲", topic="咖啡口味", kind="confirmed", **more):
    return {"n": n, "kind": kind, "topic": topic, "scope": "public", "text": text, "source": "聊天",
            "date": "2026-12-20", "actor": "甲", "created": "2026-12-20 10:00", **more}


def ledger(*records, **baseline):
    return {"format": 1, "records": list(records), "task_baseline": baseline}


class Ledgers(unittest.TestCase):
    def merge(self, base, ours, theirs):
        merged = kb_merge.merge_ledger(base, ours, theirs, STAMP)
        self.assertEqual([r["n"] for r in merged["records"]], list(range(1, len(merged["records"]) + 1)))
        return merged

    def test_their_numbers_stay_and_ours_follow(self):
        old = row(1)
        merged = self.merge(ledger(old), ledger(old, row(2, "坐高铁", "出行"), row(3, "靠窗", "座位")), ledger(old, row(2, "不吃香菜", "忌口")))
        self.assertEqual([(r["n"], r["text"]) for r in merged["records"]],
                         [(1, "只喝手冲"), (2, "不吃香菜"), (3, "坐高铁"), (4, "靠窗")])

    def test_the_same_record_counts_once_but_a_return_to_it_counts_again(self):
        old, stop = row(1), row(2, kind="retired")
        merged = self.merge(ledger(old), ledger(old, row(2, "坐高铁", "出行")),
                            ledger(old, row(2, "坐高铁", "出行", actor="乙", created="2026-12-21 08:00")))
        self.assertEqual(len(merged["records"]), 2)
        merged = self.merge(ledger(old), ledger(old, stop, row(3)), ledger(old, stop))
        self.assertEqual([r["kind"] for r in merged["records"]], ["confirmed", "retired", "confirmed"])

    def test_a_handled_candidate_stays_handled(self):
        waiting, done = row(1, kind="task", fingerprint="f"), {"at": STAMP, "actor": "乙", "reason": "已写入"}
        for ours, theirs in ((waiting | {"resolved": done}, waiting), (waiting, waiting | {"resolved": done})):
            merged = self.merge(ledger(waiting), ledger(ours), ledger(theirs, row(2)))
            self.assertEqual(merged["records"][0]["resolved"], done)

    def test_chat_lines_are_not_reviewed_twice(self):
        quotes = lambda n, *ids: {"n": n, "kind": "quotes", "source": "omb:1", "ids": list(ids), "actor": "甲", "created": STAMP}
        merged = self.merge(ledger(), ledger(quotes(1, "a", "b", "c"), quotes(2, "a")), ledger(quotes(1, "a", "b")))
        self.assertEqual([r["ids"] for r in merged["records"]], [["a", "b"], ["c"]])

    def test_a_card_queued_on_one_device_does_not_come_back(self):
        merged = self.merge(ledger(x="1", y="1", z="1"), ledger(y="1", z="1", mine="5"), ledger(x="1", y="2", z="1", other="6"))
        self.assertEqual(merged["task_baseline"], {"y": "2", "z": "1", "mine": "5", "other": "6"})

    def test_two_decisions_on_one_topic_ask_for_a_check(self):
        merged = self.merge(ledger(), ledger(row(1, "改喝拿铁")), ledger(row(1, "只喝手冲"), row(2, "靠窗", "座位")))
        self.assertEqual([r["kind"] for r in merged["records"]], ["confirmed", "confirmed", "confirmed", "draft"])
        check = merged["records"][-1]
        self.assertEqual((check["topic"], check["scope"]), ("咖啡口味", "public"))
        for words in ("#1", "只喝手冲", "#3", "改喝拿铁"):
            self.assertIn(words, check["text"])

    def test_aliases_and_page_list(self):
        merged = kb_merge.merge_aliases({"format": 1, "scopes": {"public": {"咖啡": ["手冲", "拿铁"]}, "home": {"灯": ["台灯"]}}},
                                        {"format": 1, "scopes": {"public": {"咖啡": ["手冲", "美式"], "茶": ["红茶"]}}})
        self.assertEqual(merged["scopes"], {"public": {"咖啡": ["手冲", "美式", "拿铁"], "茶": ["红茶"]}, "home": {"灯": ["台灯"]}})

        def pages(topics=None, **digests):
            return {"format": 1, "cards": {f"{name}.md": {"scope": "public", "topic": (topics or {}).get(name, name), "auto_sha256": digest}
                                           for name, digest in digests.items()}}
        base = pages(a="0", b="0", gone="0")
        merged = kb_merge.merge_manifest(base, pages(a="1", b="1", mine="1"), pages(a="0", b="2", gone="0", other="2"))
        self.assertEqual({name: entry["auto_sha256"] for name, entry in merged["cards"].items()},
                         {"a.md": "1", "b.md": "2", "mine.md": "1", "other.md": "2"})
        self.assertEqual(merged["cards"]["b.md"]["pending_auto_sha256"], "1")
        # one topic under two file names would stop every later run
        merged = kb_merge.merge_manifest(base, pages({"mine": "t"}, mine="1"), pages({"other": "t"}, other="2"))
        self.assertEqual(list(merged["cards"]), ["other.md"])


class KnowledgeGit(DeviceTest):
    def setUp(self):
        super().setUp()
        # The library that these tests ship with may itself have switched its knowledge base on.
        rules, _, rest = (BASE / ".gitignore").read_text(encoding="utf-8").partition(tm.KB_GIT[0] + "\n")
        self.put(self.a, ".gitignore", rules + rest.partition(tm.KB_GIT[1] + "\n")[2])
        self.git(self.a, "commit", "-qam", "bundled rules")
        self.git(self.a, "push", "-q", "origin", "main")

    def setup_cli(self, where, *args, **kw):
        return self.tool(where, "setup.py", "--yes", *args, **kw)

    def kb(self, where, *args, **kw):
        return self.tool(where, "context.py", *args, **kw)

    def decide(self, where, topic, text, *args):
        return self.kb(where, "add", topic, text, "--kind", "confirmed", "--source", "聊天", "--confirmation", "本人原话", *args)

    def turn_on(self):
        out = self.setup_cli(self.a, "--knowledge", "cards", "--knowledge-git", "on")
        self.tm(self.a, "sync")
        return out

    def two_devices(self):
        self.turn_on()
        self.second()
        self.setup_cli(self.b, "--knowledge", "cards")

    def sent(self):
        """Files under knowledge/ that reached the remote."""
        return self.git(self.top / "origin.git", "ls-tree", "-r", "--name-only", "main", "--", "knowledge/").splitlines()

    def remote(self, path):
        return self.git(self.top / "origin.git", "show", "main:" + path)

    # ---------- the switch ----------

    def test_nothing_leaves_this_device_until_asked(self):
        self.setup_cli(self.a, "--knowledge", "cards")
        self.decide(self.a, "咖啡口味", "只喝手冲")
        self.kb(self.a, "sync", "--lint", "--note", "补充咖啡口味")
        self.assertNotIn("knowledge/", self.tm(self.a, "sync"))
        self.assertEqual(self.sent(), [])
        self.assertIn('"knowledge_git": false', self.tool(self.a, "setup.py", "--show"))

    def test_pages_and_ledger_go_out_and_app_files_stay(self):
        out = self.turn_on()
        self.assertIn("origin.git", out)
        self.assertIn("私有", out)
        for name in (".obsidian/workspace.json", ".trash/旧页.md", "关于我/.cache/x.md", ".agent-work/writer.lock",
                     ".agent-work/kb_lint.py", "草稿.md.tmp", "关于我/咖啡.md"):
            self.put(self.a, "knowledge/" + name, "---\nsummary: 咖啡\nupdated: 2026-12-20\nstatus: current\n---\n\n只喝手冲\n")
        self.decide(self.a, "出行", "坐高铁")
        self.kb(self.a, "alias", "出行", "交通")
        self.kb(self.a, "sync")
        self.tm(self.a, "sync")
        self.assertEqual({name.removeprefix("knowledge/") for name in self.sent()},
                         {"AGENTS.md", "首页.md", "目录.md", "待定.md", "更新记录.md", "全局速览.md", "关于我/关于我.md", "关于我/沟通习惯.md",
                          "关于我/咖啡.md", "档案/档案-出行.md", ".agent-work/history.json", ".agent-work/aliases.json", ".agent-work/sync-manifest.json"})
        self.assertIn('"knowledge_git": true', self.tool(self.a, "setup.py", "--show"))
        rules = self.text(self.a, ".gitignore")
        self.setup_cli(self.a, "--knowledge-git", "on")
        self.setup_cli(self.a)
        self.assertEqual(self.text(self.a, ".gitignore"), rules)

    def test_a_fresh_clone_can_look_things_up_at_once(self):
        self.turn_on()
        self.decide(self.a, "咖啡口味", "只喝手冲")
        (self.a / "knowledge/待定.md").unlink()
        self.put(self.a, "knowledge/AGENTS.md", self.text(self.a, "knowledge/AGENTS.md").replace("[[待定]]", "待定"))
        self.kb(self.a, "sync", "--lint", "--note", "补充咖啡口味")
        self.second()
        self.assertIn("只喝手冲", self.tm(self.b, "find", "手冲"))
        self.assertIn("关于我/沟通习惯.md", self.tm(self.b, "start"))
        self.setup_cli(self.b, "--knowledge", "cards")
        self.assertIn("只喝手冲", self.kb(self.b, "read", "咖啡口味"))
        self.assertFalse((self.b / "knowledge/待定.md").exists())
        self.assertEqual(self.git(self.b, "status", "--porcelain"), "")

    def test_on_needs_a_folder_that_git_can_hold(self):
        rules = self.text(self.a, ".gitignore")
        self.assertIn("知识库", self.setup_cli(self.a, "--knowledge-git", "on", code=2))
        self.assertIn("本库", self.setup_cli(self.a, "--knowledge", "cards", "--kb-root", str(self.top / "vault"), "--knowledge-git", "on", code=2))
        self.assertIn("bots", self.setup_cli(self.a, "--knowledge", "cards", "--kb-root", "bots/notes", "--knowledge-git", "on", code=2))
        self.assertEqual(self.text(self.a, ".gitignore"), rules)
        self.assertFalse((self.a / ".tm-local.json").exists())

    def test_another_folder_name(self):
        self.setup_cli(self.a, "--knowledge", "cards", "--kb-root", "my notes[1]", "--knowledge-git", "on")
        self.tm(self.a, "sync")
        files = self.git(self.top / "origin.git", "ls-tree", "-r", "--name-only", "main")
        self.assertIn("my notes[1]/全局速览.md", files)
        self.assertNotIn("writer.lock", files)

    def test_off_only_while_nothing_was_committed(self):
        self.setup_cli(self.a, "--knowledge", "cards")
        rules = self.text(self.a, ".gitignore")
        self.setup_cli(self.a, "--knowledge-git", "on")
        self.assertNotEqual(self.text(self.a, ".gitignore"), rules)
        self.setup_cli(self.a, "--knowledge-git", "off")
        self.assertEqual(self.text(self.a, ".gitignore"), rules)
        self.turn_on()
        rules = self.text(self.a, ".gitignore")
        out = self.setup_cli(self.a, "--knowledge-git", "off", code=2)
        self.assertIn("历史", out)
        self.assertEqual(self.text(self.a, ".gitignore"), rules)

    # ---------- what is committed ----------

    def test_private_pages_stay_here(self):
        self.setup_cli(self.a, "--knowledge", "cards")
        self.put(self.a, "knowledge/关于我/账号.md", "password" + "=Zx9kLm2Qw8Rt5Yp\n")
        self.put(self.a, "knowledge/关于我/日记.md", "公开\n<private>不公开</private>\n")
        out = self.turn_on()
        for name in ("账号", "日记"):
            self.assertIn(f"knowledge/关于我/{name}.md", out)
            self.assertNotIn(f"knowledge/关于我/{name}.md", self.sent())
        self.assertIn("knowledge/全局速览.md", self.sent())
        self.assertEqual(self.tm(self.a, "sync").count("knowledge/关于我/账号.md"), 1)

    def test_deleted_and_renamed_pages_follow(self):
        self.two_devices()
        for name in ("甲", "乙"):
            self.put(self.a, f"knowledge/关于我/{name}.md", f"{name}页\n")
        self.tm(self.a, "sync")
        for name in ("甲", "沟通习惯"):
            (self.a / f"knowledge/关于我/{name}.md").unlink()
        (self.a / "knowledge/关于我/乙.md").rename(self.a / "knowledge/关于我/丙.md")
        self.tm(self.a, "sync")
        self.tm(self.b, "sync")
        for where in (self.a, self.b):
            self.setup_cli(where)
            self.assertEqual(sorted(p.name for p in (where / "knowledge/关于我").iterdir()), ["丙.md", "关于我.md"])

    def test_a_lost_folder_is_not_passed_on(self):
        self.turn_on()
        before = self.sent()
        (self.a / "knowledge").rename(self.top / "elsewhere")
        out = self.tm(self.a, "sync")
        self.assertIn("没有同步这些删除", out)
        self.assertEqual(self.sent(), before)
        self.git(self.a, "checkout", "--", "knowledge")
        self.assertNotIn("删除", self.tm(self.a, "sync"))

    def test_an_emptied_ledger_is_not_passed_on(self):
        self.turn_on()
        self.decide(self.a, "咖啡口味", "只喝手冲")
        self.kb(self.a, "sync")
        before = self.remote(LEDGER)
        for broken in ('{"format": 1, "records": []}\n', "", None):
            self.put(self.a, LEDGER, broken) if broken is not None else (self.a / LEDGER).unlink()
            self.assertIn("记录比已提交的少", self.tm(self.a, "sync"))
            self.assertEqual(self.remote(LEDGER), before)
        self.git(self.a, "checkout", "--", LEDGER)
        self.assertNotIn("记录比已提交的少", self.tm(self.a, "sync"))

    # ---------- two devices ----------

    def test_both_devices_consolidate(self):
        self.two_devices()
        self.decide(self.a, "咖啡口味", "只喝手冲")
        self.decide(self.b, "出行", "坐高铁")
        self.kb(self.a, "sync", "--lint", "--note", "甲设备整理")
        self.kb(self.b, "sync", "--lint", "--note", "乙设备整理")
        self.settle()
        self.assertEqual([(r["n"], r["topic"]) for r in json.loads(self.text(self.a, LEDGER))["records"]], [(1, "咖啡口味"), (2, "出行")])
        for words in ("甲设备整理", "乙设备整理"):
            self.assertEqual(self.text(self.a, "knowledge/更新记录.md").count(words), 1)
        for name in ("档案-咖啡口味", "档案-出行"):
            self.assertIn(name, self.text(self.a, "knowledge/目录.md"))
        out = self.kb(self.a, "sync", "--lint")
        self.assertIn("0 个必须修", out)
        self.assertNotIn("external_change_detected", out)
        self.assertIn("#2", self.text(self.a, "knowledge/档案/档案-出行.md"))
        self.assertFalse((self.a / "docs/sync-conflicts").exists())

    def test_the_same_topic_on_both_devices(self):
        self.two_devices()
        self.decide(self.a, "咖啡口味", "只喝手冲")
        self.decide(self.b, "咖啡口味", "改喝拿铁")
        self.kb(self.a, "sync")
        self.kb(self.b, "sync")
        self.settle()
        self.assertNotIn("external_change_detected", self.kb(self.b, "sync"))
        page = self.text(self.b, "knowledge/档案/档案-咖啡口味.md")
        for words in ("只喝手冲", "改喝拿铁"):
            self.assertIn(words, page)
        self.assertFalse((self.b / "docs/sync-conflicts").exists())
        waiting = self.kb(self.b, "queue")
        self.assertIn("只喝手冲", waiting)
        self.assertIn("改喝拿铁", waiting)

    def test_a_candidate_handled_on_one_device_is_not_asked_again(self):
        self.new("dns"), self.new("vpn")
        self.two_devices()
        self.kb(self.a, "collect")
        self.kb(self.a, "sync")
        self.kb(self.b, "collect")
        self.kb(self.b, "resolve", "1", "--reason", "没有长期内容")
        self.decide(self.b, "出行", "坐高铁")
        self.kb(self.b, "sync")
        self.settle()
        for where in (self.a, self.b):
            self.assertIn("新增候选 0", self.kb(where, "collect"))
            waiting = self.kb(where, "queue")
            self.assertEqual(waiting.count("卡片候选"), 1, waiting)

    def test_handwriting_on_a_generated_page_survives(self):
        self.two_devices()
        self.decide(self.a, "咖啡口味", "只喝手冲")
        self.kb(self.a, "sync")
        self.tm(self.b, "sync")
        page = "knowledge/档案/档案-咖啡口味.md"
        self.put(self.b, page, self.text(self.b, page) + "\n豆子在楼下买\n")
        self.decide(self.b, "出行", "坐高铁")
        self.decide(self.a, "咖啡口味", "改喝拿铁")
        self.kb(self.a, "sync")
        self.kb(self.b, "sync")
        self.settle()
        self.assertNotIn("external_change_detected", self.kb(self.b, "sync"))
        for words in ("改喝拿铁", "豆子在楼下买"):
            self.assertIn(words, self.text(self.b, page))

    def test_a_page_changed_in_the_same_place_keeps_both_versions(self):
        self.two_devices()
        page = "knowledge/关于我/沟通习惯.md"
        for where, words in ((self.a, "先说结论"), (self.b, "先说背景")):
            self.put(where, page, self.text(where, page) + f"\n{words}\n")
            self.tm(where, "sync")
        self.settle()
        self.assertIn("先说结论", self.text(self.b, page))
        copy = next((self.b / "docs/sync-conflicts").rglob("沟通习惯.md"))
        self.assertIn("先说背景", copy.read_text(encoding="utf-8"))
        name = copy.relative_to(self.b).as_posix()
        self.assertIn(name, self.kb(self.b, "collect"))
        copy.unlink()
        self.assertNotIn(name, self.kb(self.b, "collect"))
        self.settle()
        self.assertFalse(list((self.a / "docs").rglob("沟通习惯.md")))

    def test_a_card_write_also_brings_the_catalog_up_to_date(self):
        tid = self.new()
        self.two_devices()
        for where, name in ((self.a, "茶"), (self.b, "酒")):
            self.put(where, f"knowledge/关于我/{name}.md", f"---\nsummary: {name}\nupdated: 2026-12-20\nstatus: current\n---\n\n{name}\n")
        self.git(self.b, "remote", "set-url", "origin", str(self.top / "nowhere"))
        self.kb(self.b, "sync", "--lint", code=1)
        self.git(self.b, "remote", "set-url", "origin", str(self.top / "origin.git"))
        self.tm(self.a, "sync")
        self.tm(self.b, "write", tid, "log", "乙设备写的")
        catalog = self.remote("knowledge/目录.md")
        for name in ("茶", "酒"):
            self.assertIn(f"关于我/{name}|", catalog)

    def test_a_device_that_had_its_own_folder(self):
        self.setup_cli(self.a, "--knowledge", "cards")
        self.tm(self.a, "sync")
        self.second()
        self.setup_cli(self.b, "--knowledge", "cards")
        self.put(self.b, "knowledge/关于我/沟通习惯.md", "乙设备自己的版本\n")
        self.put(self.b, "knowledge/关于我/乙页.md", "只在乙设备\n")
        self.turn_on()
        self.assertIn("本机原来有一份不同的", self.tm(self.b, "sync"))
        spare = next((self.b / "knowledge/关于我").glob("沟通习惯.本机原稿-*.md"))
        self.assertEqual(spare.read_text(encoding="utf-8"), "乙设备自己的版本\n")
        self.tm(self.b, "sync")
        self.assertIn("knowledge/关于我/乙页.md", self.sent())
        self.assertFalse([name for name in self.sent() if "本机原稿" in name])
        self.assertIn(spare.name, self.kb(self.b, "collect"))


if __name__ == "__main__":
    unittest.main()
