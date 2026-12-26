"""Read-only views of the knowledge base: keyword search and the opening page list."""

from __future__ import annotations

import re
from collections import Counter, namedtuple

if __package__:
    from . import kb_locale, kb_sync
    from .kb_lint import props
else:
    import kb_locale
    import kb_sync
    from kb_lint import props

Page = namedtuple("Page", "path name head body meta archive")
LANGS = ("zh", "en")
OVERVIEWS = [kb_locale.t("kb_overview", lang) + ".md" for lang in LANGS]
ARCHIVES = {kb_locale.t("kb_archive", lang) for lang in LANGS}
# These pages only repeat what the real pages say.
NAVIGATION = {kb_locale.t(key, lang) + ".md" for lang in LANGS for key in ("kb_home", "kb_catalog", "kb_changelog")}
NAVIGATION |= {kb_locale.t("kb_index_filename", lang) for lang in LANGS} | {"AGENTS.md"}
CARD_FOLDERS = {"项目", "设备", "Projects", "Devices"}
REPLACED = re.compile(r"已替代|已撤回|已撤销|\[superseded|\[withdrawn", re.I)


def split_page(text: str) -> tuple[str, str, dict]:
    """Front matter, body and the parsed properties. A half-written header counts as body."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    try:
        closing, fields, offset = kb_sync.frontmatter(text)
    except ValueError:
        closing = None
    if closing is None:
        return "", text, {}
    return "\n".join(line for _, _, line in fields), text[offset:], props(text)


def pages(root, broken: list | None = None):
    """Every readable page. Files that cannot be read are added to broken, so nobody mistakes them for no result."""
    for path in kb_sync.visible_pages(root):
        relative = path.relative_to(root)
        if relative.as_posix() in NAVIGATION:
            continue
        try:
            head, body, meta = split_page(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            if broken is not None:
                broken.append(path)
            continue
        if meta.get("type") != "map":
            yield Page(path, relative.as_posix(), path.stem + "\n" + head, body, meta, relative.parts[0] in ARCHIVES)


def pieces(terms: list[str]) -> list[str]:
    """Chinese has no spaces, so a long phrase is also compared two characters at a time."""
    out: list[str] = []
    for term in terms:
        out += [term[i:i + 2] for i in range(len(term) - 1)] if re.fullmatch(r"[\u4e00-\u9fff]{3,}", term) else [term]
    return list(dict.fromkeys(out))


def closest(items: list[tuple], terms: list[str], limit: int = 3) -> list[tuple]:
    """Rank (item, title text, body text) by shared words. A word found everywhere counts for little."""
    words = pieces(terms)
    if len(words) < 2:
        return []
    texts = [(item, title.lower(), body.lower()) for item, title, body in items]
    common = Counter(w for _, title, body in texts for w in words if w in title or w in body)
    ranked = []
    for item, title, body in texts:
        hits = [w for w in words if w in title or w in body]
        if hits:
            ranked.append((sum((3 if w in title else 1) / common[w] for w in hits), item, hits))
    ranked.sort(key=lambda row: -row[0])
    return [(item, hits) for score, item, hits in ranked[:limit] if score * 3 >= ranked[0][0]]


def search(found: list[Page], terms: list[str]) -> list[Page]:
    """Pages holding every word: title and alias hits first, short pages before the archive."""
    hits = []
    for page in found:
        head, body = page.head.lower(), page.body.lower()
        if all(t in head or t in body for t in terms):
            in_head = sum(t in head for t in terms)
            hits.append((-in_head, page.archive, -sum(body.count(t) for t in terms), page.name, page))
    return [row[-1] for row in sorted(hits, key=lambda row: row[:-1])]


def best_line(page: Page, terms: list[str]) -> str:
    """The body line that answers the question. Replaced statements only when nothing else matches."""
    lines = [line for line in page.body.splitlines() if any(t in line.lower() for t in terms)]
    return max(lines, key=lambda line: (not REPLACED.search(line), sum(t in line.lower() for t in terms)), default="")


def overview_page(root):
    return next((root / name for name in OVERVIEWS if (root / name).is_file()), None)


def overview(root) -> str:
    try:
        _, body, _ = split_page(overview_page(root).read_text(encoding="utf-8"))
    except (AttributeError, OSError, UnicodeDecodeError):
        return ""
    return re.sub(r"\A\s*# .*\n+", "", body).strip()


def covered_by_cards(page: Page) -> bool:
    """Projects and devices live in task cards first, so the opening list leaves these pages out."""
    return page.name.split("/", 1)[0] in CARD_FOLDERS and "/" in page.name


def catalog(found: list[Page]) -> list[str]:
    """One line per short page. The archive is reached from those pages."""
    return [f"- {page.name}" + (f"：{page.meta['summary']}" if page.meta.get("summary") else "") +
            (f"（{page.meta['updated']}）" if page.meta.get("updated") else "")
            for page in found if not page.archive and page.name not in OVERVIEWS]


def catalog_name(root) -> str:
    return kb_locale.t("kb_catalog", kb_locale.layout_locale(root, "zh")) + ".md"
