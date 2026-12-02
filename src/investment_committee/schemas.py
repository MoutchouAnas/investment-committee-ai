"""Data contracts for investment-committee-ai (Pydantic v2).

This module is the single source of truth shared by every layer of the pipeline
(ingestion, security gate, financial fact-check, agents, debate, scoring, reports).

Two families of models live here:

* **Contract models** (:class:`ContractModel` subclasses) are the strict, validated domain
  objects that flow through the pipeline and end up in the JSON report. They use
  ``extra="forbid"`` so that any unexpected key is a bug, never silently accepted.
* **Draft models** (:class:`DraftModel` subclasses, suffix ``Draft``) are the lenient boundary
  for *untrusted* LLM JSON output. They ignore unknown keys, coerce sloppy enum spellings,
  clamp numbers, clip over-long strings and truncate over-long lists. Each draft exposes a
  ``to_*`` method that converts it into a strict contract model, assigning identifiers and
  agent roles **in code** (the LLM never chooses its own identity or IDs).

Design rules enforced here:

* The investment verdict is *not* part of any LLM-facing draft: it is computed by
  ``scoring.py`` from deterministic rules, so a prompt injection cannot force a ``GO``.
* No absolute paths are ever stored: :attr:`PitchDocument.source_name` must be a basename.
* Quotes are capped at :data:`MAX_QUOTE_CHARS`; a citation is only trusted once the citation
  verifier has set ``verified=True`` after finding the quote verbatim in the source section.

Unit conventions for :class:`FinancialMetric` values: currency amounts are absolute units
(``1_200_000`` not ``1.2``), percentages are expressed in percent (``72.0`` means 72 %),
durations are in months, ratios are plain multiples (``3.1`` means 3.1x).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Any, Final, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

__all__ = [
    # constants
    "SCHEMA_VERSION",
    "SHA256_SHORT_LEN",
    "MAX_QUOTE_CHARS",
    "MAX_TITLE_CHARS",
    "MAX_SHORT_TEXT_CHARS",
    "MAX_TEXT_CHARS",
    "MAX_CITATIONS_PER_ITEM",
    "MAX_FINDINGS_PER_REVIEW",
    "MAX_RISKS_PER_REVIEW",
    "MAX_TRAP_QUESTIONS",
    "MAX_MEMO_BULLETS",
    "REVIEWER_ROLES",
    "SECTION_ID_PATTERN",
    # enums
    "Language",
    "Pillar",
    "Severity",
    "AgentRole",
    "Stance",
    "Verdict",
    "CheckStatus",
    "InjectionCategory",
    "MetricName",
    "MetricUnit",
    # base classes
    "ContractModel",
    "DraftModel",
    # contract models
    "DocumentSection",
    "InjectionFinding",
    "PitchDocument",
    "Citation",
    "Finding",
    "Risk",
    "TrapQuestion",
    "PillarScore",
    "AgentReview",
    "FinancialMetric",
    "FinancialCheck",
    "FinancialFacts",
    "PillarDivergence",
    "DebateTurn",
    "DebateRound",
    "ICMemo",
    "TriggeredRule",
    "PillarBreakdown",
    "Scorecard",
    "ReportMetadata",
    "CommitteeReport",
    # draft (LLM output) models
    "CitationDraft",
    "PillarScoreDraft",
    "FindingDraft",
    "RiskDraft",
    "TrapQuestionDraft",
    "AgentReviewDraft",
    "DebateTurnDraft",
    "RoundResolutionDraft",
    "ICMemoDraft",
    # helpers
    "compact_json_schema",
    "utc_now_iso",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SCHEMA_VERSION: Final = "1.0"
"""Version of the JSON report contract. Bump on any breaking change."""

SHA256_SHORT_LEN: Final = 12
"""Number of leading hex chars of the document SHA-256 kept in reports."""

MAX_QUOTE_CHARS: Final = 240
MAX_TITLE_CHARS: Final = 160
MAX_SHORT_TEXT_CHARS: Final = 1_000
MAX_TEXT_CHARS: Final = 4_000
MAX_SECTION_TITLE_CHARS: Final = 200
MAX_CITATIONS_PER_ITEM: Final = 6
MAX_FINDINGS_PER_REVIEW: Final = 20
MAX_RISKS_PER_REVIEW: Final = 15
MAX_TRAP_QUESTIONS: Final = 10
MAX_MEMO_BULLETS: Final = 10

SECTION_ID_PATTERN: Final = r"^S[1-9][0-9]{0,3}$"
_SECTION_ID_RE: Final = re.compile(SECTION_ID_PATTERN)
_ITEM_ID_PATTERN: Final = r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)*$"
_SNAKE_PATTERN: Final = r"^[a-z][a-z0-9_]*$"


# ---------------------------------------------------------------------------
# Enums (lenient parsing: case / spacing / punctuation insensitive + small alias tables)
# ---------------------------------------------------------------------------


def _normalize_token(value: str) -> str:
    """Normalise an enum-ish token: ``"Moat & GTM"`` -> ``"moat_gtm"``, ``"N/A"`` -> ``"n/a"``."""
    return re.sub(r"[^a-z0-9/]+", "_", value.strip().lower()).strip("_")


class _LenientStrEnum(StrEnum):
    """``StrEnum`` that also accepts case/spacing variants and per-enum aliases.

    Pydantic calls ``_missing_`` when the raw value is not an exact member value, so both
    strict contract models and LLM drafts benefit from tolerant spelling.
    """

    @classmethod
    def _aliases(cls) -> Mapping[str, str]:
        return {}

    @classmethod
    def _missing_(cls, value: object) -> Self | None:
        if not isinstance(value, str):
            return None
        key = _normalize_token(value)
        key = cls._aliases().get(key, key)
        for member in cls:
            if _normalize_token(member.value) == key:
                return member
        return None


class Language(_LenientStrEnum):
    """Detected document language (reports are rendered in the same language)."""

    EN = "en"
    FR = "fr"

    @classmethod
    def _aliases(cls) -> Mapping[str, str]:
        return _LANGUAGE_ALIASES


_LANGUAGE_ALIASES: Final[Mapping[str, str]] = {
    "english": "en",
    "anglais": "en",
    "french": "fr",
    "francais": "fr",
    "fran_ais": "fr",
}


class Pillar(_LenientStrEnum):
    """The six scoring pillars. Weights live in :mod:`investment_committee.prompts.rubric`."""

    MARKET = "market"
    MOAT_GTM = "moat_gtm"
    UNIT_ECONOMICS = "unit_economics"
    FINANCIAL_CONSISTENCY = "financial_consistency"
    VALUE_PROPOSITION = "value_proposition"
    EXECUTION_TEAM = "execution_team"

    @classmethod
    def _aliases(cls) -> Mapping[str, str]:
        return _PILLAR_ALIASES

    @property
    def label(self) -> str:
        """English display label (e.g. ``"Moat & GTM"``)."""
        return _PILLAR_LABELS[self][Language.EN]

    def label_for(self, language: Language) -> str:
        """Display label in the requested language."""
        return _PILLAR_LABELS[self][language]


_PILLAR_ALIASES: Final[Mapping[str, str]] = {
    "market_size": "market",
    "market_opportunity": "market",
    "marche": "market",
    "march": "market",
    "moat": "moat_gtm",
    "gtm": "moat_gtm",
    "go_to_market": "moat_gtm",
    "moat_and_gtm": "moat_gtm",
    "moat_go_to_market": "moat_gtm",
    "competition": "moat_gtm",
    "unit_econ": "unit_economics",
    "economics": "unit_economics",
    "economie_unitaire": "unit_economics",
    "financials": "financial_consistency",
    "financial": "financial_consistency",
    "finance": "financial_consistency",
    "financial_plan": "financial_consistency",
    "coherence_financiere": "financial_consistency",
    "value_prop": "value_proposition",
    "value": "value_proposition",
    "product": "value_proposition",
    "proposition_de_valeur": "value_proposition",
    "team": "execution_team",
    "execution": "execution_team",
    "execution_and_team": "execution_team",
    "team_execution": "execution_team",
    "equipe": "execution_team",
}

_PILLAR_LABELS: Final[Mapping[Pillar, Mapping[Language, str]]] = {
    Pillar.MARKET: {Language.EN: "Market", Language.FR: "Marché"},
    Pillar.MOAT_GTM: {Language.EN: "Moat & GTM", Language.FR: "Avantage concurrentiel & GTM"},
    Pillar.UNIT_ECONOMICS: {Language.EN: "Unit Economics", Language.FR: "Économie unitaire"},
    Pillar.FINANCIAL_CONSISTENCY: {
        Language.EN: "Financial Consistency",
        Language.FR: "Cohérence financière",
    },
    Pillar.VALUE_PROPOSITION: {
        Language.EN: "Value Proposition",
        Language.FR: "Proposition de valeur",
    },
    Pillar.EXECUTION_TEAM: {Language.EN: "Execution & Team", Language.FR: "Exécution & Équipe"},
}


class Severity(_LenientStrEnum):
    """Qualitative severity of a finding, financial check or injection attempt."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @classmethod
    def _aliases(cls) -> Mapping[str, str]:
        return _SEVERITY_ALIASES

    @property
    def rank(self) -> int:
        """Ordinal rank, 1 (low) .. 4 (critical), for sorting and comparisons."""
        return _SEVERITY_RANK[self]


