import pytest

from app.testing_engine.regression import CaseView, ChangedFileView, compare_runs
from app.testing_engine.reports import ReportError, parse_coverage, parse_junit
from app.testing_engine.sandbox import detect_plan

JUNIT_BASE = b"""<?xml version="1.0"?>
<testsuites><testsuite name="pytest" tests="4" time="1.5">
  <testcase classname="tests.test_users" name="test_get_user" time="0.1"/>
  <testcase classname="tests.test_users" name="test_list_users" time="0.1"/>
  <testcase classname="tests.test_db" name="test_flaky_old" time="0.1"><failure message="assert 1 == 2">E assert 1 == 2</failure></testcase>
  <testcase classname="tests.test_db" name="test_skip" time="0"><skipped message="no db"/></testcase>
</testsuite></testsuites>"""

JUNIT_HEAD = b"""<?xml version="1.0"?>
<testsuite name="pytest" tests="5" time="1.7">
  <testcase classname="tests.test_users" name="test_get_user" time="0.1"><failure message="KeyError: 'id'">Traceback (most recent call last):
  File "/work/app/users.py", line 7, in get_user
    return db.query_user(uid)['id']
KeyError: 'id'</failure></testcase>
  <testcase classname="tests.test_users" name="test_list_users" time="0.1"><error message="TypeError: bad">E TypeError: bad</error></testcase>
  <testcase classname="tests.test_db" name="test_flaky_old" time="0.1"><failure message="assert 1 == 2">E assert 1 == 2</failure></testcase>
  <testcase classname="tests.test_db" name="test_skip" time="0"><skipped/></testcase>
  <testcase classname="tests.test_new" name="test_added" time="0.1"/>
</testsuite>"""


def test_parse_junit_counts_and_details():
    report = parse_junit(JUNIT_HEAD)
    assert report.counts == {"total": 5, "passed": 1, "failed": 2, "error": 1, "skipped": 1}
    case = report.cases[0]
    assert case.test_id == "tests.test_users::test_get_user" and case.message == "KeyError: 'id'"
    assert "users.py" in case.details
    assert report.framework == "pytest"


def test_parse_junit_rejects_bad_input():
    with pytest.raises(ReportError):
        parse_junit(b"not xml")
    with pytest.raises(ReportError):
        parse_junit(b"<html></html>")
    bomb = b"""<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;">]><testsuite><testcase name="&lol2;"/></testsuite>"""
    with pytest.raises(ReportError):
        parse_junit(bomb)


def test_parse_coverage_formats():
    assert parse_coverage(b'<?xml version="1.0"?><coverage line-rate="0.8123"></coverage>') == 81.23
    assert parse_coverage(b'<report name="x"><counter type="LINE" missed="25" covered="75"/></report>') == 75.0
    assert parse_coverage(b"SF:a.py\nLF:10\nLH:4\nend_of_record\nSF:b.py\nLF:10\nLH:6\nend_of_record\n") == 50.0
    with pytest.raises(ReportError):
        parse_coverage(b"garbage")


def test_compare_runs_distinguishes_new_and_preexisting_failures():
    base = [CaseView(c.test_id, c.status) for c in parse_junit(JUNIT_BASE).cases]
    head_cases = parse_junit(JUNIT_HEAD).cases
    head = [CaseView(c.test_id, c.status, c.file, c.classname, c.message, c.details) for c in head_cases]
    result = compare_runs(base, head, [ChangedFileView("app/users.py", 3, 1), ChangedFileView("docs/readme.md")])
    assert {e["test_id"] for e in result["newly_failing"]} == {"tests.test_users::test_get_user", "tests.test_users::test_list_users"}
    assert [e["test_id"] for e in result["still_failing"]] == ["tests.test_db::test_flaky_old"]
    assert result["added_tests"] == ["tests.test_new::test_added"]
    assert result["verdict"] == "regressions_found"
    related = result["related_changes"]["tests.test_users::test_get_user"]
    assert related[0]["path"] == "app/users.py" and "traceback" in related[0]["reasons"][0]


def test_compare_runs_no_regression_and_removed_tests():
    base = [CaseView("a", "passed"), CaseView("b", "failed"), CaseView("c", "passed")]
    head = [CaseView("a", "passed"), CaseView("b", "passed")]
    result = compare_runs(base, head)
    assert result["verdict"] == "no_regressions_detected"
    assert result["fixed"] == [{"test_id": "b"}] and result["removed_tests"] == ["c"]
    assert any("removed tests can hide regressions" in n for n in result["notes"])
    assert compare_runs(base, [])["verdict"] == "inconclusive"


