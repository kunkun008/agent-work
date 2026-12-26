#!/usr/bin/env python3
"""setup.py — 一次性初始化、任意语言配置、精准清示例与独立角色入口拼装。"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(os.environ.get("TM_ROOT", Path(__file__).resolve().parent.parent)).resolve()
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import kb_lint
import kb_locale
import kb_merge  # noqa: E402
import kb_sync  # noqa: E402
import raw_feed  # noqa: E402
import tm  # noqa: E402

LANG_LINE_RE = re.compile(r"^- \*\*(?:语言约定|Language)\*\*[：:].*$", re.M)

# 内置示例卡片精确路径（校验内置内容；若卡下有新增留言则整组保留，绝不整树删除 tasks/demo/）
DEMO_BUNDLES: list[tuple[str, str, set[str]]] = [
    ("net-20261217-sync", "tasks/net/archive/2026/net-20261217-sync.md", set()),
    ("net-20261217-backup", "tasks/net/active/net-20261217-backup.md", set()),
    ("life-20261217-arrival", "tasks/life/archive/2026/life-20261217-arrival.md", set()),
    ("life-20261217-monitor", "tasks/life/active/life-20261217-monitor.md", set()),
    ("demo-20261210-backup-audit", "tasks/demo/active/demo-20261210-backup-audit.md", {"20261210-091500-daily-a1b2.md"}),
    ("demo-20261210-quick-check", "tasks/demo/active/demo-20261210-quick-check.md", set()),
    ("demo-20261120-initial-setup", "tasks/demo/archive/2026/demo-20261120-initial-setup.md", set()),
]


KNOWLEDGE_CHOICES = {"": "off", "1": "off", "2": "cards", "3": "extended",
                     "off": "off", "cards": "cards", "extended": "extended"}


CORE_CHOICES = ("knowledge", "raw", "entry_scope")


def ask_knowledge(lang: str) -> str:
    print(kb_locale.t("setup_knowledge", lang))
    while True:
        choice = input(kb_locale.t("setup_knowledge_choice", lang)).strip().lower()
        if choice in KNOWLEDGE_CHOICES:
            return KNOWLEDGE_CHOICES[choice]
        print(kb_locale.t("setup_knowledge_invalid", lang))


def ask_raw(lang: str, default: str = "off") -> str:
    print(kb_locale.t("setup_raw", lang))
    while True:
        choice = input(kb_locale.t("setup_raw_choice", lang, default=default)).strip().lower()
        if not choice:
            return default
        if choice in ("n", "1"):
            return "off"
        if choice in ("y", "2"):
            return "on"
        print(kb_locale.t("setup_raw_invalid", lang))


ENTRY_START = b"<!-- contextseed:entry:start -->"
ENTRY_END = b"<!-- contextseed:entry:end -->"
ENTRY_SEPARATOR = b"<!-- contextseed:entry:added-newline -->"
ENTRY_LINE_END = rb"\r\n|\n|\r"
ENTRY_SCOPE_CHOICES = {"": "local", "1": "local", "2": "project", "3": "global"}


def ask_entry_scope(lang: str) -> str:
    while True:
        choice = input(kb_locale.t("setup_scope_choice", lang)).strip()
        if choice in ENTRY_SCOPE_CHOICES:
            return ENTRY_SCOPE_CHOICES[choice]
        print(kb_locale.t("setup_scope_invalid", lang))


def entry_target(path: Path) -> Path:
    # Check the supplied path before resolving it so links followed by ".." also fail.
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError(f"入口文件及其上级目录不能使用符号链接：{path}")
    target = path.resolve()
    if target.parent == ROOT and target.name.casefold() in {"agents.md", "claude.md", "gemini.md"}:
        raise ValueError(f"不能将本库的入口设为接入目标：{target}")
    if target.exists() and not target.is_file():
        raise ValueError(f"入口目标必须是普通文件：{target}")
    return target


def managed_entry_span(body: bytes) -> tuple[int, int] | None:
    counts = body.count(ENTRY_START), body.count(ENTRY_END)
    if counts == (0, 0):
        return None
    if counts == (1, 1):
        start = re.search(rb"(?<![^\r\n])" + ENTRY_START + rb"(?=" + ENTRY_LINE_END + rb")", body)
        end = re.search(rb"(?<![^\r\n])" + ENTRY_END + rb"(?=" + ENTRY_LINE_END + rb"|\Z)", body)
        if start and end and start.end() < end.start():
            return start.start(), end.end()
    raise ValueError("入口文件的受管标记不完整、重复或位置无效。")


def update_entry(body: bytes, pointer: bytes | None) -> tuple[bytes, bool]:
    bom = b"\xef\xbb\xbf" if body.startswith(b"\xef\xbb\xbf") else b""
    content = body[len(bom):]
    span = managed_entry_span(content)
    if span is None and pointer is None:
        return body, False

    if span is None:
        newline_match = re.search(ENTRY_LINE_END, content)
        newline = newline_match[0] if newline_match else b"\n"
        # Record a line break added after an unterminated user line for exact uninstall.
        added_separator = bool(content and not content.endswith((b"\r", b"\n")))
        prefix = content + (newline if added_separator else b"")
        suffix = newline
    else:
        start, end = span
        newline = re.match(ENTRY_LINE_END, content[start + len(ENTRY_START):])[0]
        prefix, suffix = content[:start], content[end:]
        added_separator = ENTRY_SEPARATOR in content[start:end].splitlines()
        if pointer is None:
            suffix = re.sub(rb"^(?:" + ENTRY_LINE_END + rb")", b"", suffix, count=1)
            if added_separator and (not suffix or suffix.startswith((b"\r", b"\n"))):
                prefix = prefix.removesuffix(newline)
            return bom + prefix + suffix, True

    lines = [ENTRY_START, *pointer.splitlines()]
    if added_separator:
        lines.append(ENTRY_SEPARATOR)
    lines.append(ENTRY_END)
    return bom + prefix + newline.join(lines) + suffix, True


def write_entry(path: Path, target: Path, before: bytes | None, after: bytes) -> None:
    mode = stat.S_IMODE(target.stat().st_mode) if before is not None else None
    fd, temp = tempfile.mkstemp(prefix=".contextseed-entry-", dir=target.parent)
    temporary = Path(temp)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(after)
            stream.flush()
            if mode is not None:
                temporary.chmod(mode)
            os.fsync(stream.fileno())
        if entry_target(path) != target or (target.read_bytes() if target.exists() else None) != before:
            raise ValueError(f"入口文件在写入前已变动，请重新核对：{path}")
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def markdown_code(text: str) -> str:
    longest_run = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest_run + 1)
    return f"{fence} {text} {fence}" if longest_run else f"{fence}{text}{fence}"


def role_manual(role: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", role):
        raise ValueError("非法岗位短名")
    for path in (tm.ROLES_DIR / role / "AGENT.md", ROOT / "roles" / f"{role}.md"):
        if path.is_file():
            return path
    raise ValueError(f"找不到岗位说明：{role}")


def overview_page() -> Path | None:
    """The shared overview, when long-term knowledge is on and the page exists."""
    cfg = tm.settings()
    if cfg.get("knowledge", "off") == "off":
        return None
    try:
        base = kb_sync.knowledge_root(ROOT, cfg.get("kb_root", "knowledge"))
    except ValueError:
        return None
    locale = kb_locale.layout_locale(base, cfg.get("language"))
    page = base / (kb_locale.t("kb_overview", locale) + ".md")
    return page if page.is_file() else None


def entry_pointer(lang: str, actor: str | None = None, role: str | None = None) -> bytes:
    root = ROOT.as_posix()
    actor = tm.one_line(actor, "署名") if actor else None
    if any(mark.decode() in text for mark in (ENTRY_START, ENTRY_END, ENTRY_SEPARATOR)
           for text in (root, actor or "")) or set(root) & {"\r", "\n"}:
        raise ValueError("库路径和署名不能含换行或受管标记。")
    if actor and tm.scan_secrets(actor):
        raise ValueError("署名不能含凭据。")
    quoted = re.sub(r'([\\$"`])', r'\\\1', root)
    identity = [kb_locale.t("setup_entry_actor", lang, actor=markdown_code(actor)) if actor
                else kb_locale.t("setup_entry_no_actor", lang)]
    if role:
        identity.append(kb_locale.t("setup_entry_role", lang, role=markdown_code(role_manual(role).as_posix())))
    pages = markdown_code(f"{root}/{tm.CURRENT_FILE.relative_to(tm.ROOT).as_posix()}")
    if overview := overview_page():
        catalog = overview.with_name(kb_locale.t("kb_catalog", kb_locale.layout_locale(overview.parent, lang)) + ".md")
        pages = kb_locale.t("setup_entry_pages", lang, overview=markdown_code(overview.as_posix()),
                            catalog=markdown_code(catalog.as_posix()), current=pages)
    task = f'python3 "{quoted}/tools/tm.py"'
    rule = kb_locale.t("entry_rule", lang, start=markdown_code(f"{task} start"), pages=pages,
                       find=markdown_code(f'{task} find {kb_locale.t("setup_entry_find", lang)}'))
    return kb_locale.t("setup_external_entry", lang, root=markdown_code(root), rule=rule,
                       entry=markdown_code(root + "/AGENTS.md"),
                       identity=("" if kb_locale.resolve_locale(lang) == "zh" else " ").join(identity),
                       task=markdown_code(task),
                       context=markdown_code(f'python3 "{quoted}/tools/context.py"'),
                       override=markdown_code(f'TM_ROOT="{quoted}"')).encode("utf-8")


def attached_entries(cfg: dict) -> dict[str, dict]:
    rows = cfg.get("attached_entries", [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) or not isinstance(row.get("path"), str)
                                         for row in rows):
        tm.die("本机设置中的接入记录不可读，先修复配置。", 2)
    return {row["path"]: {k: row.get(k) for k in ("path", "actor", "role", "lang")} for row in rows}


def record_entries(changed: dict[str, dict | None], scope: str | None) -> None:
    """Remember which assistants are attached. Library-wide defaults are never touched."""
    def merge(cfg):
        rows = attached_entries(cfg)
        for path, row in changed.items():
            if row is None:
                rows.pop(path, None)
            else:
                rows[path] = row
        updated = dict(cfg)
        if rows or "attached_entries" in cfg:
            updated["attached_entries"] = [rows[path] for path in sorted(rows)]
        if scope:
            updated["entry_scope"] = scope
            if "ask_before_setup" in cfg:
                updated["ask_before_setup"] = [x for x in cfg["ask_before_setup"] if x != "entry_scope"]
        return updated

    save_settings(merge)


def save_settings(merge) -> None:
    """Apply one change to this device's settings, and write only when something differs."""
    cfg = tm.settings()
    if not cfg or merge(cfg) == cfg:
        return
    with tm.repo_lock():
        tm.atomic_write(tm.LOCAL_CFG, json.dumps(merge(tm.settings()), ensure_ascii=False, indent=2) + "\n")