_SEVERITY_ALIASES: Final[Mapping[str, str]] = {
    "minor": "low",
    "faible": "low",
    "med": "medium",
    "moderate": "medium",
    "moyen": "medium",
    "moyenne": "medium",
    "major": "high",
    "elevee": "high",
    "lev_e": "high",
    "blocker": "critical",
    "critique": "critical",
}

_SEVERITY_RANK: Final[Mapping[Severity, int]] = {
    Severity.LOW: 1,
    Severity.MEDIUM: 2,
    Severity.HIGH: 3,
    Severity.CRITICAL: 4,
}


class AgentRole(_LenientStrEnum):
    """Committee members. ``IC_CHAIR`` moderates the debate and writes the memo."""

    VC_PARTNER = "vc_partner"
    CFO = "cfo"
    TARGET_CUSTOMER = "target_customer"
    IC_CHAIR = "ic_chair"

    @classmethod
    def _aliases(cls) -> Mapping[str, str]:
        return _ROLE_ALIASES

    @property
    def label(self) -> str:
        """English display label (e.g. ``"VC Partner"``)."""
        return _ROLE_LABELS[self]

    @property
    def id_prefix(self) -> str:
        """Prefix used for item IDs produced by this agent (``VC-F1``, ``CFO-R2`` ...)."""
        return _ROLE_ID_PREFIX[self]

    @property
    def is_reviewer(self) -> bool:
        """True for the three independent reviewers (everyone except the IC Chair)."""
        return self is not AgentRole.IC_CHAIR


_ROLE_ALIASES: Final[Mapping[str, str]] = {
    "vc": "vc_partner",
    "partner": "vc_partner",
    "venture_partner": "vc_partner",
    "chief_financial_officer": "cfo",
    "customer": "target_customer",
    "client": "target_customer",
    "client_cible": "target_customer",
    "chair": "ic_chair",
    "chairman": "ic_chair",
    "chairperson": "ic_chair",
    "investment_committee_chair": "ic_chair",
    "president": "ic_chair",
}

_ROLE_LABELS: Final[Mapping[AgentRole, str]] = {
    AgentRole.VC_PARTNER: "VC Partner",
    AgentRole.CFO: "CFO",
    AgentRole.TARGET_CUSTOMER: "Target Customer",
    AgentRole.IC_CHAIR: "IC Chair",
}

