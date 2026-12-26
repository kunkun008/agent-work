#!/usr/bin/env python3
"""tm.py — 极简任务记忆工具（纯 Python 标准库，Linux / macOS / Windows 通用）。

9 条日常命令 + 只读 start / check / stale / trace：
  start / new / brief / find / write / doc / out / note / close / sync / check / stale / trace
运行 `python3 tools/tm.py -h` 或 `python3 tools/tm.py <子命令> -h` 查看用法。
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import errno
import io
import json
import os
import hashlib
import platform
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable
from pathlib import Path

sys.dont_write_bytecode = True
if __package__:
    from . import card_merge, kb_safety, raw_ref
    from .stop_words import effect as decision_effect
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import card_merge
    import kb_safety
    import raw_ref
    from stop_words import effect as decision_effect

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

TZ = dt.timezone(dt.timedelta(hours=8))
ROOT = Path(os.environ.get("TM_ROOT", Path(__file__).resolve().parent.parent)).resolve()
TASKS_DIR = ROOT / "tasks"
ARCHIVE_DIR = TASKS_DIR / "archive"
ARCHIVE_INDEX = TASKS_DIR / "ARCHIVE.md"
CURRENT_FILE = TASKS_DIR / "CURRENT.md"
ROLES_DIR = ROOT / "agents"
INDEX_FILE = ROOT / "INDEX.md"
LOCK_FILE = ROOT / ".tm.lock"
PUSH_LOCK = ROOT / ".tm-push.lock"
PUSH_WAIT = float(os.environ.get("TM_LOCK_TIMEOUT") or 60)
LOCAL_CFG = ROOT / ".tm-local.json"
# Written into .gitignore by setup.py --knowledge-git, around the rules that let the knowledge folder in.
KB_GIT = ("# ContextSeed 知识库随仓库同步 / knowledge travels with this repository: begin", "# ContextSeed: end")

RESERVED_DOMAINS = {"archive", "inbox"}
ACTIVE_STATUSES = ("waiting", "active", "handoff")
OPEN_STATUSES = (*ACTIVE_STATUSES, "parked")
STATUS_LABELS = {"parked": "搁置", "waiting": "等用户或外部反馈", "active": "进行中", "handoff": "待接手", "done": "已结案", "cancelled": "已取消"}
STATUS_ALIASES = {
    "parked": "parked", "搁置": "parked", "暂停": "parked",
    "active": "active", "进行中": "active", "waiting": "waiting", "wait": "waiting", "等用户": "waiting", "等待反馈": "waiting", "等用户或外部反馈": "waiting",
    "handoff": "handoff", "待接手": "handoff", "done": "done", "closed": "done", "结案": "done", "已结案": "done",
    "cancelled": "cancelled", "canceled": "cancelled", "已取消": "cancelled",
}
SETTLE_ALIASES = {"none": "none", "无": "none", "pending": "pending", "待": "pending", "done": "done", "已": "done"}
ALL_SECTIONS = ("摘要", "用户决定", "注意事项", "日志")
SECTION_ORDER = ("摘要", "成品", "用户决定", "注意事项", "日志")
SECTION_ALIASES = {
    "summary": "摘要", "state": "摘要", "摘要": "摘要",
    "decisions": "用户决定", "decision": "用户决定", "decide": "用户决定", "用户决定": "用户决定", "决定": "用户决定",
    "notes": "注意事项", "cautions": "注意事项", "pitfalls": "注意事项", "pitfall": "注意事项", "pit": "注意事项", "注意事项": "注意事项", "坑": "注意事项",
    "log": "日志", "logs": "日志", "progress": "日志", "日志": "日志",
}
# One matter keeps at most one document per kind. How it is written is up to the author.
DOC_KINDS = {"research": "调研", "plan": "方案", "fix": "排障", "notes": "记录"}
DOC_ALIASES = {**{k: k for k in DOC_KINDS}, **{v: k for k, v in DOC_KINDS.items()}, "其他": "notes", "other": "notes"}
DOC_CHOICES = "调研 / 方案 / 排障 / 记录（含其他）"
DOC_LIMIT = 512 * 1024
PENDING_FILE = ROOT / ".tm-pending.json"
# Finished files. Only clean text goes into Git, everything else leaves its location on the card.
SYNCED = "随库同步"
DEVICE = os.environ.get("TM_DEVICE") or platform.node().split(".")[0] or "本机"


class Check:
    """A secret rule that needs more than one pattern. Used like a compiled pattern."""

    def __init__(self, test):
        self.search = test


def secret_link(text: str) -> str | None:
    """A subscription or webhook address is a credential when it carries a long random part."""
    for url in re.findall(r"(?i)https?://[^\s<>\"'`，。；、）】」|｜]+", text):
        path = re.search(r"(?i)/(?:subs?|subscribe|subscription|link|clash|hook|webhooks?|services)/([A-Za-z0-9_/-]{8,})", url)
        query = re.search(r"(?i)[?&](?:token|access_token|api_?key|secret|password|passwd|pwd|key)=([^&#]{8,})", url)
        for part in (path, query):
            if part and any(re.search(r"\d", run) and re.search(r"[A-Za-z]", run)
                            for run in re.findall(r"[A-Za-z0-9]{8,}", part[1])):
                return url
    return None


def bank_card(text: str) -> str | None:
    for m in re.finditer(r"(?<![A-Za-z0-9_./=])(?<![A-Za-z0-9]-)(?:\d{4}([ -]?)\d{4}\1\d{4}\1\d{4}(?:\1\d{1,3})?|3[47]\d{2}([ -]?)\d{6}\2\d{5})(?![A-Za-z0-9_]|[.-]\d)", text):
        digits = re.sub(r"\D", "", m[0])
        if re.fullmatch(r"62\d{14,17}|(?:4\d|5[1-5]|35)\d{14}|6011\d{12}|9558\d{15}|3[47]\d{13}", digits):
            doubled = (int(c) * (1 + i % 2) for i, c in enumerate(reversed(digits)))
            if sum(n - 9 if n > 9 else n for n in doubled) % 10 == 0:
                return m[0]
    return None


NUMBER_LABEL = re.compile(r"(?i)(?:logical|sector|block|offset|inode|lba|bytes?|size|seq|扇区|坏块|偏移|大小|容量|字节)\s*[:=：]?\s*$")


def mobile_number(text: str) -> str | None:
    for m in re.finditer(r"(?<![A-Za-z0-9_./=])(?<![A-Za-z0-9]-)(?:\+?86[ -]?)?(1(?:3\d|4[5-9]|5[0-35-9]|6[2567]|7[0-8]|8\d|9[0-35-9])([ -]?)\d{4}\2\d{4})"
                         r"(?![A-Za-z0-9_]|[.:/-]\d|\s*(?:字节|毫秒|bytes?\b|[KMGT]?i?B\b|ms\b))", text):
        # Memory sizes, round figures and disk positions are not phone numbers.
        number = int(re.sub(r"\D", "", m[1]))
        if number % 2**20 and number % 10**6 and not NUMBER_LABEL.search(text[max(0, m.start() - 16):m.start()]):
            return m[0]
    return None


# \b treats Chinese characters as letters, so a key right after one would slip through.
EDGE = r"(?<![A-Za-z0-9])"
# A password-like value: letters and digits together, and not the name of a tool or algorithm.
MIXED_VALUE = r"(?!1password|https?://|sha\d|md5|bcrypt|argon2|pbkdf2|base64|ed25519|x25519|rsa\d|aes\d?|oauth)(?=[^\s，。；]*\d)(?=[^\s，。；]*[A-Za-z])[A-Za-z0-9_!@#$%^&*.~+=/\\-]{6,}"
# A quote mark in a configuration file, also when that file is itself quoted inside a string.
QUOTE = r"""\\?["']"""
NODE_ID = re.compile(r"(?i)(?<![a-z0-9_])(?:uuid|id)(?:" + QUOTE + r")?\s*[:=]\s*(?:" + QUOTE + r")?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
NODE_WORDS = re.compile(r"(?i)xtls-rprx|reality-?(?:opts|settings)|alter-?id|(?:type|protocol)(?:" + QUOTE + r")?\s*[:=]\s*(?:" + QUOTE + r")?(?:vless|vmess|tuic)\b")


def node_login(text: str) -> str | None:
    """A proxy node's user ID is its password. Elsewhere the same kind of ID only names a message or a chat."""
    for m in NODE_ID.finditer(text):
        if NODE_WORDS.search(text, max(0, m.start() - 400), m.end() + 400):
            return m[0]
    return None


SECRET_RULES = (
    ("私钥块", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("GitHub Token", re.compile(EDGE + r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("API Key (sk-)", re.compile(EDGE + r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}")),
    ("Slack Token", re.compile(EDGE + r"xox[abprs]-[A-Za-z0-9-]{10,}")),
    ("云服务密钥", re.compile(EDGE + r"(?:(?:AKIA|ASIA)[0-9A-Z]{16}|LTAI[0-9A-Za-z]{12,}|AKID[0-9A-Za-z]{13,}|AIza[0-9A-Za-z_-]{30,}|GOCSPX-[0-9A-Za-z_-]{20,})")),
    ("登录令牌", re.compile(EDGE + r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("机器人令牌", re.compile(EDGE + r"\d{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")),
    ("节点链接", re.compile(EDGE + r"(?i:(?:vless|trojan|tuic|hysteria2?|hy2|anytls|ss)://(?!x{4}|your|example)[^\s@/<>{}$*]{8,}@|(?:vmess|ssr?)://[A-Za-z0-9+/_-]{16,})")),
    ("节点登录参数", Check(node_login)),
    ("带密钥的链接", Check(secret_link)),
    ("网址带密码", re.compile(EDGE + r"(?i:[a-z][a-z0-9+.-]*://[^\s/@:<>{}$*]*:(?!(?:pass(?:word|wd)?|pwd|密码|口令|x+|your[^@]*|example[^@]*)@)[^\s/@<>{}$*]{4,}@)")),
    ("Bearer 凭据", re.compile(EDGE + r"(?i:Bearer)\s+[A-Za-z0-9._~+/=-]{16,}")),
    ("密码或密钥赋值", re.compile(EDGE + r"(?i:(?:(?!nopasswd)[a-z0-9_-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|private[_-]?key|cookie)|(?:密码|口令|私钥|密钥|令牌))\s*[:=：]\s*['\"“‘`]?(?!none\b|null\b|无\b|<)[^\s'\"”’`#,，。;；]{6,})")),
    # In JSON the name is in quotes too. A value without digits there is mostly a label, such as {"password": "string"}.
    ("配置里的密码或密钥", re.compile(EDGE + r"(?i:[a-z0-9_-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|private[_-]?key|token|cookie))"
                          + QUOTE + r"\s*[:=]\s*" + QUOTE + MIXED_VALUE)),
    ("中文口语密码/密钥", re.compile(
        r"(?i)(?:(?:\b(?:password|passwd|pwd)|(?:密码|口令|私钥|密钥|令牌))\s*(?:是|为|改为|改成|设为|设成)了?\s*[:=：]?\s*['\"“‘`]?"
        r"(?!空|无|默认|随机|明文|密文|敏感|隐私|必填|可选|什么|啥|多少|谁|哪|已|未|不|非|由|在|放|存|见|通过|自动|动态|一次|临时|统一|单独|独立|强|弱|复杂|简单|相同|不同|一致|新|旧|原|初始|出厂|正确|错误|未知|待定|保密|隐藏|脱敏|省略|占位|none\b|null\b|empty\b|default\b|unknown\b|hidden\b|masked\b|redacted\b|placeholder\b|example\b|1password\b|bitwarden\b|keepass\b|vaultwarden\b|lastpass\b|https?://|<)"
        r"(?:[A-Za-z0-9_!@#$%^&*.~+=/\\-]{4,}|(?<=['\"“‘`])[^\s'\"”’`#,，。;；]{4,})"
        r"|(?:(?<![无免])(?:密码|口令|私钥|密钥|令牌))[ \t]+['\"“‘`]?"
        r"(?!none\b|null\b|empty\b|default\b|unknown\b|hidden\b|masked\b|redacted\b|placeholder\b|example\b|todo\b|tbd\b|true\b|false\b|reset\b|error\b|failed\b|denied\b|policy\b|manager\b|vault\b|1password\b|bitwarden\b|keepass\b|vaultwarden\b|lastpass\b|keychain\b|ssh\b|https?://|--|\*\*|---|<)"
        r"[A-Za-z0-9_!@#$%^&*.~+=/\\-]{4,})"
    )),
    # Looser wording counts only when the value mixes letters and digits.
    ("口语密码", re.compile(
        r"(?i)(?:密码|口令|密钥|令牌)[^\n，。；,;:：]{0,6}?(?:就是|还是|都是|也是|仍是|用的是?|用|叫|填|写成?|设置[成为]|换[成为]|变成)了?\s*[:：]?\s*['\"“‘`]?" + MIXED_VALUE
        + "|" + EDGE + MIXED_VALUE + r"\s*['\"”’`]?\s*(?:就?是|作为|当作?)[^\n，。；,;:：]{0,6}(?:密码|口令)(?![管策库学规验])"
        + "|" + EDGE + r"(?:(?:password|passwd|passcode|passphrase|pwd|(?:api|access|secret)[ _-]?key|token)(?:[ \t]+(?:for|of|on|to)[ \t][^\n.,;:]{1,40}?)?[ \t]+(?:is|was)(?:[ \t]+(?:now|still))?"
        r"|(?:chang|set|reset|updat|switch)[a-z]*[ \t][^\n.,;:]{0,30}?(?:password|passcode|passphrase)(?:[ \t][^\n.,;:]{1,40}?)?[ \t]+to)[ \t]*:?[ \t]*['\"“‘`]?"
        r"(?!\d+\+?[ -]?(?:char|digit|letter|bit|byte|hex|word|day|hour|min|month|step)|v?\d+\.\d|\d+-[a-z]+-\d+(?![a-z0-9]))" + MIXED_VALUE)),
    ("Token 赋值", re.compile(EDGE + r"(?i:[a-z0-9_-]*token\s*[:=：]\s*['\"]?(?!none\b|null\b|<)[A-Za-z0-9._~+/=-]{10,})")),
    ("疑似证件号", re.compile(r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)")),
    ("银行卡号", Check(bank_card)),
    ("手机号", Check(mobile_number)),
)
LEGACY_PATH_RE = re.compile(r"(?:/workspace/|<AI根目录>)")
CARD_ID_PATTERN = r"[a-z0-9]+-\d{8}-[a-z0-9][a-z0-9-]*"
CARD_ID_RE = re.compile(rf"^{CARD_ID_PATTERN}$")
CARD_REF_RE = re.compile(rf"\b{CARD_ID_PATTERN}", re.ASCII)
DOMAIN_RE = re.compile(r"^[a-z0-9]+$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SECRET_IN_URL = re.compile(r"(://)[^/@\s]+@")
VAGUE_NEXT = {"", "tbd", "todo", "none", "pending", "continue", "待定", "待填", "无", "继续"}
ROOT_LIST_CAP = 10
TRACE_CONTEXT_MAX = 20


def now_str() -> str:
    return dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")


def now_stamp() -> str:
    return dt.datetime.now(TZ).strftime("%Y%m%d-%H%M%S")


def die(msg: str, code: int = 1) -> None:
    print(f"错误：{msg}", file=sys.stderr)
    sys.exit(code)


def close_broken_stdout():
    # Prevent the interpreter's final flush from reporting the same broken pipe.
    with open(os.devnull, "w") as sink:
        os.dup2(sink.fileno(), sys.stdout.fileno())
    sys.exit(0)


def settings():
    if not LOCAL_CFG.exists():
        return {}
    try:
        cfg = json.loads(LOCAL_CFG.read_text(encoding="utf8"))
        if (isinstance(cfg, dict) and isinstance(cfg.get("exclude", []), list)
                and all(isinstance(t,str) and t.strip() for t in cfg.get("exclude",[]))
                and cfg.get("mode","roles") in ("solo","shared","roles")
                and cfg.get("knowledge","off") in ("off","cards","extended")):
            return cfg
    except (ValueError, OSError):
        pass
    die("本机设置不可读，先修复配置，勿绕过记录范围。", 2)


def knowledge_folder() -> tuple[Path | None, str]:
    """The knowledge folder, or the sentence that explains why this device has none."""
    import kb_sync
    cfg = settings()
    root = kb_sync.knowledge_root(ROOT, cfg.get("kb_root", "knowledge"))
    if root.is_dir():
        return root, ""
    if LOCAL_CFG.exists() and cfg.get("knowledge", "off") == "off":
        return None, "本库没开知识库，只有任务卡。"
    return None, "本机没有知识库（knowledge/ 不在这台设备上）。本人的偏好、经历和设备资料这里查不到，不等于没有记录。先把知识库同步过来。"


def knowledge_in_git() -> Path | None:
    """The knowledge folder, if the user chose to keep it in this repository. It may be missing on this device."""
    import kb_sync
    rules = ROOT / ".gitignore"
    if not in_git_repo() or not rules.is_file() or KB_GIT[0] not in rules.read_text(encoding="utf-8").splitlines():
        return None
    root = kb_sync.knowledge_root(ROOT, settings().get("kb_root", "knowledge"))
    if not root.is_relative_to(ROOT):
        return None
    return root if run_git("check-ignore", "-q", "--no-index", "--", rel_str(root) + "/AGENTS.md").returncode == 1 else None


def rebuild_catalog() -> list[Path]:
    """Refresh the contents page of a knowledge folder that travels with the repository."""
    import kb_lint, kb_sync
    root = knowledge_in_git()
    if not root or not (page := kb_sync.catalog_page(root)):
        return []
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            kb_lint.audit(root, write=True)
    except (OSError, ValueError):
        return []
    return [] if keep_local(page) else [page]


def setup_hint() -> str:
    if LOCAL_CFG.exists():
        return ""
    return "这台设备还没初始化，写卡要自己带 --as 署名。先按 SETUP.md 运行一次 tools/setup.py。"


def one_line(value, label):
    if not value or not value.strip() or len(value.splitlines()) != 1 or any(c in value for c in "\r\n⟦⟧"):
        die(label + "须为单行非空文字，不能含控制标记。", 2)
    return value.strip()


def default_actor(given: str | None) -> str:
    actor = given or os.environ.get("TM_ACTOR")
    if not actor and settings().get("mode") == "roles":
        # A default name would record one assistant's work as another's.
        die("这个库由几个助手分工，要写明是谁写的。在命令里加 --as 你的署名；没有固定岗位就写工具名，例如 --as Codex。", 2)
    actor = actor or settings().get("default_actor")
    if actor:
        return one_line(actor, "署名")
    die("请用 --as <名字> 署名，或先运行 python3 tools/setup.py 设置默认署名。")
    return ""


def normalize_status(raw: str) -> str:
    val = STATUS_ALIASES.get(raw.strip().lower(), STATUS_ALIASES.get(raw.strip()))
    if not val:
        die(f"无效状态「{raw}」，可选：waiting / active / handoff / parked / done / cancelled（或中文）")
    return val


def normalize_settle(raw: str) -> str:
    val = SETTLE_ALIASES.get(raw.strip().lower(), SETTLE_ALIASES.get(raw.strip()))
    if not val:
        die(f"无效沉淀标记「{raw}」，可选：none / pending / done（或 无 / 待 / 已）")
    return val


def domain_of(tid: str) -> str:
    if not CARD_ID_RE.match(tid):
        die(f"卡号格式不合法「{tid}」，应为 <领域>-<YYYYMMDD>-<英文短名>")
    dom = tid.split("-", 1)[0]
    if dom in RESERVED_DOMAINS:
        die(f"领域名「{dom}」为系统保留名，请换一个领域代号。")
    return dom


def scan_secrets(text: str) -> list[str]:
    return [label for label, pat in SECRET_RULES if pat.search(text)]


def excluded(text: str) -> bool:
    return any(x and x.casefold() in text.casefold() for x in settings().get("exclude", []))


def refuse_secrets(text: str, where: str = "内容") -> None:
    if excluded(text):
        die("命中本机禁记范围，未写入。", 2)
    hits = scan_secrets(text)
    if hits:
        die(f"{where}命中疑似敏感信息（{'、'.join(hits)}），已拒绝写入。请去掉具体内容，只写存放位置或用途后重试。", 2)


def refuse_card(text: str, old: str, where: str) -> None:
    """Check only what this change adds, so an old card stays writable after the rules get stricter."""
    known = set(old.splitlines())
    refuse_secrets("\n".join(line for line in text.splitlines() if line not in known), where)


PRIVATE_MENTION = re.compile(r"`</?\s*private\s*>`", re.I)
PRIVATE_LOOKALIKE = re.compile(r"(?:<|&lt;|＜)(/?)\s*private\s*(?:>|&gt;|＞)", re.I)


def public_text(text: str, where: str = "内容") -> str:
    """Drop <private> passages before anything is stored. `<private>` in backticks only mentions the tag."""
    mentions = []

    def hold(m):
        mentions.append(m[0])
        return f"\0{len(mentions) - 1}\0"

    marked = PRIVATE_LOOKALIKE.sub(r"<\1private>", PRIVATE_MENTION.sub(hold, text.replace("\0", "")))
    if "private>" not in marked.lower():
        return text
    try:
        kept, all_private = kb_safety.strip_private(marked)
    except kb_safety.PrivateTagError:
        die(f"{where}里的 <private> 标签没有成对，未写入。", 2)
    if all_private:
        die(f"{where}全部在 <private> 里，按约定不记录，未写入。", 2)
    if kept != marked:
        print(f"已略去{where}里 <private> 标出的部分。")
    return re.sub(r"\0(\d+)\0", lambda m: mentions[int(m[1])], re.sub(r"[ \t]{2,}", " ", kept)).strip()


def held_back(text: str) -> str:
    """Why a file must stay out of Git. Empty when it may be committed."""
    if hits := scan_secrets(text):
        return "含疑似敏感信息（" + "、".join(hits) + "）"
    if excluded(text):
        return "含本机禁记内容"
    prose = re.sub(r"(?ms)^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[`~]*[ \t]*$|`[^`\n]+`", "", text)
    return "含 <private> 内容" if PRIVATE_LOOKALIKE.search(prose) else ""


def has_mojibake(text: str) -> bool:
    return "\ufffd" in text or re.search(r"\?{4,}", text) is not None


def refuse_mojibake(text: str, where: str = "输入") -> None:
    if has_mojibake(text):
        die(f"{where}疑似包含编码损坏字符（如 ????，常见于 PowerShell 5.1 管道）。请改用 --file <UTF-8文件> 或直接传参。", 2)


class Busy(Exception):
    """A lock stayed taken for longer than the caller was willing to queue."""


def grab(f, block: bool) -> bool:
    """Lock an open file. False when somebody else holds it."""
    try:
        if fcntl:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | (0 if block else fcntl.LOCK_NB))
        else:
            os.lseek(f.fileno(), 0, os.SEEK_SET)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as exc:
        if exc.errno in {errno.EACCES, errno.EAGAIN, getattr(errno, "EDEADLK", 36), 13, 33, 36}:
            return False
        die(f"无法获取仓库锁（errno={exc.errno}）：{exc}", 4)
    return True


@contextlib.contextmanager
def file_lock(path: Path, wait: float | None):
    """Hold a lock file. `wait` is how many seconds to queue for it, None means as long as it takes."""
    ROOT.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with open(path, "a+", encoding="utf-8") as f:
        while not grab(f, block=wait is None):
            if wait is not None and time.monotonic() - started >= wait:
                raise Busy
            time.sleep(0.05)
        try:
            yield
        finally:
            if fcntl:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            else:
                with contextlib.suppress(OSError):
                    os.lseek(f.fileno(), 0, os.SEEK_SET)
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


@contextlib.contextmanager
def repo_lock(lock_file=LOCK_FILE):
    """One writer at a time. Windows stops queueing after a while, other systems wait for their turn."""
    wait = None if fcntl else max(0.1, float(os.environ.get("TM_LOCK_TIMEOUT", "15")))
    try:
        with file_lock(lock_file, wait):
            yield
    except Busy:
        die(f"等待仓库锁超时（>{wait:.1f}s），请确认无其他进程卡住后重试。", 4)


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized and not normalized.endswith("\n"):
        normalized += "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".md")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(normalized)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def run_git(*args: str, net: bool = False) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")  # Looking at the state must not get in a writer's way.
    return subprocess.run(
        ["git", "-C", str(ROOT), "-c", "core.quotepath=false", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180 if net else 30, env=env,
    )


def in_git_repo() -> bool:
    return os.environ.get("TM_NO_GIT") != "1" and (ROOT / ".git").exists() and run_git("rev-parse", "--is-inside-work-tree").stdout.strip() == "true"


def clean_git_err(r: subprocess.CompletedProcess) -> str:
    return SECRET_IN_URL.sub(r"\1***@", (r.stderr or r.stdout or "").strip())[:400]


def rel_str(p: Path) -> str:
    return p.resolve().relative_to(ROOT).as_posix()


def shown_path(p: Path) -> str:
    """For people to open: short inside the library, absolute for a knowledge folder kept elsewhere."""
    p = p.resolve()
    return (p.relative_to(ROOT) if p.is_relative_to(ROOT) else p).as_posix()


def load_pending_rels() -> list[str]:
    if not PENDING_FILE.exists():
        return []
    try:
        data = json.loads(PENDING_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, str) and x and not x.startswith("/") and ".." not in Path(x).parts]
    except Exception:
        pass
    return []


def save_pending_rels(rels: list[str]) -> None:
    if not rels:
        try:
            PENDING_FILE.unlink()
        except OSError:
            pass
        return
    try:
        atomic_write(PENDING_FILE, json.dumps(sorted(set(rels)), ensure_ascii=False, indent=2) + "\n")
    except OSError:
        pass


_unsent = ""  # The last commit of this run that still has to be pushed.


def push_committed() -> None:
    """Push what this command committed. Runs once the writers' lock is free, so a slow network keeps nobody waiting."""
    global _unsent
    commit, _unsent = _unsent, ""
    branch = run_git("symbolic-ref", "-q", "--short", "HEAD").stdout.strip() if commit else ""
    if not branch or run_git("remote", "get-url", "origin").returncode != 0:
        return
    with contextlib.suppress(OSError):
        sys.stdout.flush()  # The card is saved. Say so now, in case the push is cut short.
    later = "可稍后运行 python3 tools/tm.py sync"

    def push():
        return run_git("push", "origin", f"HEAD:refs/heads/{branch}", net=True)

    try:
        with file_lock(PUSH_LOCK, PUSH_WAIT):
            # Whoever pushed while this one was queueing has usually taken the commit along.
            if run_git("merge-base", "--is-ancestor", commit, f"refs/remotes/origin/{branch}").returncode == 0:
                return
            p_r = push()
            if p_r.returncode != 0 and re.search(r"fetch first|non-fast-forward", p_r.stderr or ""):
                # 另一台设备先推了：接上它的内容再推，不用等人来同步。
                with file_lock(LOCK_FILE, PUSH_WAIT):
                    if err := catch_up("origin", branch):
                        print(f"已记在本机，还没同步完：{err}。")
                        return
                    git_commit_paths("sync rebuild after merge", [*rebuild_indexes(), *sync_entry_mirrors(), *rebuild_catalog()])
                p_r = push()
    except Busy:
        print(f"已记在本机，还没同步（别处正在写卡或推送；{later}）。")
        return
    except subprocess.TimeoutExpired:
        print(f"已记在本机，还没同步（推送超时；{later}）。")
        return
    if p_r.returncode != 0:
        print(f"已记在本机，还没同步（{clean_git_err(p_r) or '推送失败'}；{later}）。")


def git_commit_paths(msg: str, paths: list[Path], auto_push: bool = False) -> None:
    """Commit these files. With auto_push the command pushes them when it is done, see push_committed()."""
    global _unsent
    if os.environ.get("TM_NO_GIT") == "1" or not in_git_repo():
        return
    pending = load_pending_rels()
    rels = sorted(set(pending) | {rel_str(p) for p in paths})
    tracked = set(run_git("ls-files", "-z", "--", *rels).stdout.split("\0")) if rels else set()
    rels = [r for r in rels if (ROOT / r).exists() or r in tracked or any(t.startswith(r + "/") for t in tracked)]
    if not rels:
        save_pending_rels([])
        return

    def fail_commit(stage: str, r: subprocess.CompletedProcess) -> None:
        save_pending_rels(rels)
        file_list = "\n  ".join(rels)
        die(
            f"文件已落盘，但 {stage} 失败：{clean_git_err(r)}\n"
            f"以下文件尚未提交（已登记到 .tm-pending.json）：\n  {file_list}\n"
            "补救方法：放开 .git 写权限后，再次运行写卡命令或 `python3 tools/tm.py sync` 会自动补交；"
            "也可手动执行 `git add -A -- <上述文件> && git commit`。",
            3,
        )

    # A registered output may sit in an ignored folder. `add -A` refuses such a path, `add -u` does not.
    for option, some in (("-u", [r for r in rels if r in tracked]), ("-A", [r for r in rels if r not in tracked])):
        if some and (add_r := run_git("add", option, "--", *some)).returncode != 0:
            fail_commit("git add", add_r)
    # 禁用重命名折叠，确保归档移动时旧路径删除与新路径加入同一次提交
    staged = [x for x in run_git("diff", "--cached", "--no-renames", "--name-only", "-z", "--", *rels).stdout.split("\0") if x]
    if not staged:
        save_pending_rels([])
        return
    c = run_git("commit", "-q", "-m", msg, "--", *staged)
    if c.returncode != 0 and "nothing to commit" not in (c.stdout + c.stderr):
        fail_commit("git commit", c)
    if pending:
        print(f"已自动补交上次未提交的文件（共 {len(staged)} 个）。")
    save_pending_rels([])
    if auto_push:
        _unsent = run_git("rev-parse", "HEAD").stdout.strip()


def sanitize_section_body(content: str) -> str:
    """代码块外的裸 `## ` 降级为 `### `；拒绝未闭合代码围栏以防吞掉下方分节。"""
    out, in_fence, fchar, flen = [], False, "", 0
    for line in content.replace("\r\n", "\n").splitlines():
        s = line.lstrip()
        m_open = re.match(r"^(`{3,}|~{3,})", s)
        if not in_fence and m_open:
            in_fence, fchar, flen = True, m_open.group(1)[0], len(m_open.group(1))
            out.append(line)
        elif in_fence and re.match(rf"^{re.escape(fchar)}{{{flen},}}\s*$", s):
            in_fence, fchar, flen = False, "", 0
            out.append(line)
        elif not in_fence and line.startswith("## "):
            out.append("#" + line)
        else:
            out.append(line)
    if in_fence:
        die("写入内容包含未闭合的代码围栏（``` 或 ~~~），已拒绝写入以防破坏卡片结构。", 2)
    return "\n".join(out).strip()


def parse_card(text: str, name: str = "卡片") -> tuple[dict[str, str], str, dict[str, str]]:
    m = re.match(r"^---\n(.*?)\n---\n(.*)", text.replace("\r\n", "\n"), re.S)
    if not m:
        raise ValueError(f"{name}: 缺少 --- 头部块")
    head = {k.strip(): v.strip() for line in m.group(1).splitlines() if ":" in line for k, v in [line.split(":", 1)]}
    title_line, sections, cur_sec, buf = "", {}, None, []
    in_fence, fchar, flen = False, "", 0
    for line in m.group(2).splitlines():
        s = line.lstrip()
        m_open = re.match(r"^(`{3,}|~{3,})", s)
        if not in_fence and m_open:
            in_fence, fchar, flen = True, m_open.group(1)[0], len(m_open.group(1))
            if cur_sec is not None:
                buf.append(line)
            continue
        if in_fence:
            if re.match(rf"^{re.escape(fchar)}{{{flen},}}\s*$", s):
                in_fence, fchar, flen = False, "", 0
            if cur_sec is not None:
                buf.append(line)
            continue
        if cur_sec is None and line.startswith("# ") and not title_line:
            title_line = line
            continue
        if line.startswith("## "):
            if cur_sec is not None:
                sections[cur_sec] = "\n".join(buf).strip()
            raw = line[3:].strip()
            norm = SECTION_ALIASES.get(raw.lower(), SECTION_ALIASES.get(raw, raw))
            if norm in sections:
                raise ValueError(f"{name}: 检测到重复分节「## {norm}」，已拒绝覆盖解析")
            cur_sec, buf = norm, []
        elif cur_sec is not None:
            buf.append(line)
    if in_fence:
        raise ValueError(f"{name}: 检测到未闭合的代码围栏（``` 或 ~~~）")
    if cur_sec is not None:
        sections[cur_sec] = "\n".join(buf).strip()
    return head, title_line, sections


def dump_card(head: dict[str, str], title_line: str, sections: dict[str, str]) -> str:
    if any(len(v.splitlines()) > 1 or "\n" in v or "\r" in v for v in head.values()):
        die("卡头字段必须为单行。", 2)
    keys = ["id", "title", "domain", "owner", "status", "next", "updated", "kb", "settle", "tags"]
    keys += [k for k in head if k not in keys]
    lines = ["---"] + [f"{k}: {head[k]}" for k in keys if k in head and (k != "tags" or head[k])] + [
        "---", title_line or f"# {head.get('title', head.get('id', ''))}", "",
    ]
    for sec in [s for s in SECTION_ORDER if s in sections] + [s for s in sections if s not in SECTION_ORDER]:
        lines.append(f"## {sec}")
        if sections[sec].strip():
            lines.append(sections[sec].strip())
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def active_card_path(tid: str) -> Path:
    return TASKS_DIR / domain_of(tid) / "active" / f"{tid}.md"


def inbox_dir_for(tid: str) -> Path:
    return TASKS_DIR / domain_of(tid) / "inbox" / tid


def inbox_notes(tid: str) -> list[Path]:
    d = inbox_dir_for(tid)
    return sorted(p for p in d.iterdir() if p.is_file() and p.suffix == ".md") if d.is_dir() else []


def steady(read):
    """Closing a card moves its file. When that happens halfway through a read, start over."""
    for left in (3, 2, 1, 0):
        try:
            return read()
        except FileNotFoundError as exc:
            if not left:
                die(f"卡片不可读，拒绝漏项：{exc.filename}", 2)


def card_locations(*, safe_only=False):
    """Index both filenames and declared IDs, including legacy layouts."""
    return steady(lambda: _card_locations(safe_only))


def _card_locations(safe_only):
    found = {}
    for path in open_paths() + archived_paths():
        if path.name == "INDEX.md" or (safe_only and not raw_ref.safe_descendant(ROOT, path)):
            continue
        keys = {path.stem}
        with path.open(encoding="utf-8-sig", errors="replace") as stream:
            if stream.readline().strip() == "---":
                for line in stream:
                    if line.strip() == "---":
                        break
                    if line.startswith("id:"):
                        keys.add(line[3:].strip())
        for key in keys:
            found.setdefault(key, []).append(path)
    return found


def conflicts(locations):
    return {key: f"重复任务 ID {key}：" + "、".join(rel_str(p) for p in paths)
            for key, paths in locations.items() if len(paths) > 1}


def locate_card(tid: str, *, safe_only=False) -> Path | None:
    domain_of(tid)
    locations = card_locations(safe_only=safe_only)
    if problem := conflicts(locations).get(tid):
        die(problem + "。请先核对两份记录。", 2)
    for path in locations.get(tid, []):
        if path.stem != tid:
            die(f"任务编号与文件名不符：{rel_str(path)}", 2)
        return path
    return None


def is_archived_path(p: Path) -> bool:
    return "archive" in p.relative_to(TASKS_DIR).parts[:-1]


def archived_paths():
    return sorted(p for base in [ARCHIVE_DIR, *(d/"archive" for d in domain_dirs())]
                  for p in base.rglob("*.md"))


def active_paths(d):
    return sorted([*d.glob("*.md"), *(d/"active").glob("*.md")])


def open_paths():
    return [p for d in domain_dirs() for p in active_paths(d)]


def card_texts(paths) -> list[tuple[Path, str]]:
    return steady(lambda: [(p, p.read_text(encoding="utf-8", errors="replace")) for p in paths() if p.name != "INDEX.md"])


def load_card(tid: str, include_archive: bool = True, *, safe_only=False) -> tuple[Path, dict[str, str], str, dict[str, str]]:
    if not CARD_ID_RE.match(tid) and (full := sorted(key for key in card_locations(safe_only=safe_only) if key.endswith("-" + tid))):
        die(f"卡号要写完整，是不是 {'、'.join(full[:3])}？")
    p = locate_card(tid, safe_only=safe_only)
    if not p:
        die(f"找不到任务卡：{tid}（预期路径 {active_card_path(tid)}）")
    if not include_archive and is_archived_path(p):
        die(f"这张卡已归档：{rel_str(p)}。补一条记录用 write {tid} log，有新的事要做就开新卡并加 --related {tid}。", 2)
    try:
        head, title_line, sections = parse_card(p.read_text(encoding="utf-8"), rel_str(p))
    except ValueError as e:
        die(str(e), 2)
    if head.get("id") != tid:
        die(f"任务编号与文件名不符：{rel_str(p)}", 2)
    return p, head, title_line, sections


def domain_dirs() -> list[Path]:
    if not TASKS_DIR.is_dir():
        return []
    return sorted(d for d in TASKS_DIR.iterdir() if d.is_dir() and d.name not in RESERVED_DOMAINS and not d.name.startswith("."))


def _read_cards(paths: Iterable[Path]) -> list[tuple[Path, dict[str, str], str, dict[str, str]]]:
    out = []
    for p in paths:
        if p.name == "INDEX.md":
            continue
        try:
            out.append((p, *parse_card(p.read_text(encoding="utf-8"), p.name)))
        except FileNotFoundError:
            raise
        except (ValueError, OSError) as exc:
            die(f"卡片不可读，拒绝漏项：{p.name}：{exc}", 2)
    return out


def all_active_cards() -> list[tuple[Path, dict[str, str], str, dict[str, str]]]:
    return steady(lambda: _read_cards(open_paths()))


def all_archived_cards() -> list[tuple[Path, dict[str, str], str, dict[str, str]]]:
    return steady(lambda: _read_cards(archived_paths()))


def iter_all_cards(include_archive: bool = True) -> list[dict]:
    """供看板/语义搜索等外接插件调用的统一只读解析入口。"""
    rows = []
    for flag, items in ((False, all_active_cards()), (True, all_archived_cards() if include_archive else [])):
        for p, head, _, sections in items:
            tid = head.get("id", p.stem)
            rows.append({
                "id": tid, "path": rel_str(p), "archived": flag, "head": head, "sections": sections,
                "unread_inbox": [rel_str(np) for np in inbox_notes(tid)] if not flag and CARD_ID_RE.match(tid) else [],
            })
    return rows


def parse_date(val: str) -> dt.date | None:
    m = re.match(r"(\d{4}-\d{2}-\d{2})", val or "")
    try:
        return dt.date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


def parse_ts_key(val: str) -> str:
    m = re.match(r"(\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2})?)", val or "")
    return m.group(1) if m else ""


def cap_lines(items: list[str], cap: int, hint: str) -> list[str]:
    if not items:
        return ["- （无）"]
    return items if len(items) <= cap else [*items[:cap], f"- ……另有 {len(items) - cap} 项（{hint}）"]


def clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def current_lines(cards, cap: int = 10, parked_cap: int = 10) -> list[str]:
    """What is going on right now, short enough to read at the start of every conversation."""
    groups = {"主线": [], "正在做": [], "等回复": [], "搁置": []}
    names = {"active": "正在做", "handoff": "正在做", "waiting": "等回复", "parked": "搁置"}
    for p, h, _, secs in sorted(cards, key=lambda row: (parse_ts_key(row[1].get("updated", "")), row[0].name), reverse=True):
        if (name := names.get(st := status_of(h))) is None:
            continue
        label = STATUS_LABELS[st] + "｜" if st == "handoff" else ""
        if st != "parked" and "主线" in re.split(r"[,，\s]+", h.get("tags", "")):
            name, label = "主线", STATUS_LABELS[st] + "｜"
        step = "" if st == "parked" else f"下一步：{clip(visible_step(h, secs), 50)}｜"
        groups[name].append(f"- {clip(h.get('title', ''), 40)}｜{label}{step}`{h.get('id', p.stem)}`｜{h.get('updated', '')[:10]}")
    lines = []
    for name, rows in groups.items():
        if rows:
            hint = "用 find --parked 看" if name == "搁置" else "看 INDEX.md"
            lines += [f"## {name}" + ("" if name == "主线" else f"（{len(rows)}）"), *cap_lines(rows, parked_cap if name == "搁置" else cap, hint), ""]
    return lines


def rebuild_indexes() -> list[Path]:
    """重建根 INDEX.md（恒定长度路由表）、各领域 INDEX.md、归档总索引和 tasks/CURRENT.md。"""
    TASKS_DIR.mkdir(parents=True, exist_ok=True)
    today = dt.datetime.now(TZ).date()
    active_cards, archived_cards = all_active_cards(), all_archived_cards()

    arch_by_dom: dict[str, list[tuple[Path, dict[str, str]]]] = {}
    arch_by_yr: dict[str, list[tuple[Path, dict[str, str]]]] = {}
    for p, h, _, _ in archived_cards:
        dom = h.get("domain") or h.get("id", "misc").split("-", 1)[0]
        arch_by_dom.setdefault(dom, []).append((p, h))
        arch_by_yr.setdefault(p.parent.name if re.fullmatch(r"\d{4}", p.parent.name) else "other", []).append((p, h))

    all_domains = {d.name for d in domain_dirs()}
    for dom, items in arch_by_dom.items():
        if any((u := parse_date(h.get("updated", ""))) is not None and (today - u).days <= 14 for _, h in items):
            all_domains.add(dom)
    by_dom: dict[str, list[tuple[Path, dict[str, str]]]] = {d: [] for d in all_domains}
    summaries = {p: sections for p, _, _, sections in active_cards}
    for p, h, _, _ in active_cards:
        by_dom.setdefault(h.get("domain") or p.parent.name, []).append((p, h))

    touched: list[Path] = []
    counts = {k: 0 for k in OPEN_STATUSES}
    g_waiting, g_unread, g_settle, routes = [], [], [], []

    for dom in sorted(by_dom):
        dom_dir, dom_idx = TASKS_DIR / dom, TASKS_DIR / dom / "INDEX.md"
        dom_cards, dom_arch = by_dom[dom], arch_by_dom.get(dom, [])
        recent_arch = sorted(
            [(ap, ah) for ap, ah in dom_arch if (u := parse_date(ah.get("updated", ""))) and (today - u).days <= 14],
            key=lambda x: (parse_ts_key(x[1].get("updated", "")), x[0].name), reverse=True,
        )[:5]
        has_inbox = (dom_dir / "inbox").is_dir() and any((dom_dir / "inbox").rglob("*.md"))
        if not dom_cards and not has_inbox and not dom_arch:
            if dom_idx.exists():
                dom_idx.unlink()
                touched.append(dom_idx)
            if dom_dir.is_dir() and not any(dom_dir.iterdir()):
                dom_dir.rmdir()
            continue

        d_groups: dict[str, list[str]] = {k: [] for k in OPEN_STATUSES}
        d_unread, d_settle = [], []
        for p, h in dom_cards:
            tid = h.get("id", p.stem)
            st = STATUS_ALIASES.get(h.get("status", "active").lower(), "active")
            notes = inbox_notes(tid) if CARD_ID_RE.match(tid) else []
            badges = ([f"[{len(notes)}条未读]"] if notes else []) + (
                [f"[超{(today - u).days}天未动]"] if st in ACTIVE_STATUSES and (u := parse_date(h.get("updated", ""))) and (today - u).days > 14 else []
            )
            bstr = (" " + " ".join(badges)) if badges else ""
            row = f"- `{tid}`｜{h.get('title', '')}｜负责人：{h.get('owner', '-')}{bstr}｜下一步：{visible_step(h, summaries[p])}（`{rel_str(p)}`）"
            if st == "parked":
                row += f"｜{h.get('category', 'project')}｜提及 {h.get('mentions', '1')}｜条件：{h.get('when', '未定')}"
            if st in d_groups:
                d_groups[st].append(row)
                counts[st] += 1
                if st == "waiting":
                    g_waiting.append(row)
            if notes:
                al = f"- `{tid}`（{len(notes)} 条未读）｜负责人：{h.get('owner', '-')}｜运行 `python3 tools/tm.py brief {tid}`"
                d_unread.append(al)
                g_unread.append(al)
            if SETTLE_ALIASES.get(h.get("settle", "none").lower(), "none") == "pending":
                sl = f"- `{tid}`｜{h.get('title', '')}｜kb：`{h.get('kb', 'none')}`"
                d_settle.append(sl)
                g_settle.append(sl)

        act_cnt = sum(len(d_groups[k]) for k in ACTIVE_STATUSES)
        u_part = f"，未读留言 {len(d_unread)}" if d_unread else ""
        routes.append(f"- `{dom}`：活跃 {act_cnt} 张（等待反馈 {len(d_groups['waiting'])} / 进行中 {len(d_groups['active'])} / 待接手 {len(d_groups['handoff'])}{u_part}）｜搁置 {len(d_groups['parked'])} 张｜归档 {len(dom_arch)} 张 → `tasks/{dom}/INDEX.md`")

        d_lines = [
            f"# 领域索引：{dom}（脚本自动生成，勿手改）", "",
            f"活跃：**{act_cnt} 张**（等待反馈 {len(d_groups['waiting'])} / 进行中 {len(d_groups['active'])} / 待接手 {len(d_groups['handoff'])}）｜搁置：**{len(d_groups['parked'])} 张**｜归档：**{len(dom_arch)} 张**（全部见 `tasks/ARCHIVE.md`）", "",
        ]
        if d_unread:
            d_lines += ["## 未读蜂群留言提醒", *d_unread, ""]
        for k in OPEN_STATUSES:
            d_lines += [f"## {STATUS_LABELS[k]}", *(d_groups[k] or ["- （无）"]), ""]
        if d_settle:
            d_lines += ["## 待沉淀给知识库", *d_settle, ""]
        if recent_arch:
            d_lines.append("## 近期归档（近 14 天，最多 5 条）")
            for ap, ah in recent_arch:
                st_cn = STATUS_LABELS.get(STATUS_ALIASES.get(ah.get("status", "done").lower(), "done"), "已结案")
                d_lines.append(f"- `{ah.get('id', ap.stem)}`｜{st_cn}｜{ah.get('title', '')}｜{ah.get('updated', '')}（`{rel_str(ap)}`）")
            d_lines.append("")
        d_text = "\n".join(d_lines).rstrip() + "\n"
        if not dom_idx.exists() or dom_idx.read_text(encoding="utf-8") != d_text:
            atomic_write(dom_idx, d_text)
        touched.append(dom_idx)

    for ap, ah, _, _ in archived_cards:
        if SETTLE_ALIASES.get(ah.get("settle", "none").lower(), "none") == "pending":
            tid = ah.get("id", ap.stem)
            g_settle.append(f"- `{tid}`（已归档）｜{ah.get('title', '')}｜kb：`{ah.get('kb', 'none')}`（沉淀完执行 `tm.py close {tid} --settle done --expect-version SHA`）")

    if archived_cards:
        a_lines = ["# 归档总索引（脚本自动生成，勿手改）", "", f"共归档 **{len(archived_cards)} 张**。平时干活无需读取；查历史请搜索或运行 `python3 tools/tm.py find --all <关键词>`。", ""]
        for yr in sorted(arch_by_yr, reverse=True):
            a_lines.append(f"## {yr}")
            for ap, ah in sorted(arch_by_yr[yr], key=lambda x: (parse_ts_key(x[1].get("updated", "")), x[0].name), reverse=True):
                st_cn = STATUS_LABELS.get(STATUS_ALIASES.get(ah.get("status", "done").lower(), "done"), "已结案")
                dom = ah.get("domain") or ah.get("id", "").split("-", 1)[0]
                a_lines.append(f"- `{ah.get('id', ap.stem)}`｜{st_cn}｜领域：{dom}｜{ah.get('title', '')}｜负责人：{ah.get('owner', '-')}｜{ah.get('updated', '')}（`{rel_str(ap)}`）")
            a_lines.append("")
        a_text = "\n".join(a_lines).rstrip() + "\n"
        if not ARCHIVE_INDEX.exists() or ARCHIVE_INDEX.read_text(encoding="utf-8") != a_text:
            atomic_write(ARCHIVE_INDEX, a_text)
        touched.append(ARCHIVE_INDEX)
    elif ARCHIVE_INDEX.exists():
        ARCHIVE_INDEX.unlink()
        touched.append(ARCHIVE_INDEX)

    roles = sorted(p.parent.name for p in ROLES_DIR.glob("*/AGENT.md")) if ROLES_DIR.is_dir() else []
    arch_ptr = f"`tasks/ARCHIVE.md`（共 {len(archived_cards)} 张）" if archived_cards else "暂无归档"
    g_lines = [
        "# 全局路由索引 INDEX（第 1 层 · 脚本自动生成，勿手改）", "",
        "有线索先 find，已知编号直接 brief，缺线索按领域查。搁置用 find --parked，含历史用 --all。", "",
        f"- 活跃任务：**{sum(counts[k] for k in ACTIVE_STATUSES)} 张**（等待反馈 {counts['waiting']} / 进行中 {counts['active']} / 待接手 {counts['handoff']}）｜搁置：**{counts['parked']} 张**｜未读留言卡：**{len(g_unread)} 张**｜待沉淀：**{len(g_settle)} 张**｜归档：{arch_ptr}",
        f"- 岗位说明：{('、'.join(f'`agents/{r}/AGENT.md`' for r in roles) if roles else '无')}", "",
    ]
    if g_unread:
        g_lines += ["## 未读蜂群留言提醒", *cap_lines(g_unread, ROOT_LIST_CAP, "见各领域 INDEX.md"), ""]
    g_lines += ["## 领域路由表", *(routes or ["- （暂无活跃领域）"]), "", "## 等待反馈", *cap_lines(g_waiting, ROOT_LIST_CAP, "见各领域 INDEX.md"), ""]
    if g_settle:
        g_lines += ["## 待沉淀给知识库", *cap_lines(g_settle, ROOT_LIST_CAP, "运行 tm.py find --all 查看"), ""]
    g_text = "\n".join(g_lines).rstrip() + "\n"
    if not INDEX_FILE.exists() or INDEX_FILE.read_text(encoding="utf-8") != g_text:
        atomic_write(INDEX_FILE, g_text)
    touched.append(INDEX_FILE)

    now = current_lines(active_cards)
    c_text = "\n".join(["# 当前进展（脚本自动生成，勿手改）", "",
                        "按更新时间排，每类最多 10 项。这里只是记录，不代表现在授权执行。动手前先运行 `python3 tools/tm.py brief 卡号`。", "",
                        *now]).rstrip() + "\n"
    if now and (not CURRENT_FILE.exists() or CURRENT_FILE.read_text(encoding="utf-8") != c_text):
        atomic_write(CURRENT_FILE, c_text)
    if now or CURRENT_FILE.exists():
        touched.append(CURRENT_FILE)
    if not now:
        CURRENT_FILE.unlink(missing_ok=True)
    return touched


GEMINI_POINTER = "先读取同目录 AGENTS.md 并遵循其中的工作区约定。无法读取时暂停写入。\n"


def verify_entry_mirrors():
    src = ROOT / "AGENTS.md"
    if src.is_symlink():
        die("入口不能是符号链接。",2)
    if not src.exists():
        return
    current = src.read_text(encoding="utf8")
    for name in ("CLAUDE.md","GEMINI.md"):
        dst=ROOT/name
        allowed = (current, GEMINI_POINTER) if name=="GEMINI.md" else (current,)
        if dst.is_symlink() or (dst.exists() and dst.read_text(encoding="utf8") not in allowed):
            die(f"{name} 已有独立内容，停止自动同步。请先在副本核对入口。",2)


def sync_entry_mirrors(gemini_entry=None) -> list[Path]:
    src = ROOT / "AGENTS.md"
    if not src.exists():
        return []
    content, changed = src.read_text(encoding="utf-8"), []
    for name in ("CLAUDE.md", "GEMINI.md"):
        dst = ROOT / name
        short = name=="GEMINI.md" and (gemini_entry=="short" or
            (gemini_entry is None and dst.exists() and dst.read_text(encoding="utf8")==GEMINI_POINTER))
        desired = GEMINI_POINTER if short else content
        if not dst.exists() or dst.read_text(encoding="utf-8") != desired:
            atomic_write(dst, desired)
            changed.append(dst)
        elif in_git_repo() and run_git("ls-files", "--error-unmatch", "--", name).returncode != 0:
            changed.append(dst)
    return changed


def read_input_text(tokens: list[str] | None, file_path: str | None) -> str:
    if file_path:
        fp = Path(file_path)
        if not fp.exists():
            die(f"找不到输入文件：{file_path}")
        return public_text(fp.read_text(encoding="utf-8-sig").strip(), "正文")
    return public_text(" ".join(tokens).strip() if tokens else sys.stdin.read().strip(), "正文")


def require_owner(head: dict[str, str], who: str, tid: str, action: str, force: bool = False, authorized: str | None = None) -> str:
    """Refuse someone else's card. With the user's say-so, return the line that has to be logged on it."""
    owner = (head.get("owner") or "").strip()
    if force or not owner or who == owner or (owner == "@shared" and settings().get("mode") == "shared"):
        return ""
    if authorized is not None:
        return f"\n- {now_str()} {who}：授权代更 {action} · {one_line(authorized, '授权来源')}"
    die(f"归属校验拦截：{tid} 的负责人是「{owner}」，「{who}」不能直接{action}。本人这次明确要求做的，在同一条命令里加 --authorized \"本人原话或出处\"（改摘要、决定、注意事项还要 --expect-version 版本）。只是建议，就用 `tm.py note {tid} --as {who}` 留言。", 2)


def card_docs(head: dict[str, str]) -> dict[str, str]:
    """Read the card's `docs` field: research=path; plan=path."""
    pairs = (x.split("=", 1) for x in head.get("docs", "").split(";") if "=" in x)
    return {k.strip(): v.strip() for k, v in pairs if k.strip() in DOC_KINDS}


def doc_path(raw: str) -> Path | None:
    """Resolve a document path. None when it leaves the workspace or points into internal folders."""
    fp = (ROOT / raw).resolve()
    if not fp.is_relative_to(ROOT) or fp.is_relative_to(TASKS_DIR) or ".git" in fp.relative_to(ROOT).parts:
        return None
    return fp


def doc_text(raw: str) -> str:
    fp = doc_path(raw)
    try:
        return fp.read_text(encoding="utf-8", errors="replace") if fp and fp.is_file() else ""
    except OSError:
        return ""


def output_rows(sections: dict[str, str]) -> dict[str, list[str]]:
    """Finished files on the card: path -> [note, where it is, when and by whom]."""
    rows = {}
    for line in sections.get("成品", "").splitlines():
        cells = [cell.strip() for cell in line.strip()[2:].split("｜")]
        if line.strip().startswith("- ") and len(cells) == 4:
            rows[cells[0]] = cells[1:]
    return rows


def output_missing(raw: str, state: str) -> bool:
    return state.endswith((SYNCED, "仅在 " + DEVICE)) and not (ROOT / raw).exists()


def output_lines(sections: dict[str, str]) -> list[str]:
    return [f"  - {raw}｜{note}｜{state}" + ("（本机没有这份文件）" if output_missing(raw, state) else "")
            for raw, (note, state, _) in output_rows(sections).items()]


def card_files(head: dict[str, str], sections: dict[str, str]) -> list[str]:
    """Files that travel with the card."""
    return [*card_docs(head).values(), *(raw for raw, (_, state, _) in output_rows(sections).items() if state == SYNCED)]


def keep_local(fp: Path) -> str:
    """Why a file stays out of Git. Empty when it may go in."""
    try:
        if fp.stat().st_size > DOC_LIMIT:
            return f"超过 {DOC_LIMIT // 1024} KB"
        text = fp.read_bytes().decode("utf-8")
    except OSError:
        return "读不出来"
    except ValueError:
        return "不是文字文件"
    return held_back(text)


def stays_here(raw: str, fp: Path) -> str:
    """Why a file listed on a card does not travel with it. Empty when it does."""
    reason = "不在工作库里" if Path(raw).is_absolute() else keep_local(fp) if fp.is_file() else "是文件夹"
    if not reason and not in_git_repo():
        return "工作库没有用 Git"
    # Only the bots' own output folder is opened up. Anything else the user ignores stays ignored.
    if not reason and not re.match(r"bots/(?!.*(?:^|/)\.)", raw) and not trackable_docs([fp]):
        return "被 .gitignore 排除"
    return reason


def doc_date(fp: Path) -> str:
    """When a document last changed. A fresh clone stamps every file with today, so Git's date counts for an unchanged file."""
    stamp = fp.stat().st_mtime
    if in_git_repo() and run_git("diff", "--quiet", "HEAD", "--", rel_str(fp)).returncode == 0:
        committed = run_git("log", "-1", "--format=%ct", "--", rel_str(fp)).stdout.strip()
        stamp = min(stamp, int(committed)) if committed else stamp
    return f"{dt.datetime.fromtimestamp(stamp, TZ):%Y-%m-%d %H:%M}"


def doc_lines(head: dict[str, str]) -> list[str]:
    lines = []
    for kind, raw in card_docs(head).items():
        fp = doc_path(raw)
        state = f"更新 {doc_date(fp)}" if fp and fp.is_file() else "本机找不到这份文件"
        lines.append(f"  - {DOC_KINDS[kind]}：{raw}（{state}）")
    return lines


# ---------- Commands ----------

def cmd_new(a: argparse.Namespace) -> None:
    # One sentence is enough. A supplied ID or domain always wins.
    sentence = getattr(a,"idea",None) or getattr(a,"todo",None)
    if sentence:
        if not a.id:
            a.domain = a.domain or "misc"
            a.slug = a.slug or "jot-" + secrets.token_hex(5)
        a.title = a.title or sentence.strip()[:48]
    if not a.title:
        die("请提供标题，或用 --idea / --todo 记录一句话。",2)
    if a.id:
        tid, dom = a.id.strip(), domain_of(a.id.strip())
    elif a.domain and a.slug:
        dom, slug = a.domain.strip().lower(), a.slug.strip().lower()
        if not DOMAIN_RE.match(dom) or dom in RESERVED_DOMAINS:
            die(f"领域代号不合法「{dom}」：请用英文小写字母或数字。")
        if not SLUG_RE.match(slug):
            die(f"短名不合法「{slug}」：请用英文小写字母、数字和连字符。")
        tid = f"{dom}-{dt.datetime.now(TZ).strftime('%Y%m%d')}-{slug}"
    else:
        die("请提供 --id，或同时提供 --domain 与 --slug。")
        return

    actor = default_actor(getattr(a, "who", None) or a.owner)
    owner = one_line(a.owner, "负责人") if a.owner else ("@shared" if settings().get("mode") == "shared" else actor)
    p, nxt = active_card_path(tid), (a.next or "待定").strip()
    category = "idea" if getattr(a,"idea",None) is not None else "todo" if getattr(a,"todo",None) is not None else ""
    initial = normalize_status(a.status) if getattr(a,"status",None) else "active"
    if initial not in ("waiting","active","parked"):
        die("新卡状态只支持 active、waiting、parked。",2)
    if category:
        if getattr(a,"status",None) and initial!="parked":
            die("一句灵感或以后待办只能以搁置状态创建。",2)
        if a.summary or (a.next and a.next != "待定"):
            die("灵感和以后待办只需原话。当前待办使用 --light --next。",2)
        a.light, nxt = True, "none"
        a.summary = one_line(a.idea if category == "idea" else a.todo, "随手记")
    if not a.title.strip():
        die("标题不能为空", 2)
    if not nxt:
        die("下一步不能为空", 2)
    summary = sanitize_section_body(a.summary or "") or (
        f"- 目标：{a.title.strip()}\n- 现状：刚开卡\n- 下一步：{nxt}" if a.light
        else f"- 目标：{a.title.strip()}\n- 现状：刚开卡\n- 阻塞：无\n- 下一步：{nxt}\n- 产物：无"
    )
    if category and STEP.search(summary):
        summary = "> " + summary
    summary=normalize_step(summary,nxt)
    head = {
        "id": tid, "title": a.title.strip(), "domain": dom, "owner": owner, "status": initial,
        "next": nxt, "updated": f"{now_str()} {actor}", "kb": (a.kb or "none").strip(), "settle": "none", "tags": (a.tags or "").strip(),
    }
    head.update(form="light" if a.light else "standard", created=now_str(), creator=actor)
    if category:
        head.update(category=category, status="parked", mentions="1")
    for name in ("related","when","source"):
        if getattr(a,name,None) is not None:
            head[name] = one_line(getattr(a,name),name)
    sections = {"摘要": summary} if a.light else {"摘要": summary, "用户决定": "", "注意事项": "", "日志": ""}
    text = dump_card(head, f"# {head['title']}", sections)
    parse_card(text, tid)
    refuse_mojibake(text, f"新任务卡 {tid}")
    refuse_secrets(text, f"新任务卡 {tid}")
    with repo_lock():
        if head.get("related"):
            load_card(head["related"])
        if locate_card(tid):
            die(f"任务卡已存在：{tid}")
        atomic_write(p, text)
        version = revision(p)
        git_commit_paths(f"new {tid} by {actor}", [p, *rebuild_indexes()], auto_push=not getattr(a, "_no_push", False))
    print(f"已开{'轻卡' if a.light else '标准卡'}：{tid}（{rel_str(p)}）")
    print(f"负责人：{owner}｜状态：{STATUS_LABELS[head['status']]}")
    if initial != "parked" and nxt.lower() in VAGUE_NEXT and not category:
        print("还没写下一步。有要办的事，用 write 更新摘要时加 --next 写明。只是以后都要照做的规矩或偏好、没有要办的事，就搁置：\n"
              f"  python3 tools/tm.py close {tid} --as {shlex.quote(actor)} --expect-version {version} --status parked --next none")
    check_sources(a.source)
    if settings().get("mode")=="shared" and owner!="@shared":
        print("已指定固定负责人。多对话共用卡通常省略 --owner。")


STEP = re.compile(r"^[ \t]*(?:[-*][ \t]*)?(?:next|下一步)[：:][ \t]*(.*)$",re.I|re.M)

def normalize_step(text, expected):
    if any(x.strip()!=expected.strip() for x in STEP.findall(text)):
        die("正文下一步与卡头冲突，请核对后用 write 更新摘要和 --next。",2)
    result=STEP.sub("",text).strip()
    if not result:
        die("摘要不能只有下一步。",2)
    return result

def revision(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def guard_revision(a,p):
    if a.expect_version != revision(p):
        die("缺少版本或任务已更新，请重新 brief 核对后传 --expect-version。",2)

def active_decisions(text):
    active={}
    for row in re.split(r"(?m)(?=^- \[\d+\] )", text.strip()):
        if not row: continue
        m=re.match(r"^- \[(\d+)\] ",row)
        key=m[1] if m else row
        old=re.search(r"(?: ⟦替代:\d+⟧)+$",row.rstrip())
        for gone in re.findall(r"\d+",old[0]) if old else ():
            active.pop(gone,None)
        active[key]=row.strip()
    return active

def left_out(old, new):
    """Sentences of the old summary that the new one says nothing about."""
    def words(text):
        runs = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text.lower())
        return {part for run in runs for part in ([run] if run < "\u3400" else [run[i:i + 2] for i in range(max(1, len(run) - 1))])}
    have = words(new)
    parts = (part.strip(" -*") for part in re.split(r"(?<=[。；;])|(?<=\. )|\n", old))
    return [part for part in parts if len(part) > 7 and len(words(part) & have) * 2 < len(words(part))]


def status_of(head):
    return STATUS_ALIASES.get(head.get("status", "active").lower(), "active")


def change_status(head, target):
    current = status_of(head)
    if target == "handoff":
        if current != "handoff":
            head["resume_status"] = current
    else:
        head.pop("resume_status", None)
    head["status"] = target


ASK_SCOPE = "确实只改这一处，就更新摘要和下一步。要停整件事，用 --status parked 搁置。从原话看不出来，再问用户。"


def decision_digest(sections):
    return hashlib.sha256(sections.get("用户决定", "").strip().encode()).hexdigest()


def changed_decisions(head, sections):
    """上次核对以后新增、像是叫停的决定：[(编号, "pause" 或 "ask")]。"""
    rows = re.split(r"(?m)(?=^- \[\d+\] )", sections.get("用户决定", ""))
    if done := head.get("reviewed_decisions"):
        for i in range(len(rows), 0, -1):
            if hashlib.sha256("".join(rows[:i]).strip().encode()).hexdigest() == done:
                rows = rows[i:]
                break
    found = []
    for row in rows:
        number = re.match(r"- \[(\d+)\] ", row)
        words = re.sub(r"\A- \[\d+\] [^\n]*?【(?:原话|转述) · [^\n]*?】", "", row)
        kind = "pause" if "⟦替代:" in row else decision_effect(words, head.get("next", ""), head.get("title", ""))
        if kind:
            found.append((number[1] if number else "-", kind))
    return found


def needs_review(head, sections):
    return head.get("pending_review") == "yes" or any(kind == "pause" for _, kind in changed_decisions(head, sections))


def monthly_view(sections, today):
    months = re.findall(r"^月度额度耗尽：([0-9]{4}-(?:0[1-9]|1[0-2]))$", sections.get("摘要", ""), re.M)
    if len(months) != 1 or months[0] > today.strftime("%Y-%m"):
        return ""
    state = "本月已用尽" if months[0] == today.strftime("%Y-%m") else "按每月1日重置规则推定有额度"
    return state + "（北京时间，不代表在线，未查询实时余额）"


def visible_step(head, sections):
    if status_of(head) == "parked" or (status_of(head) == "handoff" and head.get("resume_status") == "parked"):
        return "搁置中，未授权执行"
    if status_of(head) in ("done", "cancelled"):
        return "已结束"
    if needs_review(head, sections):
        return "暂停，核对最新决定与限制后重写摘要"
    view = monthly_view(sections, dt.datetime.now(TZ).date())
    return (view + "｜" if view else "") + head.get("next", "-")


def linked_open_cards(tid):
    """Read only local headers. No need to load an unrelated card's long log."""
    for domain in domain_dirs():
        for p in active_paths(domain):
            if p.name=="INDEX.md" or p.stem==tid or p.is_symlink():
                continue
            with p.open(encoding="utf-8") as f:
                if f.readline().strip()!="---":
                    continue
                fields={}
                for line in f:
                    if line.strip()=="---":
                        break
                    key,_,value=line.partition(":")
                    fields[key.strip()]=value.strip()
                if fields.get("related")==tid and status_of(fields) in OPEN_STATUSES:
                    yield f"{p.stem}（{STATUS_LABELS[status_of(fields)]}）"


def cmd_brief(a: argparse.Namespace) -> None:
    if hint := setup_hint():
        print("提示：" + hint, file=sys.stderr)
    with repo_lock():
        show_brief(a)

def show_brief(a):
    if a.log<0: die("日志行数不能为负",2)
    p, head, _, sections = load_card(a.id, include_archive=True)
    print("version:",revision(p))
    steps=STEP.findall(sections.get("摘要",""))
    if any(v.strip()!=head.get("next") for v in steps):
        print("警告：下一步冲突，核对原卡前暂停执行。")
    tid = head.get("id", a.id)
    notes = inbox_notes(tid) if not is_archived_path(p) and CARD_ID_RE.match(tid) else []
    st_cn = STATUS_LABELS.get(STATUS_ALIASES.get(head.get("status", "active").lower(), "active"), head.get("status", "-"))
    print(f"=== {tid}｜{head.get('title', '')} ===")
    print(f"路径：{rel_str(p)}｜领域：{head.get('domain', '-')}｜负责人：{head.get('owner', '-')}｜状态：{st_cn}｜更新：{head.get('updated', '-')}｜kb：{head.get('kb', 'none')}｜沉淀：{head.get('settle', 'none')}")
    refs = raw_ref.extract_refs(raw_ref.card_text(head, sections))
    if refs:
        print(f"原文引用：{len(refs)} 处（回查命令：python3 tools/tm.py trace {tid}）")
    finished = is_archived_path(p) or status_of(head) in ("done", "cancelled")
    review = needs_review(head, sections)
    if finished:
        result = sections.get("结案结果")
        if not result:
            lines = sections.get("日志", "").splitlines()
            result = next((l for l in reversed(lines) if "→" in l and
                           ("已结案" in l or "已取消" in l)), "未单列结论，见原摘要及日志。")
        print("【最终结果】\n" + result)
    else:
        print("下一步：" + visible_step(head, sections))
    if review:
        print("决定变更尚未核对，旧摘要可能冲突。请用 --full 查证。")
    elif not finished and status_of(head) != "parked" and (asks := changed_decisions(head, sections)):
        print(f"提醒：决定 {'、'.join(f'[{n}]' for n, _ in asks)} 提到停止或改变一部分，还没核对进摘要。{ASK_SCOPE}")
    if limits := active_decisions(sections.get("注意事项", "")):
        for n in head.get("retired", "").split(","):
            limits.pop(n, None)
        if limits:
            print("【注意事项】先看这里，动手前逐条核对\n" + "\n".join(limits.values()))
    if docs := doc_lines(head):
        print("文档（需要过程和依据时再读）：\n" + "\n".join(docs))
    if outputs := output_lines(sections):
        print("成品：\n" + "\n".join(outputs))
    for key,label in (("related","关联"),("when","重看条件"),("source","原始来源"),("category","类别"),("mentions","提及"),("form","形式")):
        if head.get(key):
            print(label+"："+head[key])
    if head.get("category"):
        links=list(linked_open_cards(tid))
        if links:
            print("关联本卡的未结事项（各自授权）："+"、".join(links))
    if not finished and status_of(head) in ("active","handoff"):
        print("状态与步骤只记录计划。执行前请核对授权范围，定稿不代表获准制作或发布。")
    if head.get("tags"):
        print(f"标签：{head['tags']}")
    print()
    if notes:
        print(f"【⚠️ 暂存区有 {len(notes)} 条未消化留言，请先核对！】（吸收后执行：python3 tools/tm.py note {tid} --ack <文件名> --as <名字>）")
        for np in notes:
            print(f"  - ({np.name}) {' '.join(np.read_text(encoding='utf-8').strip().splitlines())}")
        print()
    if not review or a.full:
        label = "历史摘要，勿执行" if review or finished else "摘要"
        if not (review or finished) and status_of(head)=="parked":
            label = "搁置摘要，未授权执行"
        print(f"【{label}】\n" + (sections.get("摘要") or "（空）"))
        if review and a.full:
            print("原下一步（待复核）：" + head.get("next", "-"))
        elif a.full and status_of(head)=="parked" and head.get("next") not in (None,"","none"):
            print("搁置时的记录（非行动指令）：" + head["next"])
    if sections.get("用户决定"):
        print("\n【当前决定】\n" + "\n".join(active_decisions(sections["用户决定"]).values()))
        if a.full: print("\n【决定历史】\n"+sections["用户决定"])
    if a.full and sections.get("注意事项"):
        print("\n【限制历史，含已失效项】\n"+sections["注意事项"])
    if a.full:
        for key, val in sections.items():
            if key not in SECTION_ORDER and key != "结案结果":
                print(f"【{key} · 历史资料】\n{val}")
    logs = [l for l in sections.get("日志", "").splitlines() if l.strip()]
    if status_of(head)=="parked" and not a.full and not a.log:
        last = next((line for line in reversed(logs) if "【再次提及】" in line),None)
        if last:
            print("最近补充（未授权执行）：" + last[:180])
    hints = [line for line in logs if re.search(r"已排除|无效|回退|未通过|失败|不适用",line)]
    if hints and not a.full:
        print("【历史失败线索，适用性待核实】")
        for line in hints[-3:]:
            print(line[:180] + ("…" if len(line)>180 else ""))
    if logs:
        print(f"历史日志 {len(logs)} 行（--full 或 --log N）")
        if a.full or a.log>0:
            print("\n".join(logs if a.full else logs[-a.log:]))

def cmd_doc(a: argparse.Namespace) -> None:
    kind = DOC_ALIASES.get((a.kind or "").strip().lower())
    if a.kind and not kind:
        die(f"文档只分四类：{DOC_CHOICES}（research / plan / fix / notes）。拿不准就放记录。", 2)
    if a.file and not kind:
        die("指定文件时请同时写明类别。", 2)
    with repo_lock():
        p, head, title_line, sections = load_card(a.id, include_archive=True)
        docs = card_docs(head)
        if not kind:
            print("\n".join(doc_lines(head)) or "这张卡还没有文档。")
            return
        label, old = DOC_KINDS[kind], docs.get(kind)
        target = doc_path(a.file) if a.file else None
        if a.file and (not target or target.is_dir() or target.suffix.lower() != ".md" or re.search(r"[;=\r\n]", a.file)):
            die("文档须是工作库内的 .md 文件，不能放在 tasks/ 里，路径不能含 ; 或 =。", 2)
        if old and (found := doc_path(old)) and found.is_file():
            if target and target != found:
                die(f"这张卡已有{label}文档：{old}。请把内容合并进去，不要另开一份。", 2)
            print(f"已有{label}文档，直接更新这一份：{old}")
            if not stays_here(old, found):
                run_git("add", "-f", "--", old)
            git_commit_paths(f"doc {a.id} {kind}", clean_docs(head, sections), auto_push=True)
            return
        if old and not target:
            die(f"登记的{label}文档在本机找不到：{old}。先确认是否移动或未同步，找到后用 --file 重新指定。", 2)
        if is_archived_path(p):
            die("已归档的卡不能新增文档。", 2)
        who = default_actor(a.who)
        sections["日志"] = (sections.get("日志", "") + require_owner(head, who, a.id, "新增文档", authorized=a.authorized)).strip()
        target = target or doc_path(f"docs/{a.id}/{kind}.md")
        rel = rel_str(target)
        related = head.get("related", "")
        for q, h, _, _ in all_active_cards() + all_archived_cards():
            other = card_docs(h).get(kind)
            if other and doc_path(other) == target:
                die(f"这份文件已登记在 {h.get('id')} 下，请到那张卡更新。", 2)
            if other and (h.get("id") == related or h.get("related") == a.id):
                print(f"提示：关联卡 {h['id']} 已有{label}文档 {other}，如是同一件事请更新那份。")
        exists = target.is_file()
        if exists:
            refuse_secrets(target.read_text(encoding="utf-8", errors="replace"), rel)
        old_text = p.read_text(encoding="utf-8")
        docs[kind] = rel
        head["docs"] = "; ".join(f"{k}={docs[k]}" for k in DOC_KINDS if k in docs)
        head["updated"] = f"{now_str()} {who}"
        text = dump_card(head, title_line, sections)
        refuse_card(text, old_text, a.id)
        if not exists:
            atomic_write(target, f"# {head.get('title', a.id)} · {label}\n\n任务卡：{a.id}\n")
        atomic_write(p, text)
        if not stays_here(rel, target):
            run_git("add", "-f", "--", rel)
        git_commit_paths(f"doc {a.id} {kind} by {who}", [p, *clean_docs(head, sections), *rebuild_indexes()], auto_push=True)
    print(f"{'已登记' if exists else '已新建'}{label}文档：{rel}")
    print("以后同类内容都更新这一份，关键结论在卡上留一两句。")
    if in_git_repo() and not trackable_docs([target]):
        print("[提醒] 这份文件被 Git 忽略，其他设备看不到。需要同步的文档请放在 docs/。")


def clean_docs(head: dict[str, str], sections: dict[str, str]) -> list[Path]:
    """The card's files that may be committed with it. A file with a secret is held back, not the card."""
    paths = []
    for raw in card_files(head, sections):
        if (fp := doc_path(raw)) and fp.is_file():
            if reason := keep_local(fp):
                print(f"[提醒] {raw} {reason}，未提交。请先处理。")
            else:
                paths.append(fp)
    return trackable_docs(paths)


def screened(rels: Iterable[str]) -> tuple[list[Path], list[str]]:
    """Split changed files into those that may be committed and those that stay here, and say why."""
    paths, held = [], []
    for rel in rels:
        fp = ROOT / rel
        if fp.is_symlink() or not fp.is_file():
            continue
        if reason := keep_local(fp):
            print(f"[提醒] {rel} {reason}，未提交。")
            held.append(rel)
        else:
            paths.append(fp)
    return paths, held


def loose_docs() -> tuple[list[Path], list[str]]:
    """Changed files for sync to commit (everything readable under docs/, plus files a card lists), and the ones held back."""
    listed = {rel_str(fp) for _, h, _, secs in all_active_cards() + all_archived_cards()
              for raw in card_files(h, secs) if (fp := doc_path(raw))}
    changed = dirty_files()
    # Deleting a version that sync had set aside is how someone reports it as merged.
    merged = [ROOT / rel for rel in changed if rel.startswith(SET_ASIDE + "/") and not os.path.lexists(ROOT / rel)]
    paths, held = screened(rel for rel in changed if rel in listed or rel.startswith("docs/"))
    return merged + paths, held


def changed_knowledge() -> tuple[list[Path], list[str]]:
    """Changed knowledge files to commit, and the ones held back. Both empty unless the folder travels."""
    import kb_merge, kb_sync
    if not (root := knowledge_in_git()):
        return [], []
    folder = rel_str(root) + "/"
    changed = [rel for rel in dirty_files() if rel.startswith(folder) and SPARE_MARK not in rel]
    gone = [rel for rel in changed if not os.path.lexists(ROOT / rel)]
    held = []
    if len(gone) > sum(1 for _ in kb_sync.visible_pages(root)):
        print(f"[提醒] {folder} 少了 {len(gone)} 个文件，比剩下的页面还多，没有同步这些删除。误删就运行 git checkout -- {shlex.quote(folder)} 找回；"
              f"确实要删，先运行 git add -u -- {shlex.quote(folder)} 和 git commit，再同步。")
        held = gone
    ledger = folder + kb_merge.LEDGER
    if ledger in changed and ledger not in held and ledger_lost(ledger):
        print(f"[提醒] {ledger} 的记录比已提交的少，可能被误删或覆盖，没有同步。找回：git checkout -- {shlex.quote(ledger)}")
        held.append(ledger)
    records = {folder + name for name in kb_merge.RECORDS}
    sure = [rel for rel in changed if rel not in held and (rel in gone or rel in records)]
    paths, kept = screened(rel for rel in changed if rel not in held and rel not in sure)
    return [*paths, *(ROOT / rel for rel in sure)], held + kept


def ledger_lost(rel: str) -> bool:
    """Knowledge records are only ever added. Fewer than before means the file was lost or overwritten."""
    def count(text):
        try:
            return len(json.loads(text)["records"])
        except (ValueError, KeyError, TypeError):
            return -1
    fp = ROOT / rel
    return count(fp.read_text(encoding="utf-8", errors="replace") if fp.is_file() else "") < count(run_git("show", "HEAD:" + rel).stdout)


def set_aside_copies() -> list[str]:
    """Versions a sync could not use. Each one waits until somebody has merged it back and deleted it."""
    found = list((ROOT / SET_ASIDE).rglob("*"))
    if root := knowledge_folder()[0]:
        found += root.rglob(f"*{SPARE_MARK}*")
    return sorted(shown_path(p) for p in found if p.is_file())


def trackable_docs(paths: list[Path]) -> list[Path]:
    """Leave out documents the user keeps outside Git."""
    if not in_git_repo():
        return []
    return [p for p in paths if run_git("check-ignore", "-q", "--", rel_str(p)).returncode == 1]


def output_place(raw: str) -> tuple[str, Path | None]:
    """How a finished file is written on the card, and the file itself when this device can open it."""
    if re.match(r"(?i)https?://", raw) or (os.name != "nt" and re.match(r"[A-Za-z]:[\\/]|\\\\", raw)):
        return raw, None
    fp = (ROOT / Path(raw).expanduser()).resolve()
    return (rel_str(fp) if fp.is_relative_to(ROOT) else fp.as_posix()), fp


def cmd_out(a: argparse.Namespace) -> None:
    with repo_lock():
        p, head, title_line, sections = load_card(a.id, include_archive=True)
        rows = output_rows(sections)
        if not (a.path or "").strip():
            if a.note is not None or a.private or a.remove:
                die("请写明成品的路径或网址。", 2)
            print("\n".join(output_lines(sections)) or "这张卡还没有登记成品。")
            return
        who, reason = default_actor(a.who), ""
        raw, fp = output_place(one_line(a.path, "成品路径"))
        if "｜" in raw:
            die("路径里不能有「｜」。", 2)
        tracked = fp is not None and run_git("ls-files", "--error-unmatch", "--", raw).returncode == 0 if in_git_repo() else False
        if a.remove:
            logged = require_owner(head, who, a.id, "取消成品登记", authorized=a.authorized)
            if raw not in rows:
                die(f"这张卡没有登记过 {raw}。", 2)
            sections["日志"] = (sections.get("日志", "") + logged).strip()
            del rows[raw]
        else:
            if fp and not fp.exists():
                die(f"找不到这份文件：{raw}", 2)
            if raw.split("/")[0] in ("tasks", ".git"):
                die("任务卡和 Git 自己的文件不用登记。", 2)
            if kind := next((k for k, doc in card_docs(head).items() if doc == raw), ""):
                reason = stays_here(raw, fp)
                if not reason and not tracked:
                    run_git("add", "-f", "--", raw)
                    git_commit_paths(f"doc {a.id} {kind}", [fp], auto_push=True)
                print(f"{raw} 已经是这张卡的{DOC_KINDS[kind]}文档，不用再登记，" + (f"但不会同步：{reason}。" if reason else "会随卡同步。"))
                return
            note, state, _ = rows.get(raw, ["-", "", ""])
            if a.note is not None:
                note = one_line(a.note, "说明").replace("｜", "|")
            if fp is None:
                state = "链接" if raw[1] != ":" and raw[0] != "\\" else "在其他电脑"
            elif a.private or state.startswith("私密"):
                state = f"私密，仅在 {DEVICE}"
            else:
                reason = stays_here(raw, fp)
                state = f"仅在 {DEVICE}" if reason else SYNCED
            rows[raw] = [note, state, f"{dt.datetime.now(TZ):%Y-%m-%d} {who}"]
        old_text = p.read_text(encoding="utf-8")
        sections["成品"] = "\n".join("- " + "｜".join([path, *cells]) for path, cells in rows.items())
        if not rows:
            del sections["成品"]
        head["updated"] = f"{now_str()} {who}"
        text = dump_card(head, title_line, sections)
        refuse_card(text, old_text, a.id)
        parse_card(text, a.id)
        atomic_write(p, text)
        if not a.remove and state == SYNCED and not tracked:
            run_git("add", "-f", "--", raw)
        git_commit_paths(f"out {a.id} by {who}", [p, *clean_docs(head, sections), *rebuild_indexes()], auto_push=True)
    if a.remove:
        print(f"已取消登记：{raw}。文件没有动。")
        return
    print(f"已登记成品：{raw}（{state}" + (f"：{reason}" if reason else "") + "）")
    if tracked and state.startswith("私密"):
        print("[提醒] 这份文件同步过，以前的版本还在 Git 里。以后的改动不再提交，要从 Git 里撤出请先问用户。")


def trace_context_size(value: str) -> int:
    message = f"上下文窗口须为 0 到 {TRACE_CONTEXT_MAX} 的整数。"
    try:
        size = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(message) from None
    if not 0 <= size <= TRACE_CONTEXT_MAX:
        raise argparse.ArgumentTypeError(message)
    return size


def _context_text(row: dict) -> str:
    """A neighbouring message, shortened: whole answers can push the line that was asked for off the screen."""
    text = row["text"]
    if len(text) <= 1200:
        return text
    return (f"{text[:300]}\n……（中间省略 {len(text) - 1100} 字，看全文：python3 tools/tm.py trace --ref {row['id']} --context 0）……\n"
            f"{text[-800:]}")


TRACE_LIMIT = 8000  # Characters shown for one card before the remaining anchors are only named.


def cmd_trace(a: argparse.Namespace) -> None:
    if a.ref is not None:
        if not raw_ref.valid_id(a.ref):
            die("原文锚点须为非空单行文字。", 2)
        refs = [a.ref]
    else:
        _, head, _, sections = load_card(a.id, safe_only=True)
    index = raw_ref.read_raw_index(ROOT)
    if a.ref is None:
        refs = raw_ref.extract_refs(raw_ref.card_text(head, sections), index)
    print("历史原文证据，绝非当前执行授权。")
    matches, missing = raw_ref.lookup_refs(ROOT, refs, index=index)
    room = None if a.ref is not None or a.full else TRACE_LIMIT
    later = []
    if not refs:
        print("该任务卡未识别到原文锚点。")
    for match, window, before, after in raw_ref.context_windows(index, matches, a.context):
        messages = []
        for row in window:
            marker = "[命中]" if row is match else "[上下文]"
            metadata = [f"{key}={row[key]}" for key in (*raw_ref.FIELDS[:-1], "path", "line_no")
                        if key in row]
            if not row.get("speaker"):
                metadata.append("speaker=未知")
            if not (row.get("ts") or row.get("date")):
                metadata.append("ts=未知")
            messages.append("\n".join((marker, *metadata, "", row["text"] if row is match else _context_text(row))))
        block = kb_safety.fence_untrusted("\n\n".join(messages), label="历史原文证据")
        if room is not None:
            if later or len(block) > room and room < TRACE_LIMIT:
                later.append(match["id"])
                continue
            room -= len(block)
        print(block)
        if before or after:
            hint = (f"若未获取到关键信息，可用 --context N 扩大窗口（上限 {TRACE_CONTEXT_MAX}）。"
                    if a.context < TRACE_CONTEXT_MAX else f"已达到单侧 {TRACE_CONTEXT_MAX} 条上限。")
            print(f"提示：前后仍有未展开消息（前 {before} 条 / 后 {after} 条）。" + hint)
    if later:
        print(f"另有 {len(later)} 处原文没展开。逐条看用 trace --ref 编号，全部展开加 --full：\n" + "\n".join("- " + ref_id for ref_id in later))
    for ref_id in missing:
        count = len(raw_ref.completions(ref_id, index))
        print(f"{ref_id}：" + (f"编号写得太短，对得上 {count} 条，写全一点再查" if count else "本机 raw/ 未找到（可能未同步原文层）"))
    if a.ref is not None:
        cards, confirmed = raw_ref.find_card_backlinks(matches[0]["id"] if matches else a.ref)
        print("引用任务卡：" + ("、".join(cards) or "无"))
        print("引用知识定稿：" + ("、".join(f"#{number}" for number in confirmed) or "无"))


def _clip_hit_line(line: str, terms: list[str], limit: int = 80) -> str:
    s = re.sub(r"\s+", " ", line).strip()
    if len(s) <= limit:
        return s
    low = s.lower()
    pos = min((low.find(t) for t in terms if t in low), default=0)
    start = max(0, pos - 20)
    end = min(len(s), start + limit)
    return ("…" if start > 0 else "") + s[start:end] + ("…" if end < len(s) else "")


def matches_clue(condition, news):
    """Literal hints only. Suppress explicit negatives, never infer authorization."""
    parts = condition.casefold().split()
    news = news.casefold()
    if not parts or re.search(r"不再支持|尚不支持|不支持|未支持|暂不支持|取消支持|停止支持|does not support|no longer supports", news):
        return False
    if all(word in news for word in parts):
        return True
    # Allow a capability announcement between two adjacent Chinese keywords.
    compact = re.sub(r"(?<=[一-鿿])(?:现已|现在|已经|已|新增)?(?:支持|提供|具备)(?=[一-鿿])", "", news)
    return all(word in news or word in compact for word in parts)


def cmd_find(a: argparse.Namespace) -> None:
    # '贵 菜' in quotes asks for both words, the same as without quotes.
    terms = [word for text in a.terms or [] for word in text.lower().split()]
    if a.raw:
        if not terms:
            die("find --raw 后面写要找的词。", 2)
        find_raw(terms)
        return
    if problems := conflicts(card_locations()):
        die("\n".join(problems.values()), 2)
    if hint := setup_hint():
        print("提示：" + hint, file=sys.stderr)
    matched = 0
    hits = []  # (rank, last update, one line, details), printed after sorting
    ranked = bool(terms) and not (a.parked or a.opportunity)
    candidates = []
    pool = all_active_cards() + (all_archived_cards() if a.all else [])
    checked = []
    if a.opportunity is not None and not a.opportunity.strip():
        die("请输入非空资讯。",2)
    if a.parked or a.opportunity:
        pool.sort(key=lambda row: int(row[1].get("mentions","1")) if row[1].get("mentions","1").isdigit() else 0, reverse=True)
    for p, h, _, secs in pool:
        st = STATUS_ALIASES.get(h.get("status", "active").lower(), "active")
        if a.parked or a.opportunity:
            if st != "parked":
                continue
            if a.opportunity is not None and not matches_clue(h.get("when",""), a.opportunity):
                continue
        elif st == "parked" and not a.all and not terms:
            continue
        if not a.all and st in ("done", "cancelled"):
            continue
        if a.domain and (h.get("domain", "") or p.parent.name) != a.domain:
            continue
        if a.owner and h.get("owner", "") != a.owner:
            continue
        if a.tag and a.tag.strip().lower() not in {t.strip().lower() for t in h.get("tags", "").split(",") if t.strip()}:
            continue
        head_text = " ".join(filter(None, [h.get("id", ""), h.get("title", ""), h.get("domain", ""), h.get("owner", ""), h.get("next", ""), h.get("tags", ""), h.get("related",""), h.get("source",""), h.get("when",""), h.get("category","")]))
        parts = [("头部", head_text)] + [(sec, secs.get(sec, "")) for sec in ALL_SECTIONS if secs.get(sec, "").strip()]
        parts += [(sec, val) for sec, val in secs.items() if sec not in ALL_SECTIONS and val.strip()]
        if terms:
            parts += [("文档·" + DOC_KINDS[k], f"{raw}\n{doc_text(raw)}") for k, raw in card_docs(h).items()]
        hay = "\n".join(body for _, body in parts).lower()
        checked.append(((p, h, secs), h.get("title", "") + " " + h.get("tags", ""), hay))
        if len(terms)==1 and re.fullmatch(r"[\u4e00-\u9fff]{3,}",terms[0]) and len(candidates)<5:
            term = terms[0]
            for part in (term[:-1], term[1:]):
                if part in h.get("title",""):
                    candidates.append((part,h["id"],h["title"]))
                    break
        if all(t in hay for t in terms):
            tid = h.get("id", "")
            notes = inbox_notes(tid) if not is_archived_path(p) and CARD_ID_RE.match(tid) else []
            badge = f" [{len(notes)}条未读]" if notes else ""
            if st == "parked":
                badge += f" [{h.get('category','project')} · 提及 {h.get('mentions','1')} · 重看条件 {h.get('when','未指定')}]"
                if a.opportunity:
                    badge += " [仅线索，先核实来源和试验条件]"
            line = f"{tid}｜{STATUS_LABELS.get(st, st)}｜{h.get('owner')}{badge}｜{h.get('title')}｜下一步：{visible_step(h, secs)}（{rel_str(p)}）"
            short = f"- {tid}｜{STATUS_LABELS.get(st, st)}｜{clip(h.get('title', ''), 40)}｜{h.get('updated', '')[:10]}"
            rank = hit_rank(terms, h, secs) if ranked else 0
            when = parse_ts_key(h.get("updated", ""))
            if terms and (needs_review(h, secs) or h.get("retired") or "⟦替代:" in secs.get("用户决定","") or st=="parked"):
                hits.append((rank, when, short, line + "\n  含搁置或历史记录，先 brief 核实，勿凭命中执行。"))
                matched += 1
                continue
            if terms:
                hit_secs = [name for name, body in parts if any(t in body.lower() for t in terms)]
                body_parts = [x for x in parts if x[0] != "头部"]
                search_order = [x for x in body_parts if any(t in x[1].lower() for t in terms)] + ([parts[0]] if "头部" in hit_secs else [])
                snippet = ""
                for _, body in search_order:
                    for ln in body.splitlines():
                        if ln.strip() and all(t in ln.lower() for t in terms):
                            snippet = _clip_hit_line(ln, terms)
                            break
                    if snippet:
                        break
                if not snippet:
                    for _, body in search_order:
                        for ln in body.splitlines():
                            if ln.strip() and any(t in ln.lower() for t in terms):
                                snippet = _clip_hit_line(ln, terms)
                                break
                        if snippet:
                            break
                line += f"\n  命中[{'/'.join(hit_secs)}]：{snippet}"
            hits.append((rank, when, short, line))
            matched += 1
    show_hits(hits, ranked and not a.full)
    if matched and not (a.parked or a.opportunity):
        print("任务状态不代表当前授权，执行前核对原话与限制。")
    if not matched:
        print("（未找到匹配的任务卡）")
        if not a.all:
            print("查历史请加 --all，也可缩短关键词。")
        for part, tid, title in candidates:
            print(f"仅标题近似候选「{part}」：{tid}｜{title}。用 brief 核实后再判断。")
    if terms and not (a.domain or a.owner or a.tag or a.parked or a.opportunity):
        find_knowledge(terms, [] if matched or candidates else checked, matched)
    elif terms and not matched and not a.opportunity and knowledge_folder()[0]:
        print("这次带了筛选，只查了任务卡，没查知识库。去掉筛选再找一次。")


FIND_DETAILED, FIND_TITLES = 8, 10


def hit_rank(terms: list[str], head: dict, sections: dict) -> int:
    """0: the card is about it. 1: its next step or a decision still in force says it. 2: only mentioned somewhere."""
    text = f"{head.get('id', '')} {head.get('title', '')} {head.get('tags', '')}".lower()
    if all(t in text for t in terms):
        return 0
    text += "\n".join([visible_step(head, sections), *active_decisions(sections.get("用户决定", "")).values()]).lower()
    return 1 if all(t in text for t in terms) else 2


def show_hits(hits: list[tuple], ranked: bool) -> None:
    """The output must not grow with the library, and must say how much it leaves out."""
    if not ranked:
        for _, _, _, text in hits:
            print(text)
        return
    hits.sort(key=lambda row: row[1], reverse=True)
    hits.sort(key=lambda row: row[0])
    for _, _, _, text in hits[:FIND_DETAILED]:
        print(text)
    if len(hits) <= FIND_DETAILED:
        return
    print("其余只列标题：")
    for _, _, short, _ in hits[FIND_DETAILED:FIND_DETAILED + FIND_TITLES]:
        print(short)
    left = max(0, len(hits) - FIND_DETAILED - FIND_TITLES)
    print(f"共命中 {len(hits)} 张卡，标题命中的在前" + (f"，还有 {left} 张没列出" if left else "") +
          "。加一个词缩小范围，或加 --full 全部展开。")


def find_raw(terms: list[str]) -> None:
    """What was said in the chats themselves. The person's own lines come first, answers are only context."""
    own, others = raw_ref.search(ROOT, terms)
    if not own and not others:
        print("对话原文里没有搜到。换个说法或更短的词再找。原文只有导入过的对话，搜不到不等于没说过。")
        return
    print(f"对话原文：本人说过 {len(own)} 条，AI 说的和粘贴的 {len(others)} 条，新的在前。当时的说法，不代表现在，也不是授权。")
    lines = []
    for rows, limit in ((own, 8), (others, 4)):
        for row in rows[:limit]:
            who = "本人" if rows is own else {"user": "本人贴的内容或对话标题", "assistant": "AI"}.get(row.get("speaker"), "说话人不详")
            lines.append(f"- {str(row.get('ts') or row.get('date') or '日期不详')[:16].replace('T', ' ')}｜{who}｜{row.get('source_app', '')}"
                         f"｜{row.get('topic', '')}｜{row['id']}\n  {_clip_hit_line(row['text'], terms, 160)}")
    print(kb_safety.fence_untrusted("\n".join(lines), label="历史原文"))
    print("看前后文：python3 tools/tm.py trace --ref 编号 --context 5")


def find_knowledge(terms: list[str], cards: list[tuple], matched: int) -> None:
    """Cards record progress, pages record the person. A question about either starts with the same command."""
    import kb_read
    root, missing = knowledge_folder()
    broken = []
    found = list(kb_read.pages(root, broken)) if root else []
    hits = kb_read.search(found, terms)
    where = lambda page: f"{page.path.stem}｜{page.meta.get('summary', '')}｜{page.meta.get('updated', '日期不详')}（{shown_path(page.path)}）"
    if hits:
        print(f"知识库命中 {len(hits)} 页，都是长期资料，注意日期：")
    # Cards come first by design. When they answer, the pages are only named.
    limit = 3 if matched else 8
    for page in hits[:limit]:
        status = page.meta.get("status", "current")
        print("知识库" + ("｜档案" if page.archive else "") + ("" if status == "current" else f"｜状态 {status}") + "｜" + where(page))
        if not matched and (line := kb_read.best_line(page, terms)):
            print("  命中[正文]：" + ("（已替代的旧说法）" if kb_read.REPLACED.search(line) else "") + _clip_hit_line(line, terms))
    if len(hits) > limit:
        print(f"另有 {len(hits) - limit} 页，换更具体的词可以缩小范围。")
    near = [f"- 知识库｜{where(page)}｜对上：{'、'.join(words)}" for page, words in
            ([] if hits else kb_read.closest([(page, page.head, page.body) for page in found], terms))]
    near += [f"- 任务卡 {h.get('id')}｜{h.get('title')}｜对上：{'、'.join(words)}" for (_, h, _), words in
             ([] if hits else kb_read.closest(cards, terms))]
    if near:
        print("只对上一部分，先核实是不是同一件事：\n" + "\n".join(near))
    if missing:
        print(missing)
    if broken:
        print(unread_pages(broken))
    if not matched and not hits:
        print("搜不到不等于没有。换个说法或更短的词再找" + (f"，或看 {shown_path(root / kb_read.catalog_name(root))} 挑相关页" if root else "") + "。"
              + ("要找当时聊天怎么说的，用 find --raw 词。" if any((ROOT / "raw").glob("*/*.jsonl")) else ""))


def unread_pages(broken: list[Path]) -> str:
    names = "、".join(shown_path(path) for path in broken[:3]) + (" 等" if len(broken) > 3 else "")
    return f"注意：有 {len(broken)} 个知识页读不出来，里面的内容没有查到（{names}）。告诉本人，先修好文件再下结论。"


START_LIMIT = 9000  # Clients show only the beginning of a session-start text above 10,000 characters.


def cut_text(text: str, limit: int, page: str) -> str:
    """Shorten at a line break and say where the rest is."""
    if len(text) <= limit:
        return text
    return (text[:limit].rpartition("\n")[0] or text[:limit]) + f"\n（后面还有，看 {page}）"


def start_text() -> str:
    """Everything an assistant needs before its first reply. Reads only, and never fails half way."""
    import kb_read
    root, missing = knowledge_folder()
    broken = []
    found = list(kb_read.pages(root, broken)) if root else []
    parts = [f"开工速览（{now_str()}，只读）。文中路径都在 {ROOT} 下。"]
    if hint := setup_hint():
        parts[0] += "\n" + hint
    if root and (overview := kb_read.overview(root)):
        parts.append("【全局速览】\n" + cut_text(overview, 3000, shown_path(kb_read.overview_page(root))))
    if missing:
        parts.append(missing)
    if broken:
        parts.append(unread_pages(broken))
    try:
        cards = all_active_cards()
        # List fewer cards per group rather than lose the last group and its total.
        for caps in ((10, 10), (10, 6), (10, 3), (8, 3), (6, 3), (4, 2), (2, 1)):
            lines = [line.replace("## ", "") for line in current_lines(cards, *caps) if line]
            if len("\n".join(lines)) <= 3000:
                break
        progress = cut_text("\n".join(lines) or "（没有未结的任务卡）", 3000, rel_str(CURRENT_FILE))
    except SystemExit:
        progress = "有任务卡读不出来，先运行 python3 tools/tm.py check。"
    parts.append("【当前进展】只是记录，不代表现在授权执行\n" + progress)
    run = "python3 tools/tm.py" if Path.cwd() == ROOT else f'python3 "{ROOT.as_posix()}/tools/tm.py"'
    end = (f"【接下来】\n- 项目、进度、设备和以前的决定：先运行 {run} find 关键词 查任务卡，卡里不够再开知识页。本人的口味、经历和偏好：直接打开对应的知识页。"
           "要查几件事就分几次 find。不要自己 grep 全库，结果会被截断，也看不出哪条已经作废。"
           f"\n- 接着做某件事，或想知道一件事办到哪、还差什么：先运行 {run} brief 卡号。"
           "\n- 本轮有新的决定、进展或待办：回复前写回那张卡，写法在 AGENTS.md。"
           "\n- 搜不到不等于没有，换个词再找" + ("，再加 --raw 搜对话原文" if any((ROOT / "raw").glob("*/*.jsonl")) else "") + "。仍然没有，就说没查到。"
           "\n- 旧记录不等于现在同意，动手前要有用户当前的明确授权。")
    listed = [page for page in found if not kb_read.covered_by_cards(page)]
    if rows := kb_read.catalog(listed):
        left_out = len(kb_read.catalog(found)) - len(rows)
        heading = f"【知识库目录】在 {shown_path(root)}/ 下，先挑页再打开" + (
            f"。项目和设备另有 {left_out} 页没列，先查任务卡，不够再用 find 找" if left_out else "")
        rest = f"看 {shown_path(root / kb_read.catalog_name(root))}"
        room, shown = START_LIMIT - len("\n\n".join([*parts, heading, end])) - len(rest) - 20, 0
        while shown < len(rows) and room > len(rows[shown]):
            room -= len(rows[shown]) + 1
            shown += 1
        parts.append("\n".join([heading, *cap_lines(rows, shown, rest)]))
    return "\n\n".join([*parts, end])


def cmd_start(a: argparse.Namespace) -> None:
    text = start_text()
    if a.json:
        text = json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}, ensure_ascii=False)
    print(text)


def check_sources(text: str | None) -> None:
    """A mistyped message id would only be noticed much later, when somebody wants to read the original."""
    refs = raw_ref.extract_refs(text or "")
    if refs and any((ROOT / "raw").glob("*/*.jsonl")) and (missing := raw_ref.lookup_refs(ROOT, refs)[1]):
        print(f"本机的对话原文里没有 {'、'.join(missing)}。刚说的话要等下次导出才有。不是刚说的，就核对编号有没有抄错。")


def cmd_write(a: argparse.Namespace) -> None:
    sec = SECTION_ALIASES.get(a.section.strip().lower(), SECTION_ALIASES.get(a.section.strip()))
    if not sec:
        die(f"未知小节「{a.section}」，仅支持：摘要/用户决定/注意事项/日志（或 summary/decisions/notes/log）。成品用 out 登记。")
    who = default_actor(a.who)
    if sec == "摘要" and a.summary and not a.text and not a.file:
        a.text, a.summary = [a.summary], None  # The obvious first guess for this section.
    raw = read_input_text(a.text, a.file)
    if not raw:
        die("写入内容不能为空。正文写在小节后面，长的写进文件再用 --file。")
    content = sanitize_section_body(raw)
    refuse_mojibake(content, f"写入 {a.id} 的「{sec}」")
    refuse_secrets(content, f"写入 {a.id} 的「{sec}」")
    with repo_lock():
        # A finished card still takes a late line in its log. Everything else about it is settled.
        p, head, title_line, sections = load_card(a.id, include_archive=sec == "日志")
        old_text = p.read_text(encoding="utf-8")
        someone_elses = head.get("owner") not in (None, "", "@shared", who)
        summary_before = sections.get("摘要", "") if someone_elses and head.get("pending_review") != "yes" else ""
        if head.get("category") and "初始记录" not in sections and sec in ("摘要","用户决定"):
            sections["初始记录"]=sections["摘要"]
        if a.expect_version:
            guard_revision(a, p)
        if a.force:
            die("代更主卡请用 --authorized 注明本人授权来源并提供版本。",2)
        if (a.evidence is not None or a.mention) and sec != "日志":
            die("证据与重复提及只用于日志。",2)
        if (a.kb or a.tags is not None) and sec != "摘要":
            die("知识引用或标签请配合摘要写入。",2)
        if sec not in ("摘要","用户决定") and (a.status or a.next):
            die("状态或下一步必须随摘要或决定更新。",2)
        if (a.mention or a.when is not None) and a.evidence:
            die("重复提及与核验事实需分开记录。",2)
        if a.when is not None:
            if sec != "日志" or status_of(head) != "parked":
                die("只在搁置卡日志补充重看条件。",2)
            guard_revision(a,p)
            head["when"]=one_line(a.when,"重看条件")
        if a.mention and status_of(head) != "parked":
            die("仅搁置卡可记录重复提及。",2)
        if a.evidence is not None:
            content = "【证据 · " + one_line(a.evidence,"证据") + "】" + content
        def history(line):
            sections["日志"] = (sections.get("日志","") + f"\n- {now_str()} {who}：{line}").strip()
        direct = sec == "用户决定" and a.kind == "原话" and a.source
        if a.authorized is not None:
            if sec != "日志":
                guard_revision(a,p)
            history("授权代更 " + sec + " · " + one_line(a.authorized,"授权来源"))
        elif who != head.get("owner") and direct:
            guard_revision(a,p)
        elif not a.evidence:
            require_owner(head, who, a.id, f"写「{sec}」")
        if a.title is not None:
            guard_revision(a,p)
            if sec not in ("摘要","用户决定") or (sec=="用户决定" and (not direct or not a.summary)):
                die("改题须随摘要，或随含新摘要的原话决定一起更新。",2)
            if a.authorized is None:
                require_owner(head,who,a.id,"改题")
            title=one_line(a.title,"标题")
            refuse_mojibake(title,"标题")
            if title!=head["title"]:
                history("原题 · "+head["title"])
                head["title"]=title
                title_line="# "+title
        if a.retire:
            guard_revision(a,p)
            if not direct:
                die("撤销限制需要用户原话与来源。",2)
            available = active_decisions(sections.get("注意事项",""))
            retired = set(filter(None,head.get("retired","").split(",")))
            for n in a.retire:
                if not n.isdecimal() or n not in available or n in retired:
                    die("无此有效限制编号。",2)
                retired.add(n)
                history(f"撤销注意事项 [{n}] · {one_line(a.source,'决定来源')}")
            head["retired"] = ",".join(sorted(retired))
        if a.mention:
            head["mentions"] = str(int(head.get("mentions","1"))+1)
            content = "【再次提及】" + content
        if "⟦替代:" in content or re.search(r"(?m)^- \[\d+\] ",content):
            die("保留标记不能手写。",2)
        if (a.replaces is not None or a.kind) and sec!="用户决定":
            die("仅用户决定可标原话或替代。",2)
        if a.source is not None and sec!="用户决定":
            if sec not in ("日志","注意事项") or a.evidence is not None:
                die("普通来源配合日志或注意事项。核实证据请单用 --evidence。",2)
            content="【来源 · "+one_line(a.source,"来源")+"】"+content
        if not all(n.isdecimal() for n in a.replaces or ()):
            die("请提供要替代的决定编号。",2)
        if a.summary is not None and sec != "用户决定":
            die("--summary 只用于替代决定。", 2)
        if sec=="用户决定":
            if not a.kind or not a.source or not a.source.strip(): die("请提供 --kind 原话|转述 和 --source 来源。",2)
            one_line(a.source,"来源")
            content=f"【{a.kind} · {a.source}】{content}"
            if (a.status or a.retire or a.next or a.summary) and not direct:
                die("通过决定改变当前状态需要原话与出处。",2)
            if a.status:
                guard_revision(a,p)
                target = normalize_status(a.status)
                if target not in ("waiting","parked","active"):
                    die("通过决定只能切换等待反馈、搁置和进行中。",2)
                if target == "active" and not (a.summary and a.next and a.next.strip().lower() not in VAGUE_NEXT):
                    die("恢复任务请同时更新摘要和下一步。",2)
                change_status(head,target)
            if a.replaces:
                guard_revision(a,p)
                if not set(a.replaces) <= set(active_decisions(sections.get(sec,""))): die("目标决定已失效或不存在",2)
                content+="".join(f" ⟦替代:{n}⟧" for n in dict.fromkeys(a.replaces))
            if a.replaces or a.summary is not None or a.next is not None or a.retire or a.status:
                guard_revision(a,p)
                before = " 决定变更前摘要：" + sections["摘要"].replace("\n", " / ") + " 下一步：" + head["next"]
                if not any(line.endswith(before) for line in sections.get("日志", "").splitlines()):
                    sections["日志"] = (sections.get("日志", "") + "\n- " + now_str() + before).strip()
                if a.summary and a.next is None and status_of(head)=="parked":
                    a.next="none"
                if a.summary is not None or a.next is not None:
                    if not (a.summary and a.summary.strip() and a.next and a.next.strip()):
                        die("请同时提供 --summary 与 --next，或同时省略以暂停核对。搁置时可单给 --summary。", 2)
                    head["next"] = a.next.strip()
                    sections["摘要"] = normalize_step(sanitize_section_body(a.summary),head["next"])
                else:
                    head["pending_review"]="yes"
                    sections["摘要"]="- 现状：决定已变更，待核对摘要与注意事项。"
                    head["next"]="核对最新决定与限制后重写摘要"
        if not is_archived_path(p) and (head.get("form")=="light" or ("form" not in head and set(sections)=={"摘要"})):
            if not a.mention and not (sec=="日志" and status_of(head)=="parked" and head.get("category")):
                head["form"]="standard"
                for k in ALL_SECTIONS:
                    sections.setdefault(k,"")
        if sec=="摘要" and needs_review(head,sections) and head.get("pending_review")!="yes":
            history("复核前摘要 · "+sections["摘要"].replace("\n"," / ")+" 原步骤 · "+head["next"])
        orig_sections = dict(sections)
        if sec == "摘要":
            guard_revision(a,p)
            if status_of(head) == "parked" and a.status and normalize_status(a.status) == "active" and (a.next or "").strip().lower() in VAGUE_NEXT:
                die("从搁置恢复时需明确下一步。",2)
            review, changed = needs_review(head, sections), changed_decisions(head, sections)
            if a.next:
                head["next"] = a.next.strip()
            elif m_next := re.search(r"^- (?:Next|next|下一步)[：:]\s*(.+)$", content, re.M):
                head["next"] = m_next.group(1).strip()
            if review:
                if status_of(head)=="parked" and not a.next and (not a.status or normalize_status(a.status)=="parked"):
                    head["next"]="none"
                elif not a.next or not a.next.strip():
                    die("决定变更后请核对注意事项并同时传入 --next。", 2)
                head.pop("pending_review", None)
            if review or changed:
                head["reviewed_decisions"] = decision_digest(sections)
            sections["摘要"] = normalize_step(content,head["next"])
            if a.status:
                target = normalize_status(a.status)
                if target in ("done", "cancelled"):
                    die("请用 close 结案。", 2)
                change_status(head, target)
            if a.kb:
                head["kb"] = a.kb.strip()
            if a.tags is not None:
                head["tags"] = a.tags.strip()
        else:
            existing = sections.get(sec, "").strip()
            content = re.sub(r"\n(?=[^\n])", "\n  ", content)  # Later lines stay part of this entry.
            if sec in ("用户决定", "注意事项"):
                nums = [int(m.group(1)) for m in re.finditer(r"^- \[(\d+)\]", existing, re.M)]
                entry = f"- [{(max(nums) + 1) if nums else 1}] {now_str()} {who}：{content}"
            else:
                entry = f"- {now_str()} {who}：{content}"
            sections[sec] = (existing + "\n" + entry).strip() if existing else entry
        if a.summary and sec=="用户决定":
            head.pop("pending_review", None)
            head["reviewed_decisions"] = decision_digest(sections)
        head["updated"] = f"{now_str()} {who}"
        out = dump_card(head, title_line, sections)
        refuse_card(out, old_text, a.id)
        _, _, reparsed = parse_card(out, a.id)
        for k, v in orig_sections.items():
            if k != sec and reparsed.get(k) != v:
                die(f"写入自检失败：未修改分节「{k}」发生变化，已拒绝落盘。", 2)
        atomic_write(p, out)
        version = revision(p)
        git_commit_paths(f"write {a.id} {sec} by {who}", [p, *clean_docs(head, sections), *rebuild_indexes()], auto_push=True)
    print(f"已写入 {a.id}「{sec}」（by {who}）")
    if a.status:
        print(f"状态：{STATUS_LABELS[status_of(head)]}（{status_of(head)}）")
    if (a.summary or sec=="摘要") and (lost := left_out(summary_before, sections["摘要"])):
        print("旧摘要整段换掉了，下面这些新摘要没提到。过时的不用管，仍有效的请补回去，不然接手的人看不到：\n"
              + "".join(f"  - {part[:120]}\n" for part in lost[:20]) + (f"  （还有 {len(lost) - 20} 句）\n" if len(lost) > 20 else "")
              + f"  python3 tools/tm.py write {a.id} summary --as {shlex.quote(who)} --authorized "
              f"{shlex.quote(a.authorized or a.source)} --expect-version {version} 完整的新摘要")
    if sec=="用户决定" and not a.title and (a.replaces or a.retire):
        print("请核对标题是否含失效内容。可用 write ID summary --title 新标题 配合最新版本改题。")
    if sec=="用户决定" and needs_review(head,sections):
        print("旧动作已暂停，核对后用 write 更新摘要及下一步。")
    elif sec=="用户决定" and status_of(head)!="parked" and changed_decisions(head,sections):
        print("这条决定像是只停一部分，没有自动暂停。" + ASK_SCOPE)
    check_sources("\n".join(filter(None, (a.source, a.evidence))))


OWN_WORDS = re.compile(r"(?:本人|用户)[^。；\n]{0,12}(?:说|定|要求|明确|确认|同意|改口)|原话")


def cmd_note(a: argparse.Namespace) -> None:
    who = default_actor(a.who)
    with repo_lock():
        p, head, title_line, sections = load_card(a.id, include_archive=bool(a.ack))
        d = inbox_dir_for(a.id)
        if a.ack or a.ack_all:
            granted = require_owner(head, who, a.id, "确认留言", authorized=a.authorized)
            valid = {np.name: np for np in inbox_notes(a.id)}
            if a.ack_all: die("已停用批量确认，请逐条 --ack 文件名。",2)
            if a.ack not in valid: die("留言不存在",2)
            targets=[valid[a.ack]]
            if granted:
                old_text = p.read_text(encoding="utf-8")
                sections["日志"] = (sections.get("日志", "") + granted + f" · {a.ack}").strip()
                head["updated"] = f"{now_str()} {who}"
                text = dump_card(head, title_line, sections)
                refuse_card(text, old_text, a.id)
                atomic_write(p, text)
            for tp in targets:
                tp.unlink()
            if d.is_dir() and not any(d.iterdir()):
                d.rmdir()
            if d.parent.is_dir() and not any(d.parent.iterdir()):
                d.parent.rmdir()
            git_commit_paths(f"note ack {a.id} by {who}", [p, *targets, *clean_docs(head, sections), *rebuild_indexes()], auto_push=True)
            print(f"已清理 {a.id} 暂存留言 1 条（by {who}）")
            return

        content = read_input_text(a.text, a.file)
        if not content:
            die("留言内容不能为空。")
        final_note = f"{now_str()} {who}：{content}\n"
        refuse_mojibake(final_note, f"暂存留言 {a.id}")
        refuse_secrets(final_note, f"暂存留言 {a.id}")
        safe_who = re.sub(r"[^A-Za-z0-9_-]+", "_", who).strip("_")[:20] or "actor"
        np = d / f"{now_stamp()}-{safe_who}-{secrets.token_hex(2)}.md"
        atomic_write(np, final_note)
        version = revision(p)
        git_commit_paths(f"note {a.id} by {who}", [np, *clean_docs(head, sections), *rebuild_indexes()], auto_push=True)
    print(f"已写入 {a.id} 暂存区：{rel_str(np)}（未改动主卡，下次 brief/sync 自动置顶提示）")
    if OWN_WORDS.search(content):
        print("留言不会改变卡的状态、下一步和决定。里面要是有本人的决定（先不做、改期、换做法），不用等负责人，现在就直接写进卡里，负责人不变：\n"
              f"  python3 tools/tm.py write {a.id} decisions --as {shlex.quote(who)} --kind 原话 --source 出处 "
              f"--expect-version {version} --status parked --summary 完整的新摘要 本人原话\n"
              "新摘要会换掉整段旧的，仍有效的内容要写全。"
              "说了哪天再看的，改用 --status waiting，再加 --next 写明日期和要做什么。")


def cmd_close(a: argparse.Namespace) -> None:
    who = default_actor(a.who)
    settle_only = bool(a.settle) and not any([a.owner, a.done, a.cancel, a.status, a.next, a.summary])
    with repo_lock():
        p, head, title_line, sections = load_card(a.id, include_archive=settle_only)
        guard_revision(a,p)
        old_text = p.read_text(encoding="utf-8")
        sections["摘要"]=normalize_step(sections["摘要"],head["next"])
        already_archived = is_archived_path(p)
        if (a.owner and a.owner.strip() != head.get("owner") and status_of(head) in ("waiting","parked")
                and (a.done or a.cancel or (a.status and normalize_status(a.status) not in (status_of(head),"handoff")))):
            die("换负责人不能自动解除等待，先接手再核实。",2)
        is_claim = STATUS_ALIASES.get(head.get("status", "").lower(), "") == "handoff" and a.owner and a.owner.strip() == who
        if a.force and not (a.owner == who and not (a.done or a.cancel or a.status or a.next or a.settle)):
            die("强制改派只允许单独认领，其他更改另行核对。",2)
        granted = "" if is_claim else require_owner(head, who, a.id, "改状态或结案", force=a.force, authorized=a.authorized)
        if status_of(head)=="parked" and a.status and normalize_status(a.status)=="active" and (a.next or "").strip().lower() in VAGUE_NEXT:
            die("恢复搁置事项请明确下一步。",2)
        if a.status and (a.done or a.cancel) or (a.done and a.cancel):
            die("只可指定一种目标状态。",2)

        changes, archive_card = [], False
        if a.owner is not None and not a.owner.strip():
            die("负责人不能为空。", 2)
        if is_claim:
            resume = head.get("resume_status", "active")
            if resume not in ("waiting", "active", "parked"):
                resume = "active"
            if a.status and normalize_status(a.status) != resume:
                die("接手应保留原状态，请省略 --status，核实后另行改状态。", 2)
            if a.done or a.cancel:
                die("请先接手，核实后再结案。", 2)
            change_status(head, resume)
            changes.append("恢复" + STATUS_LABELS[resume])
        if (a.done or a.cancel or (a.status and normalize_status(a.status) in ("done","cancelled"))) and needs_review(head, sections):
            die("请先复核变更决定，更新摘要和下一步。", 2)
        if a.owner:
            changes.append(f"负责人 {head.get('owner', '-')}→{a.owner.strip()}")
            head["owner"] = a.owner.strip()
        if a.done:
            head["status"], head["next"], archive_card = "done", "none", not a.keep and not already_archived
            changes.append("已结案")
        elif a.cancel:
            head["status"], head["next"], archive_card = "cancelled", "none", not a.keep and not already_archived
            changes.append("已取消")
        elif a.status:
            st = normalize_status(a.status)
            change_status(head, st)
            changes.append(f"状态→{STATUS_LABELS.get(st, st)}")
            archive_card = st in ("done", "cancelled") and not a.keep and not already_archived
        if a.next:
            head["next"] = a.next.strip()
            changes.append("更新下一步")
        if a.settle:
            head["settle"] = normalize_settle(a.settle)
            changes.append(f"沉淀→{head['settle']}")
        if not changes:
            die("请至少指定一项变更（--done / --cancel / --status / --owner / --settle / --next）。")

        closing = not settle_only and status_of(head) in ("done", "cancelled")
        if closing:
            head.pop("resume_status", None)
            head["next"] = "none"
        if closing and inbox_notes(a.id):
            die(f"无法归档 {a.id}：暂存区还有 {len(inbox_notes(a.id))} 条未消化留言。请先核对并用 `tm.py note {a.id} --ack <文件名>` 清理。", 2)

        if head.get("form")=="light" and status_of(head)=="active" and a.status:
            head["form"]="standard"
            for k in ALL_SECTIONS:
                sections.setdefault(k,"")
        sections["日志"] = (sections.get("日志", "") + granted).strip()
        if not a.summary and changes:
            sections["日志"]=(sections.get("日志","")+f"\n- {now_str()} {who}："+"；".join(changes)).strip()
        if a.summary:
            clean_sum = sanitize_section_body(a.summary)
            refuse_mojibake(clean_sum, "结案说明")
            refuse_secrets(clean_sum, "结案说明")
            if closing:
                sections["结案结果"] = clean_sum
            existing = sections.get("日志", "").strip()
            entry = f"- {now_str()} {who}：{'；'.join(changes)} → {clean_sum}"
            sections["日志"] = (existing + "\n" + entry).strip() if existing else entry

        head["updated"] = f"{now_str()} {who}"
        out = dump_card(head, title_line, sections)
        refuse_card(out, old_text, a.id)
        parse_card(out, a.id)

        targets: list[Path] = []
        if archive_card:
            dst = TASKS_DIR / domain_of(a.id) / "archive" / dt.datetime.now(TZ).strftime("%Y") / p.name
            if not dst.resolve().is_relative_to(TASKS_DIR.resolve()) or dst.exists():
                die("归档位置异常，请检查重复卡号和路径。",2)
            atomic_write(dst, out)
            p.unlink()
            targets.extend([p, dst])
            final_path = dst
        else:
            atomic_write(p, out)
            targets.append(p)
            final_path = p
        git_commit_paths(f"close {a.id} by {who}", [*targets, *clean_docs(head, sections), *rebuild_indexes()], auto_push=True)
    print(f"已更新 {a.id}：{'，'.join(changes)}" + (f"（已归档至 {rel_str(final_path)}）" if archive_card else ""))


def dirty_files() -> list[str]:
    out, res, i = run_git("status", "--porcelain=v1", "-z", "--untracked-files=all").stdout.split("\0"), [], 0
    while i < len(out):
        e = out[i]
        i += 1
        if len(e) >= 4:
            res.append(e[3:])
            if e[0] in "RC":
                i += 1
    return res


def is_derived_index(rel: str) -> bool:
    return rel in ("INDEX.md", "tasks/ARCHIVE.md", "tasks/CURRENT.md") or bool(re.fullmatch(r"tasks/[^/]+/INDEX\.md", rel))


def is_card_file(rel: str) -> bool:
    parts = rel.split("/")
    return parts[0] == "tasks" and len(parts) > 2 and "inbox" not in parts and rel.endswith(".md") and not is_derived_index(rel)


SET_ASIDE, SPARE_MARK = "docs/sync-conflicts", ".本机原稿-"


class MergeStopped(Exception):
    """Joining the other device's changes failed. Nothing was changed locally."""


def git_raw(*args: str, data: bytes | None = None, index: str = "", ok=(0,)) -> bytes:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", **({"GIT_INDEX_FILE": index} if index else {}))
    r = subprocess.run(["git", "-C", str(ROOT), "-c", "core.quotepath=false", *args],
                       input=data, capture_output=True, timeout=60, env=env)
    if r.returncode not in ok:
        raise MergeStopped(SECRET_IN_URL.sub(r"\1***@", r.stderr.decode("utf-8", "replace").strip())[:400])
    return r.stdout


def merge_commits(mine: str, theirs: str) -> tuple[str, list[str]]:
    """Join two histories without touching the working files. Returns the new commit and what to tell the user."""
    import kb_merge, kb_sync
    said, stamp = [], now_stamp()
    knowledge = knowledge_folder()[0]
    folder = rel_str(knowledge) + "/" if knowledge and knowledge.is_relative_to(ROOT) else ""
    catalog = rel_str(page) if folder and (page := kb_sync.catalog_page(knowledge)) else ""
    base = git_raw("merge-base", mine, theirs, ok=(0, 1)).decode().split()
    if not base:
        raise MergeStopped("本机和远端没有共同的历史，可能连错了仓库")

    def cards(rev):
        """Card id -> (path, blob) at one version."""
        found = {}
        for line in git_raw("ls-tree", "-r", "-z", rev, "--", "tasks").decode("utf-8", "replace").split("\0"):
            if line and is_card_file(rel := line.split("\t", 1)[1]):
                found[Path(rel).stem] = (rel, line.split()[2])
        return found

    with tempfile.TemporaryDirectory(prefix="contextseed-merge-") as tmp:
        git = lambda *args, **kw: git_raw(*args, index=str(Path(tmp) / "index"), **kw)
        read = lambda sha: git_raw("cat-file", "blob", sha)
        git("read-tree", "-i", "-m", "--aggressive", base[0], mine, theirs)
        old, ours, upstream = cards(base[0]), cards(mine), cards(theirs)
        placed = {tid: rel for side in (ours, upstream) for tid, (rel, _) in side.items()}

        def put(rel, content, mode="100644"):
            sha = git("hash-object", "-w", "--stdin", data=content).decode().strip()
            git("update-index", "--add", "--cacheinfo", f"{mode},{sha},{rel}")

        def set_aside(rel, content, why, whose="本机"):
            """Keep the version that is not used where the user and the card's owner can both find it."""
            copy = f"{SET_ASIDE}/{stamp}/{rel}"
            put(copy, content)
            said.append(f"{rel}：{why}。{whose}那份没有用，存到 {copy}")
            card = next((part for part in Path(rel).with_suffix("").parts if part in placed), "")
            if not card:
                hits = git("grep", "--cached", "-l", "-z", "-F", "-e", "=" + rel, "-e", f"- {rel}｜", "--", "tasks", ok=(0, 1)).decode("utf-8", "replace")
                card = next((Path(hit).stem for hit in hits.split("\0") if hit and is_card_file(hit)), "")
            if card in placed and "/archive/" not in placed[card]:
                note = f"{now_str()} 同步：{rel} {why}。{whose}那份没有用，存在 {copy}。请核对、合并，然后删掉它。\n"
                put(f"tasks/{card.split('-', 1)[0]}/inbox/{card}/{now_stamp()}-sync-{secrets.token_hex(2)}.md", note.encode())

        for tid in sorted(ours.keys() & upstream.keys()):
            if ours[tid] == upstream[tid] or old.get(tid) in (ours[tid], upstream[tid]):
                continue
            versions = [read(side[tid][1]) if tid in side else None for side in (old, ours, upstream)]
            for side in (ours, upstream):
                git("update-index", "--force-remove", "--", side[tid][0])
            parsed = []
            for content in versions:
                try:
                    parsed.append(parse_card(content.decode("utf-8"), tid) if content else None)
                except ValueError:
                    parsed.append(None)
            if not (parsed[1] and parsed[2]):
                use, spare = (1, 2) if parsed[1] else (2, 1)
                placed[tid] = (ours, upstream)[use - 1][tid][0]
                put(placed[tid], versions[use])
                set_aside((ours, upstream)[spare - 1][tid][0], versions[spare], "有一份格式读不出来，没有合并", ("本机", "另一台设备")[spare - 1])
                continue
            card, reasons = card_merge.merge_card(*parsed, now_str())
            paths = sorted((side[tid][0] for side in (upstream, ours)), key=lambda rel: ("/archive/" in rel) != card_merge.closed(card[0]))
            placed[tid] = paths[0]
            if "/archive/" in paths[0] and not card_merge.closed(card[0]):
                placed[tid] = rel_str(active_card_path(tid))
            put(placed[tid], dump_card(*card).encode())
            said.append(f"{tid}：" + ("、".join(reasons) + "，旧动作已暂停，请核对" if reasons else "两台设备都有改动，已自动合并"))

        unmerged = {}
        for line in git("ls-files", "-u", "-z").decode("utf-8", "replace").split("\0"):
            if line:
                meta, rel = line.split("\t", 1)
                mode, sha, stage = meta.split()
                unmerged.setdefault(rel, {})[stage] = (mode, sha)
        for rel, found in sorted(unmerged.items()):
            before, local, remote = (found.get(n) for n in "123")
            derived = is_derived_index(rel) or rel == catalog
            if derived or not (local and remote):
                mode, sha = remote or local
                put(rel, read(sha), mode)
                if not derived:
                    said.append(f"{rel}：一台设备删了，另一台还在改，已保留")
                continue
            a, b, c = read(local[1]), read(remote[1]), read(before[1]) if before else b""
            mine_text, options = a, []
            try:
                if rel.startswith("raw/") and rel.endswith(".jsonl"):
                    put(rel, card_merge.merge_records(a.decode(), b.decode()).encode())
                    continue
                if rel == "raw/cursors.json":
                    merged = card_merge.merge_json(json.loads(a), json.loads(b))
                    put(rel, (json.dumps(merged, ensure_ascii=False, indent=2) + "\n").encode())
                    continue
                if folder and rel.startswith(folder):
                    name = rel.removeprefix(folder)
                    if name in kb_merge.RECORDS:
                        put(rel, kb_merge.merge_records(name, c, a, b, now_str()))
                        if name == kb_merge.LEDGER:
                            said.append(f"{rel}：两台设备都有新记录，已接在一起。运行 python3 tools/context.py sync 刷新档案页")
                        continue
                    if name in kb_merge.CHANGELOGS:
                        options = ["--union"]
                    else:
                        mine_text, c = kb_merge.align(name, a, b), kb_merge.align(name, c, b) if c else c
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
            names = [str(Path(tmp) / name) for name in ("local", "base", "remote")]
            for name, content in zip(names, (mine_text, c, b)):
                Path(name).write_bytes(content)
            merged = subprocess.run(["git", "merge-file", "-p", *options, *names], capture_output=True, timeout=60)
            put(rel, b if merged.returncode else merged.stdout, remote[0])
            if merged.returncode:
                set_aside(rel, a, "两台设备改了同一处")
        tree = git("write-tree").decode().strip()
    return git_raw("commit-tree", tree, "-p", mine, "-p", theirs, "-m", "sync merge").decode().strip(), said


def catch_up(remote: str, branch: str) -> str | None:
    """Bring in the other devices' commits. Returns an error, or None. Unsaved local edits are never touched."""
    if not re.fullmatch(r"\S+", branch):
        return "分支名不可用"
    try:
        ls = run_git("ls-remote", "--exit-code", "--heads", remote, branch, net=True)
        if ls.returncode == 2:
            return None
        tracking = f"refs/remotes/{remote}/{branch}"
        got = ls if ls.returncode else run_git("fetch", "--no-tags", remote, f"+refs/heads/{branch}:{tracking}", net=True)
    except subprocess.TimeoutExpired:
        return f"连不上远端 {remote}：超时"
    if got.returncode != 0:
        return f"连不上远端 {remote}：{clean_git_err(got)}"
    mine, theirs = (run_git("rev-parse", rev).stdout.strip() for rev in ("HEAD", tracking))
    behind = run_git("merge-base", "--is-ancestor", theirs, mine).returncode != 0
    if not behind:
        return None
    try:
        ahead = run_git("merge-base", "--is-ancestor", mine, theirs).returncode != 0
        target, said = merge_commits(mine, theirs) if ahead else (theirs, [])
    except (MergeStopped, subprocess.TimeoutExpired, OSError) as exc:
        return f"和远端合并失败，本机提交没有变：{exc}"
    # Git overwrites ignored files without asking, so a different local copy steps aside first.
    for rel in run_git("diff", "--diff-filter=A", "--no-renames", "--name-only", "-z", mine, target).stdout.split("\0"):
        fp = ROOT / rel
        if rel and fp.is_file() and run_git("check-ignore", "-q", "--", rel).returncode == 0 \
                and fp.read_bytes() != git_raw("cat-file", "blob", f"{target}:{rel}"):
            spare = fp.with_name(f"{fp.stem}{SPARE_MARK}{now_stamp()}{fp.suffix}")
            fp.rename(spare)
            said.append(f"{rel}：本机原来有一份不同的，改名为 {spare.name}")
    moved = run_git("reset", "--keep", target, net=True)
    if moved.returncode != 0:
        changed = set(run_git("diff", "--name-only", "-z", mine, target).stdout.split("\0"))
        blocked = [f for f in dirty_files() if f in changed]
        sent = ahead and run_git("push", remote, f"{target}:refs/heads/{branch}", net=True).returncode == 0
        return ("本机的卡已经推送，但" if sent else "") + "远端的新内容还没落到本机，这些文件本机有没提交的改动：" + (
            "、".join(blocked[:10]) or clean_git_err(moved)) + "。提交（sync --commit 文件）或还原后再同步一次"
    if said:
        print("和另一台设备合并：\n  " + "\n  ".join(said))
    return None


def print_unread_alerts(actor_filter: str | None) -> None:
    alerts = [
        f"  - {h['id']}（{len(notes)} 条未读，负责人={h.get('owner', '-')}）→ python3 tools/tm.py brief {h['id']}"
        for _, h, _, _ in all_active_cards()
        if (not actor_filter or h.get("owner") == actor_filter) and CARD_ID_RE.match(h.get("id", "")) and (notes := inbox_notes(h["id"]))
    ]
    if alerts:
        print(f"未读蜂群留言提醒{f'（{actor_filter} 名下）' if actor_filter else ''}：\n" + "\n".join(alerts))
    for p, h, _, _ in all_archived_cards():
        if CARD_ID_RE.match(h.get("id", "")) and (notes := inbox_notes(h["id"])):
            print(f"{h['id']} 已归档，但还有 {len(notes)} 条没读的留言：{rel_str(notes[0].parent)}/。读完用 note {h['id']} --ack 文件名 清理。")


def cmd_sync(a: argparse.Namespace) -> None:
    if hint := setup_hint():
        print("提示：" + hint, file=sys.stderr)
    # The push lock always comes first, as in push_committed(), so the two can never wait for each other.
    with file_lock(PUSH_LOCK, PUSH_WAIT), repo_lock():
        verify_entry_mirrors()
        if a.commit:
            who, paths = default_actor(a.who), []
            for raw in a.commit:
                fp = ((ROOT / raw) if not Path(raw).is_absolute() else Path(raw)).resolve()
                try:
                    fp.relative_to(ROOT)
                except ValueError:
                    die(f"拒绝提交仓库外路径：{raw}", 2)
                files = [c for c in sorted(fp.rglob("*")) if ".git" not in c.parts and c.is_file()] if fp.is_dir() else ([fp] if fp.is_file() else [])
                for f in files:
                    if reason := held_back(f.read_text(encoding="utf-8", errors="replace")):
                        die(f"{rel_str(f)} {reason}，已拒绝提交。", 2)
                paths.append(fp)
            git_commit_paths(f"manual sync commit by {who}", paths)

        idx_paths, mirrors = rebuild_indexes(), sync_entry_mirrors()
        if in_git_repo():
            git_commit_paths("sync rebuild indexes and mirrors", [*idx_paths, *mirrors])
        if not in_git_repo():
            print("sync（仅本机模式）：已重建三级索引与入口镜像。")
            print_unread_alerts(a.who)
            return

        held: list[str] = []
        ro_hint = "\n提示：仍可用 brief / find 了解现状，本机内容可能不是最新。不要强推。"
        rebuild_catalog()
        for what, (paths, stay) in (("documents", loose_docs()), ("knowledge", changed_knowledge())):
            held += stay
            if paths:
                git_commit_paths("sync " + what, paths)
        if left := [rel for rel in dirty_files() if rel not in held]:
            print("这些文件没有同步（不在 docs/ 里，也没登记在卡上）：" + "、".join(left[:5]) + (f" 等 {len(left)} 个" if len(left) > 5 else ""))
        branch = run_git("symbolic-ref", "-q", "--short", "HEAD").stdout.strip()
        if not branch:
            die("当前处于 detached HEAD，无法 sync。" + ro_hint, 4)
        # 统一只同步 origin，避免分支跟踪其他远端时误推错库
        remote = "origin"
        if run_git("remote", "get-url", remote).returncode != 0:
            print(f"sync（无远端仓库）：本地索引与入口镜像已是最新（分支 {branch}）。")
            print_unread_alerts(a.who)
            return

        if err := catch_up(remote, branch):
            die(err + ro_hint, 4)
        git_commit_paths("sync rebuild after pull", [*rebuild_indexes(), *sync_entry_mirrors(), *rebuild_catalog()])

        for attempt in (1, 2):
            p_r = run_git("push", remote, f"HEAD:refs/heads/{branch}", net=True)
            if p_r.returncode == 0:
                short = run_git("rev-parse", "--short", "HEAD").stdout.strip()
                print(f"sync 完成：已与 {remote}/{branch} 同步（{short}）")
                print_unread_alerts(a.who)
                return
            if attempt == 2:
                die(f"推送仍被拒绝（未强推，本地提交安全）：{clean_git_err(p_r)}" + ro_hint, 4)
            if err := catch_up(remote, branch):
                die(err + ro_hint, 4)
            git_commit_paths("sync rebuild after retry pull", [*rebuild_indexes(), *sync_entry_mirrors(), *rebuild_catalog()])


def kb_index(root):
    root=Path(root).resolve()
    if not root.is_dir(): die("知识库目录不存在",2)
    result={}
    for page in sorted(root.rglob("*.md")):
        if not page.resolve().is_relative_to(root): continue
        front=page.read_text(encoding="utf-8-sig").split("---",2)
        if len(front)!=3 or front[0].strip(): continue
        match=re.search(r"(?m)^id:[ \t]*([A-Za-z0-9._-]+)[ \t]*$", front[1])
        if match:
            key=match[1]
            if key in result: die("知识 ID 重复："+key,2)
            result[key]=page.relative_to(root)
    return result

def protect_origin():
    if in_git_repo():
        remotes=run_git("remote","get-url","--push","--all","origin").stdout.lower().splitlines()
        if any(re.search(r"github[.]com[:/][^/]+/(?:agent-work|contextseed)(?:\.git)?/?$",remote.strip()) for remote in remotes):
            die("请先通过 setup.py --detach-origin 断开模板仓库，或切换至自己的私有仓库。",2)


def required_file_status(name):
    # 仅核对显式声明的库内依赖，不探测外部主机或库外路径。
    path = Path(name)
    if not name or path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name:
        return "未核实"
    try:
        target = ROOT
        for part in path.parts:
            target = target / part
            if target.is_symlink():
                return "未核实"
        import stat
        return "存在" if stat.S_ISREG(target.stat().st_mode) else "缺失"
    except (FileNotFoundError, NotADirectoryError):
        return "缺失"
    except (OSError, ValueError):
        return "未核实"


def cmd_check(a: argparse.Namespace) -> None:
    history, review, completed, reverse, idle = [], [], set(), set(), []
    errors, warnings, active_titles, today = list(conflicts(card_locations()).values()), [], [], dt.datetime.now(TZ).date()
    unsaved = set(dirty_files()) if in_git_repo() else set()
    for p, text in card_texts(open_paths):
        domain = p.relative_to(TASKS_DIR).parts[0]
        if hits := scan_secrets(text):
            errors.append(f"{rel_str(p)}: 命中疑似敏感信息（{'、'.join(hits)}）")
        try:
            head, _, sections = parse_card(text, rel_str(p))
        except ValueError as e:
            errors.append(str(e))
            continue
        tid = head.get("id", "")
        if tid != p.stem:
            errors.append(f"{rel_str(p)}: 头部 id({tid}) 与文件名({p.stem})不一致")
        elif tid.split("-", 1)[0] != domain:
            errors.append(f"{rel_str(p)}: 卡号领域前缀与文件夹({domain})不一致")
        if head.get("status","").lower() not in STATUS_ALIASES:
            errors.append(f"{rel_str(p)}: 无效状态")
        for kind, raw in card_docs(head).items():
            if not (fp := doc_path(raw)) or not fp.is_file():
                warnings.append(f"{rel_str(p)}: 登记的文档在本机找不到 {raw}")
            elif raw.startswith("bots/") and not stays_here(raw, fp) and not trackable_docs([fp]):
                warnings.append(f"{rel_str(p)}: 文档还没进 Git，其他设备看不到 {raw}（再运行一次 doc {tid} {DOC_KINDS[kind]} 就会带上）")
        for raw, (_, state, _) in output_rows(sections).items():
            if output_missing(raw, state):
                warnings.append(f"{rel_str(p)}: 登记的成品在本机找不到 {raw}")
        for raw in card_files(head, sections):
            if hits := scan_secrets(doc_text(raw)):
                errors.append(f"{raw}: 命中疑似敏感信息（{'、'.join(hits)}）")
            elif raw in unsaved:
                warnings.append(f"{rel_str(p)}: 文件改了还没提交 {raw}（再写一次这张卡，或运行 sync）")
        if needs_review(head, sections) and status_of(head)!="parked":
            warnings.append(f"{rel_str(p)}: 决定变更未复核，暂停旧动作")
        if not sections.get("摘要", "").strip():
            errors.append(f"{rel_str(p)}: 缺少「## 摘要」或内容为空")
        if any(v.strip()!=head.get("next") for v in STEP.findall(sections.get("摘要",""))):
            errors.append(f"{rel_str(p)}: 下一步冲突")
        current = "\n".join([head.get("next", ""), head.get("title", "")] +
            [body for key, body in sections.items()
             if key not in {"迁移前原件", "日志", "用户决定", "初始记录"}])
        if LEGACY_PATH_RE.search(current):
            warnings.append(f"{rel_str(p)}: 当前引用含过期路径前缀")
        elif LEGACY_PATH_RE.search(text):
            history.append(tid)
        for line in current.splitlines():
            if line.startswith("必要文件："):
                result = required_file_status(line.partition("：")[2].strip())
                if result != "存在":
                    (errors if result == "缺失" else warnings).append(f"{rel_str(p)}: 必要文件{result}")
        if a.review and status_of(head) in ACTIVE_STATUSES:
            refs = set(CARD_REF_RE.findall(current))
            refs.add(head.get("related",""))
            review.append((tid, refs, status_of(head)))
        if STATUS_ALIASES.get(head.get("status", "").lower(), "") in ACTIVE_STATUSES:
            u = parse_date(head.get("updated", ""))
            if u and 7 < (today - u).days <= 14 and status_of(head) != "waiting":
                idle.append((-(today - u).days, tid))
            if u and (today - u).days > 14:
                warnings.append(f"{rel_str(p)}: 已超过 {(today - u).days} 天未更新")
            if head.get("next", "").strip().lower() in VAGUE_NEXT or head.get("next", "").strip() in VAGUE_NEXT:
                warnings.append(f"{rel_str(p)}: 下一步写得含糊（{head.get('next', '') or '空'}）")
            active_titles.append((tid, head.get("title", "")))
        if CARD_ID_RE.match(tid) and (notes := inbox_notes(tid)):
            for np in notes:
                if nhits := scan_secrets(np.read_text(encoding="utf-8", errors="replace")):
                    errors.append(f"{rel_str(np)}: 命中疑似敏感信息（{'、'.join(nhits)}）")
            warnings.append(f"{rel_str(p)}: 暂存区有 {len(notes)} 条未消化留言")

    for p, text in card_texts(archived_paths):
        if hits := scan_secrets(text):
            errors.append(f"{rel_str(p)}: 命中疑似敏感信息（{'、'.join(hits)}）")
        try:
            head,_,sections=parse_card(text, rel_str(p))
            if status_of(head) == "done" and head.get("id") == p.stem:
                completed.add(p.stem)
                reverse.add(head.get("related",""))
            if head.get("id")!=p.stem or not CARD_ID_RE.fullmatch(p.stem):
                errors.append(f"{rel_str(p)}: 归档卡编号与路径不一致")
            if head.get("status","").lower() not in STATUS_ALIASES or status_of(head) not in ("done","cancelled"):
                errors.append(f"{rel_str(p)}: 归档卡状态有误")
            if not sections.get("摘要","").strip():
                errors.append(f"{rel_str(p)}: 归档缺摘要")
        except ValueError as e:
            errors.append(str(e))

    for i in range(len(active_titles)):
        for j in range(i + 1, len(active_titles)):
            s1, s2 = set(re.findall(r"[\w\u4e00-\u9fff]{2,}", active_titles[i][1].lower())), set(re.findall(r"[\w\u4e00-\u9fff]{2,}", active_titles[j][1].lower()))
            if s1 and s2 and len(s1 & s2) / min(len(s1), len(s2)) >= 0.7:
                warnings.append(f"相近活跃标题：{active_titles[i][0]} 与 {active_titles[j][0]}，建议确认是否重复开卡")

    if a.kb_root:
        pages=kb_index(a.kb_root)
        for path in sorted((ROOT/"tasks").rglob("*.md")):
            if path in (ARCHIVE_INDEX, CURRENT_FILE, ARCHIVE_DIR / "INDEX.md") or path.name=="INDEX.md" or "inbox" in path.relative_to(ROOT).parts: continue
            h,_,_=parse_card(path.read_text(encoding="utf-8"),rel_str(path))
            key=h.get("kb","none")
            if key and key!="none":
                if key not in pages: errors.append(f"{rel_str(path)}: 未找到知识 ID {key}")
                else: print(f"{h['id']} → {pages[key]}")
    print("巡检仅核对现有文件，是否漏记请对照本轮原话。知识整理用 tools/context.py collect。")
    print(f"只读巡检完成：{len(errors)} 错误，{len(warnings)} 警告")
    for e in errors:
        print(f"  [错] {e}")
    for w in warnings:
        print(f"  [警] {w}")
    if history:
        print(f"  [历史] 仅历史引用旧路径 {len(history)} 张：" + "、".join(history))
    if idle:
        shown = "、".join(f"{tid}（{-days} 天）" for days, tid in sorted(idle)[:5])
        print(f"  [提醒] 疑似超期未动的活跃卡 {len(idle)} 张（超过 7 天）：{shown}{' 等' if len(idle) > 5 else ''}。"
              "请负责人或本人确认是继续、搁置还是结案，巡检不会自动改卡。")
    for tid, related, state in review:
        if related & completed or tid in reverse:
            print(f"  [复核] {tid} 关联卡已完成，核对本卡剩余目标")
        elif state == "waiting":
            print(f"  [复核] {tid} 核对等待对象及承诺，未回复不等于放弃")
    if errors or (a.strict and warnings):
        sys.exit(1)


def nonnegative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("请输入非负整数。")
    return number


def cmd_stale(a: argparse.Namespace) -> None:
    """Suggest review of silent or structurally stale open tasks."""
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from kb_locale import resolve_locale, t

    collisions = conflicts(card_locations())
    if collisions:
        die("请先核对同号任务：" + "、".join(sorted(collisions)), 2)
    lang = settings().get("language", "简体中文")
    chinese = resolve_locale(lang) == "zh"
    today = dt.datetime.now(TZ).date()
    thresholds = {"active": a.active_days, "waiting": a.waiting_days}
    completed = {p.stem for p, head, _, _ in all_archived_cards()
                 if head.get("id") == p.stem and status_of(head) == "done"}
    result = []
    for path, head, _, _ in all_active_cards():
        status = STATUS_ALIASES.get(head.get("status", "").strip().lower())
        if status not in thresholds:
            continue
        date = parse_date(head.get("updated", ""))
        days = (today - date).days if date is not None else None
        related = head.get("related")
        related_done = next((tid for tid in CARD_REF_RE.findall(related or "") if tid in completed), None)
        reasons = []
        if days is not None and days > thresholds[status]:
            reasons.append("silent")
        if related_done:
            reasons.append("related_done")
        if reasons:
            result.append({
                "id": head.get("id", path.stem), "title": head.get("title", ""),
                "status": status, "updated": head.get("updated", ""), "days": days,
                "related": related_done or related, "reasons": reasons,
            })
    result.sort(key=lambda item: (
        item["days"] is None, parse_ts_key(item["updated"]), item["id"],
    ))
    items, deferred = result[:a.limit], max(0, len(result) - a.limit)
    if a.json:
        print(json.dumps({"items": items, "deferred_count": deferred}, ensure_ascii=False))
        return

    print(t("stale_header", lang))
    if not result:
        print(t("stale_empty", lang))
        return
    for item in items:
        reasons = []
        if "silent" in item["reasons"]:
            days = item["days"]
            reasons.append(f"{days} 天未更新" if chinese else f"{days} days without updates")
        if "related_done" in item["reasons"]:
            related = item["related"]
            reasons.append(f"关联卡 {related} 已完成归档" if chinese else f"Related task {related} was archived as done")
        print(f"- {item['id']} · {item['title']} · " + " · ".join(reasons))
    if deferred:
        print(t("stale_more_hint", lang, count=deferred))
    if items:
        print(t("stale_choices", lang))


def app_version() -> str:
    vf = Path(__file__).resolve().parent.parent / "VERSION"
    try:
        ver = vf.read_text(encoding="utf-8").strip()
    except OSError:
        ver = ""
    return f"ContextSeed {ver or '2.2.0-rc.1'}"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tm.py", description="极简任务记忆工具（9 条日常命令，另有只读的 start 和 check）。", epilog="追加进展用 write ID log 正文。用 python3 tools/tm.py <子命令> -h 查看参数与示例。")
    p.add_argument("--version",action="version",version=app_version())
    sp = p.add_subparsers(dest="cmd", required=True)

    s = sp.add_parser("start", help="开工先看：全局速览、当前进展和知识库目录（只读）", epilog="示例：python3 tools/tm.py start")
    s.add_argument("--json", action="store_true", help="给客户端的开对话钩子用，内容相同")
    s.set_defaults(fn=cmd_start)

    s = sp.add_parser("new", help="开新卡（--light 建自然生长轻卡）", epilog="示例：python3 tools/tm.py new --domain net --slug router-dns --title '排查 DNS' --owner 运维示例 --next '验证 DoH'")
    s.add_argument("--id")
    s.add_argument("--domain")
    s.add_argument("--slug")
    s.add_argument("--title",help="灵感或以后待办省略时由原句生成")
    s.add_argument("--as",dest="who",help="实际建卡人，未配置默认署名时使用")
    s.add_argument("--owner",help="共享对话通常省略，仅指定固定负责人时填写")
    s.add_argument("--status",help="初始状态 active、waiting（等回复）、parked（暂停或搁置）")
    s.add_argument("--next", default="待定")
    s.add_argument("--kb", default="none")
    s.add_argument("--tags", default="")
    s.add_argument("--summary")
    s.add_argument("--light", action="store_true")
    group=s.add_mutually_exclusive_group()
    group.add_argument("--idea",help="一句灵感，默认搁置，不授权执行")
    group.add_argument("--todo",help="以后要做的事，默认搁置")
    s.add_argument("--related",help="已存在的关联卡号")
    s.add_argument("--source",help="原始出处或提及位置")
    s.add_argument("--when",help="重看条件，空格分隔的关键词须全部命中")
    s.set_defaults(fn=cmd_new)

    s = sp.add_parser("brief", help="读接手包（置顶未读蜂群留言 + 摘要 + 用户决定 + 注意事项 + 日志行数）", epilog="示例：python3 tools/tm.py brief net-20261210-openclaw")
    s.add_argument("id")
    s.add_argument("--full",action="store_true")
    s.add_argument("--log",type=int,default=0)
    s.set_defaults(fn=cmd_brief)

    s = sp.add_parser("trace", help="只读回查任务卡引用的原文，或按锚点反查任务卡和知识定稿")
    source = s.add_mutually_exclusive_group(required=True)
    source.add_argument("id", nargs="?", metavar="CARD_ID")
    source.add_argument("--ref", metavar="ANCHOR_ID")
    s.add_argument("--context", type=trace_context_size, default=2, metavar="N",
                   help=f"同线程前后各读 N 条（默认 2，0 仅看命中，最大 {TRACE_CONTEXT_MAX}）")
    s.add_argument("--full", action="store_true", help="一张卡的原文再长也全部展开")
    s.set_defaults(fn=cmd_trace)

    s = sp.add_parser("find", aliases=["list"], help="按关键词搜任务卡和知识库，不带词则列出待跟进事项（支持 --domain / --owner / --tag / --all）", epilog="示例：python3 tools/tm.py find --domain net openclaw")
    s.add_argument("terms", nargs="*", help="要找的词，写几个就要几个都出现")
    s.add_argument("--domain")
    s.add_argument("--owner")
    s.add_argument("--tag")
    s.add_argument("--all", action="store_true")
    s.add_argument("--parked", action="store_true",help="只看搁置，按提及次数排序")
    s.add_argument("--opportunity",help="用一条资讯匹配搁置条件，只读且不自动执行")
    s.add_argument("--full", action="store_true", help="命中多少张卡就详细列多少张，不截断")
    s.add_argument("--raw", action="store_true", help="改为搜对话原文，本人说的排在前面")
    s.set_defaults(fn=cmd_find)

    s = sp.add_parser("write", help="写卡（默认校验负责人；用户决定/注意事项/日志只追加；摘要只替换摘要节）", formatter_class=argparse.RawDescriptionHelpFormatter,
                      epilog="示例：python3 tools/tm.py write net-20261210-openclaw 用户决定 --kind 原话 --source demo --as 运维示例 '\"保留\"'\n"
                             "本人说先不做、改期或换做法，卡归别人负责也这样直接写，负责人不变：\n"
                             "  python3 tools/tm.py write net-20261210-openclaw 用户决定 --kind 原话 --source demo --as 协作示例 --expect-version VERSION --status parked --summary '已暂停，等本人通知' '\"先不做了\"'")
    s.add_argument("id")
    s.add_argument("section", help="摘要 / 用户决定 / 注意事项 / 日志（亦接受英文）")
    s.add_argument("text", nargs="*")
    s.add_argument("--file", help="从 UTF-8 文件读取正文（Windows 多行推荐）")
    s.add_argument("--title",help="随摘要或含摘要的决定改题，保留原题。需要版本与修改权")
    s.add_argument("--as", dest="who")
    s.add_argument("--next")
    s.add_argument("--status",help="暂停即 parked（搁置），等回复用 waiting。恢复 active 须有授权和下一步")
    s.add_argument("--kb")
    s.add_argument("--tags")
    s.add_argument("--force", action="store_true",help=argparse.SUPPRESS)
    s.add_argument("--expect-version")
    s.add_argument("--replaces",action="append",help="被替代的有效决定编号，可重复，须带版本")
    s.add_argument("--summary", help="原话决定与 --next 一起提交已核对摘要，搁置可免 --next。会换掉整段旧摘要，仍有效的内容要写全")
    s.add_argument("--source",help="决定必填，注意事项和日志可选。跨岗核实用 --evidence")
    s.add_argument("--kind", choices=["原话","转述"])
    s.add_argument("--when",help="补充搁置重看条件，多个关键词用空格分隔，需版本")
    s.add_argument("--mention", action="store_true",help="配合 log 记录重复提及，不恢复执行")
    s.add_argument("--evidence", help="配合 log 提供已核实进展的出处")
    s.add_argument("--authorized", help="本人明确授权代更的出处，需配合版本")
    s.add_argument("--retire",action="append",help="配合有来源的原话，撤销指定注意事项编号，可重复")
    s.set_defaults(fn=cmd_write)

    s = sp.add_parser("doc", help="找或建这张卡的长文档，每类只留一份", epilog="示例：python3 tools/tm.py doc net-20261210-openclaw 调研")
    s.add_argument("id")
    s.add_argument("kind", nargs="?", help=DOC_CHOICES + "。拿不准就放记录，省略则列出已有文档")
    s.add_argument("--file", help="登记已有的 .md，或指定新文档的位置（默认 docs/卡号/）")
    s.add_argument("--as", dest="who")
    s.set_defaults(fn=cmd_doc)

    s = sp.add_parser("out", help="登记交付的成品：文字文件随库同步，大文件、图片、视频和网址只记位置", epilog="示例：python3 tools/tm.py out net-20261210-openclaw bots/运维/巡检报告.md --note 巡检报告")
    s.add_argument("id")
    s.add_argument("path", nargs="?", help="文件、文件夹或网址，省略则列出已登记的")
    s.add_argument("--note", help="一句话说明这是什么")
    s.add_argument("--private", action="store_true", help="只留在这台设备，不进 Git")
    s.add_argument("--remove", action="store_true", help="取消登记，不删文件")
    s.add_argument("--as", dest="who")
    s.set_defaults(fn=cmd_out)

    s = sp.add_parser("note", help="给别人负责的卡留建议或疑点（不改卡的状态和决定），或 --ack 清理",
                      description="给别人负责的卡留建议或疑点。留言不会改变卡的状态、下一步和决定。本人的决定不要留言，用 write ID 用户决定 直接写进卡里。",
                      epilog="示例：python3 tools/tm.py note net-20261210-openclaw --as 协作示例 '建议升级前先备份'")
    s.add_argument("id")
    s.add_argument("text", nargs="*")
    s.add_argument("--file")
    s.add_argument("--as", dest="who")
    s.add_argument("--ack")
    s.add_argument("--ack-all", action="store_true",help=argparse.SUPPRESS)
    s.add_argument("--force", action="store_true",help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_note)

    s = sp.add_parser("close", help="改状态 / 换负责人 / 结案归档 / 标待沉淀（支持已归档卡纯 --settle）", epilog="示例：python3 tools/tm.py close net-20261210-openclaw --expect-version VERSION --as 运维示例 --done --settle pending")
    s.add_argument("id")
    s.add_argument("--as", dest="who")
    s.add_argument("--owner")
    s.add_argument("--status",help="暂停即 parked（搁置），等回复用 waiting。恢复 active 须有授权和下一步")
    s.add_argument("--next")
    s.add_argument("--done", action="store_true")
    s.add_argument("--cancel", action="store_true")
    s.add_argument("--keep", action="store_true")
    s.add_argument("--force", action="store_true")
    s.add_argument("--settle")
    s.add_argument("--summary")
    s.add_argument("--expect-version",required=True)
    s.set_defaults(fn=cmd_close)

    s = sp.add_parser("sync", help="多端同步 origin（提交文档 → 合并另一台设备的改动 → 重建索引 → 推送 → 提示未读留言）")
    s.add_argument("--as", dest="who")
    s.add_argument("--commit", nargs="+")
    s.set_defaults(fn=cmd_sync)

    s = sp.add_parser("check", help="只读巡检")
    s.add_argument("--review", action="store_true", help="列出等待与关联完成复核候选，不改变状态")
    s.add_argument("--strict", action="store_true")
    s.add_argument("--kb-root",help="按知识页 id 校验活跃和归档任务的 kb 引用")
    s.set_defaults(fn=cmd_check)

    s = sp.add_parser("stale", help="只读复核静默事项和关联卡已完成的事项")
    s.add_argument("--active-days", type=nonnegative_int, default=14)
    s.add_argument("--waiting-days", type=nonnegative_int, default=14)
    s.add_argument("--limit", type=nonnegative_int, default=5)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_stale)

    for name in ("doc", "out", "note", "close"):
        sp.choices[name].add_argument("--authorized", help="别人负责的卡：本人这次明确要求做的，写上原话或出处")
    return p


def normalize_argv(argv: list[str]) -> list[str]:
    if argv[:1] == ["log"]:  # What most assistants try first.
        argv = ["write", *argv[1:2], "log", *argv[2:]]
    elif argv[:1] == ["done"]:
        argv = ["close", *argv[1:], *([] if any(x in ("-h", "--help") for x in argv) else ["--done"])]
    if not argv or argv[0] not in ("write", "note") or any(x in ("-h", "--help") for x in argv):
        return argv
    val_opts = {"--title","--when","--authorized","--retire","--evidence","--summary","--expect-version","--replaces","--kind","--source","--as", "--next", "--status", "--kb", "--tags", "--file"} if argv[0] == "write" else {"--as", "--ack", "--file", "--authorized"}
    flag_opts = {"--force","--mention"} if argv[0] == "write" else {"--ack-all", "--force"}
    opts, pos, i = [], [], 1
    while i < len(argv):
        tok = argv[i]
        if tok == "--":
            pos.extend(argv[i + 1 :])
            break
        if tok.startswith("--") and tok.partition("=")[0] in val_opts and "=" in tok:
            opts.append(tok)
            i += 1
        elif tok in val_opts and i + 1 < len(argv):
            opts.extend([tok, argv[i + 1]])
            i += 2
        elif tok in flag_opts:
            opts.append(tok)
            i += 1
        elif tok.startswith("--"):
            die("选项拼写或参数有误，请查阅子命令帮助。正文以双连字符开头时，请先用 -- 分隔。",2)
        else:
            pos.append(tok)
            i += 1
    return [argv[0], *opts, "--", *pos] if pos else [argv[0], *opts]


TEXT_OPTIONS = {"title": "标题", "summary": "摘要", "next": "下一步", "source": "来源", "evidence": "证据", "authorized": "授权来源",
                "when": "重看条件", "tags": "标签", "idea": "灵感", "todo": "待办", "kb": "知识引用", "owner": "负责人", "note": "说明"}


def main() -> None:
    args = build_parser().parse_args(normalize_argv(sys.argv[1:]))
    if args.fn in (cmd_new,cmd_write,cmd_doc,cmd_out,cmd_close,cmd_note,cmd_sync):
        protect_origin()
        for name, label in TEXT_OPTIONS.items():
            if isinstance(value := getattr(args, name, None), str):
                setattr(args, name, public_text(value, label))
    try:
        args.fn(args)
    except BrokenPipeError:
        raise
    except Busy:
        die("别处正在推送，还没推完。请稍后再运行一次。", 4)
    except (OSError, ValueError, KeyError) as error:
        die("无法完成，请核对本地文件与格式：" + type(error).__name__,2)


if __name__ == "__main__":
    try:
        try:
            main()
        finally:
            push_committed()
            sys.stdout.flush()
    except BrokenPipeError:
        close_broken_stdout()
