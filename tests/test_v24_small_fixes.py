"""What assistants got wrong when they met the library for the first time."""
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from devices import BASE, DeviceTest  # noqa: E402

WORDS = "本人原话：“记一笔，已经处理了”，本轮对话"


class Unsigned(DeviceTest):
    def setUp(self):
        super().setUp()
        self.tid = self.new()
        self.env.pop("TM_ACTOR")

    def mode(self, name, **more):
        self.put(self.a, ".tm-local.json", json.dumps(dict(language="简体中文", default_actor="主助手", mode=name, **more)))

    def test_a_shared_out_library_wants_a_name(self):
        self.mode("roles", knowledge="cards")
        head, card = self.git(self.a, "rev-parse", "HEAD"), self.text(self.a, self.path(self.tid))
        for command in (("write", self.tid, "log", "看过了"), ("note", self.tid, "有个疑问"), ("doc", self.tid, "记录"),
                        ("new", "--idea", "声音展"),
                        ("close", self.tid, "--expect-version", self.version(self.a, self.tid), "--done")):
            with self.subTest(command=command[0]):
                self.assertIn("--as", self.tm(self.a, *command, code=2))
        self.assertIn("--as", self.tool(self.a, "context.py", "add", "字幕", "短句更好读", "--kind", "observation",
                                        "--source", "作业7", code=2))
        self.assertEqual((self.git(self.a, "rev-parse", "HEAD"), self.text(self.a, self.path(self.tid))), (head, card))
        self.assertNotIn("主助手", self.git(self.a, "grep", "-h", "", "--", "tasks"))

    def test_a_name_from_the_command_or_the_environment_is_enough(self):
        self.mode("roles")
        self.tm(self.a, "write", self.tid, "log", "看过了", "--as", "甲")
        self.tm(self.a, "write", self.tid, "log", "又看过", TM_ACTOR="甲")
        self.assertEqual(self.text(self.a, self.path(self.tid)).count("甲：看过了") +
                         self.text(self.a, self.path(self.tid)).count("甲：又看过"), 2)

    def test_reading_and_syncing_need_no_name(self):
        self.mode("roles")
        for command in (("start",), ("find", "dns"), ("brief", self.tid), ("check",), ("sync",)):
            with self.subTest(command=command[0]):
                self.tm(self.a, *command)

    def test_one_assistant_keeps_the_default_name(self):
        for name in ("solo", "shared"):
            with self.subTest(mode=name):
                self.mode(name)
                self.tm(self.a, "new", "--idea", f"声音展 {name}", "--slug", f"idea-{name}")
                card = next(self.a.glob(f"tasks/*/active/*-idea-{name}.md")).read_text(encoding="utf-8")
                self.assertIn("creator: 主助手\n", card)


class FirstGuesses(DeviceTest):
    def test_done_closes_a_card(self):
        tid = self.new()
        self.assertIn("--expect-version", self.tm(self.a, "done", "--help"))
        self.assertTrue((self.a / self.path(tid)).is_file())
        self.tm(self.a, "done", tid, "--expect-version", self.version(self.a, tid), "--summary", "已恢复")
        card = self.text(self.a, self.path(tid, archive=True))
        self.assertIn("status: done\n", card)
        self.assertIn("已恢复", card)

    def test_a_log_line_with_the_users_words_needs_no_version(self):
        tid = self.new()
        self.assertIn("--authorized", self.tm(self.a, "write", tid, "log", "已处理", "--as", "新助手", code=2))
        self.tm(self.a, "write", tid, "log", "已处理", "--as", "新助手", "--authorized", WORDS)
        card = self.text(self.a, self.path(tid))
        self.assertIn(f"新助手：授权代更 日志 · {WORDS}", card)
        self.assertIn("新助手：已处理", card)
        self.assertIn("owner: 甲\n", card)
        for section in ("summary", "notes"):
            with self.subTest(section=section):
                self.assertIn("--expect-version", self.tm(self.a, "write", tid, section, "改掉", "--as", "新助手",
                                                          "--authorized", WORDS, code=2))
        self.assertEqual(self.text(self.a, self.path(tid)), card)


    def test_the_summary_option_is_taken_as_the_summary(self):
        tid = self.new()
        version = ("--expect-version", self.version(self.a, tid))
        self.assertIn("--file", self.tm(self.a, "write", tid, "summary", *version, code=1))
        self.tm(self.a, "write", tid, "摘要", "--summary", "- 现状：换成新路由器了。", "--next", "观察一周", *version)
        card = self.text(self.a, self.path(tid))
        self.assertIn("换成新路由器了", card)
        self.assertIn("next: 观察一周\n", card)
        self.assertIn("只用于替代决定", self.tm(self.a, "write", tid, "summary", "正文", "--summary", "又一份",
                                          "--expect-version", self.version(self.a, tid), code=2))

    def test_a_partial_stop_says_what_to_do_in_each_case(self):
        tid = self.new()
        said = self.tm(self.a, "write", tid, "decisions", "“这一段不再用蓝色”", "--kind", "原话", "--source", "本轮对话")
        for words in ("没有自动暂停", "更新摘要和下一步", "--status parked", "再问用户"):
            self.assertIn(words, said)

    def test_the_chats_are_named_only_where_there_are_any(self):
        self.new()
        self.assertNotIn("--raw", self.tm(self.a, "start"))
        self.put(self.a, "raw/openmausbot/2026-12.jsonl", "")
        self.assertIn("再加 --raw 搜对话原文", self.tm(self.a, "start"))