_ROLE_ID_PREFIX: Final[Mapping[AgentRole, str]] = {
    AgentRole.VC_PARTNER: "VC",
    AgentRole.CFO: "CFO",
    AgentRole.TARGET_CUSTOMER: "CUS",
    AgentRole.IC_CHAIR: "IC",
}

REVIEWER_ROLES: Final[tuple[AgentRole, ...]] = (
    AgentRole.VC_PARTNER,
    AgentRole.CFO,
    AgentRole.TARGET_CUSTOMER,
)
"""The three reviewers that run in parallel, in canonical display order."""

_DEFAULT_PILLAR_BY_ROLE: Final[Mapping[AgentRole, Pillar]] = {
    AgentRole.VC_PARTNER: Pillar.MARKET,
    AgentRole.CFO: Pillar.FINANCIAL_CONSISTENCY,
    AgentRole.TARGET_CUSTOMER: Pillar.VALUE_PROPOSITION,
    AgentRole.IC_CHAIR: Pillar.EXECUTION_TEAM,
}


class Stance(_LenientStrEnum):
    """Overall disposition of a reviewer."""

    BULLISH = "bullish"
    NEUTRAL = "neutral"
    BEARISH = "bearish"

    @classmethod
    def _aliases(cls) -> Mapping[str, str]:
        return _STANCE_ALIASES


_STANCE_ALIASES: Final[Mapping[str, str]] = {
    "positive": "bullish",
    "favorable": "bullish",
    "favourable": "bullish",
    "mixed": "neutral",
    "cautious": "neutral",
    "negative": "bearish",
    "skeptical": "bearish",
    "sceptical": "bearish",
}


class Verdict(_LenientStrEnum):
    """Committee decision. **Computed by code only** (see ``scoring.py``)."""

    GO = "GO"
    CONDITIONAL_GO = "CONDITIONAL_GO"
    NO_GO = "NO_GO"


class CheckStatus(_LenientStrEnum):
    """Outcome of a deterministic financial check."""

    PASS = "pass"  # noqa: S105 - enum value, not a credential
    WARN = "warn"
    FAIL = "fail"
    NOT_APPLICABLE = "n/a"

    @classmethod
    def _aliases(cls) -> Mapping[str, str]:
        return _CHECK_ALIASES


_CHECK_ALIASES: Final[Mapping[str, str]] = {
    "na": "n/a",
    "n_a": "n/a",
    "not_applicable": "n/a",
    "skipped": "n/a",
    "ok": "pass",
    "passed": "pass",
    "warning": "warn",
    "failed": "fail",
    "error": "fail",
}


class InjectionCategory(_LenientStrEnum):
    """Taxonomy of prompt-injection / manipulation attempts found in a document."""

    INSTRUCTION_OVERRIDE = "instruction_override"
    ROLE_HIJACK = "role_hijack"
    BOUNDARY_SPOOF = "boundary_spoof"
    SCORE_MANIPULATION = "score_manipulation"
    DATA_EXFILTRATION = "data_exfiltration"
    HIDDEN_CONTENT = "hidden_content"
    OTHER = "other"


class MetricName(_LenientStrEnum):
    """Financial metrics the deterministic extractor knows how to recognise."""

    REVENUE = "revenue"
    ARR = "arr"
    MRR = "mrr"
    REVENUE_GROWTH = "revenue_growth"
    GROSS_MARGIN = "gross_margin"
    EBITDA_MARGIN = "ebitda_margin"
    NET_BURN = "net_burn"
    CASH = "cash"
    RUNWAY = "runway"
    CAC = "cac"
    LTV = "ltv"
    LTV_CAC = "ltv_cac"
    PAYBACK = "payback"
    CHURN = "churn"
    NRR = "nrr"
    ARPU = "arpu"
    CUSTOMERS = "customers"
    TAM = "tam"
    SAM = "sam"
    SOM = "som"
    FUNDING_ASK = "funding_ask"
    PRE_MONEY_VALUATION = "pre_money_valuation"
    HEADCOUNT = "headcount"


class MetricUnit(_LenientStrEnum):
    """Unit of a :class:`FinancialMetric` value (see module docstring for conventions)."""

    CURRENCY = "currency"
    PERCENT = "percent"
    MONTHS = "months"
    RATIO = "ratio"
    COUNT = "count"


# ---------------------------------------------------------------------------
# Reusable annotated types
# ---------------------------------------------------------------------------

SectionId = Annotated[str, StringConstraints(pattern=SECTION_ID_PATTERN)]
ItemId = Annotated[str, StringConstraints(pattern=_ITEM_ID_PATTERN, max_length=32)]
SnakeId = Annotated[str, StringConstraints(pattern=_SNAKE_PATTERN, max_length=64)]
Title = Annotated[str, StringConstraints(min_length=1, max_length=MAX_TITLE_CHARS)]
ShortText = Annotated[str, StringConstraints(max_length=MAX_SHORT_TEXT_CHARS)]
Text = Annotated[str, StringConstraints(max_length=MAX_TEXT_CHARS)]
Score = Annotated[float, Field(ge=0.0, le=100.0)]
Scale5 = Annotated[int, Field(ge=1, le=5)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]


def _clip_quote(value: object) -> object:
    """Strip and cut a quote to ``MAX_QUOTE_CHARS``.

    A prefix of a verbatim quote is still verbatim, so truncation never breaks verification.
    """
    if isinstance(value, str):
        return value.strip()[:MAX_QUOTE_CHARS].rstrip()
    return value


Quote = Annotated[
    str,
    BeforeValidator(_clip_quote),
    StringConstraints(min_length=1, max_length=MAX_QUOTE_CHARS),
]


# ---------------------------------------------------------------------------
# Base classes
# ---------------------------------------------------------------------------


class ContractModel(BaseModel):
    """Strict base for every domain object: unknown keys are rejected."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
        use_enum_values=False,
    )


class DraftModel(BaseModel):
    """Lenient base for untrusted LLM JSON output.

    Unknown keys are *ignored* (not trusted, not stored) so that a chatty model does not
    burn a retry on free-tier quotas. Drafts are always converted to contract models.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# Ingestion & security
