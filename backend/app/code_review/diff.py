"""Unified diff parsing (GitHub `patch` fields)."""

import re
from dataclasses import dataclass

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class DiffLine:
    kind: str  # "add" | "del" | "ctx"
    old_line: int | None
    new_line: int | None
    text: str


def parse_patch(patch: str | None) -> list[DiffLine]:
    if not patch:
        return []
    lines: list[DiffLine] = []
    old = new = 0
    for raw in patch.splitlines():
        match = HUNK_RE.match(raw)
        if match:
            old, new = int(match.group(1)), int(match.group(3))
            continue
        if raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        if raw.startswith("+"):
            lines.append(DiffLine("add", None, new, raw[1:]))
            new += 1
        elif raw.startswith("-"):
            lines.append(DiffLine("del", old, None, raw[1:]))
            old += 1
        else:
            lines.append(DiffLine("ctx", old, new, raw[1:] if raw.startswith(" ") else raw))
            old += 1
            new += 1
    return lines


def added_lines(patch: str | None) -> list[tuple[int, str]]:
    return [(d.new_line, d.text) for d in parse_patch(patch) if d.kind == "add" and d.new_line is not None]
