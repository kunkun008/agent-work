"""Materialize verified knowledge revisions without rewriting personal notes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote, unquote

if __package__:
    from .kb_canonical import load_aliases
    from .kb_locale import layout_locale, resolve_locale, t
else:
    from kb_canonical import load_aliases
    from kb_locale import layout_locale, resolve_locale, t


AUTO_BEGIN = "<!-- CONTEXTSEED:AUTO:BEGIN -->"
AUTO_END = "<!-- CONTEXTSEED:AUTO:END -->"
FIELD = re.compile(r"""^(?:([A-Za-z_][\w-]*)|'([^']+)'|"([^"]+)")[ \t]*:[ \t]*(.*)$""")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
WIKI = re.compile(r"(?<!\\)!?\[\[([^\]\n]+)\]\]")
MDLINK = re.compile(r"(?<![!\\])\[[^\]\n]*\]\(([^)\s]+)\)")
CODE = re.compile(r"^(```|~~~).*?^\1[ \t]*$|`[^`\n]+`", re.S | re.M)
WINDOWS_DEVICE = re.compile(r"(?i)(?:con|prn|aux|nul|conin\$|conout\$|com[1-9¹²³]|lpt[1-9¹²³])(?:\.|$)")


def knowledge_root(workspace: Path, configured: str = "knowledge") -> Path:
    root = (workspace / configured).resolve()
    if root.is_relative_to(workspace / "tasks") or root.is_relative_to(workspace / ".git"):
        raise ValueError("请选择独立于任务目录的知识库位置。")
    return root


def safe_path(root: Path, relative: str) -> Path:
    part = Path(relative)
    if part.is_absolute() or part.drive or not part.parts or ".." in part.parts:
        raise ValueError("知识库路径越界。")
    path = root
    for name in part.parts:
        path /= name
        if path.is_symlink():
            raise ValueError("知识库路径不能使用符号链接。")
    if not path.resolve().is_relative_to(root):
        raise ValueError("知识库路径越界。")
    return path


def filename(text: str) -> str:
    value = unicodedata.normalize("NFC", text)
    value = re.sub(r'[<>:"/\\|?*\[\]#^\x00-\x1f\x7f]', "-", value)
    value = value.strip().strip(". ").replace("..", "--")
    value = value.encode("utf-8")[:180].decode("utf-8", errors="ignore").rstrip(". ")
    value = value or "topic"
    return "_" + value if WINDOWS_DEVICE.match(value) else value


def path_key(value: str) -> str:
    return unicodedata.normalize("NFC", value).casefold()


def checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def atomic_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".sync-")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def line_spans(text: str):
    for match in re.finditer(r"([^\r\n]*)(\r\n|\n|\r|$)", text):
        if match.start() != match.end():
            yield match.start(), match.end(), match[1], match[2]


def frontmatter(text: str):
    lines = iter(line_spans(text))
    first = next(lines, None)
    if first is None or first[2].lstrip("\ufeff") != "---":
        return None, [], 0
    fields = []
    for start, end, line, _ in lines:
        if line.rstrip() in ("---", "..."):
            return start, fields, end
        fields.append((start, end, line))
    raise ValueError("YAML 头部缺少结束标记。")


def yaml_indent(fields) -> int:
    return min((len(line) - len(line.lstrip(" ")) for _, _, line in fields
                if line.strip() and not line.lstrip().startswith("#")), default=0)


def locked(fields) -> bool:
    indent = yaml_indent(fields)
    for _, _, line in fields:
        match = FIELD.fullmatch(line[indent:])
        if match and "locked" in match.groups()[:3]:
            if re.fullmatch(r"(?i)true(?:[ \t]+#.*)?[ \t]*", match[4]):
                return True
    return False