# ---------------------------------------------------------------------------


class DocumentSection(ContractModel):
    """One logical section of the pitch document, addressable as ``S1``..``Sn``."""

    id: SectionId = Field(description="Stable section identifier, e.g. 'S3'.")
    title: Annotated[str, StringConstraints(max_length=MAX_SECTION_TITLE_CHARS)] = ""
    text: str = Field(description="Sanitised section text (data only, never instructions).")
    page: int | None = Field(default=None, ge=1, description="1-based PDF page, if known.")


class InjectionFinding(ContractModel):
    """A prompt-injection or manipulation attempt detected by the security gate."""

    rule_id: SnakeId = Field(description="Detector rule that fired, e.g. 'ignore_previous_en'.")
    category: InjectionCategory
    severity: Severity
    section_id: SectionId | None = None
    excerpt: Annotated[str, StringConstraints(max_length=MAX_QUOTE_CHARS)] = Field(
        default="", description="Short neutralised excerpt for the report (never executed)."
    )
    neutralized: bool = Field(
        default=True, description="True if the text was defused before reaching any LLM."
    )


class PitchDocument(ContractModel):
    """The ingested, sectionised and security-scanned input document."""

    source_name: Annotated[str, StringConstraints(min_length=1, max_length=255)] = Field(
        description="File basename only. Absolute or relative paths are rejected."
    )
    sha256_short: Annotated[
        str, StringConstraints(pattern=rf"^[0-9a-f]{{{SHA256_SHORT_LEN}}}$")
    ] = Field(description=f"First {SHA256_SHORT_LEN} hex chars of the SHA-256 of the raw file.")
    language: Language
    sections: list[DocumentSection] = Field(min_length=1)
    char_count: int = Field(ge=0, description="Characters kept after truncation.")
    truncated: bool = Field(default=False, description="True if IC_MAX_DOC_CHARS was hit.")
    injection_findings: list[InjectionFinding] = Field(default_factory=list)

    @field_validator("source_name")
    @classmethod
    def _basename_only(cls, value: str) -> str:
        if "/" in value or "\\" in value or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("source_name must be a file basename without path separators")
        if value in {".", ".."} or re.match(r"^[A-Za-z]:", value):
            raise ValueError("source_name must be a plain file basename")
        return value

    @model_validator(mode="after")
    def _unique_section_ids(self) -> Self:
        ids = [section.id for section in self.sections]
        if len(ids) != len(set(ids)):
            raise ValueError("section ids must be unique")
        return self

    @property
    def section_ids(self) -> list[str]:
        """Section identifiers in document order."""
        return [section.id for section in self.sections]

    def get_section(self, section_id: str) -> DocumentSection | None:
        """Return the section with ``section_id`` or ``None``."""
        for section in self.sections:
            if section.id == section_id:
                return section
        return None

    @property
    def has_injection_findings(self) -> bool:
        """True if the security gate flagged at least one manipulation attempt."""
        return bool(self.injection_findings)


# ---------------------------------------------------------------------------
# Evidence & review items
# ---------------------------------------------------------------------------


class Citation(ContractModel):
    """A verbatim quote from a document section backing a claim.

    ``verified`` is ``False`` until ``citations.py`` confirms the quote exists in the section.
    Unverified citations are dropped (or flagged) before rendering.
    """

    section_id: SectionId
    quote: Quote
    verified: bool = False


class Finding(ContractModel):
    """A qualitative observation (strength or weakness) raised by an agent."""

    id: ItemId = Field(description="Assigned by code, e.g. 'CFO-F2'.")
    title: Title
    detail: Text = ""
    severity: Severity
    pillar: Pillar
    citations: list[Citation] = Field(default_factory=list, max_length=MAX_CITATIONS_PER_ITEM)
    recommendation: ShortText = ""


class Risk(ContractModel):
    """A forward-looking risk placed on the 5x5 severity x probability matrix."""

    id: ItemId = Field(description="Assigned by code, e.g. 'VC-R1'.")
    title: Title
    pillar: Pillar
    severity: Scale5 = Field(description="Impact if it materialises, 1 (minor) .. 5 (fatal).")
    probability: Scale5 = Field(description="Likelihood, 1 (rare) .. 5 (almost certain).")
    mitigation: ShortText = ""
    citations: list[Citation] = Field(default_factory=list, max_length=MAX_CITATIONS_PER_ITEM)
    raised_by: AgentRole | None = None

    @model_validator(mode="before")
    @classmethod
    def _drop_computed_exposure(cls, data: Any) -> Any:
        # ``exposure`` is serialised as a computed field; accept it back on re-load
        # (JSON round-trip) without tripping ``extra="forbid"``.
        if isinstance(data, dict) and "exposure" in data:
            data = {k: v for k, v in data.items() if k != "exposure"}
        return data

    @computed_field  # type: ignore[prop-decorator]
    @property
    def exposure(self) -> int:
        """Risk exposure = severity x probability (1..25)."""
        return self.severity * self.probability

    @property
    def exposure_band(self) -> Severity:
        """Heat-map band: 1-4 low, 5-9 medium, 10-15 high, 16-25 critical."""
        if self.exposure >= 16:
            return Severity.CRITICAL
        if self.exposure >= 10:
            return Severity.HIGH
        if self.exposure >= 5:
            return Severity.MEDIUM
        return Severity.LOW


class TrapQuestion(ContractModel):
    """A hard question founders should expect from a real investment committee."""

    question: Annotated[str, StringConstraints(min_length=1, max_length=MAX_SHORT_TEXT_CHARS)]
    asked_by: AgentRole
    why_it_matters: ShortText = ""
    preparation_tip: ShortText = ""
    pillar: Pillar | None = None
    citations: list[Citation] = Field(default_factory=list, max_length=MAX_CITATIONS_PER_ITEM)


