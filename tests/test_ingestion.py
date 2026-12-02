"""Unit tests for PDF/Markdown/TXT ingestion, section splitting, truncation, and language."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import pytest

from investment_committee.ingestion import (
    IngestionError,
    detect_language,
    load_document,
    load_document_from_text,
    split_into_sections,
)
from investment_committee.ingestion import loader as loader_mod
from investment_committee.schemas import Language


class TestDocumentLoadingAndSections:
    def test_markdown_txt_and_nested_basename_only(self, tmp_path: Path) -> None:
        nested_dir = tmp_path / "confidential" / "deep" / "folder"
        nested_dir.mkdir(parents=True)
        md_file = nested_dir / "startup_pitch.md"
        content = (
            "# Acme SaaS\n\n"
            "## 1. Problem & Solution\n"
            "We automate compliance workflows for mid-market banks.\n\n"
            "```markdown\n"
            "# Heading inside code fence must not split\n"
            "```\n\n"
            "<!--\n"
            "# Heading inside multiline HTML comment must not split\n"
            "-->\n\n"
            "## 2. Traction & Metrics\n"
            "ARR is $3.2M across 160 customers with 82% gross margin.\n"
        )
        raw_bytes = content.encode("utf-8")
        md_file.write_bytes(raw_bytes)

        doc = load_document(md_file)
        assert doc.source_name == "startup_pitch.md"
        assert "/" not in doc.source_name and "\\" not in doc.source_name
        assert doc.sha256_short == hashlib.sha256(raw_bytes).hexdigest()[:12]
        assert doc.language is Language.EN
        assert doc.truncated is False
        assert doc.section_ids == ["S1", "S2"]
        assert "Problem & Solution" in doc.sections[0].title
        assert "Heading inside code fence" in doc.sections[0].text
        assert doc.sections[1].title == "2. Traction & Metrics"

        # Plain TXT with Slide & uppercase headings and Latin-1 encoding fallback
        txt_file = nested_dir / "slides.txt"
        txt_text = (
            "Slide 1: Résumé Exécutif\n\n"
            "Notre société développe une plateforme logicielle pour entreprises.\n\n"
            "MODÈLE ÉCONOMIQUE\n\n"
            "Notre chiffre d'affaires récurrent atteint 1,8 M EUR avec une marge brute de 78 %.\n"
        )
        txt_file.write_bytes(txt_text.encode("latin-1"))
        txt_doc = load_document(txt_file, run_security_scan=False)
        assert txt_doc.source_name == "slides.txt"
        assert txt_doc.language is Language.FR
        assert len(txt_doc.sections) == 2

    def test_real_multipage_pdf_loading(
        self,
        tmp_path: Path,
        pdf_builder: Callable[..., bytes],
    ) -> None:
        pdf_bytes = pdf_builder(
            [
                "# Executive Overview\nCloudPulse serves 250 enterprise customers with $4.0M ARR.",
                "# Financial Plan\nGross margin is 78%, cash balance is $5.0M, runway 24 months.",
                "Team & Roadmap\nLed by repeat SaaS founders scaling across North America.",
            ]
        )
        nested = tmp_path / "private_dir" / "cloudpulse_deck.pdf"
        nested.parent.mkdir(parents=True)
        nested.write_bytes(pdf_bytes)

        doc = load_document(nested)
        assert doc.source_name == "cloudpulse_deck.pdf"
        assert doc.sha256_short == hashlib.sha256(pdf_bytes).hexdigest()[:12]
        assert doc.language is Language.EN
        assert doc.truncated is False
        assert doc.section_ids == ["S1", "S2", "S3"]
        assert [s.page for s in doc.sections] == [1, 2, 3]
        assert doc.sections[0].title == "Executive Overview"
        assert "$4.0M ARR" in doc.sections[0].text
        assert "24 months" in doc.sections[1].text

    def test_large_section_and_multi_paragraph_chunking(self) -> None:
        long_para = " ".join(["Enterprise revenue retention remains strong."] * 80)
        multi_para = "\n\n".join(
            [f"Paragraph {i}: recurring gross margin expansion." for i in range(20)]
        )
        sections = split_into_sections(
            f"# Deep Dive\n\n{long_para}\n\n## Details\n\n{multi_para}",
            max_section_chars=350,
        )
        assert len(sections) >= 5
        assert sections[0].id == "S1"
        assert all(len(s.text) <= 350 for s in sections)


class TestIngestionEdgeCases:
    def test_missing_directory_and_unsupported_extension(self, tmp_path: Path) -> None:
        missing = tmp_path / "secret_dir" / "missing_deck.md"
        with pytest.raises(IngestionError) as exc_info:
            load_document(missing)
        assert "missing_deck.md" in str(exc_info.value)
        assert "secret_dir" not in str(exc_info.value)

        dir_as_md = tmp_path / "folder.md"
        dir_as_md.mkdir()
        with pytest.raises(IngestionError, match="not a regular file"):
            load_document(dir_as_md)

        docx_file = tmp_path / "pitch.docx"
        docx_file.write_bytes(b"PK\x03\x04fake-docx")
        with pytest.raises(IngestionError, match="Unsupported file extension"):
            load_document(docx_file)

        no_ext = tmp_path / "README"
        no_ext.write_text("hello", encoding="utf-8")
        with pytest.raises(IngestionError, match="<none>"):
            load_document(no_ext)

    def test_empty_whitespace_binary_and_corrupt_or_encrypted_pdf(
        self,
        tmp_path: Path,
        pdf_builder: Callable[..., bytes],
    ) -> None:
        empty_md = tmp_path / "empty.md"
        empty_md.write_bytes(b"")
        with pytest.raises(IngestionError, match="empty"):
            load_document(empty_md)

        ws_txt = tmp_path / "blank.txt"
        ws_txt.write_text("   \n\t  \n", encoding="utf-8")
        with pytest.raises(IngestionError, match="whitespace"):
            load_document(ws_txt)

        bin_txt = tmp_path / "binary.txt"
        bin_txt.write_bytes(b"hello\x00world")
        with pytest.raises(IngestionError, match="binary"):
            load_document(bin_txt)

        corrupt_pdf = tmp_path / "corrupt.pdf"
        corrupt_pdf.write_bytes(b"%PDF-1.4\ngarbage-not-a-valid-xref")
        with pytest.raises(IngestionError):
            load_document(corrupt_pdf)

        blank_pdf = tmp_path / "blank_pages.pdf"
        blank_pdf.write_bytes(pdf_builder(["", ""]))
        with pytest.raises(IngestionError, match="no extractable text"):
            load_document(blank_pdf)

        enc_pdf = tmp_path / "locked.pdf"
        enc_pdf.write_bytes(pdf_builder(["Secret text"], password="test-password"))
        with pytest.raises(IngestionError, match="encrypted"):
            load_document(enc_pdf)

    def test_oversized_file_and_inline_errors(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(loader_mod, "MAX_FILE_BYTES", 128)
        big_md = tmp_path / "oversized.md"
        big_md.write_text("# Big Deck\n" + ("A" * 300), encoding="utf-8")
        with pytest.raises(IngestionError, match="exceeds maximum size"):
            load_document(big_md)

        with pytest.raises(IngestionError, match="exceeds maximum size"):
            load_document_from_text("# Big\n" + ("B" * 300), source_name="inline.md")

        with pytest.raises(IngestionError, match="NUL bytes"):
            load_document_from_text("bad\x00text", source_name="inline.md")

        with pytest.raises(IngestionError, match="is empty"):
            load_document_from_text("   \n  ", source_name="inline.md")

        with pytest.raises(IngestionError, match="Invalid document source name"):
            load_document_from_text("Valid content", source_name=".")

    def test_truncation_at_max_chars_for_markdown_and_pdf(
        self,
        tmp_path: Path,
        pdf_builder: Callable[..., bytes],
    ) -> None:
        long_md = tmp_path / "long_pitch.md"
        long_md.write_text(
            "# Overview\n" + ("\n".join(f"Line {i}: recurring SaaS growth." for i in range(120))),
            encoding="utf-8",
        )
        doc_md = load_document(long_md, max_chars=500)
        assert doc_md.truncated is True
        assert doc_md.char_count <= 500

        pdf_file = tmp_path / "long_pitch.pdf"
        pdf_file.write_bytes(
            pdf_builder(
                [
                    "# Page 1\n" + ("Revenue and margin expansion details. " * 12),
                    "# Page 2\n" + ("Additional cohort retention analytics. " * 12),
                ]
            )
        )
        doc_pdf = load_document(pdf_file, max_chars=250, run_security_scan=False)
        assert doc_pdf.truncated is True
        assert doc_pdf.char_count <= 250

    def test_language_detection_and_overrides(self) -> None:
        en_text = (
            "Our SaaS company has strong revenue growth, low monthly churn, and 20 months runway."
        )
        fr_text = (
            "Notre société affiche une forte croissance du chiffre d'affaires, une marge brute "
            "solide et une trésorerie disponible de 18 mois."
        )
        assert detect_language(en_text) is Language.EN
        assert detect_language(fr_text) is Language.FR
        assert detect_language("") is Language.EN
        assert detect_language("12345 67890") is Language.EN
        assert detect_language(en_text, override=Language.FR) is Language.FR
        assert detect_language(fr_text, override="en") is Language.EN
        assert detect_language(fr_text, override="auto") is Language.FR