def update_frontmatter(text: str, metadata: dict, parsed) -> str:
    closing, fields, _ = parsed
    newline = next((ending for _, _, _, ending in line_spans(text) if ending), "\n")
    indent = yaml_indent(fields)

    def render(key):
        return " " * indent + f"{key}: {json.dumps(metadata[key], ensure_ascii=False)}{newline}"

    if closing is None:
        bom = "\ufeff" if text.startswith("\ufeff") else ""
        return bom + "---" + newline + "".join(map(render, metadata)) + "---" + newline + text[len(bom):]

    first_key = next((line.lstrip() for _, _, line in fields
                      if line.strip() and not line.lstrip().startswith("#")), "")
    if first_key.startswith(("{", "[", "%", "- ")):
        raise ValueError("YAML 头部无法安全更新。")

    edits = []
    seen = set()
    for i, (start, end, raw) in enumerate(fields):
        match = FIELD.fullmatch(raw[indent:])
        if not match:
            continue
        key = next(k for k in match.groups()[:3] if k is not None)
        if key not in metadata:
            continue
        # Drop continuation values, leaving YAML comments and blank lines in place.
        edits.append((start, end, render(key) if key not in seen else ""))
        seen.add(key)
        for lower_start, lower_end, raw_continuation in fields[i + 1:]:
            continuation = raw_continuation[indent:]
            content = continuation.lstrip()
            if not content or content.startswith("#"):
                continue
            if content == continuation and not re.match(r"^-[ \t]", content):
                break
            edits.append((lower_start, lower_end, ""))
    edits.append((closing, closing, "".join(render(key) for key in metadata if key not in seen)))
    for start, end, value in reversed(edits):
        text = text[:start] + value + text[end:]
    return text


def auto_span(text: str, body_start: int):
    markers = []
    opener = ""
    for start, end, line, ending in line_spans(text[body_start:]):
        fence = FENCE.fullmatch(line)
        if opener:
            if fence and fence[1].startswith(opener) and not fence[2].strip():
                opener = ""
            continue
        if fence and (fence[1][0] == "~" or "`" not in fence[2]):
            opener = fence[1]
        elif (marker := line.rstrip(" \t")) in (AUTO_BEGIN, AUTO_END):
            markers.append((marker, start + body_start, end + body_start, ending))
    if [marker[0] for marker in markers] != [AUTO_BEGIN, AUTO_END]:
        raise ValueError("自动区哨兵缺失、重复或顺序错误。")
    return markers[0][2], markers[1][1], markers[0][3]


def plain(text: str) -> str:
    value = " ".join(text.splitlines()).strip()
    # Neutralize active inline syntax while retaining ordinary punctuation.
    value = re.sub(r"([\\`\[\]<>])", r"\\\1", value)
    value = re.sub(r"&(?!\s)(?=(?:#\w+|[a-zA-Z][a-zA-Z0-9]*);)", r"\\&", value)
    value = re.sub(r"(?<![\w.])(\*{1,3}|_{1,3}|~~)(?=\S)(.+?)(?<=\S)\1",
                   lambda m: "".join("\\" + c for c in m[1]) + m[2] +
                   "".join("\\" + c for c in m[1]), value)
    # CommonMark block prefixes and Obsidian comment markers.
    value = value.replace("%%", r"\%\%")
    value = re.sub(r"^([#+*-])(?=\s|$)|^([-*_])(?=[-*_]+\s*$)|^(~)(?=~~)|^(=)(?==*$)",
                   lambda m: "\\" + m[0], value)
    return re.sub(r"^(\d{1,9})([.)])(?=\s|$)", r"\1\\\2", value)


def card_content(rows, lang):
    latest = rows[-1]
    chinese = resolve_locale(lang) == "zh"
    lines = [t("card_auto_heading", lang), "", t("card_current_confirmed", lang), ""]
    if latest["kind"] == "confirmed":
        lines.append(plain(latest["text"]))
    else:
        lines.append("当前无有效定稿。" if chinese else "No active confirmed decision.")
    lines += ["", t("card_history_trail", lang), ""]
    for row in rows:
        valid_day = row["date"][:10]
        record_day = (row.get("created") or "")[:10]
        evidence = [plain(row[key]) for key in ("source", "confirmation", "reason") if row.get(key)]
        if record_day and valid_day < record_day:
            evidence.append(f"补录于 {record_day}" if chinese else f"backfilled {record_day}")
        mode = " · append" if row.get("mode") == "append" else ""
        lines.append(f"- {valid_day} · #{row['n']} · {row['kind']}{mode} · {plain(row['text'])}")
        if evidence:
            lines.append("  · " + " · ".join(evidence))
    return "\n".join(lines) + "\n"


def index_content(cards, lang):
    lines = [f"# {t('kb_index_title', lang)}", ""]
    for (scope, topic), relative in cards:
        wiki_target = relative.removesuffix(".md")
        label = plain(topic)
        wiki_label = re.sub(r"[\[\]|]", " ", " ".join(topic.splitlines()))
        lines.append(f"- [{label}]({quote(relative)}) · [[{wiki_target}|{wiki_label}]] · {plain(scope)}")
    return "\n".join(lines) + "\n"


