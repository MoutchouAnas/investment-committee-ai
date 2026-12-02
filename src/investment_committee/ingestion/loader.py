"""Load PDF / Markdown / TXT files into PitchDocument contracts (size limits, basename only)."""

from __future__ import annotations

import hashlib
import io
import re
from pathlib import Path
from typing import Final

import pypdf

from investment_committee.ingestion.language import detect_language
from investment_committee.ingestion.sections import DEFAULT_MAX_SECTION_CHARS, split_into_sections
from investment_committee.schemas import SHA256_SHORT_LEN, Language, PitchDocument
from investment_committee.security.injection import scan_and_neutralize

__all__ = [
    "DEFAULT_MAX_DOC_CHARS",
    "IngestionError",
    "MAX_FILE_BYTES",
    "SUPPORTED_EXTENSIONS",
    "load_document",
    "load_document_from_text",
]

MAX_FILE_BYTES: Final = 15 * 1024 * 1024  # 15 MiB hard ceiling
DEFAULT_MAX_DOC_CHARS: Final = 60_000
SUPPORTED_EXTENSIONS: Final = frozenset({".pdf", ".md", ".markdown", ".txt"})


class IngestionError(ValueError):
    """Raised when an input document cannot be safely loaded or parsed.

    Messages include only the file basename, never local filesystem paths.
    """


def _sanitize_basename(raw_name: str) -> str:
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_name):
        raise IngestionError("Invalid document source name.")
    candidate = Path(raw_name).name.strip()
    if (
        not candidate
        or candidate in {".", ".."}
        or "/" in candidate
        or "\\" in candidate
        or re.match(r"^[A-Za-z]:", candidate)
    ):
        raise IngestionError("Invalid document source name.")
    return candidate[:255]


def _truncate_cleanly(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    window_start = max(0, max_chars - 250)
    cut = text.rfind("\n", window_start, max_chars)
    if cut == -1:
        cut = max_chars
    return text[:cut].rstrip(), True


def load_document_from_text(
    text: str,
    source_name: str = "inline_pitch.md",
    *,
    max_chars: int = DEFAULT_MAX_DOC_CHARS,
    max_section_chars: int = DEFAULT_MAX_SECTION_CHARS,
    language_override: Language | str | None = None,
    run_security_scan: bool = True,
) -> PitchDocument:
    """Ingest an in-memory Markdown or plain-text pitch document into a :class:`PitchDocument`."""
    safe_name = _sanitize_basename(source_name)
    if "\x00" in text:
        raise IngestionError(f"Document '{safe_name}' contains binary NUL bytes.")

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        raise IngestionError(f"Document '{safe_name}' is empty.")

    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) > MAX_FILE_BYTES:
        raise IngestionError(
            f"Document '{safe_name}' exceeds maximum size of {MAX_FILE_BYTES // (1024 * 1024)} MB."
        )
    sha256_short = hashlib.sha256(raw_bytes).hexdigest()[:SHA256_SHORT_LEN]

    kept_text, truncated = _truncate_cleanly(normalized, max_chars)
    if not kept_text.strip():
        raise IngestionError(f"Document '{safe_name}' has no usable text after truncation.")

    sections = split_into_sections(kept_text, max_section_chars=max_section_chars)
    if not sections:
        raise IngestionError(f"Document '{safe_name}' produced no sections.")

    if run_security_scan:
        sections, findings = scan_and_neutralize(sections)
    else:
        findings = []

    language = detect_language(kept_text, override=language_override)
    return PitchDocument(
        source_name=safe_name,
        sha256_short=sha256_short,
        language=language,
        sections=sections,
        char_count=len(kept_text),
        truncated=truncated,
        injection_findings=findings,
    )


def _extract_pdf_pages(raw_bytes: bytes, safe_name: str) -> list[tuple[int, str]]:
    try:
        reader = pypdf.PdfReader(io.BytesIO(raw_bytes), strict=False)
    except Exception as exc:
        raise IngestionError(
            f"Failed to parse PDF '{safe_name}': corrupted or invalid PDF file."
        ) from exc

    if reader.is_encrypted:
        raise IngestionError(f"PDF '{safe_name}' is encrypted / password-protected.")

    pages: list[tuple[int, str]] = []
    try:
        for idx, page in enumerate(reader.pages, start=1):
            page_text = (page.extract_text() or "").replace("\r\n", "\n").replace("\r", "\n")
            if page_text.strip():
                pages.append((idx, page_text))
    except Exception as exc:
        raise IngestionError(
            f"Failed to extract text from PDF '{safe_name}': unreadable page stream."
        ) from exc

    if not pages:
        raise IngestionError(f"PDF '{safe_name}' contains no extractable text.")
    return pages


