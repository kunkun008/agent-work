#!/usr/bin/env python3
"""两台设备都整理过知识库时怎么合并。

台账只会往后加，两边的记录都留下。页面里由工具生成的部分以远端为准，之后 context.py sync 会按台账重写，
这里只比较人写的内容。ours 是本机，theirs 是已经在远端的版本，base 是两边共同的旧版。
"""
from __future__ import annotations

import json

if __package__:
    from . import card_merge, kb_locale, kb_sync
else:
    import card_merge
    import kb_locale
    import kb_sync

LEDGER = ".agent-work/history.json"
RECORDS = (LEDGER, ".agent-work/aliases.json", ".agent-work/sync-manifest.json")
CHANGELOGS = {kb_locale.t("kb_changelog", lang) + ".md" for lang in ("zh", "en")}
ARCHIVES = tuple(kb_locale.t("kb_archive", lang) + "/" for lang in ("zh", "en"))
GENERATED = {"topic", "scope", "status", "updated", "aliases", "type", "summary"}
DECIDED = ("confirmed", "retired")


def merge_records(name, base, ours, theirs, stamp):
    """合并 .agent-work 里的一份记录，写法和平时保存的一样。"""
    base, ours, theirs = (json.loads(content or b'{"format": 1}') for content in (base, ours, theirs))
    if any(data.get("format", 1) != 1 for data in (base, ours, theirs)):
        raise ValueError("知识库数据版本不兼容。")
    if name == LEDGER:
        merged = merge_ledger(base, ours, theirs, stamp)
    elif name == RECORDS[1]:
        merged = merge_aliases(ours, theirs)
    else:
        return (json.dumps(merge_manifest(base, ours, theirs), ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    return (json.dumps(merged, ensure_ascii=False, sort_keys=True) + "\n").encode()


def pair(rows, others):
    """按内容逐条对上另一份台账，每条只用一次。返回 [(记录, 对上的那条或 None)]。"""
    def content(row):
        return json.dumps({k: v for k, v in row.items() if k not in ("n", "actor", "created", "resolved")}, sort_keys=True)
    left = {}
    for row in others:
        left.setdefault(content(row), []).append(row)
    return [(row, left[content(row)].pop(0) if left.get(content(row)) else None) for row in rows]


def merge_ledger(base, ours, theirs, stamp):
    """对方的编号不动，本机多出来的接在后面。两边改过同一个主题时，另排一条待核对。"""
    records, fresh, shared = [dict(row) for row in theirs.get("records", [])], [], set()
    for row, match in pair(ours.get("records", []), records):
        if match is None:
            fresh.append(dict(row))
            continue
        shared.add(id(match))
        if "resolved" in row:
            match.setdefault("resolved", row["resolved"])
    other = [row for row in records if id(row) not in shared]
    queued = {message for row in records for message in row.get("ids", [])}
    for row in fresh:
        if "ids" in row:
            row["ids"] = [message for message in row["ids"] if message not in queued]
    records += [row for row in fresh if row.get("ids", True)]
    for n, row in enumerate(records, 1):
        row["n"] = n

    here, there = ({(row["scope"], row["topic"]): row for row in side if row["kind"] in DECIDED} for side in (fresh, other))
    for key in sorted(here.keys() & there.keys()):
        both = [there[key], here[key]]
        if len({(row["kind"], row["text"]) for row in both}) == 1 or all(row.get("mode") == "append" for row in both):
            continue
        now = max((row for row in records if row["kind"] in DECIDED and (row["scope"], row["topic"]) == key),
                  key=lambda row: (row["date"][:10], row["n"]))
        records.append({"n": len(records) + 1, "kind": "draft", "scope": key[0], "topic": key[1], "source": "同步合并",
                        "date": stamp[:10], "created": stamp, "actor": "同步",
                        "text": "两台设备都改过这个主题：" + "；".join(
                            f"#{row['n']} {'停止沿用 ' if row['kind'] == 'retired' else ''}{row['text']}" for row in both)
                        + f"。现在按 #{now['n']} 算，请核对。"})

    base, ours, theirs = base.get("task_baseline", {}), ours.get("task_baseline", {}), {**theirs, "records": records}
    known = theirs.get("task_baseline", {})
    baseline = {card: card_merge.pick(base.get(card), ours.get(card), known.get(card), "ours")[0] for card in {**known, **ours}}
    return {**theirs, "task_baseline": {card: seen for card, seen in baseline.items() if seen is not None}}


def merge_aliases(ours, theirs):
    scopes = {scope: dict(topics) for scope, topics in theirs.get("scopes", {}).items()}
    for scope, topics in ours.get("scopes", {}).items():
        known = scopes.setdefault(scope, {})
        for topic, names in topics.items():
            known[topic] = list(dict.fromkeys([*known.get(topic, []), *names]))
    return {**theirs, "scopes": scopes}


def merge_manifest(base, ours, theirs):
    """页面清单。同一页两边都重写过时，两个校验值都认，免得误报成有人手改。"""
    merged = dict(theirs)
    for table in ("cards", "indexes", "scope_dirs"):
        base_rows, our_rows, their_rows = (data.get(table, {}) for data in (base, ours, theirs))
        rows, topics = {}, set()
        for name in {**their_rows, **our_rows}:
            mine = our_rows.get(name)
            row, both = card_merge.pick(base_rows.get(name), mine, their_rows.get(name), "theirs")
            if both and table != "scope_dirs":
                row = {**row, "pending_auto_sha256": mine["auto_sha256"]} if row and mine else row or mine
            topic = (row["scope"], row["topic"], row.get("locale")) if row and table == "cards" else name
            if row and topic not in topics:
                topics.add(topic)
                rows[name] = row
        merged[table] = rows
    return merged


def align(name, content, theirs):
    """把一页里由工具生成的部分换成远端的，剩下的差别就只有人写的内容。"""
    text, model = content.decode("utf-8"), theirs.decode("utf-8")
    header = kb_sync.frontmatter(model)
    first, last, _ = kb_sync.auto_span(model, header[2])
    start, end, _ = kb_sync.auto_span(text, kb_sync.frontmatter(text)[2])
    text = text[:start] + model[first:last] + text[end:]
    if name.startswith(ARCHIVES):
        fields = (kb_sync.FIELD.fullmatch(line) for _, _, line in header[1])
        values = {field[1]: json.loads(field[4]) for field in fields if field and field[1] in GENERATED}
        text = kb_sync.update_frontmatter(text, values, kb_sync.frontmatter(text))
    return text.encode("utf-8")
