# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""
Pure Classifiers, Predicates, and Constants for Completion Fence Hook (ADR-022).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import tempfile

from harness.discovery import detect_project_test_runner, is_ephemeral_scratch_path
from harness.trajectory.health import (
    ROLE_DEEP_EXECUTION,
    ROLE_FLIGHT_DIRECTOR,
    ROLE_FORENSIC_AUDITOR,
    ROLE_SWARM_ORCHESTRATOR,
    SOFT_CHECKPOINT_STEP_ADVISORY,
    normalize_role_str,
)
from harness.utils.workspace import is_harness_workspace

# Declarative cleanroom specification extensions (only these qualify for pure spec_dirty)
DECLARATIVE_SPEC_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".markdown", ".json", ".yaml", ".yml", ".proto", ".schema", ".fbs", ".toml", ".txt",
})

TIER_RANKS: dict[str, int] = {"spec": 0, "diff": 1, "affected": 2, "mutation": 2, "pkg": 3, "full": 4}

EXECUTIONER_HORIZON_STEPS: int = SOFT_CHECKPOINT_STEP_ADVISORY
CODE_MUTATION_TOOLS: frozenset[str] = frozenset({
    "write_file", "edit_file", "write_to_file", "replace_file_content",
    "multi_replace_file_content", "create_file", "insert_edit_into_file",
})

# Non-code files that do not trigger code dirty state
EXEMPT_FILENAMES: frozenset[str] = frozenset({
    ".gitignore", ".gitattributes", ".editorconfig", "package-lock.json",
    "uv.lock", "poetry.lock", "cargo.lock", "yarn.lock", "pnpm-lock.yaml", ".pnpm-lock.yaml",
})

EXEMPT_EXTENSIONS: frozenset[str] = frozenset({
    ".md", ".markdown", ".txt", ".rst", ".adoc", ".png", ".jpg", ".jpeg",
    ".gif", ".svg", ".ico", ".webp", ".bmp", ".tiff", ".lock",
})

CODE_EXTENSIONS: frozenset[str] = frozenset({
    ".py", ".pyi", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs",
    ".rs", ".go", ".c", ".cpp", ".cc", ".cxx", ".h", ".hpp",
    ".java", ".kt", ".kts", ".scala", ".rb", ".php", ".sh", ".bash", ".zsh",
    ".swift", ".cs", ".sql", ".html", ".css", ".scss", ".sass", ".less", ".vue", ".svelte",
})

COMMAND_PREFIX: str = (
    r"(?:^|[;&|(]\s*)(?:\b(?:sudo|nohup|exec|time|command)\s+|\benv\s+)?(?:\b[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*"
    r"(?:\b(?:uv\s+run|poetry\s+run|pdm\s+run|mise\s+exec)(?:\s+(?:--?[A-Za-z0-9_=-]+|--))*\s+)?\s*"
)

