"""Parsing of JUnit XML test reports and coverage reports (Cobertura XML, LCOV).

Uses defusedxml so uploaded XML cannot trigger entity-expansion or external-entity attacks.
"""

import re
from dataclasses import dataclass, field

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

MAX_DETAIL_CHARS = 20_000


class ReportError(ValueError):
    pass


@dataclass
class ParsedCase:
    test_id: str
    name: str
    classname: str | None
    file: str | None
    status: str  # passed | failed | error | skipped
    duration_seconds: float | None
    message: str | None
    details: str | None


@dataclass
class ParsedReport:
    cases: list[ParsedCase] = field(default_factory=list)
    duration_seconds: float | None = None
    framework: str | None = None

    @property
    def counts(self) -> dict[str, int]:
        out = {"total": len(self.cases), "passed": 0, "failed": 0, "error": 0, "skipped": 0}
        for c in self.cases:
            out[c.status] += 1
        return out


def _float(value: str | None) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except ValueError:
        return None


def parse_junit(xml_bytes: bytes) -> ParsedReport:
    try:
        root = ElementTree.fromstring(xml_bytes)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise ReportError(f"Not a valid JUnit XML file: {exc}") from exc
    if root.tag not in ("testsuites", "testsuite"):
        raise ReportError("JUnit XML must have a <testsuites> or <testsuite> root element")
    report = ParsedReport(duration_seconds=_float(root.get("time")))
    suites = [root] if root.tag == "testsuite" else root.iter("testsuite")
    seen: dict[str, int] = {}
    total_time = 0.0
    for suite in suites:
        name_hint = (suite.get("name") or "").lower()
        if report.framework is None:
            if "pytest" in name_hint:
                report.framework = "pytest"
            elif "jest" in name_hint or "vitest" in name_hint:
                report.framework = name_hint.split()[0]
        total_time += _float(suite.get("time")) or 0.0
        for case in suite.iter("testcase"):
            name = case.get("name") or "<unnamed>"
            classname = case.get("classname") or suite.get("name")
            test_id = f"{classname}::{name}" if classname else name
            # Keep ids unique if a report repeats a name (parametrized edge cases)
            if test_id in seen:
                seen[test_id] += 1
                test_id = f"{test_id}#{seen[test_id]}"
            else:
                seen[test_id] = 1
            status, message, details = "passed", None, None
            for tag, mapped in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
                el = case.find(tag)
                if el is not None:
                    status = mapped
                    message = (el.get("message") or "").strip() or None
                    details = (el.text or "").strip()[:MAX_DETAIL_CHARS] or None
                    break
            if details is None:
                out = case.find("system-out")
                err = case.find("system-err")
                text = "\n".join(x.text or "" for x in (out, err) if x is not None).strip()
                details = text[:MAX_DETAIL_CHARS] or None
            report.cases.append(
                ParsedCase(
                    test_id=test_id[:1000],
                    name=name[:500],
                    classname=(classname or "")[:500] or None,
                    file=case.get("file"),
                    status=status,
                    duration_seconds=_float(case.get("time")),
                    message=message[:5000] if message else None,
                    details=details,
                )
            )
    if report.duration_seconds is None and total_time:
        report.duration_seconds = round(total_time, 3)
    return report


_GO_BLOCK = re.compile(r"^(.+):(\d+)\.(\d+),(\d+)\.(\d+) (\d+) (\d+)$")


def coverage_counts(data: bytes) -> tuple[int | None, int | None, float]:
    """Return (covered, total, percent) from Cobertura XML, JaCoCo XML, LCOV or a Go cover profile.

    Counts are lines (statements for Go). They are None when a Cobertura report only has a rate,
    in which case the report cannot be combined with others.
    """
    text_start = data[:200].lstrip()
    if text_start.startswith(b"<"):
        try:
            root = ElementTree.fromstring(data)
        except (ElementTree.ParseError, DefusedXmlException) as exc:
            raise ReportError(f"Invalid coverage XML: {exc}") from exc
        rate = _float(root.get("line-rate"))
        if rate is not None:
            covered, valid = root.get("lines-covered"), root.get("lines-valid")
            if covered is not None and valid is not None and covered.isdigit() and valid.isdigit():
                return int(covered), int(valid), round(rate * 100, 2)
            return None, None, round(rate * 100, 2)
        # JaCoCo: <counter type="LINE" missed=".." covered=".."/> at report level
        for counter in root.findall("counter"):
            if counter.get("type") == "LINE":
                covered, missed = int(counter.get("covered", 0)), int(counter.get("missed", 0))
                if covered + missed == 0:
                    raise ReportError("Coverage report has no lines")
                return covered, covered + missed, round(100 * covered / (covered + missed), 2)
        raise ReportError("Coverage XML has no line-rate (Cobertura) or LINE counter (JaCoCo)")
    text = data.decode("utf-8", errors="replace")
    if text.lstrip().startswith("mode:"):
        return _go_profile(text)
    found = hit = 0
    for line in text.splitlines():
        if line.startswith("LF:"):
            found += int(line[3:] or 0)
        elif line.startswith("LH:"):
            hit += int(line[3:] or 0)
    if found == 0:
        raise ReportError("Unrecognized coverage format (expected Cobertura XML, JaCoCo XML, LCOV or a Go cover profile)")
    return hit, found, round(100 * hit / found, 2)


def _go_profile(text: str) -> tuple[int, int, float]:
    """Statement coverage from `go test -coverprofile`, matching `go tool cover -func` totals."""
    blocks: dict[tuple[str, str, str, str, str], tuple[int, int]] = {}
    for line in text.splitlines()[1:]:
        match = _GO_BLOCK.match(line.strip())
        if not match:
            continue
        key = match.group(1, 2, 3, 4, 5)
        statements, count = int(match.group(6)), int(match.group(7))
        previous = blocks.get(key)
        # The same block appears once per test binary that covers the package; keep the highest count.
        blocks[key] = (statements, max(count, previous[1] if previous else 0))
    total = sum(st for st, _ in blocks.values())
    if total == 0:
        raise ReportError("Go cover profile has no statements")
    covered = sum(st for st, count in blocks.values() if count > 0)
    return covered, total, round(100 * covered / total, 2)


def parse_coverage(data: bytes) -> float | None:
    """Return line coverage percent from Cobertura XML, JaCoCo XML, LCOV or a Go cover profile."""
    return coverage_counts(data)[2]
