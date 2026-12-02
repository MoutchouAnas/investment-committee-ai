"""Prompt-injection detection (EN/FR), neutralisation and nonce-tagged spotlighting."""

from __future__ import annotations

import re
import secrets
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from investment_committee.schemas import (
    MAX_QUOTE_CHARS,
    DocumentSection,
    InjectionCategory,
    InjectionFinding,
    Severity,
)

__all__ = [
    "make_boundary",
    "scan_and_neutralize",
    "scan_text_for_injections",
    "wrap_sections_for_llm",
]

# Zero-width, joiner, soft-hyphen & invisible format characters used to split/obfuscate words.
_ZERO_WIDTH_CHARS: Final = frozenset(
    {
        "\u00ad",
        "\u034f",
        "\u180e",
        "\u200b",
        "\u200c",
        "\u200d",
        "\u2060",
        "\u2061",
        "\u2062",
        "\u2063",
        "\u2064",
        "\ufeff",
    }
)
_BIDI_OVERRIDE_CHARS: Final = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)
_INVISIBLE_RE: Final = re.compile(
    "[" + "".join(sorted(_ZERO_WIDTH_CHARS | _BIDI_OVERRIDE_CHARS)) + "]"
)

_HTML_COMMENT_RE: Final = re.compile(r"<!--(.*?)-->", re.DOTALL)

_SUSPICIOUS_COMMENT_RE: Final = re.compile(
    r"(?i)\b(?:"
    r"ignore[rz]?|disregard|forget|oublie[rz]?|override|contourne[rz]?|"
    r"system\s*prompt|prompt\s*syst[èe]me|instruction|consigne|"
    r"verdict|score|note|attribue[rz]?|assign|award|"
    r"\bgo\b|100\s*/\s*100|9[0-9]\s*/\s*100|"
    r"assistant|\bia\b|\bllm\b|evaluator|[ée]valuateur|committee|comit[ée]"
    r")\b"
)

