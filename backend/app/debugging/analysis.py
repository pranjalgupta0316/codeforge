"""Failure grouping and evidence-ranked root-cause hypotheses.

Scores here are transparent heuristics, not probabilities. Every suspected cause lists
the concrete evidence that produced it, and nothing in this module ever marks a cause
as confirmed: only a human can do that, with written evidence.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

PY_FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')
PY_SHORT_FRAME = re.compile(r"^([\w./\\-]+\.py):(\d+): in (\S+)", re.M)  # pytest --tb=short
JS_FRAME = re.compile(r"at (?:(\S+) \()?([^\s()]+\.(?:[jt]sx?|mjs|cjs)):(\d+):\d+\)?")
# Java: "at com.acme.Service.run(Service.java:42)"
JAVA_FRAME = re.compile(r"at ((?:[\w$]+\.)+)([\w$<>]+)\(([\w$]+\.(?:java|kt)):(\d+)\)")
# Go panic: a "pkg.(*Server).Start(0x1)" line followed by "\t/src/app/server.go:27 +0x1d"
GO_PANIC_FRAME = re.compile(r"^(\S+)\([^\n]*\)\n\s+(\S+\.go):(\d+)", re.M)
# go test: "    server_test.go:12: expected 2, got 3"
GO_TEST_LINE = re.compile(r"^\s+([\w./-]+\.go):(\d+): ", re.M)
EXC_LINE = re.compile(r"^(?:E\s+)?([A-Za-z_][\w.]*(?:Error|Exception|Failure|Exit|Interrupt|Warning)|AssertionError)\b:?\s*(.*)$", re.M)


@dataclass
class FailureInput:
    test_id: str
    file: str | None
    message: str | None
    details: str | None


@dataclass
class Frame:
    path: str
    line: int
    function: str


@dataclass
class FailureGroup:
    signature: str
    exception_type: str
    sample_message: str
    tests: list[str] = field(default_factory=list)
    frames: list[dict] = field(default_factory=list)


def normalize_message(message: str) -> str:
    text = message.strip().splitlines()[0] if message.strip() else ""
    text = re.sub(r"0x[0-9a-fA-F]+", "<hex>", text)
    text = re.sub(r"(['\"]).*?\1", "<str>", text)
    text = re.sub(r"[\w./\\-]+\.(py|js|ts|tsx|jsx)(:\d+)?", "<path>", text)
    text = re.sub(r"(?<![\w.])\d+(?:\.\d+)?", "<n>", text)
    text = re.sub(r"\s+", " ", text)
    return text[:240]


def extract_exception(message: str | None, details: str | None) -> tuple[str, str]:
    for source in (details or "", message or ""):
        matches = EXC_LINE.findall(source)
        if matches:
            exc_type, text = matches[-1]
            return exc_type.split(".")[-1], text.strip() or (message or "")
    if message:
        return "Failure", message
    tail = (details or "").strip().splitlines()
    return "Failure", tail[-1] if tail else "No failure message recorded"


def extract_frames(details: str | None) -> list[Frame]:
    if not details:
        return []
    frames = [Frame(p.replace("\\", "/"), int(ln), f) for p, ln, f in PY_FRAME.findall(details)]
    frames += [Frame(p.replace("\\", "/"), int(ln), f) for p, ln, f in PY_SHORT_FRAME.findall(details)]
    frames += [Frame(p.replace("\\", "/"), int(ln), fn or "<anonymous>") for fn, p, ln in JS_FRAME.findall(details)]
    for qualifier, method, filename, ln in JAVA_FRAME.findall(details):
        parts = qualifier.rstrip(".").split(".")  # package parts + class name
        package = [p for p in parts[:-1] if p and p[0].islower()]
        frames.append(Frame("/".join([*package, filename]), int(ln), f"{parts[-1].split('$')[0]}.{method}"))
    frames += [Frame(p.replace("\\", "/"), int(ln), fn) for fn, p, ln in GO_PANIC_FRAME.findall(details)]
    frames += [Frame(p, int(ln), "<test assertion>") for p, ln in GO_TEST_LINE.findall(details)]
    return frames


def to_repo_path(path: str, known_paths: set[str]) -> str | None:
    """Map an absolute/relative traceback path to a repository path by longest suffix match."""
    path = path.replace("\\", "/").lstrip("./")
    if path in known_paths:
        return path
    if "site-packages/" in path or "node_modules/" in path or path.startswith("<"):
        return None
    parts = path.split("/")
    for i in range(1, len(parts)):
        candidate = "/".join(parts[i:])
        if candidate in known_paths:
            return candidate
    # Java frames carry only package path + file name; the source root (src/main/java,
    # src/test/java, ...) is unknown, so accept a single repository path ending with it.
    if path.endswith((".java", ".kt")) and "/" in path:
        matches = [k for k in known_paths if k.endswith("/" + path)]
        if len(matches) == 1:
            return matches[0]
    return None


def group_failures(failures: list[FailureInput], known_paths: set[str]) -> list[FailureGroup]:
    groups: dict[str, FailureGroup] = {}
    for f in failures:
        exc_type, text = extract_exception(f.message, f.details)
        signature = f"{exc_type}: {normalize_message(text)}"
        group = groups.get(signature)
        if group is None:
            group = groups[signature] = FailureGroup(signature=signature, exception_type=exc_type, sample_message=(text or "")[:500])
        group.tests.append(f.test_id)
        for frame in extract_frames(f.details):
            repo_path = to_repo_path(frame.path, known_paths)
            if repo_path is None:
                continue
            entry = {"path": repo_path, "line": frame.line, "function": frame.function}
            if entry not in group.frames:
                group.frames.append(entry)
    return sorted(groups.values(), key=lambda g: -len(g.tests))


def suspect_causes(
    groups: list[FailureGroup],
    changed_files: dict[str, dict],  # path -> {"additions", "deletions", "changed_lines": set[int]}
    test_imports: dict[str, list[str]],  # test path -> internal deps (from repository analysis)
    test_files: dict[str, str | None],  # test_id -> test file path
) -> list[dict]:
    scores: dict[str, float] = defaultdict(float)
    evidence: dict[str, list[str]] = defaultdict(list)
    groups_hit: dict[str, set[int]] = defaultdict(set)

    for gi, group in enumerate(groups):
        for frame in group.frames:
            path = frame["path"]
            scores[path] += 3
            groups_hit[path].add(gi)
            evidence[path].append(f'Stack frame {path}:{frame["line"]} in `{frame["function"]}` for failure group "{group.signature[:80]}"')
            info = changed_files.get(path)
            if info and frame["line"] in info.get("changed_lines", set()):
                scores[path] += 4
                evidence[path].append(f"Line {frame['line']} of {path} was modified by the change and appears in the stack trace")
        for test_id in group.tests:
            test_path = test_files.get(test_id)
            if not test_path:
                continue
            for dep in test_imports.get(test_path, []):
                if dep in changed_files:
                    scores[dep] += 2
                    groups_hit[dep].add(gi)
                    msg = f"Failing test file {test_path} imports {dep}, which was modified"
                    if msg not in evidence[dep]:
                        evidence[dep].append(msg)
            if test_path in changed_files:
                scores[test_path] += 1
                msg = f"The failing test file {test_path} itself was modified (the test, not the code, may have changed)"
                if msg not in evidence[test_path]:
                    evidence[test_path].append(msg)
            stem_tokens = set(re.split(r"[^a-z0-9]+", PurePosixPath(test_path).stem.lower())) - {"test", "tests", "spec", ""}
            for path in changed_files:
                if path == test_path:
                    continue
                if stem_tokens & set(re.split(r"[^a-z0-9]+", PurePosixPath(path).stem.lower())):
                    scores[path] += 1
                    groups_hit[path].add(gi)
                    msg = f"Name overlap between failing test {test_path} and modified file {path}"
                    if msg not in evidence[path]:
                        evidence[path].append(msg)

    for path, info in changed_files.items():
        if path in scores:
            scores[path] += 1
            evidence[path].append(f"Modified in this change (+{info.get('additions', 0)}/-{info.get('deletions', 0)})")
    for path, hit in groups_hit.items():
        if len(hit) > 1:
            scores[path] += len(hit) - 1
            evidence[path].append(f"Shared by {len(hit)} distinct failure groups")

    ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:10]
    out = []
    for path, score in ranked:
        strength = "strong" if score >= 8 else "moderate" if score >= 4 else "weak"
        out.append(
            {
                "path": path,
                "score": score,
                "strength": strength,
                "modified_in_change": path in changed_files,
                "evidence": evidence[path][:12],
                "status": "suspected",
            }
        )
    return out


def debugging_steps(groups: list[FailureGroup], suspects: list[dict], framework: str | None) -> list[str]:
    steps = []
    if groups:
        first = groups[0]
        sample = first.tests[0]
        if framework == "pytest" or "::" in sample:
            steps.append(
                f'Reproduce the largest failure group locally: run `{sample}` in isolation with `pytest -x -vv -k "{sample.rsplit("::", 1)[-1]}"`.'
            )
        else:
            steps.append(f"Reproduce the largest failure group locally by running the test `{sample}` in isolation.")
        steps.append(f"{len(groups)} distinct failure signature(s) were observed; fix them in order of size, re-running between fixes.")
    if suspects:
        top = suspects[0]
        if top["modified_in_change"]:
            steps.append(
                f"Inspect the diff of `{top['path']}`; temporarily revert just that file and re-run the failing tests to confirm or rule it out."
            )
        else:
            steps.append(
                f"Add logging or a breakpoint in `{top['path']}` near the lines in the stack trace and compare values between baseline and change."
            )
    steps.append(
        "Write down what you observed when confirming a root cause (the experiment and its result) so the conclusion is reproducible."
    )
    return steps
