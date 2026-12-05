import subprocess
import sys
from pathlib import Path

from app.task_management.router import compare_changes
from tests.test_testing_engine import JUNIT_BASE, JUNIT_HEAD, _upload


def test_project_and_task_lifecycle(api):
    project = api.post("/api/projects", json={"name": "Checkout v2", "description": "New flow"}).json()
    task = api.post(
        f"/api/projects/{project['id']}/tasks",
        json={
            "title": "Validate card numbers",
            "kind": "feature",
            "priority": "high",
            "acceptance_criteria": ["Rejects invalid Luhn numbers", "  "],
            "expected_paths": ["app/payments/*.py"],
        },
    )
    assert task.status_code == 201
    t = task.json()
    assert [c["text"] for c in t["criteria"]] == ["Rejects invalid Luhn numbers"]
    assert t["events"][0]["kind"] == "created"

    updated = api.patch(f"/api/tasks/{t['id']}", json={"status": "in_progress", "priority": "high"}).json()
    assert [e["kind"] for e in updated["events"]] == ["created", "status_changed"]  # unchanged priority not logged
    assert updated["events"][1]["data"] == {"from": "todo", "to": "in_progress"}

    crit = t["criteria"][0]["id"]
    assert api.patch(f"/api/criteria/{crit}", json={"is_met": True}).status_code == 400
    met = api.patch(f"/api/criteria/{crit}", json={"is_met": True, "evidence": "test_luhn_invalid passes"})
    assert met.status_code == 200 and met.json()["is_met"]

    assert api.get(f"/api/projects/{project['id']}/tasks", params={"status_filter": "in_progress"}).json()[0]["id"] == t["id"]
    assert api.get(f"/api/projects/{project['id']}").json()["task_counts"] == {"in_progress": 1}
    assert api.get(f"/api/tasks/{t['id']}/change-comparison").status_code == 400  # no PR linked
    assert api.delete(f"/api/tasks/{t['id']}").status_code == 204


def test_task_isolation_and_assignee_validation(make_api):
    alice, _ = make_api("alice2")
    bob, bob_user = make_api("bob2")
    project = alice.post("/api/projects", json={"name": "Private"}).json()
    assert bob.get(f"/api/projects/{project['id']}").status_code == 404
    assert bob.post(f"/api/projects/{project['id']}/tasks", json={"title": "x"}).status_code == 404
    bad = alice.post(f"/api/projects/{project['id']}/tasks", json={"title": "x", "assignee_id": bob_user["id"]})
    assert bad.status_code == 400


def test_compare_changes():
    result = compare_changes(["app/payments/*.py", "tests/"], ["app/payments/card.py", "tests/test_card.py", "README.md"])
    assert result["expected_and_changed"] == {"app/payments/*.py": ["app/payments/card.py"], "tests/": ["tests/test_card.py"]}
    assert result["changed_but_not_expected"] == ["README.md"]
    assert compare_changes(["docs/"], [])["expected_but_untouched"] == ["docs/"]


def test_task_linked_to_pr_comparison(api, fake_github):
    repo = api.post("/api/repositories", json={"full_name": "acme/sample", "analyze": False}).json()
    pr = api.post(f"/api/repositories/{repo['id']}/pulls", json={"number": 7, "start_review": False}).json()
    project = api.post("/api/projects", json={"name": "P", "repository_id": repo["id"]}).json()
    task = api.post(
        f"/api/projects/{project['id']}/tasks",
        json={"title": "t", "pull_request_id": pr["id"], "expected_paths": ["app/users.py", "tests/"]},
    ).json()
    cmp = api.get(f"/api/tasks/{task['id']}/change-comparison").json()
    assert cmp["expected_and_changed"] == {"app/users.py": ["app/users.py"]}
    assert cmp["expected_but_untouched"] == ["tests/"]


def test_analytics_reports_missing_data_honestly(api):
    data = api.get("/api/analytics").json()
    metrics = {m["key"]: m for m in data["metrics"]}
    assert all(m["value"] is None and m["status"] == "insufficient_data" and m["reason"] for m in metrics.values())
    assert metrics["change_failure_rate"]["reason"].startswith("No production deployments reported")


def test_analytics_with_data(api, fake_github):
    repo = api.post("/api/repositories", json={"full_name": "acme/sample"}).json()
    pr = api.post(f"/api/repositories/{repo['id']}/pulls", json={"number": 7}).json()
    base = _upload(api, repo["id"], JUNIT_BASE, "main", coverage=b'<coverage line-rate="0.5"/>').json()
    head = _upload(api, repo["id"], JUNIT_HEAD, "feature", pr["id"]).json()
    api.post(f"/api/repositories/{repo['id']}/regressions", json={"base_run_id": base["id"], "head_run_id": head["id"]})
    review = api.get(f"/api/pulls/{pr['id']}").json()["latest_review"]
    finding = api.get(f"/api/reviews/{review['id']}").json()["findings"][-1]  # lowest severity; the high one stays open
    api.patch(f"/api/findings/{finding['id']}", json={"status": "accepted", "note": "ok"})

    metrics = {m["key"]: m for m in api.get("/api/analytics", params={"repository_id": repo["id"]}).json()["metrics"]}
    assert metrics["test_pass_rate"]["value"] == 25.0  # head: 1 passed / (5 - 1 skipped)
    assert metrics["test_pass_rate"]["sample_size"] == 2
    assert metrics["test_coverage"]["value"] == 50.0
    assert metrics["regression_frequency"]["value"] == 100.0
    assert metrics["open_critical_findings"]["value"] >= 1
    assert metrics["review_resolution_time"]["sample_size"] == 1
    assert metrics["change_failure_rate"]["value"] is None

    dash = api.get("/api/dashboard").json()
    assert dash["counts"]["repositories"] == 1 and dash["counts"]["pull_requests"] == 1
    assert api.get("/api/analytics", params={"repository_id": 99999}).status_code == 404


def test_alembic_migrations_match_models(tmp_path):
    """Upgrading a fresh database to head must produce no pending autogenerate diff."""
    backend = Path(__file__).resolve().parents[1]
    env = {
        "CODEFORGE_DATABASE_URL": f"sqlite:///{tmp_path / 'mig.db'}",
        "PATH": "",
        "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", ""),
    }
    up = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"], cwd=backend, env=env, capture_output=True, text=True, check=False
    )
    assert up.returncode == 0, up.stderr
    check = subprocess.run([sys.executable, "-m", "alembic", "check"], cwd=backend, env=env, capture_output=True, text=True, check=False)
    assert check.returncode == 0, check.stdout + check.stderr
