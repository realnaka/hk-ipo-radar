"""招股书 PDF 文本提取。

招股书动辄 500+ 页，直接全部塞给 LLM 会爆 context。
策略：用 pymupdf 全文 OCR，按目录关键词找出 5 个核心章节，输出 markdown 摘要。
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

import fitz  # pymupdf


log = logging.getLogger(__name__)


# 我们关心的核心章节及其匹配关键词（中英都看，按出现顺序）
SECTION_HINTS: list[tuple[str, list[str]]] = [
    ("摘要", ["summary", "概要", "公司简介", "公司簡介"]),
    ("业务", ["business", "业务", "業務"]),
    ("行业概览", ["industry overview", "industry", "行业概览", "行業概覽"]),
    ("财务摘要", ["financial information", "financial summary", "财务资料", "財務資料", "summary financial"]),
    ("风险因素", ["risk factors", "风险因素", "風險因素"]),
    ("所得款项用途", ["use of proceeds", "所得款项用途", "所得款項用途"]),
]


def extract_text(pdf_path: Path, max_chars: int = 200_000) -> str:
    """全文提取，超过 max_chars 截断。"""
    doc = fitz.open(pdf_path)
    parts: list[str] = []
    total = 0
    for page in doc:
        t = page.get_text("text")
        if not t:
            continue
        parts.append(t)
        total += len(t)
        if total > max_chars:
            break
    doc.close()
    return "\n".join(parts)[:max_chars]


def extract_sections(pdf_path: Path, per_section_chars: int = 8000) -> dict[str, str]:
    """启发式提取核心章节。

    策略：拿全文 → 用关键词在文本中找首次出现位置 → 取该位置往后 N 字符。
    """
    full = extract_text(pdf_path, max_chars=600_000)
    full_lower = full.lower()

    sections: dict[str, str] = {}
    for label, keywords in SECTION_HINTS:
        idx = -1
        for kw in keywords:
            j = full_lower.find(kw.lower())
            if j >= 0 and (idx < 0 or j < idx):
                idx = j
        if idx >= 0:
            chunk = full[idx : idx + per_section_chars]
            sections[label] = _clean_chunk(chunk)
        else:
            sections[label] = "(未在 PDF 中匹配到此章节)"
    return sections


def _clean_chunk(s: str) -> str:
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def to_markdown(sections: dict[str, str], header: str = "") -> str:
    parts: list[str] = []
    if header:
        parts.append(header.strip())
        parts.append("")
    for k, v in sections.items():
        parts.append(f"## {k}\n")
        parts.append(v.strip())
        parts.append("")
    return "\n".join(parts)