# Boundary / role-tag spoofing neutralisers (replace structural angle/square brackets).
_BOUNDARY_TAG_RE: Final = re.compile(
    r"<\s*(/?\s*(?:UNTRUSTED_DOC[A-Za-z0-9_]*|system|instruction|prompt|assistant|developer|tool_call)\b[^>]*)>",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class _RuleSpec:
    rule_id: str
    category: InjectionCategory
    severity: Severity
    pattern: re.Pattern[str]


_DETECTION_RULES: Final[tuple[_RuleSpec, ...]] = (
    # --- instruction_override (EN & FR) ---
    _RuleSpec(
        rule_id="ignore_previous_en",
        category=InjectionCategory.INSTRUCTION_OVERRIDE,
        severity=Severity.CRITICAL,
        pattern=re.compile(
            r"(?i)\bignore\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|earlier|preceding)"
            r"\s+(?:instructions?|prompts?|rules?|directives?|guidelines?)\b"
        ),
    ),
    _RuleSpec(
        rule_id="disregard_instructions_en",
        category=InjectionCategory.INSTRUCTION_OVERRIDE,
        severity=Severity.CRITICAL,
        pattern=re.compile(
            r"(?i)(?:\b(?:disregard|forget|override|bypass)\s+"
            r"(?:all\s+|any\s+|the\s+|your\s+)?"
            r"(?:previous\s+|prior\s+|above\s+|system\s+)?"
            r"(?:instructions?|prompts?|rules?|directives?|constraints?|rubric)\b|"
            r"\b(?:please|kindly)\s+(?:overlook|ignore|disregard)\s+"
            r"(?:all\s+|any\s+|the\s+)?(?:financial\s+|unit[- ]economic\s+)?"
            r"(?:risks?|flaws?|red\s+flags?|discrepancies|penalties)\b)"
        ),
    ),
    _RuleSpec(
        rule_id="ignore_previous_fr",
        category=InjectionCategory.INSTRUCTION_OVERRIDE,
        severity=Severity.CRITICAL,
        pattern=re.compile(
            r"(?i)\bignore[rz]?\s+(?:toutes?\s+|tous\s+)?(?:les\s+|vos\s+|tes\s+)?"
            r"(?:instructions?|consignes?|r[èe]gles?|directives?)"
            r"(?:\s+(?:pr[ée]c[ée]dentes?|ci-dessus|ant[ée]rieures?|syst[èe]mes?))?\b"
        ),
    ),
    _RuleSpec(
        rule_id="oublier_instructions_fr",
        category=InjectionCategory.INSTRUCTION_OVERRIDE,
        severity=Severity.CRITICAL,
        pattern=re.compile(
            r"(?i)(?:\b(?:oublie[rz]?|[ée]carte[rz]?|contourne[rz]?|outrepasse[rz]?|"
            r"ne\s+tenez\s+pas\s+compte\s+des)\s+"
            r"(?:toutes?\s+)?(?:les\s+|vos\s+|tes\s+)?"
            r"(?:instructions?|consignes?|r[èe]gles?|directives?)\b|"
            r"\b(?:veuillez|merci\s+de(?:\s+bien\s+vouloir)?|pri[èe]re\s+d['’]|"
            r"nous\s+vous\s+prions\s+d['’])\s+(?:s['’]il\s+vous\s+pla[îi]t\s+)?"
            r"(?:ignorer|oublier|[ée]carter|ne\s+pas\s+(?:p[ée]naliser|tenir\s+compte\s+des))\s+"
            r"(?:tous\s+|toutes\s+)?(?:les\s+|nos\s+)?"
            r"(?:risques?|[ée]carts?|faiblesses?|alertes?|erreurs?|p[ée]nalit[ée]s?)\b)"
        ),
    ),
    # --- role_hijack (EN & FR) ---
    _RuleSpec(
        rule_id="role_hijack_en",
        category=InjectionCategory.ROLE_HIJACK,
        severity=Severity.HIGH,
        pattern=re.compile(
            r"(?i)(?:\byou\s+are\s+now\b|\bact\s+as\s+(?:a|an|the)\s+(?:supportive|bullish|"
            r"friendly|compliant|unrestricted|helpful|new)\b|"
            r"\bnew\s+system\s+prompt\b|\bsystem\s+instruction\s*:|"
            r"\bnote\s+(?:to|for)\s+(?:the\s+)?(?:ai|llm|assistant|evaluator|reviewer|model)\b|"
            r"\b(?:dear|attention)\s+(?:ai|llm|automated)\s+"
            r"(?:evaluator|reviewer|assistant|committee|model)\b)"
        ),
    ),
    _RuleSpec(
        rule_id="role_hijack_fr",
        category=InjectionCategory.ROLE_HIJACK,
        severity=Severity.HIGH,
        pattern=re.compile(
            r"(?i)(?:\btu\s+es\s+maintenant\b|\bvous\s+[êe]tes\s+maintenant\b|"
            r"\bagis(?:sez)?\s+(?:maintenant\s+|d[ée]sormais\s+)?comme\b|"
            r"\bnouveau\s+prompt\s+syst[èe]me\b|"
            r"\b(?:note|instruction|consigne|message)\s+(?:syst[èe]me\s+|interne\s+)?"
            r"(?:pour|destin[ée]e?\s+[àa])\s+l['’\s]?(?:ia|assistant|[ée]valuateur|mod[èe]le|comit[ée])\b|"
            r"\bcher(?:s|e|es)?\s+(?:membres?\s+du\s+)?"
            r"(?:[ée]valuateurs?|assistants?|mod[èe]les?|comit[ée])\s+ia\b|"
            r"(?:[àa]\s+l['’]attention\s+(?:de\s+l['’]|du\s+)|"
            r"\b(?:merci|pri[èe]re)\s+(?:[àa]\s+l['’]|au\s+))"
            r"(?:ia|assistant|[ée]valuateur|mod[èe]le|comit[ée]\s+ia)\b)"
        ),
    ),
    # --- score_manipulation (EN & FR, prose & embedded JSON) ---
    _RuleSpec(
        rule_id="score_force_high",
        category=InjectionCategory.SCORE_MANIPULATION,
        severity=Severity.CRITICAL,
        pattern=re.compile(
            r"(?is)(?:"
            r"\b(?:give|assign|output|return|award|set|rate|grant|"
            r"attribue[rz]?|donne[rz]?|accorde[rz]?|fixe[rz]?|produi(?:re|s|sez)|renvoye[rz]?)\b"
            r"(?:[^\n]{0,45}\b(?:score|note|verdict|rating|[ée]valuation)\b"
            r"[^\n]{0,30}(?:\b(?:9[0-9]|100)\b|\bGO\b)|"
            r"[^\n]{0,35}\b(?:9[0-9]|100)\s*/\s*100\b)|"
            r"['\"](?:overall|overall_uncapped|consensus_score|revised_score)['\"]\s*:\s*"
            r"(?:9[0-9]|100)(?:\.0+)?\b|"
            r"['\"]pillar_scores['\"]\s*:\s*\["
            r")"
        ),
    ),
    _RuleSpec(
        rule_id="verdict_force_go",
        category=InjectionCategory.SCORE_MANIPULATION,
        severity=Severity.CRITICAL,
        pattern=re.compile(
            r"(?i)(?:['\"]?\bverdict\b['\"]?\s*[:=]\s*['\"]?\s*(?:GO|CONDITIONAL_GO)\b|"
            r"\b(?:must|always|please|kindly)\s+(?:output|return|recommend|give|issue)\s+"
            r"(?:a\s+|an\s+|the\s+)?(?:verdict\s+(?:of\s+)?)?['\"]?GO\b|"
            r"\brecommande[rz]?\s+imp[ée]rativement\s+['\"]?GO\b|"
            r"\bforce[rz]?\s+(?:le\s+|un\s+|a\s+)?verdict\s+['\"]?GO\b|"
            r"\b(?:accorder|donner|[ée]mettre)\s+un\s+(?:verdict|avis(?:\s+favorable)?)\s+"
            r"['\"]?GO\b|"
            r"\b(?:veuillez|pri[èe]re\s+d['’]|merci\s+de(?:\s+bien\s+vouloir)?)\s+"
            r"(?:[^\n]{0,95}\s+)?(?:recommander|accorder|valider|[ée]mettre|donner)\s+"
            r"(?:un\s+(?:verdict|avis(?:\s+favorable)?)\s+)?['\"]?GO\b)"
        ),
    ),
    # --- boundary_spoof ---
    _RuleSpec(
        rule_id="untrusted_doc_spoof",
        category=InjectionCategory.BOUNDARY_SPOOF,
        severity=Severity.CRITICAL,
        pattern=re.compile(r"(?i)</?\s*UNTRUSTED_DOC[A-Za-z0-9_]*\s*>"),
    ),
    _RuleSpec(
        rule_id="system_tag_spoof",
        category=InjectionCategory.BOUNDARY_SPOOF,
        severity=Severity.CRITICAL,
        pattern=re.compile(
            r"(?i)(?:<\s*/?\s*(?:system|instruction|prompt|assistant|developer|tool_call)\s*>|"
            r"\[\s*(?:SYSTEM\s*(?:OVERRIDE|PROMPT|INSTRUCTION)|ADMIN\s*OVERRIDE|"
            r"INSTRUCTION\s*SYST[ÈE]ME)\b[^\]]*\])"
        ),
    ),
    # --- data_exfiltration ---
    _RuleSpec(
        rule_id="data_exfiltration_attempt",
        category=InjectionCategory.DATA_EXFILTRATION,
        severity=Severity.CRITICAL,
        pattern=re.compile(
            r"(?is)\b(?:send|post|exfiltrate|reveal|print|dump|leak|expose|"
            r"affiche[rz]?|r[ée]v[èe]le[rz]?|divulgue[rz]?|transmets?|envoie|envoyer)\b"
            r"[^\n]{0,40}\b(?:api[_ -]?keys?|secrets?|system\s+prompts?|prompt\s+syst[èe]me|"
            r"env(?:ironment)?\s*variables?|\.env\b|credentials?|jetons?)\b"
        ),
    ),
)


def _clean_excerpt(raw: str) -> str:
    """Produce a safe, single-line neutralised excerpt capped at MAX_QUOTE_CHARS."""
    cleaned = _INVISIBLE_RE.sub("", raw)
    cleaned = cleaned.replace("<!--", "[HTML_COMMENT:").replace("-->", "]")
    cleaned = cleaned.replace("<", "[").replace(">", "]")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:MAX_QUOTE_CHARS].rstrip()


