"""Merge already scrubbed exports into a NEW review directory only."""
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from datetime import datetime
import argparse

FIELDS = set("id topic text scope date speaker source_app thread ts".split())


def key(r):
    if r["source_app"] == "gemini":
        return tuple(r[k] for k in ("thread", "ts", "speaker", "text"))
    return (r["id"],)


def merge(old, incoming):
    by_key, ids = {}, set()
    for r in old:
        if key(r) in by_key or r["id"] in ids:
            raise ValueError("ambiguous baseline")
        by_key[key(r)] = r
        ids.add(r["id"])
    seen = set()
    for r in incoming:
        k = key(r)
        if k in seen:
            raise ValueError("ambiguous incoming export")
        seen.add(k)
        if k in by_key:
            if any(r[f] != by_key[k][f] for f in FIELDS - {"topic","id"}):
                raise ValueError("existing message changed")
            continue
        if r["source_app"] == "gemini":
            digest = hashlib.sha256(json.dumps(k, ensure_ascii=False).encode()).hexdigest()[:32]
            r = dict(r, id="gemini:"+r["thread"][:8]+"#s"+digest)
        if r["id"] in ids:
            raise ValueError("identifier collision")
        ids.add(r["id"])
        by_key[k] = r
    return sorted(by_key.values(), key=lambda r: (datetime.fromisoformat(r["ts"]),
                  r["thread"], r["speaker"] != "user", r["id"]))


def read(folder, source):
    paths = sorted(folder.glob("*.jsonl"))
    if not paths:
        raise ValueError("missing source")
    for path in paths:
        if path.is_symlink():
            raise ValueError("symlink")
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                r = json.loads(line)
                if (set(r) != FIELDS or not all(isinstance(v,str) and v.strip() for v in r.values())
                    or r["source_app"] != source or r["scope"] != "personal"
                    or r["speaker"] not in ("user","assistant") or r["date"] != r["ts"][:10]
                    or r["ts"][:7] != path.stem or not r["ts"].endswith("+08:00")):
                    raise ValueError("invalid record")
                yield r


def stage(baseline, incoming, target, source):
    if target.exists() or any(target.resolve().is_relative_to(p.resolve()) for p in (baseline,incoming)):
        raise ValueError("use a new, separate directory")
    merged = merge(read(baseline,source), read(incoming,source))
    months = defaultdict(list)
    for r in merged:
        months[r["date"][:7]].append(r)
    target.mkdir(mode=0o700)
    for month, rows in months.items():
        with (target / (month+".jsonl")).open("x",encoding="utf-8") as out:
            for r in rows:
                out.write(json.dumps(r,ensure_ascii=False)+"\n")
    if list(read(target,source)) != merged:
        raise ValueError("readback mismatch")
    return len(merged)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",choices=["gemini","claude","chatgpt"])
    for name in ("baseline","incoming","target"):
        parser.add_argument(name,type=Path)
    args = parser.parse_args()
    print(stage(args.baseline,args.incoming,args.target,args.source))
