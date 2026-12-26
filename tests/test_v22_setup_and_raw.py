import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    import pty
except ImportError:
    pty = None

BASE = Path(__file__).resolve().parent.parent
LANGUAGE_LINE = (
    '- **语言约定**：一律使用 **简体中文** 回复用户并编写任务卡标题与正文'
    '（可通过 `tools/setup.py --lang "<任意语言>"` 随时修改）。目录名、文件名、卡号与元数据键名保持英文 ASCII，知识库里给本人看的页面除外，用本人的语言起名。'
)


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.kb = self.root / "knowledge"
        self.write("AGENTS.md", "# 示例入口\n\n" + LANGUAGE_LINE + "\n")
        self.env = dict(os.environ, TM_ROOT=str(self.root), TM_NO_GIT="1", TM_ACTOR="示例执行员")

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())
        return target

    def run_cli(self, script, *args, code=0, stdin=None, env=None):
        if "/" not in script:
            script = "tools/" + script
        result = subprocess.run([sys.executable, "-B", "-I", str(BASE / script), *args],
                                cwd=self.root, env=env or self.env, capture_output=True,
                                encoding="utf-8", timeout=15, stdin=stdin)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def setup_cli(self, *args):
        return self.run_cli("setup.py", "--yes", *args)

    def snapshot(self):
        return {p.relative_to(self.root): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.root.rglob("*") if p.is_file()}

    def new_card(self, slug, *args):
        card = f"demo-20261220-{slug}"
        self.run_cli("tm.py", "new", "--id", card, "--title", "示例事项", "--next", "核对样例", *args)
        return card