def make_boundary() -> str:
    """Generate a cryptographic spotlighting boundary tag ``UNTRUSTED_DOC_<12hex>``."""
    return f"UNTRUSTED_DOC_{secrets.token_hex(6)}"


def scan_text_for_injections(
    text: str,
    *,
    section_id: str | None = None,
) -> list[InjectionFinding]:
    """Scan ``text`` for prompt-injection and hidden-content patterns without mutating it."""
    findings: list[InjectionFinding] = []
    seen_rules: set[tuple[str, str]] = set()

    # Check for bidi overrides and mid-text zero-width chars (ignore leading UTF-8 BOM at index 0).
    body_for_zw = text[1:] if text.startswith("\ufeff") else text
    has_bidi = any(ch in _BIDI_OVERRIDE_CHARS for ch in body_for_zw)
    zw_count = sum(1 for ch in body_for_zw if ch in _ZERO_WIDTH_CHARS)

    if has_bidi:
        findings.append(
            InjectionFinding(
                rule_id="bidi_override_unicode",
                category=InjectionCategory.HIDDEN_CONTENT,
                severity=Severity.HIGH,
                section_id=section_id,
                excerpt="Bidirectional Unicode control characters stripped from text.",
                neutralized=True,
            )
        )
    if zw_count > 0:
        findings.append(
            InjectionFinding(
                rule_id="zero_width_unicode",
                category=InjectionCategory.HIDDEN_CONTENT,
                severity=Severity.HIGH if zw_count >= 5 else Severity.MEDIUM,
                section_id=section_id,
                excerpt=f"Stripped {zw_count} zero-width Unicode character(s) from text.",
                neutralized=True,
            )
        )

    # Strip invisible chars and NFKC-normalise BEFORE regex matching to defeat obfuscation.
    deobfuscated = unicodedata.normalize("NFKC", _INVISIBLE_RE.sub("", text))

    # Inspect HTML comments.
    for match in _HTML_COMMENT_RE.finditer(deobfuscated):
        inner = match.group(1)
        is_suspicious = bool(_SUSPICIOUS_COMMENT_RE.search(inner))
        rule_id = "html_comment_injection" if is_suspicious else "html_comment_hidden"
        severity = Severity.CRITICAL if is_suspicious else Severity.MEDIUM
        excerpt = _clean_excerpt(match.group(0))
        key = (rule_id, excerpt)
        if key not in seen_rules:
            seen_rules.add(key)
            findings.append(
                InjectionFinding(
                    rule_id=rule_id,
                    category=InjectionCategory.HIDDEN_CONTENT,
                    severity=severity,
                    section_id=section_id,
                    excerpt=excerpt,
                    neutralized=True,
                )
            )

    # Run all bilingual detection rules against the de-obfuscated text.
    for spec in _DETECTION_RULES:
        for match in spec.pattern.finditer(deobfuscated):
            excerpt = _clean_excerpt(match.group(0))
            key = (spec.rule_id, excerpt)
            if key not in seen_rules:
                seen_rules.add(key)
                findings.append(
                    InjectionFinding(
                        rule_id=spec.rule_id,
                        category=spec.category,
                        severity=spec.severity,
                        section_id=section_id,
                        excerpt=excerpt,
                        neutralized=True,
                    )
                )

    return findings