def test_sandbox_plan_detection(tmp_path):
    (tmp_path / "requirements.txt").write_text("pytest\n")
    plan = detect_plan(tmp_path)
    assert plan.framework == "pytest" and "--network" not in plan.test_script and "--junitxml=/out/junit.xml" in plan.test_script
    js = tmp_path / "js"
    js.mkdir()
    (js / "package.json").write_text('{"devDependencies": {"vitest": "1"}}')
    assert detect_plan(js).framework == "vitest"


def _upload(api, repo_id, xml, ref, pr_id=None, coverage=None):
    files = {"junit": ("junit.xml", xml, "application/xml")}
    if coverage:
        files["coverage"] = ("coverage.xml", coverage, "application/xml")
    data = {"ref": ref}
    if pr_id:
        data["pull_request_id"] = str(pr_id)
    return api.post(f"/api/repositories/{repo_id}/test-runs/upload", files=files, data=data)


def test_upload_and_regression_api(api, fake_github):
    repo = api.post("/api/repositories", json={"full_name": "acme/sample"}).json()
    pr = api.post(f"/api/repositories/{repo['id']}/pulls", json={"number": 7, "start_review": False}).json()
    base = _upload(api, repo["id"], JUNIT_BASE, "main", coverage=b'<coverage line-rate="0.9"/>')
    assert base.status_code == 201 and base.json()["coverage_percent"] == 90.0
    head = _upload(api, repo["id"], JUNIT_HEAD, "feature", pr["id"])
    assert head.json()["failed"] == 2 and head.json()["errors"] == 1
    bad = _upload(api, repo["id"], b"<nope/>", "x")
    assert bad.status_code == 422

    detail = api.get(f"/api/test-runs/{head.json()['id']}").json()
    assert len(detail["cases"]) == 5

    report = api.post(
        f"/api/repositories/{repo['id']}/regressions", json={"base_run_id": base.json()["id"], "head_run_id": head.json()["id"]}
    )
    assert report.status_code == 201
    body = report.json()
    assert body["verdict"] == "regressions_found" and len(body["newly_failing"]) == 2 and body["pull_request_id"] == pr["id"]
    assert "app/users.py" in str(body["related_changes"])

    history = api.get(f"/api/repositories/{repo['id']}/test-history", params={"test_id": "tests.test_users::test_get_user"}).json()
    assert [h["status"] for h in history["history"]] == ["failed", "passed"]

    # Sandbox is disabled in this environment: the API must say so instead of pretending.
    assert api.post(f"/api/repositories/{repo['id']}/test-runs", json={"ref": "main"}).status_code == 503
    assert api.get("/api/testing/capabilities").json()["sandbox"] is False


def test_sandbox_plans_for_go_maven_and_gradle(tmp_path):
    go = tmp_path / "go"
    go.mkdir()
    (go / "go.mod").write_text("module example.com/x\n")
    plan = detect_plan(go)
    assert plan.framework == "go test" and plan.image.startswith("golang:")
    assert plan.env["GOMODCACHE"].startswith("/work/") and plan.env["GOTOOLCHAIN"] == "local"
    assert "go-junit-report" in plan.install_script and "/out/junit.xml" in plan.test_script

    mvn = tmp_path / "mvn"
    mvn.mkdir()
    (mvn / "pom.xml").write_text("<project/>")
    plan = detect_plan(mvn)
    assert plan.framework == "maven" and " -o test" in plan.test_script and "-o " not in plan.install_script
    assert "surefire-reports" in plan.test_script and "jacoco.xml" in plan.test_script

    gradle = tmp_path / "gradle"
    gradle.mkdir()
    (gradle / "build.gradle.kts").write_text("plugins { java }")
    plan = detect_plan(gradle)
    assert plan.framework == "gradle" and "--offline test" in plan.test_script and plan.env["GRADLE_USER_HOME"].startswith("/work/")


def test_junit_merge_snippet_produces_parseable_report(tmp_path):
    """Run the shell snippet that merges surefire files and parse the result."""
    import shutil
    import subprocess

    import pytest

    from app.testing_engine.reports import parse_junit
    from app.testing_engine.sandbox import _merge_junit

    sh = shutil.which("sh") or shutil.which("bash")
    if sh is None:
        pytest.skip("no POSIX shell available")
    reports = tmp_path / "work" / "target" / "surefire-reports"
    reports.mkdir(parents=True)
    out = tmp_path / "out"
    out.mkdir()
    (reports / "TEST-a.ATest.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<testsuite name="a.ATest" tests="2"><testcase classname="a.ATest" name="ok"/>'
        '<testcase classname="a.ATest" name="bad"><failure message="boom">trace</failure></testcase></testsuite>\n'
    )
    (reports / "TEST-a.BTest.xml").write_text(
        '<?xml version="1.0"?>\n<testsuite name="a.BTest" tests="1"><testcase classname="a.BTest" name="ok"/></testsuite>\n'
    )
    (reports / "a.ATest.txt").write_text("not xml")
    script = _merge_junit("*/surefire-reports/*").replace("/out/", out.as_posix() + "/")
    subprocess.run([sh, "-c", script], cwd=tmp_path / "work", check=True)  # noqa: S603
    parsed = parse_junit((out / "junit.xml").read_bytes())
    assert (parsed.counts["total"], parsed.counts["failed"]) == (3, 1)