UNIVERSAL_TEST_RUNNER_PATTERNS: tuple[re.Pattern, ...] = (
    # 1. Python runners: pytest, unittest, harness.cli test, tox, nox
    re.compile(
        COMMAND_PREFIX
        + r"(?:pytest(?=[\s;&|)]|$)|python3?(?:\.\d+)?(?:\.exe)?\s+-m\s+(?:unittest(?=[\s;&|)]|$)|pytest(?=[\s;&|)]|$)|harness(?:\.cli)?\s+test\b)|tox\b|nox\b)"
    ),
    # 2. JS/TS/Node/Bun package manager invocations: pnpm, npm, yarn, bun test/t
    re.compile(
        COMMAND_PREFIX
        + r"(?:pnpm|npm|yarn|bun)\s+(?:(?:--filter|--dir|--cwd|-C|--prefix)\s+[^\s]+\s+|(?:-w|-r|--workspace-root|--recursive)\s+)*(?:run\s+)?(?:test(?::\w+)?|t)\b"
    ),
    # 3. Direct test frameworks & npx/pnpx/bunx/yarn dlx runners: vitest, playwright, jest
    re.compile(
        COMMAND_PREFIX
        + r"(?:(?:npx|pnpx|bunx|yarn(?:\s+dlx)?|pnpm(?:\s+exec)?|bun)\s+)?(?:vitest(?!\s+init\b)(?:\s+(?:run|--run))?|playwright\s+test|jest)(?=[\s;&|)]|$)"
    ),
    # 4. Node native test runner (node --test)
    re.compile(COMMAND_PREFIX + r"node(?:\.exe)?\s+--test\b"),
    # 5. Monorepo runners: turborepo
    re.compile(COMMAND_PREFIX + r"turbo(?:\s+run)?\s+test\b"),
    # 6. Rust runners: cargo test, cargo nextest
    re.compile(COMMAND_PREFIX + r"cargo\s+(?:nextest(?:\s+run)?|test)\b"),
    # 7. Go runners: go test, gotestsum
    re.compile(COMMAND_PREFIX + r"(?:go\s+test\b|gotestsum\b)"),
    # 8. CMake / CTest
    re.compile(COMMAND_PREFIX + r"ctest(?=[\s;&|)]|$)"),
    # 9. Make / Ninja test targets
    re.compile(COMMAND_PREFIX + r"(?:make|ninja)\s+(?:test|check|verify)\b"),
    # 10. Java Maven: mvn, ./mvnw test / verify
    re.compile(COMMAND_PREFIX + r"(?:\./)?(?:mvn|mvnw)(?:\.cmd|\.sh)?\s+(?:test|verify)\b"),
    # 11. Java / Kotlin Gradle: gradle, ./gradlew test / check
    re.compile(COMMAND_PREFIX + r"(?:\./)?(?:gradle|gradlew)(?:\.bat)?\s+(?:test|check)\b"),
    # 12. .NET / C# / F#: dotnet test
    re.compile(COMMAND_PREFIX + r"dotnet(?:\.exe)?\s+test\b"),
    # 13. Elixir: mix test
    re.compile(COMMAND_PREFIX + r"mix\s+test\b"),
    # 14. Agyis / PSL project CLI
    re.compile(
        COMMAND_PREFIX
        + r"(?:(?:\./)?(?:agyis|psl)\s+test\b|python3?(?:\.\d+)?\s+-m\s+harness(?:\.cli)?\s+test\b)"
    ),
    # 14. Cleanroom REA & spec verification
    re.compile(
        COMMAND_PREFIX
        + r"(?:rea\s+(?:verify|verify-reconstruction|test|evaluate-coverage)\b|(?:\./)?(?:agyis|psl)\s+verify\b|python3?(?:\.\d+)?\s+-m\s+harness(?:\.cli)?\s+(?:verify|verify-cleanroom)\b)"
    ),
    # 15. Shell test suites
    re.compile(COMMAND_PREFIX + r"(?:(?:bash|sh)\s+|\./)tests?/[^\s]+\.sh\b"),
)

HARNESS_TEST_RUNNER_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(COMMAND_PREFIX + r"(?:(?:\./)?(?:agyis|psl)\s+test\b)"),
    re.compile(
        COMMAND_PREFIX
        + r"python3?(?:\.\d+)?\s+-m\s+(?:harness(?:\.cli)?\s+test|unittest(?=[\s;&|)]|$)|pytest(?=[\s;&|)]|$))"
    ),
    re.compile(COMMAND_PREFIX + r"pytest(?=[\s;&|)]|$)"),
    re.compile(
        COMMAND_PREFIX
        + r"(?:rea\s+(?:verify|verify-reconstruction|test|evaluate-coverage)\b|(?:\./)?(?:agyis|psl)\s+verify\b|python3?(?:\.\d+)?\s+-m\s+harness(?:\.cli)?\s+(?:verify|verify-cleanroom)\b)"
    ),
)

SHELL_MUTATION_PATTERNS = (
    re.compile(r"\bsed\s+(?:-[a-zA-Z]*i|--in-place)\b"),
    re.compile(r"\bgit\s+(?:apply|restore|checkout\s+--)\b"),
    re.compile(
        r"(?:^|[;&|(\n])\s*(?:\b(?:sudo|nohup|exec|time|command|env)\s+)*"
        r"(?:[A-Za-z_][A-Za-z0-9_]*=[^\s]+\s+)*patch(?=$|[\s<;|&)])"
    ),
)


normalize_role = normalize_role_str


