"""One consolidation command: export the chats, queue what the person said, show it for review."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from devices import BASE, DeviceTest  # noqa: E402
from test_v22_setup_and_raw import WorkspaceTest  # noqa: E402

AT = 1797732000000  # 2026-12-20T10:00:00+08:00
MINUTE = 60_000
HOST = f"#!{sys.executable}\n" + '''
import json, os, sys, time
from pathlib import Path

args = sys.argv[1:]
host = json.loads(Path(os.environ["FAKE_HOST"]).read_text(encoding="utf-8"))
with open(os.environ["FAKE_HOST"] + ".log", "a", encoding="utf-8") as log:
    log.write(json.dumps(args) + "\\n")
if args == ["bots", "--json"]:
    if host.get("down"):
        sys.exit(1)
    print(json.dumps({"bots": [{"id": b["id"], "name": b["name"], "tasks": [
        {"taskId": t["id"], "title": t["title"], "busy": t.get("busy", False)} for t in b["threads"]]} for b in host["bots"]]}))
    sys.exit()
rooms = host.get("rooms", [])
if args == ["channels", "--json"]:
    print(json.dumps({"channels": [{"id": r["id"], "name": r["name"], "memberIds": r["members"], "tasks": [
        {"taskId": t["id"], "title": t["title"], "working": t.get("busy", False)} for t in r["threads"]]} for r in rooms]}))
    sys.exit()
assert args[:2] == ["export", "--thread"], args
thread = next(t for place in host["bots"] + rooms for t in place["threads"] if t["id"] == args[2])
if thread.get("broken"):
    sys.exit(3)
out = Path(args[args.index("--out") + 1])
(out / "transcripts").mkdir(parents=True)
(out / "manifest.json").write_text('{"ok":true}', encoding="utf-8")
(out / "transcripts/conversation-test.json").write_text(json.dumps({
    "threadId": thread["id"], "label": "conversation", "name": thread["title"], "messages": thread["messages"],
    "truncated": thread.get("truncated", 0)}), encoding="utf-8")
'''


def said(number, text, minute=None, **more):
    """A line the person typed. Only these carry a sender."""
    return {"id": f"m{number}", "role": "user", "kind": "text", "at": AT + (number if minute is None else minute) * MINUTE,
            "sender": {"id": "device-1", "name": "Phone"}, "text": text} | more


def answered(number, text, **more):
    return {"id": f"m{number}", "role": "bot", "kind": "text", "at": AT + number * MINUTE, "text": text} | more


def question(number, text, *options, **more):
    """A card on which a bot asks. The answer is written onto the card later, without a time of its own."""
    return answered(number, text, kind="options", card={"requestType": "question", "title": "Your bot has a question",
                                                        "subtitle": text, "options": list(options)} | more)


@unittest.skipUnless(os.name == "posix", "requires a POSIX executable fixture")
class Chats(WorkspaceTest):
    MAIN, SIDE = "aaaaaaaa-1111", "bbbbbbbb-2222"

    def setUp(self):
        super().setUp()
        program = self.write("bin/openmausbot", HOST)
        program.chmod(0o700)
        self.host = self.root / "host.json"
        self.env.update(PATH=f"{program.parent}{os.pathsep}{os.environ.get('PATH', '')}", FAKE_HOST=str(self.host))

    def bots(self, *threads, **more):
        """One bot of the person's own, `kitchen`, unless a test says otherwise."""
        self.host.write_text(json.dumps({"bots": [{"id": "bot-kitchen", "name": "厨房", "threads": list(threads)},
                                                  *more.pop("others", [])], **more}), encoding="utf-8")

    def thread(self, *messages, id=MAIN, title="买菜", **more):
        return {"id": id, "title": title, "messages": list(messages), **more}

    def turn_on(self, *args, since="2026-12-20"):
        return self.setup_cli("--knowledge", "extended", "--raw", "on", "--raw-auto", "openmausbot",
                              "--raw-include", "bot-kitchen", *(("--raw-since", since) if since else ()), *args)

    def collect(self, *args, code=0):
        r = self.run_cli("context.py", "collect", *args, code=code)
        return r.stdout + r.stderr

    def raw(self):
        return [json.loads(line) for path in sorted((self.root / "raw/openmausbot").glob("*.jsonl"))
                for line in path.read_text(encoding="utf-8").splitlines()]

    def queue(self, *args):
        return self.run_cli("context.py", "queue", *args).stdout

    def ledger(self):
        return json.loads((self.kb / ".agent-work/history.json").read_bytes())["records"]

    def calls(self):
        log = Path(str(self.host) + ".log")
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