class WordsInTheRightPlace(DeviceTest):
    """A new assistant left "not doing this for now" as a note, and the card went on waiting for a go-ahead."""
    def run_shown(self, said, **words):
        """Do what the hint says, with its placeholders filled in."""
        line = next(line for line in said.splitlines() if line.startswith("  python3 tools/tm.py "))
        return self.tm(self.a, *(words.get(part, part) for part in shlex.split(line)[2:]))

    def test_a_note_that_carries_a_decision_shows_how_to_put_it_on_the_card(self):
        tid = self.new()
        said = self.tm(self.a, "note", tid, "--as", "新 助手", "用户 13:40 说：“先不做了，下周六再说”，请负责人更新")
        self.assertIn("留言不会改变卡的状态", said)
        self.run_shown(said, 出处="本轮对话", 完整的新摘要="已暂停", 本人原话="“先不做了，下周六再说”")
        card = self.text(self.a, self.path(tid))
        for words in ("status: parked\n", "owner: 甲\n", "新 助手：【原话 · 本轮对话】“先不做了，下周六再说”"):
            self.assertIn(words, card)

    def test_a_suggestion_gets_no_such_hint(self):
        self.assertNotIn("留言不会改变", self.tm(self.a, "note", self.new(), "--as", "乙", "建议升级前先备份"))

    def test_the_help_does_not_teach_the_mistake(self):
        self.assertIn("write ID 用户决定", self.tm(self.a, "note", "--help"))
        self.assertIn("--status parked", self.tm(self.a, "write", "--help"))

    def test_a_rule_with_nothing_to_do_does_not_stay_among_current_work(self):
        for extra in ((), ("--summary", "以后报价都取整到百位")):
            with self.subTest(extra=extra):
                slug = f"round-prices-{len(extra)}"
                self.run_shown(self.tm(self.a, "new", "--light", "--domain", "misc", "--slug", slug, "--title", f"报价取整 {len(extra)}", *extra))
                card = next(self.a.glob(f"tasks/misc/active/*-{slug}.md")).read_text(encoding="utf-8")
                self.assertIn("status: parked\n", card)
                self.assertIn("next: none\n", card)
        self.assertIn("0 错误，0 警告", self.tm(self.a, "check"))
        self.assertNotIn("还没写下一步", self.tm(self.a, "new", "--idea", "声音展"))

    def test_a_short_name_is_answered_with_the_full_number(self):
        tid = self.new()
        self.assertIn(tid, self.tm(self.a, "brief", "dns", code=1))
        self.assertIn("卡号格式不合法", self.tm(self.a, "brief", "nothing", code=1))

    def test_a_short_summary_from_someone_else_shows_what_it_dropped(self):
        tid = self.new()
        full = "海边和山里的外景都看。\n- 工具：剪辑室里的场记软件，三号机位。\n- 要求：两分钟以内，不用旁白。"
        self.tm(self.a, "write", tid, "summary", full, "--expect-version", self.version(self.a, tid))
        def pause(who, summary):
            return self.tm(self.a, "write", tid, "decisions", "“先停一停”", "--kind", "原话", "--source", "本轮 对话", "--as", who,
                           "--expect-version", self.version(self.a, tid), "--status", "parked", "--summary", summary)
        said = pause("乙", "已暂停，海边和山里的外景都先不看。")
        self.assertIn("  - 工具：剪辑室里的场记软件，三号机位。\n  - 要求：两分钟以内，不用旁白。\n", said)
        self.assertNotIn("  - 海边和山里", said)
        self.run_shown(said, 完整的新摘要="已暂停。\n" + full)
        self.assertIn("已暂停。\n海边和山里的外景都看。\n- 工具：剪辑室里的场记软件，三号机位。", self.tm(self.a, "brief", tid))
        self.assertNotIn("旧摘要整段换掉了", pause("乙", "已暂停。\n" + full))
        self.assertNotIn("旧摘要整段换掉了", pause("甲", "已暂停。"), "负责人清楚自己的卡，不用提醒")

    def test_a_mistyped_message_number_is_pointed_out(self):
        tid = self.new()
        write = lambda ref: self.tm(self.a, "write", tid, "log", "已核对", "--source", ref)
        self.assertNotIn("对话原文里没有", write("omt:12345678#abcdef01"))
        self.put(self.a, "raw/openmausbot/2026-12.jsonl", json.dumps(dict(
            id="omb:12345678#abcdef01", topic="试用", date="2026-12-26", speaker="user", text="先不做了", scope="demo"), ensure_ascii=False) + "\n")
        self.assertIn("对话原文里没有 omt:12345678#abcdef01", write("omt:12345678#abcdef01"))
        self.assertNotIn("对话原文里没有", write("omb:12345678#abcdef01"))


