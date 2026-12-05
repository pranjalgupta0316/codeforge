"""GitHub webhooks (signed, re-review on update) and deployment events (change failure rate)."""

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from app.main import app


def _repo(api):
    return api.post("/api/repositories", json={"full_name": "acme/sample"}).json()["id"]


def _deliver(repo_id, secret, event, payload, signature=None):
    body = json.dumps(payload).encode()
    sig = signature or "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    with TestClient(app) as anon:  # GitHub has no session cookie and sends no CSRF header
        return anon.post(
            f"/api/webhooks/github/{repo_id}",
            content=body,
            headers={"X-GitHub-Event": event, "X-Hub-Signature-256": sig, "Content-Type": "application/json"},
        )


PR_EVENT = {"action": "synchronize", "repository": {"full_name": "acme/sample"}, "pull_request": {"number": 7}}


def test_webhook_signature_review_and_rotation(make_api, fake_github):
    owner, _ = make_api()
    repo_id = _repo(owner)
    assert owner.get(f"/api/repositories/{repo_id}/webhook").json()["enabled"] is False
    # Disabled: every delivery is rejected.
    assert _deliver(repo_id, "x", "ping", {}).status_code == 401

    hook = owner.post(f"/api/repositories/{repo_id}/webhook").json()
    secret = hook["secret"]
    assert hook["enabled"] and hook["payload_url"].endswith(f"/api/webhooks/github/{repo_id}") and len(secret) == 64
    assert owner.get(f"/api/repositories/{repo_id}/webhook").json()["secret"] is None  # shown once

    assert _deliver(repo_id, secret, "ping", {"zen": "hi"}).json() == {"status": "ok"}
    assert _deliver(repo_id, secret, "pull_request", PR_EVENT, signature="sha256=" + "0" * 64).status_code == 401
    assert _deliver(repo_id + 999, secret, "ping", {}).status_code == 401

    first = _deliver(repo_id, secret, "pull_request", PR_EVENT)
    assert first.status_code == 202 and first.json()["status"] == "review_queued"
    pr_id = first.json()["pull_request_id"]
    review = owner.get(f"/api/reviews/{first.json()['review_id']}").json()
    assert review["status"] == "succeeded" and review["findings"]  # jobs run inline in tests

    # Same head commit again: no duplicate review.
    assert _deliver(repo_id, secret, "pull_request", PR_EVENT).json()["status"] == "unchanged"
    # Events that do not change code are ignored.
    closed = {**PR_EVENT, "action": "closed"}
    assert _deliver(repo_id, secret, "pull_request", closed).json()["status"] == "ignored"
    # Payload for another repository is refused even with a valid signature.
    other = {**PR_EVENT, "repository": {"full_name": "evil/other"}}
    assert _deliver(repo_id, secret, "pull_request", other).status_code == 400

    # New commit pushed to the PR -> a new review.
    fake = fake_github.repos["acme/sample"]
    new_sha = "f" * 40
    fake.refs[new_sha] = fake.refs[fake.pulls[7]["head"]["sha"]]
    fake.pulls[7]["head"]["sha"] = new_sha
    again = _deliver(repo_id, secret, "pull_request", PR_EVENT)
    assert again.json()["status"] == "review_queued" and again.json()["pull_request_id"] == pr_id

    status = owner.get(f"/api/repositories/{repo_id}/webhook").json()
    assert status["last_event"] == "pull_request.synchronize" and status["last_delivery_at"]

    rotated = owner.post(f"/api/repositories/{repo_id}/webhook").json()["secret"]
    assert rotated != secret
    assert _deliver(repo_id, secret, "ping", {}).status_code == 401
    assert _deliver(repo_id, rotated, "ping", {}).status_code == 202
    assert owner.delete(f"/api/repositories/{repo_id}/webhook").status_code == 204
    assert _deliver(repo_id, rotated, "ping", {}).status_code == 401


def test_only_admins_manage_webhooks(make_api, fake_github):
    owner, _ = make_api()
    member, member_user = make_api()
    org_id = owner.post("/api/organizations", json={"name": "Team"}).json()["id"]
    assert owner.post(f"/api/organizations/{org_id}/members", json={"email": member_user["email"], "role": "member"}).status_code == 201
    repo_id = owner.post("/api/repositories", json={"full_name": "acme/sample", "organization_id": org_id}).json()["id"]
    assert member.get(f"/api/repositories/{repo_id}/webhook").status_code == 403
    assert member.post(f"/api/repositories/{repo_id}/webhook").status_code == 403


def test_deployments_feed_change_failure_rate(make_api, fake_github):
    owner, _ = make_api()
    repo_id = _repo(owner)
    token = owner.post(f"/api/repositories/{repo_id}/tokens", json={"name": "deploy"}).json()["token"]
    with TestClient(app) as ci:
        for state in ("success", "success", "failure", "success"):
            r = ci.post(
                f"/api/repositories/{repo_id}/deployments",
                json={"status": state, "commit_sha": "abc1234", "ref": "main"},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r.status_code == 201, r.text
        staging = ci.post(
            f"/api/repositories/{repo_id}/deployments",
            json={"status": "failure", "environment": "staging"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert staging.status_code == 201
        assert ci.post(f"/api/repositories/{repo_id}/deployments", json={"status": "success"}).status_code == 401
        future = ci.post(
            f"/api/repositories/{repo_id}/deployments",
            json={"status": "success", "deployed_at": "2999-01-01T00:00:00Z"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert future.status_code == 422

    listed = owner.get(f"/api/repositories/{repo_id}/deployments")
    assert listed.headers["x-total-count"] == "5" and listed.json()[0]["reported_with"].startswith("token deploy")
    metrics = {m["key"]: m for m in owner.get("/api/analytics", params={"repository_id": repo_id}).json()["metrics"]}
    cfr = metrics["change_failure_rate"]
    assert cfr["value"] == 25.0 and cfr["sample_size"] == 4  # staging is not production

    # A deployment later traced to an incident can be re-marked.
    first_success = [d for d in listed.json() if d["environment"] == "production" and d["status"] == "success"][0]
    assert owner.patch(f"/api/deployments/{first_success['id']}", json={"status": "failure"}).status_code == 200
    metrics = {m["key"]: m for m in owner.get("/api/analytics", params={"repository_id": repo_id}).json()["metrics"]}
    assert metrics["change_failure_rate"]["value"] == 50.0
