import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent / "tools")]
import card_merge  # noqa: E402
from devices import DeviceTest  # noqa: E402

STAMP = "2026-12-26 12:00"


def card(status="active", summary="- 现状：旧", step="旧步骤", decisions="", log="", notes="", at="2026-12-20 10:00", **head):
    result = head.pop("result", None)
    base = {"id": "net-20261220-dns", "title": "排查 DNS", "domain": "net", "owner": "甲", "status": status,
            "next": step, "updated": f"{at} 甲", "kb": "none", "settle": "none"}
    sections = {"摘要": summary, "用户决定": decisions, "注意事项": notes, "日志": log}
    if result:
        sections["结案结果"] = result
    return {**base, **head}, "# " + head.get("title", "排查 DNS"), sections


class MergeCard(unittest.TestCase):
    def merge(self, base, ours, theirs):
        (head, title, sections), reasons = card_merge.merge_card(base, ours, theirs, STAMP)
        return head, sections, reasons

    def test_logs_from_both_sides_stay_in_time_order(self):
        old = "- 2026-12-19 09:00 甲：旧记录\n- 没有时间的旧行"
        head, sections, reasons = self.merge(
            card(log=old),
            card(log=old + "\n- 2026-12-21 09:00 甲：本机一\n  - 子项\n- 2026-12-23 09:00 甲：本机二", at="2026-12-23 09:00"),
            card(log=old + "\n- 2026-12-22 09:00 乙：远端", at="2026-12-22 09:00"))
        self.assertEqual(sections["日志"], old + "\n- 2026-12-21 09:00 甲：本机一\n  - 子项\n- 2026-12-22 09:00 乙：远端\n- 2026-12-23 09:00 甲：本机二")
        self.assertEqual((head["updated"], head["next"], reasons), ("2026-12-23 09:00 甲", "旧步骤", []))
        self.assertNotIn("pending_review", head)

    def test_new_decisions_are_renumbered_with_their_references(self):
        old = "- [1] 2026-12-19 09:00 甲：【原话 · 聊天】用方案一"
        _, sections, _ = self.merge(
            card(decisions=old),
            card(decisions=old + "\n- [2] 2026-12-21 09:00 甲：【原话 · 聊天】本机新决定\n  第二行"
                                 "\n- [3] 2026-12-21 09:05 甲：【原话 · 聊天】改掉上一条 ⟦替代:2⟧"
                                 "\n- [4] 2026-12-21 09:06 甲：【原话 · 聊天】不用方案一 ⟦替代:1⟧"),
            card(decisions=old + "\n- [2] 2026-12-22 09:00 乙：【原话 · 聊天】远端新决定"))
        self.assertEqual(sections["用户决定"].splitlines(), [
            old, "- [2] 2026-12-22 09:00 乙：【原话 · 聊天】远端新决定",
            "- [3] 2026-12-21 09:00 甲：【原话 · 聊天】本机新决定", "  第二行",
            "- [4] 2026-12-21 09:05 甲：【原话 · 聊天】改掉上一条 ⟦替代:3⟧",
            "- [5] 2026-12-21 09:06 甲：【原话 · 聊天】不用方案一 ⟦替代:1⟧"])
        self.assertIn("用户决定 [2]→[3]、[3]→[4]、[4]→[5]", sections["日志"])

    def test_retired_notes_follow_their_new_number(self):
        head, sections, _ = self.merge(
            card(notes="- [1] 2026-12-19 09:00 甲：旧限制"),
            card(notes="- [1] 2026-12-19 09:00 甲：旧限制\n- [2] 2026-12-21 09:00 甲：本机限制", retired="1,2"),
            card(notes="- [1] 2026-12-19 09:00 甲：旧限制\n- [2] 2026-12-22 09:00 乙：远端限制"))
        self.assertEqual(sorted(head["retired"].split(",")), ["1", "3"])
        self.assertIn("- [2] 2026-12-22 09:00 乙：远端限制", sections["注意事项"])

    def test_two_summaries_keep_the_newer_and_ask_for_a_review(self):
        mine = card(summary="- 现状：本机较新", step="本机步骤", at="2026-12-23 09:00")
        other = card(summary="- 现状：远端\n- 阻塞：缺账号", step="远端步骤", at="2026-12-22 09:00")
        for ours, theirs in ((mine, other), (other, mine)):
            head, sections, reasons = self.merge(card(), ours, theirs)
            self.assertEqual((sections["摘要"], head["next"], head["pending_review"]), ("- 现状：本机较新", "本机步骤", "yes"))
            self.assertIn("摘要：- 现状：远端 / - 阻塞：缺账号；下一步：远端步骤", sections["日志"])
            self.assertEqual(reasons, ["两边都改了摘要"])

    def test_a_summary_that_missed_the_other_decision_is_paused(self):
        decision = "- [1] 2026-12-22 09:00 乙：【原话 · 聊天】先买域名"
        summary = card(summary="- 现状：新", step="新步骤", at="2026-12-23 09:00")
        for ours, theirs in ((summary, card(decisions=decision)), (card(decisions=decision), summary)):
            head, sections, reasons = self.merge(card(), ours, theirs)
            self.assertEqual((head["next"], head["pending_review"], sections["用户决定"]), ("新步骤", "yes", decision))
            self.assertEqual(reasons, ["摘要没有包含另一边的新决定"])

    def test_closing_against_new_content_reopens(self):
        done = card("done", step="none", result="已经修好", at="2026-12-23 09:00")
        for change in (dict(decisions="- [1] 2026-12-22 09:00 乙：【原话 · 聊天】再加一个域名"),
                       dict(summary="- 现状：还有一处", step="继续查"), dict(status="waiting", step="等回复")):
            for ours, theirs in ((done, card(**change)), (card(**change), done)):
                with self.subTest(change=change, closed_here=ours is done):
                    head, sections, reasons = self.merge(card(), ours, theirs)
                    self.assertIn(head["status"], ("active", "waiting"))
                    self.assertEqual((head["next"], head["pending_review"]), (change.get("step", "旧步骤"), "yes"))
                    self.assertIn("结论：已经修好", sections["日志"])
                    self.assertNotIn("结案结果", sections)

    def test_closing_against_a_log_line_stays_closed(self):
        done, line = card("done", step="none", result="已经修好", at="2026-12-23 09:00"), "- 2026-12-22 09:00 乙：补一条"
        for ours, theirs in ((done, card(log=line)), (card(log=line), done)):
            head, sections, reasons = self.merge(card(), ours, theirs)
            self.assertEqual((head["status"], head["next"], sections["结案结果"], reasons), ("done", "none", "已经修好", []))
            self.assertIn("补一条", sections["日志"])
            self.assertNotIn("pending_review", head)

    def test_both_closed_never_leaves_an_unfixable_review(self):
        head, sections, _ = self.merge(card(), card("done", step="none", summary="- 现状：甲", result="甲的结论", at="2026-12-23 09:00"),
                                       card("cancelled", step="none", summary="- 现状：乙", result="乙的结论", at="2026-12-22 09:00"))
        self.assertEqual((head["status"], sections["结案结果"]), ("done", "甲的结论"))
        self.assertIn("乙的结论", sections["日志"])
        self.assertNotIn("pending_review", head)

    def test_header_fields(self):
        head, sections, reasons = self.merge(
            card(tags="网络, 旧标签", mentions="2", docs="plan=docs/a/plan.md", resume_status="active"),
            card(tags="网络,本机", mentions="4", docs="plan=docs/a/plan.md; research=docs/a/research.md", owner="丙", at="2026-12-21 09:00"),
            card(tags="网络, 旧标签, 远端", mentions="3", docs="plan=docs/a/plan.md; notes=docs/a/notes.md", kb="dns-guide", at="2026-12-22 09:00"))
        self.assertEqual({t.strip() for t in head["tags"].split(",")}, {"网络", "本机", "远端"})
        self.assertEqual((head["mentions"], head["owner"], head["kb"], reasons), ("5", "丙", "dns-guide", []))
        self.assertEqual(set(head["docs"].split("; ")), {"plan=docs/a/plan.md", "research=docs/a/research.md", "notes=docs/a/notes.md"})
        self.assertNotIn("None", sections["日志"])

    def test_same_card_created_twice_keeps_both(self):
        head, sections, _ = self.merge(None, card(summary="- 甲写的", title="甲题", at="2026-12-21 09:00"),
                                       card(summary="- 乙写的", title="乙题", at="2026-12-22 09:00"))
        self.assertEqual((head["title"], sections["摘要"]), ("乙题", "- 乙写的"))
        self.assertIn("标题：甲题", sections["日志"])
        self.assertIn("- 甲写的", sections["日志"])

    def test_records_and_progress(self):
        row = lambda n: json.dumps({"id": f"omb:{n}", "text": f"第{n}条"}, ensure_ascii=False)
        both = card_merge.merge_records(row(1) + "\n" + row(3) + "\n", row(1) + "\n" + row(2) + "\n")
        self.assertEqual([json.loads(line)["id"] for line in both.splitlines()], ["omb:1", "omb:2", "omb:3"])
        self.assertEqual(card_merge.merge_json({"format": 1, "sources": {"a": {"ts": 5}, "b": {"ts": 1}}},
                                               {"format": 1, "sources": {"a": {"ts": 3}, "c": {"ts": 2}}}),
                         {"format": 1, "sources": {"a": {"ts": 5}, "c": {"ts": 2}, "b": {"ts": 1}}})


