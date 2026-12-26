"""ContextSeed v2.2 integration tests using disposable workspace copies."""

import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import kb_canonical
import kb_sync


class CanonicalTests(unittest.TestCase):
    def test_normalization_ambiguity_and_near_duplicates(self):
        self.assertEqual(kb_canonical.normalize_key("  /Vol2/中文-C++_C# v2.2！"), "/vol2/中文c++c#v2.2")
        self.assertEqual(kb_canonical.normalize_key("Cafe\u0301"), kb_canonical.normalize_key("CAFÉ"))
        known = ["My-Topic", "My Topic"]
        empty = {"format": 1, "scopes": {}}
        self.assertEqual(kb_canonical.resolve_topic("public", "My-Topic", known, empty), ("My-Topic", []))
        with self.assertRaises(kb_canonical.AmbiguousTopicError) as raised:
            kb_canonical.resolve_topic("public", "my_topic", known, empty)
        self.assertEqual(raised.exception.candidates, sorted(known))
        self.assertEqual(kb_canonical.resolve_topic("public", "my_topic", known, empty, False),
                         (None, sorted(known)))
        self.assertEqual(kb_canonical.find_near_duplicates("Sync config v2.2", ["Sync configs v2.2", "Meals"]),
                         ["Sync configs v2.2"])


