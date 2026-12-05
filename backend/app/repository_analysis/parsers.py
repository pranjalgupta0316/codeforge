"""Syntax-tree extraction of symbols, imports and complexity using Tree-sitter.

Supports Python, JavaScript and TypeScript (incl. JSX/TSX), Go and Java. Other
languages are still counted and listed, but not parsed for symbols.
"""

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import PurePosixPath

import tree_sitter_go
import tree_sitter_java
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript
from tree_sitter import Language, Node, Parser


@dataclass
class Symbol:
    name: str
    kind: str  # class | function | method
    line_start: int
    line_end: int
    parent: str | None = None
    signature: str | None = None
    doc: str | None = None
    complexity: int = 1
    exported: bool = True  # False for Go lower-case names and Java private members


@dataclass
class ParsedFile:
    symbols: list[Symbol] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)  # raw module specifiers ("." prefixes for relative py)
    doc: str | None = None
    has_main_guard: bool = False
    parse_errors: bool = False


@lru_cache(maxsize=8)
def _parser(grammar: str) -> Parser:
    lang = {
        "python": lambda: tree_sitter_python.language(),
        "javascript": lambda: tree_sitter_javascript.language(),
        "typescript": lambda: tree_sitter_typescript.language_typescript(),
        "tsx": lambda: tree_sitter_typescript.language_tsx(),
        "go": lambda: tree_sitter_go.language(),
        "java": lambda: tree_sitter_java.language(),
    }[grammar]()
    return Parser(Language(lang))


def grammar_for(path: str) -> str | None:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in (".py", ".pyi"):
        return "python"
    if suffix in (".js", ".mjs", ".cjs", ".jsx"):
        return "javascript"
    if suffix in (".ts", ".mts", ".cts"):
        return "typescript"
    if suffix == ".tsx":
        return "tsx"
    if suffix == ".go":
        return "go"
    if suffix == ".java":
        return "java"
    return None


def _text(node: Node | None) -> str:
    if node is None or node.text is None:
        return ""
    return node.text.decode("utf-8", errors="replace")


def _clean_doc(raw: str, limit: int = 600) -> str | None:
    doc = raw.strip()
    for quote in ('"""', "'''", '"', "'"):
        if doc.startswith(quote) and doc.endswith(quote) and len(doc) >= 2 * len(quote):
            doc = doc[len(quote) : -len(quote)]
            break
    if doc.startswith("/*"):
        doc = doc[2:-2] if doc.endswith("*/") else doc[2:]
        doc = "\n".join(line.strip().lstrip("*").strip() for line in doc.splitlines())
    elif doc.startswith("//"):
        doc = "\n".join(line.strip().lstrip("/").strip() for line in doc.splitlines())
    doc = doc.strip()
    return doc[:limit] if doc else None


# ---------- complexity ----------

_PY_DECISIONS = {
    "if_statement",
    "elif_clause",
    "for_statement",
    "while_statement",
    "except_clause",
    "conditional_expression",
    "for_in_clause",
    "if_clause",
    "case_clause",
    "boolean_operator",
}
_JS_DECISIONS = {
    "if_statement",
    "for_statement",
    "for_in_statement",
    "while_statement",
    "do_statement",
    "catch_clause",
    "ternary_expression",
    "switch_case",
}
_PY_FUNCS = {"function_definition", "lambda"}
_JS_FUNCS = {
    "function_declaration",
    "function_expression",
    "arrow_function",
    "method_definition",
    "generator_function_declaration",
    "function",
}


_GO_DECISIONS = {
    "if_statement",
    "for_statement",
    "expression_case",
    "type_case",
    "communication_case",
}
_GO_FUNCS = {"func_literal"}
_JAVA_DECISIONS = {
    "if_statement",
    "for_statement",
    "enhanced_for_statement",
    "while_statement",
    "do_statement",
    "catch_clause",
    "ternary_expression",
    "switch_label",
}
_JAVA_FUNCS = {"lambda_expression", "class_body"}
_RULES = {
    "python": (_PY_DECISIONS, _PY_FUNCS),
    "js": (_JS_DECISIONS, _JS_FUNCS),
    "go": (_GO_DECISIONS, _GO_FUNCS),
    "java": (_JAVA_DECISIONS, _JAVA_FUNCS),
}