def choose_name(directory: Path, stem: str, extension: str, reserved: set[str]) -> str:
    occupied = reserved | {path_key(p.name) for p in directory.iterdir()} if directory.is_dir() else reserved
    name = stem + extension
    number = 2
    while path_key(name) in occupied:
        name = f"{stem}-{number}{extension}"
        number += 1
    return name


def prepare_page(path: Path, previous: dict, auto: str, metadata: dict | None,
                 lang: str | None, force: bool):
    current = path.read_bytes() if path.exists() else None
    if current is None:
        title = f"# {plain(metadata['topic'])}\n\n" if metadata else ""
        text = title + AUTO_BEGIN + "\n" + auto + AUTO_END + "\n"
        if metadata:
            text += "\n" + t("card_human_heading", lang) + "\n"
            text = update_frontmatter(text, metadata, (None, [], 0))
        return "create", current, text.encode("utf-8"), checksum(auto)

    text = current.decode("utf-8")
    try:
        parsed = frontmatter(text)
        if locked(parsed[1]):
            return "locked", current, None, None
        start, end, newline = auto_span(text, parsed[2])
    except (ValueError, IndexError):
        return "external_change_detected", current, None, None
    old_hash = checksum(text[start:end])
    if old_hash not in (previous.get("auto_sha256"), previous.get("pending_auto_sha256")) and not force:
        return "external_change_detected", current, None, None
    auto = auto.replace("\n", newline)
    replacement = text[:start] + auto + text[end:]
    if metadata:
        try:
            replacement = update_frontmatter(replacement, metadata, parsed)
        except ValueError:
            return "external_change_detected", current, None, None
    desired = replacement.encode("utf-8")
    return ("unchanged" if desired == current else "update"), current, desired, checksum(auto)


def short_page_layout(root: Path, lang=None) -> bool:
    locale = layout_locale(root, lang or "zh")
    return (all((root / (t(key, locale) + ".md")).is_file() for key in ("kb_home", "kb_catalog"))
            and (root / t("kb_archive", locale)).is_dir())


def catalog_page(root: Path) -> Path | None:
    """The contents page that kb_lint writes, for a folder that uses the short-page layout."""
    locale = layout_locale(root, "zh")
    return root / (t("kb_catalog", locale) + ".md") if short_page_layout(root, locale) else None


def visible_pages(root: Path):
    for directory, subdirs, names in os.walk(root):
        base = Path(directory)
        subdirs[:] = sorted(name for name in subdirs
                            if not name.startswith(".") and not (base / name).is_symlink())
        for name in sorted(names):
            path = base / name
            if name.endswith(".md") and not name.startswith(".") and not path.is_symlink() and path.is_file():
                yield path


def markdown_links(body):
    body = CODE.sub("", body)
    wiki = [re.split(r"\\?\||#", raw)[0].strip() for raw in WIKI.findall(body)]
    return wiki, MDLINK.findall(body)


def archive_backlinks(root, pages, updated, locale):
    by_name = defaultdict(set)
    for path in set(pages).union(root / relative for relative in updated):
        relative = path.relative_to(root).as_posix()
        for name in (path.name, path.stem, relative, relative.removesuffix(".md")):
            by_name[path_key(name)].add(relative)

    links = defaultdict(list)
    excluded = {t("kb_archive", locale), t("kb_catalog", locale) + ".md", t("kb_changelog", locale) + ".md"}
    for path in sorted(pages):
        relative = path.relative_to(root)
        if relative.parts[0] in excluded:
            continue
        try:
            text = path.read_text(encoding="utf-8")
            _, _, offset = frontmatter(text)
        except (ValueError, OSError):
            continue
        wiki, markdown = markdown_links(text[offset:])
        targets = set()
        for name in wiki:
            matches = by_name[path_key(name)]
            if len(matches) == 1:
                targets.update(matches)
        for raw in markdown:
            if re.match(r"[a-z][a-z0-9+.-]*:|#|//", raw, re.I):
                continue
            name = unquote(raw.split("#")[0])
            try:
                target = (path.parent / name).resolve().relative_to(root).as_posix()
            except (ValueError, OSError, RuntimeError):
                continue
            targets.add(target)
        for target in sorted(targets & updated):
            links[target].append(relative.as_posix())
    return dict(sorted(links.items()))


