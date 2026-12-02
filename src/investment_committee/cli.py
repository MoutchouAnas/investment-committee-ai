"""Command-line interface (``icai``): ``analyze``, ``demo``, ``providers``, ``version``."""

from __future__ import annotations

import argparse
import logging
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from rich import box
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from investment_committee import __version__
from investment_committee.config import ConfigError, Settings, load_settings
from investment_committee.ingestion import IngestionError
from investment_committee.llm import LLMError
from investment_committee.logging_utils import configure_logging
from investment_committee.orchestrator import run_committee
from investment_committee.prompts.rubric import VERDICT_LABELS
from investment_committee.report import (
    render_html_report,
    render_markdown_report,
    render_terminal_report,
)
from investment_committee.schemas import CommitteeReport, Language
from investment_committee.security.redaction import redact_secrets

__all__ = ["main", "sanitize_output_stem"]

_VALID_FORMATS: Final = frozenset({"terminal", "html", "md", "json"})
_DEMO_DECK_FILES: Final[dict[str, str]] = {
    "saas": "saas_b2b_solid.md",
    "fintech": "fintech_flawed.md",
    "greentech": "greentech_fr.md",
}
_SAFE_STEM_RE: Final = re.compile(r"[^A-Za-z0-9_-]+")


def sanitize_output_stem(raw_name: str) -> str:
    """Convert an arbitrary source filename into a safe `[A-Za-z0-9_-]` file stem."""
    stem = Path(raw_name).stem
    cleaned = _SAFE_STEM_RE.sub("_", stem).strip("_-")
    return cleaned[:96] if cleaned else "report"


def _parse_formats(raw_formats: Sequence[str]) -> set[str]:
    selected: set[str] = set()
    for group in raw_formats:
        for token in group.split(","):
            norm = token.strip().lower()
            if not norm:
                continue
            if norm == "markdown":
                norm = "md"
            if norm == "all":
                selected.update(_VALID_FORMATS)
                continue
            if norm not in _VALID_FORMATS:
                allowed = ", ".join(sorted(_VALID_FORMATS)) + ", all"
                raise ConfigError(f"Unsupported --format '{norm}' (expected: {allowed}).")
            selected.add(norm)
    return selected or {"terminal"}


def _write_confined(out_dir: Path, filename: str, content: str) -> Path:
    resolved_dir = out_dir.resolve()
    resolved_dir.mkdir(parents=True, exist_ok=True)
    target = (resolved_dir / filename).resolve()
    if not target.is_relative_to(resolved_dir):
        raise IngestionError("Refusing to write outside target output directory.")
    target.write_text(content, encoding="utf-8")
    return target


def _display_rel_path(path: Path) -> str:
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return path.name


def _save_report_files(
    report: CommitteeReport,
    formats: set[str],
    out_dir: Path,
) -> list[Path]:
    written: list[Path] = []
    file_formats = formats - {"terminal"}
    if not file_formats:
        return written

    stem = sanitize_output_stem(report.document.source_name)
    if "json" in file_formats:
        json_text = report.model_dump_json(indent=2) + "\n"
        written.append(_write_confined(out_dir, f"{stem}.json", json_text))
    if "md" in file_formats:
        md_text = render_markdown_report(report)
        written.append(_write_confined(out_dir, f"{stem}.md", md_text))
    if "html" in file_formats:
        html_text = render_html_report(report)
        written.append(_write_confined(out_dir, f"{stem}.html", html_text))
    return written


