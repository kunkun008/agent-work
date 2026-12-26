"""Install once, attach each assistant once: regressions for the onboarding fixes."""
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_v22_setup_and_raw import BASE, WorkspaceTest  # noqa: E402


class Onboarding(WorkspaceTest):
    CORE = ("--knowledge", "cards", "--raw", "on", "--entry-scope", "global")

    def show(self, env=None):
        return json.loads(self.run_cli("setup.py", "--show", env=env).stdout)

    def config(self):
        return json.loads((self.root / ".tm-local.json").read_text(encoding="utf-8"))

    def test_attach_requires_an_initialised_library(self):
        soul = self.write("bot/SOUL.md", "# Bot\n")
        before = self.snapshot()
        result = self.run_cli("setup.py", "--attach-entry", str(soul), code=2)
        self.assertIn("本库还没初始化", result.stderr + result.stdout)
        self.assertEqual(self.snapshot(), before)
        self.run_cli("setup.py", "--remove-entry", str(soul))
        self.assertEqual(self.snapshot(), before)

    def test_first_install_reports_no_broken_links_in_either_language(self):
        for lang, catalog, overview in (("简体中文", "目录", "全局速览"), ("English", "Catalog", "Overview")):
            with self.subTest(lang=lang):
                result = self.setup_cli(*self.CORE, "--lang", lang, "--kb-root", f"kb-{catalog}")
                self.assertNotIn("断链", result.stdout + result.stderr)
                self.assertNotIn("必须修 ", result.stdout + result.stderr)
                base = self.root / f"kb-{catalog}"
                self.assertIn("0 个必须修", self.run_cli("kb_lint.py", str(base)).stdout)
                self.assertTrue((base / f"{overview}.md").is_file())

    def test_existing_knowledge_base_gets_no_generated_overview(self):
        self.write("knowledge/目录.md", "# 目录\n\n我自己的目录\n")
        self.setup_cli(*self.CORE)
        self.assertFalse((self.kb / "全局速览.md").exists())
        self.assertNotIn("全局速览", (self.root / "AGENTS.md").read_text(encoding="utf-8"))

    def test_a_missing_catalog_is_still_reported_without_write(self):
        self.setup_cli(*self.CORE)
        (self.kb / "目录.md").unlink()
        self.assertIn("断链", self.run_cli("kb_lint.py", str(self.kb), code=1).stdout)

    def test_unanswered_core_choices_stay_open_until_given(self):
        self.setup_cli()
        self.assertEqual(self.show()["ask_before_setup"], ["knowledge", "raw", "entry_scope"])
        self.setup_cli("--knowledge", "cards")
        self.assertEqual(self.show()["ask_before_setup"], ["raw", "entry_scope"])
        self.setup_cli("--raw", "off")
        self.assertIn("entry_scope", self.run_cli("setup.py", "--verify", code=1).stdout)
        soul = self.write("bot/SOUL.md", "")
        self.run_cli("setup.py", "--attach-entry", str(soul), "--entry-scope", "global")
        self.assertEqual((self.show()["ask_before_setup"], self.show()["entry_scope"]), ([], "global"))

    def test_older_configs_are_not_asked_again(self):
        self.setup_cli(*self.CORE)
        cfg = self.config()
        for key in ("ask_before_setup", "entry_scope"):
            cfg.pop(key)
        self.write(".tm-local.json", json.dumps(cfg))
        self.assertEqual(self.show()["ask_before_setup"], [])
        self.setup_cli("--raw", "on")
        self.assertEqual(self.show()["ask_before_setup"], [])

    def test_two_assistants_keep_their_own_identity_and_global_defaults(self):
        self.setup_cli(*self.CORE, "--actor", "主助手", "--mode", "solo")
        self.write("agents/video/AGENT.md", "# 视频\n")
        first, second = self.write("a/SOUL.md", "# A\n"), self.write("b/SOUL.md", "# B\n")
        self.run_cli("setup.py", "--attach-entry", str(first), "--actor", "甲")
        self.run_cli("setup.py", "--attach-entry", str(second), "--actor", "乙", "--role", "video")
        one, two = first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8")
        self.assertIn("`甲`", one)
        self.assertNotIn("agents/video", one)
        self.assertIn("`乙`", two)
        self.assertIn("agents/video/AGENT.md", two)
        show = self.show()
        self.assertEqual((show["default_actor"], show["mode"]), ("主助手", "solo"))
        self.assertEqual([(Path(x["path"]).parent.name, x["actor"], x["role"]) for x in show["attached_entries"]],
                         [("a", "甲", None), ("b", "乙", "video")])
        before = self.snapshot()
        self.run_cli("setup.py", "--attach-entry", str(second))
        self.assertEqual(self.snapshot(), before)
        self.assertIn("自检通过", self.run_cli("setup.py", "--verify").stdout)
        self.assertEqual(self.snapshot(), before)
        self.run_cli("setup.py", "--remove-entry", str(first))
        self.assertEqual(first.read_text(encoding="utf-8"), "# A\n")
        self.assertEqual(len(self.show()["attached_entries"]), 1)

    def test_setup_again_cannot_silently_replace_global_defaults(self):
        self.setup_cli(*self.CORE, "--actor", "主助手", "--mode", "solo")
        before = self.snapshot()
        for option in (("--actor", "新来的"), ("--mode", "roles")):
            result = self.run_cli("setup.py", "--yes", *option, code=2)
            self.assertIn("--change-defaults", result.stderr + result.stdout)
            self.assertEqual(self.snapshot(), before)
        self.setup_cli("--actor", "主助手")
        self.setup_cli("--actor", "主助手", "--mode", "shared")
        self.assertEqual((self.show()["default_actor"], self.show()["mode"]), ("主助手", "shared"))
        self.setup_cli("--actor", "新来的", "--change-defaults")
        self.assertEqual(self.show()["default_actor"], "新来的")

    def test_pointer_is_short_actionable_and_not_a_copy_of_the_rules(self):
        self.setup_cli(*self.CORE)
        (self.root / "AGENTS.md").write_text(
            (self.root / "AGENTS.md").read_text(encoding="utf-8") + "\n- 只在主入口出现的规则\n", encoding="utf-8")
        required = {
            "简体中文": ("动手前先查", "发消息、发邮件、改配置、定方案", "通用百科", "全局速览.md", "AGENTS.md",
                         "tm.py\" find 关键词`", "凭据绝不入库", "历史不是授权"),
            "English": ("Check before acting", "sending a message or email, changing configuration", "general-knowledge",
                        "全局速览.md", "AGENTS.md", "tm.py\" find KEYWORD`", "Never store credentials",
                        "History is not authorization")}
        for lang, phrases in required.items():
            with self.subTest(lang=lang):
                before = self.snapshot()
                text = self.run_cli("setup.py", "--print-entry", "--lang", lang).stdout
                self.assertEqual(self.snapshot(), before)
                body = [line for line in text.splitlines() if line.strip() and "<!--" not in line]
                self.assertTrue(6 <= len(body) <= 8, body)
                self.assertTrue(all(line.count("`") % 2 == 0 for line in body), body)
                self.assertNotIn("只在主入口出现的规则", text)
                for phrase in phrases:
                    self.assertIn(phrase, text)

    def test_printed_block_equals_the_attached_block(self):
        self.setup_cli(*self.CORE)
        soul = self.write("bot/SOUL.md", "")
        printed = self.run_cli("setup.py", "--print-entry", "--actor", "甲").stdout
        self.run_cli("setup.py", "--attach-entry", str(soul), "--actor", "甲")
        self.assertEqual(soul.read_text(encoding="utf-8").strip(), printed.strip())

    def test_verify_finds_missing_stale_and_diverged_entries(self):
        self.assertIn("还没初始化", self.run_cli("setup.py", "--verify", code=1).stdout)
        self.setup_cli(*self.CORE)
        soul = self.write("bot/SOUL.md", "# Bot\n")
        self.run_cli("setup.py", "--attach-entry", str(soul), "--actor", "甲")
        good = soul.read_text(encoding="utf-8")
        for broken, reason in ((good.replace("凭据绝不入库", "凭据随意"), "已过期"), ("# Bot\n", "没有受管指针")):
            soul.write_text(broken, encoding="utf-8")
            self.assertIn(reason, self.run_cli("setup.py", "--verify", code=1).stdout)
        soul.unlink()
        self.assertIn("无法核对", self.run_cli("setup.py", "--verify", code=1).stdout)
        soul.write_text(good, encoding="utf-8")
        self.run_cli("setup.py", "--verify")
        (self.root / "CLAUDE.md").write_text("不同\n", encoding="utf-8")
        self.assertIn("CLAUDE.md 与主入口不一致", self.run_cli("setup.py", "--verify", code=1).stdout)

    def test_unsafe_actor_is_rejected_without_writing(self):
        self.setup_cli(*self.CORE)
        soul = self.write("bot/SOUL.md", "")
        before = self.snapshot()
        for actor in ("<!-- contextseed:entry:end -->", "ghp_" + "a" * 36):
            self.run_cli("setup.py", "--attach-entry", str(soul), "--actor", actor, code=2)
            self.assertEqual(self.snapshot(), before)


