"""Isolated test execution in Docker containers.

Repository code is untrusted. It is never executed on the application host; it only
runs inside throwaway containers with:
- no host filesystem access except a per-run scratch directory,
- all Linux capabilities dropped, no-new-privileges, non-root user,
- CPU, memory, PID and wall-clock limits,
- network access only during dependency installation; tests run with --network none,
- no environment variables or credentials passed through from the worker,
- automatic removal of containers and scratch files afterwards.

The runner requires the Docker CLI and daemon on the worker host
(CODEFORGE_SANDBOX_ENABLED=true). Without it, sandbox runs fail fast with a clear error
and results must be uploaded from CI instead.
"""

import io
import json
import logging
import shutil
import subprocess
import tarfile
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as StdET
from xml.etree.ElementTree import Element as StdElement
from xml.sax.saxutils import escape

from defusedxml import ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from app.common.config import get_settings
from app.testing_engine.reports import ReportError, coverage_counts

logger = logging.getLogger("codeforge.sandbox")
PYTHON_IMAGE = "python:3.12-slim"
NODE_IMAGE = "node:22-slim"
GO_IMAGE = "golang:1.24"
MAVEN_IMAGE = "maven:3.9-eclipse-temurin-21"
GRADLE_IMAGE = "gradle:8.10-jdk21"
GO_JUNIT_REPORT = "github.com/jstemmer/go-junit-report/v2@v2.1.0"

# The install and test phases run in separate containers whose $HOME is a throwaway tmpfs,
# so dependency caches live inside the (writable) work directory.
GO_ENV = {
    "GOPATH": "/work/.cf-go",
    "GOMODCACHE": "/work/.cf-go/mod",
    "GOCACHE": "/work/.cf-go/cache",
    "GOBIN": "/work/.cf-go/bin",
    "GOTOOLCHAIN": "local",
    "GOTMPDIR": "/work/.cf-go/tmp",  # /tmp is mounted noexec, and go test executes binaries it builds there
}
JAVA_ENV = {
    "GRADLE_USER_HOME": "/work/.cf-gradle",
    # The maven image points MAVEN_CONFIG at /root/.m2; native libraries (jansi) cannot load from the
    # noexec /tmp tmpfs, so Java's temp dir also lives in the work directory.
    "MAVEN_CONFIG": "/work/.cf-home/.m2",
    "MAVEN_OPTS": "-Duser.home=/work/.cf-home -Djava.io.tmpdir=/work/.cf-home/tmp",
    "JAVA_TOOL_OPTIONS": "-Djava.io.tmpdir=/work/.cf-home/tmp",
}
_JAVA_PREP = "mkdir -p /work/.cf-home/tmp /work/.cf-home/.m2"


def _merge_junit(pattern: str) -> str:
    """Shell snippet that concatenates per-class JUnit files (surefire/Gradle) into /out/junit.xml."""
    return (
        "{ echo '<testsuites>'; "
        f"find . -path '*/.cf-*' -prune -o -path '{pattern}' -name 'TEST-*.xml' -print | while read -r f; do "
        "sed -e '1{/^<?xml/d}' \"$f\"; done; echo '</testsuites>'; } > /out/junit.xml"
    )


def _copy_first(pattern: str, dest: str) -> str:
    return f"f=$(find . -path '*/.cf-*' -prune -o -path '{pattern}' -print | head -n 1); [ -n \"$f\" ] && cp \"$f\" {dest}"


LOG_LIMIT = 64_000


class SandboxUnavailable(RuntimeError):
    pass


@dataclass
class SandboxPlan:
    framework: str
    image: str
    install_script: str
    test_script: str
    env: dict[str, str] = field(default_factory=dict)
    subdir: str = ""  # relative to the repository root; "" is the root itself


@dataclass
class SandboxResult:
    junit_xml: bytes | None
    coverage: bytes | None
    log: str
    exit_code: int | None
    timed_out: bool
    environment: dict = field(default_factory=dict)
    coverage_percent: float | None = None