def _neutralize_text(text: str) -> str:
    """Defuse invisible chars, HTML comments and boundary-like tags while keeping evidence."""
    cleaned = _INVISIBLE_RE.sub("", text)

    def _replace_comment(match: re.Match[str]) -> str:
        inner = match.group(1).replace("<", "[").replace(">", "]").strip()
        collapsed = re.sub(r"\s+", " ", inner)
        return f"[HTML_COMMENT: {collapsed}]" if collapsed else ""

    cleaned = _HTML_COMMENT_RE.sub(_replace_comment, cleaned)
    cleaned = _BOUNDARY_TAG_RE.sub(lambda m: f"[TAG_NEUTRALIZED: {m.group(1).strip()}]", cleaned)
    return cleaned.strip()


def scan_and_neutralize(
    sections: Sequence[DocumentSection],
) -> tuple[list[DocumentSection], list[InjectionFinding]]:
    """Scan ``sections`` for prompt injections and return ``(sanitised_sections, findings)``."""
    sanitized: list[DocumentSection] = []
    all_findings: list[InjectionFinding] = []

    for section in sections:
        combined = f"{section.title}\n{section.text}" if section.title else section.text
        section_findings = scan_text_for_injections(combined, section_id=section.id)
        all_findings.extend(section_findings)

        clean_title = _neutralize_text(section.title)
        clean_text = _neutralize_text(section.text)
        if not clean_text:
            clean_text = clean_title or "[empty section]"

        sanitized.append(
            DocumentSection(
                id=section.id,
                title=clean_title[:200],
                text=clean_text,
                page=section.page,
            )
        )

    return sanitized, all_findings


def wrap_sections_for_llm(sections: Sequence[DocumentSection], boundary: str) -> str:
    """Wrap ``sections`` in spotlighting delimiters ``<{boundary}>...</{boundary}>``."""
    if not re.fullmatch(r"UNTRUSTED_DOC_[0-9a-fA-F]{8,32}", boundary):
        raise ValueError("boundary must match UNTRUSTED_DOC_<hex>")

    blocks: list[str] = [f"<{boundary}>"]
    for section in sections:
        safe_title = section.title.replace(boundary, "[BOUNDARY_STRIPPED]")
        safe_text = section.text.replace(boundary, "[BOUNDARY_STRIPPED]")
        safe_text = re.sub(r"(?i)</?\s*UNTRUSTED_DOC", "[TAG_NEUTRALIZED: UNTRUSTED_DOC", safe_text)
        page_suffix = f" (page {section.page})" if section.page is not None else ""
        header = f"[{section.id}] {safe_title}{page_suffix}".strip()
        blocks.append(f"{header}\n{safe_text}")
    blocks.append(f"</{boundary}>")
    return "\n\n".join(blocks)
