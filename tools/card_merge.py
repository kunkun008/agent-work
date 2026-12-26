#!/usr/bin/env python3
"""两台设备都改了同一张卡：按分节合并，两边写的内容都留下。

一张卡是 (卡头, 标题行, 分节)。base 是两边共同的旧版，ours 是本机，theirs 是已经在远端的版本。
决定和日志只会往后加，所以都保留；摘要只能有一份，取较新的，另一份写进日志并要求核对。
"""
from __future__ import annotations

import hashlib
import json
import re

ROWS = {"用户决定", "注意事项"}
SPECIAL = {"updated", "mentions", "tags", "retired", "docs", "next", "reviewed_decisions"}
LABELS = {"title": "标题", "owner": "负责人", "status": "状态", "kb": "知识引用", "settle": "沉淀", "when": "重看条件"}


def pick(base, ours, theirs, newer):
    """三方取一：只有一边改过就用那一边。返回 (值, 两边是否都改了且不同)。"""
    if ours == theirs or ours == base:
        return theirs, False
    if theirs == base:
        return ours, False
    return (ours if newer == "ours" else theirs), True


def rows(text):
    return [r.rstrip() for r in re.split(r"(?m)(?=^- \[\d+\] )", text.strip()) if r.strip()]


def number(row):
    found = re.match(r"- \[(\d+)\] ", row)
    return int(found[1]) if found else 0


def merge_rows(base, ours, theirs):
    """对方的编号不动，本机新加的接着往后编。返回 (正文, 本机旧编号到新编号)。"""
    base, ours, theirs = rows(base), rows(ours), rows(theirs)
    known, last, moved = {*base, *theirs}, max(map(number, [*base, *theirs]), default=0), {}
    extra = [r for r in ours if r not in known]
    for row in extra:
        if number(row):
            last += 1
            moved[str(number(row))] = str(last)
    renamed = []
    for row in extra:
        row = re.sub(r"⟦替代:(\d+)⟧", lambda m: f"⟦替代:{moved.get(m[1], m[1])}⟧", row)
        renamed.append(re.sub(r"\A- \[(\d+)\] ", lambda m: f"- [{moved[m[1]]}] ", row))
    return "\n".join([r for r in renamed if not number(r)] + theirs + [r for r in renamed if number(r)]), moved


def merge_log(base, ours, theirs):
    """两边新增的日志按时间排在一起，相同的只留一条。"""
    def entries(text):
        return [e.rstrip() for e in re.split(r"(?m)(?=^- \d{4}-\d\d-\d\d \d\d:\d\d )", text.strip()) if e.strip()]
    base, ours, theirs = set(entries(base)), entries(ours), entries(theirs)
    fresh = [e for e in theirs if e not in base] + [e for e in ours if e not in base and e not in set(theirs)]
    return "\n".join([e for e in theirs if e in base] + sorted(fresh, key=lambda e: e[2:18]))


def merge_outputs(base, ours, theirs, newer):
    """成品清单：每个路径一行。"""
    def table(text):
        return {re.split(r"\s*｜", line.strip()[2:])[0]: line.strip() for line in text.splitlines() if line.strip().startswith("- ")}
    base, ours, theirs = table(base), table(ours), table(theirs)
    out = [pick(base.get(k), ours.get(k), theirs.get(k), newer)[0] for k in dict.fromkeys([*theirs, *ours])]
    return "\n".join(line for line in out if line)


def merge_set(base, ours, theirs):
    split = lambda text: [x for x in re.split(r"[,，、;；\s]+", text or "") if x]
    base, ours, theirs = split(base), split(ours), split(theirs)
    gone = {x for x in base if x not in ours}
    return [x for x in dict.fromkeys([*theirs, *(x for x in ours if x not in base)]) if x not in gone]


def docs_of(text):
    return dict(pair.strip().split("=", 1) for pair in (text or "").split(";") if "=" in pair)


def closed(head):
    return head.get("status") in ("done", "cancelled")


