"""End-to-end sandbox runs for each supported stack. Needs Docker; run with `pytest -m docker`.

Each sample project has one passing and one failing test, so a correct run reports 2 tests, 1 failure.
"""

import io
import shutil
import tarfile

import pytest

from app.common.config import get_settings
from app.testing_engine.reports import parse_junit
from app.testing_engine.sandbox import run_in_sandbox

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(shutil.which("docker") is None, reason="Docker is not installed"),
]

JUNIT5 = "5.10.2"

PROJECTS = {
    "go": {
        "go.mod": "module example.com/calc\n\ngo 1.22\n",
        "calc.go": "package calc\n\nfunc Add(a, b int) int { return a + b }\n",
        "calc_test.go": (
            'package calc\n\nimport "testing"\n\n'
            'func TestAdd(t *testing.T) { if Add(1, 2) != 3 { t.Fatal("bad") } }\n\n'
            'func TestBroken(t *testing.T) { if Add(1, 1) != 3 { t.Errorf("expected 3, got %d", Add(1, 1)) } }\n'
        ),
    },
    "maven": {
        "pom.xml": f"""<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.example</groupId><artifactId>calc</artifactId><version>1.0</version>
  <properties><maven.compiler.release>21</maven.compiler.release><project.build.sourceEncoding>UTF-8</project.build.sourceEncoding></properties>
  <dependencies>
    <dependency><groupId>org.junit.jupiter</groupId><artifactId>junit-jupiter</artifactId><version>{JUNIT5}</version><scope>test</scope></dependency>
  </dependencies>
  <build><plugins>
    <plugin><groupId>org.apache.maven.plugins</groupId><artifactId>maven-surefire-plugin</artifactId><version>3.2.5</version></plugin>
  </plugins></build>
</project>
""",
        "src/main/java/com/example/Calc.java": "package com.example;\npublic class Calc { public static int add(int a, int b) { return a + b; } }\n",
        "src/test/java/com/example/CalcTest.java": (
            "package com.example;\nimport static org.junit.jupiter.api.Assertions.assertEquals;\nimport org.junit.jupiter.api.Test;\n"
            "class CalcTest {\n  @Test void adds() { assertEquals(3, Calc.add(1, 2)); }\n"
            "  @Test void broken() { assertEquals(3, Calc.add(1, 1)); }\n}\n"
        ),
    },
    "gradle": {
        "settings.gradle": "rootProject.name = 'calc'\n",
        "build.gradle": (
            "plugins { id 'java' }\nrepositories { mavenCentral() }\n"
            f"dependencies {{\n  testImplementation 'org.junit.jupiter:junit-jupiter:{JUNIT5}'\n"
            "  testRuntimeOnly 'org.junit.platform:junit-platform-launcher'\n}\n"
            "test { useJUnitPlatform() }\n"
        ),
        "src/main/java/com/example/Calc.java": "package com.example;\npublic class Calc { public static int add(int a, int b) { return a + b; } }\n",
        "src/test/java/com/example/CalcTest.java": (
            "package com.example;\nimport static org.junit.jupiter.api.Assertions.assertEquals;\nimport org.junit.jupiter.api.Test;\n"
            "class CalcTest {\n  @Test void adds() { assertEquals(3, Calc.add(1, 2)); }\n"
            "  @Test void broken() { assertEquals(3, Calc.add(1, 1)); }\n}\n"
        ),
    },
}


def _tarball(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, content in files.items():
            data = content.encode()
            info = tarfile.TarInfo(f"sample-abc123/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def sandbox_on(monkeypatch):
    monkeypatch.setenv("CODEFORGE_SANDBOX_ENABLED", "true")
    monkeypatch.setenv("CODEFORGE_SANDBOX_TIMEOUT_SECONDS", "900")
    monkeypatch.setenv("CODEFORGE_SANDBOX_MEMORY", "2g")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.parametrize("stack", ["go", "maven", "gradle"])
def test_stack_runs_offline_and_reports_junit(stack, sandbox_on):
    result = run_in_sandbox(_tarball(PROJECTS[stack]))
    assert result.junit_xml is not None, result.log[-4000:]
    counts = parse_junit(result.junit_xml).counts
    assert (counts["total"], counts["failed"] + counts["error"]) == (2, 1), result.log[-4000:]
    assert result.environment["network_during_tests"] == "none"
    assert not result.timed_out


def test_go_coverage_is_collected(sandbox_on):
    result = run_in_sandbox(_tarball(PROJECTS["go"]))
    assert result.coverage_percent == 100.0, result.log[-3000:]  # Add() runs in both tests


def test_monorepo_runs_every_stack(sandbox_on):
    files = {f"services/calc/{k}": v for k, v in PROJECTS["go"].items()}
    files |= {f"app/{k}": v for k, v in PROJECTS["gradle"].items()}
    files["README.md"] = "two stacks\n"
    result = run_in_sandbox(_tarball(files))
    assert result.junit_xml is not None, result.log[-4000:]
    counts = parse_junit(result.junit_xml).counts
    assert (counts["total"], counts["failed"] + counts["error"]) == (4, 2), result.log[-4000:]
    assert [s["folder"] for s in result.environment["stacks"]] == ["app", "services/calc"]
    assert result.coverage_percent == 100.0  # only the Go stack reports coverage
    assert any("coverage covers" in n for n in result.environment["coverage_notes"])
    assert b"services/calc: " in result.junit_xml and b"app: " in result.junit_xml
