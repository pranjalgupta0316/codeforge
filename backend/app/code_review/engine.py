"""Deterministic code-review analyzers.

Every finding produced here is backed by concrete evidence (the matched code and its
location). Findings are only reported on lines the change added or on symbols it
touched, so pre-existing issues are not attributed to the pull request.
"""

import hashlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from tree_sitter import Node

from app.code_review.diff import added_lines
from app.repository_analysis.languages import is_test_path
from app.repository_analysis.parsers import _parser, grammar_for, parse_source

logger = logging.getLogger("codeforge.review")
COMPLEXITY_MEDIUM = 15
COMPLEXITY_HIGH = 25
LONG_FUNCTION_LINES = 100
DUPLICATE_WINDOW = 6
SEMGREP_RULES = Path(__file__).with_name("semgrep_rules.yml")


@dataclass
class ChangedFile:
    path: str
    status: str  # added | modified | removed | renamed
    patch: str | None
    head_content: str | None = None
    base_content: str | None = None
    previous_path: str | None = None


@dataclass
class Finding:
    rule_id: str
    title: str
    category: str
    severity: str
    file_path: str
    line_start: int
    line_end: int
    explanation: str
    impact: str
    suggestion: str
    evidence: str
    reproduction: str | None = None
    source: str = "static"
    confidence: float | None = None
    fingerprint: str = field(default="")

    def __post_init__(self) -> None:
        if not self.fingerprint:
            normalized = re.sub(r"\s+", " ", self.evidence.strip())[:400]
            self.fingerprint = hashlib.sha256(f"{self.rule_id}|{self.file_path}|{normalized}".encode()).hexdigest()


@dataclass(frozen=True)
class LineRule:
    rule_id: str
    pattern: re.Pattern[str]
    languages: frozenset[str]  # grammar names, or {"*"}
    title: str
    category: str
    severity: str
    explanation: str
    impact: str
    suggestion: str
    reproduction: str | None = None
    skip_tests: bool = False
    exclude: re.Pattern[str] | None = None


PY = frozenset({"python"})
JS = frozenset({"javascript", "typescript", "tsx"})
GO = frozenset({"go"})
JAVA = frozenset({"java"})
ANY = frozenset({"*"})

