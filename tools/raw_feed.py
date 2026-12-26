"""Chats inside a consolidation run: export them, queue what the person said, quote it back for review.

The ledger keeps message ids only. The words stay in raw/, so a line removed there is gone everywhere.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import functools
import json
from pathlib import Path
import subprocess
import sys

import kb_sync
import raw_ref
import tm

APPS = ("openmausbot",)
ADAPTERS = Path(__file__).resolve().parent.parent / "adapters"
BATCH_LINES, BATCH_CHARS = 20, 6000
LINE_CHARS = 1500
SHORT = 30  # "可以" means nothing without the question it answers.


def apps(cfg: dict) -> list[str]:
    """Apps this device exports by itself. It takes the extended mode, the raw layer and an explicit choice."""
    if cfg.get("knowledge") != "extended" or cfg.get("raw") != "on":
        return []
    return [app for app in APPS if app in cfg.get("raw_auto", {})]


def export(cfg: dict) -> bool:
    """Bring raw/ up to date. False when something could not be exported; the exporter has said what."""
    complete = True
    for app in apps(cfg):
        sys.stdout.flush()
        run = subprocess.run([sys.executable, "-B", "-I", str(ADAPTERS / f"export_{app}.py"), "--configured",
                              "--out-root", str(tm.ROOT / "raw")])
        complete = complete and run.returncode == 0
    return complete


def publish(cfg: dict) -> None:
    """Commit the raw files, unless the person keeps raw/ out of Git."""
    if exported := apps(cfg):
        paths = [tm.ROOT / "raw" / name for name in (*exported, "cursors.json")]
        tm.git_commit_paths("raw: chat export", tm.trackable_docs([p for p in paths if p.exists()]), auto_push=True)


@functools.lru_cache(maxsize=None)
def chats(app: str, first: str = "", last: str = "9999-99") -> dict[str, list[dict]]:
    """Messages per chat, oldest first, from the month files between two months."""
    folder = kb_sync.safe_path(tm.ROOT, f"raw/{app}")
    found = defaultdict(list)
    for path in sorted(folder.glob("????-??.jsonl")):
        if first <= path.stem <= last:
            with kb_sync.safe_path(folder, path.name).open(encoding="utf-8-sig") as stream:
                for line in stream:
                    if line.strip():
                        row = json.loads(line)
                        found[row["thread"]].append(row)
    for rows in found.values():
        rows.sort(key=lambda row: row["ts"])
    return found


def batches(messages: list[dict]):
    batch, size = [], 0
    for message in messages:
        length = min(len(raw_ref.visible(message["text"])), LINE_CHARS)
        if batch and (len(batch) == BATCH_LINES or size + length > BATCH_CHARS):
            yield batch
            batch, size = [], 0
        batch.append(message)
        size += length
    if batch:
        yield batch


def candidates(cfg: dict, records: list[dict]) -> list[dict]:
    """The person's lines that no earlier run has queued, in batches per chat. The queued ids are the watermark."""
    found = []
    for app in apps(cfg):
        queued = {ref for row in records if row["kind"] == "quotes" for ref in row["ids"]}
        start = cfg["raw_auto"][app].get("review_since")
        start = datetime.fromisoformat(start) if start else None
        # A copied chat holds the earlier lines again under its own ids. Same words at the same moment are one line.
        said = lambda m: (m["ts"], raw_ref.visible(m["text"]))
        seen = {said(m) for messages in chats(app).values() for m in messages if m["id"] in queued}
        for thread, messages in chats(app).items():
            new = [m for m in messages if m["speaker"] == "user" and said(m) not in seen
                   and (not start or datetime.fromisoformat(m["ts"]) >= start)]
            seen.update(map(said, new))
            found += [(batch[0]["ts"], {
                "kind": "quotes", "source": f"{app}:{thread}", "app": app, "topic": batch[-1]["topic"],
                "scope": batch[-1]["scope"], "from": batch[0]["date"], "date": batch[-1]["date"],
                "ids": [m["id"] for m in batch]}) for batch in batches(new)]
    return [row for _, row in sorted(found, key=lambda item: item[0])]


def quote(row: dict) -> str:
    """The person's lines of one batch, read from raw/ now."""
    messages = chats(row["app"], row["from"][:7], row["date"][:7]).get(row["source"].partition(":")[2], [])
    place = {message["id"]: n for n, message in enumerate(messages)}
    lines = []
    for ref in row["ids"]:
        if ref not in place:
            lines.append(f"{ref}\n本机没有这条原文，可能还没同步，也可能已从原文层删掉。")
            continue
        n = place[ref]
        text = raw_ref.visible(messages[n]["text"])
        answers = raw_ref.ANSWERS.search(messages[n]["text"])
        before = place.get(answers[1]) if answers else None
        if before is None and len(text) <= SHORT and n and messages[n - 1]["speaker"] != "user":
            before = n - 1
        if before is not None:
            lines.append("（下面这句是在回这条，只显示结尾：" + " ".join(raw_ref.visible(messages[before]["text"]).split())[-200:] + "）")
        if len(text) > LINE_CHARS:
            text = f"{text[:LINE_CHARS]}……（后面还有 {len(text) - LINE_CHARS} 字，看全文：python3 tools/tm.py trace --ref {ref}）"
        lines.append(f"{messages[n]['ts'][5:16].replace('T', ' ')} {ref}\n{text}")
    return "\n".join(lines)
