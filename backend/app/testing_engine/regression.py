"""Baseline-vs-change comparison of two test runs."""

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

FAILING = {"failed", "error"}


@dataclass
class CaseView:
    test_id: str
    status: str
    file: str | None = None
    classname: str | None = None
    message: str | None = None
    details: str | None = None


@dataclass
class ChangedFileView:
    path: str
    additions: int = 0
    deletions: int = 0


def _stem_tokens(path: str) -> set[str]:
    stem = PurePosixPath(path).stem.lower()
    stem = re.sub(r"^(test_|tests?_)|(_test|\.test|\.spec)$", "", stem)
    return {t for t in re.split(r"[^a-z0-9]+", stem) if len(t) >= 3}


def related_changes(case: CaseView, changed: list[ChangedFileView]) -> list[dict]:
    """Explain which changed files could relate to a failing test, with the reason for each."""
    haystack = " ".join(filter(None, [case.test_id, case.file, case.classname, case.message, case.details])).replace("\\", "/")
    haystack_lower = haystack.lower()
    out = []
    for cf in changed:
        reasons = []
        if cf.path in haystack or PurePosixPath(cf.path).name in haystack:
            reasons.append("file appears in the failure output/traceback")
        module = cf.path.rsplit(".", 1)[0].replace("/", ".")
        if len(module) > 3 and module.lower() in haystack_lower:
            reasons.append(f"module `{module}` appears in the failure output")
        if case.file and PurePosixPath(case.file).as_posix().endswith(cf.path):
            reasons.append("the failing test's own file was modified")
        overlap = _stem_tokens(cf.path) & set(re.split(r"[^a-z0-9]+", haystack_lower))
        if overlap and not reasons:
            reasons.append("name overlap: " + ", ".join(sorted(overlap)))
        if reasons:
            out.append({"path": cf.path, "reasons": reasons})
    return out


def compare_runs(base: list[CaseView], head: list[CaseView], changed: list[ChangedFileView] | None = None) -> dict:
    base_map = {c.test_id: c for c in base}
    head_map = {c.test_id: c for c in head}
    newly_failing, still_failing, fixed = [], [], []
    for test_id, h in head_map.items():
        b = base_map.get(test_id)
        if h.status in FAILING:
            entry = {
                "test_id": test_id,
                "status": h.status,
                "message": (h.message or "")[:500] or None,
                "base_status": b.status if b else None,
            }
            if b is None or b.status == "passed":
                newly_failing.append(entry)
            elif b.status in FAILING:
                still_failing.append(entry)
            else:  # skipped in base: can't tell whether it regressed
                entry["note"] = "skipped in baseline"
                newly_failing.append(entry)
        elif h.status == "passed" and b is not None and b.status in FAILING:
            fixed.append({"test_id": test_id})
    added = sorted(set(head_map) - set(base_map))
    removed = sorted(set(base_map) - set(head_map))
    related = {}
    if changed:
        for entry in newly_failing:
            links = related_changes(head_map[entry["test_id"]], changed)
            if links:
                related[entry["test_id"]] = links
    notes = []
    if removed:
        notes.append(f"{len(removed)} test(s) present in the baseline are missing from the new run; removed tests can hide regressions.")
    skipped_head = sum(1 for c in head if c.status == "skipped")
    if skipped_head:
        notes.append(f"{skipped_head} test(s) were skipped in the new run and provide no evidence either way.")
    if newly_failing:
        verdict = "regressions_found"
    elif not head:
        verdict = "inconclusive"
        notes.append("The new run contains no test results.")
    else:
        verdict = "no_regressions_detected"
        notes.append("No test that passed in the baseline fails now. This covers only behavior exercised by these tests.")
    return {
        "newly_failing": newly_failing,
        "still_failing": still_failing,
        "fixed": fixed,
        "added_tests": added,
        "removed_tests": removed,
        "related_changes": related,
        "verdict": verdict,
        "notes": notes,
    }