class ReadableCards(DeviceTest):
    """What a week of daily use left behind in the cards."""
    def setUp(self):
        super().setUp()
        self.tid = self.new()

    def card(self, **kw):
        return self.text(self.a, self.path(self.tid, **kw))

    def decide(self, words, *args):
        self.tm(self.a, "write", self.tid, "decisions", words, "--kind", "原话", "--source", "本轮对话",
                "--expect-version", self.version(self.a, self.tid), *args)

    def test_later_lines_stay_part_of_their_entry(self):
        self.tm(self.a, "write", self.tid, "log", "查了三处：\n- 路由器\n\n- 交换机\n```\nping\n```")
        self.tm(self.a, "write", self.tid, "notes", "别重启：\n[2] 不是编号")
        self.decide("“先不动，\n等周末。”")
        self.tm(self.a, "write", self.tid, "log", "下一条")
        card = self.card()
        self.assertIn("甲：查了三处：\n  - 路由器\n\n  - 交换机\n  ```\n  ping\n  ```\n- 20", card)
        self.assertIn("别重启：\n  [2] 不是编号\n", card)
        self.assertIn("“先不动，\n  等周末。”\n", card)
        self.assertIn("“先不动，\n  等周末。”", self.tm(self.a, "brief", self.tid))
        self.tm(self.a, "check")

    def test_one_sentence_replaces_two_old_decisions(self):
        self.decide("“海边为主”")
        self.decide("“山里也拍”")
        self.decide("“只拍山里的”", "--replaces", "1", "--replaces", "2", "--summary", "只拍山里。", "--next", "联系山里的外景地")
        shown = self.tm(self.a, "brief", self.tid)
        self.assertIn("“只拍山里的” ⟦替代:1⟧ ⟦替代:2⟧", shown)
        for old in ("海边为主", "山里也拍"):
            self.assertNotIn(old, shown)
        self.tm(self.a, "check")

    def test_the_old_summary_is_kept_once(self):
        step = ("--summary", "- 现状：等周末。", "--next", "周末重启")
        self.decide("“周末再说”", *step)
        self.decide("“早上做”", *step)
        self.decide("“别太早”", *step)
        self.assertEqual(self.card().count("决定变更前摘要："), 2)
        self.assertEqual(self.card().count("下一步：旧步骤"), 1)
        self.decide("“改到下周”", "--summary", "- 现状：等周末。", "--next", "周末重启路由器")
        self.decide("“还是周末”", *step)
        self.assertEqual(self.card().count("决定变更前摘要："), 3)

    def close(self):
        self.tm(self.a, "close", self.tid, "--expect-version", self.version(self.a, self.tid), "--done", "--summary", "已恢复")

    def test_a_finished_card_takes_a_late_log_line(self):
        self.new("nas")
        self.close()
        self.tm(self.a, "write", self.tid, "log", "当时漏记：重启过两次")
        self.tm(self.a, "write", self.tid, "log", "第二天也正常", "--as", "乙", "--evidence", "监控记录")
        self.assertIn("--authorized", self.tm(self.a, "write", self.tid, "log", "没有出处", "--as", "乙", code=2))
        card = self.card(archive=True)
        self.assertIn("甲：当时漏记：重启过两次\n", card)
        self.assertIn("乙：【证据 · 监控记录】第二天也正常", card)
        self.assertIn("status: done\n", card)
        self.assertFalse((self.a / self.path(self.tid)).exists())
        self.assertNotIn(self.tid, self.text(self.a, "tasks/CURRENT.md"))
        self.tm(self.a, "check")

    def test_a_light_card_stays_light_after_it_is_finished(self):
        self.tid = self.new("lamp", "--light")
        self.close()
        self.tm(self.a, "write", self.tid, "log", "灯泡是 E27")
        card = self.card(archive=True)
        self.assertIn("form: light\n", card)
        self.assertNotIn("## 用户决定", card)

    def test_the_rest_of_a_finished_card_is_settled(self):
        self.close()
        before = self.card(archive=True)
        for section in (("summary", "改写"), ("notes", "别动"), ("decisions", "“重来”", "--kind", "原话", "--source", "本轮对话")):
            with self.subTest(section=section[0]):
                said = self.tm(self.a, "write", self.tid, *section, code=2)
                self.assertIn("已归档", said)
                self.assertIn(f"--related {self.tid}", said)
        self.assertIn("已归档", self.tm(self.a, "note", self.tid, "有个疑问", code=2))
        self.assertEqual(self.card(archive=True), before)

    def test_a_bar_in_the_description_of_a_file(self):
        self.put(self.a, "bots/x/报告.md", "正文\n")
        self.tm(self.a, "out", self.tid, "bots/x/报告.md", "--note", "报告｜第二版")
        self.assertIn("bots/x/报告.md｜报告|第二版｜随库同步", self.tm(self.a, "brief", self.tid))

    def test_check_names_a_document_nobody_committed(self):
        page = next(self.a / word for line in self.tm(self.a, "doc", self.tid, "记录").splitlines()
                    for word in line.replace("：", " ").split() if word.startswith("docs/") and word.endswith(".md"))
        self.assertNotIn("还没提交", self.tm(self.a, "check"))
        page.write_text(page.read_text(encoding="utf-8") + "\n新的一段\n", encoding="utf-8")
        self.assertIn("还没提交 " + page.relative_to(self.a).as_posix(), self.tm(self.a, "check"))
        self.tm(self.a, "write", self.tid, "log", "补了一段")
        self.assertNotIn("还没提交", self.tm(self.a, "check"))


class MovedWhileReading(unittest.TestCase):
    """Closing a card moves its file. A reader without the lock may be holding the old list."""
    def setUp(self):
        sys.path.insert(0, str(BASE / "tools"))
        self.addCleanup(sys.path.remove, str(BASE / "tools"))
        import tm
        self.tm, self.tries = tm, 0

    def read(self, failures):
        def go():
            self.tries += 1
            if self.tries <= failures:
                raise FileNotFoundError(2, "gone", "tasks/net/active/net-20261220-dns.md")
            return "cards"
        return self.tm.steady(go)

    def test_it_reads_again(self):
        self.assertEqual(self.read(failures=2), "cards")
        self.assertEqual(self.tries, 3)

    def test_it_does_not_leave_a_card_out_silently(self):
        said = io.StringIO()
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said), self.assertRaises(SystemExit) as stop:
            self.read(failures=99)
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("net-20261220-dns.md", said.getvalue())


if __name__ == "__main__":
    unittest.main()