def managed_identity(fields):
    identity = {}
    indent = yaml_indent(fields)
    for _, _, line in fields:
        match = FIELD.fullmatch(line[indent:])
        if not match:
            continue
        field = next(key for key in match.groups()[:3] if key is not None)
        if field not in ("topic", "scope"):
            continue
        if field in identity:
            return None
        raw = match[4].strip()
        if raw.startswith('"'):
            value, end = json.JSONDecoder().raw_decode(raw)
            if raw[end:].strip() and not raw[end:].lstrip().startswith("#"):
                return None
        elif raw.startswith("'"):
            quoted = re.fullmatch(r"'((?:[^']|'')*)'(?:\s+#.*)?", raw)
            if not quoted:
                return None
            value = quoted[1].replace("''", "'")
        else:
            value = re.split(r"\s+#", raw, maxsplit=1)[0].rstrip()
        if not isinstance(value, str) or not value:
            return None
        identity[field] = value
    if identity.keys() == {"scope", "topic"}:
        return identity["scope"], identity["topic"]
    return None


def managed_pages(root: Path, pages, keys):
    found = defaultdict(dict)
    for page in pages:
        try:
            text = page.read_bytes().decode("utf-8")
            if AUTO_BEGIN not in text:
                continue
            _, fields, body_start = frontmatter(text)
            key = managed_identity(fields)
            if key not in keys:
                continue
        except ValueError:
            continue
        try:
            start, end, _ = auto_span(text, body_start)
            auto_hash = checksum(text[start:end])
        except ValueError:
            auto_hash = None
        found[key][page.relative_to(root).as_posix()] = auto_hash
    return found