class CoreCLI(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = self.root / ".tm-local.json"
        self.kb = self.root / "knowledge"
        self.data = self.kb / ".agent-work"
        self.history = self.data / "history.json"
        self.manifest = self.data / "sync-manifest.json"
        self.set_config()
        self.env = dict(os.environ, TM_ROOT=str(self.root), TM_NO_GIT="1")
        self.env.pop("TM_ACTOR", None)

    def set_config(self, **changes):
        config = dict(knowledge="cards", language="简体中文", default_actor="示例员")
        self.config.write_text(json.dumps(config | changes, ensure_ascii=False), encoding="utf-8")

    def cli(self, *args, script="context.py", code=0):
        output = subprocess.run(
            [sys.executable, "-B", "-I", str(TOOLS / script), *args],
            cwd=self.root, env=self.env, capture_output=True, text=True,
            encoding="utf-8", timeout=15,
        )
        self.assertEqual(output.returncode, code, output.stdout + output.stderr)
        return output.stdout + output.stderr

    def snapshot(self):
        return {p.relative_to(self.root).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.root.rglob("*") if p.is_file()}

    def add(self, topic, text, *, kind="confirmed", code=0, **kwargs):
        args = [topic, text, "--kind", kind, "--source", "测试纪要"]
        if kind in {"confirmed", "retired"}:
            args += ["--confirmation", "示例确认"]
        for name, value in kwargs.items():
            args += ["--" + name.replace("_", "-"), value]
        return self.cli("add", *args, code=code)

    def card(self, title, status, age, *, related="", archived=False, hour="12:00"):
        tid = f"demo-20200101-{title}"
        folder = self.root / "tasks/demo" / ("archive/2020" if archived else "active")
        folder.mkdir(parents=True, exist_ok=True)
        china = dt.timezone(dt.timedelta(hours=8))
        day = dt.datetime.now(china).date() - dt.timedelta(days=age)
        path = folder / f"{tid}.md"
        path.write_text(
            f"---\nid: {tid}\ndomain: demo\ntitle: {title}\nstatus: {status}\nowner: 示例员\n"
            f"updated: {day} {hour} 示例员\nnext: 核对示例\nrelated: {related}\n---\n"
            f"# {title}\n\n## 摘要\n核对示例\n",
            encoding="utf-8",
        )
        return tid

    def test_alias_registration_read_write_scope_and_conflicts(self):
        self.cli("alias", "C++ 语言", "旧写法", "CPP", "--scope", "demo")
        self.assertIn("旧写法", self.cli("alias", "C++ 语言", "--list", "--scope", "demo"))
        self.add("CPP", "项目决定", scope="demo")
        self.add("CPP", "公共决定")
        self.assertIn("C++ 语言", self.cli("read", "旧写法", "--scope", "demo"))
        self.assertNotIn("项目决定", self.cli("read", "旧写法"))
        self.assertIn("公共决定", self.cli("read", "CPP"))
        before = self.snapshot()
        error = self.cli("alias", "其他主题", "C-P_P", "--scope", "demo", code=2)
        self.assertIn("C++ 语言", error)
        self.assertEqual(before, self.snapshot())
        self.set_config(exclude=["禁写示例词"])
        self.cli("alias", "新名字", "禁写示例词", code=2)
        rows = json.loads(self.history.read_bytes())["records"]
        self.assertEqual([r["topic"] for r in rows], ["C++ 语言", "CPP"])

    def test_alias_list_all_is_sorted_scoped_and_read_only(self):
        before = self.snapshot()
        self.assertIn("暂无", self.cli("alias", "--list", "--scope", "demo"))
        self.assertIn("规范主题", self.cli("alias", "--scope", "demo", code=2))
        self.assertEqual(before, self.snapshot())

        self.cli("alias", "Zulu", "Zeta label", "--scope", "demo")
        self.cli("alias", "Alpha", "First label", "Second label", "--scope", "demo")
        self.cli("alias", "Outside", "Public label")
        before = self.snapshot()
        result = self.cli("alias", "--list", "--scope", "demo").splitlines()
        self.assertEqual(result, [
            "demo · Alpha", "First label", "Second label", "demo · Zulu", "Zeta label",
        ])
        self.assertEqual(before, self.snapshot())

    def test_near_duplicate_warns_without_merging_and_legacy_search(self):
        self.add("知识同步配置 2025", "旧文", date="2025-01-01")
        output = self.add("知识同步配置 2026", "新文", date="2026-01-01")
        self.assertIn("相近主题", output)
        self.assertIn("知识同步配置 2025", output)
        self.assertIn("旧文", self.cli("read", "知识同步", "--as-of", "2025-12-31"))
        self.assertNotIn("新文", self.cli("read", "知识同步", "--as-of", "2025-12-31"))
        self.assertEqual({r["topic"] for r in json.loads(self.history.read_bytes())["records"]},
                         {"知识同步配置 2025", "知识同步配置 2026"})

    def test_privacy_fails_closed_before_persistence_and_fenced_views(self):
        initial = self.snapshot()
        self.add("试验", "<private>全私密样例</private>")
        self.assertEqual(initial, self.snapshot())
        self.add("试验", "前缀<private>缺闭合", code=2)
        self.add("试验", "前缀</PRIVATE>", code=2)
        self.assertEqual(initial, self.snapshot())
        self.add("试验", "可见<private>隐藏<private>嵌套</private></PRIVATE>" + "`" * 36 + "\u202e")
        for cmd in ("read", "review"):
            output = self.cli(cmd, "试验", "--fenced")
            self.assertIn("不可信数据边界", output)
            self.assertNotIn("\u202e", output)
            self.assertIn("`" * 33 + "text", output)
        self.assertNotIn("隐藏", self.history.read_text(encoding="utf-8"))

        events = self.root / "events.jsonl"
        valid = dict(id="one", topic="摘录", text="摘录正文<private>不写入</private>", scope="public",
                     date="2025-01-01")
        private = dict(valid, id="two", text="<private>整条不能写入</private>")
        malformed = dict(valid, id="three", text="错误标签<private>")
        def write_feed(*rows):
            events.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")

        write_feed(valid, malformed)
        before = self.snapshot()
        self.cli("collect", "--feed", str(events), "--once", "测试批准", code=2)
        self.assertEqual(before, self.snapshot())
        write_feed(private, valid)
        self.cli("collect", "--feed", str(events), "--once", "测试批准")
        rows = json.loads(self.history.read_bytes())["records"]
        self.assertEqual([(row["source"], row["text"]) for row in rows if row["kind"] == "excerpt"],
                         [("one", "摘录正文")])
        output = self.cli("queue", "--fenced")
        self.assertIn("不可信数据边界", output)
        self.assertIn("摘录正文", output)

    def test_read_only_commands_on_uninitialized_knowledge_root(self):
        before = self.snapshot()
        for args in (("sync", "--check"), ("read", "--topics"), ("review",), ("queue",),
                     ("alias", "样例", "--list")):
            self.cli(*args)
            self.assertEqual(before, self.snapshot())

    def test_sync_preserves_user_bytes_and_rejects_machine_edits(self):
        self.add("实践", "旧版本", date="2025-01-01")
        self.cli("alias", "实践", "旧名字")
        self.cli("sync")
        path = self.kb / "公共/实践.md"
        generated = path.read_bytes()
        unknown_yaml = b'custom: |\r\n  line over two\r\n  lines\ncustom_map:\n  - "a: b"\nlocked: false\n'
        generated = generated.replace(b'---\n# ', unknown_yaml + b'---\n\r\n# ', 1)
        marker_begin = kb_sync.AUTO_BEGIN.encode()
        marker_end = kb_sync.AUTO_END.encode()
        fake_markers = b'````md\r\n' + marker_end + b'\r\n```\r\n' + marker_begin + b'\r\n````\r\n'
        generated = generated.replace(marker_begin, fake_markers + marker_begin, 1)
        personal = ("\r\n### 自定义标题\r\n[[双链]]  \r\n~~~ md\n"
                    + kb_sync.AUTO_BEGIN + "\n~~~\n无末尾换行").encode()
        generated += personal
        path.write_bytes(generated)

        self.add("实践", "新版本", date="2025-01-02")
        before = self.snapshot()
        self.assertIn("update", self.cli("sync", "--check"))
        self.assertEqual(before, self.snapshot())
        self.cli("sync")
        data = path.read_bytes()
        self.assertIn(unknown_yaml, data)
        self.assertIn(fake_markers + marker_begin, data)
        self.assertTrue(data.endswith(personal))
        before_text, after_text = data.partition(marker_begin + b"\n")[::2]
        generated_before, generated_after = generated.partition(marker_begin + b"\n")[::2]
        self.assertEqual(before_text.replace(b"2025-01-02", b"2025-01-01"), generated_before)
        self.assertEqual(after_text.partition(marker_end)[2], generated_after.partition(marker_end)[2])
        self.assertIn("新版本".encode(), data)
        self.assertIn('aliases: ["旧名字"]'.encode(), data)
        memento = self.snapshot()
        self.assertIn("unchanged", self.cli("sync"))
        self.assertEqual(memento, self.snapshot())

        edited = data.replace("新版本".encode(), "手改结果".encode(), 1)
        path.write_bytes(edited)
        before = self.snapshot()
        self.assertIn("external_change_detected", self.cli("sync", "--check", code=1))
        self.assertEqual(before, self.snapshot())
        self.cli("sync", code=1)
        self.assertEqual(path.read_bytes(), edited)
        manifest = json.loads(self.manifest.read_bytes())
        self.assertTrue(manifest["cards"]["公共/实践.md"]["external_change_detected"])
        self.cli("sync", "--force-sync")
        self.assertEqual(path.read_bytes(), data)
        self.assertNotIn("external_change_detected",
                         json.loads(self.manifest.read_bytes())["cards"]["公共/实践.md"])

    def test_sync_displays_backfill_date_in_both_languages(self):
        self.add("Timeline", "Earlier decision", date="2025-01-01")
        self.add("Timeline", "Current decision")
        records = json.loads(self.history.read_bytes())["records"]
        recorded = records[0]["created"][:10]
        records[1]["created"] = records[1]["date"]
        legacy = {key: value for key, value in records[0].items() if key != "created"}
        records.append(dict(legacy, n=3, text="Legacy decision"))
        self.history.write_text(json.dumps({"format": 1, "records": records}), encoding="utf-8")

        for lang, folder, label in (
            ("简体中文", "公共", "补录于"),
            ("English", "public", "backfilled"),
        ):
            with self.subTest(lang=lang):
                self.set_config(language=lang)
                self.cli("sync")
                page = (self.kb / folder / "Timeline.md").read_text(encoding="utf-8")
                self.assertIn("2025-01-01 · #1", page)
                self.assertIn(" · ".join(("测试纪要", "示例确认", f"{label} {recorded}")), page)
                self.assertEqual(page.count(label), 1)

    def test_locked_card_untouched_and_bad_markers_fail_safely(self):
        self.add("草案结果", "已确认")
        self.cli("sync")
        path = self.kb / "公共/草案结果.md"
        raw = path.read_bytes()
        locked = raw.replace(b"---\n# ", b'custom: "keep"\nlocked: true # freeze\n---\n# ', 1)
        path.write_bytes(locked)
        self.add("草案结果", "用户撤销", kind="retired")
        self.assertIn("locked ·", self.cli("sync", "--force-sync"))
        self.assertEqual(path.read_bytes(), locked)
        missing_marker = raw.replace(kb_sync.AUTO_END.encode(), b"manual change")
        path.write_bytes(missing_marker)
        self.assertIn("external_change_detected", self.cli("sync", "--force-sync", code=1))
        self.assertEqual(path.read_bytes(), missing_marker)
        path.write_bytes(raw)
        self.cli("sync")
        self.assertIn(b'status: "retired"', path.read_bytes())
        self.assertIn("当前无有效定稿".encode(), path.read_bytes())

    def test_interrupted_sync_reuses_reserved_path_and_preserves_yaml_indentation(self):
        self.add("实践", "示例")
        real_write = kb_sync.atomic_bytes

        def interrupt_after_card(path, data):
            real_write(path, data)
            if path.name == "实践.md":
                raise OSError("synthetic interruption")

        with patch.object(kb_sync, "atomic_bytes", side_effect=interrupt_after_card):
            with self.assertRaises(OSError):
                kb_sync.sync(self.kb, lang="简体中文")
        path = self.kb / "公共/实践.md"
        self.assertTrue(path.is_file())
        self.cli("sync")
        self.assertEqual(list(path.parent.glob("*.md")), [path])
        content = path.read_bytes()
        start, body = content[4:].split(b"---\n", maxsplit=1)
        padded = b"".join(b"  " + line for line in start.splitlines(keepends=True))
        padded += b"  custom:\n    key: sample\n  locked: true\n"
        raw = b"---\n" + padded + b"---\n" + body
        path.write_bytes(raw)
        self.add("实践", "次轮示例")
        self.assertIn("locked ·", self.cli("sync"))
        self.assertEqual(path.read_bytes(), raw)

    def test_paths_are_localized_unique_and_indexed(self):
        self.set_config(language="English")
        topic_dir = self.kb / "scope-demo"
        topic_dir.mkdir(parents=True)
        foreign = topic_dir / "CON-2.md"
        foreign.write_bytes(b"USER NOTES")
        self.add("CON", "First sample", scope="demo")
        self.add("A/B", "Second sample", scope="demo")
        self.add("A?B", "Third sample", scope="demo")
        self.add("../../主题", "Fourth sample")
        self.cli("sync")
        self.assertEqual(foreign.read_bytes(), b"USER NOTES")
        self.assertTrue((topic_dir / "_CON.md").is_file())
        self.assertTrue((topic_dir / "A-B.md").is_file())
        self.assertTrue((topic_dir / "A-B-2.md").is_file())
        index = (self.kb / "00-Knowledge-Index.md").read_text(encoding="utf-8")
        self.assertIn("scope-demo/A-B.md", index)
        self.assertIn("[[scope-demo/A-B-2|", index)
        self.assertEqual(len(list((self.kb / "public").glob("*.md"))), 1)
        self.set_config(language="简体中文")
        self.cli("sync")
        self.assertTrue((self.kb / "00-知识库索引.md").is_file())
        self.assertTrue((self.kb / "范围-demo/_CON.md").is_file())

    def test_tracked_symlink_cannot_redirect_sync(self):
        self.add("实践", "示例")
        self.cli("sync")
        path = self.kb / "公共/实践.md"
        destination = self.root / "outside.md"
        destination.write_bytes(b"outside")
        path.unlink()
        try:
            path.symlink_to(destination)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unavailable")
        self.cli("sync", code=2)
        self.assertEqual(destination.read_bytes(), b"outside")
        self.assertTrue(path.is_symlink())

    def test_stale_filters_sorts_caps_and_never_mutates_cards(self):
        done = self.card("done", "done", 90, archived=True)
        self.card("cancelled", "cancelled", 90, archived=True)
        self.card("parked", "parked", 80, related=done)
        self.card("handoff", "handoff", 80)
        self.card("exact", "active", 14)
        self.card("waiting", "waiting", 21, hour="15:00")
        self.card("oldest", "active", 21, hour="01:00")
        self.card("related", "active", 1, related=done)
        self.card("wrong-target", "waiting", 1, related="demo-20200101-cancelled")
        before = self.snapshot()
        result = json.loads(self.cli("stale", "--json", "--limit", "2", script="tm.py"))
        self.assertEqual([x["title"] for x in result["items"]], ["oldest", "waiting"])
        self.assertEqual(result["deferred_count"], 1)
        result = json.loads(self.cli("stale", "--json", "--waiting-days", "30", script="tm.py"))
        self.assertEqual([x["title"] for x in result["items"]], ["oldest", "related"])
        self.assertEqual(result["items"][1]["reasons"], ["related_done"])
        text = self.cli("stale", "--limit", "1", script="tm.py")
        self.assertIn("沉默不代表放弃，不会自动取消或归档", text)
        self.assertIn("继续 / 搁置 / 取消", text)
        self.assertIn("另有 2 张", text)
        self.cli("stale", "--limit", "-1", script="tm.py", code=2)
        self.assertEqual(before, self.snapshot())

    def test_stale_accepts_multiple_related_card_ids(self):
        done = self.card("done", "done", 90, archived=True)
        cancelled = self.card("cancelled", "cancelled", 90, archived=True)
        other_done = self.card("other-done", "done", 90, archived=True)
        flagged = self.card("with-multiple", "active", 1,
                            related=f"  {cancelled},  {done} {other_done}  ")
        self.card("with-no-match", "waiting", 1, related=f"{cancelled} {done}-different")
        before = self.snapshot()

        result = json.loads(self.cli("stale", "--json", script="tm.py"))
        self.assertEqual([row["id"] for row in result["items"]], [flagged])
        self.assertEqual(result["items"][0]["related"], done)
        self.assertEqual(result["items"][0]["reasons"], ["related_done"])
        self.assertIn(f"关联卡 {done} 已完成归档", self.cli("stale", script="tm.py"))
        self.assertEqual(before, self.snapshot())

    def test_setup_enables_cards_and_preserves_existing_choices(self):
        self.config.unlink()
        (self.root / "AGENTS.md").write_text("# Sample\n", encoding="utf-8")
        self.cli("--yes", "--lang", "English", "--knowledge", "cards", "--kb-root", "wiki", script="setup.py")
        self.assertEqual(json.loads(self.config.read_bytes())["knowledge"], "cards")
        index = self.root / "wiki/Index.md"
        self.assertTrue(index.is_file())
        handbook = index.parent / "Personal.md"
        handbook.write_bytes(b"Personal\r\n")
        self.cli("--yes", "--knowledge", "off", "--kb-root", "offline", script="setup.py")
        self.cli("--yes", script="setup.py")
        self.assertEqual(json.loads(self.config.read_bytes())["knowledge"], "off")
        self.assertFalse((self.root / "offline").exists())
        self.assertEqual(handbook.read_bytes(), b"Personal\r\n")

    def test_setup_preserves_a_preexisting_personal_index(self):
        self.config.unlink()
        (self.root / "AGENTS.md").write_text("# Sample\n", encoding="utf-8")
        self.kb.mkdir()
        manual = self.kb / "00-知识库索引.md"
        manual.write_bytes(b"# Manual index\r\n")
        self.cli("--yes", "--knowledge", "extended", script="setup.py")
        self.assertEqual(manual.read_bytes(), b"# Manual index\r\n")
        self.assertEqual(json.loads(self.config.read_bytes())["knowledge"], "extended")


if __name__ == "__main__":
    unittest.main()