OWN_HOOK = re.compile(r"tm\.py['\"]? start --json\b")


def session_hook(target: Path) -> dict:
    """Claude Code, Codex and Gemini CLI read the same shape and all accept the same answer."""
    quoted = re.sub(r'([\\$"`])', r'\\\1', ROOT.as_posix())
    hook = {"type": "command", "command": f'{"python" if os.name == "nt" else "python3"} "{quoted}/tools/tm.py" start --json'}
    if target.name == "hooks.json":  # Codex shortens anything above 2,500 tokens unless told otherwise.
        hook["additionalContextLimit"] = 8000
    return hook


def own_hooks(settings) -> list[dict]:
    """Our entries among the session-start hooks. Raises ValueError when the file is not laid out as expected."""
    hooks = settings.get("hooks", {}) if isinstance(settings, dict) else None
    groups = hooks.get("SessionStart", []) if isinstance(hooks, dict) else None
    if not isinstance(groups, list) or any(
            not isinstance(group, dict) or not isinstance(group.get("hooks"), list)
            or any(not isinstance(hook, dict) for hook in group["hooks"]) for group in groups):
        raise ValueError("hooks 的结构不是预期的样子")
    return [hook for group in groups for hook in group["hooks"] if OWN_HOOK.search(str(hook.get("command", "")))]


def update_hook(settings: dict, wanted: dict | None) -> None:
    """Leave exactly one hook of ours (or none), in place. Everything else keeps its order and content."""
    ours = own_hooks(settings)
    if wanted and ours:
        ours[0].update(wanted)
    elif wanted:
        settings.setdefault("hooks", {}).setdefault("SessionStart", []).append({"hooks": [wanted]})
    spare = ours[1:] if wanted else ours
    if not spare:
        return
    groups = settings["hooks"]["SessionStart"]
    for group in list(groups):
        kept = [hook for hook in group["hooks"] if not any(hook is extra for extra in spare)]
        if not kept and group["hooks"]:
            groups.remove(group)
        group["hooks"] = kept
    if not groups:
        del settings["hooks"]["SessionStart"]
    if not settings["hooks"]:
        del settings["hooks"]


def manage_hooks(paths: list[str], attach: bool, lang: str | None) -> None:
    cfg = tm.settings()
    lang = lang or cfg.get("language", "简体中文")
    if attach and not cfg:
        raise ValueError(kb_locale.t("setup_attach_first", lang))
    changes = {}
    for value in paths:
        path = Path(value).expanduser().absolute()
        target = entry_target(path)
        if attach and not target.parent.is_dir():
            raise ValueError(f"设置文件的上级目录不存在：{target.parent}")
        before = target.read_bytes() if target.exists() else None
        hook = session_hook(target)
        try:
            settings = json.loads((before or b"").decode("utf-8-sig").strip() or "{}")
            found = own_hooks(settings)
        except ValueError as exc:
            sample = json.dumps({"hooks": {"SessionStart": [{"hooks": [hook]}]}}, ensure_ascii=False, indent=2)
            raise ValueError(kb_locale.t("setup_hook_manual", lang, path=target, sample=sample)) from exc
        unchanged = found == [hook] if attach else not found
        if not unchanged:
            update_hook(settings, hook if attach else None)
        changes[target] = path, before, settings, unchanged, bool(found)

    for target, (path, before, settings, unchanged, found) in changes.items():
        if not unchanged:
            indent = re.search(rb'\n([ \t]+)"', before or b"")
            body = json.dumps(settings, ensure_ascii=False, indent=indent[1].decode() if indent else 2) + "\n"
            write_entry(path, target, before, body.encode("utf-8"))
        print(kb_locale.t("setup_hook_attached" if attach else "setup_hook_removed" if found else "setup_hook_missing",
                          lang, path=target))
        if attach and target.name == "hooks.json":
            print(kb_locale.t("setup_hook_trust", lang))

    def merge(cfg):
        known, touched = set(attached_hooks(cfg)), {str(target) for target in changes}
        rows = sorted(known | touched if attach else known - touched)
        return {**cfg, "attached_hooks": rows} if rows or "attached_hooks" in cfg else cfg

    save_settings(merge)


