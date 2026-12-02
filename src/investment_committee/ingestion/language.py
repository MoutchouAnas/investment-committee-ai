"""Lightweight deterministic FR/EN language detection (stop-word & accent density, zero deps)."""

from __future__ import annotations

import re
from typing import Final

from investment_committee.schemas import Language

__all__ = ["detect_language"]

_WORD_RE: Final = re.compile(r"[a-zàâäçéèêëîïôöùûüÿœæ]+")
_FR_ACCENT_RE: Final = re.compile(r"[àâçéèêëîïôùûüÿœæ]")

_FR_STOPWORDS: Final = frozenset(
    {
        "le",
        "la",
        "les",
        "de",
        "des",
        "du",
        "un",
        "une",
        "dans",
        "pour",
        "avec",
        "sur",
        "par",
        "plus",
        "sont",
        "est",
        "aux",
        "au",
        "cette",
        "ces",
        "nous",
        "notre",
        "nos",
        "leur",
        "leurs",
        "mais",
        "donc",
        "entre",
        "depuis",
        "chez",
        "trésorerie",
        "tresorerie",
        "marché",
        "marche",
        "mois",
        "chiffre",
        "affaires",
        "marge",
        "brute",
        "croissance",
        "clients",
        "entreprise",
        "société",
        "societe",
        "valorisation",
        "financement",
        "besoin",
        "équipe",
        "equipe",
        "mensuel",
        "annuel",
        "revenus",
    }
)

_EN_STOPWORDS: Final = frozenset(
    {
        "the",
        "and",
        "with",
        "for",
        "from",
        "that",
        "this",
        "are",
        "was",
        "were",
        "have",
        "has",
        "our",
        "their",
        "into",
        "over",
        "through",
        "while",
        "between",
        "market",
        "revenue",
        "months",
        "customers",
        "growth",
        "margin",
        "gross",
        "runway",
        "burn",
        "cash",
        "business",
        "company",
        "team",
        "product",
        "pricing",
        "churn",
        "payback",
        "monthly",
        "annual",
        "valuation",
    }
)


def detect_language(text: str, override: Language | str | None = None) -> Language:
    """Detect whether ``text`` is French or English, honouring an optional override."""
    if override is not None:
        if isinstance(override, Language):
            return override
        cleaned = override.strip().lower()
        if cleaned and cleaned != "auto":
            return Language(cleaned)

    if not text or not text.strip():
        return Language.EN

    lowered = text.lower()
    words = _WORD_RE.findall(lowered)
    if not words:
        return Language.EN

    fr_hits = sum(1 for w in words if w in _FR_STOPWORDS)
    en_hits = sum(1 for w in words if w in _EN_STOPWORDS)
    accent_hits = len(_FR_ACCENT_RE.findall(lowered))

    # Accented characters provide a secondary signal for short French snippets.
    fr_score = float(fr_hits) + min(float(accent_hits) * 0.35, max(3.0, len(words) * 0.08))
    en_score = float(en_hits)

    if fr_score > en_score:
        return Language.FR
    return Language.EN
