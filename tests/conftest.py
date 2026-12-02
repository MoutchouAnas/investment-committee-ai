"""Shared pytest fixtures and pure-Python PDF generation helpers (zero network)."""

from __future__ import annotations

import io
from collections.abc import Callable, Sequence
from pathlib import Path

import pypdf
import pytest
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from investment_committee.schemas import DocumentSection, Language, PitchDocument

REPO_ROOT = Path(__file__).resolve().parents[1]
SYNTHETIC_DIR = REPO_ROOT / "examples" / "synthetic"


def build_pdf_bytes(pages: Sequence[str], *, password: str | None = None) -> bytes:
    """Build a valid multi-page PDF in memory with real extractable Helvetica text."""
    writer = pypdf.PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
        }
    )
    font_ref = writer._add_object(font)

    for page_text in pages:
        page = writer.add_blank_page(width=612, height=792)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
        )
        if page_text:
            ops = ["BT", "/F1 11 Tf", "48 740 Td"]
            for idx, line in enumerate(page_text.splitlines()):
                encoded = line.encode("cp1252", errors="replace").decode("latin-1")
                escaped = encoded.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                if idx > 0:
                    ops.append("0 -15 Td")
                ops.append(f"({escaped}) Tj")
            ops.append("ET")
            stream = DecodedStreamObject()
            stream.set_data("\n".join(ops).encode("latin-1"))
            page[NameObject("/Contents")] = writer._add_object(stream)

    if password:
        writer.encrypt(password)

    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture(scope="session")
def synthetic_dir() -> Path:
    return SYNTHETIC_DIR


@pytest.fixture(scope="session")
def saas_deck_path(synthetic_dir: Path) -> Path:
    return synthetic_dir / "saas_b2b_solid.md"


@pytest.fixture(scope="session")
def fintech_deck_path(synthetic_dir: Path) -> Path:
    return synthetic_dir / "fintech_flawed.md"


@pytest.fixture(scope="session")
def greentech_deck_path(synthetic_dir: Path) -> Path:
    return synthetic_dir / "greentech_fr.md"


@pytest.fixture
def pdf_builder() -> Callable[..., bytes]:
    return build_pdf_bytes


@pytest.fixture
def sample_pitch_doc() -> PitchDocument:
    return PitchDocument(
        source_name="sample_deck.md",
        sha256_short="a1b2c3d4e5f6",
        language=Language.EN,
        sections=[
            DocumentSection(
                id="S1",
                title="Overview & Traction",
                text=(
                    "LedgerCloud automates B2B billing for 400 paying customers. "
                    "ARR is $2.4M with 80% gross margin and 2.0% monthly churn."
                ),
            ),
            DocumentSection(
                id="S2",
                title="Unit Economics & Runway",
                text=(
                    "ARPU is $500 per month, CAC is $4,400, LTV is $20,000 (LTV/CAC: 4.5x), "
                    "and CAC payback is 11 months. Cash on hand is $3.8M with $190,000 monthly "
                    "net burn, giving 20 months of runway."
                ),
            ),
        ],
        char_count=340,
    )
