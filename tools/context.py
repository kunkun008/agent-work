#!/usr/bin/env python3
"""Personal context. Explicit sources, immutable revisions, scoped reading."""
import argparse
import contextlib
import datetime
import hashlib
import io
from itertools import chain
import json
import re
import sys
from pathlib import Path

# Keep read-only commands from creating bytecode for sibling modules.
sys.dont_write_bytecode = True
# Resolve our sibling even when Python was launched with -I.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import kb_canonical
import kb_lint
import kb_locale
import kb_safety
import kb_sync
import raw_feed
import tm


QUEUE_CHARS = 20_000  # Clients cut longer command output, and a cut item would never be reviewed.


def pack(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def digest(value):
    return hashlib.sha256(pack(value).encode()).hexdigest()


def label(value):
    if not re.fullmatch(r"[\w.-]{1,80}", value):
        tm.die("范围须为简短的岗位或项目标识。", 2)
    return value


def historic_date(value):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
            raise ValueError
        datetime.date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("日期格式为有效的 YYYY-MM-DD")
    return value


PENDING = ("task", "excerpt", "quotes", "draft")


def pending_sources(*, active_only=False, since=None):
    if tm.conflicts(tm.card_locations()):
        tm.die("先消解同号任务。",2)
    for card in tm.iter_all_cards(include_archive=not active_only):
        h, sections = card["head"],card["sections"]
        if since and h["updated"][:10] < since:
            continue
        key = h["id"]
        tm.domain_of(key)
        if Path(card["path"]).stem != key:
            tm.die("任务编号与文件名不一致。",2)
        # Keep a compact pointer plus evidence, not an extra copy of the full log.
        pending = {"summary":sections["摘要"],"decisions":"\n".join(tm.active_decisions(sections.get("用户决定","")).values()),
                   "review":tm.needs_review(h,sections),"unread":card["unread_inbox"],
                   "next":tm.visible_step(h,sections),"status":h["status"],"revision":digest(card),
                   "latest":"\n".join(sections.get("日志","").splitlines()[-3:]),"history":card["path"],"source":key,"date":h["updated"],"scope":h["domain"],
                   "topic":h["title"],"kind":"task"}
        yield pending


def clean_private(fields):
    cleaned = {}
    fully_private = False
    for key, value in fields.items():
        if value is None:
            cleaned[key] = None
            continue
        try:
            cleaned[key], hidden = kb_safety.strip_private(value)
        except kb_safety.PrivateTagError:
            tm.die("私密标签未成对，未导入任何记录。", 2)
        fully_private |= hidden
    return None if fully_private else cleaned


def feed_sources(feed):
    required = {"id", "topic", "text", "scope", "date"}
    optional = ("speaker", "thread", "ts", "source_app")
    events, seen = [], set()
    with Path(feed).open(encoding="utf-8-sig") as stream:
        for raw in stream:
            if not raw.strip():
                continue
            event = json.loads(raw)
            if (not isinstance(event, dict) or not required <= event.keys() <= required.union(optional)
                    or not all(isinstance(x, str) and x.strip() for x in event.values())):
                tm.die("摘录须包含 id、topic、text、scope、date 五个非空字符串，可附 speaker、thread、ts、source_app。", 2)
            event = clean_private(event)
            if event is None:
                continue
            for key in optional:
                if key in event:
                    value = event[key]
                    if any(ord(char) < 32 or ord(char) == 127 for char in value):
                        tm.die("摘录扩展字段须为单行文字。", 2)
                    event[key] = tm.one_line(value, key)
            event["id"] = tm.one_line(event["id"], "摘录编号")
            if event["id"] in seen:
                tm.die("同一批次摘录 ID 重复。", 2)
            seen.add(event["id"])
            datetime.date.fromisoformat(event["date"])
            event["scope"] = label(event["scope"])
            event["source"] = event.pop("id")
            events.append(dict(event, kind="excerpt"))
    return events


def show(row, status=""):
    kind={"task":"卡片候选","excerpt":"摘录候选","quotes":"本人原话","draft":"未确认","observation":"AI 阶段观察",
          "confirmed":"本人确认","retired":"停止沿用"}[row["kind"]]
    if status and row.get("mode") == "append":
        status += " · append"
    print(f"## {row['topic']} · {kind}" + (" · "+status if status else ""))
    print(f"{row['date']} · {row['scope']} · {row['source']} · {row['actor']} · #{row['n']}")
    if row["kind"]=="task":
        if row.get("review") or row.get("unread"):
            print("需先读原卡核对决定或未读留言。")
        print(row["status"],row["summary"],row["decisions"],row["next"],row.get("latest",""),row.get("history",""),sep="\n")
    elif row["kind"]=="quotes":
        print(raw_feed.quote(row))
    else:
        if row["kind"] == "excerpt":
            details = [f"{key}={row[key]}" for key in ("speaker", "source_app", "thread", "ts")
                       if key in row]
            if details:
                print(" · ".join(details))
        print(row["text"])
    if (row["kind"] in ("confirmed", "retired") and row.get("created")
            and row["date"][:10] < row["created"][:10]):
        print("补录时间 · " + row["created"])
    if row.get("_retries"):
        print("重复记录保留在原件 · "+", ".join("#"+str(n) for n in row["_retries"]))
    if row.get("consent"):
        print("本次导入依据 · "+row["consent"])
    if row.get("reason") and row["kind"] in ("confirmed","retired"):
        print("本人说明的缘由 · "+row["reason"])
    if row.get("confirmation"):
        print("确认依据 · "+row["confirmation"])
    print()


def waiting(rows, scope=None):
    return [row for row in rows if row["kind"] in PENDING and "resolved" not in row and (not scope or row["scope"] == scope)]


def next_batch(pending, limit=None):
    """The candidates that fit on one screen, with their text."""
    used, batch = 0, []
    for row in pending[:limit]:
        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            show(row)
        text = buffer.getvalue()
        if batch and used + len(text) > QUEUE_CHARS:
            break
        batch.append((row, text))
        used += len(text)
    return batch


def show_queue(pending, limit):
    """Returns the line that says how many are left. Silence would read like a command that failed."""
    if not pending:
        return "没有待核对的内容。"
    batch = next_batch(pending, limit)
    print("".join(text for _, text in batch), end="")
    left = len(pending) - len(batch)
    return (f"还有 {left} 条待核对。先把这批写进卡或知识页，用 resolve 销掉，再运行 queue 取下一批。"
            if batch and left else None)


def refuse_unseen(rows, items):
    """The person's words are closed batch by batch. Closing them all at the end is how lines get lost."""
    quotes = [row for row in items if row["kind"] == "quotes"]
    scopes = {None, *(row["scope"] for row in quotes)} if quotes else ()
    current = {row["n"] for scope in scopes for row, _ in next_batch(waiting(rows, scope))}
    if early := [f"#{row['n']}" for row in quotes if row["n"] not in current]:
        tm.die(f"{'、'.join(early[:5])}{' 等' if len(early) > 5 else ''} 还没轮到。先把 queue 现在显示的这批写完、销掉，再取下一批。", 2)


def decision_status(row, cutoff):
    if cutoff:
        status = "有效" if row["kind"] == "confirmed" else "已撤销"
        return f"截至查询日{status}（{cutoff}，按已有资料）"
    return "当前有效" if row["kind"] == "confirmed" else "当前已撤销"


def same_decision(left, right):
    # A second source, a different day or an intervening reversal is meaningful.
    return (left["date"][:10]==right["date"][:10] and
            all(left.get(k)==right.get(k) for k in
                ("kind","scope","topic","text","source","confirmation","reason","mode","delta")))


def visible_revisions(records):
    """Fold only adjacent retries per topic in the view. Keep every stored record."""
    last={}
    for row in sorted(records,key=lambda r:(r["date"][:10],r["n"])):
        if row["kind"]=="observation":
            yield row
            continue
        key=row["scope"],row["topic"]
        prev=last.get(key)
        if prev and same_decision(prev,row):
            prev.setdefault("_retries",[]).append(row["n"])
            continue
        last[key]=dict(row)
        yield last[key]


def topic_names(rows, scope):
    return sorted({row["topic"] for row in rows
                   if row["scope"] == scope and row["kind"] in ("confirmed", "retired", "observation", "draft")})


def aliases_command(a, rows, path, aliases):
    canonical = tm.one_line(a.canonical, "规范主题") if a.canonical is not None else None
    scope = label(a.scope)
    if a.aliases:
        names = [tm.one_line(name, "主题别名") for name in a.aliases]
        for name in [canonical, *names]:
            tm.refuse_secrets(name, "主题或别名")
            tm.refuse_mojibake(name, "主题或别名")
            clean, private = kb_safety.strip_private(name)
            if private or clean != name:
                tm.die("主题别名不能包含私密区段。", 2)
        if kb_canonical.register_aliases(aliases, scope, canonical, names, topic_names(rows, scope)):
            tm.atomic_write(path, pack(aliases))
    registered = aliases["scopes"].get(scope, {})
    topics = [canonical] if canonical is not None else sorted(registered)
    if not topics:
        print(f"{scope} 范围内暂无已登记别名。")
    for topic in topics:
        print(f"{scope} · {topic}")
        for alias in registered.get(topic, []):
            print(alias)


def matching_topics(visible, scopes, query, aliases):
    if not query:
        return visible
    results = []
    for scope in scopes:
        scoped = [row for row in visible if row["scope"] == scope]
        known = {row["topic"] for row in scoped}
        scoped_aliases = aliases["scopes"].get(scope, {})
        # Legacy substring search remains available when exact lookup finds no topic.
        canonical, _ = kb_canonical.resolve_topic(
            scope, query, sorted(known), {"scopes": {scope: {
                name: names for name, names in scoped_aliases.items() if name in known
            }}}
        )
        results.extend(row for row in scoped
                       if (row["topic"] == canonical if canonical else query.casefold() in row["topic"].casefold()))
    return results


def process(a, path):
    state = json.loads(path.read_text(encoding="utf8")) if path.exists() else {"format":1,"records":[]}
    if state.get("format")!=1:
        tm.die("知识记录版本不兼容。",2)
    rows=state["records"]
    aliases_path = path.with_name("aliases.json")
    aliases = (kb_canonical.load_aliases(aliases_path)
               if a.cmd in ("alias", "add", "read", "review") else {})
    if a.cmd == "alias":
        aliases_command(a, rows, aliases_path, aliases)
        return
    now=tm.now_str()
    def save():
        tm.atomic_write(path,pack(state))
    def add(event):
        row=dict(event,n=len(rows)+1,actor=tm.default_actor(a.who),created=now)
        tm.refuse_secrets(pack(row),f"{row['source']} " if row["kind"]=="task" else "知识记录")
        rows.append(row)
    if a.cmd=="collect":
        latest = {row["source"]: row["fingerprint"] for row in rows
                  if row["kind"] == "task" and "fingerprint" in row}
        baseline = state.get("task_baseline", {}).copy()
        imported = {(row["source"], row["fingerprint"]) for row in rows
                    if row["kind"] == "excerpt" and "fingerprint" in row}
        before = len(rows)
        baselined = 0
        tasks = pending_sources(active_only=a.active_only, since=a.since)
        for event in chain(tasks, a.feed_events):
            source = event["source"]
            fingerprint = digest(event)
            if event["kind"] == "task":
                if a.baseline:
                    baseline[source] = fingerprint
                    baselined += 1
                    continue
                if fingerprint == baseline.get(source, latest.get(source)):
                    continue
                baseline.pop(source, None)
            else:
                if (source, fingerprint) in imported:
                    continue
                if a.once:
                    event["consent"] = a.once
            add(dict(event, fingerprint=fingerprint))
        if not a.baseline and not a.feed:
            # The exporter has screened these. Ids are random, and one that looks like a key must not stop the run.
            for event in raw_feed.candidates(tm.settings(), rows):
                rows.append(dict(event, n=len(rows)+1, actor=tm.default_actor(a.who), created=now))
        if baseline != state.get("task_baseline", {}):
            state["task_baseline"] = baseline
            save()
        elif len(rows) > before:
            save()
        if a.baseline:
            print("已核对基线任务卡", baselined)
        print("新增候选", len(rows)-before, "；未自动定稿。")
        if a.feed:
            print("明确授权存入知识的定稿另用 add --kind confirmed --scope 范围 --confirmation 依据，按历史顺序逐条保存。仅存观点不自动产生跟进任务。")
    elif a.cmd=="add":
        if a.kind in ("confirmed","retired") and not (a.confirmation or "").strip():
            tm.die("请用 --confirmation 给出本人明确表态的依据。推测请作为 draft 或 observation。",2)
        if a.reason is not None and a.kind not in ("confirmed","retired"):
            tm.die("本人明确说明的原因随定稿或撤销保存，AI 猜测单列观察。",2)
        if a.date and a.date>now[:10]:
            tm.die("历史记录不能用未来日期。未来计划请记入任务卡。",2)
        scope = label(a.scope)
        query = tm.one_line(a.topic, "主题")
        known = topic_names(rows, scope)
        registered = aliases["scopes"].get(scope, {})
        canonical, _ = kb_canonical.resolve_topic(scope, query, sorted(set(known) | set(registered)), aliases)
        if canonical is None:
            near = kb_canonical.find_near_duplicates(query, known)
            if near:
                print("相近主题，请核对后决定是否登记别名：" + "、".join(near))
        item = dict(topic=canonical or query, text=tm.one_line(a.text, "内容"),
                    scope=scope, source=tm.one_line(a.source, "出处"),
                    date=a.date or now, kind=a.kind, confirmation=a.confirmation)
        if a.reason is not None:
            item["reason"] = tm.one_line(a.reason, "本人说明")
        tm.refuse_mojibake(pack(item), "知识记录")  # Typed here just now. Cards and excerpts come as they are.
        replaces_current = False
        if a.kind in ("confirmed","retired"):
            decisions = [row for row in rows if row["kind"] in ("confirmed", "retired")
                         and row["scope"] == scope and row["topic"] == item["topic"]]
            day = item["date"][:10]
            prev = max((row for row in decisions if row["date"][:10] <= day),
                       key=lambda row: (row["date"][:10], row["n"]), default=None)
            if a.append:
                if prev is None or prev["kind"] != "confirmed":
                    tm.die("--append 需要该主题在指定日期或之前有有效定稿。", 2)
                item.update(mode="append", delta=item["text"], text=prev["text"])
            if prev and same_decision(prev,item):
                print(f"已存在 #{prev['n']}，同日同源的相同决定未重复写入。")
                return
            if a.append:
                item["text"] = f"{prev['text'].rstrip('。；;')}；{item['delta']}"
            replaces_current = (a.kind == "confirmed" and not a.append
                                and prev is not None and prev["kind"] == "confirmed"
                                and all(row["date"][:10] <= day for row in decisions))
        add(item)
        save()
        print("已新增 #"+str(len(rows)))
        if replaces_current:
            print("提示：该主题原有当前定稿已由新定稿替代；若旧内容仍同时生效，可改用 --append 或在正文合并写出。")
        if a.kind in ("confirmed", "retired") and a.date and a.date < now[:10]:
            print(f"已补录 {a.date} 的决定。若先前查过历史，请按原主题、范围和 --as-of 截止日重新查询，再单独核对当前值。")
    elif a.cmd=="resolve":
        if not all(1<=number<=len(rows) for number in a.number):
            tm.die("找不到候选。",2)
        items=[rows[number-1] for number in dict.fromkeys(a.number)]
        if any(item["kind"] not in PENDING or "resolved" in item for item in items):
            tm.die("仅允许处理未结候选。",2)
        refuse_unseen(rows, items)
        resolution=dict(at=now,actor=tm.default_actor(a.who),reason=tm.one_line(a.reason,"处理依据"))
        tm.refuse_secrets(pack(resolution),"处理依据")
        for item in items:
            item["resolved"]=resolution
        save()
        print("已核对，原候选保留。")
    elif a.cmd=="queue":
        return show_queue(waiting(rows, a.scope), a.limit)
    else:
        allowed={"public",*a.scope}
        # Backfilled evidence belongs on its original day.
        visible = [x for x in rows if x["kind"] in ("confirmed", "retired", "observation")
                   and x["scope"] in allowed and (not a.as_of or x["date"][:10] <= a.as_of)]
        matches = list(visible_revisions(matching_topics(visible, sorted(allowed), a.topic, aliases)))
        if a.cmd=="read" and a.topic and not any(
                x["kind"]!="observation" or a.observations for x in matches):
            if a.as_of:
                print(f"截至 {a.as_of}，在所查范围内未找到可显示的资料。")
                print("这里只有用 add 存过的定稿，查不到不等于当时没有决定。任务上的决定用 tm.py find 主题 --all 找到卡，再看 brief 卡号 --full。")
            if a.scope:
                print("该范围未匹配到主题。项目名可能与主题名不同，保留 --scope 和日期条件，改用 read --topics 查看有效主题，再查具体主题。")
            else:
                print("公共范围未找到可显示的记录。已获授权的项目或岗位请指定 --scope 标识。")
        if a.history or a.cmd=="review":
            # Only visible revisions up to the query day can supersede each other.
            next_revision={}
            labels={}
            for row in reversed(matches):
                if row["kind"] not in ("confirmed","retired"):
                    continue
                key=row["scope"],row["topic"]
                if key in next_revision:
                    labels[row["n"]]=f"已由 #{next_revision[key]} 取代"
                else:
                    labels[row["n"]] = decision_status(row, a.as_of)
                next_revision[key]=row["n"]
            for row in matches:
                if row["kind"] in ("confirmed","retired") or (a.observations and row["kind"]=="observation"):
                    show(row,labels.get(row["n"],""))
        else:
            latest={(x["scope"],x["topic"]):x for x in matches if x["kind"] in ("confirmed","retired")}
            for row in latest.values():
                if a.topics:
                    if row["kind"]=="confirmed":
                        print(f"{row['scope']} · {row['topic']}")
                elif a.as_of:
                    show(row, decision_status(row, a.as_of))
                elif row["kind"]=="confirmed":
                    show(row)
        if a.cmd=="review" and not a.as_of:
            print("## 未授权执行的搁置事项")
            for _,head,_,_ in tm.all_active_cards():
                if (tm.status_of(head)=="parked" and (not a.scope or head["domain"] in allowed)
                        and (not a.topic or a.topic.casefold() in head["title"].casefold())):
                    print(head["id"],head["title"],head.get("when",""))


def sync_command(a, root, language):
    status = 0
    if a.check:
        report = kb_sync.sync(root, lang=language, check_only=True)
        show_report(report)
    else:
        with tm.repo_lock(), kb_sync.writer_lock(root, tm.repo_lock):
            locale = kb_locale.layout_locale(root, language)
            note_path = kb_sync.safe_path(root, kb_locale.t("kb_changelog", locale) + ".md") if a.note is not None else None
            if note_path is not None and note_path.exists() and not note_path.is_file():
                tm.die("更新记录须为普通文件。", 2)
            report = kb_sync.sync(root, lang=language, force=a.force_sync)
            if not report["conflicts"]:
                if a.note is not None:
                    append_sync_note(note_path, a.note)
                if a.lint:
                    if kb_sync.short_page_layout(root):
                        status = kb_lint.audit(root, write=True)
                    else:
                        print("提示：当前知识库采用其他布局，已跳过 --lint。")
            show_report(report)
            tm.rebuild_catalog()
            if changed := tm.changed_knowledge()[0]:
                tm.git_commit_paths("knowledge: update", changed, auto_push=True)
    return bool(report["conflicts"] or status)


def show_report(report):
    for relative, state in report["pages"].items():
        print(f"{state} · {relative}")
    for archive, pages in report["linked_pages"].items():
        print(f"提示：已更新 {archive}，请核对关联短页是否需要同步：{'、'.join(pages)}")


def append_sync_note(path, note):
    if not path.is_file():
        return
    previous = path.read_bytes()
    ending = re.search(rb"\r\n|\n|\r", previous)
    newline = ending[0] if ending else b"\n"
    separator = newline if previous and not previous.endswith((b"\r", b"\n")) else b""
    entry = f"- {tm.now_str()[:10]}：{note}".encode("utf-8")
    kb_sync.atomic_bytes(path, previous + separator + entry + newline)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest="cmd",required=True)
    c=sub.add_parser("collect",help="先导出已选定的对话原文，再把新的本人原话和卡片变化排进待核对，可另给授权摘录")
    c.add_argument("--baseline", action="store_true", help="记录当前任务卡水位线，无需入队")
    c.add_argument("--active-only", action="store_true", help="不采集归档卡")
    c.add_argument("--since", type=historic_date, help="仅采集此日期起更新的任务卡")
    c.add_argument("--feed",help="已脱敏授权 JSONL。仅本次授权时加 --once 出处，不改设置")
    c.add_argument("--once",help="本次指定文件的授权出处，需与 --feed 同用")
    c.add_argument("--as",dest="who")
    c=sub.add_parser("add",help="追加观点或观察")
    c.add_argument("topic")
    c.add_argument("text")
    c.add_argument("--kind",choices=("confirmed","draft","observation","retired"),required=True)
    c.add_argument("--append", action="store_true", help="保留有效定稿并追加本次确认的内容")
    c.add_argument("--source",required=True)
    c.add_argument("--scope",default="public")
    c.add_argument("--confirmation",help="定稿 confirmed 或停止沿用 retired 必填本人确认的依据")
    c.add_argument("--date",type=historic_date,help="有证据的原始日期 YYYY-MM-DD；记录时间另存")
    c.add_argument("--reason",help="仅本人明确说明的变化缘由，随确认或撤销保存")
    c.add_argument("--as",dest="who")
    c=sub.add_parser("queue")
    c.add_argument("--scope")
    c.add_argument("--limit", type=tm.nonnegative_int, help="最多显示 N 条候选")
    c.add_argument("--fenced", action="store_true", help="将结果放入不可信数据围栏")
    c=sub.add_parser("alias", help="登记或查询范围内的主题别名")
    c.add_argument("canonical", nargs="?")
    c.add_argument("aliases", nargs="*")
    c.add_argument("--scope", default="public")
    c.add_argument("--list", action="store_true")
    c=sub.add_parser("sync", help="同步已确认的知识，并保留 Markdown 手写区")
    mode=c.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--force-sync", action="store_true")
    c.add_argument("--lint", action="store_true", help="同步后检查短页与档案并更新目录")
    c.add_argument("--note", help="同步后向已有更新记录追加一行")
    c=sub.add_parser("lint", help="检查短页与档案，默认只读")
    kb_lint.add_options(c)
    c=sub.add_parser("resolve")
    c.add_argument("number",type=int,nargs="+",help="候选编号，可一次写多个")
    c.add_argument("--reason",required=True)
    c.add_argument("--as",dest="who")
    for cmd in ("read","review"):
        c=sub.add_parser(cmd)
        c.add_argument("topic",nargs="?")
        c.add_argument("--scope",action="append",default=[],help="默认仅公共知识。指定已授权的岗位或项目，可重复")
        if cmd=="read":
            c.add_argument("--topics",action="store_true",help="仅列所选范围和日期有效的定稿主题，不展开内容")
        c.add_argument("--history",action="store_true")
        c.add_argument("--as-of",type=historic_date,help="按资料日期回看截至当日的观点，不包含今天的待办")
        c.add_argument("--observations",action="store_true")
        c.add_argument("--fenced", action="store_true", help="将结果放入不可信数据围栏")
    a=cli.parse_args()
    if a.cmd == "add" and a.append and a.kind != "confirmed":
        cli.error("--append 仅适用于 --kind confirmed。")
    if a.cmd == "sync" and a.check and (a.lint or a.note is not None):
        cli.error("--check 不能与 --lint 或 --note 同用。")
    if a.cmd == "alias":
        if a.canonical is None and not a.list:
            cli.error("请指定规范主题，或用 --list 查看范围内的全部别名。")
        if a.list and a.aliases:
            cli.error("--list 不能同时登记别名。")
    if a.cmd=="read" and a.topics and (a.history or a.observations or a.topic):
        tm.die("--topics 只配合范围与查询日期，不带主题正文、历史或观察。",2)
    cfg=tm.settings()
    if cfg.get("knowledge") not in ("cards","extended"):
        if kb_locale.resolve_locale(cfg.get("language", "简体中文")) == "zh":
            tm.die("知识库已关闭。先向使用者说明区别并取得同意，再用 setup 选择 cards 或 extended。", 2)
        tm.die("Knowledge is disabled. Explain the options and get the user's consent before selecting cards or extended with setup.", 2)
    if a.cmd=="collect":
        if a.once is not None:
            if not a.feed:
                tm.die("--once 仅限本次指定的 --feed 文件。",2)
            consent = clean_private({"once": a.once})
            if consent is None:
                tm.die("本次授权出处须有可记录的内容。", 2)
            a.once=tm.one_line(consent["once"],"本次授权出处")
            tm.refuse_secrets(a.once,"本次授权出处")
        if a.feed and cfg["knowledge"]!="extended" and not a.once:
            tm.die("当前仅允许从任务卡提取。仅本次获准导入该文件时加 --once 授权出处。",2)
    if getattr(a,"observations",False) and not (a.history or a.cmd=="review"):
        tm.die("先独立判断，明确回顾时附 --history。",2)
    if a.cmd == "add":
        cleaned = clean_private({key: getattr(a, key)
                                 for key in ("topic", "text", "source", "confirmation", "reason", "who")})
        if cleaned is None:
            print("整条内容为私密区段，已跳过。")
            return
        for key, value in cleaned.items():
            setattr(a, key, value)
    if a.cmd == "sync" and a.note is not None:
        cleaned, _ = kb_safety.strip_private(a.note)
        if (a.note.splitlines() != [a.note]
                or any(kb_safety.unicodedata_is_control(char) for char in a.note)
                or kb_safety.sanitize_untrusted(a.note) != a.note):
            tm.die("更新记录须为单行非空文字，不能含控制标记。", 2)
        # Validate both before and after redaction, which can join fragments.
        tm.refuse_secrets(a.note, "更新记录")
        a.note = tm.one_line(cleaned, "更新记录")
        tm.refuse_secrets(a.note, "更新记录")
        tm.refuse_mojibake(a.note, "更新记录")
    if a.cmd == "collect":
        a.feed_events = feed_sources(a.feed) if a.feed else []
        if a.feed and not a.feed_events and not tm.domain_dirs() and not tm.ARCHIVE_DIR.exists():
            print("新增候选 0 ；未自动定稿。")
            return
    root = kb_sync.knowledge_root(tm.ROOT, cfg.get("kb_root", "knowledge"))
    path = kb_sync.safe_path(root, ".agent-work/history.json")

    if a.cmd == "lint":
        if a.write:
            with tm.repo_lock():
                status = kb_lint.audit(root, a)
        else:
            status = kb_lint.audit(root, a)
        if status:
            sys.exit(1)
        return

    if a.cmd == "sync":
        if sync_command(a, root, cfg.get("language", "简体中文")):
            sys.exit(1)
        return

    writing = a.cmd in ("collect", "add", "resolve") or (
        a.cmd == "alias" and bool(a.aliases) and not a.list)
    if writing:
        lock_file = kb_sync.safe_path(root, ".agent-work/writer.lock")
        chats = a.cmd == "collect" and not a.baseline and not a.feed
        # Before the lock: reading every chat takes a while, and others keep writing cards meanwhile.
        exported = not chats or raw_feed.export(cfg)
        with tm.repo_lock():
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tm.repo_lock(lock_file):
                process(a, path)
            if chats:
                raw_feed.publish(cfg)
                if copies := tm.set_aside_copies():
                    print(f"同步时没用上的旧稿还有 {len(copies)} 份，合并后删掉：{'、'.join(copies[:5])}" + (" 等" if len(copies) > 5 else ""))
        if not exported:
            tm.die("对话原文没有导出，或只导出了一部分，原因在上面。其余已照常整理。", 1)
    elif getattr(a, "fenced", False):
        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            closing = process(a, path)
        if body := buffer.getvalue():
            print(kb_safety.fence_untrusted(body.rstrip("\n")))
        if closing:
            print(closing)
    elif closing := process(a, path):
        print(closing)


if __name__=="__main__":
    try:
        try:
            main()
        finally:
            tm.push_committed()
            sys.stdout.flush()
    except BrokenPipeError:
        tm.close_broken_stdout()
    except kb_canonical.AmbiguousTopicError as exc:
        tm.die(str(exc), 2)
    except kb_safety.PrivateTagError:
        tm.die("私密标签未成对，未写入。", 2)
    except (ValueError,KeyError,TypeError,OSError) as exc:
        tm.die("请检查知识库和输入文件。未完成处理 · "+type(exc).__name__,2)
