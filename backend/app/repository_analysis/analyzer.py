"""Pure repository analysis: files in, structured intelligence out.

No database or network access here, which keeps the analysis deterministic and
unit-testable. Repository contents are treated as untrusted data: nothing is executed.
"""

import posixpath
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.repository_analysis.languages import (
    CODE_LANGUAGES,
    detect_frameworks,
    detect_language,
    is_manifest,
    is_test_path,
)
from app.repository_analysis.parsers import Symbol, grammar_for, parse_source
from app.repository_analysis.tsconfig import AliasResolver, load_configs

LARGE_FILE_LINES = 1000
COMPLEX_FUNCTION_THRESHOLD = 15
HIGH_FAN_OUT = 20
JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
STDLIB = set(sys.stdlib_module_names)

DIRECTORY_ROLES = {
    "tests": "Tests",
    "test": "Tests",
    "__tests__": "Tests",
    "spec": "Tests",
    "e2e": "End-to-end tests",
    "docs": "Documentation",
    "documentation": "Documentation",
    "api": "API layer",
    "routes": "HTTP routing",
    "routers": "HTTP routing",
    "controllers": "Request handlers",
    "handlers": "Request handlers",
    "endpoints": "HTTP endpoints",
    "models": "Data models",
    "schemas": "Schemas / data contracts",
    "entities": "Domain entities",
    "services": "Business logic",
    "domain": "Domain logic",
    "core": "Core logic",
    "components": "UI components",
    "pages": "UI pages / routes",
    "views": "Views",
    "layouts": "UI layouts",
    "hooks": "UI hooks",
    "store": "Client state",
    "styles": "Styling",
    "utils": "Shared utilities",
    "helpers": "Shared utilities",
    "lib": "Library code",
    "common": "Shared code",
    "migrations": "Database migrations",
    "alembic": "Database migrations",
    "db": "Database access",
    "scripts": "Tooling scripts",
    "config": "Configuration",
    "settings": "Configuration",
    "frontend": "Frontend application",
    "client": "Client application",
    "web": "Web application",
    "backend": "Backend application",
    "server": "Server application",
    "cmd": "Executables (Go)",
    "pkg": "Packages (Go)",
    "internal": "Internal packages",
    "src": "Source root",
    "app": "Application package",
    "workers": "Background workers",
    "jobs": "Background jobs",
    "tasks": "Background tasks",
    "infrastructure": "Infrastructure",
    "deploy": "Deployment",
    "deployment": "Deployment",
    ".github": "CI / GitHub configuration",
    "public": "Static assets",
    "assets": "Static assets",
}


@dataclass
class FileRecord:
    path: str
    language: str | None
    size_bytes: int
    line_count: int
    is_test: bool
    doc: str | None = None
    imports: list[str] = field(default_factory=list)
    internal_deps: list[str] = field(default_factory=list)
    symbols: list[Symbol] = field(default_factory=list)
    has_main_guard: bool = False
    parse_errors: bool = False


@dataclass
class AnalysisResult:
    files: list[FileRecord]
    summary: dict


def _is_binary(content: bytes) -> bool:
    return b"\x00" in content[:8192]


# ---------- import resolution ----------