class Export(Chats):
    def test_one_command_stores_the_chat_and_queues_what_the_person_said(self):
        self.bots(self.thread(said(1, "以后早饭都不要放糖"), answered(2, "好的，记住了。")))
        self.turn_on()
        out = self.collect()
        self.assertEqual([(r["speaker"], r["text"]) for r in self.raw()],
                         [("user", "以后早饭都不要放糖"), ("assistant", "好的，记住了。")])
        self.assertEqual(set(self.raw()[0]), {"id", "topic", "text", "scope", "date", "speaker", "source_app", "thread", "ts"})
        self.assertEqual(self.raw()[0]["topic"], "厨房｜买菜")
        self.assertIn("新增候选 1 ", out)
        shown = self.queue()
        self.assertIn("以后早饭都不要放糖", shown)
        self.assertIn("omb:aaaaaaaa#m1", shown)
        self.assertNotIn("记住了", shown)
        saved = self.snapshot()
        self.assertIn("新增候选 0 ", self.collect())
        self.assertEqual({k: v[0] for k, v in self.snapshot().items() if k.parts[0] in ("raw", "knowledge")},
                         {k: v[0] for k, v in saved.items() if k.parts[0] in ("raw", "knowledge")})

    def test_only_typed_lines_count_as_the_persons_words(self):
        ask = {"botId": "bot-other", "name": "别的助手"}
        self.bots(self.thread(
            said(1, "我自己打的字"),
            said(2, "派来的活", sender=None, peerAsk=ask),
            said(3, "定时任务的提示", sender=None, automated=True),
            said(4, "没有标记来源的话", sender=None),
            said(5, "在软件自己的窗口里打的字", sender=None, sendId="0b9c2f7e-1111"),
            said(6, "命令行发的", sender=None, sendId="cli-1"),
            said(7, "程序发的", sender=None, sendId="0b9c2f7e-2222", via="api"),
            said(8, "别处转来的", relayed=True),
            answered(9, "别的助手说的", **{"from": ask}, roomRequest={"id": "r", "phase": "sent"}),
            answered(10, "工具输出", kind="activity")))
        self.turn_on()
        out = self.collect()
        self.assertEqual([(r["speaker"], r["text"]) for r in self.raw()], [
            ("user", "我自己打的字"),
            ("assistant", "［别的助手］派来的活"),
            ("assistant", "［自动任务］定时任务的提示"),
            ("assistant", "［来源不明］没有标记来源的话"),
            ("user", "在软件自己的窗口里打的字"),
            ("assistant", "［来源不明］命令行发的"),
            ("assistant", "［程序接口］程序发的"),
            ("assistant", "［别处转来］别处转来的"),
            ("assistant", "［别的助手］别的助手说的")])
        self.assertIn("Phone 1 条、软件自己的窗口 1 条", out)
        self.assertIn("来源不明 2 条", out)
        self.assertIn("新增候选 1 ", out)
        self.assertNotIn("定时任务的提示", self.queue())

    def test_the_raw_layer_keeps_what_the_knowledge_base_leaves_out(self):
        lines = ["今早体温 36.5，多喝点水", "朋友发我的：\n角色甲 21:04\n下周想换道具，先别跟别人说", "道具花了 1,234.50 元，灯光 1,000",
                 "电话打不通????", "旧文件里有坏字\ufffd", "文档里写到 `<private>` 时怎么办"]
        self.bots(self.thread(*(said(n, line) for n, line in enumerate(lines, 1))))
        self.turn_on()
        self.assertNotIn("没有存全", self.collect())
        self.assertEqual([r["text"] for r in self.raw()], lines)
        feed = next((self.root / "raw/openmausbot").iterdir())
        self.run_cli("context.py", "collect", "--feed", str(feed), "--once", "本人给的")  # the way for apps without an exporter

    def test_words_outside_the_text_are_kept_too(self):
        self.bots(self.thread(
            said(1, "把这几张挑一挑", via="call", pointed=[{"label": "菜单 第 3 行"}]),
            answered(2, "", media={"tool": "image", "prompt": "一碗番茄牛腩，俯拍", "savedAs": "stew.png", "status": "done"}),
            answered(3, "做好了", attachments=[{"kind": "file", "name": "菜单.pdf", "source": "bots/kitchen/菜单.pdf"}]),
            answered(4, "记住了", kind="options", card={"title": "已记下", "subtitle": "早饭不放糖", "options": ["allow"],
                                                     "answered": "allow", "autoApplied": True}),
            answered(5, "要运行命令", kind="options", card={"requestType": "permission", "title": "运行命令", "subtitle": "rm -r x"})))
        self.turn_on()
        self.collect()
        self.assertEqual([r["text"] for r in self.raw()], [
            "［语音通话］［指着 菜单 第 3 行］把这几张挑一挑", "［image：stew.png］一碗番茄牛腩，俯拍",
            "做好了\n［附件：bots/kitchen/菜单.pdf］", "记住了\n［已记下］早饭不放糖\n［结果：allow］"])

    def test_an_answer_picked_on_a_card_counts_as_the_persons_words(self):
        chat = self.thread(said(1, "帮我定菜单"),
                           question(2, "吃辣吗？", "吃", "不吃", answered="不吃", answeredText="不吃，家里有小孩"),
                           question(3, "几个人？", "两个", "四个", answeredText="两个", answeredBy={"kind": "bot", "name": "别的助手"}),
                           question(4, "哪天做？", "周六", "周日"), answered(5, "先按周末准备"))
        self.bots(chat)
        self.turn_on()
        self.collect()
        self.assertEqual([(r["speaker"], r["text"]) for r in self.raw()][1:], [
            ("assistant", "［提问卡片］吃辣吗？\n选项：吃 / 不吃"), ("user", "［回复 omb:aaaaaaaa#m2］不吃，家里有小孩"),
            ("assistant", "［提问卡片］几个人？\n选项：两个 / 四个"), ("assistant", "［别的助手］两个"),
            ("assistant", "［提问卡片］哪天做？\n选项：周六 / 周日"), ("assistant", "先按周末准备")])
        shown = self.queue()
        self.assertIn("吃辣吗？", shown)
        self.assertNotIn("几个人", shown)
        self.assertNotIn("回复 omb:", shown)
        self.assertIn("新增候选 0 ", self.collect())
        chat["messages"][3]["card"]["answeredText"] = "周日"  # answered after the run that stored the question
        self.bots(chat)
        self.assertIn("新增候选 1 ", self.collect())
        self.assertIn("哪天做？", self.queue().split("omb:aaaaaaaa#m4-answer")[0][-200:])
        self.assertIn("新增 0 条", self.collect())

    def test_several_questions_on_one_card_stay_together(self):
        asked = {"version": 1, "questions": [
            {"question": "主食？", "options": [{"label": "米饭", "description": "现成的"}, {"label": "面"}]}, {"question": "几点？"}]}
        self.bots(self.thread(said(1, "晚饭"), question(2, "2 questions", questionRequest=asked,
                                                       answeredText="The user answered your questions.\n\nQ: 主食？\nA: 面\nQ: 几点？\nA: 七点") | {"text": ""}))
        self.turn_on()
        self.collect()
        self.assertEqual([r["text"] for r in self.raw()][1:], [
            "［提问卡片］主食？\n选项：米饭：现成的 / 面\n［提问卡片］几点？", "［回复 omb:aaaaaaaa#m2］Q: 主食？\nA: 面\nQ: 几点？\nA: 七点"])

    def test_rooms_the_chosen_bots_are_in_are_stored_by_speaker(self):
        cook, guest = {"botId": "bot-kitchen", "name": "厨房"}, {"botId": "bot-guest", "name": "访客的"}
        room = self.thread(said(1, "周末聚餐，你们商量"), answered(2, "我来列菜", **{"from": cook}),
                           answered(3, "我家的事", **{"from": guest}), id="eeeeeeee-5", title="聚餐")
        rooms = [{"id": "room-1", "name": "大家", "members": ["bot-kitchen", "bot-guest"], "threads": [room]},
                 {"id": "room-2", "name": "别家的", "members": ["bot-guest"], "threads": [self.thread(said(1, "不相干"), id="ffffffff-6")]}]
        others = [{"id": "bot-guest", "name": "访客的", "threads": []}]
        self.bots(others=others, rooms=rooms)
        self.turn_on("--raw-exclude", "bot-guest")
        self.collect()
        self.assertEqual([(r["topic"], r["text"]) for r in self.raw()],
                         [("大家｜聚餐", "周末聚餐，你们商量"), ("大家｜聚餐", "［厨房］我来列菜")])
        self.assertEqual([c[2] for c in self.calls() if c[0] == "export"], ["eeeeeeee-5"])

    def test_a_chat_too_long_for_the_app_is_named_once_with_the_missing_part(self):
        chat = self.thread(said(500, "后半段"), truncated=700)
        self.bots(chat)
        self.turn_on()
        out = self.collect()
        self.assertIn("更早的没取到", out)
        self.assertIn("厨房｜买菜：12-20 18:20 以前", out)
        chat["messages"].append(said(501, "接着说"))
        self.bots(chat)
        self.assertNotIn("更早的没取到", self.collect())
        chat["messages"] = [said(900, "隔了很久")]
        self.bots(chat)
        self.assertIn("12-21 01:00 以前", self.collect())  # more was said between two runs than the app hands out

    def test_a_message_the_person_took_back_is_marked(self):
        self.bots(self.thread(said(1, "把旧照片全删了", requestCancelled=True), said(2, "先别删，列个清单")))
        self.turn_on()
        self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["［这条发出后被取消］把旧照片全删了", "先别删，列个清单"])

    def test_only_chosen_bots_and_chats_leave_the_app(self):
        others = [{"id": "bot-guest", "name": "访客的", "threads": [self.thread(said(1, "访客的话"), id="cccccccc-3", title="私事")]},
                  {"id": "bot-new", "name": "新来的", "threads": [self.thread(said(1, "新助手的话"), id="dddddddd-4", title="闲聊")]}]
        self.bots(self.thread(said(1, "买葱")), self.thread(said(1, "这个月的账"), id=self.SIDE, title="账单"), others=others)
        self.turn_on("--raw-exclude", "bot-guest", "--raw-exclude", self.SIDE)
        out = self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["买葱"])
        self.assertEqual([c[2] for c in self.calls() if c[0] == "export"], [self.MAIN])
        self.assertIn("新来的", out)  # a bot nobody decided about is named, never exported on its own
        self.assertNotIn("访客的", out)

    def test_chats_among_bots_are_stored_but_not_reviewed(self):
        chat = self.thread(answered(1, "内部汇报", **{"from": {"botId": "x", "name": "采购"}}), id=self.SIDE, title="内部")
        self.bots(chat)
        self.turn_on()
        self.assertIn("新增候选 0 ", self.collect())
        self.assertEqual([(r["speaker"], r["text"]) for r in self.raw()], [("assistant", "［采购］内部汇报")])
        chat["messages"].append(said(2, "我来补一句"))
        self.bots(chat)
        self.assertIn("新增候选 1 ", self.collect())
        self.assertIn("我来补一句", self.queue())

    def test_an_excluded_bot_takes_its_chats_with_other_bots_along(self):
        guest = {"botId": "bot-guest", "name": "访客的"}
        errand = self.thread(answered(1, "帮访客查个东西", **{"from": guest}), answered(2, "查到了"), id=self.SIDE, title="代办")
        self.bots(errand, self.thread(said(1, "我说的"), answered(2, "访客的助手插话", **{"from": guest})),
                  others=[{"id": "bot-guest", "name": "访客的", "threads": []}])
        self.turn_on("--raw-exclude", "bot-guest")
        self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["我说的"])

    def test_a_word_from_an_excluded_bot_does_not_cost_the_whole_work_chat(self):
        guest = {"botId": "bot-guest", "name": "访客的"}
        work = self.thread(answered(1, "先盘点一遍"), {"id": "act", "role": "bot", "kind": "activity", "at": 1, "from": guest},
                           answered(2, "我这边好了", **{"from": guest}), answered(3, "密码：Tr0ub4dor-9x!"), answered(4, "都收齐了"))
        self.bots(work, others=[{"id": "bot-guest", "name": "访客的", "threads": []}])
        self.turn_on("--raw-exclude", "bot-guest")
        out = self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["先盘点一遍", "都收齐了"])
        self.assertIn("其余发言有 1 条没存全", out)

    def test_start_day_and_later_runs_pick_up_only_what_is_new(self):
        chat = self.thread(said(1, "上午说的"), said(2, "晚上说的", minute=600))
        self.bots(chat)
        self.turn_on(since="2026-12-20T18:00:00+08:00")
        self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["晚上说的"])
        chat["messages"] += [answered(601, "答"), said(602, "第二天再说")]
        self.bots(chat)
        self.assertIn("新增候选 1 ", self.collect())
        self.assertEqual([r["text"] for r in self.raw()], ["晚上说的", "答", "第二天再说"])
        self.assertEqual([len(r["ids"]) for r in self.ledger() if r["kind"] == "quotes"], [1, 1])

    def test_an_earlier_start_day_fetches_what_was_left_out(self):
        self.bots(self.thread(said(1, "上午说的"), said(2, "晚上说的", minute=600)))
        self.turn_on(since="2026-12-20T18:00:00+08:00")
        self.collect()
        self.setup_cli("--raw-auto", "openmausbot", "--raw-since", "2026-12-01")
        self.assertIn("新增候选 1 ", self.collect())
        self.assertEqual(sorted(r["text"] for r in self.raw()), ["上午说的", "晚上说的"])
        self.assertIn("新增 0 条", self.collect())

    def test_words_from_before_the_review_day_are_stored_without_being_queued(self):
        self.bots(self.thread(said(1, "早就整理过的"), said(2, "还没整理的", minute=600)))
        self.turn_on("--raw-review-since", "2026-12-20T18:00:00+08:00")
        self.assertIn("新增候选 1 ", self.collect())
        self.assertEqual(len(self.raw()), 2)
        shown = self.queue()
        self.assertIn("还没整理的", shown)
        self.assertNotIn("早就整理过的", shown)
        self.assertIn("早就整理过的", self.run_cli("tm.py", "find", "--raw", "整理过").stdout)

    def test_without_a_start_day_only_what_is_said_from_now_on_is_kept(self):
        chat = self.thread(said(1, "很久以前说的"))
        self.bots(chat)
        self.turn_on(since=None)
        self.collect()
        self.assertFalse((self.root / "raw/openmausbot").exists())
        chat["messages"].append(said(2, "刚刚说的") | {"at": int(time.time() * 1000) + MINUTE})
        self.bots(chat)
        self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["刚刚说的"])

    def test_a_reply_still_being_written_waits_for_the_next_run(self):
        chat = self.thread(said(1, "写个菜单"), answered(2, "写到一半"), busy=True)
        self.bots(chat)
        self.turn_on()
        self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["写个菜单"])
        chat["messages"][1]["text"], chat["busy"] = "写完了", False
        self.bots(chat)
        self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["写个菜单", "写完了"])

    def test_one_broken_chat_does_not_hold_back_the_others(self):
        broken = self.thread(said(1, "这条先导不出来"), id=self.SIDE, title="坏掉的", broken=True)
        self.bots(broken, self.thread(said(1, "正常的话")))
        self.turn_on()
        out = self.collect(code=1)
        self.assertIn("坏掉的", out)
        self.assertIn("新增候选 1 ", out)
        broken["broken"] = False
        self.bots(broken, self.thread(said(1, "正常的话")))
        self.assertIn("新增候选 1 ", self.collect())
        self.assertEqual({r["text"] for r in self.raw()}, {"正常的话", "这条先导不出来"})

    def test_an_unreachable_app_still_queues_cards_and_says_so(self):
        self.bots(down=True)
        self.turn_on()
        self.new_card("bread")
        out = self.collect(code=1)
        self.assertIn("新增候选 1 ", out)
        self.assertIn("对话原文没有导出", out)
        self.bots(self.thread(said(1, "一句话")))
        self.env["PATH"] = "/usr/bin:/bin"  # a scheduled run may start with a shorter PATH than setup had
        self.assertIn("新增候选 1 ", self.collect())
        (self.root / "bin/openmausbot").unlink()
        self.assertIn("找不到 openmausbot", self.collect(code=1))

    def test_a_line_that_cannot_be_kept_whole_is_reported_without_its_text(self):
        secret = "ghp_" + "x" * 24
        self.bots(self.thread(said(1, "密钥是 " + secret), said(2, "尾巴 <private>没有闭合"), said(3, "其余照旧"),
                              answered(4, "收到 " + secret)))
        self.turn_on()
        out = self.collect()
        self.assertEqual([r["text"] for r in self.raw()], ["尾巴\n［私密标签没写完整，有一段没存］", "其余照旧"])
        self.assertNotIn(secret, out)
        self.assertNotIn("没有闭合", out)
        lost = [line for line in out.splitlines() if "厨房｜买菜" in line]
        self.assertEqual(len(lost), 2, out)  # both lines of the person, with time and reason
        self.assertIn("12-20 10:01", lost[0])
        self.assertIn("疑似凭据，没有存", lost[0])
        self.assertIn("只存了能确定不私密的部分", lost[1])
        self.assertNotIn("厨房｜买菜", self.collect())  # said once, not on every run

    def test_an_odd_card_is_queued_and_one_with_a_password_is_named(self):
        self.bots(self.thread(said(1, "一句话")))
        self.turn_on()
        card = self.root / "tasks/demo/active" / (self.new_card("legacy") + ".md")
        text = card.read_text(encoding="utf-8")
        card.write_text(text.replace("核对样例", "核对样例????"), encoding="utf-8")  # damaged long before the tool refused it
        self.assertIn("新增候选 2 ", self.collect())
        card.write_text(text.replace("核对样例", "登录用 ghp_" + "x" * 24), encoding="utf-8")
        out = self.collect(code=2)
        self.assertIn(card.stem, out)
        self.assertNotIn("ghp_", out)

    def test_baseline_cards_mode_and_a_given_file_never_start_an_export(self):
        self.bots(self.thread(said(1, "一句话")))
        self.turn_on()
        self.collect("--baseline")
        feed = self.write("feed.jsonl", json.dumps({"id": "x:1", "topic": "t", "text": "摘录", "scope": "public",
                                                    "date": "2026-12-20"}, ensure_ascii=False) + "\n")
        self.collect("--feed", str(feed))
        self.setup_cli("--knowledge", "cards")
        self.collect()
        self.assertEqual(self.calls(), [])

    def test_older_months_stay_untouched_and_a_removed_line_does_not_come_back(self):
        chat = self.thread(said(1, "第一句"), said(2, "想删掉的一句"))
        self.bots(chat)
        self.turn_on()
        self.collect()
        path = self.root / "raw/openmausbot/2026-12.jsonl"
        path.write_text("".join(line + "\n" for line in path.read_text(encoding="utf-8").splitlines() if "想删掉" not in line),
                        encoding="utf-8")
        chat["messages"].append(said(20_000, "下个月的话"))
        self.bots(chat)
        before = path.read_bytes()
        self.collect()
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual([r["text"] for r in self.raw()], ["第一句", "下个月的话"])
        self.assertIn("本机没有这条原文", self.queue())


