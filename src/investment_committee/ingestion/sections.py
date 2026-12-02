"""Split raw text or PDF pages into addressable sections ``S1..Sn``."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from investment_committee.schemas import DocumentSection

__all__ = ["DEFAULT_MAX_SECTION_CHARS", "split_into_sections"]

DEFAULT_MAX_SECTION_CHARS: Final = 6_000
_MAX_SECTIONS: Final = 9_999
_MAX_TITLE_LEN: Final = 200

_ATX_HEADING_RE: Final = re.compile(r"^\s{0,3}(#{1,3})\s+(.+?)\s*#*\s*$")
_FENCE_RE: Final = re.compile(r"^\s{0,3}(```+|~~~+)")
_SLIDE_OR_NUMBERED_HEADING_RE: Final = re.compile(
    r"^\s*(?:"
    r"(?:Slide|Diapositive|Section|Partie)\s+\d{1,3}\s*[:\-–—.]\s*(.+)|"
    r"(\d{1,2}(?:\.\d{1,2})?[.)]\s+[A-ZÀ-ÖØ-Þ][^\n]{2,90})|"
    r"([A-ZÀ-ÖØ-Þ][A-ZÀ-ÖØ-Þ0-9\s&/,'’\-–—()]{3,75})"
    r")\s*$"
)


def _clean_title(raw: str, fallback: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw.strip().strip("#").strip()).strip()
    if not cleaned:
        return fallback[:_MAX_TITLE_LEN]
    return cleaned[:_MAX_TITLE_LEN]


def _chunk_large_text(text: str, max_chars: int) -> list[str]:
    """Split an oversized text block along paragraph / line / word boundaries."""
    stripped = text.strip()
    if not stripped:
        return []
    if len(stripped) <= max_chars:
        return [stripped]

    paragraphs = re.split(r"\n\s*\n", stripped)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if len(para) > max_chars:
            if current:
                chunks.append("\n\n".join(current))
                current = []
                current_len = 0
            # Hard-wrap oversized paragraph at whitespace boundaries.
            start = 0
            while start < len(para):
                end = min(start + max_chars, len(para))
                if end < len(para):
                    ws = para.rfind(" ", start + max_chars // 2, end)
                    if ws != -1:
                        end = ws
                piece = para[start:end].strip()
                if piece:
                    chunks.append(piece)
                start = end
            continue

        sep_len = 2 if current else 0
        if current_len + sep_len + len(para) > max_chars and current:
            chunks.append("\n\n".join(current))
            current = [para]
            current_len = len(para)
        else:
            current.append(para)
            current_len += sep_len + len(para)

    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _sections_from_pdf_pages(
    pages: Sequence[tuple[int, str]],
    max_section_chars: int,
) -> list[tuple[str, str, int | None]]:
    raw_sections: list[tuple[str, str, int | None]] = []
    for page_num, page_text in pages:
        cleaned = page_text.strip()
        if not cleaned:
            continue
        lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        first_line = lines[0] if lines else f"Page {page_num}"
        atx = _ATX_HEADING_RE.match(first_line)
        if atx:
            title = _clean_title(atx.group(2), f"Page {page_num}")
        elif len(first_line) <= 100:
            title = _clean_title(first_line, f"Page {page_num}")
        else:
            title = f"Page {page_num}"

        chunks = _chunk_large_text(cleaned, max_section_chars)
        for idx, chunk in enumerate(chunks, start=1):
            chunk_title = title if len(chunks) == 1 else _clean_title(f"{title} ({idx})", title)
            raw_sections.append((chunk_title, chunk, page_num))
    return raw_sections


def _sections_from_markdown_or_text(
    text: str,
    max_section_chars: int,
) -> list[tuple[str, str, int | None]]:
    lines = text.splitlines()
    blocks: list[tuple[str, list[str]]] = []
    current_title = ""
    current_lines: list[str] = []
    in_fence = False
    in_html_comment = False

    for idx, line in enumerate(lines):
        stripped = line.strip()

        # Track multi-line HTML comments so headings inside comments never split sections.
        if not in_fence:
            if in_html_comment:
                current_lines.append(line)
                if "-->" in line:
                    in_html_comment = False
                continue
            if "<!--" in line and "-->" not in line[line.find("<!--") + 4 :]:
                in_html_comment = True
                current_lines.append(line)
                continue

        if _FENCE_RE.match(line):
            in_fence = not in_fence
            current_lines.append(line)
            continue

        if in_fence:
            current_lines.append(line)
            continue

        # 1. Markdown # / ## / ### headings.
        atx_match = _ATX_HEADING_RE.match(line)
        if atx_match:
            heading_text = _clean_title(atx_match.group(2), "Section")
            body_text = "\n".join(current_lines).strip()
            if body_text:
                blocks.append((current_title or "Overview", current_lines))
                current_title = heading_text
                current_lines = []
            else:
                # Merge consecutive empty parent heading (e.g. Document Title -> ## 1. Problem).
                current_title = (
                    _clean_title(f"{current_title} — {heading_text}", heading_text)
                    if current_title
                    else heading_text
                )
            continue

        # 2. Standalone numbered / uppercase / Slide headings surrounded by blank lines.
        prev_blank = idx == 0 or not lines[idx - 1].strip()
        next_blank = idx + 1 < len(lines) and not lines[idx + 1].strip()
        if prev_blank and next_blank and stripped and "|" not in stripped:
            plain_match = _SLIDE_OR_NUMBERED_HEADING_RE.match(stripped)
            if plain_match and not stripped.startswith(("-", "*", ">")):
                heading_raw = (
                    plain_match.group(1) or plain_match.group(2) or plain_match.group(3) or stripped
                )
                # Require uppercase headings to have at least one letter and not look like a metric.
                if re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]{3,}", heading_raw) and ":" not in heading_raw[-2:]:
                    body_text = "\n".join(current_lines).strip()
                    heading_text = _clean_title(heading_raw, "Section")
                    if body_text:
                        blocks.append((current_title or "Overview", current_lines))
                        current_title = heading_text
                        current_lines = []
                    else:
                        current_title = (
                            _clean_title(f"{current_title} — {heading_text}", heading_text)
                            if current_title
                            else heading_text
                        )
                    continue

        current_lines.append(line)

    if "\n".join(current_lines).strip():
        blocks.append((current_title or "Overview", current_lines))
    elif current_title and not blocks:
        blocks.append((current_title, [current_title]))

    raw_sections: list[tuple[str, str, int | None]] = []
    for block_idx, (title, block_lines) in enumerate(blocks, start=1):
        body = "\n".join(block_lines).strip()
        if not body:
            continue
        effective_title = title
        if effective_title == "Overview" and len(blocks) == 1:
            first_non_empty = next((ln.strip() for ln in block_lines if ln.strip()), "Document")
            if len(first_non_empty) <= 90:
                effective_title = _clean_title(first_non_empty, "Document")
            else:
                effective_title = "Document"

        chunks = _chunk_large_text(body, max_section_chars)
        for chunk_idx, chunk in enumerate(chunks, start=1):
            if len(chunks) == 1:
                chunk_title = _clean_title(effective_title, f"Part {block_idx}")
            else:
                base = effective_title if effective_title != "Document" else "Part"
                chunk_title = _clean_title(f"{base} ({chunk_idx})", f"Part {chunk_idx}")
            raw_sections.append((chunk_title, chunk, None))

    return raw_sections


def split_into_sections(
    text: str,
    *,
    pages: Sequence[tuple[int, str]] | None = None,
    max_section_chars: int = DEFAULT_MAX_SECTION_CHARS,
) -> list[DocumentSection]:
    """Split a document into stable ``DocumentSection`` objects ``S1..Sn``."""
    if pages is not None:
        raw_sections = _sections_from_pdf_pages(pages, max_section_chars)
    else:
        raw_sections = _sections_from_markdown_or_text(text, max_section_chars)

    if not raw_sections and text.strip():
        raw_sections = [("Document", text.strip(), None)]

    sections: list[DocumentSection] = []
    for idx, (title, body, page) in enumerate(raw_sections[:_MAX_SECTIONS], start=1):
        sections.append(
            DocumentSection(
                id=f"S{idx}",
                title=title[:_MAX_TITLE_LEN],
                text=body,
                page=page,
            )
        )
    return sections