def cyclomatic_complexity(node: Node, lang: str) -> int:
    """McCabe-style complexity: 1 + decision points, excluding nested function bodies."""
    python = lang == "python"
    decisions, funcs = _RULES[lang]
    count = 1
    stack = list(node.children)
    while stack:
        current = stack.pop()
        if current.type in funcs:
            continue
        if current.type in decisions:
            # A Java "default:" label is not a decision point.
            if not (current.type == "switch_label" and _text(current).startswith("default")):
                count += 1
        elif not python and current.type == "binary_expression":
            op = current.child_by_field_name("operator")
            if op is not None and _text(op) in ("&&", "||", "??"):
                count += 1
        stack.extend(current.children)
    return count


# ---------- Python ----------


def _py_docstring(body: Node | None) -> str | None:
    if body is None:
        return None
    for child in body.children:
        if child.type == "comment":
            continue
        if child.type == "expression_statement" and child.children and child.children[0].type == "string":
            return _clean_doc(_text(child.children[0]))
        return None
    return None


def _parse_python(root: Node) -> ParsedFile:
    result = ParsedFile(doc=_py_docstring(root))

    def visit(node: Node, parent_class: str | None) -> None:
        for child in node.children:
            target = child
            if child.type == "decorated_definition":
                target = child.child_by_field_name("definition") or child
            if target.type == "class_definition":
                name = _text(target.child_by_field_name("name"))
                result.symbols.append(
                    Symbol(
                        name=name,
                        kind="class",
                        line_start=child.start_point[0] + 1,
                        line_end=child.end_point[0] + 1,
                        parent=parent_class,
                        signature=f"class {name}{_text(target.child_by_field_name('superclasses'))}",
                        doc=_py_docstring(target.child_by_field_name("body")),
                        complexity=1,
                    )
                )
                visit(target.child_by_field_name("body") or target, name)
            elif target.type == "function_definition":
                name = _text(target.child_by_field_name("name"))
                params = _text(target.child_by_field_name("parameters"))
                ret = target.child_by_field_name("return_type")
                result.symbols.append(
                    Symbol(
                        name=name,
                        kind="method" if parent_class else "function",
                        line_start=child.start_point[0] + 1,
                        line_end=child.end_point[0] + 1,
                        parent=parent_class,
                        signature=f"def {name}{params}" + (f" -> {_text(ret)}" if ret else ""),
                        doc=_py_docstring(target.child_by_field_name("body")),
                        complexity=cyclomatic_complexity(target, lang="python"),
                    )
                )
            elif child.type == "import_statement":
                for name_node in child.children_by_field_name("name"):
                    module = name_node.child_by_field_name("name") if name_node.type == "aliased_import" else name_node
                    result.imports.append(_text(module))
            elif child.type == "import_from_statement":
                module_node = child.child_by_field_name("module_name")
                module = _text(module_node)
                names = [
                    _text(n.child_by_field_name("name") if n.type == "aliased_import" else n) for n in child.children_by_field_name("name")
                ]
                # Record "module" and "module.name" candidates; resolver keeps whichever exists.
                result.imports.append(module)
                sep = "" if module.endswith(".") else "."
                result.imports.extend(f"{module}{sep}{n}" for n in names if n)
            elif child.type == "if_statement":
                cond = _text(child.child_by_field_name("condition"))
                if "__name__" in cond and "__main__" in cond:
                    result.has_main_guard = True
            elif child.type in ("block", "try_statement", "with_statement", "if_statement"):
                visit(child, parent_class)

    visit(root, None)
    return result


# ---------- JavaScript / TypeScript ----------


def _leading_comment(node: Node) -> str | None:
    prev = node.prev_sibling
    if prev is not None and prev.type == "comment" and _text(prev).startswith("/**"):
        return _clean_doc(_text(prev))
    return None


