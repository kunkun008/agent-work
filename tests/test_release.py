import datetime as dt
import unittest,sys,tempfile,subprocess,os
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import tm

class Release(unittest.TestCase):
    def test_month_boundary(self):
        rule={'摘要':'月度额度耗尽：2026-12'}
        self.assertIn('已用尽',tm.monthly_view(rule,dt.date(2026,12,31)))
        self.assertIn('有额度',tm.monthly_view(rule,dt.date(2027,1,1)))
        self.assertIn('不代表在线',tm.monthly_view(rule,dt.date(2027,2,2)))
    def test_no_guess(self):
        for s in ({'日志':'月度额度耗尽：2026-12'},{'摘要':'下个月恢复'},{'摘要':'月度额度耗尽：2030-11'}):
            self.assertFalse(tm.monthly_view(s,dt.date(2026,12,31)))
    def test_short_entry(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/'AGENTS.md').write_text('demo')
            env=dict(os.environ,TM_ROOT=d,TM_NO_GIT='1')
            def run(*args):
                return subprocess.run([sys.executable,str(ROOT/'tools'/args[0]),*args[1:]],env=env,capture_output=True)
            for mode in ('short','full'):
                r=run('setup.py','--yes','--actor','demo','--gemini-entry',mode)
                self.assertEqual(r.returncode,0,r.stderr)
                self.assertEqual(run('tm.py','sync').returncode,0)
                f=p/'GEMINI.md'
                self.assertEqual(f.read_text(),tm.GEMINI_POINTER if mode=='short' else (p/'AGENTS.md').read_text())
            f.write_text('custom')
            self.assertNotEqual(run('tm.py','sync').returncode,0)
            self.assertEqual(f.read_text(),'custom')
