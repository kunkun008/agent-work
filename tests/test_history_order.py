"""Real cases reduced to synthetic records. No personal data."""
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tools.raw_ref import context_windows

def row(mid, role, line):
    return dict(id="gemini:demo#"+mid, thread="demo", source_app="gemini",
                speaker=role, ts="2026-01-01T12:00:00+08:00",
                path="raw/gemini/2026-01.jsonl", line_no=line, text=role)

class HistoryOrder(unittest.TestCase):
    def test_same_time_pair_from_legacy_import(self):
        a = row("r42a","assistant",1)
        q = row("r42u","user",2)
        idx = {x["id"]:x for x in [a,q]}
        _, window, _, _ = next(context_windows(idx,[q],2))
        self.assertEqual([s["speaker"] for s in window],["user","assistant"])

    def test_active_branch_overrides_device_clock(self):
        q = row("q","user",2)
        a = row("a","assistant",1)
        for n,x in enumerate([q,a]):
            x.update(source_app="chatgpt",id="chatgpt:demo#"+str(n),
                     path="raw/chatgpt/2026-01.jsonl",source_order=n)
        a["ts"]="2026-01-01T11:59:59+08:00"
        _, window, _, _ = next(context_windows({x["id"]:x for x in (a,q)},[a],2))
        self.assertEqual(window,[q,a])


class Reimport(unittest.TestCase):
    def test_shift_and_same_month(self):
        from adapters.history_merge import merge
        old = dict(row("r12u","user",1),topic="demo",scope="personal",date="2026-01-01")
        new = dict(old, id="gemini:demo#r12u",text="new")
        shifted = dict(old,id="gemini:demo#r13u")
        merged = merge([old],[shifted,new])
        self.assertIn(old,merged)
        self.assertEqual(len(merged),2)
        self.assertEqual(merge(merged,[dict(new,id="gemini:demo#r22u")]),merged)

    def test_conflict(self):
        from adapters.history_merge import merge
        r = dict(row("x","user",1),source_app="claude",scope="personal",date="2026-01-01",topic="demo")
        with self.assertRaises(ValueError):
            merge([r],[dict(r,text="changed")])

    def test_existing_output_refused(self):
        from adapters.history_merge import stage
        from pathlib import Path
        with self.assertRaises(ValueError):
            stage(Path("."),Path("."),Path("."),"claude")
