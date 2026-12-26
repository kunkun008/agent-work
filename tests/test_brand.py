import contextlib
import io
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import tm


class TemplateProtection(unittest.TestCase):
    @patch.object(tm, 'in_git_repo', return_value=True)
    @patch.object(tm, 'run_git')
    def test_names(self, git, repo):
        git.return_value.stdout = 'https://github.com/example/private-notes.git'
        tm.protect_origin()
        for remote in ['https://github.com/example/agent-work.git',
                       'git@github.com:example/ContextSeed.git',
                       'https://github.com/example/contextseed/']:
            git.return_value.stdout = 'local.git\n' + remote
            with self.subTest(remote=remote):
                err_buf = io.StringIO()
                with contextlib.redirect_stderr(err_buf), self.assertRaises(SystemExit) as err:
                    tm.protect_origin()
                self.assertEqual(err.exception.code, 2)
                self.assertIn("detach-origin", err_buf.getvalue())

    def test_version_matches_file(self):
        expected = f"ContextSeed {(ROOT / 'VERSION').read_text(encoding='utf-8').strip()}"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "tm.py"), "--version"],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(proc.stdout.strip(), expected)