class Devices(DeviceTest):
    def test_a_write_reaches_the_other_device_without_a_manual_sync(self):
        first, second = self.new(), self.new("vpn")
        self.second()
        self.tm(self.a, "write", first, "log", "甲设备写的")
        out = self.tm(self.b, "write", second, "log", "乙设备写的")
        self.assertNotIn("还没同步", out)
        self.assertEqual(self.git(self.b, "rev-parse", "HEAD"), self.git(self.b, "ls-remote", "origin", "main").split()[0] + "\n")
        self.assertIn("甲设备写的", self.text(self.b, self.path(first)))
        self.tm(self.a, "sync")
        self.assertIn("乙设备写的", self.text(self.a, self.path(second)))
        self.assertIn("事项 vpn", self.text(self.a, "tasks/net/INDEX.md"))

    def test_same_card_on_two_devices(self):
        tid = self.new()
        self.second()
        for where, name in ((self.a, "甲设备"), (self.b, "乙设备")):
            self.offline(where, "write", tid, "log", name + "日志")
            self.offline(where, "write", tid, "decisions", "--kind", "原话", "--source", "聊天", name + "决定")
        self.tm(self.a, "sync")
        self.assertIn("已自动合并", self.settle())
        body = self.text(self.a, self.path(tid))
        for words in ("甲设备日志", "乙设备日志", "- [1] ", "- [2] "):
            self.assertEqual(body.count(words), 1, words)
        self.assertIn("甲设备决定", body.split("- [2] ")[0])
        self.assertIn("乙设备决定", body.split("- [2] ")[1])

    def test_two_summaries_pause_the_card(self):
        tid = self.new()
        self.second()
        for where, name in ((self.a, "甲设备"), (self.b, "乙设备")):
            self.offline(where, "write", tid, "summary", "--next", name + "步骤", "--expect-version", self.version(where, tid), "- 现状：" + name)
        self.tm(self.a, "sync")
        self.assertIn("请核对", self.settle())
        brief = self.tm(self.b, "brief", tid, "--full")
        self.assertIn("下一步：暂停", brief)
        self.assertIn("甲设备步骤", brief)
        self.assertIn("乙设备步骤", brief)
        self.tm(self.b, "write", tid, "summary", "--next", "统一后的步骤", "--expect-version", self.version(self.b, tid), "- 现状：已核对")
        self.assertIn("下一步：统一后的步骤", self.tm(self.b, "brief", tid))

    def test_closed_here_and_changed_there(self):
        logged, decided = self.new("logged"), self.new("decided")
        self.second()
        for tid in (logged, decided):
            self.offline(self.a, "close", tid, "--done", "--summary", "已经修好", "--expect-version", self.version(self.a, tid))
        self.offline(self.b, "write", logged, "log", "收尾补一条")
        self.offline(self.b, "write", decided, "decisions", "--kind", "原话", "--source", "聊天", "再加一个域名")
        self.offline(self.b, "note", logged, "结案前的留言")
        self.tm(self.b, "sync")
        out = self.tm(self.a, "sync")
        self.assertIn("一边已结案，另一边还有新内容", out)
        self.assertIn("已归档，但还有 1 条没读的留言", out)
        self.settle()
        self.assertIn("收尾补一条", self.text(self.b, self.path(logged, archive=True)))
        self.assertFalse((self.b / self.path(logged)).exists())
        self.assertIn("再加一个域名", self.text(self.b, self.path(decided)))
        self.assertFalse((self.b / self.path(decided, archive=True)).exists())
        note = next((self.a / f"tasks/net/inbox/{logged}").iterdir()).name
        self.tm(self.a, "note", logged, "--ack", note)
        self.assertNotIn("没读的留言", self.tm(self.a, "sync"))

    def test_one_broken_card_does_not_block_the_rest(self):
        bad, good = self.new("bad"), self.new("good")
        self.second()
        for tid in (bad, good):
            self.offline(self.b, "write", tid, "log", "乙设备写的")
            self.tm(self.a, "write", tid, "log", "甲设备写的")
        self.put(self.a, self.path(bad), self.text(self.a, self.path(bad)) + "\n## 摘要\n重复分节\n")
        self.git(self.a, "commit", "-qam", "手工改坏"); self.git(self.a, "push", "-q", "origin", "main")
        out = self.tm(self.b, "sync")
        self.assertIn("有一份格式读不出来", out)
        self.assertIn("乙设备写的", self.text(self.b, self.path(bad)))
        for words in ("甲设备写的", "乙设备写的"):
            self.assertIn(words, self.text(self.b, self.path(good)))
        copy = next((self.b / "docs/sync-conflicts").rglob(bad + ".md"))
        self.assertIn("重复分节", copy.read_text(encoding="utf-8"))
        self.assertIn("docs/sync-conflicts/", self.tm(self.b, "brief", bad))
        self.assertIn(bad, self.git(self.b, "show", "origin/main:tasks/net/INDEX.md"))

    def test_unrelated_files_never_block(self):
        tid = self.new()
        self.put(self.a, "notes.txt", "旧\n")
        self.git(self.a, "add", "-A"); self.git(self.a, "commit", "-qm", "notes"); self.git(self.a, "push", "-q", "origin", "main")
        self.second()
        self.tm(self.a, "write", tid, "log", "甲设备写的")
        self.put(self.b, "notes.txt", "本机没提交的改动\n")
        self.put(self.b, "trial.html", "<p>试验</p>\n")
        out = self.tm(self.b, "sync")
        self.assertIn("甲设备写的", self.text(self.b, self.path(tid)))
        for name in ("notes.txt", "trial.html"):
            self.assertIn(name, out)
        self.assertEqual(self.text(self.b, "notes.txt"), "本机没提交的改动\n")
        self.assertNotIn("trial.html", self.git(self.b, "ls-files"))

    def test_an_unsaved_edit_keeps_its_place_while_cards_still_go_out(self):
        tid = self.new()
        self.put(self.a, "notes.txt", "旧\n")
        self.git(self.a, "add", "-A"); self.git(self.a, "commit", "-qm", "notes"); self.git(self.a, "push", "-q", "origin", "main")
        self.second()
        self.put(self.a, "notes.txt", "甲设备改过\n")
        self.git(self.a, "commit", "-qam", "notes"); self.git(self.a, "push", "-q", "origin", "main")
        for name, other in (("notes.txt", "甲设备改过\n"), ("new.txt", None)):
            with self.subTest(file=name):
                if other is None:
                    self.put(self.a, name, "甲设备新建\n")
                    self.git(self.a, "add", name); self.git(self.a, "commit", "-qm", name); self.tm(self.a, "sync")
                self.put(self.b, name, "乙设备没提交\n")
                out = self.tm(self.b, "write", tid, "log", "乙设备写的 " + name)
                self.assertIn(name, out)
                self.assertIn(name, self.tm(self.b, "sync", code=4))
                self.assertEqual(self.text(self.b, name), "乙设备没提交\n")
                self.tm(self.a, "sync")
                self.assertIn("乙设备写的 " + name, self.text(self.a, self.path(tid)))
                (self.b / name).unlink()
                self.git(self.b, "checkout", "--", name) if other else None
                self.tm(self.b, "sync")
                self.assertEqual(self.text(self.b, name), other or "甲设备新建\n")

    def test_documents_merge_or_keep_both_versions(self):
        tid = self.new()
        doc = f"docs/{tid}/plan.md"
        self.tm(self.a, "doc", tid, "方案")
        self.put(self.a, doc, "标题\n\n一\n\n二\n\n三\n")
        self.tm(self.a, "doc", tid, "方案")
        self.assertEqual(self.git(self.a, "show", "origin/main:" + doc), "标题\n\n一\n\n二\n\n三\n")
        self.second()
        self.put(self.a, doc, "标题\n\n一（甲）\n\n二\n\n三\n")
        self.put(self.b, doc, "标题\n\n一\n\n二\n\n三（乙）\n")
        self.tm(self.a, "sync")
        self.settle()
        self.assertEqual(self.text(self.a, doc), "标题\n\n一（甲）\n\n二\n\n三（乙）\n")
        self.put(self.a, doc, "标题\n\n甲改的\n")
        self.put(self.b, doc, "标题\n\n乙改的\n")
        self.tm(self.a, "sync")
        self.assertIn("改了同一处", self.settle())
        self.assertEqual(self.text(self.b, doc), "标题\n\n甲改的\n")
        copy = next((self.a / "docs/sync-conflicts").rglob("plan.md"))
        self.assertEqual(copy.read_text(encoding="utf-8"), "标题\n\n乙改的\n")
        self.assertIn(copy.relative_to(self.a).as_posix(), self.tm(self.a, "brief", tid))

    def test_a_conflict_on_a_registered_file_reaches_its_card(self):
        tid = self.new()
        self.put(self.a, "notes/dns.md", "旧\n")
        self.tm(self.a, "doc", tid, "记录", "--file", "notes/dns.md")
        self.second()
        for where, words in ((self.a, "甲改的\n"), (self.b, "乙改的\n")):
            self.put(where, "notes/dns.md", words)
            self.tm(where, "sync")
        self.assertIn("notes/dns.md", self.tm(self.b, "brief", tid).split("留言")[1])

    def test_note_and_ack_carry_the_document(self):
        tid = self.new()
        self.tm(self.a, "doc", tid, "调研")
        doc = f"docs/{tid}/research.md"
        for words, args in (("留言时\n", ("note", tid, "看一下")), ("确认时\n", None)):
            self.put(self.a, doc, words)
            args = args or ("note", tid, "--ack", next((self.a / f"tasks/net/inbox/{tid}").iterdir()).name)
            self.tm(self.a, *args)
            self.assertEqual(self.git(self.a, "show", "origin/main:" + doc), words)
        self.put(self.a, doc, "结案时\n")
        self.tm(self.a, "close", tid, "--done", "--expect-version", self.version(self.a, tid))
        self.assertEqual(self.git(self.a, "show", "origin/main:" + doc), "结案时\n")

    def test_sync_sends_loose_documents_but_holds_back_private_ones(self):
        self.new()
        self.put(self.a, "docs/overview.md", "没登记的说明\n")
        self.put(self.a, "docs/image.bin", "x")
        (self.a / "docs/image.bin").write_bytes(b"\xff\xfe\x00")
        self.put(self.a, "docs/secret.md", "password" + "=Zx9kLm2Qw8Rt5Yp\n")
        self.put(self.a, "docs/private.md", "公开\n<private>不公开</private>\n")
        out = self.tm(self.a, "sync")
        files = self.git(self.a, "ls-tree", "-r", "--name-only", "origin/main")
        self.assertIn("docs/overview.md", files)
        for name in ("image.bin", "secret.md", "private.md"):
            self.assertNotIn(name, files)
            self.assertEqual(out.count("docs/" + name), 1, out)
        for name in ("secret.md", "private.md"):
            self.tm(self.a, "sync", "--commit", "docs/" + name, code=2)

    def test_raw_records_join_without_duplicates(self):
        row = lambda n: json.dumps({"id": f"omb:{n}", "text": f"第{n}条", "ts": n}, ensure_ascii=False) + "\n"
        self.put(self.a, "raw/omb/2026-12.jsonl", row(1))
        self.put(self.a, "raw/cursors.json", json.dumps({"format": 1, "sources": {"a": 1}}, indent=2) + "\n")
        self.git(self.a, "add", "-A"); self.git(self.a, "commit", "-qm", "raw"); self.git(self.a, "push", "-q", "origin", "main")
        self.second()
        for where, n in ((self.a, 2), (self.b, 3)):
            self.put(where, "raw/omb/2026-12.jsonl", row(1) + row(n))
            self.put(where, "raw/cursors.json", json.dumps({"format": 1, "sources": {"a": n}}, indent=2) + "\n")
            self.git(where, "commit", "-qam", "raw")
        self.tm(self.a, "sync")
        self.settle()
        self.assertEqual(self.text(self.a, "raw/omb/2026-12.jsonl"), row(1) + row(2) + row(3))
        self.assertEqual(json.loads(self.text(self.a, "raw/cursors.json"))["sources"], {"a": 3})

    def test_deleted_on_one_side_and_edited_on_the_other_is_kept(self):
        self.put(self.a, "docs/old.md", "旧\n")
        self.tm(self.a, "sync")
        self.second()
        self.git(self.a, "rm", "-q", "docs/old.md"); self.git(self.a, "commit", "-qm", "rm")
        self.tm(self.a, "sync")
        self.put(self.b, "docs/old.md", "新内容\n")
        self.assertIn("docs/old.md", self.settle())
        self.assertEqual(self.text(self.a, "docs/old.md"), "新内容\n")

    def test_unrelated_history_is_refused_without_damage(self):
        tid = self.new()
        shutil.rmtree(self.top / "origin.git")
        self.git(self.top, "init", "-q", "--bare", "-b", "main", "origin.git")
        self.git(self.top, "clone", "-q", "origin.git", "c")
        self.put(self.top / "c", "README.md", "别的仓库\n")
        self.git(self.top / "c", "add", "-A"); self.git(self.top / "c", "commit", "-qm", "other")
        self.git(self.top / "c", "push", "-q", "origin", "HEAD:main")
        self.assertIn("没有共同的历史", self.tm(self.a, "sync", code=4))
        self.assertIn(tid, self.tm(self.a, "find", "事项"))
        self.assertEqual(self.git(self.a, "status", "--porcelain"), "")
        self.assertEqual(self.git(self.a, "ls-remote", "origin", "main").split()[0], self.git(self.top / "c", "rev-parse", "HEAD").strip())

    def test_offline_keeps_the_card_and_says_so(self):
        tid = self.new()
        self.assertIn("还没同步", self.offline(self.a, "write", tid, "log", "离线写的"))
        self.assertIn("离线写的", self.text(self.a, self.path(tid)))
        self.tm(self.a, "sync")
        self.assertIn("离线写的", self.git(self.a, "show", "origin/main:" + self.path(tid)))


if __name__ == "__main__":
    unittest.main()
