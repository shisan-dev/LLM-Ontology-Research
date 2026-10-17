"""原文段落实体管理 —— 分割、证据定位、内容 hash。

提供稳定的段落 ID 机制，支持 Unicode 字符索引 `[start, end)` 定位。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


@dataclass
class SourceSegment:
    """一段原文。"""
    segment_id: str      # S1, S2, ...
    content: str
    char_start: int      # 在原文中的 Unicode 字符起始索引
    char_end: int        # 终止索引 [start, end)
    content_hash: str = ""  # SHA256 of content

    def __post_init__(self):
        if not self.content_hash:
            self.content_hash = hashlib.sha256(
                self.content.encode("utf-8")).hexdigest()[:16]


@dataclass
class SourceDocument:
    """整个原文文档。"""
    full_text: str
    content_hash: str = ""
    segments: list[SourceSegment] = field(default_factory=list)

    def __post_init__(self):
        if not self.content_hash:
            self.content_hash = hashlib.sha256(
                self.full_text.encode("utf-8")).hexdigest()[:16]

    def get_segment(self, segment_id: str) -> SourceSegment | None:
        for s in self.segments:
            if s.segment_id == segment_id:
                return s
        return None


def split_segments(text: str, min_chars: int = 10) -> SourceDocument:
    """按自然段落（连续非空行）分割原文，返回 SourceDocument。

    - 空行是段落分隔符。
    - 每段获得 S1, S2, ... 的 ID。
    - 记录字符索引。
    """
    lines = text.split("\n")
    segments: list[SourceSegment] = []
    current_lines: list[str] = []
    current_start = 0
    current_end = 0   # 上一段内容的结束位置（不含换行符）
    pos = 0

    for line in lines:
        line_start = pos
        line_end = pos + len(line)     # 不含换行符
        pos = line_end + 1             # 跳过 \n

        if line.strip():
            if not current_lines:
                current_start = line_start
            current_lines.append(line)
            current_end = line_end
        else:
            if current_lines:
                content = "\n".join(current_lines)
                if len(content) >= min_chars:
                    seg_id = f"S{len(segments) + 1}"
                    segments.append(SourceSegment(
                        segment_id=seg_id,
                        content=content,
                        char_start=current_start,
                        char_end=current_end,
                    ))
                current_lines = []

    # 处理最后一段
    if current_lines:
        content = "\n".join(current_lines)
        if len(content) >= min_chars:
            seg_id = f"S{len(segments) + 1}"
            segments.append(SourceSegment(
                segment_id=seg_id,
                content=content,
                char_start=current_start,
                char_end=current_end,
            ))

    return SourceDocument(full_text=text, segments=segments)


def verify_segment(segment: SourceSegment, full_text: str) -> list[str]:
    """验证 segment 的索引和 content 一致。"""
    errors: list[str] = []
    actual = full_text[segment.char_start:segment.char_end]
    if actual != segment.content:
        errors.append(
            f"[{segment.segment_id}] 原文[{segment.char_start}:{segment.char_end}] 与实际内容不符。"
        )
    # 验证 hash
    actual_hash = hashlib.sha256(
        segment.content.encode("utf-8")).hexdigest()[:16]
    if actual_hash != segment.content_hash:
        errors.append(
            f"[{segment.segment_id}] 内容 hash 不匹配。"
        )
    return errors
