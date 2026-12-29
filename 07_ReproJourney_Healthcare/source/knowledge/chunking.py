# knowledge/chunking.py
"""
文本切片。支持 markdown / 纯文本。

切片策略：
- 优先按 markdown 标题（# ## ###）分段
- 段内超过 chunk_size 的再按段落切
- 保留 section（标题路径）作为元数据

设计原则：确定性，不用 LLM。
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from config import settings


logger = logging.getLogger(__name__)


@dataclass
class Chunk:
    """一个切片。"""
    content: str
    section: Optional[str] = None       # 如 "3.2" 或 "Precautions"
    page: Optional[int] = None
    metadata: dict = field(default_factory=dict)


# ============================================
# Markdown 标题识别
# ============================================
_H1 = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_H2 = re.compile(r"^##\s+(.+)$", re.MULTILINE)
_H3 = re.compile(r"^###\s+(.+)$", re.MULTILINE)


def chunk_markdown(text: str) -> list[Chunk]:
    """把 markdown 切成 chunks。

    策略：
    1. 按 ## 二级标题分段
    2. 每段超过 chunk_size 的按段落再切
    3. section 记为该段的标题
    """
    # 1. 按二级标题切
    segments = _split_by_heading(text, level=2)

    chunks: list[Chunk] = []
    for section_title, segment_text in segments:
        # 2. 段内按 chunk_size 切
        sub_chunks = _split_by_size(segment_text, settings.chunk_size, settings.chunk_overlap)
        for sub in sub_chunks:
            chunks.append(Chunk(
                content=sub.strip(),
                section=section_title,
                metadata={"section": section_title} if section_title else {},
            ))

    return [c for c in chunks if c.content.strip()]


def _split_by_heading(text: str, level: int = 2) -> list[tuple[Optional[str], str]]:
    """按指定级别的标题切分。

    返回 [(heading, segment_text), ...]
    heading 为 None 表示"无标题的开头部分"。
    """
    if level == 1:
        pattern = _H1
    elif level == 2:
        pattern = _H2
    elif level == 3:
        pattern = _H3
    else:
        return [(None, text)]

    matches = list(pattern.finditer(text))
    if not matches:
        return [(None, text)]

    segments: list[tuple[Optional[str], str]] = []

    # 第一个标题之前的文本
    if matches[0].start() > 0:
        head_text = text[:matches[0].start()].strip()
        if head_text:
            segments.append((None, head_text))

    # 每个标题到下一个标题之间
    for i, m in enumerate(matches):
        title = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        segment_text = text[start:end].strip()
        if segment_text:
            segments.append((title, segment_text))

    return segments


def _split_by_size(
    text: str, chunk_size: int, overlap: int
) -> list[str]:
    """按字符数切分，尽量在段落边界切。

    Args:
        text: 输入文本
        chunk_size: 目标 chunk 大小（字符数）
        overlap: 相邻 chunk 重叠字符数

    简化实现：
    1. 先按 \n\n 分段落
    2. 贪心合并段落，直到接近 chunk_size
    3. 段落本身超过 chunk_size 的，硬切
    """
    if len(text) <= chunk_size:
        return [text]

    paragraphs = re.split(r"\n\s*\n", text)
    chunks: list[str] = []
    buffer = ""

    for p in paragraphs:
        p = p.strip()
        if not p:
            continue

        # 单段就超长 → 硬切
        if len(p) > chunk_size:
            if buffer:
                chunks.append(buffer.strip())
                buffer = ""
            for i in range(0, len(p), chunk_size - overlap):
                chunks.append(p[i:i + chunk_size].strip())
            continue

        # 加进来是否会超
        if len(buffer) + len(p) + 2 > chunk_size:
            if buffer:
                chunks.append(buffer.strip())
                # 保留 overlap
                buffer = buffer[-overlap:] if overlap > 0 else ""
            buffer += ("\n\n" if buffer else "") + p
        else:
            buffer += ("\n\n" if buffer else "") + p

    if buffer.strip():
        chunks.append(buffer.strip())

    return chunks


def chunk_plain_text(text: str) -> list[Chunk]:
    """纯文本切片（无 markdown 结构）。"""
    parts = _split_by_size(text, settings.chunk_size, settings.chunk_overlap)
    return [Chunk(content=p) for p in parts if p.strip()]


def chunk_file(file_path: str) -> list[Chunk]:
    """按文件扩展名自动选择切片方式。"""
    from pathlib import Path
    path = Path(file_path)
    text = path.read_text(encoding="utf-8")

    if path.suffix.lower() == ".md":
        return chunk_markdown(text)
    else:
        return chunk_plain_text(text)