def _parse_js(root: Node) -> ParsedFile:
    result = ParsedFile()
    first = root.children[0] if root.children else None
    if first is not None and first.type == "comment":
        result.doc = _clean_doc(_text(first))

    def add_function(name: str, node: Node, kind: str, parent: str | None, doc_anchor: Node) -> None:
        params = node.child_by_field_name("parameters") or node.child_by_field_name("parameter")
        result.symbols.append(
            Symbol(
                name=name,
                kind=kind,
                line_start=node.start_point[0] + 1,
                line_end=node.end_point[0] + 1,
                parent=parent,
                signature=f"{name}{_text(params)}"[:500],
                doc=_leading_comment(doc_anchor),
                complexity=cyclomatic_complexity(node, lang="js"),
            )
        )

    def visit(node: Node, parent_class: str | None) -> None:
        for child in node.children:
            t = child.type
            anchor = child.parent if child.parent is not None and child.parent.type == "export_statement" else child
            if t in ("function_declaration", "generator_function_declaration"):
                add_function(_text(child.child_by_field_name("name")), child, "function", None, anchor)
            elif t in ("class_declaration", "abstract_class_declaration", "class"):
                name = _text(child.child_by_field_name("name")) or "<anonymous>"
                result.symbols.append(
                    Symbol(
                        name=name,
                        kind="class",
                        line_start=child.start_point[0] + 1,
                        line_end=child.end_point[0] + 1,
                        signature=f"class {name}",
                        doc=_leading_comment(anchor),
                    )
                )
                visit(child.child_by_field_name("body") or child, name)
            elif t == "method_definition" and parent_class:
                add_function(_text(child.child_by_field_name("name")), child, "method", parent_class, child)
            elif t in ("lexical_declaration", "variable_declaration"):
                for decl in child.children:
                    if decl.type != "variable_declarator":
                        continue
                    value = decl.child_by_field_name("value")
                    if value is not None and value.type in ("arrow_function", "function_expression", "function"):
                        add_function(_text(decl.child_by_field_name("name")), value, "function", None, anchor)
                    elif value is not None:
                        visit(decl, parent_class)  # find require() calls
            elif t == "import_statement":
                src = child.child_by_field_name("source")
                if src is not None:
                    result.imports.append(_text(src).strip("'\"`"))
            elif t == "export_statement":
                src = child.child_by_field_name("source")
                if src is not None:
                    result.imports.append(_text(src).strip("'\"`"))
                visit(child, parent_class)
            elif t == "call_expression":
                fn = child.child_by_field_name("function")
                args = child.child_by_field_name("arguments")
                if fn is not None and _text(fn) in ("require", "import") and args is not None:
                    strings = [a for a in args.children if a.type == "string"]
                    if strings:
                        result.imports.append(_text(strings[0]).strip("'\"`"))
                visit(child, parent_class)
            elif t in (
                "expression_statement",
                "statement_block",
                "program",
                "variable_declarator",
                "await_expression",
                "class_body",
                "arguments",
            ):
                visit(child, parent_class)

    visit(root, None)
    return result


# ---------- Go ----------


def _comment_above(node: Node, prefixes: tuple[str, ...]) -> str | None:
    """Doc comment directly above a declaration (consecutive line comments are joined)."""
    lines: list[str] = []
    prev = node.prev_sibling
    expected_row = node.start_point[0] - 1
    while prev is not None and prev.type in ("comment", "line_comment", "block_comment") and prev.end_point[0] == expected_row:
        text = _text(prev)
        if not text.startswith(prefixes):
            break
        lines.insert(0, text)
        expected_row = prev.start_point[0] - 1
        prev = prev.prev_sibling
    return _clean_doc("\n".join(lines)) if lines else None