GO_PROFILE = b"""mode: set
example.com/calc/calc.go:3.33,3.50 1 1
example.com/calc/calc.go:5.30,7.2 2 0
example.com/calc/calc.go:5.30,7.2 2 1
example.com/calc/other.go:3.20,5.2 3 0
"""


def test_go_cover_profile_counts_statements():
    from app.testing_engine.reports import coverage_counts, parse_coverage

    # The 2-statement block appears twice (two test binaries); one run covered it.
    assert coverage_counts(GO_PROFILE) == (3, 6, 50.0)
    assert parse_coverage(GO_PROFILE) == 50.0
    import pytest

    from app.testing_engine.reports import ReportError

    with pytest.raises(ReportError):
        coverage_counts(b"mode: set\n")


def test_go_profile_upload_sets_coverage(make_api, fake_github):
    api, _ = make_api()
    repo_id = api.post("/api/repositories", json={"full_name": "acme/sample"}).json()["id"]
    run = _upload(api, repo_id, JUNIT_BASE, "main", coverage=GO_PROFILE).json()
    assert run["coverage_percent"] == 50.0


def test_monorepo_detects_each_stack(tmp_path):
    from app.testing_engine.sandbox import detect_plans

    (tmp_path / "README.md").write_text("x")
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "pyproject.toml").write_text("[project]\nname='x'\n")
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package.json").write_text('{"devDependencies": {"vitest": "1"}}')
    (tmp_path / "services" / "api").mkdir(parents=True)
    (tmp_path / "services" / "api" / "go.mod").write_text("module x\n")
    (tmp_path / "web" / "node_modules" / "dep").mkdir(parents=True)
    (tmp_path / "web" / "node_modules" / "dep" / "package.json").write_text('{"devDependencies": {"jest": "1"}}')
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "requirements.txt").write_text("mkdocs\n")
    plans = detect_plans(tmp_path)
    assert [(p.framework, p.subdir) for p in plans] == [("pytest", "backend"), ("vitest", "web"), ("go test", "services/api")]
    assert "$CF_STACK" in plans[0].install_script  # separate virtualenv per stack

    # A root-level setup is used alone when sub-folders belong to it (e.g. Maven modules).
    (tmp_path / "pom.xml").write_text("<project/>")
    assert [p.framework for p in detect_plans(tmp_path)] == ["maven"]


def test_results_from_several_stacks_are_combined():
    from app.testing_engine.reports import parse_junit
    from app.testing_engine.sandbox import SandboxPlan, _combine_coverage, _combine_junit, _install_failure_suite

    py = SandboxPlan("pytest", "img", "", "", subdir="backend")
    go = SandboxPlan("go test", "img", "", "", subdir="services/api")
    java = SandboxPlan("maven", "img", "", "", subdir="app")
    junit_py = b'<testsuites><testsuite name="pytest"><testcase classname="t" name="a"/><testcase classname="t" name="b"><failure message="x"/></testcase></testsuite></testsuites>'
    junit_go = b'<?xml version="1.0"?><testsuite name="calc"><testcase classname="calc" name="TestAdd"/></testsuite>'
    combined = _combine_junit(
        [(py, junit_py), (go, junit_go), (java, _install_failure_suite(java, 'Dependency installation failed with exit code 1 & "more"'))]
    )
    report = parse_junit(combined)
    assert report.counts == {"total": 4, "passed": 2, "failed": 1, "error": 1, "skipped": 0}
    assert b"backend: pytest" in combined and b"services/api: calc" in combined

    cobertura = b'<coverage line-rate="0.5" lines-covered="10" lines-valid="20"/>'
    percent, notes = _combine_coverage([(py, cobertura), (go, GO_PROFILE)])
    assert percent == round(100 * 13 / 26, 2) and notes == []
    rate_only = b'<coverage line-rate="0.9"/>'
    percent, notes = _combine_coverage([(py, rate_only), (go, GO_PROFILE)])
    assert percent == 50.0 and "cannot be combined" in notes[0]
    assert _combine_coverage([(py, rate_only)]) == (90.0, [])
