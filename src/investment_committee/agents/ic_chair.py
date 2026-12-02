"""IC Chair: moderates cross-examination rounds and writes the IC memo (no verdict)."""

from __future__ import annotations

from collections.abc import Sequence

from investment_committee.agents.base import (
    format_language_name,
    render_prompt_template,
    render_security_preamble,
)
from investment_committee.finance.checks import format_financial_facts_markdown
from investment_committee.llm.base import LLMClient, LLMRequest
from investment_committee.llm.json_utils import complete_structured
from investment_committee.prompts.rubric import rubric_markdown
from investment_committee.schemas import (
    MAX_TITLE_CHARS,
    AgentReview,
    AgentRole,
    DebateRound,
    DebateTurn,
    FinancialFacts,
    ICMemo,
    ICMemoDraft,
    Language,
    PillarDivergence,
    PitchDocument,
    RoundResolutionDraft,
    Scorecard,
    compact_json_schema,
)
from investment_committee.scoring import format_scorecard_preview
from investment_committee.security.injection import wrap_sections_for_llm

__all__ = [
    "ICChairAgent",
    "format_debate_digest",
    "format_positions_markdown",
    "format_reviews_digest",
    "format_turns_transcript",
]


def format_positions_markdown(
    divergence: PillarDivergence,
    reviews: Sequence[AgentReview],
) -> str:
    """Render initial reviewer scores and rationales for ``divergence.pillar``."""
    lines: list[str] = []
    for rev in reviews:
        for ps in rev.pillar_scores:
            if ps.pillar is divergence.pillar:
                lines.append(
                    f"- **{rev.agent.label}** (`{rev.agent.value}`): "
                    f"**{ps.score:.0f}/100** — {ps.rationale}"
                )
                break
    return "\n".join(lines) if lines else "- No initial positions recorded."


def format_turns_transcript(turns: Sequence[DebateTurn]) -> str:
    """Format cross-examination turns into a concise transcript."""
    if not turns:
        return "(Opening of cross-examination round — no rebuttals recorded yet.)"
    lines: list[str] = []
    for idx, turn in enumerate(turns, start=1):
        target = f" -> `{turn.addressed_to.value}`" if turn.addressed_to else ""
        rev_str = (
            f" [revised_score={turn.revised_score:.0f}]" if turn.revised_score is not None else ""
        )
        lines.append(
            f"{idx}. **{turn.speaker.label}** (`{turn.speaker.value}`{target})"
            f"{rev_str}: {turn.argument}"
        )
    return "\n".join(lines)


def format_reviews_digest(reviews: Sequence[AgentReview], language: Language) -> str:
    """Summarise all three independent ``AgentReview`` records for the IC Chair memo prompt."""
    blocks: list[str] = []
    for rev in reviews:
        lines = [
            f"#### {rev.agent.label} (`{rev.agent.value}`) — "
            f"Stance: `{rev.stance.value}`, Confidence: {rev.confidence:.2f}",
            f"Summary: {rev.summary}",
            "Pillar Scores: "
            + ", ".join(f"`{ps.pillar.value}`={ps.score:.0f}" for ps in rev.pillar_scores),
        ]
        if rev.findings:
            lines.append("Key Findings:")
            for fnd in rev.findings[:6]:
                cits = ", ".join(f"[{c.section_id}]" for c in fnd.citations)
                lines.append(
                    f"  - [{fnd.severity.value.upper()}] ({fnd.pillar.label_for(language)}) "
                    f"**{fnd.title}**: {fnd.detail} {cits}".rstrip()
                )
        if rev.risks:
            lines.append("Top Risks:")
            for rsk in rev.risks[:4]:
                exp_str = f"S={rsk.severity}xP={rsk.probability}={rsk.exposure}"
                lines.append(
                    f"  - ({rsk.pillar.value}, {exp_str}) "
                    f"**{rsk.title}** — Mitigation: {rsk.mitigation}"
                )
        if rev.trap_questions:
            lines.append("Candidate Trap Questions:")
            for tq in rev.trap_questions[:4]:
                cits = ", ".join(f'{c.section_id}: "{c.quote}"' for c in tq.citations[:2])
                p_id = tq.pillar.value if tq.pillar else "general"
                lines.append(f"  - Q ({p_id}): {tq.question} [{cits}]")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def format_debate_digest(debate: Sequence[DebateRound], language: Language) -> str:
    """Summarise completed ``DebateRound`` objects for the IC Chair memo prompt."""
    if not debate:
        return (
            "Aucun tour de débat requis (convergence des évaluateurs)."
            if language is Language.FR
            else "No cross-examination rounds required (reviewer spread remained below threshold)."
        )
    blocks: list[str] = []
    for rnd in debate:
        p_lbl = rnd.pillar.label_for(language)
        header = (
            f"#### Round {rnd.round_number}: {p_lbl} (`{rnd.pillar.value}`) "
            f"— Initial Spread: {rnd.spread:.1f} pts"
        )
        transcript = format_turns_transcript(rnd.turns)
        consensus = (
            f"Consensus score: {rnd.consensus_score:.1f}/100"
            if rnd.consensus_score is not None
            else "Consensus score: n/a"
        )
        blocks.append(
            f"{header}\nTopic: {rnd.topic}\n{transcript}\n"
            f"Resolution ({consensus}): {rnd.resolution}"
        )
    return "\n\n".join(blocks)