class IdleReminder(WorkspaceTest):
    def test_idle_cards_are_reported_without_warning_or_writing(self):
        cards = {name: self.new_card(name) for name in ("fresh", "idle", "waiting", "old")}
        for name, card in cards.items():
            path = next((self.root / "tasks").rglob(f"{card}.md"))
            path.write_text(path.read_text(encoding="utf-8").replace("示例事项", {"fresh": "整理照片", "idle": "修理台灯",
                "waiting": "预约体检", "old": "清点书架"}[name]), encoding="utf-8")
        for name, days in (("idle", 9), ("waiting", 9), ("old", 20)):
            path = next((self.root / "tasks").rglob(f"{cards[name]}.md"))
            text = path.read_text(encoding="utf-8")
            when = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
            text = re.sub(r"(?m)^updated: \S+", f"updated: {when}", text)
            if name == "waiting":
                text = re.sub(r"(?m)^status: \S+", "status: waiting", text)
            path.write_text(text, encoding="utf-8")
        before = self.snapshot()
        lines = self.run_cli("tm.py", "check").stdout.splitlines()
        self.assertEqual({k: v for k, v in self.snapshot().items() if k.name != ".tm.lock"},
                         {k: v for k, v in before.items() if k.name != ".tm.lock"})
        reminder = [line for line in lines if "[提醒]" in line]
        self.assertEqual(len(reminder), 1)
        self.assertIn(f"{cards['idle']}（9 天）", reminder[0])
        for name in ("fresh", "waiting", "old"):
            self.assertNotIn(cards[name], reminder[0])
        next((self.root / "tasks").rglob(f"{cards['old']}.md")).unlink()
        self.run_cli("tm.py", "check", "--strict")


