"""Document ingestion: loading, sectioning and language detection."""

from investment_committee.ingestion.language import detect_language
from investment_committee.ingestion.loader import (
    DEFAULT_MAX_DOC_CHARS,
    MAX_FILE_BYTES,
    SUPPORTED_EXTENSIONS,
    IngestionError,
    load_document,
    load_document_from_text,
)
from investment_committee.ingestion.sections import DEFAULT_MAX_SECTION_CHARS, split_into_sections

__all__ = [
    "DEFAULT_MAX_DOC_CHARS",
    "DEFAULT_MAX_SECTION_CHARS",
    "IngestionError",
    "MAX_FILE_BYTES",
    "SUPPORTED_EXTENSIONS",
    "detect_language",
    "load_document",
    "load_document_from_text",
    "split_into_sections",
]