class ICChairAgent:
    """Committee Chair moderating cross-examination and synthesising the final IC Memo."""

    role = AgentRole.IC_CHAIR

    def __init__(self, client: LLMClient, *, temperature: float = 0.2) -> None:
        self._client = client
        self._temperature = temperature

    def build_round_topic(
        self,
        divergence: PillarDivergence,
        language: Language,
    ) -> str:
        """Create a deterministic framing question for a contested pillar."""
        pillar_lbl = divergence.pillar.label_for(language)
        if divergence.scores:
            high_role = max(divergence.scores, key=lambda r: divergence.scores[r])
            low_role = min(divergence.scores, key=lambda r: divergence.scores[r])
            hi = divergence.scores[high_role]
            lo = divergence.scores[low_role]
            if language is Language.FR:
                topic = (
                    f"Écart de {divergence.spread:.0f} pts sur {pillar_lbl} "
                    f"({high_role.label}: {hi:.0f} vs {low_role.label}: {lo:.0f})"
                )
            else:
                topic = (
                    f"Resolving {divergence.spread:.0f}-pt spread on {pillar_lbl} "
                    f"({high_role.label}: {hi:.0f} vs {low_role.label}: {lo:.0f})"
                )
        else:
            topic = f"Cross-examination on {pillar_lbl}"
        return topic[:MAX_TITLE_CHARS]

    def resolve_debate_round(
        self,
        *,
        round_number: int,
        divergence: PillarDivergence,
        topic: str,
        turns: Sequence[DebateTurn],
        reviews: Sequence[AgentReview],
        doc: PitchDocument,
        facts: FinancialFacts,
        boundary: str,
        warnings: list[str] | None = None,
    ) -> DebateRound:
        """Adjudicate a completed cross-examination round into a :class:`DebateRound`."""
        positions_md = format_positions_markdown(divergence, reviews)
        transcript_md = format_turns_transcript(turns)
        values = {
            "security_preamble": render_security_preamble(boundary),
            "pillar": divergence.pillar.value,
            "topic": topic,
            "positions": positions_md,
            "transcript": transcript_md,
            "json_schema": compact_json_schema(RoundResolutionDraft),
            "output_language": format_language_name(doc.language),
            "boundary": boundary,
        }
        sys_prompt = render_prompt_template("ic_chair_debate", values)
        spotlight_doc = wrap_sections_for_llm(doc.sections, boundary)
        user_prompt = (
            f"Adjudicate Round {round_number} on `{divergence.pillar.value}` based on the "
            f"cross-examination transcript and spotlighted source document:\n\n{spotlight_doc}"
        )
        req = LLMRequest(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            temperature=self._temperature,
            json_mode=True,
            schema_name="RoundResolutionDraft",
            context={
                "task": "debate_resolution",
                "role": AgentRole.IC_CHAIR,
                "pillar": divergence.pillar,
                "round_number": round_number,
                "turns": list(turns),
                "reviews": list(reviews),
                "document": doc,
                "facts": facts,
                "language": doc.language,
            },
        )
        draft = complete_structured(
            self._client,
            req,
            RoundResolutionDraft,
            max_repairs=1,
            warnings=warnings,
        )
        return DebateRound(
            round_number=round_number,
            topic=topic,
            pillar=divergence.pillar,
            spread=divergence.spread,
            turns=list(turns),
            resolution=draft.resolution,
            consensus_score=draft.consensus_score,
        )

    def write_memo(
        self,
        *,
        doc: PitchDocument,
        facts: FinancialFacts,
        reviews: Sequence[AgentReview],
        debate: Sequence[DebateRound],
        scorecard_preview: Scorecard,
        boundary: str,
        warnings: list[str] | None = None,
    ) -> ICMemo:
        """Synthesise the final :class:`ICMemo` (intentionally free of any verdict field)."""
        values = {
            "security_preamble": render_security_preamble(boundary),
            "rubric": rubric_markdown(doc.language),
            "reviews_digest": format_reviews_digest(reviews, doc.language),
            "debate_digest": format_debate_digest(debate, doc.language),
            "financial_facts": format_financial_facts_markdown(facts, doc.language),
            "scorecard_preview": format_scorecard_preview(scorecard_preview, doc.language),
            "json_schema": compact_json_schema(ICMemoDraft),
            "output_language": format_language_name(doc.language),
            "boundary": boundary,
        }
        sys_prompt = render_prompt_template("ic_chair_memo", values)
        spotlight_doc = wrap_sections_for_llm(doc.sections, boundary)
        user_prompt = (
            "Author the Investment Committee Memorandum strictly grounded in the spotlighted "
            f"pitch document and deterministic facts below:\n\n{spotlight_doc}"
        )
        req = LLMRequest(
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            temperature=self._temperature,
            json_mode=True,
            schema_name="ICMemoDraft",
            context={
                "task": "ic_memo",
                "role": AgentRole.IC_CHAIR,
                "document": doc,
                "facts": facts,
                "reviews": list(reviews),
                "debate": list(debate),
                "scorecard_preview": scorecard_preview,
                "language": doc.language,
            },
        )
        draft = complete_structured(
            self._client,
            req,
            ICMemoDraft,
            max_repairs=1,
            warnings=warnings,
        )
        return draft.to_memo()