LINE_RULES: list[LineRule] = [
    LineRule(
        "PY-EVAL",
        re.compile(r"(?<![\w.])(eval|exec)\s*\((?!\s*['\"][^'\"]*['\"]\s*\))"),
        PY,
        "Dynamic code execution with eval/exec",
        "security",
        "high",
        "eval()/exec() runs arbitrary Python built from a runtime value.",
        "If any part of the argument is influenced by user input, an attacker can execute code on the server.",
        "Use ast.literal_eval for literals, or an explicit mapping/dispatch table instead of executing strings.",
        "Pass a value such as `__import__('os').system('id')` through the input that reaches this call.",
    ),
    LineRule(
        "PY-SHELL",
        re.compile(r"subprocess\.\w+\(.*shell\s*=\s*True|os\.system\(|os\.popen\("),
        PY,
        "Shell command execution",
        "security",
        "high",
        "The command is interpreted by a shell, so metacharacters in arguments are executed.",
        "Command injection if any argument contains user-controlled text.",
        "Call subprocess.run([...]) with an argument list and shell=False.",
        "Supply an argument containing `; rm -rf /tmp/x` and observe the second command run.",
    ),
    LineRule(
        "PY-SQL-FORMAT",
        re.compile(r"""(execute|executemany|text|raw)\s*\(\s*(f["']|["'][^"']*["']\s*(%|\.format\(|\+))""", re.I),
        PY,
        "SQL built with string formatting",
        "security",
        "high",
        "The SQL statement is assembled with f-strings/format/concatenation rather than bound parameters.",
        "SQL injection: crafted input can read or modify arbitrary data.",
        'Use parameter binding, e.g. execute("... WHERE id = %s", (value,)) or SQLAlchemy bound parameters.',
        "Pass `1 OR 1=1` (or a quote character) as the interpolated value.",
    ),
    LineRule(
        "PY-PICKLE",
        re.compile(r"\b(pickle|cPickle|dill|shelve)\.(loads?|open)\("),
        PY,
        "Deserialization of untrusted data with pickle",
        "security",
        "high",
        "Unpickling executes code embedded in the payload.",
        "Remote code execution if the data can come from outside the trust boundary.",
        "Use JSON (or another data-only format) for untrusted input.",
    ),
    LineRule(
        "PY-YAML-LOAD",
        re.compile(r"yaml\.load\((?!.*Loader\s*=\s*(yaml\.)?SafeLoader)"),
        PY,
        "yaml.load without SafeLoader",
        "security",
        "medium",
        "yaml.load with the default/full loader can construct arbitrary Python objects.",
        "Untrusted YAML may execute code.",
        "Use yaml.safe_load().",
    ),
    LineRule(
        "PY-TLS-VERIFY",
        re.compile(r"verify\s*=\s*False"),
        PY,
        "TLS certificate verification disabled",
        "security",
        "medium",
        "HTTPS requests are made without validating the server certificate.",
        "Traffic can be intercepted or modified by a man-in-the-middle.",
        "Remove verify=False; if a private CA is needed pass its bundle path to verify=.",
    ),
    LineRule(
        "PY-BARE-EXCEPT",
        re.compile(r"^\s*except\s*:"),
        PY,
        "Bare except clause",
        "reliability",
        "medium",
        "`except:` also catches KeyboardInterrupt and SystemExit and hides the real error type.",
        "Failures are silently masked, making bugs hard to diagnose and processes hard to stop.",
        "Catch the specific exceptions you expect (at minimum `except Exception:`) and log or re-raise.",
    ),
    LineRule(
        "PY-MUTABLE-DEFAULT",
        re.compile(r"def\s+\w+\(.*=\s*(\[\]|\{\}|set\(\)|list\(\)|dict\(\))"),
        PY,
        "Mutable default argument",
        "correctness",
        "medium",
        "Default values are evaluated once, so the same list/dict is shared across calls.",
        "State leaks between calls, producing order-dependent bugs.",
        "Default to None and create the object inside the function.",
        "Call the function twice without the argument and observe the second call sees the first call's data.",
    ),
    LineRule(
        "PY-ASSERT-VALIDATION",
        re.compile(r"^\s*assert\s+"),
        PY,
        "assert used for runtime checking",
        "reliability",
        "low",
        "assert statements are removed when Python runs with -O.",
        "Validation silently disappears in optimized deployments.",
        "Raise an explicit exception (ValueError, PermissionError, ...) instead.",
        skip_tests=True,
    ),
    LineRule(
        "PY-REQUESTS-TIMEOUT",
        re.compile(r"requests\.(get|post|put|patch|delete|head|request)\((?!.*timeout\s*=)"),
        PY,
        "HTTP request without a timeout",
        "reliability",
        "low",
        "requests waits forever by default when the server stops responding.",
        "Workers can hang indefinitely and exhaust capacity.",
        "Pass timeout=(connect, read) seconds.",
    ),
    LineRule(
        "PY-WEAK-HASH",
        re.compile(r"hashlib\.(md5|sha1)\("),
        PY,
        "Weak hash algorithm",
        "security",
        "low",
        "MD5/SHA-1 are broken for collision resistance.",
        "Unsafe if used for passwords, signatures or integrity against attackers (fine for non-security checksums).",
        "Use hashlib.sha256 (or argon2/bcrypt for passwords).",
    ),
    LineRule(
        "PY-DEBUG",
        re.compile(r"\.run\(.*debug\s*=\s*True|^\s*DEBUG\s*=\s*True"),
        PY,
        "Debug mode enabled",
        "security",
        "medium",
        "Debug mode exposes interactive debuggers / stack traces.",
        "Information disclosure and possible remote code execution via the debugger.",
        "Drive debug mode from configuration and keep it off in production.",
        skip_tests=True,
    ),
    LineRule(
        "JS-EVAL",
        re.compile(r"(?<![\w.])eval\s*\(|new\s+Function\s*\("),
        JS,
        "Dynamic code execution with eval/new Function",
        "security",
        "high",
        "Strings are compiled and executed as JavaScript at runtime.",
        "Code injection if any part of the string is attacker-influenced.",
        "Use JSON.parse for data, or explicit dispatch instead of building code.",
    ),
    LineRule(
        "JS-XSS-SINK",
        re.compile(r"\.innerHTML\s*=|\.outerHTML\s*=|dangerouslySetInnerHTML|document\.write\("),
        JS,
        "Raw HTML injection sink",
        "security",
        "medium",
        "HTML is inserted without escaping.",
        "Cross-site scripting if the HTML contains user-controlled content.",
        "Render text with textContent / JSX expressions, or sanitize with a vetted library (e.g. DOMPurify).",
        "Insert `<img src=x onerror=alert(1)>` into the value that reaches this sink.",
    ),
    LineRule(
        "JS-CHILD-PROCESS",
        re.compile(r"\b(exec|execSync)\s*\(\s*[`'\"].*(\$\{|\"\s*\+|'\s*\+)"),
        JS,
        "Shell command built from interpolated input",
        "security",
        "high",
        "child_process.exec runs the string through a shell.",
        "Command injection when interpolated values are user-controlled.",
        "Use execFile/spawn with an argument array.",
    ),
    LineRule(
        "JS-SQL-TEMPLATE",
        re.compile(r"(query|execute|raw)\s*\(\s*`[^`]*(SELECT|INSERT|UPDATE|DELETE)[^`]*\$\{", re.I),
        JS,
        "SQL built with template literals",
        "security",
        "high",
        "Values are interpolated directly into SQL text.",
        "SQL injection.",
        "Use parameterized queries / the driver's placeholders.",
    ),
    LineRule(
        "JS-EMPTY-CATCH",
        re.compile(r"catch\s*(\(\s*\w*\s*\))?\s*\{\s*\}"),
        JS,
        "Empty catch block",
        "reliability",
        "medium",
        "The error is caught and discarded.",
        "Failures are silently swallowed, so callers proceed with invalid state.",
        "Handle the error, log it with context, or let it propagate.",
    ),
    LineRule(
        "JS-TOKEN-STORAGE",
        re.compile(r"localStorage\.setItem\(\s*['\"`][^'\"`]*(token|jwt|session|auth)", re.I),
        JS,
        "Auth token stored in localStorage",
        "security",
        "low",
        "localStorage is readable by any script on the page.",
        "An XSS bug becomes full account takeover.",
        "Prefer HttpOnly, Secure cookies for session tokens.",
    ),
    LineRule(
        "TLS-REJECT-UNAUTHORIZED",
        re.compile(r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0"),
        JS,
        "TLS certificate verification disabled",
        "security",
        "medium",
        "TLS connections accept any certificate.",
        "Man-in-the-middle attacks become possible.",
        "Remove the override; configure the trusted CA instead.",
    ),
    # ---------- Go ----------
    LineRule(
        "GO-SQL-FORMAT",
        re.compile(r"\.(Query|QueryRow|Exec)(Context)?\(\s*(\w+,\s*)?(fmt\.Sprintf\(|\"[^\"]*\"\s*\+)"),
        GO,
        "SQL query built with Sprintf or concatenation",
        "security",
        "high",
        "Values are formatted directly into SQL text passed to database/sql.",
        "SQL injection.",
        "Use placeholders (`$1` / `?`) and pass values as arguments to Query/Exec.",
    ),
    LineRule(
        "GO-IGNORED-ERROR",
        re.compile(r"(^\s*_\s*=|,\s*_\s*:?=)\s*[\w.]+\("),
        GO,
        "Error return value discarded",
        "reliability",
        "low",
        "A function result that is usually an error is assigned to `_`.",
        "Failures go unnoticed and the code continues with zero values.",
        "Check the error, or add a comment explaining why it is safe to ignore.",
        skip_tests=True,
    ),
    LineRule(
        "GO-TLS-INSECURE",
        re.compile(r"InsecureSkipVerify\s*:\s*true"),
        GO,
        "TLS certificate verification disabled",
        "security",
        "medium",
        "`InsecureSkipVerify: true` accepts any certificate.",
        "Man-in-the-middle attacks become possible.",
        "Remove it; configure `RootCAs` with the trusted CA instead.",
        skip_tests=True,
    ),
    LineRule(
        "GO-SHELL-EXEC",
        re.compile(r"exec\.Command(Context)?\(\s*(\w+,\s*)?\"(sh|bash|cmd(\.exe)?|powershell)\""),
        GO,
        "Command run through a shell",
        "security",
        "high",
        "The command string is interpreted by a shell.",
        "If any part of it comes from input, this is command injection.",
        "Call the program directly with `exec.Command(name, args...)` and pass arguments separately.",
    ),
    LineRule(
        "GO-WEAK-HASH",
        re.compile(r"\b(md5|sha1)\.(New|Sum)\("),
        GO,
        "Weak hash function",
        "security",
        "low",
        "MD5 and SHA-1 are broken for collision resistance.",
        "Unsafe for passwords, signatures or integrity checks.",
        "Use SHA-256 (crypto/sha256), or bcrypt/argon2 for passwords.",
        skip_tests=True,
    ),
    # ---------- Java ----------
    LineRule(
        "JAVA-SQL-CONCAT",
        re.compile(
            r"\.(executeQuery|executeUpdate|execute|prepareStatement|createQuery|createNativeQuery)\(\s*(\"[^\"]*\"\s*\+|String\.format\()"
        ),
        JAVA,
        "SQL query built by string concatenation",
        "security",
        "high",
        "Values are concatenated into SQL/JPQL text.",
        "SQL injection.",
        "Use a PreparedStatement with `?` parameters, or named parameters in JPA queries.",
    ),
    LineRule(
        "JAVA-EMPTY-CATCH",
        re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}"),
        JAVA,
        "Empty catch block",
        "reliability",
        "medium",
        "The exception is caught and discarded.",
        "Failures are silently swallowed, so callers proceed with invalid state.",
        "Handle the exception, log it with context, or rethrow it.",
    ),
    LineRule(
        "JAVA-PRINT-STACK-TRACE",
        re.compile(r"\.printStackTrace\(\s*\)|System\.(out|err)\.print"),
        JAVA,
        "Console output instead of logging",
        "maintainability",
        "low",
        "`printStackTrace()` / `System.out` write to the console, bypassing the logging framework.",
        "Errors lose context, levels and routing, and may never reach monitoring.",
        'Use the project\'s logger (e.g. SLF4J `log.error("...", e)`).',
        skip_tests=True,
    ),
    LineRule(
        "JAVA-RUNTIME-EXEC",
        re.compile(r"Runtime\.getRuntime\(\)\.exec\("),
        JAVA,
        "Runtime.exec() call",
        "security",
        "medium",
        "A single command string is split on spaces and executed.",
        "Arguments built from input can inject extra commands or options.",
        "Use ProcessBuilder with an argument list and validate inputs.",
    ),
    LineRule(
        "JAVA-DESERIALIZATION",
        re.compile(r"new\s+ObjectInputStream\("),
        JAVA,
        "Java native deserialization",
        "security",
        "high",
        "ObjectInputStream can instantiate arbitrary classes from the stream.",
        "Deserializing untrusted data can lead to remote code execution.",
        "Use a data format such as JSON, or an ObjectInputFilter allow-list.",
    ),
    LineRule(
        "JAVA-WEAK-HASH",
        re.compile(r"MessageDigest\.getInstance\(\s*\"(MD5|SHA-?1)\""),
        JAVA,
        "Weak hash function",
        "security",
        "low",
        "MD5 and SHA-1 are broken for collision resistance.",
        "Unsafe for passwords, signatures or integrity checks.",
        "Use SHA-256, or bcrypt/argon2 for passwords.",
        skip_tests=True,
    ),
    LineRule(
        "SECRET-AWS-KEY",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        ANY,
        "Hardcoded AWS access key",
        "security",
        "critical",
        "An AWS access key ID is committed to source control.",
        "Anyone with repository access (or its history) can use the credential.",
        "Revoke the key immediately, remove it from history, and load credentials from the environment or a secret manager.",
    ),
    LineRule(
        "SECRET-PRIVATE-KEY",
        re.compile(r"-----BEGIN (RSA |EC |OPENSSH |DSA |PGP )?PRIVATE KEY-----"),
        ANY,
        "Private key committed",
        "security",
        "critical",
        "A private key is part of the change.",
        "The key must be considered compromised.",
        "Revoke/rotate the key and store it in a secret manager.",
    ),
    LineRule(
        "SECRET-ASSIGNMENT",
        re.compile(
            r"""(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret)\b\s*[:=]\s*["'][^"'\s]{8,}["']"""
        ),
        ANY,
        "Possible hardcoded secret",
        "security",
        "high",
        "A credential-like value is assigned a string literal.",
        "Secrets in code leak through the repository, logs and builds.",
        "Read the value from environment variables or a secret manager.",
        skip_tests=True,
        exclude=re.compile(
            r"(?i)(example|placeholder|changeme|change-me|dummy|xxxx|<|\$\{|os\.environ|getenv|process\.env|your[_-]|test|fake|sample)"
        ),
    ),
]