def _python_module_index(paths: list[str]) -> dict[str, str]:
    """Map every plausible dotted module name to a file path (shortest path wins on clash)."""
    index: dict[str, str] = {}
    for path in sorted(paths, key=len):
        if not path.endswith(".py"):
            continue
        parts = path[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if not parts:
            continue
        for start in range(len(parts)):
            index.setdefault(".".join(parts[start:]), path)
    return index


def _resolve_python(spec: str, from_path: str, index: dict[str, str], path_set: set[str]) -> str | None:
    if spec.startswith("."):
        dots = len(spec) - len(spec.lstrip("."))
        base = from_path.split("/")[:-1]
        if dots - 1 > len(base):
            return None
        base = base[: len(base) - (dots - 1)]
        rest = [p for p in spec[dots:].split(".") if p]
        parts = base + rest
        for candidate in ("/".join(parts) + ".py", "/".join(parts + ["__init__.py"])):
            if candidate in path_set:
                return candidate
        return None
    # Exact dotted-name match only: avoids linking "json" to some local json.py by accident
    # unless the repository really provides it under that module path.
    if spec.split(".")[0] in STDLIB and spec not in index:
        return None
    target = index.get(spec)
    return target if target != from_path else None


def _resolve_js(spec: str, from_path: str, path_set: set[str], aliases: AliasResolver | None = None) -> str | None:
    if spec.startswith("."):
        bases = [posixpath.normpath(posixpath.join(posixpath.dirname(from_path), spec))]
    else:
        bases = (aliases.candidates(spec, from_path) if aliases else None) or []
        if not bases and spec.startswith(("@/", "~/")):
            bases = ["src/" + spec[2:]]  # common convention when no config defines it
        if not bases:
            return None
    for base in bases:
        candidates = [base] + [base + ext for ext in JS_EXTENSIONS] + [f"{base}/index{ext}" for ext in JS_EXTENSIONS]
        # TS projects import "./x.js" that maps to "./x.ts"
        stem, ext = posixpath.splitext(base)
        if ext in (".js", ".jsx", ".mjs"):
            candidates += [stem + ".ts", stem + ".tsx"]
        for candidate in candidates:
            if candidate in path_set:
                return candidate
    return None


def _go_modules(contents: dict[str, bytes]) -> list[tuple[str, str]]:
    """(module path, directory) for every go.mod, longest module path first."""
    found = []
    for path, content in contents.items():
        if PurePosixPath(path).name != "go.mod":
            continue
        match = re.search(rb"^module\s+(\S+)", content, re.M)
        if match:
            found.append((match.group(1).decode("utf-8", "replace").strip('"'), posixpath.dirname(path)))
    return sorted(found, key=lambda m: -len(m[0]))


def _go_package_files(paths: list[str]) -> dict[str, list[str]]:
    packages: dict[str, list[str]] = {}
    for path in paths:
        if path.endswith(".go") and not path.endswith("_test.go"):
            packages.setdefault(posixpath.dirname(path), []).append(path)
    return packages


def _resolve_go(spec: str, modules: list[tuple[str, str]], packages: dict[str, list[str]]) -> list[str] | None:
    """An import path inside one of the repository's modules maps to that package's files."""
    for module, directory in modules:
        if spec == module or spec.startswith(module + "/"):
            rel = spec[len(module) :].lstrip("/")
            pkg_dir = posixpath.join(directory, rel) if directory else rel
            return packages.get(pkg_dir.rstrip("/"), [])
    return None


def _java_indexes(paths: list[str]) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Fully-qualified class name suffixes -> file, and package name suffixes -> files.

    Source roots (src/main/java, app/src/main/java, ...) are not fixed, so every
    suffix of the path is indexed; the longest real match wins.
    """
    classes: dict[str, str] = {}
    packages: dict[str, list[str]] = {}
    for path in sorted(paths, key=len):
        if not path.endswith(".java"):
            continue
        parts = path[:-5].split("/")
        for start in range(len(parts)):
            classes.setdefault(".".join(parts[start:]), path)
            if start < len(parts) - 1:
                packages.setdefault(".".join(parts[start:-1]), []).append(path)
    return classes, packages


def _resolve_java(spec: str, classes: dict[str, str], packages: dict[str, list[str]]) -> list[str] | None:
    if spec.split(".")[0] in ("java", "javax", "jdk", "sun"):
        return None
    if spec.endswith(".*"):
        pkg = spec[:-2]
        return packages.get(pkg) or ([classes[pkg]] if pkg in classes else None)  # static Outer.* imports
    parts = spec.split(".")
    # "a.b.Outer.Inner" or a static member import "a.b.Util.method": drop trailing segments.
    for end in range(len(parts), max(len(parts) - 3, 1), -1):
        target = classes.get(".".join(parts[:end]))
        if target:
            return [target]
    return None


def _external_name(spec: str, grammar: str) -> str | None:
    if grammar == "go":
        first = spec.split("/")[0]
        return "/".join(spec.split("/")[:3]) if "." in first else None  # no dot: standard library
    if grammar == "java":
        parts = spec.removesuffix(".*").split(".")
        return None if parts[0] in ("java", "javax", "jdk", "sun") or len(parts) < 2 else ".".join(parts[:2])
    if grammar == "python":
        if spec.startswith("."):
            return None
        top = spec.split(".")[0]
        return None if top in STDLIB or not top else top
    if spec.startswith((".", "/", "@/", "~/")) or spec.startswith("node:"):
        return None
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") and len(parts) > 1 else parts[0]


# ---------- graph helpers ----------


def _strongly_connected(graph: dict[str, list[str]]) -> list[list[str]]:
    """Iterative Tarjan's algorithm; returns components with more than one node."""
    index_of: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    result: list[list[str]] = []
    counter = 0
    for root in graph:
        if root in index_of:
            continue
        work = [(root, iter(graph.get(root, [])))]
        index_of[root] = low[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            advanced = False
            for child in children:
                if child not in index_of:
                    index_of[child] = low[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, iter(graph.get(child, []))))
                    advanced = True
                    break
                if child in on_stack:
                    low[node] = min(low[node], index_of[child])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[node])
            if low[node] == index_of[node]:
                component = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    result.append(sorted(component))
    return result