def classify_test_tier(command: str) -> str:
    """Classifies a recognized test command into its verification tier (RFC-051 Phase 2 R4)."""
    cmd_clean = command.strip()

    # Spec tier for cleanroom spec verification
    if (
        re.search(r"\b(?:rea\s+(?:verify|verify-reconstruction|evaluate-coverage))\b", cmd_clean)
        or re.search(r"(?:^|[\s;&|])(?:\./)?(?:agyis|psl)\s+verify\b", cmd_clean)
        or re.search(r"(?:^|[\s;&|])python3?(?:\.\d+)?\s+-m\s+harness(?:\.cli)?\s+verify\b", cmd_clean)
    ):
        return "spec"

    # 0. Diff-aware micro-mutation testing
    if "--mutation" in cmd_clean:  # agyis: no-mutant mutation string literal
        return "mutation"

    # 1. Tier 1A: Diff-targeted
    if re.search(r"(?:--diff\b|:(?:diff|related)\b|\bvitest\s+(?:run\s+)?related\b|--findRelatedTests\b|--picked\b)", cmd_clean):
        return "diff"

    # 2. Tier 1B: Affected blast-radius
    if re.search(r"(?:--affected\b|:affected\b|\bnx\s+affected\b)", cmd_clean):
        return "affected"
    # Targeted test file invocations (e.g. pytest tests/test_foo.py, vitest run src/a.test.ts)
    if not re.search(r"\bdiscover\b", cmd_clean):
        if re.search(r"\b(?:pytest|unittest|vitest|jest)\b.*\b(?:tests?/[^\s;&|]+\.py|\S+\.(?:test|spec)\.[a-zA-Z0-9]+)\b", cmd_clean):
            return "affected"
        if re.search(r"\bcargo\s+test\s+(?:--test\b|-t\b)", cmd_clean):
            return "affected"

    # 3. Tier 2A: Package-scoped
    if re.search(r"(?:--pkg\b|:pkg\b|--filter\s+[^\s]+\s+test\b|-p\s+[^\s]+\b|--package\b)", cmd_clean):
        return "pkg"

    # 4. Tier 2B: Full suite (default for unqualified test commands)
    return "full"


_AMBIENT_TS_DECLARATION_SUFFIXES: tuple[str, ...] = (".d.ts", ".d.mts", ".d.cts")
_QUOTED_SHELL_ARG_RE = re.compile(r"\$'(?:\\.|[^'\\])*'|'[^']*'|\"(?:\\.|[^\"\\])*\"")


def strip_quoted_shell_args(command: str) -> str:
    """Replaces single, double, and ANSI-C quoted shell arguments with spaces."""
    return _QUOTED_SHELL_ARG_RE.sub(" ", command)


def is_commit_or_pr_command(command: str) -> bool:
    """Detects git commit, push, or gh PR creation commands."""
    if not command:
        return False
    unquoted = strip_quoted_shell_args(command.strip())
    if re.search(r"\b(?:git\s+commit|gh\s+pr\s+create|git\s+push)\b", unquoted):
        if re.search(r"(?:^|\s)(?:--help|--dry-run)\b", unquoted):
            return False
        return True
    return False