def _line_findings(cf: ChangedFile, grammar: str | None) -> list[Finding]:
    findings = []
    is_test = is_test_path(cf.path)
    lines = added_lines(cf.patch)
    for idx, (line_no, text) in enumerate(lines):
        stripped = text.strip()
        if not stripped or stripped.startswith(("#", "//", "*", "/*")):
            continue
        for rule in LINE_RULES:
            if "*" not in rule.languages and grammar not in rule.languages:
                continue
            if rule.skip_tests and is_test:
                continue
            if not rule.pattern.search(text):
                continue
            if rule.exclude and rule.exclude.search(text):
                continue
            findings.append(
                Finding(
                    rule_id=rule.rule_id,
                    title=rule.title,
                    category=rule.category,
                    severity=rule.severity,
                    file_path=cf.path,
                    line_start=line_no,
                    line_end=line_no,
                    explanation=rule.explanation,
                    impact=rule.impact,
                    suggestion=rule.suggestion,
                    reproduction=rule.reproduction,
                    evidence=f"{cf.path}:{line_no}: {stripped[:300]}",
                )
            )
        # `except ...:` immediately followed by `pass` swallows errors silently
        if grammar == "python" and re.match(r"^\s*except\b.*:\s*$", text) and idx + 1 < len(lines):
            next_no, next_text = lines[idx + 1]
            if next_no == line_no + 1 and next_text.strip() == "pass":
                findings.append(
                    Finding(
                        rule_id="PY-SWALLOWED-EXCEPTION",
                        title="Exception silently swallowed",
                        category="reliability",
                        severity="medium",
                        file_path=cf.path,
                        line_start=line_no,
                        line_end=next_no,
                        explanation="The except block only contains `pass`.",
                        impact="Errors disappear without a trace; the program continues in an unknown state.",
                        suggestion="Log the exception with context or handle it explicitly; narrow the exception type.",
                        evidence=f"{cf.path}:{line_no}-{next_no}: {stripped} / pass",
                    )
                )
    return findings