def _locate_synthetic_dir() -> Path | None:
    """Locate ``examples/synthetic`` relative to CWD or editable repository checkout."""
    candidates = [
        Path.cwd() / "examples" / "synthetic",
        Path(__file__).resolve().parents[2] / "examples" / "synthetic",
    ]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="icai",
        description="Local multi-agent Investment Committee AI for business plans and pitch decks.",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"icai {__version__}",
    )

    sub = parser.add_subparsers(dest="command")

    # analyze
    p_analyze = sub.add_parser(
        "analyze",
        help="Analyze a PDF, Markdown or TXT pitch document.",
    )
    p_analyze.add_argument(
        "path", type=Path, help="Path to input .pdf, .md, .markdown, or .txt file."
    )
    p_analyze.add_argument(
        "--format",
        action="append",
        default=None,
        help="Comma-separated output formats: terminal,html,md,json or all (default: terminal).",
    )
    p_analyze.add_argument(
        "--out",
        "--output-dir",
        dest="out",
        type=Path,
        default=None,
        help="Output directory for html/md/json artefacts (default: IC_OUTPUT_DIR or outputs/).",
    )
    p_analyze.add_argument(
        "--rounds",
        type=int,
        default=None,
        help="Maximum cross-examination debate rounds (0..5).",
    )
    p_analyze.add_argument(
        "--lang",
        choices=("auto", "en", "fr"),
        default="auto",
        help="Document/report language override (default: auto).",
    )
    p_analyze.add_argument("--quiet", "-q", action="store_true", help="Suppress progress messages.")
    p_analyze.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging.")

    # demo
    p_demo = sub.add_parser(
        "demo",
        help=(
            "Run deterministic offline demo on synthetic pitch decks (SaaS, FinTech, GreenTech FR)."
        ),
    )
    p_demo.add_argument(
        "--deck",
        choices=("saas", "fintech", "greentech", "all"),
        default="all",
        help="Synthetic deck to analyze (default: all).",
    )
    p_demo.add_argument(
        "--format",
        action="append",
        default=None,
        help="Comma-separated output formats: terminal,html,md,json or all (default: terminal).",
    )
    p_demo.add_argument(
        "--out",
        "--output-dir",
        dest="out",
        type=Path,
        default=None,
        help="Output directory for generated demo reports (default: outputs/).",
    )
    p_demo.add_argument(
        "--rounds",
        type=int,
        default=None,
        help="Maximum cross-examination debate rounds (0..5).",
    )
    p_demo.add_argument("--quiet", "-q", action="store_true", help="Suppress progress messages.")
    p_demo.add_argument("--verbose", "-v", action="store_true", help="Enable debug logging.")

    # providers
    sub.add_parser(
        "providers",
        help="Display active configuration and API key status (redacted, never prints secrets).",
    )

    # version
    sub.add_parser("version", help="Print icai version.")

    return parser


def _cmd_providers(console: Console) -> int:
    settings = load_settings()
    summary = settings.safe_summary()
    table = Table(title="Investment Committee AI — Active Provider Configuration", box=box.ROUNDED)
    table.add_column("Setting", style="bold cyan")
    table.add_column("Value")
    for key, val in summary.items():
        style = "green" if val in {"set", "true", "mock"} else ""
        table.add_row(escape(key), f"[{style}]{escape(val)}[/{style}]" if style else escape(val))
    console.print(table)
    return 0


def _cmd_analyze(args: argparse.Namespace, console: Console, err_console: Console) -> int:
    base_settings = load_settings()
    updates: dict[str, object] = {}
    if args.rounds is not None:
        if not 0 <= args.rounds <= 5:
            raise ConfigError("--rounds must be between 0 and 5.")
        updates["ic_debate_rounds"] = args.rounds
    if args.out is not None:
        updates["ic_output_dir"] = args.out
    settings = base_settings.model_copy(update=updates) if updates else base_settings

    formats = _parse_formats(args.format or ["terminal"])
    lang_override: Language | None = None if args.lang == "auto" else Language(args.lang)

    def _progress(msg: str) -> None:
        if not args.quiet:
            err_console.print(f"[dim]• {escape(msg)}[/dim]")

    report = run_committee(
        args.path,
        settings=settings,
        language_override=lang_override,
        progress=_progress,
    )

    if "terminal" in formats and not args.quiet:
        render_terminal_report(report, console=console)

    written = _save_report_files(report, formats, settings.ic_output_dir)
    if written and not args.quiet:
        rels = ", ".join(_display_rel_path(p) for p in written)
        err_console.print(f"[green]✓ Saved report artefact(s):[/green] {escape(rels)}")
    return 0


