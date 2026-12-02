#!/usr/bin/env python3
"""Privacy and sensitive-data guardrail scanner for Tax Document Hub.

Prevents personal tax documents, financial exports, PII (SSNs, EINs, IP PINs,
bank account/routing numbers), secrets, and local personal blocklist tokens
from entering Git commits, pushes, or pull requests.

Uses only the Python standard library so it can run identically in local Git
hooks and GitHub Actions workflows with zero setup overhead.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SYNTHETIC_FIXTURE_PREFIX = "fixtures/synthetic/"
ALLOWED_SYNTHETIC_EXTENSIONS = {".pdf", ".csv"}

FORBIDDEN_EXTENSIONS = {
    # Documents & spreadsheets
    ".pdf", ".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".ods", ".doc", ".docx", ".rtf",
    # Financial / accounting exports
    ".ofx", ".qfx", ".qbo", ".qif", ".iif",
    # Databases & archives
    ".db", ".sqlite", ".sqlite3", ".wal", ".shm", ".zip", ".7z", ".rar", ".tar", ".gz",
    # Scanned images / screenshots
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".heic",
    # Keys & certificates
    ".pem", ".key", ".p12", ".pfx", ".crt", ".jks",
}

TAX_SOFTWARE_EXT_RE = re.compile(r"^\.tax\d*$", re.IGNORECASE)

FORBIDDEN_PATH_PATTERNS = [
    (re.compile(r"(^|/)(local-data|private|years|TaxHub|fixtures/real|\.agents)(/|$)", re.IGNORECASE),
     "Path belongs to a strictly local-only data or local guardrail directory"),
    (re.compile(r"(^|/)AGENTS\.md$"),
     "Local AGENTS.md must remain untracked"),
    (re.compile(r"(^|/)app\.db(-wal|-shm)?$", re.IGNORECASE),
     "Local SQLite database must never be committed"),
    (re.compile(r"(^|/)\.env(\..+)?$", re.IGNORECASE),
     "Environment files must never be committed (use .env.example for templates)"),
    (re.compile(r"(^|/)[^/]*(tax[-_ ]?return|driver[-_ ]?license|social[-_ ]?security|bankrupt)[^/]*$", re.IGNORECASE),
     "Filename looks like a real personal/tax document"),
]

ALLOWED_ENV_TEMPLATES = {".env.example", ".env.template", ".env.sample"}

# Clearly fake placeholder EINs used in format hints, unit tests, and synthetic fixture generators.
UNIVERSAL_PLACEHOLDER_EINS = {"00-0000000", "12-3456789"}
SYNTHETIC_TEST_EINS = {"-".join(("45", "1234567")), "-".join(("99", "8887777"))}
SYNTHETIC_TEST_PATHS = ("python/tests/", "scripts/make_fixtures.py")

SSN_RE = re.compile(r"(?<!\d)(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?!\d)")
EIN_RE = re.compile(r"(?<!\d)\d{2}-\d{7}(?!\d)")
IP_PIN_RE = re.compile(r"(?i)(ip\s*pin|identity\s+protection\s+pin)[^\n]{0,30}\b\d{6}\b")
BANK_NUMBER_RE = re.compile(
    r"(?i)(routing\s*(?:transit\s*)?(?:number|no\.?|#)|account\s*(?:number|no\.?|#))\s*[:=#-]?\s*\d{7,17}\b"
)
LOCAL_TAX_PATH_RE = re.compile(r"(?i)[a-z]:\\[^\s\"']*tax[-_ ]?docs|/documents/taxhub[/]years/")

SECRET_PATTERNS = [
    (re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"), "Private key block"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{36,}\b"), "GitHub token"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b"), "GitHub fine-grained PAT"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key ID"),
    (re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{20,}\b"), "API secret key"),
]

# Binary / lockfile paths where full-text regex scanning adds noise without value.
SKIP_CONTENT_PATHS = {"package-lock.json", "renderer/package-lock.json"}


@dataclass
class Violation:
    path: str
    rule: str
    detail: str
    line: int | None = None

    def format(self) -> str:
        loc = f"{self.path}:{self.line}" if self.line is not None else self.path
        return f"  - [{self.rule}] {loc} — {self.detail}"


def _norm_path(raw: str) -> str:
    norm = raw.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _run_git(repo_root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def load_local_blocklist(repo_root: Path) -> list[tuple[str, re.Pattern[str]]]:
    """Load optional untracked personal blocklist patterns from .git/local-privacy-blocklist.txt."""
    env_path = os.environ.get("TAXHUB_PRIVACY_BLOCKLIST")
    if env_path:
        blocklist_path = Path(env_path)
    else:
        try:
            git_dir = Path(_run_git(repo_root, "rev-parse", "--git-dir").strip())
            if not git_dir.is_absolute():
                git_dir = repo_root / git_dir
            blocklist_path = git_dir / "local-privacy-blocklist.txt"
        except RuntimeError:
            blocklist_path = repo_root / ".git" / "local-privacy-blocklist.txt"

    if not blocklist_path.is_file():
        return []

    patterns: list[tuple[str, re.Pattern[str]]] = []
    for raw_line in blocklist_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("re:"):
            expr = line[3:].strip()
            if expr:
                patterns.append(("local-blocklist", re.compile(expr, re.IGNORECASE)))
        else:
            patterns.append(("local-blocklist", re.compile(re.escape(line), re.IGNORECASE)))
    return patterns


def check_path(path: str) -> list[Violation]:
    """Validate that a file path and extension are allowed in Git."""
    norm = _norm_path(path)
    name = norm.rsplit("/", 1)[-1]
    ext = Path(name).suffix.lower()
    violations: list[Violation] = []

    if name.lower() not in ALLOWED_ENV_TEMPLATES:
        for pattern, message in FORBIDDEN_PATH_PATTERNS:
            if pattern.search(norm):
                violations.append(Violation(norm, "forbidden-path", message))

    in_synthetic = norm.startswith(SYNTHETIC_FIXTURE_PREFIX)
    if TAX_SOFTWARE_EXT_RE.match(ext):
        violations.append(Violation(norm, "forbidden-extension", f"Tax software file ({ext}) must never be committed"))
    elif ext in FORBIDDEN_EXTENSIONS:
        if not (in_synthetic and ext in ALLOWED_SYNTHETIC_EXTENSIONS):
            violations.append(
                Violation(
                    norm,
                    "forbidden-extension",
                    f"Sensitive/binary data file ({ext}) is only permitted inside {SYNTHETIC_FIXTURE_PREFIX}",
                )
            )

    return violations


def check_text(
    path: str,
    text: str,
    local_patterns: list[tuple[str, re.Pattern[str]]] | None = None,
) -> list[Violation]:
    """Scan text content line-by-line for SSNs, EINs, IP PINs, bank numbers, secrets, and local blocklist terms."""
    norm = _norm_path(path)
    if norm.startswith(SYNTHETIC_FIXTURE_PREFIX) or norm in SKIP_CONTENT_PATHS:
        return []

    is_synthetic_test_file = norm.startswith(SYNTHETIC_TEST_PATHS)
    violations: list[Violation] = []

    for lineno, line in enumerate(text.splitlines(), start=1):
        if SSN_RE.search(line):
            violations.append(Violation(norm, "ssn-detected", "Unmasked SSN pattern detected", lineno))

        for match in EIN_RE.finditer(line):
            ein = match.group(0)
            if ein in UNIVERSAL_PLACEHOLDER_EINS:
                continue
            if is_synthetic_test_file and ein in SYNTHETIC_TEST_EINS:
                continue
            violations.append(Violation(norm, "ein-detected", "Unapproved EIN pattern detected", lineno))

        if IP_PIN_RE.search(line):
            violations.append(Violation(norm, "ip-pin-detected", "Potential IRS IP PIN detected", lineno))

        if BANK_NUMBER_RE.search(line):
            violations.append(Violation(norm, "bank-number-detected", "Potential bank routing/account number detected", lineno))

        if LOCAL_TAX_PATH_RE.search(line):
            violations.append(Violation(norm, "local-path-detected", "Reference to local tax archive directory detected", lineno))

        for pattern, label in SECRET_PATTERNS:
            if pattern.search(line):
                violations.append(Violation(norm, "secret-detected", f"{label} detected", lineno))

        for rule_name, pattern in (local_patterns or []):
            if pattern.search(line):
                # Intentionally omit the matched personal token from output/logs.
                violations.append(Violation(norm, rule_name, "Matched local personal privacy blocklist entry", lineno))

    return violations


def _read_staged_content(repo_root: Path, rel_path: str) -> str | None:
    proc = subprocess.run(
        ["git", "show", f":{rel_path}"],
        cwd=repo_root,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    if b"\x00" in proc.stdout[:8192]:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def _read_worktree_content(repo_root: Path, rel_path: str) -> str | None:
    full = repo_root / rel_path
    if not full.is_file():
        return None
    data = full.read_bytes()
    if b"\x00" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def scan_staged(repo_root: Path, local_patterns: list[tuple[str, re.Pattern[str]]]) -> list[Violation]:
    out = _run_git(repo_root, "diff", "--cached", "--name-only", "--diff-filter=ACMR")
    files = [f.strip() for f in out.splitlines() if f.strip()]
    violations: list[Violation] = []
    for rel in files:
        violations.extend(check_path(rel))
        content = _read_staged_content(repo_root, rel)
        if content is not None:
            violations.extend(check_text(rel, content, local_patterns))
    return violations


def scan_repo(repo_root: Path, local_patterns: list[tuple[str, re.Pattern[str]]]) -> list[Violation]:
    out = _run_git(repo_root, "ls-files")
    files = [f.strip() for f in out.splitlines() if f.strip()]
    violations: list[Violation] = []
    for rel in files:
        violations.extend(check_path(rel))
        content = _read_worktree_content(repo_root, rel)
        if content is not None:
            violations.extend(check_text(rel, content, local_patterns))
    return violations


def scan_diff(
    repo_root: Path,
    base: str,
    head: str,
    local_patterns: list[tuple[str, re.Pattern[str]]],
) -> list[Violation]:
    out = _run_git(repo_root, "diff", "--name-only", "--diff-filter=ACMR", f"{base}..{head}")
    files = [f.strip() for f in out.splitlines() if f.strip()]
    violations: list[Violation] = []
    for rel in files:
        violations.extend(check_path(rel))
        proc = subprocess.run(
            ["git", "show", f"{head}:{rel}"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0 and b"\x00" not in proc.stdout[:8192]:
            content = proc.stdout.decode("utf-8", errors="replace")
            violations.extend(check_text(rel, content, local_patterns))

    # Also scan commit messages in the range so PII cannot leak via commit metadata.
    commit_msgs = _run_git(repo_root, "log", "--format=%B", f"{base}..{head}")
    if commit_msgs.strip():
        violations.extend(check_text("<commit-messages>", commit_msgs, local_patterns))

    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Tax Document Hub privacy and sensitive-data scanner.")
    parser.add_argument("--mode", choices=("staged", "diff", "repo"), default="repo")
    parser.add_argument("--base", help="Base git ref/SHA (required for --mode diff)")
    parser.add_argument("--head", default="HEAD", help="Head git ref/SHA (for --mode diff)")
    parser.add_argument("--repo", default=".", help="Path to git repository root")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo).resolve()
    local_patterns = load_local_blocklist(repo_root)

    if args.mode == "staged":
        violations = scan_staged(repo_root, local_patterns)
    elif args.mode == "diff":
        if not args.base:
            parser.error("--base is required when --mode diff is used")
        violations = scan_diff(repo_root, args.base, args.head, local_patterns)
    else:
        violations = scan_repo(repo_root, local_patterns)

    if violations:
        print("PRIVACY CHECK FAILED — sensitive data or forbidden files detected:", file=sys.stderr)
        for v in violations:
            print(v.format(), file=sys.stderr)
        print(
            "\nRemove the sensitive content or keep real tax documents outside this repo.",
            file=sys.stderr,
        )
        return 1

    print(f"Privacy check passed ({args.mode}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