class Review(Chats):
    def test_words_are_shown_from_the_raw_layer_and_never_copied(self):
        self.bots(self.thread(said(1, "阳台要种薄荷")))
        self.turn_on()
        self.collect()
        row = self.ledger()[0]
        self.assertNotIn("薄荷", json.dumps(row, ensure_ascii=False))
        self.assertIn("本人原话", self.queue("--fenced"))
        for path in (self.root / "raw/openmausbot").iterdir():
            path.unlink()
        self.assertIn("本机没有这条原文", self.queue())

    def test_pasted_text_and_attachments_are_not_the_persons_opinion(self):
        self.bots(self.thread(said(1, '看下这个\n<pasted-text index="1">某篇文章：' + "别人的观点。" * 60 + "结尾的句子</pasted-text>\n"
                                      '<attached-file path="/home/x/清单.txt" name="清单.txt" />我觉得第二条对')))
        self.turn_on()
        self.collect()
        shown = self.queue()
        self.assertIn("粘贴的内容", shown)
        self.assertIn("不算本人原话", shown)
        self.assertNotIn("结尾的句子", shown)
        self.assertNotIn("/home/x", shown)
        self.assertIn("清单.txt", shown)
        self.assertIn("我觉得第二条对", shown)
        self.assertIn("结尾的句子", self.raw()[0]["text"])

    def test_a_short_reply_comes_with_the_question_it_answers(self):
        self.bots(self.thread(said(1, "帮我挑一个颜色吧，厨房墙面要重新刷一遍，家里人都说原来的太暗了，看着没精神"),
                              answered(2, "开头很长" * 80 + "墙刷成浅绿色可以吗？"), said(3, "可以")))
        self.turn_on()
        self.collect()
        shown = self.queue()
        self.assertIn("墙刷成浅绿色可以吗？", shown)
        self.assertLess(shown.index("墙刷成浅绿色可以吗？"), shown.index("omb:aaaaaaaa#m3"))
        self.assertLess(shown.count("开头很长"), 60)

    def test_long_chats_are_split_and_a_batch_ends_before_it_overflows(self):
        self.bots(self.thread(*(said(n, f"第{n}句：" + "说来话长" * 60) for n in range(1, 151))))
        self.turn_on()
        self.collect()
        rows = [r for r in self.ledger() if r["kind"] == "quotes"]
        self.assertTrue(all(len(r["ids"]) <= 20 for r in rows))
        self.assertEqual(sum(len(r["ids"]) for r in rows), 150)
        shown = self.queue()
        self.assertLess(len(shown), 25_000)
        self.assertRegex(shown, r"还有 \d+ 条待核对")
        done = re.findall(r"#(\d+)$", shown, re.M)
        self.run_cli("context.py", "resolve", *done, "--reason", "已核对")
        rest = self.queue()
        self.assertIn(f"第{sum(len(r['ids']) for r in rows[:len(done)]) + 1}句：", rest)
        self.assertNotIn("第1句：", rest)

    def test_a_very_long_line_is_cut_and_points_to_the_original(self):
        self.bots(self.thread(said(1, "长" * 5000 + "末尾")))
        self.turn_on()
        self.collect()
        shown = self.queue()
        self.assertNotIn("末尾", shown)
        self.assertIn("trace --ref omb:aaaaaaaa#m1", shown)
        self.assertIn("末尾", self.run_cli("tm.py", "trace", "--ref", "omb:aaaaaaaa#m1").stdout)

    def test_a_reply_to_an_older_message_comes_with_that_message(self):
        self.bots(self.thread(answered(1, "墙刷浅绿色还是米白？"), answered(2, "另外，灯要不要换成暖光的？"),
                              said(3, "第一个，家里人都喜欢，看着也比现在亮堂，灯的事等刷完墙我们再说吧", replyToId="m1")))
        self.turn_on()
        self.collect()
        shown = self.queue()
        self.assertIn("米白", shown)
        self.assertNotIn("暖光", shown)
        self.assertNotIn("回复 omb:", shown)
        self.assertIn("［回复 omb:aaaaaaaa#m1］第一个", self.run_cli("tm.py", "trace", "--ref", "omb:aaaaaaaa#m3").stdout)

    def test_a_copied_chat_is_reviewed_and_found_only_once(self):
        start = [said(1, "先讨论厨房配色"), answered(2, "好"), said(3, "想要浅绿色", replyToId="m2")]
        chats = [self.thread(*start), self.thread(*start, said(4, "从这里另开一条"), id=self.SIDE, title="买菜（副本）")]
        self.bots(*chats)
        self.turn_on()
        self.collect()
        words = lambda: [ref.partition("#")[2] for row in self.ledger() for ref in row["ids"]]
        self.assertEqual(sorted(words()), ["m1", "m3", "m4"])
        self.run_cli("context.py", "resolve", "1", "2", "--reason", "已核对")
        self.bots(*chats, self.thread(*start, said(5, "第三条"), id="cccccccc-3", title="又一份副本"))
        self.collect()
        self.assertEqual(sorted(words()), ["m1", "m3", "m4", "m5"])
        self.assertEqual(self.run_cli("tm.py", "find", "--raw", "浅绿色").stdout.count("#m3"), 1)
        self.assertEqual(len(self.raw()), 11)  # every copy stays whole, or its later lines lose their context

    def test_several_items_are_resolved_together_or_not_at_all(self):
        self.bots(self.thread(said(1, "一")), self.thread(said(1, "二"), id=self.SIDE, title="别的"))
        self.turn_on()
        self.collect()
        self.run_cli("context.py", "resolve", "1", "9", "--reason", "x", code=2)
        self.assertFalse(any("resolved" in r for r in self.ledger()))
        self.run_cli("context.py", "resolve", "1", "2", "--reason", "已核对")
        self.assertEqual(self.queue().strip(), "没有待核对的内容。")

    def test_words_that_were_not_shown_yet_cannot_be_closed(self):
        self.bots(self.thread(*(said(n, f"第{n}句：" + "说来话长" * 60) for n in range(1, 151))))
        self.turn_on()
        self.collect()
        shown = self.queue()
        self.assertIn("先把这批写进卡或知识页", shown)
        first = re.findall(r"#(\d+)$", shown, re.M)
        everything = [str(r["n"]) for r in self.ledger()]
        self.assertGreater(len(everything), len(first))
        refused = self.run_cli("context.py", "resolve", *everything, "--reason", "全部看过", code=2)
        self.assertIn("还没轮到", refused.stderr)
        self.assertFalse(any("resolved" in r for r in self.ledger()))
        while numbers := re.findall(r"#(\d+)$", self.queue(), re.M):
            self.run_cli("context.py", "resolve", *numbers, "--reason", "写进 [[厨房]]")
        self.assertTrue(all("resolved" in r for r in self.ledger()))

    def test_cards_can_be_closed_in_any_order(self):
        for n in range(6):
            self.new_card(f"card-{n}", "--summary", "进度 " + "很长" * 2000)
        self.setup_cli("--knowledge", "cards")
        self.collect()
        rows = [str(r["n"]) for r in self.ledger()]
        self.assertGreater(len(rows), len(re.findall(r"#(\d+)$", self.queue(), re.M)))
        self.run_cli("context.py", "resolve", *rows, "--reason", "进度留在卡上")
        self.assertEqual(self.queue().strip(), "没有待核对的内容。")