def _cmd_demo(args: argparse.Namespace, console: Console, err_console: Console) -> int:
    base_settings = load_settings()
    out_dir = args.out if args.out is not None else base_settings.ic_output_dir
    rounds = args.rounds if args.rounds is not None else base_settings.ic_debate_rounds
    if not 0 <= rounds <= 5:
        raise ConfigError("--rounds must be between 0 and 5.")

    # Demo always runs deterministically offline in mock mode.
    demo_settings = Settings(
        mock_llm=True,
        ic_debate_rounds=rounds,
        ic_output_dir=out_dir,
        ic_max_doc_chars=base_settings.ic_max_doc_chars,
    )
    formats = _parse_formats(args.format or ["terminal"])
    syn_dir = _locate_synthetic_dir()
    if syn_dir is None:
        raise IngestionError("Synthetic examples directory 'examples/synthetic' was not found.")

    deck_keys = ("saas", "fintech", "greentech") if args.deck == "all" else (args.deck,)
    reports: list[CommitteeReport] = []

    for key in deck_keys:
        deck_path = syn_dir / _DEMO_DECK_FILES[key]

        def _progress(msg: str, _k: str = key) -> None:
            if not args.quiet:
                err_console.print(f"[dim][{_k}] {escape(msg)}[/dim]")

        report = run_committee(deck_path, settings=demo_settings, progress=_progress)
        reports.append(report)

        if "terminal" in formats and not args.quiet:
            render_terminal_report(report, console=console)

        written = _save_report_files(report, formats, demo_settings.ic_output_dir)
        if written and not args.quiet:
            rels = ", ".join(_display_rel_path(p) for p in written)
            err_console.print(f"[green]✓ [{escape(key)}] Saved:[/green] {escape(rels)}")

    if len(reports) > 1 and not args.quiet:
        comp = Table(
            title="Synthetic Demo — Side-by-Side Scorecard Comparison",
            box=box.DOUBLE_EDGE,
        )
        comp.add_column("Deck", style="bold")
        comp.add_column("Lang", justify="center")
        comp.add_column("Score /100", justify="right")
        comp.add_column("Criticals", justify="right")
        comp.add_column("Debates", justify="right")
        comp.add_column("Manipulation Cap", justify="center")
        comp.add_column("Verdict", justify="center", style="bold")

        for rep in reports:
            sc = rep.scorecard
            v_lbl = VERDICT_LABELS[sc.verdict][rep.metadata.language]
            v_col = (
                "green"
                if sc.verdict.value == "GO"
                else ("yellow" if sc.verdict.value == "CONDITIONAL_GO" else "red")
            )
            comp.add_row(
                escape(rep.document.source_name),
                escape(rep.metadata.language.value.upper()),
                f"{sc.overall:.1f}",
                str(sc.critical_count),
                str(len(rep.debate)),
                "[bold red]YES[/bold red]" if sc.manipulation_detected else "[dim]no[/dim]",
                f"[{v_col}]{escape(v_lbl)}[/{v_col}]",
            )
        console.print(comp)

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``icai`` console script."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    verbose = bool(getattr(args, "verbose", False))
    quiet = bool(getattr(args, "quiet", False))
    log_level = logging.DEBUG if verbose else (logging.ERROR if quiet else logging.WARNING)
    configure_logging(level=log_level)

    console = Console()
    err_console = Console(stderr=True)

    if args.command is None:
        parser.print_help(sys.stderr)
        return 2

    if args.command == "version":
        console.print(f"icai {__version__}")
        return 0

    try:
        if args.command == "providers":
            return _cmd_providers(console)
        if args.command == "analyze":
            return _cmd_analyze(args, console, err_console)
        if args.command == "demo":
            return _cmd_demo(args, console, err_console)
    except (ConfigError, IngestionError, LLMError) as exc:
        err_console.print(f"[bold red]Error:[/bold red] {escape(redact_secrets(str(exc)))}")
        return 1

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
