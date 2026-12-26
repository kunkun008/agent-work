#!/usr/bin/env python3
"""Convert selected OpenMausBot export transcripts to local, filtered JSONL."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import kb_safety
import kb_sync
import tm

ATOM = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
MONTH = re.compile(r"[0-9]{4}-[0-9]{2}\.jsonl")
NOISE = {"activity", "digest", "event", "heartbeat", "internal", "notice", "status", "system", "tool"}
SPEAKERS = {"user": "user", "bot": "assistant", "assistant": "assistant"}
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
UNKNOWN = "来源不明"
NO_DEVICE = "软件自己的窗口"
REASONS = {"private_tag": "私密标签没写完整，没有存", "partial": "私密标签没写完整，只存了能确定不私密的部分",
           "secret": "疑似凭据，没有存", "forbidden": "命中本机禁记范围，没有存", "invalid": "消息格式无效，没有存"}
STORED = {"partial", "unknown"}  # Reported, yet kept.


def identifier(value):
    if not ATOM.fullmatch(value) or tm.scan_secrets(value):
        raise argparse.ArgumentTypeError("请输入不含凭据的短标识。")
    return value


def safe_root(path):
    path = path.absolute()
    return kb_sync.safe_path(Path(path.anchor), Path(*path.parts[1:]).as_posix())


def read_cursors(path):
    value = json.loads(path.read_bytes()) if path.exists() else {"format": 1, "sources": {}}
    if not isinstance(value, dict) or value.get("format") != 1 or not isinstance(value.get("sources"), dict):
        raise ValueError("水位线文件格式无效。")
    return value


def last_since(cursors, key):
    entry = cursors["sources"].get(key, {})
    value = entry.get("last_since_ms", 0) if isinstance(entry, dict) else None
    if type(value) is not int or value < 0:
        raise ValueError("水位线必须是非负毫秒时间戳。")
    return value


def verify_manifest(directory):
    path = kb_sync.safe_path(directory, "manifest.json")
    if path.exists():
        manifest = json.loads(path.read_bytes())
        if not isinstance(manifest, dict) or manifest.get("ok") is not True:
            raise ValueError("导出清单未确认成功。")


def transcript_files(directory):
    verify_manifest(directory)
    transcripts = kb_sync.safe_path(directory, "transcripts")
    if transcripts.exists():
        roots = [directory] if transcripts.is_dir() else []
    else:
        roots = []
        for child in sorted(directory.iterdir()):
            if child.name.startswith(".") or child.is_symlink() or not child.is_dir():
                continue
            folder = child / "transcripts"
            if not folder.is_symlink() and folder.is_dir():
                roots.append(child)
    if not roots:
        raise ValueError("缺少 transcripts 目录。")
    for root in roots:
        if root != directory:
            verify_manifest(root)
        transcripts = kb_sync.safe_path(root, "transcripts")
        for path in sorted(transcripts.glob("conversation-*.json")):
            path = kb_sync.safe_path(root, path.relative_to(root).as_posix())
            data = json.loads(path.read_bytes())
            if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
                raise ValueError("对话导出格式无效。")
            yield data


def message_timestamp(value):
    if type(value) is int:
        stamp = EPOCH + timedelta(milliseconds=value)
    elif isinstance(value, str):
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is None:
            raise ValueError
    else:
        raise ValueError
    milliseconds = (stamp - EPOCH) // timedelta(milliseconds=1)
    if milliseconds < 0:
        raise ValueError
    return milliseconds, stamp.astimezone(tm.TZ)


def clean(value):
    return kb_safety.sanitize_untrusted(kb_safety.public_part(value)[0]).strip() if isinstance(value, str) else ""


def brief(value, size=40):
    """A name, label or title on one line."""
    return " ".join(clean(value).split())[:size]


def suspicious(value):
    return bool(tm.scan_secrets(value) or tm.SECRET_IN_URL.search(value))


def typed(message):
    """Written by the person. The app files scheduled prompts, relays and other bots' messages under role=user too."""
    if any(message.get(mark) for mark in ("peerAsk", "automated", "relayed", "aside")) or message.get("via") == "api":
        return False
    # A line from the app's own window names no device, only the sending itself. `cli-` is the command line.
    sending = message.get("sendId")
    return bool(message.get("sender")) or isinstance(sending, str) and not sending.startswith("cli-")