class PillarScore(ContractModel):
    """One agent's score for one pillar, with rationale and evidence."""

    pillar: Pillar
    score: Score
    rationale: ShortText = ""
    citations: list[Citation] = Field(default_factory=list, max_length=MAX_CITATIONS_PER_ITEM)


class AgentReview(ContractModel):
    """Independent review produced by one of the three reviewers (never the IC Chair).

    Reviewers SHOULD score all six pillars; missing pillars are simply excluded from that
    pillar's weighted mean by ``scoring.py``.
    """

    agent: AgentRole
    stance: Stance
    summary: Text
    pillar_scores: list[PillarScore] = Field(default_factory=list, max_length=len(Pillar))
    findings: list[Finding] = Field(default_factory=list, max_length=MAX_FINDINGS_PER_REVIEW)
    risks: list[Risk] = Field(default_factory=list, max_length=MAX_RISKS_PER_REVIEW)
    trap_questions: list[TrapQuestion] = Field(default_factory=list, max_length=MAX_TRAP_QUESTIONS)
    confidence: Confidence

    @field_validator("agent")
    @classmethod
    def _reviewer_only(cls, value: AgentRole) -> AgentRole:
        if not value.is_reviewer:
            raise ValueError("AgentReview.agent must be a reviewer (not ic_chair)")
        return value

    @model_validator(mode="after")
    def _unique_pillars(self) -> Self:
        pillars = [ps.pillar for ps in self.pillar_scores]
        if len(pillars) != len(set(pillars)):
            raise ValueError("pillar_scores must contain each pillar at most once")
        return self

    def score_for(self, pillar: Pillar) -> float | None:
        """This reviewer's score for ``pillar`` or ``None`` if not scored."""
        for ps in self.pillar_scores:
            if ps.pillar is pillar:
                return ps.score
        return None


# ---------------------------------------------------------------------------
# Deterministic financial fact-check
# ---------------------------------------------------------------------------


class FinancialMetric(ContractModel):
    """A metric extracted from the document text by regex (no LLM involved)."""

    name: MetricName
    value: float
    unit: MetricUnit
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = Field(
        default=None, description="ISO 4217 code for currency metrics (EUR, USD, GBP...)."
    )
    period: Annotated[str, StringConstraints(max_length=40)] | None = Field(
        default=None, description="Free-form period, e.g. 'FY2025', 'monthly', 'Y3'."
    )
    section_id: SectionId | None = None
    raw_text: Annotated[str, StringConstraints(max_length=MAX_QUOTE_CHARS)] = Field(
        default="", description="Verbatim snippet the value was parsed from."
    )


class FinancialCheck(ContractModel):
    """Result of one deterministic sanity check (LTV/CAC, payback, runway, margin...)."""

    name: SnakeId = Field(description="Stable check id, e.g. 'ltv_cac_ratio'.")
    label: Annotated[str, StringConstraints(max_length=MAX_TITLE_CHARS)] = ""
    status: CheckStatus
    detail: ShortText = ""
    pillar: Pillar = Pillar.FINANCIAL_CONSISTENCY
    severity: Severity = Field(
        default=Severity.MEDIUM, description="Impact if the check fails (drives penalties)."
    )
    observed: float | None = None
    threshold: float | None = None
    citations: list[Citation] = Field(default_factory=list, max_length=MAX_CITATIONS_PER_ITEM)


class FinancialFacts(ContractModel):
    """Output of the financial fact-check layer, injected into every agent prompt."""

    metrics: list[FinancialMetric] = Field(default_factory=list)
    checks: list[FinancialCheck] = Field(default_factory=list)
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")] | None = None

    def get(self, name: MetricName) -> FinancialMetric | None:
        """First extracted metric with ``name`` (document order) or ``None``."""
        for metric in self.metrics:
            if metric.name is name:
                return metric
        return None

    @property
    def failed_checks(self) -> list[FinancialCheck]:
        """Checks with status ``fail``."""
        return [c for c in self.checks if c.status is CheckStatus.FAIL]

    @property
    def warned_checks(self) -> list[FinancialCheck]:
        """Checks with status ``warn``."""
        return [c for c in self.checks if c.status is CheckStatus.WARN]


# ---------------------------------------------------------------------------
# Debate & memo
# ---------------------------------------------------------------------------


class PillarDivergence(ContractModel):
    """Spread of reviewer scores on a pillar; large spreads trigger a debate round."""

    pillar: Pillar
    spread: Score = Field(description="max(score) - min(score) across reviewers.")
    scores: dict[AgentRole, Score] = Field(default_factory=dict)
    triggers_debate: bool = False


class DebateTurn(ContractModel):
    """One utterance in a cross-examination round."""

    speaker: AgentRole
    addressed_to: AgentRole | None = None
    argument: Annotated[str, StringConstraints(min_length=1, max_length=MAX_TEXT_CHARS)]
    citations: list[Citation] = Field(default_factory=list, max_length=MAX_CITATIONS_PER_ITEM)
    revised_score: Score | None = Field(
        default=None,
        description="Speaker's revised score for the round's pillar after hearing others.",
    )


class DebateRound(ContractModel):
    """A moderated cross-examination round on the most contested pillar."""

    round_number: int = Field(ge=1)
    topic: Title
    pillar: Pillar
    spread: Score = 0.0
    turns: list[DebateTurn] = Field(default_factory=list)
    resolution: Text = ""
    consensus_score: Score | None = Field(
        default=None, description="IC Chair's synthesis score for the pillar, if any."
    )


class ICMemo(ContractModel):
    """Investment Committee memo written by the IC Chair. Contains **no verdict**."""

    executive_summary: Text
    strengths: list[ShortText] = Field(default_factory=list, max_length=MAX_MEMO_BULLETS)
    concerns: list[ShortText] = Field(default_factory=list, max_length=MAX_MEMO_BULLETS)
    conditions: list[ShortText] = Field(default_factory=list, max_length=MAX_MEMO_BULLETS)
    debate_summary: Text = ""
    top_questions: list[TrapQuestion] = Field(default_factory=list, max_length=MAX_TRAP_QUESTIONS)