def sandbox_available() -> bool:
    if not get_settings().sandbox_enabled or shutil.which("docker") is None:
        return False
    try:
        return (
            subprocess.run(  # noqa: S603
                ["docker", "info", "--format", "{{.ServerVersion}}"],  # noqa: S607 - docker resolved from PATH by design
                capture_output=True,
                timeout=10,
                check=False,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


MAX_STACKS = 4
SEARCH_DEPTH = 2
_SKIP_DIRS = {"node_modules", "vendor", "venv", "env", "dist", "build", "target", "docs", "examples", "testdata", "fixtures"}


def detect_plans(workdir: Path) -> list[SandboxPlan]:
    """Every test setup in the repository: the root and up to two folder levels down.

    A folder that has its own setup is not searched further (a Maven/Gradle parent build runs its
    modules itself). At most MAX_STACKS setups run, in breadth-first order.
    """
    plans: list[SandboxPlan] = []
    queue: list[tuple[Path, int]] = [(workdir, 0)]
    while queue and len(plans) < MAX_STACKS:
        folder, depth = queue.pop(0)
        plan = _plan_for(folder)
        if plan is not None:
            plan.subdir = folder.relative_to(workdir).as_posix() if folder != workdir else ""
            plans.append(plan)
            continue
        if depth < SEARCH_DEPTH:
            children = sorted(
                c for c in folder.iterdir() if c.is_dir() and not c.is_symlink() and not c.name.startswith(".") and c.name not in _SKIP_DIRS
            )
            queue.extend((c, depth + 1) for c in children)
    return plans


def detect_plan(workdir: Path) -> SandboxPlan:
    """The first test setup found (see detect_plans)."""
    plans = detect_plans(workdir)
    if not plans:
        raise SandboxUnavailable("No supported test setup detected (pytest, jest, vitest, go test, Maven or Gradle)")
    return plans[0]


def _plan_for(workdir: Path) -> SandboxPlan | None:
    """How to install dependencies and run tests in one folder, from its manifests."""
    if (workdir / "package.json").exists():
        pkg = json.loads((workdir / "package.json").read_text(encoding="utf-8", errors="replace") or "{}")
        deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        install = "if [ -f package-lock.json ]; then npm ci --ignore-scripts; else npm install --ignore-scripts; fi"
        if "vitest" in deps:
            return SandboxPlan(
                "vitest", NODE_IMAGE, install, "npx vitest run --reporter=junit --outputFile=/out/junit.xml --coverage.enabled=false"
            )
        if "jest" in deps:
            install += " && npm install --no-save --ignore-scripts jest-junit"
            return SandboxPlan(
                "jest",
                NODE_IMAGE,
                install,
                "JEST_JUNIT_OUTPUT_FILE=/out/junit.xml npx jest --ci --reporters=default --reporters=jest-junit --coverage --coverageReporters=cobertura --coverageDirectory=/out/cov && cp /out/cov/cobertura-coverage.xml /out/coverage.xml || true",
            )
    if (workdir / "go.mod").exists():
        # "go mod download" exits non-zero for modules without dependencies; the test build below
        # fails properly if anything is really missing.
        # "go list -deps -test" downloads every module the tests need without running anything.
        install = f"mkdir -p /work/.cf-go/tmp && (go mod download || true) && go list -deps -test ./... >/dev/null && go install {GO_JUNIT_REPORT}"
        # Modules were fetched with network; the test phase compiles and runs offline.
        test = (
            "mkdir -p /work/.cf-go/tmp; go test -count=1 -v -coverprofile=/out/coverage.out ./... > /out/go-test.txt 2>&1; code=$?; "
            "cat /out/go-test.txt; /work/.cf-go/bin/go-junit-report -in /out/go-test.txt -out /out/junit.xml; "
            "chmod -R u+w /work/.cf-go; exit $code"  # the module cache is read-only by default
        )
        return SandboxPlan("go test", GO_IMAGE, install, test, GO_ENV)
    if (workdir / "pom.xml").exists():
        mvn = "mvn -B -ntp -Dmaven.repo.local=/work/.cf-m2"
        repo = "/work/.cf-m2"
        # Surefire downloads its test-framework provider (and a matching JUnit Platform launcher)
        # only when tests run, so fetch them explicitly while the network is still on.
        install = (
            f"{_JAVA_PREP} && {mvn} -DskipTests test && "  # reaches the test phase (downloads surefire) without running tests
            f"V=$(ls {repo}/org/apache/maven/plugins/maven-surefire-plugin | sort -V | tail -n 1) && "
            "for p in surefire-junit-platform surefire-junit4 surefire-junit47; do "
            f"{mvn} -q dependency:get -Dartifact=org.apache.maven.surefire:$p:$V >/dev/null || true; done; "
            f"for e in $(ls {repo}/org/junit/platform/junit-platform-engine 2>/dev/null); do "
            f"{mvn} -q dependency:get -Dartifact=org.junit.platform:junit-platform-launcher:$e >/dev/null || true; done; "
            f'[ -n "$V" ]'
        )
        test = (
            f"{_JAVA_PREP}; {mvn} -o test -Dmaven.test.failure.ignore=false; code=$?; "
            f"{_merge_junit('*/surefire-reports/*')}; {_copy_first('*/site/jacoco/jacoco.xml', '/out/coverage.xml')}; exit $code"
        )
        return SandboxPlan("maven", MAVEN_IMAGE, install, test, JAVA_ENV)
    if (workdir / "build.gradle").exists() or (workdir / "build.gradle.kts").exists():
        gradle = "if [ -x ./gradlew ]; then G=./gradlew; else G=gradle; fi; $G --no-daemon -q"
        # testClasses resolves only compile classpaths; the init script also resolves runtime ones
        # (e.g. junit-platform-launcher) so the offline test phase has everything.
        install = (
            f"{_JAVA_PREP}; "
            "printf '%s\n' 'allprojects { tasks.register(\"cfResolve\") { doLast { "
            "configurations.findAll { it.canBeResolved }.each { it.resolve() } } } }' > /tmp/cf-init.gradle; "
            f"{gradle} -I /tmp/cf-init.gradle testClasses cfResolve"
        )
        test = (
            f"{gradle} --offline test --continue; code=$?; "
            f"{_merge_junit('*/build/test-results/*')}; {_copy_first('*/build/reports/jacoco/*.xml', '/out/coverage.xml')}; exit $code"
        )
        return SandboxPlan("gradle", GRADLE_IMAGE, install, test, JAVA_ENV)
    python_markers = ["pyproject.toml", "setup.py", "requirements.txt", "pytest.ini", "setup.cfg", "tox.ini"]
    has_tests = any(workdir.glob("test_*.py")) or any(workdir.glob("tests/**/test_*.py"))
    if any((workdir / m).exists() for m in python_markers) or has_tests:
        install = (
            "python -m venv /work/.cf-venv && . /work/.cf-venv/bin/activate && pip install -q --upgrade pip && "
            "if [ -f requirements.txt ]; then pip install -q -r requirements.txt; fi && "
            "if [ -f requirements-dev.txt ]; then pip install -q -r requirements-dev.txt; fi && "
            "if [ -f pyproject.toml ] || [ -f setup.py ]; then pip install -q -e . || true; fi && "
            "pip install -q pytest pytest-cov"
        )
        test = ". /work/.cf-venv/bin/activate && python -m pytest -q --junitxml=/out/junit.xml --cov=. --cov-report=xml:/out/coverage.xml -p no:cacheprovider"
        venv = "/work/.cf-venv-$CF_STACK"  # one virtualenv per stack, outside the measured sources' cache
        return SandboxPlan("pytest", PYTHON_IMAGE, install.replace("/work/.cf-venv", venv), test.replace("/work/.cf-venv", venv))
    return None


def _docker_args(
    name: str,
    image: str,
    workdir: Path,
    outdir: Path,
    network: bool,
    script: str,
    env: dict[str, str] | None = None,
    subdir: str = "",
) -> list[str]:
    settings = get_settings()
    extra_env = [arg for key, value in (env or {}).items() for arg in ("-e", f"{key}={value}")]
    return [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--network",
        "bridge" if network else "none",
        "--memory",
        settings.sandbox_memory,
        "--memory-swap",
        settings.sandbox_memory,
        "--cpus",
        settings.sandbox_cpus,
        "--pids-limit",
        "512",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--user",
        "1000:1000",
        "--read-only",
        "--tmpfs",
        "/tmp:rw,size=512m",  # noqa: S108 - tmpfs inside the container, not a host path
        "-e",
        "HOME=/tmp",
        "-e",
        "CI=true",
        "-e",
        "PIP_DISABLE_PIP_VERSION_CHECK=1",
        "-e",
        "npm_config_cache=/tmp/.npm",
        *extra_env,
        "-v",
        f"{workdir}:/work:rw",
        "-v",
        f"{outdir}:/out:rw",
        "-w",
        f"/work/{subdir}".rstrip("/"),
        image,
        "sh",
        "-c",
        # Files the container creates must stay deletable by the worker's own (different) user.
        f"umask 0000; {script}",
    ]


def _run(args: list[str], name: str, timeout: int) -> tuple[int | None, str, bool]:
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603
        return proc.returncode, (proc.stdout + proc.stderr), False
    except subprocess.TimeoutExpired as exc:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30, check=False)  # noqa: S603, S607
        parts = [p.decode(errors="replace") if isinstance(p, bytes) else (p or "") for p in (exc.stdout, exc.stderr)]
        return None, "".join(parts), True


def _stack_label(plan: SandboxPlan) -> str:
    return f"{plan.framework} in {plan.subdir or '(root)'}"


def _install_failure_suite(plan: SandboxPlan, reason: str) -> bytes:
    """A JUnit suite with one error case, so a stack that could not run is visible in the results."""
    label = escape(_stack_label(plan), {'"': "&quot;"})
    return (
        f'<testsuite name="sandbox: {label}" tests="1" errors="1">'
        f'<testcase classname="codeforge.sandbox" name="{label}"><error message="{escape(reason, {chr(34): "&quot;"})}">'
        f"{escape(reason)}</error></testcase></testsuite>"
    ).encode()


def _combine_junit(parts: list[tuple[SandboxPlan, bytes]]) -> bytes:
    """Merge per-stack JUnit documents into one <testsuites>; suite names get the stack's folder."""
    combined = StdElement("testsuites")
    for plan, data in parts:
        try:
            root = DefusedET.fromstring(data)
        except (DefusedET.ParseError, DefusedXmlException):
            combined.append(DefusedET.fromstring(_install_failure_suite(plan, "Tests produced an unreadable JUnit report")))
            continue
        suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
        for suite in suites:
            if plan.subdir:
                suite.set("name", f"{plan.subdir}: {suite.get('name', '')}")
            # Nested suites are flattened by iter(); drop children suites so cases are not counted twice.
            for child in [c for c in suite if c.tag == "testsuite"]:
                suite.remove(child)
            combined.append(suite)
    return StdET.tostring(combined, encoding="utf-8")


def _combine_coverage(parts: list[tuple[SandboxPlan, bytes]]) -> tuple[float | None, list[str]]:
    """Weighted coverage across stacks from their line counts. Returns (percent, notes)."""
    covered = total = 0
    notes: list[str] = []
    for plan, data in parts:
        try:
            c, t, pct = coverage_counts(data)
        except ReportError as exc:
            notes.append(f"{_stack_label(plan)}: coverage ignored ({exc})")
            continue
        if c is None or t is None:
            if len(parts) == 1:
                return pct, notes
            notes.append(f"{_stack_label(plan)}: coverage report has a rate but no line counts, so it cannot be combined")
            continue
        covered, total = covered + c, total + t
    return (round(100 * covered / total, 2) if total else None), notes


def run_in_sandbox(archive: bytes) -> SandboxResult:
    if not sandbox_available():
        raise SandboxUnavailable(
            "Sandboxed execution is not available on this server (Docker disabled or missing). Upload JUnit results from CI instead."
        )
    settings = get_settings()
    with tempfile.TemporaryDirectory(prefix="codeforge-run-", ignore_cleanup_errors=True) as tmp:
        root = Path(tmp)
        src = root / "src"
        src.mkdir()
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
            # The "data" filter rejects absolute paths, "..", links outside the tree and device files.
            tar.extractall(src, filter="data")
        entries = list(src.iterdir())
        workdir = entries[0] if len(entries) == 1 and entries[0].is_dir() else src
        plans = detect_plans(workdir)
        if not plans:
            raise SandboxUnavailable("No supported test setup detected (pytest, jest, vitest, go test, Maven or Gradle)")
        for path in [workdir, *workdir.rglob("*")]:
            try:
                path.chmod(0o777 if path.is_dir() else 0o666)
            except OSError:
                pass

        run_id = uuid.uuid4().hex[:12]
        budget = settings.sandbox_timeout_seconds
        per_stack = max(budget // len(plans), 60)
        log_parts: list[str] = []
        junit_parts: list[tuple[SandboxPlan, bytes]] = []
        coverage_parts: list[tuple[SandboxPlan, bytes]] = []
        stacks: list[dict] = []
        any_timeout = False
        worst_code: int | None = 0
        for index, plan in enumerate(plans):
            out = root / f"out{index}"
            out.mkdir()
            out.chmod(0o777)
            env = {**plan.env, "CF_STACK": str(index)}
            label = _stack_label(plan)
            log_parts.append(f"$ [{index + 1}/{len(plans)}] {label} image={plan.image}")
            name = f"cf-install-{run_id}-{index}"
            code, install_log, timed_out = _run(
                _docker_args(name, plan.image, workdir, out, True, plan.install_script, env, plan.subdir), name, per_stack // 2
            )
            log_parts += ["--- install (network enabled) ---", install_log[-LOG_LIMIT // (2 * len(plans)) :]]
            stack = {"folder": plan.subdir or ".", "framework": plan.framework, "image": plan.image}
            if timed_out or code != 0:
                reason = f"Dependency installation {'timed out' if timed_out else f'failed with exit code {code}'}"
                log_parts.append(reason)
                junit_parts.append((plan, _install_failure_suite(plan, reason)))
                stacks.append({**stack, "phase": "install", "exit_code": code, "timed_out": timed_out})
                any_timeout = any_timeout or timed_out
                worst_code = code if code is None or worst_code is None else max(worst_code, code)
                continue
            name = f"cf-test-{run_id}-{index}"
            code, test_log, timed_out = _run(
                _docker_args(name, plan.image, workdir, out, False, plan.test_script, env, plan.subdir), name, per_stack // 2
            )
            log_parts += ["--- tests (network disabled) ---", test_log[-LOG_LIMIT // (2 * len(plans)) :]]
            any_timeout = any_timeout or timed_out
            worst_code = code if code is None or worst_code is None else max(worst_code, code)
            junit = out / "junit.xml"
            if junit.exists() and junit.stat().st_size > 0:
                junit_parts.append((plan, junit.read_bytes()))
            else:
                reason = "Tests did not produce a JUnit report" + (" (timed out)" if timed_out else f" (exit code {code})")
                junit_parts.append((plan, _install_failure_suite(plan, reason)))
            for candidate in ("coverage.xml", "coverage.out"):
                if (out / candidate).exists() and (out / candidate).stat().st_size > 0:
                    coverage_parts.append((plan, (out / candidate).read_bytes()))
                    break
            stacks.append({**stack, "phase": "tests", "exit_code": code, "timed_out": timed_out})

        coverage_percent, coverage_notes = _combine_coverage(coverage_parts) if coverage_parts else (None, [])
        if coverage_parts and len(coverage_parts) < len(plans):
            coverage_notes.append("coverage covers: " + ", ".join(_stack_label(p) for p, _ in coverage_parts))
        produced = any(stack["phase"] == "tests" for stack in stacks)
        env_out = {
            "image": ", ".join(dict.fromkeys(p.image for p in plans)),
            "framework": ", ".join(p.framework for p in plans),
            "stacks": stacks,
            "memory": settings.sandbox_memory,
            "cpus": settings.sandbox_cpus,
            "timeout_seconds": budget,
            "network_during_tests": "none",
            "install_command": " | ".join(p.install_script for p in plans),
            "test_command": " | ".join(p.test_script for p in plans),
        }
        if coverage_notes:
            env_out["coverage_notes"] = coverage_notes
        if not produced:
            env_out["phase"] = "install"
        return SandboxResult(
            junit_xml=_combine_junit(junit_parts) if produced else None,
            coverage=None,
            log="\n".join(log_parts)[-LOG_LIMIT:],
            exit_code=worst_code,
            timed_out=any_timeout,
            environment=env_out,
            coverage_percent=coverage_percent,
        )