def origin(message, marked):
    """(speaker, name to show in front of the text). Only lines the person typed count as `user`."""
    sender = message.get("from")
    role = message.get("role") or (sender if isinstance(sender, str) else None)
    speaker = SPEAKERS.get(role) if isinstance(role, str) else None
    if speaker != "user":
        return speaker, brief(sender.get("name")) if isinstance(sender, dict) else ""
    if asker := message.get("peerAsk"):
        return "assistant", brief(asker.get("name") if isinstance(asker, dict) else "") or "别的助手"
    for mark, name in (("automated", "自动任务"), ("relayed", "别处转来")):
        if message.get(mark):
            return "assistant", name
    if message.get("via") == "api":
        return "assistant", "程序接口"
    return ("assistant", UNKNOWN) if marked and not typed(message) else ("user", "")


def has_typed(messages):
    return any(isinstance(message, dict) and typed(message) for message in messages)


def from_excluded(message, excluded):
    return any(isinstance(bot, dict) and excluded & {bot.get("botId"), bot.get("name")}
               for bot in (message.get("from"), message.get("peerAsk")))


def open_question(message):
    card = message.get("card")
    return (isinstance(card, dict) and card.get("requestType") == "question"
            and not any(card.get(mark) for mark in ("answered", "answeredText", "dismissed", "stopped")))


def card_text(card):
    """A question with the choices offered, or a notice about a changed setting."""
    if card.get("requestType") != "question":
        result = brief(card.get("answered"))
        return f"［{brief(card.get('title'), 120) or '卡片'}］{card.get('subtitle') or ''}" + (f"\n［结果：{result}］" if result else "")
    request = card.get("questionRequest")
    questions = request.get("questions") if isinstance(request, dict) else None
    lines = []
    for question in questions or [{"question": card.get("subtitle"), "options": card.get("options")}]:
        choices = ["：".join(filter(None, (choice.get("label"), choice.get("description")))) if isinstance(choice, dict)
                   else str(choice) for choice in question.get("options") or []]
        lines.append(f"［提问卡片］{question.get('question') or ''}" + (f"\n选项：{' / '.join(choices)}" if choices else ""))
    return "\n".join(lines)


def spoken(message):
    """The message as plain text, then the answer given on its card. Cards, pictures and files keep their words elsewhere."""
    if not isinstance(message, dict):
        return [message]
    parts, answer = [], []
    if isinstance(card := message.get("card"), dict):
        if card.get("requestType") == "permission":
            return []  # Approving a command says nothing beyond that command.
        parts.append(card_text(card))
        if card.get("answeredText") and not card.get("autoApplied"):
            by = card.get("answeredBy") or {}
            answer = [{"id": f"{message.get('id')}-answer", "at": message.get("at"), "role": "user", "kind": "text",
                       "replyToId": message.get("id"), "peerAsk" if by.get("kind") == "bot" else "sender": by or {"name": ""},
                       "text": card["answeredText"].removeprefix("The user answered your questions.").strip()}]
    if isinstance(media := message.get("media"), dict):
        parts.append(f"［{media.get('tool') or '生成'}：{media.get('savedAs') or media.get('status') or ''}］{media.get('prompt') or ''}")
    parts += [f"［附件：{item.get('source') or item.get('name')}］" for item in message.get("attachments") or [] if isinstance(item, dict)]
    if not parts:
        return [message]
    text = message.get("text")
    if isinstance(text, str) and text.strip() and not any(text.strip() in part for part in parts):
        parts.insert(0, text)
    return [message | {"text": "\n".join(parts)}, *answer]


def remarks(message, thread, speaker, name):
    """What the text itself does not say: who spoke, or how the person's line reached the chat."""
    if speaker != "user":
        return f"［{name}］" if name else ""
    notes = ["这条发出后被取消"] if message.get("requestCancelled") else []
    if message.get("via") == "call":
        notes.append("语音通话")
    if isinstance(target := message.get("replyToId"), str) and ATOM.fullmatch(target):
        notes.append(f"回复 omb:{thread[:8]}#{target}")
    pointed = message.get("pointed")
    labels = [brief(item.get("label"), 80) for item in pointed if isinstance(item, dict)] if isinstance(pointed, list) else []
    notes += [f"指着 {label}" for label in labels if label]
    return "".join(f"［{note}］" for note in notes)