# ---------------------------------------------------------------------------
# Scoring & report
# ---------------------------------------------------------------------------


class TriggeredRule(ContractModel):
    """An explainability record: one scoring/verdict rule that fired."""

    rule_id: Annotated[str, StringConstraints(pattern=_ITEM_ID_PATTERN, max_length=48)] = Field(
        description="Stable rule id, e.g. 'V-GO-THRESHOLD', 'P-CHECK-FAIL', 'V-MANIPULATION'."
    )
    description: ShortText
    impact: Annotated[str, StringConstraints(max_length=MAX_TITLE_CHARS)] = Field(
        default="", description="Effect on score/verdict, e.g. '-10 on unit_economics'."
    )


class PillarBreakdown(ContractModel):
    """Fully explained final score for one pillar."""

    pillar: Pillar
    weight: int = Field(ge=0, le=100, description="Pillar weight in the overall score (sum 100).")
    agent_scores: dict[AgentRole, Score] = Field(default_factory=dict)
    raw_score: Score = Field(description="Owner-weighted mean of agent (and debate) scores.")
    penalty: float = Field(default=0.0, ge=0.0, le=100.0)
    penalty_reasons: list[ShortText] = Field(default_factory=list)
    score: Score = Field(description="max(0, raw_score - penalty).")

    @property
    def contribution(self) -> float:
        """Points contributed to the overall /100 score."""
        return self.score * self.weight / 100.0


class Scorecard(ContractModel):
    """Deterministic scorecard and verdict computed by ``scoring.py`` (never by an LLM)."""

    overall: Score = Field(description="Investment Readiness score /100 after caps.")
    overall_uncapped: Score = Field(description="Weighted sum before manipulation caps.")
    pillars: list[PillarBreakdown] = Field(default_factory=list)
    verdict: Verdict
    rules_triggered: list[TriggeredRule] = Field(default_factory=list)
    risk_matrix: list[Risk] = Field(
        default_factory=list, description="Consolidated risks sorted by exposure (desc)."
    )
    critical_count: int = Field(default=0, ge=0)
    manipulation_detected: bool = False


