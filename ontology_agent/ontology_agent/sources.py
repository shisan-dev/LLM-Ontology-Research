"""Source document segmentation, offset verification and program-resolved EvidenceItems."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from .schema import EvidenceItem


@dataclass
class SourceSegment:
    """A paragraph segment with Unicode character offsets [char_start, char_end)."""
    segment_id: str      # S1, S2, ...
    content: str
    char_start: int
    char_end: int
    content_hash: str = ""

    def __post_init__(self):
        if not self.content_hash:
            self.content_hash = hashlib.sha256(
                self.content.encode("utf-8")
            ).hexdigest()[:16]


@dataclass
class SourceDocument:
    """Segmented source document."""
    full_text: str
    content_hash: str = ""
    segments: list[SourceSegment] = field(default_factory=list)

    def __post_init__(self):
        if not self.content_hash:
            self.content_hash = hashlib.sha256(
                self.full_text.encode("utf-8")
            ).hexdigest()[:16]

    def get_segment(self, segment_id: str) -> SourceSegment | None:
        for s in self.segments:
            if s.segment_id == segment_id:
                return s
        return None


def split_segments(text: str, min_chars: int = 10) -> SourceDocument:
    """Split text on blank lines into numbered segments S1, S2, ..."""
    lines = text.split("\n")
    segments: list[SourceSegment] = []
    current_lines: list[str] = []
    current_start = 0
    current_end = 0
    pos = 0

    for line in lines:
        line_start = pos
        line_end = pos + len(line)
        pos = line_end + 1

        if line.strip():
            if not current_lines:
                current_start = line_start
            current_lines.append(line)
            current_end = line_end
        elif current_lines:
            content = "\n".join(current_lines)
            if len(content) >= min_chars:
                segments.append(SourceSegment(
                    segment_id=f"S{len(segments) + 1}",
                    content=content,
                    char_start=current_start,
                    char_end=current_end,
                ))
            current_lines = []

    if current_lines:
        content = "\n".join(current_lines)
        if len(content) >= min_chars:
            segments.append(SourceSegment(
                segment_id=f"S{len(segments) + 1}",
                content=content,
                char_start=current_start,
                char_end=current_end,
            ))

    return SourceDocument(full_text=text, segments=segments)


def verify_segment(segment: SourceSegment, full_text: str) -> list[str]:
    """Verify segment offsets and content hash match ``full_text``."""
    errors: list[str] = []
    actual = full_text[segment.char_start:segment.char_end]
    if actual != segment.content:
        errors.append(
            f"[{segment.segment_id}] 原文[{segment.char_start}:{segment.char_end}] 与实际内容不符。"
        )
    actual_hash = hashlib.sha256(segment.content.encode("utf-8")).hexdigest()[:16]
    if actual_hash != segment.content_hash:
        errors.append(f"[{segment.segment_id}] 内容 hash 不匹配。")
    return errors


def resolve_evidence_items(
    evidence_ids: list[str],
    doc: SourceDocument,
    source_cq_id: str = "",
) -> list[EvidenceItem]:
    """Resolve segment IDs into EvidenceItems using exact segment text from ``doc``."""
    if not evidence_ids:
        raise ValueError("evidence_ids 不能为空")
    items: list[EvidenceItem] = []
    seen: set[str] = set()
    for sid in evidence_ids:
        if sid in seen:
            continue
        seen.add(sid)
        seg = doc.get_segment(sid)
        if seg is None:
            raise ValueError(f"引用了不存在的段落 ID：{sid}")
        items.append(EvidenceItem(
            quote=seg.content,
            evidence_ids=[sid],
            source_cq_id=source_cq_id,
        ))
    return items