def prepare_message(message, thread, title, scope, since, forbidden, excluded, marked=False):
    """(what to report, the row to store). A row stored with a remark has both."""
    if not isinstance(message, dict):
        return "invalid", None
    if from_excluded(message, excluded):
        return "excluded", None
    speaker, name = origin(message, marked)
    kind = message.get("kind")
    if (speaker is None
            or isinstance(kind, str) and re.split(r"[-_.]", kind.lower(), maxsplit=1)[0] in NOISE):
        return "noise", None
    if not isinstance(message.get("text"), str) or not message["text"].strip():
        return "noise", None
    msg_id = message.get("id")
    if type(msg_id) is int and msg_id >= 0:
        msg_id = str(msg_id)
    if (not isinstance(msg_id, str) or not ATOM.fullmatch(msg_id)
            or not isinstance(thread, str) or not ATOM.fullmatch(thread)):
        return "invalid", None
    try:
        milliseconds, stamp = message_timestamp(message.get("at"))
    except (ValueError, OverflowError):
        return "invalid", None
    if milliseconds < since:
        return "before", None
    text, whole = kb_safety.public_part(message["text"])
    text = kb_safety.sanitize_untrusted(text).strip()
    if not text:
        return "empty" if whole else "private_tag", None
    text = remarks(message, thread, speaker, name) + text + ("" if whole else "\n［私密标签没写完整，有一段没存］")
    topic = " ".join(clean(title).split())
    screened = (text, topic, msg_id, thread, scope)
    if any(suspicious(value) for value in screened):
        return "secret", None
    if any(term in value.casefold() for value in screened for term in forbidden):
        return "forbidden", None
    if any(char in topic for char in "⟦⟧"):
        return "invalid", None
    record = {"id": f"omb:{thread[:8]}#{msg_id}", "topic": topic[:120] or "OpenMausBot",
              "text": text, "scope": scope, "date": stamp.date().isoformat(), "speaker": speaker,
              "source_app": "openmausbot", "thread": thread, "ts": stamp.isoformat()}
    try:
        text.encode("utf-8")
        record["topic"].encode("utf-8")
    except UnicodeEncodeError:
        return "invalid", None
    return "partial" if not whole else "unknown" if name == UNKNOWN else None, (milliseconds, record)


def prepare_batch(directory, args, since, excluded, forbidden):
    records, skipped = [], Counter()
    for data in transcript_files(directory):
        thread = data.get("threadId")
        title = next((name for name in (data.get("label"), data.get("name")) if name and name != "conversation"), "")
        selectors = (thread, data.get("botId"), data.get("label"), data.get("name"), args.bot)
        if any(isinstance(value, str) and value in excluded for value in selectors):
            skipped["excluded"] += len(data["messages"])
            continue
        if args.thread and thread != args.thread:
            skipped["excluded"] += len(data["messages"])
            continue
        marked = has_typed(data["messages"])
        for message in (part for whole in data["messages"] for part in spoken(whole)):
            reason, entry = prepare_message(message, thread, title, args.scope, since, forbidden, excluded, marked)
            if reason:
                skipped[reason] += 1
            if entry:
                records.append(entry)
    return records, skipped


def existing_ids(out, months=None):
    known = {}
    for path in sorted(out.glob("*.jsonl")):
        if not MONTH.fullmatch(path.name) or months is not None and path.stem not in months:
            continue
        path = kb_sync.safe_path(out, path.name)
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                if line.strip():
                    row = json.loads(line)
                    if not isinstance(row, dict) or not isinstance(row.get("id"), str):
                        raise ValueError("已有原文流包含无效记录，已停止追加。")
                    known[row["id"]] = row.get("thread"), row.get("ts")
    return known


def append_months(out, months):
    for month, items in sorted(months.items()):
        path = kb_sync.safe_path(out, month + ".jsonl")
        before = path.read_bytes() if path.exists() else b""
        separator = b"\n" if before and not before.endswith(b"\n") else b""
        suffix = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in items).encode("utf-8")
        kb_sync.atomic_bytes(path, before + separator + suffix)