def _module_group(path: str, depth: int) -> str:
    parts = PurePosixPath(path).parts[:-1]
    return "/".join(parts[:depth]) if parts else "(root)"


# ---------- entry points ----------

_ENTRY_NAMES = {
    "main.py",
    "app.py",
    "manage.py",
    "wsgi.py",
    "asgi.py",
    "__main__.py",
    "server.py",
    "cli.py",
    "main.go",
    "main.rs",
    "index.js",
    "index.ts",
    "server.js",
    "server.ts",
    "app.js",
    "app.ts",
    "main.ts",
    "main.tsx",
    "main.jsx",
    "index.tsx",
    "index.jsx",
    "Program.cs",
    "Application.java",
}
_ENTRY_PATTERNS = [
    (re.compile(rb"\bFastAPI\s*\("), "Creates a FastAPI application"),
    (re.compile(rb"\bFlask\s*\(\s*__name__"), "Creates a Flask application"),
    (re.compile(rb"createRoot\s*\(|ReactDOM\.render\s*\("), "Mounts the React application"),
    (re.compile(rb"\.listen\s*\(\s*(process\.env\.PORT|\d{2,5}|port)"), "Starts an HTTP server"),
    (re.compile(rb"^func main\(\)", re.M), "Go main function"),
    (re.compile(rb"^fn main\(\)", re.M), "Rust main function"),
    (re.compile(rb"public static void main\s*\("), "Java main method"),
]


def _find_entry_points(records: list[FileRecord], contents: dict[str, bytes], manifests: dict[str, str]) -> list[dict]:
    found: dict[str, str] = {}
    for rec in records:
        if rec.is_test or rec.language not in CODE_LANGUAGES:
            continue
        content = contents.get(rec.path, b"")
        reason = None
        for pattern, why in _ENTRY_PATTERNS:
            if pattern.search(content):
                reason = why
                break
        if reason is None and rec.has_main_guard:
            reason = 'Has an `if __name__ == "__main__"` guard'
        if reason is None and PurePosixPath(rec.path).name in _ENTRY_NAMES and rec.path.count("/") <= 2:
            reason = "Conventional entry-point file name"
        if reason:
            found[rec.path] = reason
    import json
    import tomllib

    for path, text in manifests.items():
        name = PurePosixPath(path).name
        try:
            if name == "package.json":
                data = json.loads(text)
                if isinstance(data.get("main"), str):
                    found.setdefault(posixpath.normpath(posixpath.join(posixpath.dirname(path), data["main"])), f"`main` in {path}")
                for script in ("start", "dev", "serve"):
                    if script in data.get("scripts", {}):
                        found.setdefault(f"{path}#scripts.{script}", f"npm run {script}: {data['scripts'][script][:120]}")
            elif name == "pyproject.toml":
                for cmd, target in tomllib.loads(text).get("project", {}).get("scripts", {}).items():
                    found.setdefault(f"{path}#scripts.{cmd}", f"Console script `{cmd}` -> {target}")
        except (ValueError, tomllib.TOMLDecodeError, AttributeError):
            continue
    ordered = sorted(found.items(), key=lambda kv: (kv[0].count("/"), kv[0]))
    return [{"path": p, "reason": r} for p, r in ordered[:25]]


# ---------- main entry ----------