def sync(root: Path, *, lang: str | None = None, check_only: bool = False,
         force: bool = False) -> dict:
    """Return page states, drift and conflicts. The caller serializes write runs."""
    root = root.resolve()
    locale = resolve_locale(lang)
    page_locale = layout_locale(root, lang or "zh")
    short_layout = short_page_layout(root, page_locale)
    archive_dir = t("kb_archive", page_locale)
    manifest_file = safe_path(root, ".agent-work/sync-manifest.json")
    history_file = safe_path(root, ".agent-work/history.json")
    alias_file = safe_path(root, ".agent-work/aliases.json")
    history = json.loads(history_file.read_bytes()) if history_file.exists() else {"format": 1, "records": []}
    old = json.loads(manifest_file.read_bytes()) if manifest_file.exists() else {}
    if (not isinstance(history, dict) or history.get("format") != 1
            or not isinstance(old, dict) or old.get("format", 1) != 1):
        raise ValueError("知识库数据版本不兼容。")
    aliases = load_aliases(alias_file)["scopes"]
    groups = defaultdict(list)
    for row in history["records"]:
        if row["kind"] in ("confirmed", "retired"):
            groups[row["scope"], row["topic"]].append(row)
    entries = old.get("cards", {}).copy()
    indexes = old.get("indexes", {}).copy()
    directories = {key: value.copy() for key, value in old.get("scope_dirs", {}).items()}
    scoped = directories.setdefault(locale, {})
    for scope in sorted({scope for scope, _ in groups}) if not short_layout else ():
        if scope in scoped:
            continue
        public = t("scope_public_dir", lang)
        base = public if scope == "public" else filename(t("scope_dir_prefix", lang) + scope)
        taken = {path_key(value) for value in scoped.values()} | {".agent-work"}
        candidate = root / base
        if path_key(base) in taken or candidate.is_symlink() or (candidate.exists() and not candidate.is_dir()):
            base = choose_name(root, base, "", taken)
        scoped[scope] = base
    assigned = {}
    reserved = defaultdict(set)
    for relative, entry in entries.items():
        part = Path(relative)
        if not relative.endswith(".md") or any(name.startswith(".") for name in part.parts):
            raise ValueError("知识卡清单包含无效路径。")
        safe_path(root, relative)
        parent, name = part.parent.as_posix(), part.name
        reserved[path_key(parent)].add(path_key(name))
        if short_layout or entry.get("locale") == locale:
            key = entry["scope"], entry["topic"]
            if key in assigned or (not short_layout and scoped.get(key[0]) != parent):
                raise ValueError("知识卡清单包含冲突路径。")
            assigned[key] = relative
    result = {"pages": {}, "conflicts": [], "drift": [], "locked": [], "linked_pages": {}}
    writes = []
    pages = list(visible_pages(root)) if short_layout and groups else []
    discovered = managed_pages(root, pages, groups)
    occupied_names = {path_key(page.name) for page in pages}
    manifest = {"format": 1, "cards": entries, "indexes": indexes, "scope_dirs": directories}

    def plan(relative, table, identity, auto, metadata=None):
        path = safe_path(root, relative)
        entry = table.get(relative, identity)
        if table is indexes and relative not in table and path.exists():
            # An existing index without a manifest belongs to the user.
            result["pages"][relative] = "unmanaged"
            return
        status, before, after, expected = prepare_page(path, entry, auto, metadata, lang, force)
        result["pages"][relative] = status
        if status == "external_change_detected":
            result["conflicts"].append(relative)
            table[relative] = dict(entry, external_change_detected=True)
        elif status == "locked":
            result["locked"].append(relative)
            if table is entries:
                table[relative] = entry
        else:
            final = {**identity, "auto_sha256": expected}
            if status in ("create", "update"):
                result["drift"].append(relative)
                table[relative] = dict(entry, pending_auto_sha256=expected)
                writes.append((path, before, after, table, relative, final))
            else:
                table[relative] = final

    for key, rows in sorted(groups.items()):
        scope, topic = key
        rows.sort(key=lambda row: (row["date"][:10], row["n"]))
        relative = assigned.get(key)
        identity = {"scope": scope, "topic": topic, "locale": locale}
        matches = discovered.get(key, {})
        if len(matches) > 1 or None in matches.values():
            for match in matches:
                result["pages"][match] = "external_change_detected"
                result["conflicts"].append(match)
            continue
        if matches:
            match, auto_hash = next(iter(matches.items()))
            if match != relative:
                # Keep the old checksum on relocation so edited auto blocks still conflict.
                if match in entries:
                    result["pages"][match] = "external_change_detected"
                    result["conflicts"].append(match)
                    continue
                previous = entries.pop(relative, dict(identity, auto_sha256=auto_hash))
                entries[match] = previous
                relative = assigned[key] = match
        if (short_layout and relative and not matches
                and not entries[relative].get("generated_archive")
                and not safe_path(root, relative).exists()):
            entries.pop(relative)
            relative = None
        generated_archive = False
        if relative is None:
            folder = archive_dir if short_layout else scoped[scope]
            taken = reserved[path_key(folder)]
            directory = safe_path(root, folder)
            stem = (archive_dir + "-" if short_layout else "") + filename(topic)
            name = choose_name(directory, stem, ".md", taken | occupied_names)
            taken.add(path_key(name))
            if short_layout:
                occupied_names.add(path_key(name))
            relative = assigned[key] = f"{folder}/{name}"
            generated_archive = short_layout
        elif entries.get(relative, {}).get("generated_archive"):
            generated_archive = Path(relative).parts[0] == archive_dir
        latest = rows[-1]
        metadata = {"topic": topic, "scope": scope, "status": latest["kind"],
                    "updated": latest["date"], "aliases": aliases.get(scope, {}).get(topic, [])}
        if generated_archive:
            identity["generated_archive"] = True
            metadata["type"] = "archive"
            metadata["updated"] = latest["date"][:10]
            metadata["summary"] = (latest["text"] if latest["kind"] == "confirmed"
                                   else "当前无有效定稿。")
        elif short_layout:
            # A human-owned page keeps its frontmatter and all prose outside the markers.
            metadata = None
        plan(relative, entries, identity, card_content(rows, lang), metadata)

    if not short_layout:
        index = t("kb_index_filename", lang)
        links = [(key, assigned[key]) for key in sorted(groups)]
        plan(index, indexes, {}, index_content(links, lang))

    if not check_only:
        def save_manifest():
            safe_path(root, ".agent-work/sync-manifest.json")
            data = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
            if not manifest_file.exists() or manifest_file.read_bytes() != data:
                atomic_bytes(manifest_file, data)

        # Record the intended checksum before replacing a page, allowing a retry after interruption.
        save_manifest()
        updated_archives = set()
        for path, before, after, table, relative, final in writes:
            safe_path(root, relative)
            if (path.read_bytes() if path.exists() else None) != before:
                result["pages"][relative] = "external_change_detected"
                result["conflicts"].append(relative)
                table[relative].pop("pending_auto_sha256")
                table[relative]["external_change_detected"] = True
                continue
            atomic_bytes(path, after)
            table[relative] = final
            if short_layout and Path(relative).parts[0] == archive_dir:
                updated_archives.add(relative)
        save_manifest()
        if updated_archives:
            result["linked_pages"] = archive_backlinks(root, pages, updated_archives, page_locale)
    return result



@contextmanager
def writer_lock(root: Path, lock):
    folder = safe_path(root, ".agent-work")
    lock_file = safe_path(root, ".agent-work/writer.lock")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with lock(lock_file):
        yield


def sync_locked(root: Path, lock, *, lang: str | None = None, force: bool = False) -> dict:
    with writer_lock(root, lock):
        return sync(root, lang=lang, force=force)
