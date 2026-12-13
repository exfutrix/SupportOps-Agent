"""Lightweight Chinese policy retrieval: char bigrams + keyword boost + BM25."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Iterable

_SECTION_RE = re.compile(r"(?m)^(#{1,3})\s+(.+)$")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")


@dataclass(frozen=True)
class PolicySection:
    title: str
    body: str
    anchor: str
    text: str


def _repo_root() -> Path:
    # src/supportops/policy/retrieve.py -> repo root
    return Path(__file__).resolve().parents[3]


def default_policy_path() -> Path:
    return _repo_root() / "data" / "policies" / "after_sales_policy.md"


def _slug_anchor(title: str) -> str:
    compact = re.sub(r"\s+", "-", title.strip())
    compact = re.sub(r"[^\w\u4e00-\u9fff\-]+", "", compact)
    return compact or "section"


def parse_policy_markdown(text: str) -> list[PolicySection]:
    matches = list(_SECTION_RE.finditer(text))
    sections: list[PolicySection] = []
    for i, match in enumerate(matches):
        title = match.group(2).strip()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if not title or match.group(1) == "#":
            # Skip document H1 title-only block unless it has useful body.
            if match.group(1) == "#" and not body:
                continue
        sections.append(
            PolicySection(
                title=title,
                body=body,
                anchor=_slug_anchor(title),
                text=f"{title}\n{body}",
            )
        )
    return sections


def _char_ngrams(text: str, n: int = 2) -> list[str]:
    chars = [c for c in text.lower() if not c.isspace()]
    if len(chars) < n:
        return chars[:] if chars else []
    return ["".join(chars[i : i + n]) for i in range(len(chars) - n + 1)]


def _keyword_tokens(text: str) -> list[str]:
    """Extract CJK runs split into unigrams+bigrams and alnum words."""
    tokens: list[str] = []
    for piece in _WORD_RE.findall(text.lower()):
        if _CJK_RE.search(piece):
            tokens.extend(list(piece))
            tokens.extend(_char_ngrams(piece, 2))
        else:
            tokens.append(piece)
    return tokens


def tokenize(text: str) -> list[str]:
    """Chinese-aware tokens: char bigrams over full text + keyword tokens."""
    return _char_ngrams(text, 2) + _keyword_tokens(text)


def _bm25_scores(
    query_tokens: Iterable[str],
    docs_tokens: list[list[str]],
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> list[float]:
    q = list(query_tokens)
    if not q or not docs_tokens:
        return [0.0] * len(docs_tokens)

    n_docs = len(docs_tokens)
    avgdl = sum(len(d) for d in docs_tokens) / n_docs
    df: dict[str, int] = {}
    for doc in docs_tokens:
        for term in set(doc):
            df[term] = df.get(term, 0) + 1

    idf: dict[str, float] = {}
    for term, freq in df.items():
        # BM25+ style smooth IDF
        idf[term] = math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5))

    scores: list[float] = []
    for doc in docs_tokens:
        tf: dict[str, int] = {}
        for term in doc:
            tf[term] = tf.get(term, 0) + 1
        dl = len(doc) or 1
        score = 0.0
        for term in q:
            if term not in tf:
                continue
            freq = tf[term]
            denom = freq + k1 * (1.0 - b + b * dl / avgdl)
            score += idf.get(term, 0.0) * (freq * (k1 + 1.0)) / denom
        scores.append(score)
    return scores


def _keyword_boost(query: str, section: PolicySection) -> float:
    """Boost when salient policy phrases appear in both query and section."""
    phrases = (
        "无理由",
        "退货",
        "换货",
        "运费",
        "到账",
        "故障",
        "排查",
        "开机",
        "拆封",
        "定制",
        "质量",
        "签收",
        "7天",
        "15天",
    )
    blob = section.text
    boost = 0.0
    for phrase in phrases:
        if phrase in query and phrase in blob:
            boost += 2.0
    # Numeric window cues
    if ("7" in query or "七" in query) and ("7" in blob or "七" in blob):
        boost += 1.5
    if ("15" in query or "十五" in query) and ("15" in blob or "十五" in blob):
        boost += 1.5
    return boost


@lru_cache(maxsize=4)
def _load_sections(path_str: str) -> tuple[PolicySection, ...]:
    path = Path(path_str)
    text = path.read_text(encoding="utf-8")
    return tuple(parse_policy_markdown(text))


def search_policy_sections(
    query: str,
    *,
    top_k: int = 3,
    path: Path | None = None,
) -> list[dict[str, str | float]]:
    policy_path = path or default_policy_path()
    sections = list(_load_sections(str(policy_path.resolve())))
    if not sections:
        return []

    q = (query or "").strip()
    if not q:
        return []

    docs_tokens = [tokenize(s.text) for s in sections]
    q_tokens = tokenize(q)
    bm25 = _bm25_scores(q_tokens, docs_tokens)
    ranked: list[tuple[float, PolicySection]] = []
    for score, section in zip(bm25, sections, strict=True):
        total = score + _keyword_boost(q, section)
        if total > 0:
            ranked.append((total, section))
    ranked.sort(key=lambda item: item[0], reverse=True)

    out: list[dict[str, str | float]] = []
    for score, section in ranked[: max(1, top_k)]:
        out.append(
            {
                "title": section.title,
                "body": section.body,
                "anchor": section.anchor,
                "score": round(float(score), 4),
            }
        )
    return out
