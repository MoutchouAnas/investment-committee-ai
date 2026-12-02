#!/usr/bin/env python3
"""Pre-publication security, privacy, and repository hygiene scanner.

Scans all Git-tracked and non-ignored files in the repository to guarantee:
1. No `.env` files, private keys, certificates, or credential stores.
2. No confidential documents (`*.pdf`, Office files) outside `examples/synthetic/`.
3. No API keys, bearer tokens, or high-risk secret assignments.
4. No personal email addresses (only `@example.com` / `@example.org` / `noreply@github.com`).
5. No local filesystem paths (user home directories, Windows user paths) or host identities.
6. No oversized files (> 1 MiB by default).
7. `.gitignore` actively blocks `.env`, `private_inputs/`, `outputs/`, and arbitrary `*.pdf`.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import socket
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Final

MAX_FILE_BYTES_DEFAULT: Final[int] = 1_048_576  # 1 MiB

FORBIDDEN_EXACT_NAMES: Final[frozenset[str]] = frozenset(
    {
        ".env",
        ".env.local",
        ".env.development",
        ".env.production",
        ".env.test",
        ".envrc",
        "token.json",
        "credentials.json",
    }
)

FORBIDDEN_SUFFIXES: Final[tuple[str, ...]] = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".secret",
    ".secrets",
    ".docx",
    ".doc",
    ".pptx",
    ".ppt",
    ".xlsx",
    ".xls",
)

FORBIDDEN_DIR_PREFIXES: Final[tuple[str, ...]] = (
    "private_inputs/",
    "inputs/",
    "outputs/",
    "reports/",
    "logs/",
    "secrets/",
)

ALLOWED_PDF_PREFIX: Final[str] = "examples/synthetic/"

ALLOWED_EMAIL_DOMAINS: Final[frozenset[str]] = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "test.example",
        "localhost",
    }
)
ALLOWED_EXACT_EMAILS: Final[frozenset[str]] = frozenset(
    {
        "noreply@github.com",
    }
)

PLACEHOLDER_VALUES: Final[frozenset[str]] = frozenset(
    {
        "your_api_key_here",
        "your-api-key-here",
        "changeme",
        "replace_me",
        "placeholder",
        "none",
        "null",
        "unset",
        "mock",
        "xxx",
        "xxxx",
    }
)

# Built dynamically without embedding literal home path prefixes in source text.
_UNIX_HOME_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_])/" + r"home/[A-Za-z0-9._-]{2,}"
)
_MAC_HOME_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_])/" + r"Users/[A-Za-z0-9._-]{2,}"
)
_WIN_HOME_RE: Final[re.Pattern[str]] = re.compile(r"[A-Za-z]:\\" + r"Users\\[A-Za-z0-9._-]{2,}")

SECRET_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("pem_private_key", re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")),
    ("openai_api_key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}\b")),
    ("openrouter_api_key", re.compile(r"\bsk-or-v1-[A-Za-z0-9]{32,}\b")),
    ("groq_api_key", re.compile(r"\bgsk_[A-Za-z0-9]{24,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b")),
    ("github_fine_grained_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b")),
    (
        "env_secret_assignment",
        re.compile(
            r"(?im)^[ \t]*(?:export[ \t]+)?(?:GEMINI_API_KEY|GROQ_API_KEY|OPENROUTER_API_KEY|"
            r"OPENAI_API_KEY|LLM_API_KEY|API_KEY|SECRET_KEY|ACCESS_TOKEN)[ \t]*=[ \t]*"
            r"['\"]?([^\s#'\"]+)['\"]?"
        ),
    ),
)

EMAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b([A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,}))\b"
)

# Marker allowed ONLY inside dedicated unit-test files that test redaction/scanner regexes.
TEST_FIXTURE_ALLOW_COMMENT: Final[str] = "audit:allow-test-fixture"


@dataclass(frozen=True)
class AuditFinding:
    """Single security or hygiene violation discovered during audit."""

    category: str
    rule: str
    path: str
    line: int | None
    detail: str


@dataclass
class AuditReport:
    """Aggregated outcome of a repository pre-publication scan."""

    scanned_files: int = 0
    gitignore_checks_passed: bool = True
    findings: list[AuditFinding] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.gitignore_checks_passed and not self.findings

    def to_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "scanned_files": self.scanned_files,
            "gitignore_checks_passed": self.gitignore_checks_passed,
            "finding_count": len(self.findings),
            "findings": [asdict(f) for f in self.findings],
        }


def list_candidate_files(repo_root: Path) -> list[Path]:
    """Return all tracked + untracked-non-ignored files in ``repo_root``."""
    git_dir = repo_root / ".git"
    if git_dir.exists():
        proc = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=repo_root,
            check=True,
            capture_output=True,
        )
        raw_paths = [
            p.decode("utf-8", errors="surrogateescape") for p in proc.stdout.split(b"\0") if p
        ]
        return sorted(
            (repo_root / rel for rel in raw_paths if (repo_root / rel).is_file()),
            key=lambda p: p.as_posix(),
        )

    ignored_dirs = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".mypy_cache",
        ".ruff_cache",
        ".pytest_cache",
    }
    results: list[Path] = []
    for path in repo_root.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(repo_root).parts
        if any(part in ignored_dirs for part in rel_parts):
            continue
        results.append(path)
    return sorted(results, key=lambda p: p.as_posix())


def verify_gitignore_rules(repo_root: Path) -> list[AuditFinding]:
    """Verify `.gitignore` actively ignores sensitive paths via `git check-ignore`."""
    if not (repo_root / ".git").exists():
        return []

    must_ignore = (
        ".env",
        ".env.local",
        "private_inputs/confidential_deck.pdf",
        "outputs/report.html",
        "logs/app.log",
        "confidential.pdf",
        "secret.pem",
    )
    must_not_ignore = (
        ".env.example",
        "examples/synthetic/sample.pdf",
    )
    issues: list[AuditFinding] = []

    for rel in must_ignore:
        res = subprocess.run(
            ["git", "check-ignore", "-q", rel],
            cwd=repo_root,
            check=False,
            capture_output=True,
        )
        if res.returncode != 0:
            issues.append(
                AuditFinding(
                    category="gitignore",
                    rule="missing_ignore_rule",
                    path=".gitignore",
                    line=None,
                    detail=f"Sensitive path pattern is NOT ignored by Git: {rel}",
                )
            )

    for rel in must_not_ignore:
        res = subprocess.run(
            ["git", "check-ignore", "-q", rel],
            cwd=repo_root,
            check=False,
            capture_output=True,
        )
        if res.returncode == 0:
            issues.append(
                AuditFinding(
                    category="gitignore",
                    rule="overbroad_ignore_rule",
                    path=".gitignore",
                    line=None,
                    detail=(
                        f"Expected public template/synthetic path is unexpectedly ignored: {rel}"
                    ),
                )
            )
    return issues


def _is_placeholder_secret(value: str) -> bool:
    cleaned = value.strip().strip("'\"").lower()
    if not cleaned or cleaned in PLACEHOLDER_VALUES:
        return True
    if cleaned.startswith(("your_", "your-", "<", "${", "{{")):
        return True
    return all(ch == "x" or ch == "*" for ch in cleaned)


def _scan_text_content(
    rel_posix: str,
    text: str,
    *,
    is_test_file: bool,
    host_markers: tuple[str, ...],
) -> list[AuditFinding]:
    findings: list[AuditFinding] = []
    lines = text.splitlines()

    for idx, line in enumerate(lines, start=1):
        allow_fixture = is_test_file and (TEST_FIXTURE_ALLOW_COMMENT in line)

        for rule_name, pattern in SECRET_PATTERNS:
            for match in pattern.finditer(line):
                if allow_fixture:
                    continue
                if rule_name == "env_secret_assignment":
                    assigned_val = match.group(1)
                    if _is_placeholder_secret(assigned_val):
                        continue
                findings.append(
                    AuditFinding(
                        category="secret",
                        rule=rule_name,
                        path=rel_posix,
                        line=idx,
                        detail=f"Potential secret matched rule '{rule_name}'",
                    )
                )

        if not allow_fixture:
            for path_rule, path_re in (
                ("unix_home_path", _UNIX_HOME_RE),
                ("mac_home_path", _MAC_HOME_RE),
                ("windows_user_path", _WIN_HOME_RE),
            ):
                if path_re.search(line):
                    findings.append(
                        AuditFinding(
                            category="local_path",
                            rule=path_rule,
                            path=rel_posix,
                            line=idx,
                            detail=f"Local user filesystem path matched '{path_rule}'",
                        )
                    )

        for email_match in EMAIL_RE.finditer(line):
            if allow_fixture:
                continue
            full_email = email_match.group(1).lower()
            domain = email_match.group(2).lower()
            if full_email in ALLOWED_EXACT_EMAILS or domain in ALLOWED_EMAIL_DOMAINS:
                continue
            findings.append(
                AuditFinding(
                    category="pii",
                    rule="non_synthetic_email",
                    path=rel_posix,
                    line=idx,
                    detail=f"Non-synthetic email domain '{domain}' is not allowed",
                )
            )

        lower_line = line.lower()
        for marker in host_markers:
            if marker and marker in lower_line:
                findings.append(
                    AuditFinding(
                        category="system_leak",
                        rule="machine_identity",
                        path=rel_posix,
                        line=idx,
                        detail="Current machine hostname/user path marker detected",
                    )
                )

    return findings


def scan_repository(
    repo_root: Path,
    *,
    max_file_bytes: int = MAX_FILE_BYTES_DEFAULT,
    check_gitignore: bool = True,
) -> AuditReport:
    """Run all pre-publication security & privacy checks on ``repo_root``."""
    report = AuditReport()
    if check_gitignore:
        gi_issues = verify_gitignore_rules(repo_root)
        if gi_issues:
            report.gitignore_checks_passed = False
            report.findings.extend(gi_issues)

    # Host-specific markers that must never appear in committed files (skip generic short names).
    dynamic_markers: list[str] = []
    try:
        hostname = socket.gethostname().strip().lower()
        if len(hostname) >= 6 and hostname not in {"localhost", "ubuntu", "debian"}:
            dynamic_markers.append(hostname)
    except OSError:
        pass
    try:
        user = getpass.getuser().strip().lower()
        # Only match explicit `/<home>/<user>` style sequences, not English words.
        if user:
            dynamic_markers.append(f"/{user}/")
    except Exception:  # noqa: BLE001, S110
        pass
    host_markers = tuple(dict.fromkeys(dynamic_markers))

    candidates = list_candidate_files(repo_root)
    report.scanned_files = len(candidates)

    for file_path in candidates:
        rel_posix = file_path.relative_to(repo_root).as_posix()
        name = file_path.name
        lower_name = name.lower()

        # 1. Forbidden directories
        if any(rel_posix.startswith(prefix) for prefix in FORBIDDEN_DIR_PREFIXES):
            report.findings.append(
                AuditFinding(
                    category="forbidden_file",
                    rule="forbidden_directory",
                    path=rel_posix,
                    line=None,
                    detail=(
                        "File resides inside a confidential/output directory "
                        "that must never be tracked"
                    ),
                )
            )

        # 2. `.env` variants (everything except `.env.example`)
        if (
            lower_name in FORBIDDEN_EXACT_NAMES
            or (lower_name.startswith(".env") and lower_name != ".env.example")
            or lower_name.endswith(".env")
        ):
            report.findings.append(
                AuditFinding(
                    category="forbidden_file",
                    rule="dotenv_file",
                    path=rel_posix,
                    line=None,
                    detail="Environment file detected (only .env.example is permitted)",
                )
            )

        # 3. Private keys, certs, DBs, Office docs
        if lower_name.endswith(FORBIDDEN_SUFFIXES) or lower_name.startswith(
            ("id_rsa", "id_ed25519", "id_ecdsa", "client_secret", "service-account")
        ):
            report.findings.append(
                AuditFinding(
                    category="forbidden_file",
                    rule="sensitive_extension",
                    path=rel_posix,
                    line=None,
                    detail=f"Forbidden file type or credential filename: {name}",
                )
            )

        # 4. PDF policy: allowed ONLY under `examples/synthetic/`
        if lower_name.endswith(".pdf") and not rel_posix.startswith(ALLOWED_PDF_PREFIX):
            report.findings.append(
                AuditFinding(
                    category="forbidden_file",
                    rule="unauthorized_pdf",
                    path=rel_posix,
                    line=None,
                    detail=f"PDF outside '{ALLOWED_PDF_PREFIX}' is forbidden to prevent deck leaks",
                )
            )

        # 5. Size check
        size_bytes = file_path.stat().st_size
        if size_bytes > max_file_bytes:
            report.findings.append(
                AuditFinding(
                    category="oversized_file",
                    rule="max_file_bytes",
                    path=rel_posix,
                    line=None,
                    detail=f"File size {size_bytes} bytes exceeds limit ({max_file_bytes} bytes)",
                )
            )

        # 6. Content scan (skip binary files cleanly after checking for PEM/key bytes)
        raw = file_path.read_bytes()
        if b"\x00" in raw:
            if b"PRIVATE KEY-----" in raw:
                report.findings.append(
                    AuditFinding(
                        category="secret",
                        rule="binary_private_key",
                        path=rel_posix,
                        line=None,
                        detail="Private key marker detected inside binary file",
                    )
                )
            continue

        text = raw.decode("utf-8", errors="replace")
        is_test_file = rel_posix.startswith("tests/")
        report.findings.extend(
            _scan_text_content(
                rel_posix,
                text,
                is_test_file=is_test_file,
                host_markers=host_markers,
            )
        )

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Scan repository files for secrets, PII, local paths, and forbidden artifacts."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root directory (defaults to project root).",
    )
    parser.add_argument(
        "--max-bytes",
        type=int,
        default=MAX_FILE_BYTES_DEFAULT,
        help="Maximum allowed file size in bytes (default: 1048576).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Enforce gitignore verification in addition to file/content scanning.",
    )
    args = parser.parse_args(argv)

    repo_root = args.root.resolve()
    audit_report = scan_repository(
        repo_root,
        max_file_bytes=args.max_bytes,
        check_gitignore=True if args.strict else (repo_root / ".git").exists(),
    )

    if args.as_json:
        print(json.dumps(audit_report.to_dict(), indent=2))
    else:
        status = "PASS" if audit_report.passed else "FAIL"
        print(f"[prepublish-audit] Status: {status}")
        print(f"[prepublish-audit] Files scanned: {audit_report.scanned_files}")
        print(
            "[prepublish-audit] .gitignore policy verified: "
            f"{'yes' if audit_report.gitignore_checks_passed else 'NO'}"
        )
        print(f"[prepublish-audit] Findings: {len(audit_report.findings)}")
        for item in audit_report.findings:
            loc = f"{item.path}:{item.line}" if item.line is not None else item.path
            print(f"  - [{item.category}/{item.rule}] {loc} -> {item.detail}")

    return 0 if audit_report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