def attached_hooks(cfg: dict) -> list[str]:
    rows = cfg.get("attached_hooks", [])
    if not isinstance(rows, list) or any(not isinstance(row, str) for row in rows):
        tm.die("本机设置中的自动送入记录不可读，先修复配置。", 2)
    return rows


def verify_access() -> bool:
    """Read-only check that the library and every attached assistant are still wired up."""
    problems, cfg = [], tm.settings()

    def report(ok, text):
        print(("✓ " if ok else "✗ ") + text)
        if not ok:
            problems.append(text)

    report(bool(cfg), "本库已初始化" if cfg else "本库还没初始化，先按 SETUP.md 运行 setup.py --yes")
    if pending := cfg.get("ask_before_setup"):
        report(False, "还没向用户确认：" + "、".join(pending))
    source = ROOT / "AGENTS.md"
    report(source.is_file(), "主入口 AGENTS.md" + (" 可读" if source.is_file() else " 缺失"))
    if source.is_file():
        allowed = source.read_text(encoding="utf-8")
        for name in ("CLAUDE.md", "GEMINI.md"):
            path = ROOT / name
            same = path.is_file() and path.read_text(encoding="utf-8") in (
                (allowed, tm.GEMINI_POINTER) if name == "GEMINI.md" else (allowed,))
            report(same, f"{name} " + ("与主入口一致" if same else "与主入口不一致"))
    if cfg.get("knowledge", "off") != "off":
        page = overview_page()
        report(page is not None, f"全局速览可读：{page}" if page else "知识库已开启，但没有全局速览页")
        print("· 知识库" + ("随本仓库同步" if tm.knowledge_in_git() else "只在这台设备上，不随仓库同步"))
    rows = attached_entries(cfg)
    for path, row in rows.items():
        who = row.get("actor") or row.get("role") or "未指定署名"
        try:
            body = Path(path).read_bytes()
            current, found = update_entry(body, entry_pointer(row.get("lang") or cfg.get("language", "简体中文"),
                                                              row.get("actor"), row.get("role")))
            attached = managed_entry_span(body.removeprefix(b"\xef\xbb\xbf")) is not None
            state = "接入正常" if current == body else "指针已过期，请重新运行 --attach-entry" if attached else "没有受管指针"
            report(current == body, f"{who}：{state}（{path}）")
        except (OSError, ValueError) as exc:
            report(False, f"{who}：无法核对（{path}，{exc}）")
    if not rows:
        print("· 还没有登记外部助手（仅当前目录使用时属正常）")
    for path in attached_hooks(cfg):
        try:
            found = own_hooks(json.loads(Path(path).read_bytes().decode("utf-8-sig")))
            wanted = session_hook(Path(path))
            current = [{key: hook.get(key) for key in wanted} for hook in found] == [wanted]
            state = "开对话自动送入正常" if current else "自动送入已过期，请重新运行 --attach-hook" if found else "没有自动送入"
            report(current, f"{state}（{path}）")
        except (OSError, ValueError) as exc:
            report(False, f"自动送入无法核对（{path}，{exc}）")
    print("自检通过" if not problems else f"自检未通过：{len(problems)} 项需要处理")
    return not problems


def manage_entries(paths: list[str], attach: bool, lang: str | None, actor: str | None = None,
                   role: str | None = None, scope: str | None = None) -> None:
    cfg = tm.settings()
    if attach and not cfg:
        raise ValueError(kb_locale.t("setup_attach_first", lang or "简体中文"))
    known, recorded = attached_entries(cfg), {}
    default_lang = cfg.get("language", "简体中文")

    changes = {}
    for value in paths:
        path = Path(value).expanduser().absolute()
        target = entry_target(path)
        if target in changes:
            continue
        if attach and not target.parent.is_dir():
            raise ValueError(f"入口文件的上级目录不存在：{target.parent}")
        before = target.read_bytes() if target.exists() else None
        # A refresh keeps the identity this assistant was attached with.
        previous = known.get(str(target), {})
        row = {"path": str(target), "actor": actor or previous.get("actor"), "role": role or previous.get("role"),
               "lang": lang or previous.get("lang")}
        recorded[str(target)] = row if attach else None
        pointer = entry_pointer(row["lang"] or default_lang, row["actor"], row["role"]) if attach else None
        try:
            after, found = update_entry(before or b"", pointer)
        except ValueError as exc:
            raise ValueError(f"{target}：{exc}") from exc
        changes[target] = path, before, after, found

    for target, (path, before, after, found) in changes.items():
        if found and after != before:
            write_entry(path, target, before, after)
        result = "setup_entry_attached" if attach else "setup_entry_removed" if found else "setup_entry_missing"
        print(kb_locale.t(result, lang or default_lang, path=target))
    record_entries(recorded, scope)


def mask_url(url: str) -> str:
    return tm.SECRET_IN_URL.sub(r"\1***@", url)


def update_agents_language(lang: str) -> bool:
    p = ROOT / "AGENTS.md"
    if not p.exists():
        tm.die("找不到根目录 AGENTS.md。")
    text = p.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    new_line = (
        f"- **语言约定**：一律使用 **{lang}** 回复用户并编写任务卡标题与正文"
        "（可通过 `tools/setup.py --lang \"<任意语言>\"` 随时修改）。目录名、文件名、卡号与元数据键名保持英文 ASCII，知识库里给本人看的页面除外，用本人的语言起名。"
    )
    if LANG_LINE_RE.search(text):
        updated = LANG_LINE_RE.sub(lambda match: new_line + ("\r" if match[0].endswith("\r") else ""),
                                   text, count=1)
    else:
        separator = newline if text and not text.endswith(("\r", "\n")) else ""
        updated = text + separator + new_line + newline
    if updated != text:
        kb_sync.atomic_bytes(p, updated.encode("utf-8"))
        return True
    return False