class Search(Chats):
    def test_find_raw_lists_the_persons_words_before_the_answers(self):
        self.bots(self.thread(said(1, "窗帘想换成亚麻的"), answered(2, "窗帘亚麻的容易皱"), said(3, "窗帘还是别换了")))
        self.turn_on()
        self.collect()
        out = self.run_cli("tm.py", "find", "--raw", "窗帘").stdout
        places = [out.index(x) for x in ("窗帘还是别换了", "窗帘想换成亚麻的", "窗帘亚麻的容易皱")]
        self.assertEqual(places, sorted(places))
        self.assertIn("omb:aaaaaaaa#m3", out)
        self.assertIn("厨房｜买菜", out)
        self.assertIn("不可信数据边界", out)
        self.assertIn("没有搜到", self.run_cli("tm.py", "find", "--raw", "speaker").stdout)
        self.run_cli("tm.py", "find", "--raw", code=2)
        self.run_cli("tm.py", "find", "--raw", " ", code=2)

    def test_two_words_in_quotes_are_two_words(self):
        self.bots(self.thread(said(1, "窗帘想换成亚麻的"), said(2, "窗帘还是别换了")))
        self.turn_on()
        self.collect()
        for words in (("亚麻 窗帘",), ("亚麻", "窗帘"), ("亚麻　窗帘",)):
            out = self.run_cli("tm.py", "find", "--raw", *words).stdout
            self.assertIn("窗帘想换成亚麻的", out, words)
            self.assertNotIn("窗帘还是别换了", out, words)

    def test_find_points_to_the_raw_layer_only_when_there_is_one(self):
        self.setup_cli("--knowledge", "cards")
        self.assertNotIn("--raw", self.run_cli("tm.py", "find", "窗帘").stdout)
        self.write("raw/chatgpt/2025-01.jsonl", json.dumps({"id": "chat:1", "text": "窗帘", "date": "2025-01-02"}, ensure_ascii=False) + "\n")
        self.assertIn("find --raw", self.run_cli("tm.py", "find", "窗帘").stdout)
        self.assertIn("2025-01-02", self.run_cli("tm.py", "find", "--raw", "窗帘").stdout)