class SetupExtensions(WorkspaceTest):
    def assert_layout(self, lang, home, index, changelog, pending, about, communication, archive):
        self.setup_cli("--knowledge", "cards", "--lang", lang)
        overview = "全局速览.md" if home.startswith("首页") or index == "目录.md" else "Overview.md"
        expected = {home, index, changelog, pending, overview, "AGENTS.md", about, archive, ".agent-work"}
        self.assertEqual({p.name for p in self.kb.iterdir()}, expected)
        self.assertTrue((self.kb / about / communication).is_file())
        self.assertTrue((self.kb / archive).is_dir())
        status = self.run_cli("kb_lint.py", str(self.kb))
        self.assertIn("0 个必须修", status.stdout)
        entry = self.root / "AGENTS.md"
        self.assertEqual(entry.read_bytes().count(f"knowledge/{index}".encode()), 1)
        self.assertEqual(entry.read_bytes().count(f"knowledge/{overview}".encode()), 1)
        self.assertIn(f"[[{overview[:-3]}]]", (self.kb / index).read_text(encoding="utf-8"))
        for name in ("CLAUDE.md", "GEMINI.md"):
            self.assertEqual(entry.read_bytes(), (self.root / name).read_bytes())
        before = entry.read_bytes()
        self.setup_cli()
        self.assertEqual(entry.read_bytes(), before)
        self.assertFalse((self.kb / ".obsidian").exists())
        self.assertFalse((self.root / "raw").exists())

    def test_chinese_layout(self):
        self.assert_layout("简体中文", "首页.md", "目录.md", "更新记录.md", "待定.md",
                           "关于我", "沟通习惯.md", "档案")

    def test_english_layout(self):
        self.assert_layout("English", "Home.md", "Index.md", "Changelog.md", "Pending.md",
                           "About", "Communication.md", "Archive")

    def test_default_off_keeps_entry_and_ignores_opt_in_modifiers(self):
        before = (self.root / "AGENTS.md").read_bytes()
        self.setup_cli("--obsidian", "--baseline-existing")
        self.assertFalse(self.kb.exists())
        self.assertFalse((self.root / "raw").exists())
        self.assertEqual((self.root / "AGENTS.md").read_bytes(), before)
        summary = json.loads(self.run_cli("setup.py", "--show").stdout)
        self.assertEqual(summary["knowledge"], "off")
        self.assertEqual(summary["review_cadence"], "session")

    def test_show_reports_core_choices_without_writing(self):
        before = self.snapshot()
        show = json.loads(self.run_cli("setup.py", "--show").stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(show["configured"])
        self.assertEqual(show["ask_before_setup"], ["knowledge", "raw", "entry_scope"])
        self.assertEqual(show["raw"], "off")
        result = self.setup_cli("--knowledge", "off", "--raw", "on", "--entry-scope", "local")
        self.assertNotIn("如果还没问过用户", result.stdout)
        show = json.loads(self.run_cli("setup.py", "--show").stdout)
        self.assertTrue(show["configured"])
        self.assertEqual(show["ask_before_setup"], [])
        self.assertEqual((show["entry_scope"], show["attached_entries"]), ("local", []))
        self.assertEqual(show["raw"], "on")
        self.assertEqual(show["knowledge"], "off")

    def test_raw_on_with_knowledge_off_preserves_cursor_and_does_not_create_knowledge(self):
        self.setup_cli("--knowledge", "off", "--raw", "on")
        cursor = self.root / "raw/cursors.json"
        self.assertEqual(json.loads(cursor.read_bytes()), {"format": 1, "sources": {}})
        self.assertNotIn("/raw/", (self.root / ".gitignore").read_text().splitlines())
        self.assertFalse(self.kb.exists())
        cursor.write_text('{"format":1,"sources":{"example":{}}}', encoding="utf-8")
        before = cursor.read_bytes()
        self.setup_cli("--knowledge", "cards")
        self.assertEqual(cursor.read_bytes(), before)
        self.assertEqual(json.loads(self.run_cli("setup.py", "--show").stdout)["raw"], "on")
        self.setup_cli("--raw", "off")
        self.assertEqual(cursor.read_bytes(), before)
        self.assertEqual(json.loads(self.run_cli("setup.py", "--show").stdout)["raw"], "off")

    def test_raw_off_overrides_extended_and_survives_reconfiguration(self):
        self.setup_cli("--knowledge", "extended", "--raw", "off")
        self.assertTrue(self.kb.exists())
        self.assertFalse((self.root / "raw").exists())
        self.setup_cli("--knowledge", "extended")
        self.assertFalse((self.root / "raw").exists())
        self.assertEqual(json.loads(self.run_cli("setup.py", "--show").stdout)["raw"], "off")

    def test_preserves_existing_pages_catalog_and_entry(self):
        originals = {
            "knowledge/首页.md": "# 自用首页\r\n\r\n原有内容。\r\n",
            "knowledge/目录.md": "# 自用目录\r\n",
            "knowledge/其他资料.md": "示例内容\n",
            "knowledge/关于我/沟通习惯.md": "保留这行\r\n",
        }
        entry = self.root / "AGENTS.md"
        with entry.open("a", encoding="utf-8") as stream:
            stream.write("- 本机个人知识库在 `knowledge/`。\n")
        before = entry.read_bytes()
        for path, body in originals.items():
            self.write(path, body)
        self.setup_cli("--knowledge", "cards", "--lang", "简体中文")
        for path, body in originals.items():
            self.assertEqual((self.root / path).read_bytes(), body.encode())
        self.assertEqual(entry.read_bytes(), before)
        self.assertTrue((self.kb / "待定.md").is_file())

    def test_baseline_then_collect_new_changes(self):
        self.setup_cli()
        card = self.new_card("early")
        self.setup_cli("--knowledge", "cards", "--baseline-existing")
        state = json.loads((self.kb / ".agent-work/history.json").read_bytes())
        self.assertEqual(set(state["task_baseline"]), {card})
        self.assertEqual(state["records"], [])
        self.assertIn("新增候选 0", self.run_cli("context.py", "collect").stdout)
        self.new_card("later")
        self.assertIn("新增候选 1", self.run_cli("context.py", "collect").stdout)

    def test_extended_graph_preferences_and_cursor_are_idempotent(self):
        graph = self.write("knowledge/.obsidian/graph.json",
                           '{"search":"old","colorGroups":[{"query":"sample"}],"custom":17}')
        plugin = self.write("knowledge/.obsidian/community-plugins.json", '["sample"]')
        self.setup_cli("--knowledge", "extended", "--raw-source", "openmausbot",
                       "--raw-source", "claude-code", "--raw-exclude", "test-bot",
                       "--review-cadence", "weekly", "--obsidian")
        cfg = json.loads((self.root / ".tm-local.json").read_bytes())
        show = json.loads(self.run_cli("setup.py", "--show").stdout)
        for key, value in {"raw_sources": ["openmausbot", "claude-code"],
                           "raw_exclude": ["test-bot"], "review_cadence": "weekly"}.items():
            self.assertEqual(cfg[key], value)
            self.assertEqual(show[key], value)
        cursor = self.root / "raw/cursors.json"
        self.assertEqual(cfg["raw"], "on")
        self.assertEqual(show["raw"], "on")
        self.assertEqual(json.loads(cursor.read_bytes()), {"format": 1, "sources": {}})
        self.assertNotIn("/raw/", (self.root / ".gitignore").read_text().splitlines())
        options = json.loads(graph.read_bytes())
        self.assertTrue(options["hideUnresolved"])
        for name in ("档案/", "Archive/", "AGENTS", "目录", "Index", "更新记录", "Changelog", "待定", "Pending"):
            self.assertIn(name, options["search"])
        self.assertEqual(options["colorGroups"], [{"query": "sample"}])
        self.assertEqual(options["custom"], 17)
        self.assertEqual(plugin.read_bytes(), b'["sample"]')
        cursor.write_bytes(b'{"format":1,"sources":{"synthetic":{"last_since_ms":100}}}')
        before = (cursor.read_bytes(), graph.read_bytes())
        self.setup_cli()
        self.assertEqual((cursor.read_bytes(), graph.read_bytes()), before)

    def test_invalid_identifiers_and_symlink_graph_rejected(self):
        suspect = "ghp_" + "x" * 24
        before = self.snapshot()
        for invalid in ("../sample", suspect):
            result = self.run_cli("setup.py", "--yes", "--knowledge", "extended",
                                  "--raw-source", invalid, code=2)
            self.assertNotIn(invalid, result.stderr)
            self.assertEqual(self.snapshot(), before)
        target = self.write("outside-graph.json", '{"untouched":true}')
        link = self.kb / ".obsidian"
        self.kb.mkdir()
        try:
            link.symlink_to(target.parent, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks unavailable")
        self.run_cli("setup.py", "--yes", "--knowledge", "cards", "--obsidian", code=2)
        self.assertEqual(target.read_bytes(), b'{"untouched":true}')
        self.assertFalse((self.root / "graph.json").exists())

    @unittest.skipUnless(pty, "needs a POSIX terminal")
    def test_english_interaction_off_to_cards_prompts_for_baseline(self):
        self.new_card("old")
        master, slave = pty.openpty()
        try:
            os.write(master, b"\n\n2\n1\n\n\n\n")
            result = self.run_cli("setup.py", "--lang", "English", stdin=slave)
        finally:
            os.close(master)
            os.close(slave)
        for phrase in ("Language for replies", "Default local author", "maintain a long-term knowledge base",
                       "Choose 1, 2 or 3", "Raw archive [", "nine-field JSONL schema",
                       "Entry scope", "Baseline existing task cards", "First task title"):
            self.assertIn(phrase, result.stdout)
        self.assertIn("新增候选 0", self.run_cli("context.py", "collect").stdout)


class ExternalEntry(WorkspaceTest):
    START = b"<!-- contextseed:entry:start -->"
    END = b"<!-- contextseed:entry:end -->"

    def setUp(self):
        super().setUp()
        self.setup_cli("--knowledge", "off", "--raw", "off", "--entry-scope", "local")

    def show(self):
        return json.loads(self.run_cli("setup.py", "--show").stdout)

    def test_append_update_and_remove_preserve_original_bytes(self):
        target = self.write("project/AGENTS.md", "")
        for original in (b"rules\r\n\r\nother\r\n", b"rules\r\nlast line",
                         b"first line", b"\xef\xbb\xbf", b""):
            with self.subTest(original=original):
                target.write_bytes(original)
                self.run_cli("setup.py", "--attach-entry", str(target))
                attached = target.read_bytes()
                self.assertTrue(attached.startswith(original))
                self.assertEqual(attached.count(self.START), 1)
                self.assertIn("发消息、发邮件、改配置、定方案".encode(), attached)
                self.assertIn((self.root.resolve() / "AGENTS.md").as_posix().encode(), attached)
                self.assertIn(b"/tools/tm.py", attached)
                self.assertIn(b"/tools/context.py", attached)
                before = self.snapshot()
                self.run_cli("setup.py", "--attach-entry", str(target))
                self.assertEqual(self.snapshot(), before)
                self.run_cli("setup.py", "--remove-entry", str(target))
                self.assertEqual(target.read_bytes(), original)
                before = self.snapshot()
                result = self.run_cli("setup.py", "--remove-entry", str(target))
                self.assertIn("未发现受管标记块", result.stdout)
                self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.show()["attached_entries"], [])

    def test_update_after_move_and_language_change_keeps_both_sides(self):
        prefix = b"# User rules\r\n\r\n"
        suffix = b"\r\n# More user rules\nno final newline"
        target = self.write("project/AGENTS.md", prefix.decode())
        self.run_cli("setup.py", "--attach-entry", str(target))
        old = target.read_bytes()
        target.write_bytes(old + suffix)
        moved = self.root / "moved sample"
        moved.mkdir()
        (moved / "AGENTS.md").write_bytes((self.root / "AGENTS.md").read_bytes())
        moved_env = dict(self.env, TM_ROOT=str(moved))
        self.run_cli("setup.py", "--yes", "--knowledge", "off", "--raw", "off", env=moved_env)
        self.run_cli("setup.py", "--attach-entry", str(target), "--lang", "English", env=moved_env)
        updated = target.read_bytes()
        self.assertTrue(updated.startswith(prefix + self.START + b"\r\n"))
        self.assertTrue(updated.endswith(self.END + b"\r\n" + suffix))
        self.assertIn(b"**Check before acting, never from memory**", updated)
        self.assertIn(f'python3 "{moved.resolve().as_posix()}/tools/tm.py"'.encode(), updated)
        self.assertNotEqual(updated, old + suffix)
        self.assertEqual(updated.count(self.START), 1)
        self.run_cli("setup.py", "--remove-entry", str(target))
        self.assertEqual(target.read_bytes(), prefix + suffix)

    def test_missing_files_and_repeatable_targets(self):
        folder = self.root / "client"
        folder.mkdir()
        files = [str(folder / name) for name in ("AGENTS.md", "CLAUDE.md")]
        missing = str(folder / "missing" / "GEMINI.md")
        before = self.snapshot()
        self.run_cli("setup.py", "--remove-entry", missing)
        self.run_cli("setup.py", "--attach-entry", missing, code=2)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(Path(missing).parent.exists())
        self.run_cli("setup.py", "--attach-entry", files[0], "--attach-entry", files[1],
                     "--attach-entry", files[0], "--lang", "English")
        for value in files:
            self.assertEqual(Path(value).read_bytes().count(self.START), 1)
        self.run_cli("setup.py", "--remove-entry", files[0], "--remove-entry", files[1])
        for value in files:
            self.assertEqual(Path(value).read_bytes(), b"")

    def test_rejects_incomplete_duplicate_or_misplaced_markers_as_a_batch(self):
        good = self.write("good.md", "Original rule\n")
        bad = self.write("bad.md", "")
        start, end = self.START + b"\n", self.END + b"\n"
        for content in (start, end, start + start + end, start + end + end,
                        end + start, b"inline " + start + end):
            bad.write_bytes(content)
            before = self.snapshot()
            for operation in ("--attach-entry", "--remove-entry"):
                with self.subTest(content=content, operation=operation):
                    self.run_cli("setup.py", operation, str(good), operation, str(bad), code=2)
                    self.assertEqual(self.snapshot(), before)

    def test_rejects_self_targets_and_unrelated_options(self):
        target = self.write("project/note.md", "Original rule\n")
        before = self.snapshot()
        for operation in ("--attach-entry", "--remove-entry"):
            for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
                with self.subTest(operation=operation, name=name):
                    self.run_cli("setup.py", operation, str(target.parent / ".." / name), code=2)
                    self.assertEqual(self.snapshot(), before)
        for conflicting in (("--remove-entry", str(target)), ("--yes",),
                            ("--first-domain", "misc"), ("--first-slug", "first-task"),
                            ("--first-next", "梳理第一步"), ("--role", "absent"), ("--show",), ("--verify",),
                            ("--mode", "roles"), ("--change-defaults",), ("--print-entry",),
                            ("--knowledge", "off"), ("--raw", "off"), ("--clean-demo",)):
            with self.subTest(conflicting=conflicting):
                self.run_cli("setup.py", "--attach-entry", str(target), *conflicting, code=2)
                self.assertEqual(self.snapshot(), before)

    def test_rejects_file_and_ancestor_symlinks_including_dangling_targets(self):
        target = self.write("real/rules.md", "Original rule\n")
        link = self.root / "file-link.md"
        dangling = self.root / "dangling.md"
        linked_parent = self.root / "directory-link"
        try:
            link.symlink_to(target)
            dangling.symlink_to(self.root / "absent.md")
            linked_parent.symlink_to(target.parent, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks unavailable")
        before = self.snapshot()
        for operation in ("--attach-entry", "--remove-entry"):
            for path in (link, dangling, linked_parent / target.name, linked_parent / "new.md",
                         linked_parent / ".." / "new.md"):
                with self.subTest(operation=operation, path=path):
                    self.run_cli("setup.py", operation, str(path), code=2)
                    self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / "absent.md").exists())

    def test_absolute_cli_paths_keep_an_unrelated_git_project_untouched(self):
        library = self.root / "ContextSeed sample"
        business = self.root / "unrelated project"
        business.mkdir()
        shutil.copytree(BASE / "tools", library / "tools", ignore=shutil.ignore_patterns("__pycache__"))
        (library / "AGENTS.md").write_text("# 示例库入口\n\n" + LANGUAGE_LINE + "\n", encoding="utf-8")
        entry = self.write("unrelated project/AGENTS.md", "# Business rules\r\n")
        self.write("unrelated project/asset.txt", "Synthetic project asset\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("TM_", "GIT_"))}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME="Example", GIT_AUTHOR_EMAIL="example@example.invalid",
                   GIT_COMMITTER_NAME="Example", GIT_COMMITTER_EMAIL="example@example.invalid")

        def run(cwd, *command):
            result = subprocess.run(command, cwd=cwd, env=env, capture_output=True,
                                    encoding="utf-8", timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result.stdout

        for repo in (library, business):
            run(repo, "git", "init", "-q")
            run(repo, "git", "add", "--all")
            run(repo, "git", "commit", "-qm", "Initial synthetic files")

        def git_state(repo):
            return (run(repo, "git", "rev-parse", "HEAD"),
                    run(repo, "git", "status", "--porcelain=v1", "--untracked-files=all"))

        def business_files():
            return {p.relative_to(business): p.read_bytes() for p in business.rglob("*")
                    if p.is_file() and ".git" not in p.relative_to(business).parts}

        def cli(script, *args):
            return run(business, sys.executable, "-B", "-I", str(library / "tools" / script), *args)

        original_git, original_files = git_state(business), business_files()
        self.assertEqual(original_git[1], "")
        cli("setup.py", "--yes", "--knowledge", "cards", "--raw", "off")
        self.assertEqual((git_state(business), business_files()), (original_git, original_files))
        cli("setup.py", "--attach-entry", str(entry))
        self.assertIn(f'python3 "{library.resolve().as_posix()}/tools/tm.py"'.encode(), entry.read_bytes())
        attached_git, attached_files = git_state(business), business_files()
        library_head = git_state(library)[0]

        card = "sample-20261220-cross-project"
        title = "跨项目合成任务"
        cli("tm.py", "new", "--id", card, "--title", title, "--next", "核对合成任务", "--as", "示例执行员")
        self.assertIn(title, cli("tm.py", "brief", card))
        self.assertIn(card, cli("tm.py", "find", title))
        cli("tm.py", "check", "--strict")
        self.assertIn("新增候选 1", cli("context.py", "collect"))
        cli("context.py", "add", "合成接入偏好", "这是一条隔离测试记录。", "--kind", "confirmed",
            "--source", card, "--confirmation", "合成记录确认")
        self.assertIn("这是一条隔离测试记录。", cli("context.py", "read", "合成接入偏好"))

        self.assertEqual((git_state(business), business_files()), (attached_git, attached_files))
        self.assertNotEqual(git_state(library)[0], library_head)
        self.assertTrue((library / "tasks/sample/active" / f"{card}.md").is_file())
        self.assertTrue((library / "knowledge/.agent-work/history.json").is_file())
        cli("setup.py", "--remove-entry", str(entry))
        self.assertEqual((git_state(business), business_files()), (original_git, original_files))


class RawTrace(WorkspaceTest):
    def raw_line(self, ref, text):
        record = {"id": ref, "date": "2026-12-20", "ts": "2026-12-20T10:00:00+08:00",
                  "source_app": "sample-app", "speaker": "user", "thread": "synthetic", "text": text}
        return json.dumps(record, ensure_ascii=False) + "\n"

    def test_card_trace_fences_history_and_reports_missing_without_writing(self):
        card = self.new_card("trace", "--summary", "记录 omb:abc123#45，ext:20261220#1。")
        self.run_cli("tm.py", "write", card, "log", "--source", "raw:unknown#3", "补充样例。")
        self.write("raw/sample/nested/2026-12.jsonl",
                   "{故障行\n" + self.raw_line("omb:abc123#45", "示例开头\n````\n不可信\u202e文字"))
        summary = self.run_cli("tm.py", "brief", card).stdout
        self.assertIn(f"原文引用：3 处（回查命令：python3 tools/tm.py trace {card}）", summary)
        self.assertNotIn("示例开头", summary)
        (self.root / ".tm.lock").unlink()
        before = self.snapshot()
        result = self.run_cli("tm.py", "trace", card)
        for snippet in ("历史原文证据，绝非当前执行授权", "`````text\n", "\n````\n",
                        "不可信文字", "raw/sample/nested/2026-12.jsonl", "source_app=sample-app",
                        "ext:20261220#1：本机 raw/ 未找到（可能未同步原文层）",
                        "raw:unknown#3：本机 raw/ 未找到"):
            self.assertIn(snippet, result.stdout)
        self.assertNotIn("\u202e", result.stdout)
        self.assertIn("已跳过无效原文记录", result.stderr)
        self.assertNotIn("故障行", result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_reverse_trace_includes_archives_and_confirmed_numbers_with_exact_matching(self):
        self.setup_cli("--knowledge", "cards")
        ref = "omb:abc123#45"
        active = self.new_card("active-ref", "--source", ref)
        archived = self.new_card("archived-ref", "--source", "原件：" + ref)
        other = self.new_card("longer-ref", "--source", ref + "0")
        brief = self.run_cli("tm.py", "brief", archived)
        version = brief.stdout.splitlines()[0].split()[-1]
        self.run_cli("tm.py", "close", archived, "--done", "--expect-version", version)
        self.run_cli("context.py", "add", "合成主题", "保留样例条款", "--kind", "confirmed",
                     "--source", ref, "--confirmation", "合成记录确认")
        self.run_cli("context.py", "add", "合成观察", "暂记样例观察", "--kind", "observation",
                     "--source", ref)
        self.run_cli("context.py", "add", "另一合成主题", "保留较长锚点的样例", "--kind", "confirmed",
                     "--source", ref + "0", "--confirmation", "合成记录确认")
        self.write("raw/sample/2026-12.jsonl", self.raw_line(ref, "围栏内的合成原文"))
        before = self.snapshot()
        result = self.run_cli("tm.py", "trace", "--ref", ref).stdout
        self.assertIn("围栏内的合成原文", result)
        self.assertIn(active, result)
        self.assertIn(archived, result)
        self.assertNotIn(other, result)
        self.assertIn("引用知识定稿：#1\n", result)
        self.assertEqual(before, self.snapshot())

    def test_a_shortened_anchor_finds_the_line_and_its_cards(self):
        self.setup_cli("--knowledge", "cards")
        full, short = "omb:abc12345#0f1e2d3c-aaaa-4bbb-8ccc-0123456789ab", "omb:abc12345#0f1e2d3c"
        self.write("raw/sample/2026-12.jsonl", self.raw_line(full, "提问的卡片") + self.raw_line(full + "-answer", "选了第二个")
                   + self.raw_line("omb:abc12345#456", "另一条"))
        long_form, short_form = self.new_card("long-form", "--source", full), self.new_card("short-form", "--summary", f"见 {short}。")
        for ref in (short, full):
            out = self.run_cli("tm.py", "trace", "--ref", ref, "--context", "0").stdout
            self.assertIn("提问的卡片", out)
            self.assertNotIn("未找到", out)
            self.assertIn(long_form, out)
            self.assertIn(short_form, out)
        self.assertIn("选了第二个", self.run_cli("tm.py", "trace", "--ref", short, "--context", "0").stdout)
        self.assertIn("提问的卡片", self.run_cli("tm.py", "trace", short_form).stdout)
        self.assertIn("本机 raw/ 未找到", self.run_cli("tm.py", "trace", "--ref", "omb:abc12345#45").stdout)
        self.write("raw/sample/2026-11.jsonl", "".join(self.raw_line(f"{short}-{n}", "同头") for n in range(3)))
        self.assertIn("写得太短，对得上 5 条", self.run_cli("tm.py", "trace", "--ref", short).stdout)

    def test_long_neighbours_are_shortened_but_the_line_asked_for_is_whole(self):
        def message(number, text):
            row = json.loads(self.raw_line(f"omb:sample01#{number}", text))
            return json.dumps(row | {"ts": f"2026-12-20T10:0{number}:00+08:00"}, ensure_ascii=False) + "\n"
        self.write("raw/sample/a.jsonl", message(1, "开头" + "铺垫" * 2000 + "要刷浅绿色吗？") + message(2, "好" + "字" * 4000 + "完"))
        out = self.run_cli("tm.py", "trace", "--ref", "omb:sample01#2").stdout
        self.assertIn("要刷浅绿色吗？", out)
        self.assertIn("trace --ref omb:sample01#1 --context 0", out)
        self.assertLess(out.count("铺垫"), 600)
        self.assertIn("好" + "字" * 4000 + "完", out)
        self.assertEqual(self.run_cli("tm.py", "trace", "--ref", "omb:sample01#1", "--context", "0").stdout.count("铺垫"), 2000)

    def test_explicit_anchors_do_not_match_device_names_or_url_schemes(self):
        sys.path.insert(0, str(BASE))
        try:
            from tools import raw_ref
        finally:
            sys.path.pop(0)
        ordinary = ("micro:bit localhost:8080 L:textllama https://example.com "
                    "http:item#1 https:item#1 file:page#1 mailto:sample@example.com#1 "
                    "ftp:item#1 ssh:item#1 git:item#1 openmausbot:item#1")
        self.assertEqual(raw_ref.extract_refs(ordinary), [])
        card = self.new_card("non-anchor", "--summary", ordinary)
        self.assertNotIn("原文引用", self.run_cli("tm.py", "brief", card).stdout)
        known = "离线摘录七号"
        anchors = " omb:abc12345#12 自定义（" + known + "）， PROVIDER:thread#7， Claude:source。"
        self.assertEqual(set(raw_ref.extract_refs(ordinary + anchors, [known])),
                         {"omb:abc12345#12", known, "PROVIDER:thread#7", "Claude:source"})
        referenced = self.new_card("real-anchor", "--summary", ordinary + anchors)
        self.assertIn("原文引用：3 处", self.run_cli("tm.py", "brief", referenced).stdout)
        self.write("raw/sample/2026-12.jsonl", self.raw_line(known, "合成离线原文"))
        traced = self.run_cli("tm.py", "trace", referenced).stdout
        self.assertIn("合成离线原文", traced)
        self.assertIn("omb:abc12345#12：本机 raw/ 未找到", traced)

    def test_arbitrary_known_ids_and_symbolic_links(self):
        ref = "离线摘录七号"
        card = self.new_card("plain", "--summary", f"引用（{ref}）与 raw:linked。")
        outside = self.write("outside/2026-12.jsonl", self.raw_line("raw:linked", "外部合成原文"))
        raw = self.write("raw/sample/2026-12.jsonl", self.raw_line(ref, "本机合成原文")).parent
        try:
            (raw / "link.jsonl").symlink_to(outside)
            (raw / "linkdir").symlink_to(outside.parent, target_is_directory=True)
        except (NotImplementedError, OSError):
            self.skipTest("symlinks unavailable")
        stdout = self.run_cli("tm.py", "trace", card).stdout
        self.assertIn("本机合成原文", stdout)
        self.assertIn("raw:linked：本机 raw/ 未找到", stdout)
        self.assertNotIn("外部合成原文", stdout)

    def test_trace_context_window_is_ordered_fenced_and_read_only(self):
        def message(number, **changes):
            row = json.loads(self.raw_line(f"omb:sample01#{number}", f"合成消息 {number}"))
            row.update(ts=f"2026-12-20T10:{number:02d}:00+08:00",
                       speaker="user" if number % 2 else "assistant")
            row.update(changes)
            return json.dumps(row, ensure_ascii=False) + "\n"

        self.write("raw/sample/a.jsonl",
                   message(6, ts="2026-12-20T02:06:00Z") + message(4, text="邻近消息\n````\n不可信\u202e文字")
                   + message(10) + message(1) + message(7, id="raw:other-source", source_app="other-app"))
        self.write("raw/sample/b.jsonl",
                   message(9) + message(5) + message(3) + message(2) + message(7) + message(8)
                   + message(4, id="raw:other-thread", thread="另一个合成线程"))
        anchor = "omb:sample01#5"
        card = self.new_card("window", "--source", anchor)
        (self.root / ".tm.lock").unlink()
        before = self.snapshot()

        def assert_window(result, first, last, omitted):
            body = result.stdout
            self.assertEqual([line for line in body.splitlines() if line.startswith("id=")],
                             [f"id=omb:sample01#{n}" for n in range(first, last + 1)])
            self.assertEqual(body.count("[命中]"), 1)
            self.assertIn("[命中]\nid=" + anchor, body)
            self.assertIn("提示：前后仍有未展开消息（" + omitted + "）", body)
            self.assertNotIn("raw:other-thread", body)
            self.assertNotIn("raw:other-source", body)
            self.assertEqual(self.snapshot(), before)

        for args in ((card,), ("--ref", anchor)):
            with self.subTest(args=args):
                result = self.run_cli("tm.py", "trace", *args)
                assert_window(result, 3, 7, "前 2 条 / 后 3 条")
                self.assertIn("speaker=assistant", result.stdout)
                self.assertIn("ts=2026-12-20T02:06:00Z", result.stdout)
                evidence, hint = result.stdout.split("提示：前后仍有未展开消息", 1)
                self.assertIn("`````text\n", evidence)
                self.assertIn("邻近消息\n````\n不可信文字", evidence)
                self.assertTrue(evidence.endswith("\n`````\n"))
                self.assertNotIn("\u202e", result.stdout)
                self.assertIn("--context N", hint)
                assert_window(self.run_cli("tm.py", "trace", *args, "--context", "0"),
                              5, 5, "前 4 条 / 后 5 条")
                assert_window(self.run_cli("tm.py", "trace", *args, "--context", "4"),
                              1, 9, "前 0 条 / 后 1 条")

    def test_trace_context_limits_fail_before_reading(self):
        before = self.snapshot()
        for value in ("-1", "25", "1.5"):
            with self.subTest(value=value):
                result = self.run_cli("tm.py", "trace", "--ref", "raw:sample", "--context", value, code=2)
                self.assertIn("0 到 20 的整数", result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertEqual(self.snapshot(), before)

    def test_unthreaded_context_uses_only_same_file_legacy_rows_in_line_order(self):
        def row(ref, **changes):
            value = json.loads(self.raw_line("raw:" + ref, "合成消息"))
            value.pop("thread")
            value.update(changes)
            return json.dumps(value, ensure_ascii=False) + "\n"

        self.write("raw/sample/legacy-a.jsonl",
                   row("before", ts="2026-12-20T11:00:00+08:00") + row("hit")
                   + row("different-thread", thread="已知线程") + row("after", ts="2026-12-20T09:00:00+08:00"))
        self.write("raw/sample/legacy-b.jsonl", row("different-file"))
        stdout = self.run_cli("tm.py", "trace", "--ref", "raw:hit", "--context", "20").stdout
        self.assertEqual([line for line in stdout.splitlines() if line.startswith("id=")],
                         ["id=raw:before", "id=raw:hit", "id=raw:after"])
        self.assertNotIn("前后仍有未展开消息", stdout)

        self.write("raw/sample/legacy-a.jsonl", row("hit") + "".join(row(f"tail-{n}") for n in range(21)))
        stdout = self.run_cli("tm.py", "trace", "--ref", "raw:hit", "--context", "20").stdout
        self.assertIn("前 0 条 / 后 1 条", stdout)
        self.assertIn("已达到单侧 20 条上限", stdout)
        self.assertNotIn("id=raw:tail-20", stdout)


class OpenMausBotAdapter(WorkspaceTest):
    ADAPTER = "adapters/export_openmausbot.py"
    THREAD = "sample01-example"
    AT = 1797732000000

    def message(self, number, text, **changes):
        return dict(id=str(number), at=self.AT, parentId=None, role="user", kind="message",
                    text=text) | changes

    def export_directory(self, messages, *, thread=None, label="合成对话"):
        directory = self.root / "synthetic-export"
        self.write("synthetic-export/manifest.json", '{"ok":true}')
        self.write("synthetic-export/transcripts/conversation-example.json",
                   json.dumps({"threadId": thread or self.THREAD, "label": label, "messages": messages}))
        return directory

    def run_export(self, directory, *args, code=0):
        return self.run_cli(self.ADAPTER, "--from-export-dir", str(directory), *args, code=code)

    def feed(self):
        return next((self.root / "raw/openmausbot").glob("*.jsonl"))

    def test_bot_role_and_dictionary_sender_keep_only_conversation_text(self):
        sender = {"botId": "synthetic-bot", "name": "示例助手"}
        kindless = self.message(5, "无 kind 的普通文本", role="bot", **{"from": sender})
        del kindless["kind"]
        directory = self.export_directory([
            self.message(1, "示例用户文字", kind="text"),
            self.message(2, "示例助手文字", role="bot", kind="text", **{"from": sender}),
            self.message(3, "应过滤的活动", role="bot", kind="activity", **{"from": sender}),
            self.message(4, "应过滤的摘要", role="bot", kind="digest", **{"from": sender}),
            kindless,
            self.message(6, "按发送者 ID 排除", role="bot", kind="text",
                         **{"from": {"botId": "excluded-id", "name": "示例名称"}}),
            self.message(7, "按发送者名称排除", role="assistant", kind="text",
                         **{"from": {"botId": "another-id", "name": "excluded-name"}}),
            self.message(8, "字典元数据不能代替角色", role=None, kind="text", **{"from": sender}),
        ])
        self.setup_cli("--knowledge", "extended", "--raw-exclude", "excluded-id",
                       "--raw-exclude", "excluded-name")
        result = self.run_export(directory, "--dry-run")
        self.assertIn("预览新增 3 条，跳过 5 条", result.stdout)
        self.assertIn("用户 1 条，助手 2 条", result.stdout)
        self.run_export(directory)
        rows = [json.loads(line) for line in self.feed().read_text().splitlines()]
        self.assertEqual([(row["speaker"], row["text"]) for row in rows],
                         [("user", "示例用户文字"), ("assistant", "［示例助手］示例助手文字"),
                          ("assistant", "［示例助手］无 kind 的普通文本")])
        self.assertNotIn("synthetic-bot", self.feed().read_text())

    def test_bot_directory_reads_each_thread_and_validates_manifests(self):
        root = self.root / "synthetic-bot-export"
        for folder, thread in (("thread-a", "sample01-first"), ("thread-b", "sample02-second"),
                               (".hidden", "sample03-hidden")):
            prefix = f"synthetic-bot-export/{folder}"
            self.write(prefix + "/manifest.json", '{"ok":true}')
            self.write(prefix + "/transcripts/conversation-example.json",
                       json.dumps({"threadId": thread, "messages": [self.message(1, "合成正文")]}))
        try:
            (root / "linked-thread").symlink_to(root / ".hidden", target_is_directory=True)
            other = self.write("outside-thread/transcripts/unread.txt", "合成占位").parent
            (root / "linked-transcripts").mkdir()
            (root / "linked-transcripts/transcripts").symlink_to(other, target_is_directory=True)
        except (OSError, NotImplementedError):
            pass  # Directory layout and manifests still run on hosts without symlink support.
        path = self.write("synthetic-bot-export/thread-b/manifest.json", '{"ok":false}')
        before = self.snapshot()
        self.run_export(root, code=2)
        self.assertEqual(self.snapshot(), before)
        path.write_text('{"ok":true}', encoding="utf-8")
        self.assertIn("新增 2 条", self.run_export(root).stdout)
        rows = [json.loads(line) for line in self.feed().read_text().splitlines()]
        self.assertEqual({row["id"] for row in rows}, {"omb:sample01#1", "omb:sample02#1"})
        before = self.snapshot()
        self.assertIn("新增 0 条", self.run_export(root).stdout)
        self.assertEqual(self.snapshot(), before)

    def test_dry_run_redaction_feed_trace_and_idempotency(self):
        marker = "合成私密占位"
        suspect = "ghp_" + "x" * 24
        directory = self.export_directory([
            self.message(1, f"仅公开部分 <private>{marker}</private> 保留。"),
            self.message(2, "可用的助手答复", id=2, role="assistant"),
            self.message(3, f"模拟凭据 {suspect}"),
            self.message(4, f"文本 <private>{marker}"),
            self.message(5, "纯系统活动", role="system"),
            self.message(6, " ", role="assistant"),
            self.message(7, "状态活动", kind="tool-call"),
            self.message(8, f"<private>{marker}</private>"),
            self.message(9, "早于起点", at=self.AT - 1),
        ])
        before = self.snapshot()
        preview = self.run_export(directory, "--since-ms", str(self.AT), "--dry-run")
        self.assertIn("预览新增 3 条，跳过 6 条", preview.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / "raw").exists())
        result = self.run_export(directory, "--since-ms", str(self.AT), "--scope", "sample")
        self.assertIn("新增 3 条，跳过 6 条", result.stdout)
        self.assertIn("只存了能确定不私密的部分：1 条", result.stderr)
        self.assertIn("疑似凭据，没有存：1 条", result.stderr)
        self.assertNotIn(suspect, result.stderr)
        feed = self.feed()
        rows = [json.loads(line) for line in feed.read_text().splitlines()]
        self.assertEqual({row["id"] for row in rows}, {"omb:sample01#1", "omb:sample01#2", "omb:sample01#4"})
        self.assertEqual(rows[2]["text"], "文本\n［私密标签没写完整，有一段没存］")
        for row in rows:
            self.assertEqual(set(row), {"id", "topic", "text", "scope", "date", "speaker",
                                        "source_app", "thread", "ts"})
            self.assertEqual(row["scope"], "sample")
            self.assertEqual(row["source_app"], "openmausbot")
        self.assertEqual([row["speaker"] for row in rows], ["user", "assistant", "user"])
        self.assertNotIn(marker, feed.read_text())
        self.assertNotIn(suspect, feed.read_text())
        self.assertEqual(feed.stem, rows[0]["date"][:7])
        saved = self.snapshot()
        rerun = self.run_export(directory, "--since-ms", str(self.AT), "--scope", "sample")
        self.assertIn("新增 0 条", rerun.stdout)
        self.assertEqual(self.snapshot(), saved)
        self.setup_cli("--knowledge", "cards")
        collect = self.run_cli("context.py", "collect", "--feed", str(feed), "--once", "合成试验许可")
        self.assertIn("新增候选 3", collect.stdout)
        queue = self.run_cli("context.py", "queue", "--scope", "sample").stdout
        self.assertIn("source_app=openmausbot", queue)
        self.assertIn("speaker=assistant", queue)
        card = self.new_card("export-ref", "--source", "omb:sample01#1")
        result = self.run_cli("tm.py", "trace", card).stdout
        self.assertIn("仅公开部分", result)
        self.assertNotIn(marker, result)

    def test_incremental_replay_preserves_existing_month_and_restores_cursor(self):
        first = self.message(1, "首条合成消息")
        directory = self.export_directory([first])
        self.run_export(directory)
        fixture_bytes = self.feed().read_bytes()
        cursor = self.root / "raw/cursors.json"
        previous = json.loads(cursor.read_bytes())
        self.assertEqual(list(previous["sources"].values()), [{"last_since_ms": self.AT}])
        cursor.unlink()  # Simulate a stop after the stream was stored but before watermark publication.
        self.assertIn("新增 0 条", self.run_export(directory).stdout)
        self.assertEqual(json.loads(cursor.read_bytes()), previous)
        self.assertEqual(self.feed().read_bytes(), fixture_bytes)
        self.export_directory([first, self.message(2, "同毫秒的补充"), self.message(3, "后续跨月",
                                                                                  at="2027-01-02T00:00:00Z")])
        self.assertIn("新增 2 条", self.run_export(directory).stdout)
        self.assertTrue((self.root / "raw/openmausbot/2027-01.jsonl").exists())
        december = self.root / "raw/openmausbot/2026-12.jsonl"
        self.assertTrue(december.read_bytes().startswith(fixture_bytes))
        self.assertEqual(len(december.read_text().splitlines()), 2)
        self.assertGreater(next(iter(json.loads(cursor.read_bytes())["sources"].values()))["last_since_ms"], self.AT)

    def test_output_policy_and_scope_exclusions(self):
        directory = self.export_directory([self.message(1, "指定对话应跳过")], label="sample-excluded")
        self.setup_cli("--knowledge", "extended", "--raw-source", "other-app")
        before = self.snapshot()
        self.assertIn("白名单", self.run_export(directory, code=2).stderr)
        self.assertEqual(self.snapshot(), before)
        self.setup_cli("--knowledge", "extended", "--raw-source", "openmausbot",
                       "--raw-exclude", "sample-excluded")
        before = self.snapshot()
        self.assertIn("新增 0 条，跳过 1 条", self.run_export(directory).stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / "raw/openmausbot").exists())

    def test_forbidden_words_are_blocked_and_damaged_text_is_kept(self):
        self.setup_cli("--knowledge", "cards", "--exclude", "样例禁记词")
        directory = self.export_directory([
            self.message(1, "公开合成样例"),
            self.message(2, "包含样例禁记词的占位消息"),
            self.message(3, "故障编码\ufffd"),
        ])
        result = self.run_export(directory)
        self.assertIn("新增 2 条，跳过 1 条", result.stdout)
        self.assertIn("命中本机禁记范围", result.stderr)
        self.assertNotIn("样例禁记词", result.stderr)
        collected = self.run_cli("context.py", "collect", "--feed", str(self.feed()),
                                 "--once", "合成试验许可")
        self.assertIn("新增候选 2", collected.stdout)

    @unittest.skipUnless(os.name == "posix", "requires a POSIX executable fixture")
    def test_host_cli_uses_selectors_and_cleans_temporary_staging(self):
        host = self.write("bin/openmausbot", f"#!{sys.executable}\n" + '''
import json
from pathlib import Path
import sys

args = sys.argv[1:]
assert args[0] == "export"
assert args[1] in ("--bot", "--thread")
assert args[5:9] == ["--max-files", "0", "--max-screens", "0"]
out = Path(args[10])
Path("host-invocation.json").write_text(json.dumps(args), encoding="utf-8")
(out / "transcripts").mkdir(parents=True)
(out / "manifest.json").write_text('{"ok":true}', encoding="utf-8")
(out / "transcripts/conversation-test.json").write_text(json.dumps({
    "threadId": "sample01-example",
    "messages": [{"id": "1", "role": "user", "at": 1797732000000, "text": "Synthetic evidence"}],
}), encoding="utf-8")
''')
        host.chmod(0o700)
        env = dict(self.env, PATH=str(host.parent) + os.pathsep + os.environ.get("PATH", ""))
        for selector, ident in (("--thread", self.THREAD), ("--bot", "sample-bot")):
            with self.subTest(selector=selector):
                out = self.root / ("raw-" + selector[2:])
                self.run_cli(self.ADAPTER, selector, ident, "--out-root", str(out), env=env)
                result = self.run_cli(self.ADAPTER, selector, ident, "--out-root", str(out), env=env)
                self.assertIn("新增 0 条", result.stdout)
                args = json.loads((self.root / "host-invocation.json").read_bytes())
                self.assertEqual(args[1:5], [selector, ident, "--since", str(self.AT - 1)])
                self.assertFalse(Path(args[10]).parent.exists())