def _changed_line_set(cf: ChangedFile) -> set[int]:
    return {n for n, _ in added_lines(cf.patch)}


def _walk(node: Node):  # type: ignore[no-untyped-def]
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(current.children)


_LOOP_TYPES = {"for_statement", "while_statement", "for_in_statement", "do_statement"}
_PY_QUERY_CALLS = re.compile(
    r"\.(execute|query|scalars?|filter|filter_by|get|all|first|one|fetch\w*|find(_one)?|objects\.\w+)\(|requests\.(get|post)\(|httpx\.(get|post)\("
)


def _structural_findings(cf: ChangedFile, grammar: str) -> list[Finding]:
    """Complexity, function length and query-in-loop checks on symbols the change touched."""
    if not cf.head_content:
        return []
    changed = _changed_line_set(cf)
    if not changed:
        return []
    findings: list[Finding] = []
    content = cf.head_content.encode()
    parsed = parse_source(cf.path, content)
    if parsed is None:
        return []
    for sym in parsed.symbols:
        if sym.kind == "class" or not any(sym.line_start <= n <= sym.line_end for n in changed):
            continue
        if sym.complexity > COMPLEXITY_MEDIUM:
            findings.append(
                Finding(
                    rule_id="COMPLEXITY",
                    title=f"High cyclomatic complexity in `{sym.name}` ({sym.complexity})",
                    category="maintainability",
                    severity="high" if sym.complexity > COMPLEXITY_HIGH else "medium",
                    file_path=cf.path,
                    line_start=sym.line_start,
                    line_end=sym.line_end,
                    explanation=f"`{sym.name}` has {sym.complexity} independent paths (threshold {COMPLEXITY_MEDIUM}) and this change modifies it.",
                    impact="Each path needs a test; complex functions are where regressions hide.",
                    suggestion="Extract branches into well-named helpers or use lookup tables/early returns.",
                    evidence=f"{cf.path}:{sym.line_start}-{sym.line_end} {sym.signature or sym.name} complexity={sym.complexity}",
                )
            )
        length = sym.line_end - sym.line_start + 1
        if length > LONG_FUNCTION_LINES:
            findings.append(
                Finding(
                    rule_id="LONG-FUNCTION",
                    title=f"Very long function `{sym.name}` ({length} lines)",
                    category="maintainability",
                    severity="low",
                    file_path=cf.path,
                    line_start=sym.line_start,
                    line_end=sym.line_end,
                    explanation=f"The modified function spans {length} lines (threshold {LONG_FUNCTION_LINES}).",
                    impact="Long functions are hard to review and usually combine several responsibilities.",
                    suggestion="Split into smaller functions with single responsibilities.",
                    evidence=f"{cf.path}:{sym.line_start}-{sym.line_end} {sym.name}",
                )
            )
    # Query / network call inside a loop, on added lines
    tree = _parser(grammar).parse(content)
    lines = cf.head_content.splitlines()
    reported: set[int] = set()
    for node in _walk(tree.root_node):
        if node.type not in _LOOP_TYPES:
            continue
        body_start, body_end = node.start_point[0] + 1, node.end_point[0] + 1
        for line_no in range(body_start + 1, body_end + 1):
            if line_no not in changed or line_no in reported or line_no > len(lines):
                continue
            text = lines[line_no - 1]
            if grammar == "python" and _PY_QUERY_CALLS.search(text) and not text.strip().startswith("#"):
                title, detail = "Database/HTTP call inside a loop", "A query or network request runs once per loop iteration (N+1 pattern)."
            elif grammar != "python" and re.search(r"\bawait\s+\w", text) and not text.strip().startswith("//"):
                title, detail = "Sequential await inside a loop", "Each iteration waits for the previous asynchronous call to finish."
            else:
                continue
            reported.add(line_no)
            findings.append(
                Finding(
                    rule_id="PERF-CALL-IN-LOOP",
                    title=title,
                    category="performance",
                    severity="medium" if grammar == "python" else "low",
                    file_path=cf.path,
                    line_start=line_no,
                    line_end=line_no,
                    explanation=detail,
                    impact="Latency and load grow linearly with the number of items.",
                    suggestion="Batch the work (bulk query / IN clause / Promise.all with a concurrency limit) outside the loop.",
                    evidence=f"{cf.path}:{line_no} (loop at line {body_start}): {text.strip()[:200]}",
                )
            )
    return findings