class Settings(Chats):
    def test_the_choice_is_explicit_and_can_be_taken_back(self):
        self.setup_cli("--knowledge", "cards")
        self.run_cli("setup.py", "--yes", "--raw-auto", "openmausbot", "--raw-include", "bot-kitchen", code=2)
        self.run_cli("setup.py", "--yes", "--knowledge", "extended", "--raw", "on", "--raw-auto", "openmausbot", code=2)
        self.run_cli("setup.py", "--yes", "--knowledge", "extended", "--raw", "on", "--raw-auto", "nothere",
                     "--raw-include", "b", code=2)
        self.run_cli("setup.py", "--yes", "--knowledge", "extended", "--raw", "on", "--raw-include", "b", code=2)
        self.turn_on()
        show = lambda: json.loads(self.run_cli("setup.py", "--show").stdout)["raw_auto"]
        self.assertEqual(show()["openmausbot"]["include"], ["bot-kitchen"])
        self.setup_cli("--raw-auto", "openmausbot", "--raw-include", "bot-second")
        self.assertEqual(show()["openmausbot"]["include"], ["bot-kitchen", "bot-second"])
        self.assertTrue(show()["openmausbot"]["since"].startswith("2026-12-20T00:00:00"))
        self.setup_cli("--lang", "简体中文")
        self.assertEqual(len(show()["openmausbot"]["include"]), 2)
        self.setup_cli("--raw-auto", "none")
        self.assertEqual(show(), {})
        self.bots(self.thread(said(1, "一")))
        self.collect()
        self.assertEqual(self.calls(), [])

    def test_a_wrong_start_day_is_refused(self):
        chosen = ("--yes", "--knowledge", "extended", "--raw", "on", "--raw-auto", "openmausbot", "--raw-include", "b")
        for option in ("--raw-since", "--raw-review-since"):
            for day in ("昨天", "2026-13-01", "2999-01-01"):
                self.assertIn(option, self.run_cli("setup.py", *chosen, option, day, code=2).stderr)
            self.run_cli("setup.py", "--yes", option, "2026-12-01", code=2)  # means nothing without --raw-auto


