"""Scope-local topic matching and persistent explicit aliases."""

import difflib
import json
import re
import unicodedata
from pathlib import Path


class AmbiguousTopicError(ValueError):
    def __init__(self, candidates: list[str]):
        self.candidates = sorted(set(candidates))
        super().__init__("主题有歧义：" + "、".join(self.candidates))


def normalize_key(text: str) -> str:
    folded = unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())
    return "".join(c for c in folded if c.isalnum() or c in "+#./")


def load_aliases(path: Path) -> dict:
    if path.is_symlink():
        raise ValueError("别名表不能使用符号链接。")
    if not path.exists():
        return {"format": 1, "scopes": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("scopes"), dict):
        raise ValueError("别名表版本不兼容。")
    for topics in data["scopes"].values():
        if not isinstance(topics, dict) or any(
            not isinstance(names, list) or any(not isinstance(n, str) for n in names)
            for names in topics.values()
        ):
            raise ValueError("别名表格式错误。")
    return data


def resolve_topic(scope: str, query: str, known_topics: list[str], aliases_data: dict,
                  strict: bool = True) -> tuple[str | None, list[str]]:
    known = set(known_topics)
    if query in known:
        return query, []
    key = normalize_key(query)
    if not key:
        return None, []
    matches = {topic for topic in known if normalize_key(topic) == key}
    if not matches:
        matches = {
            canonical for canonical, aliases in aliases_data.get("scopes", {}).get(scope, {}).items()
            if any(normalize_key(alias) == key for alias in aliases)
        }
    candidates = sorted(matches)
    if len(candidates) > 1:
        if strict:
            raise AmbiguousTopicError(candidates)
        return None, candidates
    return (candidates[0], []) if candidates else (None, [])


def register_aliases(data: dict, scope: str, canonical: str, aliases: list[str],
                     known_topics: list[str]) -> bool:
    topics = data["scopes"].get(scope, {})
    owners = {}
    for topic in set(known_topics) | set(topics) | {canonical}:
        for name in [topic, *topics.get(topic, [])]:
            owners.setdefault(normalize_key(name), set()).add(topic)
    original = topics.get(canonical, [])
    updated = list(original)
    for name in [canonical, *aliases]:
        key = normalize_key(name)
        if not key:
            raise ValueError("主题或别名须包含可匹配字符。")
        conflicts = owners.get(key, set()) - {canonical}
        if conflicts:
            raise AmbiguousTopicError([canonical, *conflicts])
        if name != canonical and name not in updated:
            updated.append(name)
    if updated == original:
        return False
    data["scopes"].setdefault(scope, {})[canonical] = updated
    return True


def find_near_duplicates(topic: str, known_topics: list[str],
                         threshold: float = 0.6) -> list[str]:
    def tokens(text):
        return set(re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold()))

    key, words = normalize_key(topic), tokens(topic)
    if not key:
        return []
    ranked = []
    for other in set(known_topics) - {topic}:
        other_key, other_words = normalize_key(other), tokens(other)
        if not other_key:
            continue
        union = words | other_words
        jaccard = len(words & other_words) / len(union) if union else 0
        score = max(jaccard, difflib.SequenceMatcher(None, key, other_key, autojunk=False).ratio())
        if score >= threshold:
            ranked.append((-score, other))
    return [other for _, other in sorted(ranked)]
