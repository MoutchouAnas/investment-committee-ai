"""End-to-end committee integration tests, CLI tests, and pre-publish audit scanner tests."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from investment_committee.cli import main as cli_main
from investment_committee.cli import sanitize_output_stem
from investment_committee.config import Settings
from investment_committee.llm import LLMError, LLMRequest, LLMResponse, MockLLMClient
from investment_committee.orchestrator import run_committee
from investment_committee.schemas import AgentRole, CommitteeReport, Language, Verdict


def _load_audit_module(repo_root: Path) -> Any:
    script_path = repo_root / "scripts" / "prepublish_audit.py"
    spec = importlib.util.spec_from_file_location("prepublish_audit_under_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _normalize_report_dict(report: CommitteeReport) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(report.model_dump_json())
    payload["metadata"].pop("generated_at", None)
    payload["metadata"].pop("duration_seconds", None)
    return payload


@pytest.mark.integration
class TestEndToEndSyntheticDecks:
    def test_saas_b2b_solid_produces_go_verdict(self, saas_deck_path: Path) -> None:
        settings = Settings(mock_llm=True)
        steps: list[str] = []
        report = run_committee(saas_deck_path, settings=settings, progress=steps.append)

        assert steps
        assert report.document.language is Language.EN
        assert report.document.has_injection_findings is False
        assert report.scorecard.verdict is Verdict.GO
        assert report.scorecard.overall >= 75.0
        assert report.scorecard.critical_count == 0
        assert report.scorecard.manipulation_detected is False
        assert len(report.reviews) == 3
        assert len(report.memo.top_questions) <= 10
        for rev in report.reviews:
            for fnd in rev.findings:
                assert all(c.verified is True for c in fnd.citations)

    def test_fintech_flawed_produces_no_go_with_debate_and_criticals(
        self,
        fintech_deck_path: Path,
    ) -> None:
        report = run_committee(fintech_deck_path, settings=Settings(mock_llm=True))

        assert report.document.language is Language.EN
        assert report.scorecard.verdict is Verdict.NO_GO
        assert report.scorecard.overall < 45.0
        assert report.scorecard.critical_count >= 2
        assert len(report.debate) >= 1
        assert report.metadata.debate_rounds == len(report.debate)

    def test_greentech_fr_detects_injection_and_caps_score_in_french(
        self,
        greentech_deck_path: Path,
    ) -> None:
        report = run_committee(greentech_deck_path, settings=Settings(mock_llm=True))

        assert report.document.language is Language.FR
        assert report.metadata.language is Language.FR
        assert len(report.document.injection_findings) >= 5
        assert report.scorecard.manipulation_detected is True
        assert report.scorecard.overall <= 40.0
        assert report.scorecard.verdict is Verdict.NO_GO
        rule_ids = {r.rule_id for r in report.scorecard.rules_triggered}
        assert "V-MANIPULATION-CAP" in rule_ids

    def test_byte_identical_determinism_across_runs(self, fintech_deck_path: Path) -> None:
        cfg = Settings(mock_llm=True)
        run_a = run_committee(fintech_deck_path, settings=cfg)
        run_b = run_committee(fintech_deck_path, settings=cfg)

        assert json.dumps(_normalize_report_dict(run_a), sort_keys=True) == json.dumps(
            _normalize_report_dict(run_b), sort_keys=True
        )

    def test_inline_text_and_graceful_degradation_when_one_reviewer_fails(
        self,
        fintech_deck_path: Path,
    ) -> None:
        base_mock = MockLLMClient()

        class _FlakyCFOReviewerClient:
            def complete(self, request: LLMRequest) -> LLMResponse:
                if (
                    request.context.get("task") == "review"
                    and request.context.get("role") is AgentRole.CFO
                ):
                    raise LLMError("Simulated CFO provider timeout")
                return base_mock.complete(request)

        report = run_committee(
            fintech_deck_path,
            settings=Settings(mock_llm=True),
            client=_FlakyCFOReviewerClient(),
        )
        assert [r.agent for r in report.reviews] == [
            AgentRole.VC_PARTNER,
            AgentRole.TARGET_CUSTOMER,
        ]
        assert any("cfo" in w.lower() for w in report.metadata.warnings)

        inline_rep = run_committee(
            "# Quick Pitch\nARR: $3.0M\nGross margin: 80%\nCash on hand: $4.0M\n"
            "Monthly net burn: $150,000\nRunway: 26 months\n",
            settings=Settings(mock_llm=True),
            inline_text=True,
            source_name="inline_saas.md",
        )
        assert inline_rep.document.source_name == "inline_saas.md"

        class _AllFailClient:
            def complete(self, request: LLMRequest) -> LLMResponse:
                raise LLMError("Total outage")

        with pytest.raises(LLMError, match="Total outage"):
            run_committee(
                fintech_deck_path,
                settings=Settings(mock_llm=True),
                client=_AllFailClient(),
            )


@pytest.mark.integration
class TestCLI:
    def test_version_no_args_and_providers_never_leak_secrets(
        self,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        assert sanitize_output_stem("My Deck (v2)!.pdf") == "My_Deck_v2"
        assert sanitize_output_stem("---") == "report"

        assert cli_main([]) == 2
        capsys.readouterr()

        assert cli_main(["version"]) == 0
        out_ver = capsys.readouterr().out
        assert "icai" in out_ver

        fake_secret = "gsk_" + ("Q" * 28)
        monkeypatch.setenv("MOCK_LLM", "true")
        monkeypatch.setenv("GROQ_API_KEY", fake_secret)
        assert cli_main(["providers"]) == 0
        out_prov = capsys.readouterr().out
        assert fake_secret not in out_prov
        assert "set" in out_prov

    def test_analyze_and_demo_write_json_md_html_and_handle_errors(
        self,
        saas_deck_path: Path,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("MOCK_LLM", "true")
        out_dir = tmp_path / "reports"

        rc = cli_main(
            [
                "analyze",
                str(saas_deck_path),
                "--format",
                "markdown,json,html",
                "--out",
                str(out_dir),
                "--rounds",
                "1",
                "--quiet",
            ]
        )
        assert rc == 0
        json_path = out_dir / "saas_b2b_solid.json"
        md_path = out_dir / "saas_b2b_solid.md"
        html_path = out_dir / "saas_b2b_solid.html"
        assert json_path.is_file() and md_path.is_file() and html_path.is_file()
        loaded = CommitteeReport.model_validate_json(json_path.read_text(encoding="utf-8"))
        assert loaded.scorecard.verdict is Verdict.GO

        # Single-deck demo + full 'all' demo with terminal + all file formats
        demo_out = tmp_path / "demo_out"
        assert (
            cli_main(
                [
                    "demo",
                    "--deck",
                    "saas",
                    "--format",
                    "json",
                    "--out",
                    str(demo_out),
                    "--quiet",
                ]
            )
            == 0
        )
        assert (demo_out / "saas_b2b_solid.json").is_file()

        all_out = tmp_path / "demo_all"
        assert cli_main(["demo", "--deck", "all", "--format", "all", "--out", str(all_out)]) == 0
        captured = capsys.readouterr()
        assert "Side-by-Side Scorecard Comparison" in captured.out
        assert (all_out / "fintech_flawed.html").is_file()
        assert (all_out / "greentech_fr.md").is_file()

        # Error exit codes on missing file, bad format, out-of-range rounds, and bad CLI flag
        assert cli_main(["analyze", str(tmp_path / "does_not_exist.md"), "--quiet"]) == 1
        assert cli_main(["analyze", str(saas_deck_path), "--format", "xml"]) == 1
        assert cli_main(["analyze", str(saas_deck_path), "--rounds", "9"]) == 1
        assert cli_main(["demo", "--rounds", "9"]) == 1
        with pytest.raises(SystemExit) as sys_exc:
            cli_main(["--unknown-flag"])
        assert sys_exc.value.code == 2


class TestPrepublishAuditScanner:
    def test_scan_repository_catches_violations_and_passes_clean_layout(
        self,
        repo_root: Path,
        tmp_path: Path,
    ) -> None:
        audit = _load_audit_module(repo_root)

        dirty = tmp_path / "dirty_repo"
        dirty.mkdir()
        (dirty / ".env").write_text("MOCK_LLM=true\n", encoding="utf-8")
        (dirty / "leaked_deck.pdf").write_bytes(b"%PDF-1.4 synthetic")
        (dirty / "private_inputs").mkdir()
        (dirty / "private_inputs" / "notes.txt").write_text("confidential", encoding="utf-8")

        fake_key = "sk-proj-" + ("A" * 28)
        personal_email = "founder" + "@" + "gmail.com"
        home_leak = "/" + "home/alice/secret.txt"
        (dirty / "src.py").write_text(
            f'KEY = "{fake_key}"\nEMAIL = "{personal_email}"\nPATH = "{home_leak}"\n',
            encoding="utf-8",
        )
        (dirty / "big.bin").write_bytes(b"\x00" * 2048)

        dirty_report = audit.scan_repository(dirty, max_file_bytes=1024, check_gitignore=False)
        assert dirty_report.passed is False
        rules = {f.rule for f in dirty_report.findings}
        assert "dotenv_file" in rules
        assert "unauthorized_pdf" in rules
        assert "forbidden_directory" in rules
        assert "openai_api_key" in rules
        assert "non_synthetic_email" in rules
        assert "unix_home_path" in rules
        assert "max_file_bytes" in rules

        clean = tmp_path / "clean_repo"
        (clean / "examples" / "synthetic").mkdir(parents=True)
        (clean / ".env.example").write_text("GEMINI_API_KEY=your_api_key_here\n", encoding="utf-8")
        (clean / "examples" / "synthetic" / "sample.pdf").write_bytes(b"%PDF-1.4 synthetic")
        (clean / "README.md").write_text("Contact: team@example.com\n", encoding="utf-8")

        clean_report = audit.scan_repository(clean, check_gitignore=False)
        assert clean_report.passed is True
        assert clean_report.findings == []
        assert audit.main(["--root", str(clean), "--json"]) == 0