def _parse_go(root: Node) -> ParsedFile:
    result = ParsedFile()
    for child in root.children:
        t = child.type
        if t == "package_clause":
            result.doc = _comment_above(child, ("//", "/*"))
        elif t == "import_declaration":
            stack = list(child.children)
            while stack:
                node = stack.pop()
                if node.type == "import_spec":
                    path = node.child_by_field_name("path")
                    if path is not None:
                        result.imports.append(_text(path).strip('"`'))
                else:
                    stack.extend(node.children)
        elif t in ("function_declaration", "method_declaration"):
            name = _text(child.child_by_field_name("name"))
            receiver = child.child_by_field_name("receiver")
            parent = None
            if receiver is not None:
                # "(s *Server)" -> "Server"
                type_names = [n for n in _walk(receiver) if n.type == "type_identifier"]
                parent = _text(type_names[0]) if type_names else None
            params = _text(child.child_by_field_name("parameters"))
            ret = _text(child.child_by_field_name("result"))
            result.symbols.append(
                Symbol(
                    name=name,
                    kind="method" if parent else "function",
                    line_start=child.start_point[0] + 1,
                    line_end=child.end_point[0] + 1,
                    parent=parent,
                    signature=(f"func {_text(receiver)} " if receiver is not None else "func ")
                    + f"{name}{params}"
                    + (f" {ret}" if ret else ""),
                    doc=_comment_above(child, ("//", "/*")),
                    complexity=cyclomatic_complexity(child, lang="go"),
                    exported=name[:1].isupper() and (parent is None or parent[:1].isupper()),
                )
            )
        elif t == "type_declaration":
            for spec in child.children:
                if spec.type != "type_spec":
                    continue
                name = _text(spec.child_by_field_name("name"))
                type_node = spec.child_by_field_name("type")
                kind_word = {"struct_type": "struct", "interface_type": "interface"}.get(type_node.type if type_node else "", "type")
                result.symbols.append(
                    Symbol(
                        name=name,
                        kind="class",
                        line_start=spec.start_point[0] + 1,
                        line_end=spec.end_point[0] + 1,
                        signature=f"type {name} {kind_word}",
                        doc=_comment_above(child, ("//", "/*")),
                        exported=name[:1].isupper(),
                    )
                )
    return result


def _walk(node: Node) -> list[Node]:
    out, stack = [], [node]
    while stack:
        current = stack.pop()
        out.append(current)
        stack.extend(reversed(current.children))
    return out


# ---------- Java ----------

_JAVA_TYPES = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "enum_declaration": "enum",
    "record_declaration": "record",
    "annotation_type_declaration": "@interface",
}


def _parse_java(root: Node) -> ParsedFile:
    result = ParsedFile()

    def is_private(decl: Node) -> bool:
        modifiers = next((c for c in decl.children if c.type == "modifiers"), None)
        return modifiers is not None and any(_text(m) == "private" for m in modifiers.children)

    def visit(node: Node, parent: str | None) -> None:
        for child in node.children:
            t = child.type
            if t == "package_declaration":
                result.doc = _comment_above(child, ("/**",))
            elif t == "import_declaration":
                parts = [c for c in child.children if c.type in ("scoped_identifier", "identifier")]
                if parts:
                    spec = _text(parts[0])
                    if any(c.type == "asterisk" for c in child.children):
                        spec += ".*"
                    result.imports.append(spec)
            elif t in _JAVA_TYPES:
                name = _text(child.child_by_field_name("name"))
                result.symbols.append(
                    Symbol(
                        name=name,
                        kind="class",
                        line_start=child.start_point[0] + 1,
                        line_end=child.end_point[0] + 1,
                        parent=parent,
                        signature=f"{_JAVA_TYPES[t]} {name}",
                        doc=_comment_above(child, ("/**",)),
                        exported=not is_private(child),
                    )
                )
                body = child.child_by_field_name("body")
                if body is not None:
                    visit(body, name)
            elif t in ("method_declaration", "constructor_declaration") and parent:
                name = _text(child.child_by_field_name("name"))
                params = _text(child.child_by_field_name("parameters"))
                ret = child.child_by_field_name("type")
                result.symbols.append(
                    Symbol(
                        name=name,
                        kind="method",
                        line_start=child.start_point[0] + 1,
                        line_end=child.end_point[0] + 1,
                        parent=parent,
                        signature=(f"{_text(ret)} " if ret is not None else "") + f"{name}{params}",
                        doc=_comment_above(child, ("/**",)),
                        complexity=cyclomatic_complexity(child.child_by_field_name("body") or child, lang="java"),
                        exported=not is_private(child),
                    )
                )
            elif t in ("enum_body", "enum_body_declarations", "class_body", "interface_body"):
                visit(child, parent)

    visit(root, None)
    return result


_PARSERS = {"python": _parse_python, "go": _parse_go, "java": _parse_java}


def parse_source(path: str, content: bytes) -> ParsedFile | None:
    grammar = grammar_for(path)
    if grammar is None:
        return None
    tree = _parser(grammar).parse(content)
    parsed = _PARSERS.get(grammar, _parse_js)(tree.root_node)
    parsed.parse_errors = tree.root_node.has_error
    return parsed
