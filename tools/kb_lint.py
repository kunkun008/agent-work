#!/usr/bin/env python3
"""知识库体检：只读检查，加 --write 时只重写目录页。仅用标准库，Python 3.11+。

用法：python3 kb_lint.py 知识库路径 [--home 首页] [--index 目录] [--archive 档案] [--write]
约定：每个一级分类文件夹里有一张同名地图页，例如 项目/项目.md。
档案文件夹放细节和出处，不需要地图页，但每份档案都要有正文页连过去。
退出码：0 通过，1 有必须修的问题。
"""
import argparse
import json
import re
import sys
from pathlib import Path
from urllib.parse import unquote

if __package__:
    from . import kb_locale, kb_sync
else:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import kb_locale
    import kb_sync

DEFAULTS = {"home": "首页", "index": "目录", "archive": "档案", "max_chars": 2000}


def props(text):
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    out = {}
    for line in (match.group(1).splitlines() if match else []):
        key, sep, value = line.partition(":")
        if sep and not line[:1].isspace():
            value = value.strip()
            if value[:1] == '"':
                try:
                    value = json.loads(value)
                except ValueError:
                    pass
            out[key.strip()] = value
    return out


def entry_name(value):
    if (not value or value.startswith(".") or "/" in value or "\\" in value
            or len(value.splitlines()) != 1):
        raise argparse.ArgumentTypeError("请输入知识库内的一级名称")
    return value


def add_options(ap):
    ap.add_argument("--home", type=entry_name)
    ap.add_argument("--index", type=entry_name)
    ap.add_argument("--archive", type=entry_name)
    ap.add_argument("--max-chars", type=int, default=DEFAULTS["max_chars"])
    ap.add_argument("--write", action="store_true")


def generated_archives(root, archive, text):
    manifest = kb_sync.safe_path(root, ".agent-work/sync-manifest.json")
    if not manifest.is_file():
        return set()
    entries = json.loads(manifest.read_bytes()).get("cards", {})
    found = set()
    for path in text:
        relative = path.relative_to(root)
        entry = entries.get(relative.as_posix(), {})
        if relative.parts[0] != archive or not entry.get("generated_archive"):
            continue
        try:
            body = path.read_bytes().decode("utf-8")
            _, fields, offset = kb_sync.frontmatter(body)
            start, end, _ = kb_sync.auto_span(body, offset)
            identity = kb_sync.managed_identity(fields)
        except ValueError:
            continue
        if (identity == (entry.get("scope"), entry.get("topic"))
                and kb_sync.checksum(body[start:end]) == entry.get("auto_sha256")):
            found.add(path)
    return found


