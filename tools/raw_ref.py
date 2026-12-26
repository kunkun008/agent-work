"""Read-only lookup of local raw excerpts and their task/knowledge backlinks."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import re
import sys
from pathlib import Path

if __package__:
    from . import kb_safety, kb_sync
else:
    import kb_safety
    import kb_sync


ANCHOR_CHARS = r"A-Za-z0-9_/#@+%:.-"
KNOWN_PREFIXES = r"omb|raw|ext|chat|claude|codex|opencode|cursor"
URL_SCHEMES = r"http|https|file|mailto|ftp|ssh|git|openmausbot"
ANCHOR_PATTERN = re.compile(
    rf"(?<![{ANCHOR_CHARS}])(?!(?:{URL_SCHEMES}):)"
    rf"(?:(?:{KNOWN_PREFIXES}):[A-Za-z0-9_][{ANCHOR_CHARS}]*"
    rf"|[A-Za-z][A-Za-z0-9_.-]*:[A-Za-z0-9_][{ANCHOR_CHARS.replace('#', '')}]*"
    rf"#[A-Za-z0-9_][{ANCHOR_CHARS}]*)",
    re.IGNORECASE | re.ASCII,
)
FIELDS = ("id", "date", "ts", "source_app", "thread", "speaker", "text")
SECTIONS = ("摘要", "用户决定", "注意事项", "日志")
SHORT_REF = 8  # Characters after "#" that make a shortened anchor safe. "#45" must never mean "#456".
PASTED = re.compile(r"<(pasted[-_]\w+)\b[^>]*>(.*?)</\1\s*>", re.S | re.I)
ATTACHED = re.compile(r"<attached[-_]\w+\b[^>]*?\bname=\"([^\"]*)\"[^>]*>", re.I)
ANSWERS = re.compile(r"［回复 (omb:[^\s］]+)］")  # Written by the exporter: which message a line replies to.


def visible(text):
    """What the person typed. Pasted articles and attached files are somebody else's words."""
    def pasted(match):
        body = " ".join(match[2].split())
        return f"〔粘贴的内容，{len(match[2])} 字，不算本人原话。开头：{body[:60]}{'…' if len(body) > 60 else ''}〕"
    return ATTACHED.sub(lambda match: f"〔附件：{match[1]}〕", PASTED.sub(pasted, ANSWERS.sub("", text))).strip()


def valid_id(value):
    return (isinstance(value, str) and bool(value) and value == value.strip()
            and value.splitlines() == [value] and "\t" not in value
            and kb_safety.sanitize_untrusted(value) == value
            and not any(0xD800 <= ord(char) <= 0xDFFF for char in value))


def referenced(text, ref_id):
    # A dot may be sentence punctuation, but a longer anchor sharing the ID is separate.
    left = rf"(?<![{ANCHOR_CHARS}])"
    right = rf"(?![{ANCHOR_CHARS.replace('.', '')}]|\.[A-Za-z0-9_-])"
    return ref_id in text and re.search(left + re.escape(ref_id) + right, text) is not None


def completions(ref_id, known_ids):
    """Stored ids that a shortened anchor can stand for. An answer given on a card shares its card's id."""
    if len(ref_id.partition("#")[2]) < SHORT_REF:
        return []
    return sorted(known for known in known_ids if known.startswith(ref_id))


def cited(text, ref_id):
    """The text names this id, in full or shortened."""
    if referenced(text, ref_id):
        return True
    place, _, own = ref_id.partition("#")
    if len(own) < SHORT_REF or f"{place}#{own[:SHORT_REF]}" not in text:
        return False
    return any(completions(ref, [ref_id]) for ref in extract_refs(text))


def extract_refs(text, known_ids=()):
    """Find explicit anchors and exact locally known IDs, returning unique IDs."""
    refs = {match[0].rstrip(".") for match in ANCHOR_PATTERN.finditer(text)}
    refs.update(ref_id for ref_id in known_ids if referenced(text, ref_id))
    return sorted(refs)