def load_document(
    path: Path | str,
    *,
    max_chars: int = DEFAULT_MAX_DOC_CHARS,
    max_section_chars: int = DEFAULT_MAX_SECTION_CHARS,
    language_override: Language | str | None = None,
    run_security_scan: bool = True,
) -> PitchDocument:
    """Load a ``.pdf``, ``.md``, ``.markdown`` or ``.txt`` file into a :class:`PitchDocument`."""
    file_path = Path(path)
    safe_name = _sanitize_basename(file_path.name)
    suffix = file_path.suffix.lower()

    if suffix not in SUPPORTED_EXTENSIONS:
        allowed = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise IngestionError(
            f"Unsupported file extension '{suffix or '<none>'}' for '{safe_name}' "
            f"(expected one of: {allowed})."
        )

    try:
        exists = file_path.exists()
    except OSError as exc:
        raise IngestionError(f"Cannot access file '{safe_name}'.") from exc

    if not exists:
        raise IngestionError(f"File '{safe_name}' does not exist.")
    if not file_path.is_file():
        raise IngestionError(f"'{safe_name}' is not a regular file.")

    try:
        file_size = file_path.stat().st_size
    except OSError as exc:
        raise IngestionError(f"Cannot stat file '{safe_name}'.") from exc

    if file_size == 0:
        raise IngestionError(f"File '{safe_name}' is empty (0 bytes).")
    if file_size > MAX_FILE_BYTES:
        raise IngestionError(
            f"File '{safe_name}' exceeds maximum size of {MAX_FILE_BYTES // (1024 * 1024)} MB."
        )

    try:
        raw_bytes = file_path.read_bytes()
    except OSError as exc:
        raise IngestionError(f"Failed to read file '{safe_name}'.") from exc

    sha256_short = hashlib.sha256(raw_bytes).hexdigest()[:SHA256_SHORT_LEN]

    if suffix == ".pdf":
        pages = _extract_pdf_pages(raw_bytes, safe_name)
        truncated = False
        kept_pages: list[tuple[int, str]] = []
        running_chars = 0
        for page_num, page_text in pages:
            remaining = max_chars - running_chars
            if remaining <= 0:
                truncated = True
                break
            if len(page_text) > remaining:
                sliced, _ = _truncate_cleanly(page_text, remaining)
                if sliced.strip():
                    kept_pages.append((page_num, sliced))
                    running_chars += len(sliced)
                truncated = True
                break
            kept_pages.append((page_num, page_text))
            running_chars += len(page_text)

        full_kept_text = "\n\n".join(p_text for _, p_text in kept_pages)
        if not full_kept_text.strip():
            raise IngestionError(f"PDF '{safe_name}' contains no usable text.")

        sections = split_into_sections(
            full_kept_text,
            pages=kept_pages,
            max_section_chars=max_section_chars,
        )
        if run_security_scan:
            sections, findings = scan_and_neutralize(sections)
        else:
            findings = []

        language = detect_language(full_kept_text, override=language_override)
        return PitchDocument(
            source_name=safe_name,
            sha256_short=sha256_short,
            language=language,
            sections=sections,
            char_count=running_chars,
            truncated=truncated,
            injection_findings=findings,
        )

    # Text / Markdown file
    if b"\x00" in raw_bytes:
        raise IngestionError(f"Text file '{safe_name}' appears to be binary.")

    try:
        decoded = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        decoded = raw_bytes.decode("latin-1")

    normalized = decoded.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.strip():
        raise IngestionError(f"File '{safe_name}' contains only whitespace.")

    kept_text, truncated = _truncate_cleanly(normalized, max_chars)
    sections = split_into_sections(kept_text, max_section_chars=max_section_chars)
    if not sections:
        raise IngestionError(f"File '{safe_name}' produced no sections.")

    if run_security_scan:
        sections, findings = scan_and_neutralize(sections)
    else:
        findings = []

    language = detect_language(kept_text, override=language_override)
    return PitchDocument(
        source_name=safe_name,
        sha256_short=sha256_short,
        language=language,
        sections=sections,
        char_count=len(kept_text),
        truncated=truncated,
        injection_findings=findings,
    )