def audit(root, a=None, *, write=False, create_only=False):
    root = root.resolve()
    locale = kb_locale.layout_locale(root, "zh")
    a = argparse.Namespace(**vars(a)) if a is not None else argparse.Namespace(write=write)
    for option, key in (("home", "kb_home"), ("index", "kb_catalog"), ("archive", "kb_archive")):
        if getattr(a, option, None) is None:
            setattr(a, option, kb_locale.t(key, locale))
    if not hasattr(a, "max_chars"):
        a.max_chars = DEFAULTS["max_chars"]
    home_name = a.home.removesuffix(".md") + ".md"
    index_name = a.index.removesuffix(".md") + ".md"
    home = kb_sync.safe_path(root, home_name)
    index = kb_sync.safe_path(root, index_name)
    kb_sync.safe_path(root, a.archive)
    if home == index:
        raise ValueError("首页和目录不能是同一文件。")
    files = [p for p in root.rglob("*") if p.is_file()
             and not any(x.startswith(".") for x in p.relative_to(root).parts)
             and not p.is_symlink() and p.resolve().is_relative_to(root)]
    pages = sorted(p for p in files if p.suffix == ".md")
    text, unreadable = {}, []
    for p in pages:
        try:
            text[p] = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            unreadable.append(p)
    pages = list(text)
    meta = {p: props(t) for p, t in text.items()}
    rel = lambda p: p.relative_to(root).as_posix()
    errors, hints = [f"{rel(p)} 读不出来（不是 UTF-8 或没有权限），先修好" for p in unreadable], []
    generated = generated_archives(root, a.archive, text)

    names = {}
    for p in files:
        keys = {p.name, rel(p)}
        if p.suffix == ".md":
            keys |= {p.stem, rel(p)[:-3]}
        for key in keys:
            names.setdefault(key.casefold(), []).append(p)
    if a.write and index not in text:
        # The catalog is about to be created, so links to it are not broken.
        for key in (index.name, index.stem):
            names.setdefault(key.casefold(), []).append(index)
    stems = {}
    for p in pages:
        stems.setdefault(p.stem.casefold(), []).append(p)
    for same in stems.values():
        if len(same) > 1:
            errors.append("重名：" + "、".join(map(rel, same)))

    links = {}
    for p in pages:
        try:
            _, _, offset = kb_sync.frontmatter(text[p])
        except ValueError:
            errors.append(f"YAML 头部缺少结束标记：{rel(p)}")
            offset = 0
        wiki, markdown = kb_sync.markdown_links(text[p][offset:])
        links[p] = set()
        for target in wiki:
            if not target:
                continue
            hit = names.get(target.casefold())
            if hit:
                links[p].add(hit[0])
            else:
                errors.append(f"断链：{rel(p)} → {target}")
        for raw in markdown:
            if re.match(r"[a-z][a-z0-9+.-]*:|#", raw, re.I):
                continue
            target = (p.parent / unquote(raw.split("#")[0])).resolve()
            if target.exists():
                links[p].add(target)
            else:
                errors.append(f"断链：{rel(p)} → {raw}")

    links.pop(index, None)
    in_archive = lambda p: p.relative_to(root).parts[0] == a.archive
    reader = {q: seen for q, seen in links.items() if not in_archive(q)}
    if home not in text:
        errors.append(f"缺少首页：{home_name}")
    groups = {}
    for p in pages:
        parts = p.relative_to(root).parts
        if len(parts) > 1:
            groups.setdefault(parts[0], []).append(p)
    out = [f"# {index.stem}", ""]
    overview = root / (kb_locale.t("kb_overview", locale) + ".md")
    if overview in text:
        for key in ("summary", "updated", "status"):
            if not meta[overview].get(key):
                errors.append(f"缺少 {key}：{rel(overview)}")
        if len(text[overview]) > a.max_chars:
            hints.append(f"偏长，考虑拆分：{rel(overview)}（{len(text[overview])} 字）")
        out += [f"- [[{overview.stem}]]：{meta[overview].get('summary', '')}"
                f"（{meta[overview].get('updated', '')}）", ""]
    generated_prefixes = []
    for group, members in sorted(groups.items()):
        if group == a.archive:
            out += [f"## {group}", "", "细节和出处，从正文页末尾进入。", ""]
            for p in members:
                prefix = f"- [[{rel(p)[:-3]}|{p.stem}]]："
                if p in generated:
                    # These standalone records can be found through context read and
                    # the generated catalog. A human backlink can be added later.
                    generated_prefixes.append(prefix)
                    for key in ("summary", "status", "updated", "aliases"):
                        if not meta[p].get(key):
                            errors.append(f"缺少 {key}：{rel(p)}")
                    if meta[p].get("type") != "archive":
                        errors.append(f"档案类型须为 archive：{rel(p)}")
                    out.append(prefix + kb_sync.plain(meta[p].get("summary", "")))
                else:
                    if not any(p in seen for seen in reader.values()):
                        errors.append(f"档案没有正文页连到：{rel(p)}")
                    out.append(prefix + meta[p].get("summary", ""))
            out.append("")
            continue
        hub = root / group / f"{group}.md"
        if hub not in text:
            errors.append(f"缺少地图页：{group}/{group}.md")
        elif home in text and hub not in links[home]:
            errors.append(f"首页没有连到：{rel(hub)}")
        out += [f"## {group}", ""]
        for p in members:
            if p == hub:
                continue
            if hub in text and p not in links[hub]:
                errors.append(f"地图页没有收录：{rel(p)}")
            for key in ("summary", "updated", "status"):
                if not meta[p].get(key):
                    errors.append(f"缺少 {key}：{rel(p)}")
            if len(text[p]) > a.max_chars:
                hints.append(f"偏长，考虑拆分：{rel(p)}（{len(text[p])} 字）")
            if not any(p in seen for q, seen in reader.items() if q not in (hub, p)):
                hints.append(f"只有地图页连到它：{rel(p)}")
            out.append(f"- [[{rel(p)[:-3]}|{p.stem}]]：{meta[p].get('summary', '')}"
                       f"（{meta[p].get('updated', '')}）")
        out.append("")
    content = "\n".join(out)
    current = text.get(index)
    if a.write:
        if create_only:
            try:
                with index.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(content)
            except FileExistsError:
                pass
        elif current != content:
            kb_sync.atomic_bytes(index, content.encode("utf-8"))
    elif current != content:
        def human_catalog(catalog):
            lines = [line for line in catalog.split("\n")
                     if not any(line.startswith(prefix) for prefix in generated_prefixes)]
            empty_archive = [f"## {a.archive}", "", "细节和出处，从正文页末尾进入。", "", ""]
            for i in range(len(lines)):
                if lines[i:i + len(empty_archive)] == empty_archive:
                    del lines[i:i + len(empty_archive)]
                    break
            return "\n".join(lines)

        if generated_prefixes and current is not None and human_catalog(current) == human_catalog(content):
            hints.append("目录页的自动档案条目可用 --write 更新")
        else:
            errors.append("目录页已过期，请加 --write 重建")
    for line in errors:
        print("必须修 ", line)
    for line in hints:
        print("可考虑 ", line)
    print(f"共 {len(pages)} 页，{sum(map(len, links.values()))} 条页间连接，"
          f"{len(errors)} 个必须修，{len(hints)} 个可考虑")
    return bool(errors)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    add_options(ap)
    args = ap.parse_args()
    return audit(args.root, args)


if __name__ == "__main__":
    sys.exit(main())