def card_text(head, sections):
    return "\n".join((head.get("source", ""), *(sections.get(key, "") for key in SECTIONS)))


def safe_descendant(root, path):
    try:
        relative = path.relative_to(root)
        return bool(relative.parts) and kb_sync.safe_path(root, relative.as_posix()) == path
    except (ValueError, OSError, RuntimeError):
        return False


def warn(path, message, line=None):
    location = f"{ascii(path.as_posix())}:{line}" if line is not None else ascii(path.as_posix())
    print(f"警告：{location} {message}", file=sys.stderr)


def read_raw_index(root: Path):
    """Index the first valid occurrence of each ID. Row data stays in memory."""
    root = root.resolve()
    raw = root / "raw"
    records = {}
    if not safe_descendant(root, raw):
        return records
    for directory, subdirs, filenames in os.walk(raw):
        base = Path(directory)
        subdirs[:] = sorted(name for name in subdirs if safe_descendant(root, base / name))
        for name in sorted(filenames):
            path = base / name
            if path.suffix != ".jsonl" or not safe_descendant(root, path) or not path.is_file():
                continue
            relative = path.relative_to(root)
            try:
                with path.open("rb") as stream:
                    for line, raw_line in enumerate(stream, 1):
                        if not raw_line.strip():
                            continue
                        try:
                            record = json.loads(raw_line.decode("utf-8-sig"))
                            if (not isinstance(record, dict) or not valid_id(record.get("id"))
                                    or not isinstance(record.get("text"), str)):
                                raise ValueError
                        except (ValueError, RecursionError):
                            warn(relative, "已跳过无效原文记录。", line)
                            continue
                        selected = {key: record[key] for key in FIELDS if isinstance(record.get(key), str)}
                        records.setdefault(record["id"], dict(selected, path=relative.as_posix(), line_no=line))
            except OSError:
                warn(relative, "无法读取本机原文文件。")
    order_path = raw / "chatgpt" / "branch-order.json"
    if safe_descendant(root, order_path) and order_path.is_file():
        try:
            order = json.loads(order_path.read_text(encoding="utf-8"))
            if not isinstance(order, dict):
                raise ValueError
            for key, rank in order.items():
                row = records.get(key)
                if row and row.get("source_app") == "chatgpt" and type(rank) is int and rank >= 0:
                    row["source_order"] = rank
        except (OSError, ValueError, RecursionError):
            warn(order_path.relative_to(root), "分支序号不可用，按时间回查。")
    return records


def search(root: Path, terms):
    """Rows holding every word: (typed by the person, everyone else's), newest first in both."""
    root = root.resolve()
    raw = root / "raw"
    terms = [term.casefold() for term in terms]
    # Compare against the stored line first. Decoding every row of a large archive is slow.
    spelled = [{json.dumps(term, ensure_ascii=flag)[1:-1].casefold() for flag in (True, False)} for term in terms]
    own, others = [], []
    for path in sorted(raw.rglob("*.jsonl")) if safe_descendant(root, raw) else []:
        if not safe_descendant(root, path) or not path.is_file():
            continue
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            for line in stream:
                folded = line.casefold()
                if not all(any(form in folded for form in forms) for forms in spelled):
                    continue
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(row, dict) or not valid_id(row.get("id")) or not isinstance(row.get("text"), str):
                    continue
                typed = visible(row["text"]) if row.get("speaker") == "user" else ""
                if all(term in typed.casefold() for term in terms):
                    own.append(dict(row, text=typed))
                elif all(term in f"{row.get('topic', '')} {row['text']}".casefold() for term in terms):
                    others.append(row)
    newest = lambda row: (str(row.get("date", "")), str(row.get("ts", "")))
    # A copied chat holds the earlier lines again. Keep the first copy.
    once = lambda rows: list({(*newest(row), row["text"]): row for row in reversed(rows)}.values())
    return sorted(once(own), key=newest, reverse=True), sorted(once(others), key=newest, reverse=True)