def save_cursors(path, cursors):
    kb_sync.atomic_bytes(path, (json.dumps(cursors, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def update_output(args, cursor, key, records, skipped, *, write):
    out = kb_sync.safe_path(args.out_root, "openmausbot")
    known = existing_ids(out)
    months = defaultdict(list)
    newest = 0
    speakers = Counter()
    for milliseconds, record in sorted(records, key=lambda item: (item[0], item[1]["id"])):
        ref_id = record["id"]
        if ref_id in known:
            thread, timestamp = known[ref_id]
            if thread and thread != record["thread"]:
                raise ValueError("两个对话的原文锚点冲突，已停止追加。")
            # A previous run may have stored the row before cursor publication failed.
            if (thread, timestamp) == (record["thread"], record["ts"]):
                newest = max(newest, milliseconds)
            skipped["duplicate"] += 1
            continue
        known[ref_id] = record["thread"], record["ts"]
        months[record["date"][:7]].append(record)
        speakers[record["speaker"]] += 1
        newest = max(newest, milliseconds)
    if write and records:
        cursors = read_cursors(cursor)
        previous = last_since(cursors, key)
        append_months(out, months)
        if newest > previous or (months and key not in cursors["sources"]):
            entry = cursors["sources"].get(key, {})
            cursors["sources"][key] = entry | {"last_since_ms": max(previous, newest)}
            save_cursors(cursor, cursors)
    return speakers


def fetch(program, thread, folder):
    """(the messages the app hands out, whether it held back older ones). The staging copy is gone before the next one starts."""
    directory = folder / thread
    try:
        subprocess.run([program, "export", "--thread", thread, "--max-files", "0", "--max-screens", "0", "--out", str(directory)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        parts = [data for data in transcript_files(directory) if data.get("threadId") == thread]
        return ([message for data in parts for message in data["messages"] if isinstance(message, dict)],
                any(data.get("truncated") for data in parts))
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def moment(message):
    try:
        return message_timestamp(message.get("at"))
    except (ValueError, OverflowError):
        return 0, None


def read_chat(program, chat, args, start, before, excluded, forbidden, folder):
    """New rows of one chat and where to go on next time. None for an errand of a bot that is left out."""
    messages, cut = fetch(program, chat["thread"], folder)
    if not before and not has_typed(messages):
        opening = [message for message in messages if isinstance(message.get("text"), str) and message["text"].strip()][:1]
        if any(from_excluded(message, excluded) for message in (messages if cut else opening)):
            return None
    asked, waiting = before.get("open", []), []
    if chat["busy"]:
        # The answer is still being written. It goes out next time, complete.
        last = max((n for n, message in enumerate(messages) if typed(message)), default=-1)
        waiting = [message["id"] for message in messages[last + 1:] if message.get("id") in asked]
        messages = messages[:last + 1]
    mark, first = before.get("last_since_ms", start), before.get("start_ms", start)
    title = brief(re.sub("[⟦⟧]", "", chat["title"] or ""), None)
    topic = chat["name"] + ("" if not title or suspicious(title) else f"｜{title}")
    result = {"records": [], "skipped": Counter(), "lost": [], "devices": Counter(), "gap": "", "entry": before}
    oldest = min((moment(message) for message in messages if moment(message)[1]), default=(0, None))
    if cut and oldest[0] > (mark if before and first <= start else start):
        result["gap"] = f"{topic[:120]}：{oldest[1]:%m-%d %H:%M} 以前"
    newest = 0
    for message in messages:
        milliseconds, stamp = moment(message)
        if not (milliseconds >= mark or start <= milliseconds < first or message.get("id") in asked):
            continue
        newest = max(newest, milliseconds)
        if open_question(message):
            waiting.append(message.get("id"))
        for part in spoken(message):
            reason, entry = prepare_message(part, chat["thread"], topic, args.scope, 0, forbidden, excluded, True)
            if entry:
                result["records"].append(entry)
                if typed(part):
                    sender = part.get("sender")
                    result["devices"][brief(sender.get("name") if isinstance(sender, dict) else "") or NO_DEVICE] += 1
            if reason:
                result["skipped"][reason] += 1
            if reason in REASONS and origin(part, True)[0] == "user":
                when = f"{stamp:%m-%d %H:%M}" if stamp else "时间不详"
                result["lost"].append(f"{when} {topic[:120]}：{REASONS[reason]}")
    if newest or before:
        result["entry"] = {"last_since_ms": max(mark, newest + 1), "start_ms": min(first, start)}
        if waiting:
            result["entry"]["open"] = waiting  # The answer is written onto the card later, without a time of its own.
    return result


def chosen_chats(program, include, excluded):
    """Chats of the chosen bots and the rooms they are in, everything left out, bots nobody decided about, what failed."""
    def listing(kind):
        return json.loads(subprocess.run([program, kind, "--json"], check=True, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, timeout=60).stdout)[kind]

    bots, broken = listing("bots"), []
    excluded = excluded | {value for bot in bots if excluded & {bot["id"], bot["name"]} for value in (bot["id"], bot["name"])}
    places = [bot for bot in bots if bot["id"] in include and bot["id"] not in excluded]
    chosen = {bot["id"] for bot in places}
    try:
        places += [room for room in listing("channels")
                   if chosen & set(room["memberIds"]) and not excluded & {room["id"], room["name"]}]
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as error:
        broken.append(f"群聊（{type(error).__name__}）")
    chats = [{"thread": task["taskId"], "title": task["title"], "name": brief(place["name"]) or "OpenMausBot",
              "busy": task.get("busy") or task.get("working")}
             for place in places for task in place["tasks"]
             if ATOM.fullmatch(task["taskId"]) and not excluded & {task["taskId"], task["title"]}]
    undecided = [f"{bot['name']}（{bot['id']}）" for bot in bots if bot["id"] not in include | excluded]
    return chats, excluded, undecided, broken


def export_configured(args, settings, cursor, excluded, forbidden):
    """Every chat and room of the bots the person chose. Returns the exit code."""
    auto = settings.get("raw_auto", {}).get("openmausbot", {})
    include = set(auto.get("include", []))
    if not include:
        tm.die("还没选要导出哪些助手。先问用户，再用 setup.py --raw-auto openmausbot --raw-include 编号 设置。", 2)
    program = shutil.which("openmausbot") or shutil.which(auto.get("program", ""))
    if not program:
        tm.die("找不到 openmausbot 命令，这台设备导不出它的对话。", 2)
    start = message_timestamp(auto["since"])[0] if auto.get("since") else 0
    chats, excluded, undecided, broken = chosen_chats(program, include, excluded)
    sources = read_cursors(cursor)
    records, skipped, lost, devices, gaps, entries = [], Counter(), [], Counter(), [], {}
    with tempfile.TemporaryDirectory(prefix="omb-export-") as tmp, ThreadPoolExecutor(4) as pool:
        jobs = []
        for chat in chats:
            key = f"openmausbot:thread:{chat['thread']}"
            last_since(sources, key)  # A damaged watermark stops the run before anything is stored.
            before = sources["sources"].get(key, {})
            jobs.append((chat, key, before, pool.submit(read_chat, program, chat, args, start, before, excluded, forbidden, Path(tmp))))
        for chat, key, before, job in jobs:
            try:
                result = job.result()
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError, subprocess.SubprocessError) as error:
                broken.append(f"{chat['name']}｜{chat['title']}（{type(error).__name__}）")
                continue
            if result is None:
                continue
            records += result["records"]
            skipped += result["skipped"]
            devices += result["devices"]
            lost += result["lost"]
            gaps += filter(None, [result["gap"]])
            if result["entry"] != before:
                entries[key] = result["entry"]
    out = kb_sync.safe_path(args.out_root, "openmausbot")
    months, speakers = defaultdict(list), Counter()

    def add_new():
        known = existing_ids(out, {record["date"][:7] for _, record in records})
        for _, record in sorted(records, key=lambda item: (item[0], item[1]["id"])):
            if record["id"] in known:
                skipped["duplicate"] += 1
                continue
            known[record["id"]] = record["thread"], record["ts"]
            months[record["date"][:7]].append(record)
            speakers[record["speaker"]] += 1

    if args.dry_run or not entries:
        add_new()
    else:
        args.out_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tm.repo_lock(kb_sync.safe_path(args.out_root, "openmausbot-export.lock")):
            add_new()
            append_months(out, months)
            cursors = read_cursors(cursor)
            for key, entry in entries.items():
                mark = max(entry["last_since_ms"], last_since(cursors, key))
                cursors["sources"][key] = entry | {"last_since_ms": mark}
            save_cursors(cursor, cursors)
    print(f"对话原文：查了 {len(chats)} 个对话，{'预览' if args.dry_run else ''}新增 {sum(speakers.values())} 条"
          f"（本人 {speakers['user']} 条，其余 {speakers['assistant']} 条）。")
    if devices:
        print("本人发言来自：" + "、".join(f"{name} {count} 条" for name, count in devices.most_common())
              + "。有不是本人在用的设备，它发的话先不当本人的意思，汇报时说明。")
    if skipped["unknown"]:
        print(f"{UNKNOWN} {skipped['unknown']} 条，存了，没有算作本人发言。")
    if lost:
        print("这些本人发言没有存全，整理时打开原对话核对：\n" + "\n".join("- " + line for line in lost))
    others = sum(skipped[reason] for reason in REASONS) - len(lost)
    if others > 0:
        print(f"其余发言有 {others} 条没存全：疑似凭据、禁记词、私密标签或格式问题。")
    if gaps:
        print("这些对话太长，软件只给出后面一段，更早的没取到：\n" + "\n".join("- " + line for line in gaps))
    if undecided:
        print("这些助手还没决定导不导出，先问用户：" + "、".join(undecided))
    if broken:
        print("这些对话这次没导出来，水位线没动，下次再试：\n" + "\n".join("- " + line for line in broken), file=sys.stderr)
    return 1 if broken else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--from-export-dir", type=Path)
    source.add_argument("--bot", type=identifier)
    source.add_argument("--thread", type=identifier)
    source.add_argument("--configured", action="store_true", help="按 setup.py --raw-auto 选定的助手导出，整理时自动运行")
    parser.add_argument("--scope", type=identifier, default="public")
    parser.add_argument("--out-root", type=Path, default=Path.cwd() / "raw")
    parser.add_argument("--since-ms", type=tm.nonnegative_int)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        args.out_root = safe_root(args.out_root)
        cursor = kb_sync.safe_path(args.out_root, "cursors.json")
        settings = tm.settings()
        allowed = settings.get("raw_sources", [])
        raw_exclude = settings.get("raw_exclude", [])
        if any(not isinstance(items, list) or not all(isinstance(value, str) for value in items)
               for items in (allowed, raw_exclude)):
            raise ValueError("原文来源或排除设置格式无效。")
        excluded = set(raw_exclude)
        forbidden = tuple(value.casefold() for value in settings.get("exclude", []))
        if allowed and "openmausbot" not in allowed:
            tm.die("本机原文来源白名单未包含 openmausbot。", 2)
        if args.configured:
            sys.exit(export_configured(args, settings, cursor, excluded, forbidden))
        if (args.bot or args.thread) in excluded:
            tm.die("指定输入在本机原文排除清单内。", 2)
        if args.from_export_dir:
            directory = safe_root(args.from_export_dir)
            path_id = hashlib.sha256(str(directory).encode("utf-8")).hexdigest()[:16]
            key = f"openmausbot:export-dir:{path_id}"
            records, skipped = prepare_batch(directory, args, args.since_ms or 0, excluded, forbidden)
        else:
            selector = "--bot" if args.bot else "--thread"
            value = args.bot or args.thread
            key = f"openmausbot:{selector[2:]}:{value}"
            since = args.since_ms
            if since is None:
                since = last_since(read_cursors(cursor), key)
            # Replay the boundary millisecond because the host's --since is exclusive.
            with tempfile.TemporaryDirectory(prefix="omb-export-") as tmp:
                directory = Path(tmp) / "export"
                subprocess.run(["openmausbot", "export", selector, value, "--since", str(max(0, since - 1)),
                                "--max-files", "0", "--max-screens", "0", "--out", str(directory)],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                records, skipped = prepare_batch(directory, args, since, excluded, forbidden)
        if args.dry_run or not records:
            speakers = update_output(args, cursor, key, records, skipped, write=False)
        else:
            lock_path = kb_sync.safe_path(args.out_root, "openmausbot-export.lock")
            args.out_root.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tm.repo_lock(lock_path):
                speakers = update_output(args, cursor, key, records, skipped, write=True)
    except subprocess.CalledProcessError as error:
        tm.die(f"宿主机 OpenMausBot 导出失败（退出码 {error.returncode}）。", 2)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, subprocess.TimeoutExpired) as error:
        tm.die(f"无法完成导出，请核对输入、输出路径与数据格式（{type(error).__name__}）。", 2)
    passed = sum(count for reason, count in skipped.items() if reason not in STORED)
    print(f"{'预览新增' if args.dry_run else '新增'} {sum(speakers.values())} 条，跳过 {passed} 条。")
    if args.dry_run:
        print(f"新增正文按说话人统计：用户 {speakers['user']} 条，助手 {speakers['assistant']} 条。")
    if skipped["unknown"]:
        print(f"{UNKNOWN} {skipped['unknown']} 条，存了，没有算作本人发言。", file=sys.stderr)
    for reason, description in REASONS.items():
        if skipped[reason]:
            print(f"警告：{description}：{skipped[reason]} 条。", file=sys.stderr)


if __name__ == "__main__":
    main()