def analyze_files(contents: dict[str, bytes], skipped: int = 0, truncated: bool = False, max_parse_bytes: int = 400_000) -> AnalysisResult:
    paths = sorted(contents)
    path_set = set(paths)
    py_index = _python_module_index(paths)
    go_modules = _go_modules(contents)
    go_packages = _go_package_files(paths)
    java_classes, java_packages = _java_indexes(paths)
    aliases = AliasResolver(load_configs(contents))

    def resolve(spec: str, path: str, grammar: str) -> list[str] | None:
        if grammar == "python":
            target = _resolve_python(spec, path, py_index, path_set)
        elif grammar == "go":
            return _resolve_go(spec, go_modules, go_packages)
        elif grammar == "java":
            return _resolve_java(spec, java_classes, java_packages)
        else:
            target = _resolve_js(spec, path, path_set, aliases)
            if target is None and aliases.is_alias(spec, path):
                return []  # project alias whose file is not in the snapshot: internal, not a package
        return [target] if target else None

    records: list[FileRecord] = []
    manifests: dict[str, str] = {}
    external_usage: Counter[str] = Counter()

    for path in paths:
        content = contents[path]
        binary = _is_binary(content)
        language = None if binary else detect_language(path)
        rec = FileRecord(
            path=path,
            language=language,
            size_bytes=len(content),
            line_count=0 if binary else content.count(b"\n") + (1 if content and not content.endswith(b"\n") else 0),
            is_test=is_test_path(path),
        )
        if not binary and is_manifest(path) and len(content) < 500_000:
            manifests[path] = content.decode("utf-8", errors="replace")
        grammar = grammar_for(path)
        if grammar and not binary and len(content) <= max_parse_bytes:
            parsed = parse_source(path, content)
            if parsed is not None:
                rec.symbols = parsed.symbols
                rec.doc = parsed.doc
                rec.has_main_guard = parsed.has_main_guard
                rec.parse_errors = parsed.parse_errors
                rec.imports = sorted(set(parsed.imports))[:300]
                deps: set[str] = set()
                for spec in parsed.imports:
                    targets = resolve(spec, path, grammar)
                    if targets is not None:
                        deps.update(t for t in targets if t != path)
                    else:
                        ext = _external_name(spec, grammar)
                        if ext and not (grammar == "python" and ext in py_index):
                            external_usage[ext] += 1
                rec.internal_deps = sorted(deps)
        records.append(rec)

    summary = _summarize(records, contents, manifests, external_usage, skipped, truncated)
    return AnalysisResult(files=records, summary=summary)


