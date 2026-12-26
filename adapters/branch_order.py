"""Build source order without changing any original timestamps or message IDs."""
import json
from pathlib import Path
from collections import defaultdict
import argparse


def branch_order(source, records):
    groups = defaultdict(dict)
    for r in records:
        mid = r["id"].split("#", 1)[1]
        group = groups[r["thread"]]
        if mid in group:
            raise ValueError("duplicate message")
        group[mid] = r
    order = {}
    for path in sorted(source.glob("conversations-*.json")):
        for conv in json.loads(path.read_text(encoding="utf-8")):
            cid = conv.get("conversation_id") or conv.get("id")
            if cid not in groups:
                continue
            wanted = groups.pop(cid)
            chain, seen = [], set()
            cur = conv.get("current_node")
            while cur:
                if cur in seen:
                    raise ValueError("cycle")
                seen.add(cur)
                node = conv["mapping"][cur]
                msg = node.get("message") or {}
                cur = node.get("parent")
                if msg.get("id") in wanted:
                    r = wanted.pop(msg["id"])
                    if r["speaker"] != msg["author"]["role"]:
                        raise ValueError("role mismatch")
                    chain.append(r["id"])
            if wanted:
                raise ValueError("unmatched records")
            order.update((key, n) for n, key in enumerate(reversed(chain)))
    if groups or not order:
        raise ValueError("incomplete export")
    return order


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("raw_dir", type=Path)
    args = parser.parse_args()
    rows = (json.loads(line) for f in sorted(args.raw_dir.glob("*.jsonl"))
            for line in f.read_text(encoding="utf-8").split("\n") if line.strip())
    ranks = branch_order(args.source, rows)
    target = args.raw_dir / "branch-order.json"
    payload = json.dumps(ranks, sort_keys=True, indent=1) + "\n"
    if not target.exists():
        with target.open("x", encoding="utf-8") as out:
            out.write(payload)
    if target.read_text(encoding="utf-8") != payload:
        raise ValueError("existing index differs, review before replacement")
    print(len(ranks))