def _public_api(content: str | None, path: str) -> dict[str, str]:
    if not content:
        return {}
    parsed = parse_source(path, content.encode())
    if parsed is None:
        return {}
    api = {}
    for sym in parsed.symbols:
        if sym.name.startswith("_") or sym.name == "<anonymous>" or not sym.exported:
            continue
        if sym.parent and sym.parent.startswith("_"):
            continue
        key = f"{sym.parent}.{sym.name}" if sym.parent else sym.name
        api[key] = sym.signature or sym.name
    return api


def _signature_params(signature: str) -> str:
    match = re.search(r"\((.*)\)", signature, re.S)
    return re.sub(r"\s+", "", match.group(1)) if match else ""


def _compatibility_findings(cf: ChangedFile, grammar: str) -> list[Finding]:
    if is_test_path(cf.path):
        return []
    base_path = cf.previous_path or cf.path
    before = _public_api(cf.base_content, base_path)
    if not before:
        return []
    if cf.status == "removed":
        return [
            Finding(
                rule_id="BREAKING-FILE-REMOVED",
                title=f"Module with {len(before)} public symbol(s) removed",
                category="compatibility",
                severity="medium",
                file_path=cf.path,
                line_start=1,
                line_end=1,
                explanation="The file is deleted while it defined public functions/classes.",
                impact="Any importer outside this change will fail at import time.",
                suggestion="Confirm no callers remain (search the codebase and dependents) or keep a deprecation shim.",
                evidence="Removed public symbols: " + ", ".join(sorted(before)[:20]),
            )
        ]
    after = _public_api(cf.head_content, cf.path)
    if cf.head_content is None:
        return []
    findings = []
    for name in sorted(set(before) - set(after)):
        findings.append(
            Finding(
                rule_id="BREAKING-SYMBOL-REMOVED",
                title=f"Public symbol `{name}` removed or renamed",
                category="compatibility",
                severity="medium",
                file_path=cf.path,
                line_start=1,
                line_end=1,
                explanation=f"`{name}` existed in the base version but not in the new version.",
                impact="Callers that import or call it will break.",
                suggestion="Keep a deprecated alias or update all callers in the same change.",
                evidence=f"base: {before[name][:200]}",
            )
        )
    for name in sorted(set(before) & set(after)):
        if "(" in before[name] and _signature_params(before[name]) != _signature_params(after[name]):
            findings.append(
                Finding(
                    rule_id="BREAKING-SIGNATURE",
                    title=f"Signature of `{name}` changed",
                    category="compatibility",
                    severity="low",
                    file_path=cf.path,
                    line_start=1,
                    line_end=1,
                    explanation="The parameter list differs between base and head.",
                    impact="Positional/keyword callers may break if parameters were removed, reordered or made required.",
                    suggestion="Add new parameters with defaults at the end; keep old names as keyword aliases if needed.",
                    evidence=f"base: {before[name][:200]}\nhead: {after[name][:200]}",
                )
            )
    return findings


