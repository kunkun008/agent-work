"""What an assistant is told before its first reply: one shared rule, and the start text sent in by the client."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import kb_locale  # noqa: E402
from test_v22_setup_and_raw import BASE, WorkspaceTest  # noqa: E402

CORE = ("--knowledge", "cards", "--raw", "off", "--entry-scope", "global")


def run_printed(case, command, cwd, **options):
    """Run a command exactly as the client would: other folder, none of our own environment."""
    shutil.copytree(BASE / "tools", case.root / "tools", dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    env = {k: v for k, v in case.env.items() if not k.startswith("TM_")}
    return subprocess.run(["bash", "-c", command], cwd=cwd, env=env, capture_output=True, encoding="utf-8", timeout=15, **options)


class SharedRule(WorkspaceTest):
    def entry(self, *args):
        return self.run_cli("setup.py", "--print-entry", *args).stdout

    def rule(self, lang, root, pages):
        run = f'python3 "{root}/tools/tm.py"' if root else "python3 tools/tm.py"
        word = kb_locale.t("setup_entry_find", lang)
        return kb_locale.t("entry_rule", lang, start=f"`{run} start`", find=f"`{run} find {word}`", pages=pages)

    def test_the_main_entry_and_the_pointer_say_the_same_thing(self):
        both = "`{0}knowledge/全局速览.md`、`{0}knowledge/目录.md`{1}`{0}tasks/CURRENT.md`"
        self.assertIn(self.rule("zh", "", both.format("", " 和 ")), (BASE / "AGENTS.md").read_text(encoding="utf-8"))
        self.setup_cli(*CORE)
        at = self.root.as_posix()
        self.assertIn(self.rule("zh", at, both.format(at + "/", " 和 ")), self.entry())
        self.assertIn(self.rule("en", at, both.format(at + "/", " and ").replace("、", ", ")), self.entry("--lang", "English"))

    def test_without_knowledge_the_pointer_does_not_send_anyone_to_a_missing_page(self):
        self.setup_cli("--knowledge", "off", "--raw", "off", "--entry-scope", "global")
        text = self.entry()
        self.assertIn("tasks/CURRENT.md", text)
        self.assertNotIn("knowledge/", text)

    def test_every_command_in_the_pointer_runs_from_anywhere(self):
        self.setup_cli(*CORE)
        card = self.new_card("shop")
        commands = [c for c in re.findall(r"`(python3 [^`]+)`", self.entry()) if re.search(r"tm\.py\" (start|find)", c)]
        self.assertEqual(len(commands), 2, commands)
        elsewhere = self.root / "别的 项目"
        elsewhere.mkdir()
        for command in commands:
            result = run_printed(self, command.replace("关键词", "示例"), elsewhere)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(card, result.stdout)


class StartText(WorkspaceTest):
    def test_the_json_form_carries_the_same_text(self):
        self.setup_cli(*CORE)
        self.new_card("shop")
        plain = self.run_cli("tm.py", "start").stdout
        sent = json.loads(self.run_cli("tm.py", "start", "--json").stdout)["hookSpecificOutput"]
        self.assertEqual(sent["hookEventName"], "SessionStart")
        clean = lambda text: re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "", text).strip()
        self.assertEqual(clean(sent["additionalContext"]), clean(plain))

    def test_a_large_library_still_fits_in_one_message(self):
        """Clients cut the text at 10,000 characters and show only the beginning."""
        self.setup_cli(*CORE)
        page = "---\nsummary: {0}\naliases: []\nstatus: current\nupdated: 2026-12-20\n---\n\n# 页\n\n{1}\n"
        for n in range(120):
            self.write(f"knowledge/关于我/第{n:03d}页.md", page.format("这一页写了很多很多关于生活和工作的事情" * 3, "内容"))
        self.write("knowledge/全局速览.md", page.format("一屏", "- 开头这条很要紧。\n" + "- 又一条重复的说明，用来撑长。\n" * 900))
        text = self.run_cli("tm.py", "start").stdout
        self.assertLess(len(text), 9500)
        self.assertIn("开头这条很要紧", text)
        self.assertIn("knowledge/全局速览.md", text)
        self.assertRegex(text, r"另有 \d+ 项（看 knowledge/目录\.md）")
        self.assertIn("旧记录不等于现在同意", text)


    def test_many_open_cards_leave_room_for_the_page_list(self):
        self.setup_cli(*CORE)
        long = "这是一个相当长的标题或者下一步，写得很满，" * 6
        for n in range(24):
            state = ("--status", "waiting") if n % 2 else ()
            self.new_card(f"job-{n}", "--title", f"{n} {long}", "--next", long, *state)
        self.write("knowledge/全局速览.md", "---\nsummary: 一屏\naliases: []\nstatus: current\nupdated: 2026-12-20\n---\n\n# 速览\n\n"
                   + "- 又一条重复的说明，用来撑长。\n" * 900)
        text = self.run_cli("tm.py", "start").stdout
        self.assertLess(len(text), 9500)
        self.assertIn("关于我/沟通习惯.md", text)


class SessionHook(WorkspaceTest):
    def setUp(self):
        super().setUp()
        self.setup_cli(*CORE)

    def commands(self, path):
        groups = json.loads(path.read_text(encoding="utf-8")).get("hooks", {}).get("SessionStart", [])
        return [hook for group in groups for hook in group["hooks"]]

    def test_attach_keeps_other_settings_and_removes_cleanly(self):
        mine = {"model": "示例模型", "hooks": {
            "SessionStart": [{"matcher": "startup", "hooks": [{"type": "command", "command": "echo 你好"}]}],
            "Stop": [{"hooks": [{"type": "command", "command": "echo 再见"}]}]}, "permissions": {"allow": ["Read"]}}
        path = self.write("client/settings.json", json.dumps(mine, ensure_ascii=False))
        self.run_cli("setup.py", "--attach-hook", str(path))
        now = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual({k: v for k, v in now.items() if k != "hooks"}, {k: v for k, v in mine.items() if k != "hooks"})
        self.assertEqual(now["hooks"]["Stop"], mine["hooks"]["Stop"])
        self.assertEqual(now["hooks"]["SessionStart"][0], mine["hooks"]["SessionStart"][0])
        self.assertEqual(len(self.commands(path)), 2)
        before = self.snapshot()
        self.run_cli("setup.py", "--attach-hook", str(path))
        self.assertEqual(self.snapshot(), before)
        self.run_cli("setup.py", "--remove-hook", str(path))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), mine)

    def test_a_new_file_works_from_anywhere_and_goes_back_to_empty(self):
        (self.root / "client").mkdir()
        path = self.root / "client/settings.json"
        card = self.new_card("shop")
        self.run_cli("setup.py", "--attach-hook", str(path))
        [hook] = self.commands(path)
        result = run_printed(self, hook["command"], "/", input='{"source":"startup"}')
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        text = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn(card, text)
        self.assertIn(f'python3 "{self.root.as_posix()}/tools/tm.py" find 关键词', text)
        self.run_cli("setup.py", "--remove-hook", str(path))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {})

    def test_codex_gets_room_for_the_whole_text(self):
        """Codex cuts hook text at about 2,500 tokens unless the hook asks for more. Other clients have no such key."""
        for name, expected in (("hooks.json", True), ("settings.json", False)):
            path = self.write("client/" + name, "{}")
            self.run_cli("setup.py", "--attach-hook", str(path))
            self.assertEqual("additionalContextLimit" in self.commands(path)[0], expected)

    def test_an_old_library_path_is_replaced_not_duplicated(self):
        path = self.write("client/settings.json", "{}")
        self.run_cli("setup.py", "--attach-hook", str(path))
        moved = path.read_text(encoding="utf-8").replace(self.root.as_posix(), "/old/place")
        path.write_text(moved, encoding="utf-8")
        self.assertIn("已过期", self.run_cli("setup.py", "--verify", code=1).stdout)
        self.run_cli("setup.py", "--attach-hook", str(path))
        self.assertEqual(len(self.commands(path)), 1)
        self.assertIn(self.root.as_posix(), path.read_text(encoding="utf-8"))
        self.assertIn("自检通过", self.run_cli("setup.py", "--verify").stdout)

    def test_unreadable_or_unexpected_settings_are_left_alone(self):
        for body in ("{ // 注释\n}", "[]", '{"hooks": []}', '{"hooks": {"SessionStart": {}}}'):
            path = self.write("client/settings.json", body)
            before = self.snapshot()
            for option in ("--attach-hook", "--remove-hook"):
                self.run_cli("setup.py", option, str(path), code=2)
                self.assertEqual(self.snapshot(), before)
        link = self.root / "client/link.json"
        link.symlink_to(path)
        self.run_cli("setup.py", "--attach-hook", str(link), code=2)

    def test_removing_what_is_not_there_changes_nothing(self):
        path = self.write("client/settings.json", '{"model":"示例模型"}')
        before = self.snapshot()
        self.run_cli("setup.py", "--remove-hook", str(path))
        self.run_cli("setup.py", "--remove-hook", str(self.root / "client/none.json"))
        self.assertEqual(self.snapshot(), before)

    def test_verify_notices_a_hook_that_disappeared(self):
        path = self.write("client/settings.json", "{}")
        self.run_cli("setup.py", "--attach-hook", str(path))
        self.assertIn(str(path), json.loads(self.run_cli("setup.py", "--show").stdout)["attached_hooks"])
        path.write_text("{}", encoding="utf-8")
        self.assertIn("没有自动送入", self.run_cli("setup.py", "--verify", code=1).stdout)
        self.run_cli("setup.py", "--remove-hook", str(path))
        self.assertEqual(json.loads(self.run_cli("setup.py", "--show").stdout)["attached_hooks"], [])
        self.run_cli("setup.py", "--verify")


class BeforeSetup(WorkspaceTest):
    def test_a_hook_needs_an_initialised_library(self):
        path = self.write("client/settings.json", "{}")
        before = self.snapshot()
        self.assertIn("还没初始化", self.run_cli("setup.py", "--attach-hook", str(path), code=2).stderr)
        self.assertEqual(self.snapshot(), before)


if __name__ == "__main__":
    unittest.main()