@unittest.skipUnless(os.name == "posix", "requires a POSIX executable fixture")
class Devices(DeviceTest):
    def test_raw_files_reach_the_private_repository_with_the_same_command(self):
        host = self.top / "host.json"
        host.write_text(json.dumps({"bots": [{"id": "bot-kitchen", "name": "厨房", "threads": [
            {"id": "aaaaaaaa-1", "title": "买菜", "messages": [said(1, "买葱")]}]}]}), encoding="utf-8")
        program = self.top / "bin/openmausbot"
        self.put(self.top, "bin/openmausbot", HOST)
        program.chmod(0o700)
        env = {**self.env, "TM_ROOT": str(self.a), "FAKE_HOST": str(host),
               "PATH": f"{program.parent}{os.pathsep}{os.environ.get('PATH', '')}"}

        def run(script, *args):
            r = subprocess.run([sys.executable, "-B", "-I", str(BASE / "tools" / script), *args], cwd=self.a, env=env,
                               capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return r.stdout + r.stderr
        run("setup.py", "--yes", "--knowledge", "extended", "--raw", "on", "--raw-auto", "openmausbot",
            "--raw-include", "bot-kitchen", "--raw-since", "2026-12-20")
        run("context.py", "collect")
        self.assertEqual(self.git(self.a, "status", "--short", "raw/openmausbot", "raw/cursors.json").strip(), "")
        b = self.second()
        self.assertIn("买葱", self.text(b, "raw/openmausbot/2026-12.jsonl"))
        self.assertIn("aaaaaaaa-1", self.text(b, "raw/cursors.json"))
        head = self.git(self.a, "rev-parse", "HEAD")
        run("context.py", "collect")
        self.assertEqual(self.git(self.a, "rev-parse", "HEAD"), head)


if __name__ == "__main__":
    unittest.main()