def _duplication_findings(files: list[ChangedFile]) -> list[Finding]:
    """Detect identical blocks of >= DUPLICATE_WINDOW meaningful added lines appearing more than once."""
    windows: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    for cf in files:
        lines = [(n, re.sub(r"\s+", " ", t.strip())) for n, t in added_lines(cf.patch)]
        lines = [(n, t) for n, t in lines if len(t) > 3 and t not in ("{", "}", "};", ")", "]", "pass", "else:", "return")]
        for i in range(len(lines) - DUPLICATE_WINDOW + 1):
            chunk = lines[i : i + DUPLICATE_WINDOW]
            key = hashlib.sha1("\n".join(t for _, t in chunk).encode()).hexdigest()  # noqa: S324 - not security
            windows[key].append((cf.path, chunk[0][0], chunk[-1][0]))
    findings = []
    seen_locations: set[tuple[str, int]] = set()
    for occurrences in windows.values():
        distinct = []
        for occ in occurrences:
            if all(not (occ[0] == o[0] and abs(occ[1] - o[1]) < DUPLICATE_WINDOW) for o in distinct):
                distinct.append(occ)
        if len(distinct) < 2:
            continue
        first = distinct[1]
        if (first[0], first[1] // DUPLICATE_WINDOW) in seen_locations:
            continue
        seen_locations.add((first[0], first[1] // DUPLICATE_WINDOW))
        findings.append(
            Finding(
                rule_id="DUPLICATION",
                title="Duplicated code block added",
                category="maintainability",
                severity="low",
                file_path=first[0],
                line_start=first[1],
                line_end=first[2],
                explanation=f"At least {DUPLICATE_WINDOW} identical lines were added in {len(distinct)} places.",
                impact="Fixes must be applied to every copy; copies drift apart over time.",
                suggestion="Extract the shared logic into a function or module.",
                evidence="Also at: " + ", ".join(f"{p}:{s}-{e}" for p, s, e in distinct if (p, s, e) != first),
            )
        )
    return findings


def _semgrep_findings(files: list[ChangedFile]) -> tuple[list[Finding], bool]:
    """Run Semgrep on changed files when the binary is installed. Returns (findings, ran)."""
    binary = shutil.which("semgrep")
    if binary is None:
        return [], False
    with tempfile.TemporaryDirectory(prefix="codeforge-semgrep-") as tmp:
        root = Path(tmp)
        changed: dict[str, set[int]] = {}
        for cf in files:
            if cf.head_content is None:
                continue
            target = root / cf.path
            if not target.resolve().is_relative_to(root.resolve()):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(cf.head_content, encoding="utf-8")
            changed[cf.path] = _changed_line_set(cf)
        if not changed:
            return [], True
        try:
            proc = subprocess.run(  # noqa: S603 - fixed binary + args, no shell
                [
                    binary,
                    "scan",
                    "--config",
                    str(SEMGREP_RULES),
                    "--json",
                    "--metrics=off",
                    "--disable-version-check",
                    "--quiet",
                    str(root),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            results = json.loads(proc.stdout or "{}").get("results", [])
        except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
            logger.warning("semgrep failed", exc_info=True)
            return [], False
    findings = []
    for res in results:
        rel = PurePosixPath(Path(res["path"]).relative_to(root).as_posix()).as_posix()
        start, end = res["start"]["line"], res["end"]["line"]
        if not any(start <= n <= end for n in changed.get(rel, set())):
            continue
        extra = res.get("extra", {})
        meta = extra.get("metadata", {})
        findings.append(
            Finding(
                rule_id=f"SEMGREP-{res['check_id'].split('.')[-1]}",
                title=extra.get("message", "Semgrep finding")[:300],
                category=meta.get("category", "security"),
                severity={"ERROR": "high", "WARNING": "medium"}.get(extra.get("severity", ""), "low"),
                file_path=rel,
                line_start=start,
                line_end=end,
                explanation=extra.get("message", ""),
                impact=meta.get("impact", "See rule documentation."),
                suggestion=meta.get("fix", "See rule documentation."),
                evidence=f"{rel}:{start}: {extra.get('lines', '').strip()[:300]}",
                source="semgrep",
            )
        )
    return findings, True


SEVERITY_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}


def review_changes(files: list[ChangedFile], use_semgrep: bool = True) -> tuple[list[Finding], list[str]]:
    """Run all analyzers. Returns (deduplicated findings, list of analyzers that ran)."""
    findings: list[Finding] = []
    analyzers = ["line-rules", "structure", "compatibility", "duplication"]
    for cf in files:
        grammar = grammar_for(cf.path)
        if cf.status != "removed":
            findings.extend(_line_findings(cf, grammar))
            if grammar:
                findings.extend(_structural_findings(cf, grammar))
        if grammar and cf.status in ("modified", "removed", "renamed"):
            findings.extend(_compatibility_findings(cf, grammar))
    findings.extend(_duplication_findings(files))

    source_changed = [cf for cf in files if grammar_for(cf.path) and not is_test_path(cf.path) and cf.status != "removed"]
    tests_changed = [cf for cf in files if is_test_path(cf.path)]
    if source_changed and not tests_changed:
        findings.append(
            Finding(
                rule_id="NO-TEST-CHANGES",
                title="Source code changed without test changes",
                category="reliability",
                severity="info",
                file_path=source_changed[0].path,
                line_start=1,
                line_end=1,
                explanation=f"{len(source_changed)} source file(s) changed but no test files were added or modified.",
                impact="The new behavior may not be covered by automated tests.",
                suggestion="Add or update tests that exercise the changed behavior, or record why existing tests suffice.",
                evidence="Changed source files: " + ", ".join(cf.path for cf in source_changed[:10]),
            )
        )

    if use_semgrep:
        semgrep, ran = _semgrep_findings(files)
        if ran:
            analyzers.append("semgrep")
        findings.extend(semgrep)

    # A swallowed bare except is one problem, not two: keep the more specific finding.
    swallowed = {(f.file_path, f.line_start) for f in findings if f.rule_id == "PY-SWALLOWED-EXCEPTION"}
    findings = [f for f in findings if not (f.rule_id == "PY-BARE-EXCEPT" and (f.file_path, f.line_start) in swallowed)]

    unique: dict[str, Finding] = {}
    for f in findings:
        unique.setdefault(f.fingerprint, f)
    ordered = sorted(unique.values(), key=lambda f: (-SEVERITY_ORDER[f.severity], f.file_path, f.line_start))
    return ordered, analyzers
