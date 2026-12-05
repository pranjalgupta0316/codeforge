from app.repository_analysis.analyzer import _strongly_connected, analyze_files, module_documentation
from app.repository_analysis.archive import read_tarball
from app.repository_analysis.languages import detect_frameworks, is_test_path
from app.repository_analysis.parsers import parse_source
from app.repository_analysis.search import SearchDoc, query_terms, search, split_identifier
from tests.fake_github import SAMPLE_FILES, make_tarball


def files(d):
    return {k: v.encode() for k, v in d.items()}


def test_python_symbols_imports_and_complexity():
    src = b'''"""Module doc."""
import os
from .sibling import helper as h
from pkg.sub import thing

class Service(Base):
    """Does work."""
    def run(self, x):
        if x and os.path:
            for i in x:
                pass
        return [y for y in x if y]

@decorator
def top(a, b=1) -> int:
    try:
        return a
    except ValueError:
        return b

if __name__ == "__main__":
    top(1)
'''
    parsed = parse_source("pkg/mod.py", src)
    names = {(s.name, s.kind, s.parent) for s in parsed.symbols}
    assert ("Service", "class", None) in names
    assert ("run", "method", "Service") in names
    assert ("top", "function", None) in names
    run = next(s for s in parsed.symbols if s.name == "run")
    # 1 + if + and + for + comprehension for + comprehension if = 6
    assert run.complexity == 6
    assert next(s for s in parsed.symbols if s.name == "top").signature == "def top(a, b=1) -> int"
    assert parsed.doc == "Module doc."
    assert parsed.has_main_guard
    assert "os" in parsed.imports and ".sibling" in parsed.imports and "pkg.sub.thing" in parsed.imports


def test_typescript_symbols_and_imports():
    src = b"""import { a } from './a';
const lib = require('lodash');
export * from './b';
/** Adds numbers */
export function add(x: number, y: number): number { return x > 0 ? x + y : y; }
export const arrow = async (q: string) => { if (q || null) { await go(); } };
export class Store { get(k: string) { return k ?? 'x'; } }
"""
    parsed = parse_source("src/x.ts", src)
    kinds = {(s.name, s.kind) for s in parsed.symbols}
    assert {("add", "function"), ("arrow", "function"), ("Store", "class"), ("get", "method")} <= kinds
    assert set(parsed.imports) >= {"./a", "lodash", "./b"}
    add = next(s for s in parsed.symbols if s.name == "add")
    assert add.doc == "Adds numbers" and add.complexity == 2


def test_full_analysis_of_sample_repo():
    result = analyze_files(files(SAMPLE_FILES))
    by_path = {f.path: f for f in result.files}
    assert by_path["app/main.py"].internal_deps == ["app/users.py"]
    assert "web/src/view.ts" in by_path["web/src/index.ts"].internal_deps
    s = result.summary
    assert s["stats"]["test_files"] == 1
    assert {f["name"] for f in s["frameworks"]} >= {"FastAPI", "SQLAlchemy", "pytest"}
    assert any(e["path"] == "app/main.py" for e in s["entry_points"])
    assert any(c["kind"] == "import_cycles" for c in s["concerns"])  # app/users.py <-> app/db.py
    assert any(c["kind"] == "no_ci" for c in s["concerns"])
    assert "Python" in s["architecture"]
    assert {e["name"] for e in s["external_dependencies"]} >= {"fastapi", "react"}


def test_no_tests_concern_and_binary_files():
    result = analyze_files({"main.py": b"print(1)\n", "logo.png": b"\x89PNG\x00\x00binary"})
    assert any(c["kind"] == "no_tests" for c in result.summary["concerns"])
    assert next(f for f in result.files if f.path == "logo.png").language is None


def test_cycle_detection():
    cycles = _strongly_connected({"a": ["b"], "b": ["c"], "c": ["a"], "d": ["a"]})
    assert cycles == [["a", "b", "c"]]


def test_tarball_reader_skips_vendored_and_enforces_limits():
    data = make_tarball("x-y-123", {"src/a.py": "a=1\n", "node_modules/pkg/index.js": "x", "big.txt": "x" * 5000})
    contents = read_tarball(data, max_files=100, max_total_bytes=10_000_000, max_file_bytes=1000)
    assert set(contents.files) == {"src/a.py"}
    assert contents.skipped == 2
    limited = read_tarball(make_tarball("p", {f"f{i}.py": "" for i in range(5)}), max_files=3, max_total_bytes=10**6, max_file_bytes=10**6)
    assert len(limited.files) == 3 and limited.truncated


def test_framework_detection_handles_bad_manifests():
    found = detect_frameworks(
        {
            "package.json": '{"dependencies": {"react": "1", "express": "4"}}',
            "pyproject.toml": "not [valid toml",
            "backend/requirements.txt": "Django==5\n# comment\n",
        }
    )
    assert {f["name"] for f in found} == {"React", "Express", "Django"}


def test_test_path_detection():
    assert is_test_path("tests/test_a.py") and is_test_path("src/a.test.ts") and is_test_path("pkg/a_test.go")
    assert not is_test_path("src/testing_utils.py")


def test_search_ranking():
    assert split_identifier("parseHTTPRequest_body") == ["parse", "http", "request", "body"]
    assert "authentic" in query_terms("where is authentication handled?") or "authentication" in query_terms(
        "where is authentication handled?"
    )
    docs = [
        SearchDoc("1", "authenticate_user", "app/auth/service.py", "Check credentials", {"name": "authenticate_user"}),
        SearchDoc("2", "render_page", "web/page.ts", None, {"name": "render_page"}),
        SearchDoc("3", "login", "app/auth/router.py", None, {"name": "login"}),
    ]
    results = search(docs, "where do users log in / authentication")
    names = [r["name"] for r in results]
    assert "render_page" not in names
    assert names[0] in ("authenticate_user", "login")
    assert search(docs, "the of and") == []


def test_module_documentation_marks_static_origin():
    md = module_documentation(
        "a.py",
        "Doc",
        [
            {
                "name": "f",
                "kind": "function",
                "signature": "def f()",
                "line_start": 1,
                "line_end": 2,
                "doc": None,
                "parent": None,
                "complexity": 20,
            }
        ],
        ["b.py"],
        ["c.py"],
    )
    assert "## Depends on" in md and "complexity 20" in md and "not AI-written" in md