def merge_card(base, ours, theirs, stamp):
    """返回 (合并后的卡, 要人核对的原因列表)。列表为空说明两边改动互不相干。"""
    (bh, bt, bs), (oh, ot, os_), (th, tt, ts) = base or ({}, "", {}), ours, theirs
    newer = "ours" if oh.get("updated", "")[:16] > th.get("updated", "")[:16] else "theirs"
    other_updated = (th if newer == "ours" else oh).get("updated", "")
    head, sections, lost, reasons = {}, {}, [], []

    def one_line(text):
        return " / ".join(line.strip() for line in (text or "").splitlines() if line.strip()) or "空"

    def choose(b, o, t, label):
        value, clash = pick(b, o, t, newer)
        if clash:
            lost.append(f"{label}：{one_line(t if newer == 'ours' else o)}")
        return value

    # 只加不改的分节
    moved, renamed = {}, []
    for name in dict.fromkeys([*ts, *os_]):
        b, o, t = (side.get(name, "") for side in (bs, os_, ts))
        if name in ROWS:
            sections[name], moved[name] = merge_rows(b, o, t)
            if changes := [f"[{x}]→[{y}]" for x, y in moved[name].items() if x != y]:
                renamed.append(f"{name} " + "、".join(changes))
        elif name == "日志":
            sections[name] = merge_log(b, o, t)
        elif name == "成品":
            sections[name] = merge_outputs(b, o, t, newer)
        elif name != "摘要":
            sections[name] = choose(b, o, t, name)

    # 卡头
    for key in dict.fromkeys([*th, *oh]):
        if key not in SPECIAL:
            value = choose(bh.get(key), oh.get(key), th.get(key), LABELS.get(key, key))
            if value is not None:
                head[key] = value
    title_line = tt if head.get("title") == th.get("title") else ot
    head["updated"] = max(oh.get("updated", ""), th.get("updated", ""), key=lambda v: v[:16])
    if "mentions" in oh or "mentions" in th:
        count = lambda h: int(h.get("mentions") or bh.get("mentions") or 1)
        head["mentions"] = str(count(th) + count(oh) - count(bh))
    if tags := merge_set(bh.get("tags"), oh.get("tags"), th.get("tags")):
        head["tags"] = th["tags"] if set(tags) == set(merge_set("", "", th.get("tags"))) else ",".join(tags)
    notes = moved.get("注意事项", {})
    known = set(merge_set("", "", bh.get("retired")))
    mine = ",".join(n if n in known else notes.get(n, n) for n in merge_set("", "", oh.get("retired")))
    if retired := merge_set(bh.get("retired"), mine, th.get("retired")):
        head["retired"] = ",".join(retired)
    b, o, t = (docs_of(h.get("docs")) for h in (bh, oh, th))
    docs = {k: choose(b.get(k), o.get(k), t.get(k), f"{k} 文档") for k in dict.fromkeys([*t, *o])}
    if docs := {k: v for k, v in docs.items() if v}:
        head["docs"] = "; ".join(f"{k}={v}" for k, v in docs.items())

    # 摘要和下一步是一体的，只能整份取一边
    states = [(s.get("摘要", ""), h.get("next", "")) for h, s in ((bh, bs), (oh, os_), (th, ts))]
    state, clash = pick(*states, newer)
    if clash:
        loser = states[2] if newer == "ours" else states[1]
        lost.append(f"摘要：{one_line(loser[0])}；下一步：{loser[1]}")
        reasons.append("两边都改了摘要")
    decided = lambda s: set(rows(s.get("用户决定", ""))) - set(rows(bs.get("用户决定", "")))
    new_ours, new_theirs = decided(os_) - decided(ts), decided(ts) - decided(os_)
    if state != states[0] and not clash and ((state == states[1] and new_theirs) or (state == states[2] and new_ours)) \
            and states[1] != states[2]:
        reasons.append("摘要没有包含另一边的新决定")

    # 一边结案，另一边还有新决定或新摘要：先重新打开，免得新内容埋进归档
    if closed(oh) != closed(th):
        (dh, ds), (kh, kstate, fresh) = ((oh, os_), (th, states[2], new_theirs)) if closed(oh) \
            else ((th, ts), (oh, states[1], new_ours))
        if fresh or kstate != states[0] or kh.get("status") != bh.get("status"):
            for key in ("status", "resume_status"):
                head.pop(key, None)
                if key in kh:
                    head[key] = kh[key]
            state = kstate
            result = one_line(ds.get("结案结果", "未写"))
            sections.pop("结案结果", None)
            lost.append(f"另一边已把这张卡结案，结论：{result}")
            reasons = ["一边已结案，另一边还有新内容"]
        else:
            head["status"], state = dh["status"], (ds.get("摘要", ""), "none")
            head.pop("resume_status", None)
    sections["摘要"], head["next"] = state

    if closed(head):
        reasons = []
    if reasons:
        head["pending_review"] = "yes"
    prefix, digests = "", {h.get("reviewed_decisions") for h in (bh, oh, th)} - {None}
    for row in rows(sections.get("用户决定", "")):
        prefix = (prefix + "\n" + row).strip()
        if hashlib.sha256(prefix.encode()).hexdigest() in digests:
            head["reviewed_decisions"] = hashlib.sha256(prefix.encode()).hexdigest()
    said = [f"保留较新的一份，另一份（{other_updated}）的内容：" + "；".join(lost)] if lost else []
    said += ["本机新增条目的编号顺延：" + "；".join(renamed)] if renamed else []
    if said:
        entry = f"- {stamp} 同步合并：两台设备都改了这张卡。" + "。".join(said)
        sections["日志"] = (sections.get("日志", "") + "\n" + entry).strip()
    return (head, title_line, sections), reasons


def merge_records(ours, theirs):
    """原文记录一行一条，只会增加：保留对方的顺序，把本机多出来的接在后面。"""
    def key(line):
        try:
            return json.loads(line).get("id") or line
        except (ValueError, AttributeError):
            return line
    lines = [line for line in theirs.splitlines() if line.strip()]
    seen = set(map(key, lines))
    lines += [line for line in ours.splitlines() if line.strip() and key(line) not in seen]
    return "\n".join(lines) + "\n"


def merge_json(ours, theirs):
    """进度记录：两边的键都留，同一个键取较大的值。"""
    if isinstance(ours, dict) and isinstance(theirs, dict):
        return {k: merge_json(ours[k], theirs[k]) if k in ours and k in theirs else theirs.get(k, ours.get(k))
                for k in dict.fromkeys([*theirs, *ours])}
    return max(ours, theirs) if type(ours) is type(theirs) and isinstance(ours, (str, int, float)) else theirs