def is_test_file(file_path: str | Path) -> bool:
    """
    Identifies test files subject to static AST smell linting.
    Supports Python (test_*.py, *_test.py) and JS/TS (*.test.[tj]s[x], *.spec.[tj]s[x]).
    """
    if not file_path:
        return False  # agyis: no-mutant empty path check
    name = Path(file_path).name.lower()
    if (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py"):
        return True
    return name.endswith((
        ".test.ts", ".spec.ts", ".test.js", ".spec.js",
        ".test.tsx", ".spec.tsx", ".test.jsx", ".spec.jsx",
        ".test.mjs", ".spec.mjs", ".test.cjs", ".spec.cjs",
    ))


def is_mutation_test_command(command: str) -> bool:
    """Detects commands running diff-aware micro-mutation testing."""
    if not command or not command.strip():  # agyis: no-mutant empty command check
        return False  # agyis: no-mutant empty command check
    clean = command.strip()
    if re.search(r"(?:^|\s)--dry-run\b", clean):
        return False
    return bool(re.search(r"(?:^|[\s=])--mutation\b", clean) and re.search(r"\b(?:test|harness|agyis|psl|micro_probe)\b", clean))  # agyis: no-mutant regex matching


def is_code_file(path_str: str) -> bool:
    """
    Determines if a file path represents code that requires verification.
    Exempts documentation, asset/image files, lockfiles, and git configs.
    """
    if path_str == "<shell-mutation>":
        return True
    p = Path(path_str)
    name = p.name.lower()
    suffix = p.suffix.lower()

    if name in EXEMPT_FILENAMES or name.endswith(_AMBIENT_TS_DECLARATION_SUFFIXES):
        return False
    if suffix in EXEMPT_EXTENSIONS or name.endswith(".lock"):
        return False
    return suffix in CODE_EXTENSIONS


def is_cleanroom_contract_file(path_str: str) -> bool:
    """
    Determines if a file path represents a cleanroom contract file
    (in docs/specs/** or .agents/ledger/**) that requires verification,
    overriding default .md and .json exemptions.
    """
    if not path_str or not isinstance(path_str, str):
        return False
    norm = path_str.replace("\\", "/").strip().lower()
    if norm.startswith("./"):
        norm = norm[2:]

    if norm.startswith("docs/specs/") or "/docs/specs/" in norm:
        return True
    if norm.startswith(".agents/ledger/") or "/.agents/ledger/" in norm:
        return True

    return False


def resolve_artifact_dir(
    payload: dict | None = None,
    artifact_dir: Path | str | None = None,
    brain_dir: Path | str | None = None,
) -> Path | str | None:
    """Resolves explicit artifact/brain directory with precedence: artifact_dir -> payload -> brain_dir."""
    if artifact_dir:
        return artifact_dir
    if isinstance(payload, dict):
        for key in ("artifactDirectoryPath", "artifact_dir"):
            val = payload.get(key)
            if val:
                return val
    if brain_dir:
        return brain_dir
    if isinstance(payload, dict):
        for key in ("brain_dir", "brainDirectory", "brainPath"):
            val = payload.get(key)
            if val:
                return val
    return None


def is_artifact_or_scratch_path(
    file_path: str | Path,
    cwd: Path | str | None = None,
    artifact_dir: Path | str | None = None,
) -> bool:
    """
    Determines whether a file path is an ephemeral scratch file or Generative UI / session
    artifact (`brain/<cid>/*`, `.agents/artifacts/*`, or `artifact_dir`) that must not dirty
    code verification state. Never exempts cleanroom contracts (`docs/specs/**`, `.agents/ledger/**`).
    """
    if not file_path:
        return False
    raw_str = str(file_path).strip()
    if not raw_str or raw_str == "<shell-mutation>":
        return False
    if is_cleanroom_contract_file(raw_str):
        return False
    if is_ephemeral_scratch_path(raw_str, cwd=cwd):
        return True

    norm = raw_str.replace("\\", "/")
    if (
        ".gemini/antigravity/brain/" in norm
        or ".gemini/antigravity-cli/brain/" in norm
        or ".agents/artifacts/" in norm
    ):
        return True

    eff_ad = str(artifact_dir).strip() if artifact_dir else os.environ.get("ANTIGRAVITY_ARTIFACT_DIR", "").strip()
    if eff_ad:
        try:
            ad_resolved = Path(eff_ad).expanduser().resolve()
            p = Path(raw_str).expanduser()
            if p.is_absolute():
                target_path = p.resolve()
            elif cwd is not None:
                target_path = (Path(cwd).expanduser().resolve() / p).resolve()
            else:
                target_path = p.resolve()
            if target_path.is_relative_to(ad_resolved):
                return True
        except (ValueError, OSError):
            pass

    return False


def check_has_mutable_code(
    files: list[str],
    cwd: Path | str | None = None,
    artifact_dir: Path | str | None = None,
) -> bool:
    """
    Checks whether modified code files contain any mutable functions or logic.
    If only comments, arid lines, or top-level constants were modified, returns False
    satisfying the Empty Diff Invariant without requiring micro-mutation execution.
    """
    if not files:
        return False  # agyis: no-mutant empty files check
    for f in files:
        if f == "<shell-mutation>":  # agyis: no-mutant shell mutation marker
            return True
        if is_artifact_or_scratch_path(f, cwd=cwd, artifact_dir=artifact_dir) or str(f).lower().endswith(_AMBIENT_TS_DECLARATION_SUFFIXES):
            continue
        if is_code_file(f) and not is_test_file(f):  # agyis: no-mutant code filter check
            f_path = Path(f)
            if not f_path.is_absolute() and cwd:  # agyis: no-mutant path resolution
                f_path = Path(cwd) / f_path
            if f_path.is_file():
                try:
                    content = f_path.read_text(encoding="utf-8")
                    if str(f).endswith(".py"):
                        from harness.mutation.micro_probe import generate_function_mutants
                        if generate_function_mutants(content):
                            return True
                    else:
                        from harness.mutation.micro_probe import mutate_token_source
                        mutated, op = mutate_token_source(content)
                        if op:
                            return True
                except Exception as exc:
                    sys.stderr.write(f"[AGYIS FENCE] Warning: Failed mutable code check for '{f_path}': {exc}\n")
                    return True
            else:
                return True
    return False


def extract_exit_code(payload: dict) -> int | None:
    """
    Robustly extracts exit code from direct payload (exitCode, exit_code)
    and nested structures (toolResponse, result).
    Returns integer exit code, or None if no exit code could be determined.
    """
    if not isinstance(payload, dict):
        return None

    # 1. Direct fields
    for key in ("exitCode", "exit_code", "returncode"):
        val = payload.get(key)
        if val is not None:
            try:
                return int(val)
            except (ValueError, TypeError):
                pass

    # 1b. Error payload inspection
    err = payload.get("error")
    if err:
        if isinstance(err, dict):
            sub_code = extract_exit_code(err)
            return sub_code if sub_code is not None else 1
        elif isinstance(err, str):
            m = re.search(r"(?:failed with exit code|exited with code|exit status|exit code)\s*[:=]?\s*(\d+)", err, re.I)
            if m:
                try:
                    return int(m.group(1))
                except (ValueError, TypeError):
                    pass
            return 1

    # 2. Check nested structures: toolResponse, result, response, output, toolOutput, content, stdout
    for key in ("toolResponse", "result", "response", "output", "toolOutput", "content", "stdout"):
        val = payload.get(key)
        if isinstance(val, dict):
            # Direct check in dict
            for sub_key in ("exitCode", "exit_code", "returncode", "code"):
                sub_val = val.get(sub_key)
                if sub_val is not None:
                    try:
                        return int(sub_val)
                    except (ValueError, TypeError):
                        pass
            # Check nested sub-dict inside val
            for sub_dict_key in ("result", "toolResponse", "response", "data"):
                sub_dict = val.get(sub_dict_key)
                if isinstance(sub_dict, dict):
                    for sub_key in ("exitCode", "exit_code", "returncode", "code"):
                        sub_val = sub_dict.get(sub_key)
                        if sub_val is not None:
                            try:
                                return int(sub_val)
                            except (ValueError, TypeError):
                                pass
            # Check string fields inside dict (e.g., output, content, stdout)
            for text_key in ("output", "content", "stdout"):
                text_val = val.get(text_key)
                if isinstance(text_val, str):
                    m = re.search(r"(?:failed with exit code|exited with code|exit status|exit code)\s*[:=]?\s*(\d+)", text_val, re.I)
                    if m:
                        try:
                            return int(m.group(1))
                        except (ValueError, TypeError):
                            pass
        elif isinstance(val, str):
            # String JSON parsing attempt
            try:
                parsed = json.loads(val)
                if isinstance(parsed, dict):
                    sub_code = extract_exit_code(parsed)
                    if sub_code is not None:
                        return sub_code
            except (json.JSONDecodeError, ValueError, TypeError):
                pass
            # Regex match on string content
            m = re.search(r"(?:failed with exit code|exited with code|exit status|exit code)\s*[:=]?\s*(\d+)", val, re.I)
            if m:
                try:
                    return int(m.group(1))
                except (ValueError, TypeError):
                    pass

    return None


def is_test_command(command: str, cwd: Path | str | None = None) -> bool:
    """
    Checks whether a command line executes a recognized test runner.
    If cwd is specified and is identified as the harness repository,
    strictly enforces harness test commands.
    Otherwise:
      1. Dynamically queries detect_project_test_runner(cwd) for project-native match.
      2. Evaluates against expanded UNIVERSAL_TEST_RUNNER_PATTERNS polyglot regex union.
    """
    if not command or not command.strip():
        return False
    cmd_clean = command.strip()

    if re.search(r"(?:^|\s)(?:--help|-h|--version|--dry-run)\b", cmd_clean):
        return False
    if re.search(r"(?:^|\s)-V\b", cmd_clean) and not re.search(r"\bctest\b", cmd_clean):
        return False

    if cwd is not None and is_harness_workspace(cwd):
        return any(pat.search(cmd_clean) is not None for pat in HARNESS_TEST_RUNNER_PATTERNS)

    if cwd is not None:
        detected = detect_project_test_runner(cwd)
        if detected:
            escaped = re.escape(detected).replace(r"\*", r"[^\s]+")
            det_pat = re.compile(COMMAND_PREFIX + escaped + r"\b")
            if det_pat.search(cmd_clean) is not None:
                return True

    return any(pat.search(cmd_clean) is not None for pat in UNIVERSAL_TEST_RUNNER_PATTERNS)


CLEANROOM_LEDGER_CANDIDATES: tuple[str, ...] = (
    "obligation_ledger.json",
    "obligations.json",
    "manifest.json",
)


def resolve_cleanroom_ledger_path(cwd: Path | str | None = None) -> Path | None:
    """Return the highest-priority cleanroom ledger/manifest file under `.agents/ledger/`."""
    effective_cwd = Path(cwd).resolve() if cwd else Path.cwd().resolve()
    ledger_dir = effective_cwd / ".agents" / "ledger"
    for filename in CLEANROOM_LEDGER_CANDIDATES:
        candidate = ledger_dir / filename
        if candidate.is_file():
            return candidate
    return None


def _validate_typed_ledger_file(ledger_path: Path) -> bool:
    """Validate REA 6.8.0+ typed obligation ledger and verify all dispositions are resolved."""
    try:
        from harness.cleanroom.obligation import validate_obligation_ledger

        valid, _errors = validate_obligation_ledger(ledger_path)
        if not valid:
            return False
        data = json.loads(ledger_path.read_text(encoding="utf-8"))
        reviewed = data.get("reviewed_obligations", [])
        for ob in reviewed:
            if ob.get("disposition") not in ("active", "out-of-scope"):
                return False
        return True
    except Exception as exc:
        sys.stderr.write(f"[AGYIS FENCE] Warning: Failed validating obligation ledger '{ledger_path}': {exc}\n")
        return False


def _validate_legacy_manifest_dict(data: dict) -> bool:
    """Validate legacy cleanroom manifest dictionary schema."""
    if data.get("status") != "verified":
        return False
    evidence_hash = data.get("evidence_hash")
    if not isinstance(evidence_hash, str) or not re.match(r"^[a-f0-9]{64}$", evidence_hash):
        return False
    obligations = data.get("obligations")
    if not isinstance(obligations, list) or len(obligations) == 0:
        return False
    for ob in obligations:
        if not isinstance(ob, dict) or ob.get("status") != "satisfied":
            return False
    return True


def is_manifest_verified(cwd: Path | str | None = None) -> bool:
    """
    Validates cleanroom obligation ledger or manifest against formal schema
    in priority order:
    1. `.agents/ledger/obligation_ledger.json` (strict REA 6.8.0+ typed schema).
    2. `.agents/ledger/obligations.json` (REA typed schema or legacy verified schema).
    3. `.agents/ledger/manifest.json` (REA typed schema or legacy verified schema).
    """
    effective_cwd = Path(cwd).resolve() if cwd else Path.cwd().resolve()
    ledger_dir = effective_cwd / ".agents" / "ledger"
    ledger_path = ledger_dir / "obligation_ledger.json"

    # 1. Prefer typed obligation_ledger.json adhering to REA 6.8.0+
    if ledger_path.is_file():
        return _validate_typed_ledger_file(ledger_path)

    # 2. Fallback to obligations.json -> manifest.json (supports typed REA or legacy manifest)
    for filename in ("obligations.json", "manifest.json"):
        cand_path = ledger_dir / filename
        if not cand_path.is_file():
            continue
        try:
            data = json.loads(cand_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return False
        if not isinstance(data, dict):
            return False
        if "evidence_bundle" in data and "reviewed_obligations" in data:
            return _validate_typed_ledger_file(cand_path)
        return _validate_legacy_manifest_dict(data)

    return False
