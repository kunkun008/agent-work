"""Sanitized reproductions of issues found while rehearsing a v2.2 migration."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


TOOLS = Path(__file__).resolve().parents[1] / "tools"


class DryRunRegressions(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.kb = self.root / "knowledge"
        self.data = self.kb / ".agent-work"
        self.env = dict(os.environ, TM_ROOT=str(self.root), TM_NO_GIT="1")
        self.env.pop("TM_ACTOR", None)
        self.put(".tm-local.json", json.dumps({
            "knowledge": "cards", "language": "zh", "default_actor": "Example Actor",
        }))

    def put(self, filename, text):
        path = self.root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def command(self, script, *args):
        return [sys.executable, "-B", "-I", str(TOOLS / script), *args]

    def cli(self, *args, script="context.py", code=0):
        result = subprocess.run(self.command(script, *args), cwd=self.root, env=self.env,
                                capture_output=True, encoding="utf-8", timeout=15)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout

    def snapshot(self, directory):
        return {path.relative_to(directory): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in directory.rglob("*") if path.is_file()}

    def history(self):
        return json.loads((self.data / "history.json").read_bytes())

    def manifest(self):
        return json.loads((self.data / "sync-manifest.json").read_bytes())["cards"]

    def add(self, topic, text, scope="public"):
        self.cli("add", topic, text, "--kind", "confirmed", "--source", "Example notes",
                 "--confirmation", "Example approval", "--scope", scope)

    def layout(self):
        self.put("knowledge/首页.md", "# 首页\n\n[[项目/项目]]\n")
        self.put("knowledge/项目/项目.md", "# 项目\n\n[[项目/示例短页]]\n")
        self.put("knowledge/项目/示例短页.md",
                 "---\nsummary: 示例摘要\nstatus: active\nupdated: 2025-01-02\n---\n\n"
                 "# 示例短页\n\n正文\n\n[[档案/档案-人工细节]]\n")
        self.put("knowledge/档案/档案-人工细节.md", "# 人工细节\n\n人工资料。\n")
        self.cli("lint", "--write")

    def card(self, slug, *, updated="2025-01-02", archived=False, summary="示例摘要"):
        tid = f"demo-20250101-{slug}"
        folder = "archive/2025" if archived else "active"
        path = self.put(f"tasks/demo/{folder}/{tid}.md",
                        f"---\nid: {tid}\ndomain: demo\ntitle: {slug}\nstatus: open\n"
                        f"updated: {updated} 10:00\nnext: 核对示例\n---\n\n"
                        f"# {slug}\n\n## 摘要\n{summary}\n")
        return tid, path

    def test_short_page_sync_preserves_originals_and_uses_existing_catalog(self):
        self.layout()
        original = self.snapshot(self.kb)
        self.add("新主题", "示例定稿", scope="demo")
        changes = self.cli("sync")
        self.assertIn("create · 档案/档案-新主题.md", changes)
        after = self.snapshot(self.kb)
        for path, state in original.items():
            self.assertEqual(after[path], state, path)
        self.assertFalse((self.kb / "范围-demo").exists())
        self.assertFalse((self.kb / "00-知识库索引.md").exists())
        relative, = self.manifest()
        archive = self.kb / relative
        body = archive.read_text(encoding="utf-8")
        for label in ('type: "archive"', 'summary: "示例定稿"', 'status: "confirmed"',
                      "updated:", "aliases: []"):
            self.assertIn(label, body)
        self.assertIn("0 个必须修", self.cli("lint"))
        self.assertEqual(after, self.snapshot(self.kb))
        self.assertIn("0 个必须修", self.cli("lint", "--write"))
        refreshed = self.snapshot(self.kb)
        changed = [path.as_posix() for path in after if after[path] != refreshed[path]]
        self.assertEqual(changed, ["目录.md"])
        self.assertIn("[[档案/档案-新主题|档案-新主题]]", (self.kb / "目录.md").read_text())
        self.assertIn("0 个必须修", self.cli("lint"))
        self.put("knowledge/档案/未链接的人工档案.md", "# 人工档案\n")
        self.assertIn("档案没有正文页连到", self.cli("lint", code=1))

    def test_lint_flags_and_read_only_stale_catalog(self):
        self.put("knowledge/Start.md", "# Start\n\n[[Details/Note]]\n")
        self.put("knowledge/Details/Note.md", "# Note\n")
        flags = ("--home", "Start.md", "--index", "Catalog.md", "--archive", "Details")
        before = self.snapshot(self.root)
        self.assertIn("目录页已过期", self.cli("lint", *flags, code=1))
        self.assertEqual(before, self.snapshot(self.root))
        self.assertIn("0 个必须修", self.cli("lint", *flags, "--write"))
        self.assertTrue((self.kb / "Catalog.md").is_file())
        self.assertFalse((self.kb / "目录.md").exists())
        self.assertIn("0 个必须修", self.cli("lint", *flags))

    def test_append_preserves_full_decision_and_effective_dates(self):
        topic = "样例配置"
        approval = ("--kind", "confirmed", "--source", "Sample source",
                    "--confirmation", "Sample approval", "--scope", "demo")
        self.cli("add", topic, "蓝色面板。", *approval, "--date", "2025-01-01")
        args = ("add", topic, "备用支架", *approval, "--date", "2025-02-01", "--append")
        self.assertIn("已新增 #2", self.cli(*args))
        self.assertIn("已存在 #2", self.cli(*args))
        _, appended = self.history()["records"]
        merged = "蓝色面板；备用支架"
        self.assertEqual((appended["text"], appended["mode"], appended["delta"]),
                         (merged, "append", "备用支架"))
        current = self.cli("read", topic, "--scope", "demo")
        self.assertIn(merged, current.splitlines())
        historical = self.cli("read", topic, "--scope", "demo", "--as-of", "2025-01-31")
        self.assertIn("蓝色面板。", historical.splitlines())
        self.assertNotIn("备用支架", historical)
        self.assertIn(merged, self.cli("read", topic, "--scope", "demo", "--as-of",
                                       "2025-02-01").splitlines())
        self.assertIn("append", self.cli("read", topic, "--scope", "demo", "--history"))
        self.cli("sync")
        page, = self.manifest()
        body = (self.kb / page).read_text(encoding="utf-8")
        self.assertIn(merged, body.splitlines())
        self.assertIn("confirmed · append", body)

        warning = self.cli("add", topic, "绿色面板", *approval, "--date", "2025-03-01")
        self.assertTrue(warning.startswith("已新增 #3\n提示：该主题原有当前定稿已由新定稿替代"))
        self.assertIn("--append", warning)
        backfill = self.cli("add", topic, "备用螺丝", *approval, "--date", "2025-01-10",
                            "--append")
        self.assertIn("已新增 #4", backfill)
        historical = self.cli("read", topic, "--scope", "demo", "--as-of", "2025-01-10")
        self.assertIn("蓝色面板；备用螺丝", historical.splitlines())
        self.assertIn("绿色面板", self.cli("read", topic, "--scope", "demo").splitlines())

    def test_append_requires_confirmed_kind_and_active_predecessor_in_scope(self):
        approval = ("--source", "Sample source", "--confirmation", "Sample approval")
        self.cli("add", "样例", "原选项", *approval, "--kind", "confirmed",
                 "--date", "2025-01-02")
        self.cli("add", "样例", "停用", *approval, "--kind", "retired",
                 "--date", "2025-02-01")
        before = self.history()
        for topic, kind, flags in (
            ("其他主题", "confirmed", ()),
            ("样例", "confirmed", ("--scope", "demo")),
            ("样例", "confirmed", ("--date", "2025-01-01")),
            ("样例", "confirmed", ()),
            ("样例", "draft", ()),
            ("样例", "observation", ()),
            ("样例", "retired", ()),
        ):
            with self.subTest(topic=topic, kind=kind, flags=flags):
                self.cli("add", topic, "新增选项", *approval, "--kind", kind,
                         "--append", *flags, code=2)
                self.assertEqual(self.history(), before)

    def test_sync_reports_archive_backlinks_only_after_writing(self):
        self.layout()
        target = "档案/档案-收纳.md"
        references = {
            "设备/甲.md": "[[档案-收纳]]",
            "设备/乙.md": "[[档案/档案-收纳#来源|档案详情]]",
            "设备/丙.md": "[详情](../档案/档案-收纳.md#来源)",
        }
        short_pages = {relative: self.put(f"knowledge/{relative}", reference + "\n")
                       for relative, reference in references.items()}
        self.put("knowledge/设备/说明.md", '`[[档案-收纳]]` [外部](https://example.invalid/档案-收纳.md)\n')
        self.put("knowledge/设备/.草稿.md", "[[档案-收纳]]\n")
        self.put("knowledge/档案/另一份.md", "[[档案-收纳]]\n")
        original = {relative: path.read_bytes() for relative, path in short_pages.items()}
        self.add("收纳", "样例配置")
        self.assertNotIn("请核对关联短页", self.cli("sync", "--check"))
        self.assertFalse((self.kb / target).exists())
        expected = "提示：已更新 " + target + "，请核对关联短页是否需要同步："
        expected += "、".join(sorted(short_pages))
        self.assertIn(expected, self.cli("sync").splitlines())
        self.add("收纳", "样例配置更新")
        output = self.cli("sync").splitlines()
        self.assertIn("update · " + target, output)
        self.assertIn(expected, output)
        self.assertNotIn("请核对关联短页", self.cli("sync"))
        for relative, path in short_pages.items():
            self.assertEqual(path.read_bytes(), original[relative])

    def test_sync_lint_and_note_complete_together(self):
        self.layout()
        catalog = self.kb / "目录.md"
        before = catalog.read_bytes()
        note = self.put("knowledge/更新记录.md", "# 更新记录\r\n\r\n旧记录")
        self.add("样例目录", "样例定稿")
        output = self.cli("sync", "--lint", "--note", "已更新样例<private>隐藏示例</private>")
        self.assertIn("create · 档案/档案-样例目录.md", output)
        self.assertIn("0 个必须修", output)
        self.assertNotEqual(catalog.read_bytes(), before)
        self.assertIn("[[档案/档案-样例目录|档案-样例目录]]", catalog.read_text())
        self.assertRegex(note.read_bytes().decode(),
                         r"\A# 更新记录\r\n\r\n旧记录\r\n- \d{4}-\d{2}-\d{2}：已更新样例\r\n\Z")
        self.assertIn("0 个必须修", self.cli("lint"))

    def test_sync_rejects_invalid_note_and_check_options_before_any_write(self):
        self.layout()
        self.put("knowledge/更新记录.md", "# 更新记录\n")
        self.add("待同步示例", "样例定稿")
        before = self.snapshot(self.root)
        for options in (
            ("--note", "示例<private>未闭合"),
            ("--note", "示例</private>"),
            ("--note", "<private>整行示例</private>"),
            ("--note", "示例\n另一行"),
            ("--note", "示例\u2028"),
            ("--note", "Bearer " + "Synthetic" * 2),
            ("--check", "--lint"),
            ("--check", "--note", "示例"),
        ):
            with self.subTest(options=options):
                self.cli("sync", *options, code=2)
                self.assertEqual(self.snapshot(self.root), before)

    def test_sync_note_rejects_symlink_and_lint_reports_required_fixes(self):
        self.layout()
        self.add("待同步示例", "样例定稿")
        original = self.put("other.md", "# 外部示例\n")
        note = self.kb / "更新记录.md"
        try:
            note.symlink_to(original)
        except (OSError, NotImplementedError):
            self.skipTest("symlink unavailable")
        before = self.snapshot(self.root)
        self.cli("sync", "--note", "样例说明", code=2)
        self.assertTrue(note.is_symlink())
        self.assertEqual(self.snapshot(self.root), before)
        note.unlink()
        self.put("knowledge/档案/孤立示例.md", "# 孤立示例\n")
        output = self.cli("sync", "--lint", "--note", "样例说明", code=1)
        self.assertIn("档案没有正文页连到", output)
        self.assertFalse(note.exists())

    def test_sync_conflict_skips_lint_and_note(self):
        self.layout()
        self.add("样例冲突", "初始配置")
        self.cli("sync")
        archive = self.kb / "档案/档案-样例冲突.md"
        archive.write_bytes(archive.read_bytes().replace("初始配置".encode(), "手工修改".encode()))
        note = self.put("knowledge/更新记录.md", "# 更新记录\n")
        catalog = self.put("knowledge/目录.md", "# 待重建目录\n")
        output = self.cli("sync", "--lint", "--note", "样例说明", code=1)
        self.assertIn("external_change_detected", output)
        self.assertEqual(note.read_bytes(), "# 更新记录\n".encode())
        self.assertEqual(catalog.read_bytes(), "# 待重建目录\n".encode())

    def test_sync_skips_lint_for_non_short_page_layout(self):
        self.add("样例", "示例配置")
        output = self.cli("sync", "--lint", "--note", "样例说明")
        self.assertIn("已跳过 --lint", output)
        self.assertIn("create · 公共/样例.md", output)
        self.assertFalse((self.kb / "更新记录.md").exists())

    def test_follows_moved_managed_card_and_preserves_manual_content(self):
        self.layout()
        self.add("移动示例", "旧定稿", scope="demo")
        self.cli("sync")
        old, = self.manifest()
        moved = self.kb / "项目/用户改名.md"
        (self.kb / old).rename(moved)
        moved.write_bytes(moved.read_bytes() + b"\nHuman notes.\n")
        old_path_reused = self.put(f"knowledge/{old}", "# 人工占用旧地址\n")
        self.add("移动示例", "新定稿", scope="demo")
        self.assertIn("update · 项目/用户改名.md", self.cli("sync"))
        self.assertEqual(list(self.manifest()), ["项目/用户改名.md"])
        updated = moved.read_text(encoding="utf-8")
        self.assertIn("新定稿", updated.split("<!-- CONTEXTSEED:AUTO:END -->")[0])
        self.assertTrue(updated.endswith("Human notes.\n"))
        self.assertEqual(old_path_reused.read_text(), "# 人工占用旧地址\n")
        self.assertNotIn("create", self.cli("sync"))

    def test_moved_edited_auto_block_keeps_checksum_conflict(self):
        self.layout()
        self.add("档案迁移", "旧定稿")
        self.cli("sync")
        old, = self.manifest()
        moved = self.kb / "档案/用户移动的档案.md"
        (self.kb / old).rename(moved)
        changed = moved.read_text().replace("\n旧定稿\n", "\n手改自动区\n")
        moved.write_text(changed, encoding="utf-8")
        report = self.cli("sync", code=1)
        self.assertIn("external_change_detected · 档案/用户移动的档案.md", report)
        self.assertEqual(moved.read_text(), changed)
        self.assertFalse((self.kb / old).exists())
        self.assertEqual(list(self.manifest()), ["档案/用户移动的档案.md"])

    def test_adopts_manual_sentinels_and_refuses_duplicate_matches(self):
        self.layout()
        path = self.put("knowledge/项目/人工卡.md",
                        "---\nscope: demo  # note\ntopic: '示例 #8'\ncustom: keep\n---\n"
                        "# 人工卡\n<!-- CONTEXTSEED:AUTO:BEGIN -->\n旧区块\n"
                        "<!-- CONTEXTSEED:AUTO:END -->\n人工文字\n")
        original = path.read_bytes()
        self.add("示例 #8", "已确认", scope="demo")
        self.cli("sync")
        after = path.read_bytes()
        self.assertEqual(after.split(b"<!-- CONTEXTSEED:AUTO:BEGIN -->")[0],
                         original.split(b"<!-- CONTEXTSEED:AUTO:BEGIN -->")[0])
        self.assertTrue(after.endswith("人工文字\n".encode()))
        self.assertIn("已确认".encode(), after)
        self.assertEqual(list(self.manifest()), ["项目/人工卡.md"])
        self.put("knowledge/档案/重复.md", after.decode())
        self.add("示例 #8", "下一条确认", scope="demo")
        self.assertIn("external_change_detected", self.cli("sync", code=1))
        self.assertEqual(path.read_bytes(), after)

    def test_baseline_keeps_history_out_and_collects_only_new_revisions(self):
        _, original = self.card("old")
        self.card("archived", archived=True)
        self.assertIn("已核对基线任务卡 2", self.cli("collect", "--baseline"))
        history = self.history()
        self.assertEqual(history["records"], [])
        self.assertEqual(len(history["task_baseline"]), 2)
        self.assertTrue(all(len(digest) == 64 for digest in history["task_baseline"].values()))
        self.assertEqual(self.cli("queue"), "没有待核对的内容。\n")
        self.assertEqual(self.cli("queue", "--fenced"), "没有待核对的内容。\n")
        self.assertIn("新增候选 0", self.cli("collect"))
        self.card("new")
        original.write_text(original.read_text() + "\n正文补充\n", encoding="utf-8")
        self.assertIn("新增候选 2", self.cli("collect"))
        self.assertEqual({row["topic"] for row in self.history()["records"]}, {"old", "new"})
        self.assertIn("新增候选 0", self.cli("collect"))
        self.assertEqual(self.cli("queue", "--limit", "0"), "")
        self.assertEqual(self.cli("queue", "--limit", "1").count("卡片候选"), 1)
        self.cli("queue", "--limit", "-1", code=2)

    def test_active_since_filter_inclusive_and_preserves_filtered_revisions(self):
        self.card("active-old", updated="2025-01-01")
        self.card("active-boundary", updated="2025-01-02")
        self.card("active-new", updated="2025-01-03")
        self.card("archived-new", updated="2025-01-03", archived=True)
        self.cli("collect", "--baseline", "--active-only", "--since", "2025-01-02")
        keys = self.history()["task_baseline"]
        self.assertEqual(set(keys), {"demo-20250101-active-boundary", "demo-20250101-active-new"})
        self.assertIn("新增候选 0", self.cli("collect", "--active-only", "--since", "2025-01-02"))
        self.assertIn("新增候选 1", self.cli("collect", "--active-only"))
        self.assertIn("新增候选 1", self.cli("collect", "--since", "2025-01-03"))
        self.assertEqual({row["topic"] for row in self.history()["records"]},
                         {"active-old", "archived-new"})
        self.cli("collect", "--since", "2025-02-30", code=2)

    def test_both_clis_exit_cleanly_when_downstream_closes_large_output(self):
        tid, _ = self.card("large", summary="Synthetic long summary. " * 8000)
        self.cli("collect")
        for script, args in (("context.py", ["queue"]), ("tm.py", ["brief", tid])):
            with self.subTest(script=script):
                with subprocess.Popen(self.command(script, *args), env=self.env, cwd=self.root,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                    self.assertTrue(process.stdout.readline())
                    process.stdout.close()
                    self.assertEqual(process.wait(timeout=15), 0)
                    self.assertEqual(process.stderr.read(), b"")
        # Also exercise a broken pipe first encountered during stdout's final flush.
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        try:
            result = subprocess.run(self.command("context.py", "queue", "--limit", "0", "--help"),
                                    cwd=self.root, env=self.env, stdout=write_fd,
                                    stderr=subprocess.PIPE, timeout=15)
        finally:
            os.close(write_fd)
        self.assertEqual((result.returncode, result.stderr), (0, b""))

    def test_markdown_literals_preserve_wildcards_versions_and_anchors(self):
        literal = "范围 192.0.2.*，版本 v2.2.4，记录 id#123"
        self.add("标点示例", literal)
        self.add("结构示例", "# 标题 [伪链接](ref) \x60\x60\x60 <b> %%文本%%")
        self.add("列表示例", "1. 普通编号")
        self.cli("sync")
        self.assertIn(literal, (self.kb / "公共/标点示例.md").read_text())
        page = (self.kb / "公共/结构示例.md").read_text()
        self.assertIn(r"\# 标题 \[伪链接\](ref)", page)
        self.assertIn("\\`" * 3, page)
        self.assertIn(r"\<b\> \%\%文本\%\%", page)
        self.assertIn(r"1\. 普通编号", (self.kb / "公共/列表示例.md").read_text())

    def test_feed_supports_legacy_extended_and_append_only_retries(self):
        legacy = dict(id="legacy", topic="示例", text="第一行\n第二行", scope="demo", date="2025-01-02")
        extended = dict(legacy, id="new", speaker="user", thread="thread-7<private>hidden</private>",
                        ts="2025-01-02T12:00:00+08:00", source_app="Synthetic App")
        feed = self.put("raw/feed.jsonl", "\n".join(json.dumps(row) for row in (legacy, extended)) + "\n")
        command = ("collect", "--feed", str(feed), "--once", "Example consent")
        self.assertIn("新增候选 2", self.cli(*command))
        self.assertIn("新增候选 0", self.cli(*command))
        queue = self.cli("queue")
        for detail in ("speaker=user", "source_app=Synthetic App", "thread=thread-7",
                       "ts=2025-01-02T12:00:00+08:00", "第一行\n第二行"):
            self.assertIn(detail, queue)
        self.assertNotIn("hidden", queue)
        with feed.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(dict(extended, id="append", speaker="assistant")) + "\n")
        self.assertIn("新增候选 1", self.cli(*command))
        self.assertIn("新增候选 0", self.cli(*command))
        self.assertEqual(len(self.history()["records"]), 3)

    def test_invalid_feed_metadata_fails_closed_before_any_write(self):
        good = dict(id="okay", topic="Topic", text="Example", scope="demo", date="2025-01-02")
        for field, value in (("speaker", 2), ("thread", "a\nb"), ("ts", "a\tb"),
                             ("source_app", "app<private>hidden"), ("unknown", "value")):
            with self.subTest(field=field):
                feed = self.put("raw/feed.jsonl", json.dumps(good) + "\n"
                                + json.dumps(dict(good, id="bad", **{field: value})))
                before = self.snapshot(self.root)
                self.cli("collect", "--feed", str(feed), "--once", "Example consent", code=2)
                self.assertEqual(before, self.snapshot(self.root))

    def test_setup_ignores_default_and_custom_writer_locks_without_ignoring_raw(self):
        self.put("AGENTS.md", "# Example\n")
        self.put(".gitignore", "*.bak\n")
        custom = "Demo [Knowledge]"
        self.cli("--yes", "--knowledge", "cards", "--kb-root", custom, script="setup.py")
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, timeout=10)
        for path in ("knowledge/.agent-work/writer.lock",
                     custom + "/.agent-work/writer.lock", "example.bak"):
            result = subprocess.run(["git", "check-ignore", "-q", "--", path],
                                    cwd=self.root, timeout=10)
            self.assertEqual(result.returncode, 0, path)
        raw_check = subprocess.run(["git", "check-ignore", "-q", "--", "raw/events.jsonl"],
                                   cwd=self.root, timeout=10)
        self.assertNotEqual(raw_check.returncode, 0, "raw/events.jsonl should not be ignored by default")
        before = (self.root / ".gitignore").read_bytes()
        self.cli("--yes", script="setup.py")
        self.assertEqual((self.root / ".gitignore").read_bytes(), before)
        bundled = (TOOLS.parent / ".gitignore").read_text().splitlines()
        self.assertIn("/knowledge/.agent-work/writer.lock", bundled)
        self.assertNotIn("/raw/", bundled)