def _summarize(
    records: list[FileRecord],
    contents: dict[str, bytes],
    manifests: dict[str, str],
    external_usage: Counter[str],
    skipped: int,
    truncated: bool,
) -> dict:
    by_path = {r.path: r for r in records}
    fan_in: Counter[str] = Counter()
    graph: dict[str, list[str]] = {}
    for rec in records:
        graph[rec.path] = rec.internal_deps
        for dep in rec.internal_deps:
            fan_in[dep] += 1

    # Languages (by lines of code-language files)
    lang_lines: Counter[str] = Counter()
    lang_files: Counter[str] = Counter()
    for rec in records:
        if rec.language is not None and rec.language in CODE_LANGUAGES:
            lang_lines[rec.language] += rec.line_count
            lang_files[rec.language] += 1
    total_code_lines = sum(lang_lines.values()) or 1
    languages = [
        {"language": lang, "files": lang_files[lang], "lines": lines, "percent": round(100 * lines / total_code_lines, 1)}
        for lang, lines in lang_lines.most_common()
    ]

    symbols_by_kind: Counter[str] = Counter(s.kind for r in records for s in r.symbols)
    test_files = [r for r in records if r.is_test and r.language in CODE_LANGUAGES]
    source_files = [r for r in records if not r.is_test and r.language in CODE_LANGUAGES]

    important = sorted(
        (r for r in records if r.symbols and not r.is_test),
        key=lambda r: (fan_in[r.path] * 3 + len(r.symbols), r.line_count),
        reverse=True,
    )[:15]
    important_modules = [
        {
            "path": r.path,
            "fan_in": fan_in[r.path],
            "fan_out": len(r.internal_deps),
            "symbols": len(r.symbols),
            "lines": r.line_count,
            "doc": (r.doc or "")[:240] or None,
            "top_symbols": [s.name for s in r.symbols if s.parent is None][:8],
        }
        for r in important
    ]

    # Directory-level dependency graph (pick a depth that yields a readable number of groups)
    depth = 1
    groups = {_module_group(r.path, 1) for r in records if r.internal_deps or fan_in[r.path]}
    if len(groups) <= 3:
        depth = 2
    edge_weights: Counter[tuple[str, str]] = Counter()
    node_files: Counter[str] = Counter()
    for rec in records:
        if rec.language not in CODE_LANGUAGES:
            continue
        src = _module_group(rec.path, depth)
        node_files[src] += 1
        for dep in rec.internal_deps:
            dst = _module_group(dep, depth)
            if dst != src:
                edge_weights[(src, dst)] += 1
    top_nodes = {n for n, _ in node_files.most_common(40)}
    dependency_graph = {
        "depth": depth,
        "nodes": [{"id": n, "files": node_files[n], "role": DIRECTORY_ROLES.get(n.split("/")[-1])} for n in sorted(top_nodes)],
        "edges": [
            {"source": s, "target": t, "weight": w} for (s, t), w in edge_weights.most_common(120) if s in top_nodes and t in top_nodes
        ],
    }

    entry_points = _find_entry_points(records, contents, manifests)
    frameworks = detect_frameworks(manifests)

    # Concerns, each with explicit evidence
    concerns: list[dict] = []
    large = sorted((r for r in source_files if r.line_count > LARGE_FILE_LINES), key=lambda r: -r.line_count)
    if large:
        concerns.append(
            {
                "kind": "large_files",
                "severity": "medium",
                "title": f"{len(large)} source file(s) exceed {LARGE_FILE_LINES} lines",
                "detail": "Very large files are harder to review and usually mix responsibilities.",
                "evidence": [f"{r.path} ({r.line_count} lines)" for r in large[:10]],
            }
        )
    complex_fns = sorted(
        ((r.path, s) for r in source_files for s in r.symbols if s.kind != "class" and s.complexity > COMPLEX_FUNCTION_THRESHOLD),
        key=lambda item: -item[1].complexity,
    )
    if complex_fns:
        concerns.append(
            {
                "kind": "complex_functions",
                "severity": "medium",
                "title": f"{len(complex_fns)} function(s) with cyclomatic complexity > {COMPLEX_FUNCTION_THRESHOLD}",
                "detail": "High branching makes functions hard to test exhaustively.",
                "evidence": [f"{p}:{s.line_start} {s.name} (complexity {s.complexity})" for p, s in complex_fns[:10]],
            }
        )
    cycles = _strongly_connected(graph)
    if cycles:
        concerns.append(
            {
                "kind": "import_cycles",
                "severity": "medium",
                "title": f"{len(cycles)} circular import group(s)",
                "detail": "Modules that import each other cannot be understood or tested in isolation.",
                "evidence": [" <-> ".join(c[:6]) + (" ..." if len(c) > 6 else "") for c in cycles[:10]],
            }
        )
    coupled = sorted((r for r in source_files if len(r.internal_deps) > HIGH_FAN_OUT), key=lambda r: -len(r.internal_deps))
    if coupled:
        concerns.append(
            {
                "kind": "high_coupling",
                "severity": "low",
                "title": f"{len(coupled)} module(s) import more than {HIGH_FAN_OUT} internal modules",
                "detail": "High fan-out often signals a module doing too much.",
                "evidence": [f"{r.path} ({len(r.internal_deps)} internal imports)" for r in coupled[:10]],
            }
        )
    if source_files and not test_files:
        concerns.append(
            {
                "kind": "no_tests",
                "severity": "high",
                "title": "No test files detected",
                "detail": "Changes cannot be validated automatically without tests.",
                "evidence": ["No paths matched common test conventions (tests/, test_*.py, *.test.ts, ...)."],
            }
        )
    if not any(p.startswith(".github/workflows/") or p in (".gitlab-ci.yml", ".circleci/config.yml", "Jenkinsfile") for p in by_path):
        concerns.append(
            {
                "kind": "no_ci",
                "severity": "low",
                "title": "No CI configuration detected",
                "detail": "Without CI, tests are not run automatically on changes.",
                "evidence": ["No .github/workflows/*, .gitlab-ci.yml, .circleci/config.yml or Jenkinsfile found."],
            }
        )
    parse_failures = [r.path for r in records if r.parse_errors]
    if parse_failures:
        concerns.append(
            {
                "kind": "parse_errors",
                "severity": "info",
                "title": f"{len(parse_failures)} file(s) contained syntax the parser could not fully read",
                "detail": "Symbols in these files may be incomplete (often newer syntax or templates).",
                "evidence": parse_failures[:10],
            }
        )

    # Layers: top-level directories with guessed roles
    top_counts: Counter[str] = Counter(PurePosixPath(r.path).parts[0] if "/" in r.path else "(root)" for r in records)
    layers = [{"directory": d, "files": n, "role": DIRECTORY_ROLES.get(d, "Unclassified")} for d, n in top_counts.most_common(20)]

    stats = {
        "total_files": len(records),
        "skipped_files": skipped,
        "truncated": truncated,
        "source_files": len(source_files),
        "test_files": len(test_files),
        "total_lines": sum(r.line_count for r in records),
        "code_lines": sum(lang_lines.values()),
        "classes": symbols_by_kind.get("class", 0),
        "functions": symbols_by_kind.get("function", 0),
        "methods": symbols_by_kind.get("method", 0),
        "parsed_files": sum(1 for r in records if grammar_for(r.path) and r.language),
        "internal_import_edges": sum(len(r.internal_deps) for r in records),
    }

    summary = {
        "stats": stats,
        "languages": languages,
        "frameworks": frameworks,
        "entry_points": entry_points,
        "important_modules": important_modules,
        "dependency_graph": dependency_graph,
        "external_dependencies": [{"name": n, "references": c} for n, c in external_usage.most_common(30)],
        "concerns": concerns,
        "layers": layers,
    }
    summary["architecture"] = _architecture_text(summary)
    return summary