class DemoAndGitIdentity(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.repo_env = {k: v for k, v in os.environ.items() if not k.startswith(("TM_", "GIT_", "EMAIL"))}
        self.repo_env.update(TM_ROOT=str(self.root), HOME=str(self.root / "home"), GIT_CONFIG_NOSYSTEM="1",
                             GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_COUNT="1",
                             GIT_CONFIG_KEY_0="user.useConfigOnly", GIT_CONFIG_VALUE_0="true")
        self.demos = ["net-20261217-backup", "demo-20261210-quick-check"]

    def git(self, *args, **extra):
        return subprocess.run(["git", *args], cwd=self.root, env={**self.repo_env, **extra},
                              capture_output=True, encoding="utf-8", check=True).stdout

    def install_demo(self):
        """Write synthetic cards at the built-in example paths and return a setup runner that trusts them."""
        hashes = {}
        for tid in self.demos:
            card = (f"---\nid: {tid}\ntitle: 内置示例\ndomain: {tid.split('-')[0]}\nowner: 示例\nstatus: active\n"
                    "next: 核对示例\nupdated: 2026-12-17 10:00 示例\nkb: none\nsettle: none\nform: standard\n---\n"
                    "# 内置示例\n\n## 摘要\n- 现状：合成示例。\n\n## 日志\n- 2026-12-17 10:00 示例：建卡\n")
            path = self.write(f"tasks/{tid.split('-')[0]}/active/{tid}.md", card)
            hashes[path.name] = hashlib.sha256(card.encode()).hexdigest()
        code = ("import json, sys; sys.path.insert(0, sys.argv.pop(1)); hashes = json.loads(sys.argv.pop(1)); "
                "import setup; setup.BUILTIN_HASH.update(hashes); setup.main()")

        def run(*args, env=None):
            result = subprocess.run([sys.executable, "-B", "-I", "-c", code, str(BASE / "tools"),
                                     json.dumps(hashes), *args], cwd=self.root, env=env or self.env,
                                    capture_output=True, encoding="utf-8", timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result
        return run

    def test_clean_demo_after_collect_leaves_no_candidates(self):
        setup = self.install_demo()
        self.setup_cli("--knowledge", "cards", "--raw", "off")
        self.new_card("mine")
        self.run_cli("context.py", "collect")
        history = self.kb / ".agent-work/history.json"
        text = history.read_text(encoding="utf-8")
        self.assertTrue(any(tid in text for tid in self.demos), text)
        setup("--yes", "--clean-demo")
        text = history.read_text(encoding="utf-8")
        live = [row for row in json.loads(text)["records"] if "resolved" not in row]
        self.assertFalse([row for row in live if row["source"] in self.demos])
        self.assertTrue([row for row in live if row["source"] == "demo-20261220-mine"])
        self.assertFalse(set(self.demos) & set(json.loads(text).get("task_baseline", {})))
        self.assertNotIn("新增候选 1", self.run_cli("context.py", "collect").stdout)
        before = history.read_bytes()
        setup("--yes", "--clean-demo")
        self.assertEqual(history.read_bytes(), before)

    def test_missing_git_identity_defers_commits_instead_of_blocking_setup(self):
        setup = self.install_demo()
        self.write(".gitignore", (BASE / ".gitignore").read_text(encoding="utf-8"))
        self.git("init", "-q")
        result = setup("--yes", "--clean-demo", "--knowledge", "off", "--raw", "off",
                       "--entry-scope", "local", env=self.repo_env)
        self.assertEqual(result.stdout.count("Git 还没有设置提交身份"), 1)
        self.assertTrue((self.root / ".tm-pending.json").is_file())
        setup("--clean-demo", env=self.repo_env)
        identity = dict(GIT_AUTHOR_NAME="Example", GIT_AUTHOR_EMAIL="example@example.invalid",
                        GIT_COMMITTER_NAME="Example", GIT_COMMITTER_EMAIL="example@example.invalid")
        # Without a remote, sync commits what setup deferred and then stops at the remote step or finishes.
        subprocess.run([sys.executable, "-B", "-I", str(BASE / "tools/tm.py"), "sync"], cwd=self.root,
                       env={**self.repo_env, **identity}, capture_output=True, encoding="utf-8", timeout=15)
        self.assertIn("CLAUDE.md", self.git("ls-tree", "-r", "--name-only", "HEAD"))
        self.assertFalse((self.root / ".tm-pending.json").exists())


if __name__ == "__main__":
    unittest.main()