def compile_role_entry(role_name: str, out_dir: Path, mirror_clients: bool) -> list[Path]:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+",role_name):
        tm.die("非法岗位短名")
    role = tm.ROLES_DIR / role_name / "AGENT.md"
    if not role.is_file():
        role = ROOT / "roles" / f"{role_name}.md"
    if not role.is_file():
        tm.die("找不到岗位说明")
    combined = (f"处理此岗位任务时，在工作库 `{ROOT}` 下读取 `AGENTS.md` 和 "
                f"`{role.relative_to(ROOT).as_posix()}`，并在该库根目录运行任务命令。\n")
    names = ["AGENTS.md","CLAUDE.md","GEMINI.md"] if mirror_clients else ["AGENTS.md"]
    for name in names:
        dst = out_dir/name
        if dst.is_symlink() or (dst.exists() and dst.read_text(encoding="utf8")!=combined):
            tm.die(f"已有不同内容，拒绝覆盖：{dst}")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for name in names:
        dst = out_dir / name
        tm.atomic_write(dst, combined)
        written.append(dst)
    return written


BUILTIN_HASH = {"net-20261217-sync.md":"ae4e8514b34a5ed47515f43d2a99e6d582c6c9ae806c51720079127f1abd5357", "net-20261217-backup.md":"46e998508da5c648f1e1e21731dbec49a11479188c316166ec769f1ad9bf1025", "life-20261217-arrival.md":"eb07b3839fe0d8d1ba35e7a97ad5a0043c37d0478479fecafd740e7704f350c5", "life-20261217-monitor.md":"5214f44c96ba65ef321ccc8f36315a35a21f50a65f234822e0b22cf2eb3f5aa4", 'demo-20261120-initial-setup.md': 'e4d4ff37c27571fbaae9359867b0611976d1d3b4138f4f0ac68b45562dafd6bd', 'demo-20261210-backup-audit.md': '2d4a36de3cdc07aadfb2c97b102b8dda226fa6f2401dd9c14980571f523a25dd', 'demo-20261210-quick-check.md': '6074fe1ea36318dee1599369c21cea2ad9eea2e4e4d6a103028025224cc11401', '20261210-091500-daily-a1b2.md': 'f746b364d728af3608d006b69407df58f71d5af1fb425487cec2be467fcb3fe9'}