def _architecture_text(summary: dict) -> str:
    """Deterministic, evidence-based architecture explanation (no AI involved)."""
    stats = summary["stats"]
    langs = summary["languages"]
    lines: list[str] = []
    if langs:
        main = ", ".join(f"{lang['language']} ({lang['percent']}%)" for lang in langs[:3])
        lines.append(
            f"The codebase is primarily {main}, with {stats['code_lines']:,} lines of code across {stats['source_files']} source files and {stats['test_files']} test files."
        )
    if summary["frameworks"]:
        lines.append(
            "Detected frameworks and tools: " + ", ".join(f["name"] for f in summary["frameworks"][:12]) + " (from dependency manifests)."
        )
    known_layers = [layer for layer in summary["layers"] if layer["role"] != "Unclassified"]
    if known_layers:
        lines.append(
            "Top-level layout: "
            + "; ".join(f"`{layer['directory']}/` - {layer['role'].lower()} ({layer['files']} files)" for layer in known_layers[:8])
            + "."
        )
    if summary["entry_points"]:
        lines.append("Likely entry points: " + ", ".join(f"`{e['path']}`" for e in summary["entry_points"][:5]) + ".")
    hubs = [m for m in summary["important_modules"] if m["fan_in"] > 0][:5]
    if hubs:
        lines.append("Most depended-upon modules: " + ", ".join(f"`{m['path']}` (imported by {m['fan_in']})" for m in hubs) + ".")
    edges = summary["dependency_graph"]["edges"][:5]
    if edges:
        lines.append(
            "Strongest cross-directory dependencies: "
            + ", ".join(f"`{e['source']}` -> `{e['target']}` ({e['weight']})" for e in edges)
            + "."
        )
    if summary["concerns"]:
        lines.append("Potential concerns: " + "; ".join(c["title"] for c in summary["concerns"]) + ".")
    if not lines:
        lines.append("No source code in a supported language was found.")
    return "\n\n".join(lines)


def module_documentation(record_path: str, doc: str | None, symbols: list[dict], deps: list[str], dependents: list[str]) -> str:
    """Generate Markdown documentation for one module from extracted facts."""
    out = [f"# `{record_path}`", ""]
    out.append(doc.strip() if doc else "_No module docstring/header comment found._")
    top = [s for s in symbols if not s.get("parent")]
    if top:
        out += ["", "## Public surface", ""]
        for s in top:
            if s["name"].startswith("_"):
                continue
            line = f"- **{s['kind']}** `{s.get('signature') or s['name']}` (lines {s['line_start']}-{s['line_end']})"
            if s.get("doc"):
                line += f" - {s['doc'].splitlines()[0][:160]}"
            out.append(line)
            for m in symbols:
                if m.get("parent") == s["name"] and not m["name"].startswith("_"):
                    first = f" - {m['doc'].splitlines()[0][:120]}" if m.get("doc") else ""
                    out.append(f"  - `{m.get('signature') or m['name']}`{first}")
    if deps:
        out += ["", "## Depends on", ""] + [f"- `{d}`" for d in deps[:40]]
    if dependents:
        out += ["", "## Used by", ""] + [f"- `{d}`" for d in dependents[:40]]
    complex_ones = [s for s in symbols if s.get("complexity", 1) > COMPLEX_FUNCTION_THRESHOLD]
    if complex_ones:
        out += ["", "## Review notes", ""] + [f"- `{s['name']}` has cyclomatic complexity {s['complexity']}" for s in complex_ones]
    out += ["", "_Generated by static analysis from the source; not AI-written._"]
    return "\n".join(out)