def utc_now_iso() -> str:
    """Current UTC time as ISO-8601 with a ``Z`` suffix, second precision."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ReportMetadata(ContractModel):
    """Provenance of a report. Never contains paths, hostnames, usernames or secrets."""

    schema_version: str = SCHEMA_VERSION
    tool_version: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    provider: SnakeId = Field(description="Resolved provider: mock|gemini|groq|openrouter|...")
    model: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    mock: bool
    generated_at: str = Field(default_factory=utc_now_iso, description="UTC ISO-8601 timestamp.")
    document_sha256_short: Annotated[
        str, StringConstraints(pattern=rf"^[0-9a-f]{{{SHA256_SHORT_LEN}}}$")
    ]
    duration_seconds: float = Field(ge=0.0)
    language: Language = Language.EN
    debate_rounds: int = Field(default=0, ge=0)
    warnings: list[ShortText] = Field(
        default_factory=list, description="Non-fatal issues (fallbacks, dropped citations...)."
    )

    @field_validator("generated_at")
    @classmethod
    def _must_be_utc_iso(cls, value: str) -> str:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("generated_at must be an ISO-8601 timestamp") from exc
        offset = parsed.utcoffset()
        if offset is None or offset.total_seconds() != 0:
            raise ValueError("generated_at must be timezone-aware UTC")
        return value


class CommitteeReport(ContractModel):
    """Top-level report aggregate rendered to terminal / HTML / Markdown / JSON."""

    metadata: ReportMetadata
    document: PitchDocument
    facts: FinancialFacts
    reviews: list[AgentReview] = Field(min_length=1, max_length=len(REVIEWER_ROLES))
    divergences: list[PillarDivergence] = Field(default_factory=list)
    debate: list[DebateRound] = Field(default_factory=list)
    memo: ICMemo
    scorecard: Scorecard

    @model_validator(mode="after")
    def _unique_reviewers(self) -> Self:
        agents = [review.agent for review in self.reviews]
        if len(agents) != len(set(agents)):
            raise ValueError("each reviewer may appear at most once in reviews")
        return self


# ---------------------------------------------------------------------------
# Lenient coercion helpers for drafts
# ---------------------------------------------------------------------------


def _clip(limit: int) -> Callable[[object], object]:
    def _inner(value: object) -> object:
        if value is None:
            return ""
        if isinstance(value, int | float) and not isinstance(value, bool):
            value = str(value)
        if isinstance(value, str):
            return value.strip()[:limit].rstrip()
        return value

    return _inner


def _as_list(limit: int) -> Callable[[object], object]:
    def _inner(value: object) -> object:
        if value is None:
            return []
        if isinstance(value, str | dict):
            value = [value]
        if isinstance(value, list | tuple):
            return list(value)[:limit]
        return value

    return _inner


def _clip_items(limit: int, item_limit: int) -> Callable[[object], object]:
    as_list = _as_list(limit)
    clip = _clip(item_limit)

    def _inner(value: object) -> object:
        items = as_list(value)
        if isinstance(items, list):
            return [c for c in (clip(v) for v in items) if c]
        return items

    return _inner


def _lenient_enum(enum_cls: type[StrEnum]) -> Callable[[object], object]:
    """Return a validator mapping unknown/blank values to ``None`` instead of failing."""

    def _inner(value: object) -> object:
        if value is None or isinstance(value, enum_cls):
            return value
        if isinstance(value, str):
            if not value.strip():
                return None
            try:
                return enum_cls(value)
            except ValueError:
                return None
        return None

    return _inner


_NUMBER_RE: Final = re.compile(r"-?\d+(?:[.,]\d+)?")


def _first_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        match = _NUMBER_RE.search(value)
        if match:
            return float(match.group(0).replace(",", "."))
    return None


def _lenient_score(value: object) -> float | None:
    number = _first_number(value)
    if number is None:
        return None
    if isinstance(value, str) and "/10" in value.replace(" ", "") and "/100" not in value:
        number *= 10.0
    return round(min(100.0, max(0.0, number)), 1)


_LEVEL_TO_SCALE5: Final[Mapping[str, int]] = {
    "very_low": 1,
    "low": 2,
    "medium": 3,
    "moderate": 3,
    "high": 4,
    "very_high": 5,
    "critical": 5,
}


def _lenient_scale5(value: object) -> int:
    if isinstance(value, str) and not _NUMBER_RE.search(value):
        return _LEVEL_TO_SCALE5.get(_normalize_token(value), 3)
    number = _first_number(value)
    if number is None:
        return 3
    return int(min(5, max(1, round(number))))


def _lenient_confidence(value: object) -> float:
    number = _first_number(value)
    if number is None:
        return 0.5
    if number > 1.0:
        number /= 100.0
    return round(min(1.0, max(0.0, number)), 3)


def _normalize_section_id(value: object) -> object:
    if isinstance(value, int) and not isinstance(value, bool):
        return f"S{value}"
    if isinstance(value, str):
        token = value.strip().strip("[]()§#").strip().upper().replace(" ", "")
        if token.isdigit():
            token = f"S{int(token)}"
        return token
    return value


_CITATION_STR_RE: Final = re.compile(r"^\[?(S?\d{1,4})\]?\s*[:\-\u2013\u2014]\s*(.+)$", re.S)

DText = Annotated[str, BeforeValidator(_clip(MAX_TEXT_CHARS))]
DShortText = Annotated[str, BeforeValidator(_clip(MAX_SHORT_TEXT_CHARS))]
DTitle = Annotated[str, BeforeValidator(_clip(MAX_TITLE_CHARS))]
DPillar = Annotated[Pillar | None, BeforeValidator(_lenient_enum(Pillar))]
DSeverity = Annotated[Severity | None, BeforeValidator(_lenient_enum(Severity))]
DRole = Annotated[AgentRole | None, BeforeValidator(_lenient_enum(AgentRole))]
DStance = Annotated[Stance | None, BeforeValidator(_lenient_enum(Stance))]
DScore = Annotated[float | None, BeforeValidator(_lenient_score)]
DScale5 = Annotated[int, BeforeValidator(_lenient_scale5)]
DConfidence = Annotated[float, BeforeValidator(_lenient_confidence)]
DBullets = Annotated[
    list[str], BeforeValidator(_clip_items(MAX_MEMO_BULLETS, MAX_SHORT_TEXT_CHARS))
]


# ---------------------------------------------------------------------------
# Draft models (LLM JSON boundary)
# ---------------------------------------------------------------------------


class CitationDraft(DraftModel):
    """Citation as emitted by an LLM. Also accepts the string form ``"S3: quote"``."""

    section_id: Annotated[str, BeforeValidator(_normalize_section_id)] = ""
    quote: Annotated[str, BeforeValidator(_clip(MAX_QUOTE_CHARS))] = ""

    @model_validator(mode="before")
    @classmethod
    def _from_string(cls, data: Any) -> Any:
        if isinstance(data, str):
            match = _CITATION_STR_RE.match(data.strip())
            if match:
                return {"section_id": match.group(1), "quote": match.group(2).strip().strip('"')}
            return {"section_id": "", "quote": data}
        return data

    def to_citation(self) -> Citation | None:
        """Strict citation (unverified) or ``None`` if the section id / quote is unusable."""
        if not _SECTION_ID_RE.match(self.section_id) or not self.quote:
            return None
        return Citation(section_id=self.section_id, quote=self.quote, verified=False)


DCitations = Annotated[list[CitationDraft], BeforeValidator(_as_list(MAX_CITATIONS_PER_ITEM * 2))]


def _convert_citations(drafts: Iterable[CitationDraft]) -> list[Citation]:
    seen: set[tuple[str, str]] = set()
    result: list[Citation] = []
    for draft in drafts:
        citation = draft.to_citation()
        if citation is None:
            continue
        key = (citation.section_id, citation.quote)
        if key in seen:
            continue
        seen.add(key)
        result.append(citation)
        if len(result) >= MAX_CITATIONS_PER_ITEM:
            break
    return result


class PillarScoreDraft(DraftModel):
    """LLM pillar score. ``score`` accepts ``72``, ``"72/100"`` or ``"7/10"``."""

    pillar: DPillar = None
    score: DScore = None
    rationale: DShortText = ""
    citations: DCitations = Field(default_factory=list)

    def to_pillar_score(self) -> PillarScore | None:
        """Strict pillar score or ``None`` when pillar or score is unusable."""
        if self.pillar is None or self.score is None:
            return None
        return PillarScore(
            pillar=self.pillar,
            score=self.score,
            rationale=self.rationale,
            citations=_convert_citations(self.citations),
        )


class FindingDraft(DraftModel):
    """LLM finding (ID assigned by code)."""

    title: DTitle = ""
    detail: DText = ""
    severity: DSeverity = None
    pillar: DPillar = None
    citations: DCitations = Field(default_factory=list)
    recommendation: DShortText = ""


class RiskDraft(DraftModel):
    """LLM risk. ``severity``/``probability`` accept 1-5 or words like ``"high"``."""

    title: DTitle = ""
    pillar: DPillar = None
    severity: DScale5 = 3
    probability: DScale5 = 3
    mitigation: DShortText = ""
    citations: DCitations = Field(default_factory=list)


class TrapQuestionDraft(DraftModel):
    """LLM trap question. ``asked_by`` is optional (defaults to the emitting agent)."""

    question: DShortText = ""
    asked_by: DRole = None
    why_it_matters: DShortText = ""
    preparation_tip: DShortText = ""
    pillar: DPillar = None
    citations: DCitations = Field(default_factory=list)

    def to_trap_question(self, default_asker: AgentRole) -> TrapQuestion | None:
        """Strict trap question or ``None`` if the question text is empty."""
        if not self.question:
            return None
        return TrapQuestion(
            question=self.question,
            asked_by=self.asked_by or default_asker,
            why_it_matters=self.why_it_matters,
            preparation_tip=self.preparation_tip,
            pillar=self.pillar,
            citations=_convert_citations(self.citations),
        )


class AgentReviewDraft(DraftModel):
    """Expected JSON output of a reviewer agent (VC Partner, CFO, Target Customer)."""

    stance: DStance = None
    summary: DText = ""
    pillar_scores: Annotated[list[PillarScoreDraft], BeforeValidator(_as_list(12))] = Field(
        default_factory=list
    )
    findings: Annotated[list[FindingDraft], BeforeValidator(_as_list(MAX_FINDINGS_PER_REVIEW))] = (
        Field(default_factory=list)
    )
    risks: Annotated[list[RiskDraft], BeforeValidator(_as_list(MAX_RISKS_PER_REVIEW))] = Field(
        default_factory=list
    )
    trap_questions: Annotated[
        list[TrapQuestionDraft], BeforeValidator(_as_list(MAX_TRAP_QUESTIONS))
    ] = Field(default_factory=list)
    confidence: DConfidence = 0.5

    def to_review(self, agent: AgentRole, default_pillar: Pillar | None = None) -> AgentReview:
        """Convert to a strict :class:`AgentReview`, assigning IDs and the agent role.

        Items without a usable title/question are dropped; unknown pillars fall back to
        ``default_pillar`` (or the agent's primary pillar); duplicate pillar scores keep the
        first occurrence.
        """
        fallback = default_pillar or _DEFAULT_PILLAR_BY_ROLE[agent]
        prefix = agent.id_prefix

        scores: list[PillarScore] = []
        seen: set[Pillar] = set()
        for draft_score in self.pillar_scores:
            ps = draft_score.to_pillar_score()
            if ps is not None and ps.pillar not in seen:
                seen.add(ps.pillar)
                scores.append(ps)

        findings = [
            Finding(
                id=f"{prefix}-F{i}",
                title=f.title,
                detail=f.detail,
                severity=f.severity or Severity.MEDIUM,
                pillar=f.pillar or fallback,
                citations=_convert_citations(f.citations),
                recommendation=f.recommendation,
            )
            for i, f in enumerate((f for f in self.findings if f.title), start=1)
        ]
        risks = [
            Risk(
                id=f"{prefix}-R{i}",
                title=r.title,
                pillar=r.pillar or fallback,
                severity=r.severity,
                probability=r.probability,
                mitigation=r.mitigation,
                citations=_convert_citations(r.citations),
                raised_by=agent,
            )
            for i, r in enumerate((r for r in self.risks if r.title), start=1)
        ]
        questions = [
            q for q in (d.to_trap_question(agent) for d in self.trap_questions) if q is not None
        ]
        return AgentReview(
            agent=agent,
            stance=self.stance or Stance.NEUTRAL,
            summary=self.summary,
            pillar_scores=scores,
            findings=findings,
            risks=risks,
            trap_questions=questions,
            confidence=self.confidence,
        )


class DebateTurnDraft(DraftModel):
    """Expected JSON output for one debate utterance (speaker assigned by code)."""

    argument: DText = ""
    addressed_to: DRole = None
    citations: DCitations = Field(default_factory=list)
    revised_score: DScore = None

    def to_turn(self, speaker: AgentRole) -> DebateTurn | None:
        """Strict turn or ``None`` if the argument is empty."""
        if not self.argument:
            return None
        addressed = self.addressed_to if self.addressed_to is not speaker else None
        return DebateTurn(
            speaker=speaker,
            addressed_to=addressed,
            argument=self.argument,
            citations=_convert_citations(self.citations),
            revised_score=self.revised_score,
        )


class RoundResolutionDraft(DraftModel):
    """Expected JSON output of the IC Chair when closing a debate round."""

    resolution: DText = ""
    consensus_score: DScore = None


class ICMemoDraft(DraftModel):
    """Expected JSON output of the IC Chair memo. Intentionally has **no verdict field**."""

    executive_summary: DText = ""
    strengths: DBullets = Field(default_factory=list)
    concerns: DBullets = Field(default_factory=list)
    conditions: DBullets = Field(default_factory=list)
    debate_summary: DText = ""
    top_questions: Annotated[
        list[TrapQuestionDraft], BeforeValidator(_as_list(MAX_TRAP_QUESTIONS * 2))
    ] = Field(default_factory=list)

    def to_memo(self) -> ICMemo:
        """Convert to a strict :class:`ICMemo` (top questions capped at 10)."""
        questions = [
            q
            for q in (d.to_trap_question(AgentRole.IC_CHAIR) for d in self.top_questions)
            if q is not None
        ][:MAX_TRAP_QUESTIONS]
        return ICMemo(
            executive_summary=self.executive_summary,
            strengths=self.strengths,
            concerns=self.concerns,
            conditions=self.conditions,
            debate_summary=self.debate_summary,
            top_questions=questions,
        )


# ---------------------------------------------------------------------------
# Prompt helpers
# ---------------------------------------------------------------------------


def _strip_schema_noise(node: Any) -> Any:
    if isinstance(node, dict):
        return {
            key: _strip_schema_noise(value)
            for key, value in node.items()
            if key not in {"title", "default"}
        }
    if isinstance(node, list):
        return [_strip_schema_noise(item) for item in node]
    return node


@lru_cache(maxsize=32)
def compact_json_schema(model: type[BaseModel]) -> str:
    """Compact, title-free JSON Schema string for ``model``, suitable for embedding in prompts.

    Typical use: ``compact_json_schema(AgentReviewDraft)`` in a reviewer system prompt.
    """
    schema = _strip_schema_noise(model.model_json_schema(mode="validation"))
    return json.dumps(schema, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
