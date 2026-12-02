"""Pipeline orchestrator: lightweight custom DAG (ingest -> security gate -> fact-check ->
parallel reviewers -> divergence -> debate -> memo -> citation check -> scorecard).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from investment_committee import __version__
from investment_committee.agents import (
    CFOAgent,
    ICChairAgent,
    ReviewerAgent,
    TargetCustomerAgent,
    VCPartnerAgent,
)
from investment_committee.agents.ic_chair import (
    format_positions_markdown,
    format_turns_transcript,
)
from investment_committee.citations import verify_pipeline_citations
from investment_committee.config import Settings, load_settings
from investment_committee.finance import extract_metrics, run_financial_checks
from investment_committee.ingestion import load_document, load_document_from_text
from investment_committee.llm import LLMClient, LLMError, create_llm_client
from investment_committee.prompts.rubric import DIVERGENCE_THRESHOLD
from investment_committee.schemas import (
    REVIEWER_ROLES,
    AgentReview,
    AgentRole,
    CommitteeReport,
    DebateRound,
    DebateTurn,
    Language,
    PitchDocument,
    ReportMetadata,
)
from investment_committee.scoring import compute_divergences, compute_scorecard
from investment_committee.security import make_boundary

__all__ = ["run_committee", "run_committee_on_document"]


def _notify(progress: Callable[[str], None] | None, step: str) -> None:
    if progress is not None:
        progress(step)


def _build_reviewers(client: LLMClient, temperature: float) -> dict[AgentRole, ReviewerAgent]:
    return {
        AgentRole.VC_PARTNER: VCPartnerAgent(client, temperature=temperature),
        AgentRole.CFO: CFOAgent(client, temperature=temperature),
        AgentRole.TARGET_CUSTOMER: TargetCustomerAgent(client, temperature=temperature),
    }


def run_committee_on_document(
    doc: PitchDocument,
    settings: Settings | None = None,
    *,
    client: LLMClient | None = None,
    progress: Callable[[str], None] | None = None,
) -> CommitteeReport:
    """Execute the full committee pipeline on an already-ingested :class:`PitchDocument`."""
    t0 = time.perf_counter()
    cfg = settings if settings is not None else load_settings(dotenv_path=None)
    llm = client if client is not None else create_llm_client(cfg)
    boundary = make_boundary()
    warnings: list[str] = []

    if doc.truncated:
        warnings.append(
            f"Document truncated at {cfg.ic_max_doc_chars} characters."
            if doc.language is Language.EN
            else f"Document tronqué à {cfg.ic_max_doc_chars} caractères."
        )

    # 1. Deterministic financial extraction & checks
    _notify(progress, "Running deterministic financial fact-checks...")
    metrics = extract_metrics(doc)
    facts = run_financial_checks(doc, metrics)

    # 2. Parallel independent reviews in canonical order (VC_PARTNER, CFO, TARGET_CUSTOMER)
    _notify(progress, "Running parallel VC Partner, CFO, and Target Customer reviews...")
    reviewers = _build_reviewers(llm, cfg.llm_temperature)
    per_agent_warnings: dict[AgentRole, list[str]] = {role: [] for role in REVIEWER_ROLES}

    def _run_single_review(role: AgentRole) -> AgentReview:
        return reviewers[role].review(
            doc,
            facts,
            boundary,
            warnings=per_agent_warnings[role],
        )

    reviews: list[AgentReview] = []
    last_review_error: LLMError | None = None
    with ThreadPoolExecutor(max_workers=len(REVIEWER_ROLES)) as pool:
        futures = {role: pool.submit(_run_single_review, role) for role in REVIEWER_ROLES}
        for role in REVIEWER_ROLES:
            try:
                reviews.append(futures[role].result())
            except LLMError as exc:
                last_review_error = exc
                per_agent_warnings[role].append(
                    f"Reviewer '{role.value}' failed and was skipped: {exc}"
                    if doc.language is Language.EN
                    else f"Évaluateur '{role.value}' en échec et ignoré : {exc}"
                )

    for role in REVIEWER_ROLES:
        warnings.extend(per_agent_warnings[role])

    if not reviews:
        if last_review_error is not None:
            raise last_review_error
        raise LLMError("All committee reviewers failed.")  # pragma: no cover

    # 3. Divergence detection & bounded cross-examination rounds
    active_roles = tuple(rev.agent for rev in reviews)
    divergences = compute_divergences(reviews, threshold=DIVERGENCE_THRESHOLD)
    contested = [d for d in divergences if d.triggers_debate][: cfg.ic_debate_rounds]
    chair = ICChairAgent(llm, temperature=cfg.llm_temperature)
    debate_rounds: list[DebateRound] = []

    for round_idx, div in enumerate(contested, start=1):
        _notify(
            progress,
            f"Cross-examination round {round_idx}/{len(contested)} on {div.pillar.label} "
            f"(spread {div.spread:.0f} pts)...",
        )
        topic = chair.build_round_topic(div, doc.language)
        positions_md = format_positions_markdown(div, reviews)
        opening_transcript = format_turns_transcript(())

        turn_warnings: dict[AgentRole, list[str]] = {role: [] for role in active_roles}

        def _run_turn(
            role: AgentRole,
            *,
            _div: object = div,
            _topic: str = topic,
            _pos: str = positions_md,
            _trans: str = opening_transcript,
            _warn_map: dict[AgentRole, list[str]] = turn_warnings,
        ) -> DebateTurn | None:
            from investment_committee.schemas import PillarDivergence as _PD

            if not isinstance(_div, _PD):  # pragma: no cover - type narrowing guard
                return None
            return reviewers[role].debate_turn(
                doc=doc,
                facts=facts,
                pillar=_div.pillar,
                topic=_topic,
                positions_markdown=_pos,
                transcript_markdown=_trans,
                reviews=reviews,
                boundary=boundary,
                warnings=_warn_map[role],
            )

        raw_turns: list[DebateTurn | None] = []
        with ThreadPoolExecutor(max_workers=len(active_roles)) as pool:
            t_futures = {role: pool.submit(_run_turn, role) for role in active_roles}
            for role in active_roles:
                try:
                    raw_turns.append(t_futures[role].result())
                except LLMError as exc:
                    turn_warnings[role].append(
                        f"Debate turn for '{role.value}' failed and was skipped: {exc}"
                        if doc.language is Language.EN
                        else f"Tour de débat de '{role.value}' en échec et ignoré : {exc}"
                    )

        for role in active_roles:
            warnings.extend(turn_warnings[role])

        turns: list[DebateTurn] = [t for t in raw_turns if t is not None]
        resolved_round = chair.resolve_debate_round(
            round_number=round_idx,
            divergence=div,
            topic=topic,
            turns=turns,
            reviews=reviews,
            doc=doc,
            facts=facts,
            boundary=boundary,
            warnings=warnings,
        )
        debate_rounds.append(resolved_round)

    # 4. Preview scorecard -> IC Chair Memo (contains no verdict field)
    scorecard_preview = compute_scorecard(
        reviews,
        facts,
        debate_rounds,
        doc.injection_findings,
    )
    _notify(progress, "Synthesising Investment Committee Memorandum...")
    memo = chair.write_memo(
        doc=doc,
        facts=facts,
        reviews=reviews,
        debate=debate_rounds,
        scorecard_preview=scorecard_preview,
        boundary=boundary,
        warnings=warnings,
    )

    # 5. Verbatim citation verification across all artefacts
    _notify(progress, "Verifying verbatim citations against document sections...")
    facts, reviews, debate_rounds, memo, dropped_citations = verify_pipeline_citations(
        doc,
        facts,
        reviews,
        debate_rounds,
        memo,
    )
    if dropped_citations > 0:
        warnings.append(
            f"{dropped_citations} citation(s) non vérifiable(s) supprimée(s)."
            if doc.language is Language.FR
            else (
                f"Dropped {dropped_citations} unverifiable citation(s) "
                "not found in source sections."
            )
        )

    # 6. Final deterministic scorecard & verdict
    _notify(progress, "Computing deterministic scorecard and verdict...")
    scorecard = compute_scorecard(
        reviews,
        facts,
        debate_rounds,
        doc.injection_findings,
    )

    duration = round(max(0.0, time.perf_counter() - t0), 3)
    metadata = ReportMetadata(
        tool_version=__version__,
        provider=cfg.resolved_provider().value,
        model=cfg.resolved_model(),
        mock=cfg.is_mock,
        document_sha256_short=doc.sha256_short,
        duration_seconds=duration,
        language=doc.language,
        debate_rounds=len(debate_rounds),
        warnings=warnings,
    )
    return CommitteeReport(
        metadata=metadata,
        document=doc,
        facts=facts,
        reviews=reviews,
        divergences=divergences,
        debate=debate_rounds,
        memo=memo,
        scorecard=scorecard,
    )


def run_committee(
    source: Path | str,
    settings: Settings | None = None,
    *,
    client: LLMClient | None = None,
    language_override: Language | None = None,
    progress: Callable[[str], None] | None = None,
    inline_text: bool = False,
    source_name: str = "inline_pitch.md",
) -> CommitteeReport:
    """Ingest ``source`` (file path or inline pitch text) and run the full committee pipeline."""
    cfg = settings if settings is not None else load_settings()
    _notify(progress, "Ingesting document and running security gate...")

    if isinstance(source, str) and (inline_text or "\n" in source):
        doc = load_document_from_text(
            source,
            source_name=source_name,
            max_chars=cfg.ic_max_doc_chars,
            language_override=language_override,
        )
    else:
        doc = load_document(
            Path(source),
            max_chars=cfg.ic_max_doc_chars,
            language_override=language_override,
        )

    return run_committee_on_document(
        doc,
        cfg,
        client=client,
        progress=progress,
    )