def drop_demo_candidates() -> None:
    """Clear review candidates collected from demo cards that no longer exist."""
    gone = {tid for tid, _, _ in DEMO_BUNDLES if not tm.card_locations().get(tid)}
    try:
        base = kb_sync.knowledge_root(ROOT, tm.settings().get("kb_root", "knowledge"))
        path = kb_sync.safe_path(base, ".agent-work/history.json")
    except ValueError:
        return
    if not gone or not path.is_file():
        return
    with kb_sync.writer_lock(base, tm.repo_lock):
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get("format") != 1:
            return
        before = json.dumps(state)
        rows, is_demo = state["records"], lambda row: row["kind"] == "task" and row["source"] in gone
        # Row numbers are positions, so only a trailing run can be removed outright.
        while rows and is_demo(rows[-1]):
            rows.pop()
        for row in rows:
            if is_demo(row) and "resolved" not in row:
                row["resolved"] = {"at": tm.now_str(), "actor": "setup", "reason": "内置示例已清理"}
        baseline = state.get("task_baseline", {})
        for tid in gone & baseline.keys():
            del baseline[tid]
        if json.dumps(state) != before:
            tm.atomic_write(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def git_identity_ready() -> bool:
    return (os.environ.get("TM_NO_GIT") == "1" or not tm.in_git_repo()
            or all(tm.run_git("var", name).returncode == 0
                   for name in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT")))


def defer_commit(_msg: str, paths: list[Path], auto_push: bool = False) -> None:
    """Stand-in while Git has no identity. The next sync commits these paths."""
    tm.save_pending_rels(sorted(set(tm.load_pending_rels()) | {tm.rel_str(p) for p in paths}))


def clean_demo() -> tuple[list[Path], list[str]]:
    removed, preserved = [], []
    with tm.repo_lock():
        for tid, card_rel, builtin_notes in DEMO_BUNDLES:
            fp = ROOT / card_rel
            notes = tm.inbox_notes(tid) if "/archive/" not in card_rel else []
            extra = [np for np in notes if np.name not in builtin_notes]
            if any(x.is_symlink() or hashlib.sha256(x.read_text(encoding="utf-8").encode()).hexdigest()!=BUILTIN_HASH.get(x.name) for x in [fp,*notes] if x.exists()):
                preserved.append(f"{card_rel}（内容已修改）")
                continue
            if extra:
                preserved.append(f"{card_rel}（含新增留言 {len(extra)} 条）")
                continue
            if fp.exists():
                fp.unlink()
                removed.append(fp)
            for np in notes:
                np.unlink()
                removed.append(np)

        for d in (tm.TASKS_DIR / "demo" / "inbox" / "demo-20261210-backup-audit", tm.TASKS_DIR / "demo" / "inbox", tm.ARCHIVE_DIR / "2026"):
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
        drop_demo_candidates()
        if removed:
            idx_paths = tm.rebuild_indexes()
            if tm.in_git_repo():
                tm.git_commit_paths("setup: remove built-in demo examples and rebuild indexes", [*removed, *idx_paths])
    return removed, preserved


def configure_remote(detach_origin: bool, remote_url: str | None) -> None:
    if not tm.in_git_repo():
        return
    if detach_origin and remote_url:
        tm.die("--detach-origin 与 --remote 不能同时使用。")
    has_origin = tm.run_git("remote", "get-url", "origin").returncode == 0

    if detach_origin:
        if has_origin:
            r = tm.run_git("remote", "remove", "origin")
            if r.returncode != 0 or tm.run_git("remote", "get-url", "origin").returncode == 0:
                tm.die(f"移除 origin 失败：{tm.clean_git_err(r)}", 3)
            print("✓ 已移除公开模板自带的 origin（当前为纯本机模式）")
        return

    if remote_url:
        target = remote_url.strip()
        if not target:
            tm.die("--remote 地址不能为空。")
        if has_origin:
            unset_r = tm.run_git("config", "--unset-all", "remote.origin.pushurl")
            if unset_r.returncode not in (0, 5):
                tm.die(f"清理旧 pushurl 失败：{tm.clean_git_err(unset_r)}", 3)
            r = tm.run_git("remote", "set-url", "origin", target)
        else:
            r = tm.run_git("remote", "add", "origin", target)
        if r.returncode != 0:
            tm.die(f"配置远端 origin 失败：{tm.clean_git_err(r)}", 3)
        fetch_urls = [u.strip() for u in tm.run_git("remote", "get-url", "--all", "origin").stdout.splitlines() if u.strip()]
        push_urls = [u.strip() for u in tm.run_git("remote", "get-url", "--push", "--all", "origin").stdout.splitlines() if u.strip()]
        if fetch_urls != [target] or push_urls != [target]:
            tm.die(f"远端读回校验不一致（期望 {mask_url(target)}）。", 3)
        print(f"✓ 已配置并核验私有远端 origin：{mask_url(target)}")
        return

    if has_origin:
        push_urls = [mask_url(u.strip()) for u in tm.run_git("remote", "get-url", "--push", "--all", "origin").stdout.splitlines() if u.strip()]
        print(f"⚠️ 提示：当前 origin 推送目标为 {', '.join(push_urls) or '未知'}；首次 sync 推送前请确认它是私有仓库，或用 --detach-origin / --remote 切换。")


def refuse_knowledge_git(choice, kb_root):
    """Check before anything is written, so that a refused switch changes nothing."""
    if kb_root is None:
        tm.die("知识库没有开启，先用 --knowledge cards 开启。", 2)
    if not kb_root.is_relative_to(ROOT):
        tm.die(f"知识库在本库外面（{kb_root}），放不进这个仓库。先移进来，再用 --kb-root 指定。", 2)
    if not tm.in_git_repo():
        tm.die("本库还不是 Git 仓库，没有地方可以同步。", 2)
    folder = tm.rel_str(kb_root)
    if choice == "off":
        if tm.run_git("ls-files", "-z", "--", folder).stdout:
            tm.die(f"知识库已经提交过，旧版本会一直留在仓库历史里，关掉也收不回来。确实要停：先备份 {folder}/，再运行 "
                   f"git rm -r --cached -- {shlex.quote(folder)} 并提交。其他设备同步后，那边的知识页会被删掉。", 2)
        return
    for parent in list(Path(folder).parents)[-2::-1]:
        if tm.run_git("check-ignore", "-q", "--no-index", "--", parent.as_posix() + "/").returncode == 0:
            tm.die(f"{parent.as_posix()}/ 已被 .gitignore 排除，里面的知识库进不了仓库。请把知识库放到别的位置。", 2)


def report_knowledge_git():
    if tm.knowledge_in_git() is None:
        root = kb_sync.knowledge_root(ROOT, tm.settings()["kb_root"])
        rule = tm.run_git("check-ignore", "-v", "--no-index", "--", tm.rel_str(root) + "/AGENTS.md").stdout.split("\t")[0]
        tm.die(f"还有别的忽略规则挡着知识库（{rule}），现在不会同步。删掉那条规则后重新运行。", 2)
    urls = tm.run_git("remote", "get-url", "--push", "--all", "origin").stdout.split()
    where = f"下次 sync 送到 {'、'.join(map(mask_url, urls))}" if urls else "配好远端后随 sync 送出"
    pages = tm.changed_knowledge()[0]
    print(f"✓ 知识库会随本仓库同步，待提交 {len(pages)} 个文件，{where}。这个仓库必须是私有的，送出后旧版本会一直留在历史里。")


def update_gitignore(kb_root, travel=None):
    path = ROOT / ".gitignore"
    if path.is_symlink():
        tm.die(".gitignore 不能使用符号链接。", 2)
    original = path.read_bytes().decode("utf-8") if path.exists() else ""
    patterns = ["/knowledge/.agent-work/writer.lock"]
    if kb_root is not None and kb_root.is_relative_to(ROOT):
        folder = "/" + "".join("\\" + char if char in "[]*?\\ " else char
                               for char in kb_root.relative_to(ROOT).as_posix())
        patterns.append(folder + "/.agent-work/writer.lock")
    existing = set(original.splitlines())
    added = list(dict.fromkeys(rule for rule in patterns if rule not in existing))
    newline = "\r\n" if "\r\n" in original else "\n"
    begin, end = tm.KB_GIT
    if travel:
        original = re.sub(f"{re.escape(begin)}.*?{re.escape(end)}(?:\r?\n)?", "", original, flags=re.S)
    if travel == "on":
        # Last, because the last matching rule wins. Hidden files belong to apps, and of the ledger folder only the ledgers go.
        added += [begin, f"!{folder}/", f"{folder}/**/.*", f"!{folder}/.agent-work/", f"{folder}/.agent-work/*",
                  *(f"!{folder}/{name}" for name in kb_merge.RECORDS), end]
    separator = newline if added and original and not original.endswith(("\r", "\n")) else ""
    content = original + separator + "".join(rule + newline for rule in added)
    if content == (path.read_bytes().decode("utf-8") if path.exists() else ""):
        return False
    kb_sync.atomic_bytes(path, content.encode("utf-8"))
    return True


def real_tasks_exist():
    demos = {ROOT / relative: (tid, builtin_notes) for tid, relative, builtin_notes in DEMO_BUNDLES}
    for key, paths in tm.card_locations().items():
        if not tm.CARD_ID_RE.fullmatch(key):
            continue
        for path in paths:
            if path not in demos:
                return True
            tid, builtin_notes = demos[path]
            if (hashlib.sha256(path.read_bytes()).hexdigest() != BUILTIN_HASH[path.name]
                    or any(note.name not in builtin_notes for note in tm.inbox_notes(tid))):
                return True
    return False


def ask_baseline(lang):
    while True:
        answer = input(kb_locale.t("setup_baseline", lang)).strip().lower()
        if answer in ("", "是", "yes", "y"):
            return True
        if answer in ("否", "no", "n"):
            return False
        print(kb_locale.t("setup_baseline_invalid", lang))


def short_identifier(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", value) or tm.scan_secrets(value):
        raise argparse.ArgumentTypeError("请输入 1–64 位的来源或排除短标识，不得含凭据。")
    return value


def update_raw_auto(cfg, args):
    """Which chats a consolidation run exports by itself. Never chosen on the person's behalf."""
    if args.raw_auto is None:
        if args.raw_include or args.raw_since or args.raw_review_since:
            tm.die("--raw-include、--raw-since 和 --raw-review-since 要和 --raw-auto 一起用。", 2)
        return
    if args.raw_auto == "none":
        cfg.pop("raw_auto", None)
        return
    if cfg["knowledge"] != "extended" or cfg["raw"] != "on":
        tm.die("自动导出对话需要 --knowledge extended 和 --raw on。先向用户说明会存下对话原文，同意后再开。", 2)
    chosen = cfg.setdefault("raw_auto", {}).setdefault(args.raw_auto, {})
    chosen["include"] = list(dict.fromkeys([*chosen.get("include", []), *(args.raw_include or [])]))
    if not chosen["include"]:
        tm.die("先问用户要导出哪些助手的对话，再用 --raw-include 编号 逐个指定。", 2)
    now = dt.datetime.now(tm.TZ)
    for name, option, given in (("since", "--raw-since", args.raw_since), ("review_since", "--raw-review-since", args.raw_review_since)):
        if not given:
            continue
        try:
            day = dt.datetime.fromisoformat(given)
        except ValueError:
            tm.die(f"{option} 请写 2026-12-20 这样的日期。", 2)
        day = day if day.tzinfo else day.replace(tzinfo=tm.TZ)
        if day > now:
            tm.die(f"{option} 不能晚于现在。", 2)
        chosen[name] = day.isoformat()
    chosen.setdefault("since", now.isoformat(timespec="seconds"))
    # A scheduled run may start with a shorter PATH than this one.
    if program := shutil.which(args.raw_auto):
        chosen["program"] = program


def write_missing(path, text):
    # Exclusive creation also protects a file created while setup was running.
    try:
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
    except FileExistsError:
        if not path.is_file() or path.is_symlink():
            raise


def initialize_knowledge(root, locale):
    name = lambda key: kb_locale.t("kb_" + key, locale)
    home, catalog, archive = (name(key) for key in ("home", "catalog", "archive"))
    about, communication = name("about"), name("communication")
    pending, changelog, overview = name("pending"), name("changelog"), name("overview")
    today = tm.now_str()[:10]
    pages = {
        f"{home}.md": f"# {home}\n\n- [[{about}/{about}|{about}]]\n",
        f"{changelog}.md": f"# {changelog}\n",
        f"{pending}.md": f"# {pending}\n\n{name('pending_text')}\n",
        "AGENTS.md": f"# AGENTS.md\n\n{name('rules')}\n",
        f"{about}/{about}.md": (
            f"---\ntype: map\nupdated: {today}\n---\n\n# {about}\n\n"
            f"- [[{communication}]] · {name('communication_summary')}\n"
        ),
        f"{about}/{communication}.md": (
            f"---\nsummary: {json.dumps(name('communication_summary'), ensure_ascii=False)}\n"
            f"aliases: []\nstatus: current\nupdated: {today}\n---\n\n# {communication}\n"
        ),
    }
    fresh = not kb_sync.safe_path(root, catalog + ".md").exists()
    if fresh:
        text = kb_locale.t("kb_overview_text", locale, about=about, communication=communication, catalog=catalog)
        pages[f"{overview}.md"] = (
            f"---\nsummary: {json.dumps(name('overview_summary'), ensure_ascii=False)}\n"
            f"aliases: []\nstatus: current\nupdated: {today}\n---\n\n# {overview}\n\n{text}\n")
    started = not fresh and any(kb_sync.safe_path(root, part).exists() for part in (archive, overview + ".md"))
    kb_sync.safe_path(root, archive).mkdir(parents=True, exist_ok=True)
    if started:
        return  # Somebody already works here. A page they removed or renamed must not come back.
    kb_sync.safe_path(root, about).mkdir(exist_ok=True)
    for relative, body in pages.items():
        write_missing(kb_sync.safe_path(root, relative), body)
    if fresh:
        kb_lint.audit(root, write=True, create_only=True)


def append_knowledge_entry(root, locale, lang):
    path = ROOT / "AGENTS.md"
    original = path.read_bytes()
    text = original.decode("utf-8")
    relative = Path(os.path.relpath(root, ROOT)).as_posix() if root.anchor == ROOT.anchor else root.as_posix()
    catalog = kb_locale.t("kb_catalog", locale)
    existing = re.search(r"本机(?:个人)?知识库在|(?:本地|长期)知识(?:库)?在|for local knowledge|local knowledge base", text, re.I)
    if "knowledge/" in text or f"{relative}/" in text or existing:
        return False
    newline = b"\r\n" if b"\r\n" in original else b"\n"
    separator = newline if original and not original.endswith((b"\r", b"\n")) else b""
    overview = kb_locale.t("kb_overview", locale)
    first = (kb_locale.t("setup_entry_overview", lang, root=relative, overview=overview)
             if (root / f"{overview}.md").is_file() else "")
    entry = kb_locale.t("setup_entry", lang, root=relative, index=catalog, overview=first)
    kb_sync.atomic_bytes(path, original + separator + entry.encode("utf-8") + newline)
    return True


def configure_obsidian(path):
    existing = json.loads(path.read_bytes()) if path.exists() else {}
    if not isinstance(existing, dict):
        raise ValueError("Obsidian graph.json 须为 JSON 对象。")
    desired = existing | {
        "search": '-path:"档案/" -path:"Archive/" -file:AGENTS -file:目录 -file:Index '
                  '-file:更新记录 -file:Changelog -file:待定 -file:Pending',
        "hideUnresolved": True,
    }
    if desired != existing:
        kb_sync.atomic_bytes(path, (json.dumps(desired, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def main() -> None:
    ap = argparse.ArgumentParser(description="初始化工作记忆库（任意语言）、建首卡清示例或拼装独立岗位入口。")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--lang", help="任意语言（如 简体中文、English、日本語、Español）")
    ap.add_argument("--actor", help="本机默认署名")
    ap.add_argument("--mode",choices=("solo","shared","roles"),help="单人、共享对话、固定岗位")
    ap.add_argument("--knowledge",choices=("off","cards","extended"),help="关闭（首次默认）、仅从任务卡整理、另加长期授权的摘录")
    ap.add_argument("--raw", choices=("off", "on"), help="独立设置本机原文层，首次默认关闭，extended 兼容默认开启")
    ap.add_argument("--kb-root",help="知识库目录，默认 knowledge")
    ap.add_argument("--knowledge-git", choices=("on", "off"), help="知识库要不要随本仓库同步到其他设备，默认不同步，仓库须为私有")
    ap.add_argument("--baseline-existing", action="store_true", help="开启知识库后记录存量任务卡基线")
    ap.add_argument("--raw-source", action="append", type=short_identifier, help="原文来源白名单短标识，可重复")
    ap.add_argument("--raw-exclude", action="append", type=short_identifier, help="原文排除短标识，可重复")
    ap.add_argument("--raw-auto", choices=(*raw_feed.APPS, "none"), help="整理知识时先自动导出这个软件里的对话，none 关闭")
    ap.add_argument("--raw-include", action="append", type=short_identifier, metavar="ID", help="配合 --raw-auto：导出哪个助手的对话，可重复，只增不减")
    ap.add_argument("--raw-since", metavar="日期", help="配合 --raw-auto：从哪天的对话开始存，默认从现在起")
    ap.add_argument("--raw-review-since", metavar="日期", help="配合 --raw-auto：更早的只存不核对，适合以前已经整理过的")
    ap.add_argument("--review-cadence", choices=("session", "weekly", "manual"), help="整理频率偏好")
    ap.add_argument("--obsidian", action="store_true", help="显式配置 Obsidian 图谱")
    ap.add_argument("--exclude",action="append",help="本机不允许记录的字面词，重复传入多个。不要传秘密。")
    ap.add_argument("--show",action="store_true",help="只读显示设置概况")
    ap.add_argument("--remote", help="配置私有 Git 远端地址")
    ap.add_argument("--detach-origin", action="store_true", help="移除公开模板 origin，切纯本机模式")
    ap.add_argument("--first-id")
    ap.add_argument("--first-domain")
    ap.add_argument("--first-slug")
    ap.add_argument("--first-title", help="顺手建首卡的标题（建完自动清理内置示例）")
    ap.add_argument("--first-next")
    ap.add_argument("--first-light", action="store_true")
    ap.add_argument("--clean-demo", action="store_true")
    ap.add_argument("--entry-scope", choices=("local", "project", "global"), help="记录用户确认的接入范围")
    ap.add_argument("--change-defaults", action="store_true", help="已初始化后，确认修改全局默认署名或协作方式")
    ap.add_argument("--verify", action="store_true", help="只读自检：入口、知识库、每个已接入助手的指针和自动送入")
    ap.add_argument("--print-entry", action="store_true",
                    help="只读打印接入块，供粘贴到没有规则文件的助手设置（如 SOUL），可配合 --actor、--role、--lang")
    ap.add_argument("--role", help="配合 --out 拼装岗位入口，或配合 --attach-entry 写入该助手的岗位手册")
    entries = ap.add_mutually_exclusive_group()
    entries.add_argument("--attach-entry", action="append", metavar="PATH", help="向指定规则文件追加或更新受管指针，可重复")
    entries.add_argument("--remove-entry", action="append", metavar="PATH", help="从指定规则文件移除受管指针，可重复")
    entries.add_argument("--attach-hook", action="append", metavar="PATH",
                         help="在客户端设置文件里登记开对话自动送入速览（Claude Code settings.json、Codex hooks.json、Gemini settings.json），可重复")
    entries.add_argument("--remove-hook", action="append", metavar="PATH", help="取消自动送入，可重复")
    ap.add_argument("--out", help="配合 --role：输出目录")
    ap.add_argument("--all-clients", action="store_true")
    ap.add_argument("--gemini-entry", choices=("short","full"), help="只在能读取 AGENTS.md 的客户端选 short")
    args = ap.parse_args()

    if args.show and len(sys.argv)!=2:
        tm.die("--show 是独立的只读查询，请勿同时指定其他操作。",2)
    defaults = vars(ap.parse_args([]))
    options = {name for name, value in vars(args).items() if value != defaults[name]}
    if args.attach_entry or args.remove_entry:
        allowed = {"attach_entry", "lang", "actor", "role", "entry_scope"} if args.attach_entry else {"remove_entry", "lang"}
        if options - allowed:
            ap.error("--attach-entry 只能与 --lang、--actor、--role、--entry-scope 一起使用，--remove-entry 只能与 --lang 一起使用。")
        lang = tm.one_line(args.lang, "语言") if args.lang else None
        try:
            manage_entries(args.attach_entry or args.remove_entry, bool(args.attach_entry), lang,
                           args.actor, args.role, args.entry_scope)
        except (OSError, RuntimeError, ValueError) as exc:
            tm.die(str(exc), 2)
        return

    if args.attach_hook or args.remove_hook:
        if options - {"attach_hook", "remove_hook", "lang"}:
            ap.error("--attach-hook 和 --remove-hook 只能与 --lang 一起使用。")
        try:
            manage_hooks(args.attach_hook or args.remove_hook, bool(args.attach_hook), args.lang)
        except (OSError, RuntimeError, ValueError) as exc:
            tm.die(str(exc), 2)
        return

    if args.print_entry:
        if options - {"print_entry", "lang", "actor", "role"}:
            ap.error("--print-entry 只能与 --lang、--actor、--role 一起使用。")
        try:
            body, _ = update_entry(b"", entry_pointer(args.lang or tm.settings().get("language", "简体中文"),
                                                      args.actor, args.role))
        except ValueError as exc:
            tm.die(str(exc), 2)
        print(body.decode("utf-8"), end="")
        return
    if args.verify:
        if options != {"verify"}:
            ap.error("--verify 是独立的只读自检，请勿同时指定其他操作。")
        sys.exit(0 if verify_access() else 1)

    standalone_role = args.role and options <= {"role", "out", "all_clients", "yes"}
    if standalone_role:
        if not args.out:
            tm.die("--role 必须配合 --out <目标目录>。")
        out_dir = Path(args.out).resolve()
        if out_dir == ROOT:
            tm.die("禁止覆盖共享仓库根目录 AGENTS.md。")
        written = compile_role_entry(args.role, out_dir, args.all_clients)
        print(f"✓ 已为岗位「{args.role}」拼装入口到 {out_dir}：{', '.join(p.name for p in written)}")
        return

    identity_ready = args.show or git_identity_ready()
    if not identity_ready:
        tm.git_commit_paths = defer_commit
    if options == {"clean_demo"}:
        tm.protect_origin()
        removed, preserved = clean_demo()
        print(f"✓ 已清理 {len(removed)} 个内置示例（保留 templates/）" if removed else "没有可清理的内置示例。")
        if preserved:
            print(f"已保留含新留言的示例卡：{', '.join(preserved)}")
        if not identity_ready:
            print(kb_locale.t("setup_no_identity", tm.settings().get("language", "简体中文")))
        return

    cfg = tm.settings()
    if args.show:
        summary = {k: cfg.get(k) for k in ("language", "default_actor", "mode", "knowledge", "kb_root")}
        summary.update(configured=bool(cfg), ask_before_setup=cfg.get("ask_before_setup", []) if cfg else list(CORE_CHOICES),
                       entry_scope=cfg.get("entry_scope"), attached_entries=list(attached_entries(cfg).values()),
                       attached_hooks=attached_hooks(cfg),
                       raw=cfg.get("raw", "off"), exclusions=len(cfg.get("exclude", [])),
                       raw_sources=cfg.get("raw_sources", []), raw_exclude=cfg.get("raw_exclude", []),
                       raw_auto=cfg.get("raw_auto", {}), knowledge_git=bool(tm.knowledge_in_git()),
                       review_cadence=cfg.get("review_cadence", "session"))
        print(json.dumps(summary, ensure_ascii=False))
        return
    lang = tm.one_line(args.lang or cfg.get("language","简体中文"),"语言")
    if not args.yes and not sys.stdin.isatty():
        tm.die(kb_locale.t("setup_noninteractive", lang), 2)
    if args.role:
        ap.error("--role 只能与 --attach-entry、--print-entry，或 --out、--all-clients、--yes 一起使用。")

    first_setup = not cfg
    # One assistant's setup call must not silently rewrite everyone's defaults.
    changed = [name for name, value, stored in (("actor", args.actor, cfg.get("default_actor")),
                                                ("mode", args.mode, cfg.get("mode")))
               if value and stored and value.strip() != stored]
    # The default assistant naming itself may still switch the collaboration mode.
    if changed == ["mode"] and args.actor:
        changed = []
    if changed and not args.change_defaults:
        tm.die(kb_locale.t("setup_keep_defaults", lang, actor=cfg.get("default_actor"), mode=cfg.get("mode", "solo")), 2)
    actor = tm.one_line(args.actor or cfg.get("default_actor","助手"),"署名")
    knowledge = args.knowledge or cfg.get("knowledge")
    raw = args.raw if first_setup else args.raw or cfg.get("raw", "off")
    first_title = args.first_title
    first_domain = args.first_domain if args.first_domain is not None else "misc"
    first_slug = args.first_slug if args.first_slug is not None else "first-task"
    first_next = args.first_next if args.first_next is not None else "梳理第一步"
    entry_scope = args.entry_scope
    detach_origin, remote_url = args.detach_origin, args.remote
    baseline = args.baseline_existing

    if not args.yes:
        lang = input(kb_locale.t("setup_language", lang, default=lang)).strip() or lang
        actor = input(kb_locale.t("setup_actor", lang, default=actor)).strip() or actor
        if knowledge is None:
            knowledge = ask_knowledge(lang)
        if raw is None:
            raw = ask_raw(lang, default="on" if knowledge == "extended" else "off")
        if first_setup and entry_scope is None:
            entry_scope = ask_entry_scope(lang)
        if (not baseline and cfg.get("knowledge", "off") == "off"
                and knowledge in ("cards", "extended") and real_tasks_exist()):
            baseline = ask_baseline(lang)
        if tm.in_git_repo() and not detach_origin and not remote_url:
            cur_r = tm.run_git("remote", "get-url", "--push", "--all", "origin")
            if cur_r.returncode == 0:
                shown = ", ".join(mask_url(u.strip()) for u in cur_r.stdout.splitlines() if u.strip())
                ch = input(kb_locale.t("setup_remote", lang, remote=shown)).strip()
                if ch.lower() == "local":
                    detach_origin = True
                elif ch:
                    remote_url = ch
        if not first_title:
            first_title = input(kb_locale.t("setup_first", lang)).strip()
            if first_title:
                first_domain = input(kb_locale.t("setup_domain", lang, default=first_domain)).strip() or first_domain
                first_next = input(kb_locale.t("setup_next", lang, default=first_next)).strip() or first_next

    knowledge = knowledge or "off"
    raw = raw or ("on" if knowledge == "extended" else "off")
    cfg.update(language=tm.one_line(lang,"语言"), default_actor=tm.one_line(actor,"署名"),
               mode=args.mode or cfg.get("mode","solo"), knowledge=knowledge, raw=raw,
               kb_root=args.kb_root or cfg.get("kb_root","knowledge"))
    # Keep asking about core choices until each one was given explicitly.
    open_choices = list(CORE_CHOICES) if first_setup else cfg.get("ask_before_setup", [])
    given = {"knowledge": args.knowledge or not args.yes, "raw": args.raw or not args.yes, "entry_scope": entry_scope}
    cfg["ask_before_setup"] = [choice for choice in open_choices if not given[choice]]
    if entry_scope:
        cfg["entry_scope"] = entry_scope
    cfg["review_cadence"] = args.review_cadence or cfg.get("review_cadence", "session")
    for key, values in (("raw_sources", args.raw_source), ("raw_exclude", args.raw_exclude)):
        if values is not None:
            cfg[key] = list(dict.fromkeys(values))
    update_raw_auto(cfg, args)
    if args.exclude is not None:
        cfg["exclude"] = [tm.one_line(x,"禁记词") for x in args.exclude]
    if tm.scan_secrets(json.dumps(cfg,ensure_ascii=False)):
        tm.die("设置不能含凭据。",2)
    kb_root = None
    if cfg["knowledge"] != "off":
        try:
            configured = ROOT / cfg["kb_root"]
            if any(path.is_symlink() for path in (configured, *configured.parents)):
                raise ValueError("知识库路径不能使用符号链接。")
            kb_root = kb_sync.knowledge_root(ROOT, cfg["kb_root"])
            if kb_root == ROOT:
                raise ValueError("知识库须使用独立目录。")
        except ValueError as exc:
            tm.die(str(exc), 2)
    try:
        cursor = kb_sync.safe_path(ROOT, "raw/cursors.json") if raw == "on" else None
    except ValueError as exc:
        tm.die(str(exc), 2)
    if args.knowledge_git:
        refuse_knowledge_git(args.knowledge_git, kb_root)
    tm.verify_entry_mirrors()
    configure_remote(detach_origin, remote_url)
    tm.protect_origin()
    with tm.repo_lock():
        tm.verify_entry_mirrors()
        agents_changed = False
        if kb_root is not None:
            try:
                locale = kb_locale.layout_locale(kb_root, lang)
                graph = kb_sync.safe_path(kb_root, ".obsidian/graph.json") if args.obsidian else None
                with kb_sync.writer_lock(kb_root, tm.repo_lock):
                    initialize_knowledge(kb_root, locale)
                    if graph is not None:
                        configure_obsidian(graph)
                    if baseline:
                        import context
                        history = kb_sync.safe_path(kb_root, ".agent-work/history.json")
                        context.process(argparse.Namespace(cmd="collect", active_only=False, since=None,
                                                           baseline=True, feed_events=(), feed=None), history)
                if not (ROOT / "AGENTS.md").exists():
                    write_missing(ROOT / "AGENTS.md", "# AGENTS.md\n")
                    agents_changed = True
            except (ValueError, KeyError, TypeError, OSError) as exc:
                tm.die("知识库初始化失败，请核对路径和数据格式：" + type(exc).__name__, 2)
        ignore_changed = update_gitignore(kb_root, args.knowledge_git)
        if cursor is not None:
            try:
                cursor.parent.mkdir(exist_ok=True)
                write_missing(cursor, '{"format": 1, "sources": {}}\n')
            except OSError as exc:
                tm.die("原文层初始化失败，请核对 raw/ 和游标文件：" + type(exc).__name__, 2)
        tm.atomic_write(tm.LOCAL_CFG, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
        agents_changed = update_agents_language(lang) or agents_changed
        if kb_root is not None:
            agents_changed = append_knowledge_entry(kb_root, locale, lang) or agents_changed
        mirrors, idx_paths = tm.sync_entry_mirrors(args.gemini_entry), tm.rebuild_indexes()
        if tm.in_git_repo():
            to_commit = [*idx_paths, *mirrors, *([ROOT / "AGENTS.md"] if agents_changed else [])]
            if ignore_changed:
                to_commit.append(ROOT / ".gitignore")
            tm.git_commit_paths(f"setup: configure language ({lang}), indexes, and mirrors", to_commit)
        if args.knowledge_git == "on":
            report_knowledge_git()

    print(f"✓ 已初始化（language={lang}, default_actor={actor}），同步入口镜像并重建索引。")
    if agents_changed:
        print("已更新工作区入口。")
    if first_setup and args.yes and (args.knowledge is None or args.raw is None):
        if args.knowledge is None:
            print(kb_locale.t("setup_knowledge_default", lang))
        print(kb_locale.t("setup_confirm_core", lang, knowledge=knowledge, raw=raw))
    if first_setup:
        print(kb_locale.t("setup_scope_" + (entry_scope or "confirm"), lang))
    if cfg["mode"]=="shared":
        print("共享对话建卡通常省略 --owner，除非使用者指定固定负责人。")
    print("配置完成后，请核对同一条消息中的跟进、决定与灵感。先 find 查重，需要等待回复可 new --status waiting，留待以后用 new --idea 或 --todo。只读或禁记时不写。")
    if first_title:
        tm.cmd_new(argparse.Namespace(
            id=args.first_id, domain=None if args.first_id else first_domain, slug=None if args.first_id else first_slug,
            title=first_title, owner=None if cfg["mode"]=="shared" else actor, next=first_next, kb="none", tags="", summary=None, source=None, light=args.first_light, _no_push=True,
        ))
        removed, preserved = clean_demo()
        if removed:
            print(f"✓ 已清理 {len(removed)} 个内置示例（保留 templates/）")
        if preserved:
            print(f"✓ 已保留：{', '.join(preserved)}")
    elif args.clean_demo:
        removed, _ = clean_demo()
        if removed:
            print(f"✓ 已清理 {len(removed)} 个内置示例（保留 templates/）")
    if not identity_ready:
        print(kb_locale.t("setup_no_identity", lang))
    print(f"✓ 自检通过：Python {sys.version.split()[0]} / UTF-8 / 文件锁与原子写入正常")


if __name__ == "__main__":
    main()