def lookup_refs(root: Path, ref_ids, *, index=None):
    index = read_raw_index(root) if index is None else index
    found, missing = {}, []
    for ref_id in dict.fromkeys(ref_ids):
        ids = [ref_id] if ref_id in index else completions(ref_id, index)
        if 0 < len(ids) <= 2:
            found.update((key, index[key]) for key in ids)
        else:
            missing.append(ref_id)
    return list(found.values()), missing


def context_group(row):
    source = row.get("source_app")
    thread = row.get("thread", "")
    if thread.strip():
        return ("thread", source, thread)
    # Legacy rows without a thread stay with other unthreaded rows from this file.
    return ("file", source, row["path"])


def thread_order(row):
    for field in ("ts", "date"):
        try:
            stamp = datetime.fromisoformat(row.get(field, ""))
            stamp = (stamp.astimezone(timezone.utc) if stamp.tzinfo is not None
                     else stamp.replace(tzinfo=timezone.utc))
            # Older Takeout imports give both halves one timestamp, newest activity first.
            if row.get("source_app") == "gemini":
                match = re.search(r"#r([0-9]{1,18})([ua])$", row["id"])
                if match:
                    return (False, stamp, row["path"], -int(match[1]), match[2] == "a")
            return (False, stamp, row["path"], row["line_no"])
        except (ValueError, OverflowError):
            continue
    return (True, None, row["path"], row["line_no"])


def context_windows(index, matches, radius):
    """Yield each anchor's ordered window and the counts omitted on either side."""
    if not matches:
        return
    groups = {context_group(row): [] for row in matches}
    for row in index.values():
        group = groups.get(context_group(row))
        if group is not None:
            group.append(row)

    positions = {}
    for key, rows in groups.items():
        if key[0] == "thread":
            ranks = [r.get("source_order") for r in rows]
            if all(type(n) is int for n in ranks) and len(set(ranks)) == len(rows):
                rows.sort(key=lambda r: r["source_order"])
            else:
                rows.sort(key=thread_order)
        else:
            rows.sort(key=lambda row: row["line_no"])
        positions.update((row["id"], offset) for offset, row in enumerate(rows))

    for match in matches:
        rows = groups[context_group(match)]
        center = positions[match["id"]]
        start = max(0, center - radius)
        end = min(len(rows), center + radius + 1)
        yield match, rows[start:end], start, len(rows) - end


def find_card_backlinks(ref_id):
    if __package__:
        from . import tm
    else:
        import tm

    active = [path for domain in tm.domain_dirs() for path in tm.active_paths(domain)]
    tasks = tm._read_cards(path for path in (*active, *tm.archived_paths())
                           if safe_descendant(tm.ROOT, path))
    cards = sorted({head["id"] for _, head, _, sections in tasks
                    if tm.CARD_ID_RE.fullmatch(head.get("id", ""))
                    and cited(card_text(head, sections), ref_id)})
    configured = tm.ROOT / tm.settings().get("kb_root", "knowledge")
    if any(path.is_symlink() for path in (configured, *configured.parents)):
        return cards, []
    root = kb_sync.knowledge_root(tm.ROOT, str(configured))
    history = kb_sync.safe_path(root, ".agent-work/history.json")
    if not history.is_file():
        return cards, []
    try:
        state = json.loads(history.read_bytes())
        if not isinstance(state, dict) or state.get("format") != 1 or not isinstance(state.get("records"), list):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        warn(Path(".agent-work/history.json"), "无法读取知识记录，定稿反查结果不可用。")
        return cards, []
    confirmed = [
        row["n"] for row in state["records"]
        if isinstance(row, dict) and row.get("kind") == "confirmed" and type(row.get("n")) is int
        and any(cited(row[key], ref_id) for key in ("source", "confirmation", "text")
                if isinstance(row.get(key), str))
    ]
    return cards, sorted(set(confirmed))
