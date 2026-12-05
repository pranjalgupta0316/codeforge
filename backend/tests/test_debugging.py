from app.debugging.analysis import FailureGroup, FailureInput, group_failures, normalize_message, suspect_causes, to_repo_path
from tests.test_testing_engine import JUNIT_BASE, JUNIT_HEAD, _upload


def test_normalize_message_groups_similar_failures():
    assert normalize_message("KeyError: 'user_42'") == normalize_message("KeyError: 'user_99'")
    assert normalize_message("timeout after 30.5s at 0xdeadbeef") == "timeout after <n>s at <hex>"


def test_group_failures_and_frames():
    tb = 'Traceback:\n  File "/home/ci/work/app/users.py", line 7, in get_user\n  File "/usr/lib/python3/site-packages/x.py", line 1, in y\nKeyError: \'id\''
    failures = [
        FailureInput("t::a", None, "KeyError: 'id'", tb),
        FailureInput("t::b", None, "KeyError: 'name'", tb),
        FailureInput("t::c", None, "AssertionError: 1 != 2", "E AssertionError: 1 != 2"),
    ]
    groups = group_failures(failures, {"app/users.py"})
    assert len(groups) == 2
    assert groups[0].tests == ["t::a", "t::b"] and groups[0].exception_type == "KeyError"
    assert groups[0].frames == [{"path": "app/users.py", "line": 7, "function": "get_user"}]
    assert to_repo_path("C:\\ci\\app\\users.py", {"app/users.py"}) == "app/users.py"


def test_suspects_are_ranked_with_evidence_and_never_confirmed():
    group = FailureGroup("KeyError: <str>", "KeyError", "'id'", ["t::a"], [{"path": "app/users.py", "line": 7, "function": "get_user"}])
    suspects = suspect_causes(
        [group],
        {"app/users.py": {"additions": 2, "deletions": 1, "changed_lines": {7}}, "app/other.py": {"changed_lines": set()}},
        {"tests/test_users.py": ["app/users.py"]},
        {"t::a": "tests/test_users.py"},
    )
    top = suspects[0]
    assert top["path"] == "app/users.py" and top["status"] == "suspected" and top["strength"] == "strong"
    assert any("was modified by the change and appears in the stack trace" in e for e in top["evidence"])
    assert all(s["path"] != "app/other.py" for s in suspects)  # no evidence -> not suspected


def test_investigation_api(api, fake_github):
    repo = api.post("/api/repositories", json={"full_name": "acme/sample"}).json()
    pr = api.post(f"/api/repositories/{repo['id']}/pulls", json={"number": 7, "start_review": False}).json()
    base = _upload(api, repo["id"], JUNIT_BASE, "main").json()
    head = _upload(api, repo["id"], JUNIT_HEAD, "feature", pr["id"]).json()
    report = api.post(f"/api/repositories/{repo['id']}/regressions", json={"base_run_id": base["id"], "head_run_id": head["id"]}).json()

    assert api.post("/api/investigations", json={}).status_code == 422
    inv = api.post("/api/investigations", json={"regression_report_id": report["id"]})
    assert inv.status_code == 201, inv.text
    body = inv.json()
    observed = [t for g in body["failure_groups"] for t in g["tests"]]
    assert sorted(observed) == ["tests.test_users::test_get_user", "tests.test_users::test_list_users"]  # pre-existing failure excluded
    assert body["suspected_causes"][0]["path"] == "app/users.py"
    assert body["status"] == "open" and body["confirmed_cause"] is None
    assert body["debugging_steps"]

    # Confirmation requires real evidence text
    assert api.post(f"/api/investigations/{body['id']}/confirm", json={"cause": "dict key renamed", "evidence": "short"}).status_code == 422
    assert api.patch(f"/api/investigations/{body['id']}", json={"status": "root_cause_confirmed"}).status_code == 400
    ok = api.post(
        f"/api/investigations/{body['id']}/confirm",
        json={
            "cause": "query_user no longer returns 'id'",
            "evidence": "Reverting app/users.py line 7 makes both tests pass again (ran pytest -k users).",
        },
    )
    assert ok.status_code == 200 and ok.json()["status"] == "root_cause_confirmed"
    noted = api.post(f"/api/investigations/{body['id']}/notes", json={"text": "Fix in PR #8"}).json()
    assert noted["notes"][-1]["text"] == "Fix in PR #8"


def test_investigation_requires_failures(api, fake_github):
    repo = api.post("/api/repositories", json={"full_name": "acme/sample", "analyze": False}).json()
    passing = _upload(api, repo["id"], b'<testsuite><testcase name="ok"/></testsuite>', "main").json()
    assert api.post("/api/investigations", json={"test_run_id": passing["id"]}).status_code == 400
