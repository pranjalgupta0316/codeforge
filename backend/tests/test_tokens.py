"""Repository-scoped CI upload tokens."""

from tests.test_testing_engine import JUNIT_BASE


def _repo(api, fake_github, org_id=None):
    body = {"full_name": "acme/sample", **({"organization_id": org_id} if org_id else {})}
    return api.post("/api/repositories", json=body).json()["id"]


def _upload(client, repo_id, token):
    return client.post(
        f"/api/repositories/{repo_id}/test-runs/upload",
        files={"junit": ("junit.xml", JUNIT_BASE, "application/xml")},
        data={"ref": "main"},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_token_uploads_only_to_its_repository_and_stops_after_revoke(make_api, fake_github):
    owner, _ = make_api()
    repo_id = _repo(owner, fake_github)
    created = owner.post(f"/api/repositories/{repo_id}/tokens", json={"name": "github-actions"})
    assert created.status_code == 201
    token = created.json()["token"]
    assert token.startswith("cf_") and created.json()["prefix"] == token[:10]
    listed = owner.get(f"/api/repositories/{repo_id}/tokens").json()
    assert "token" not in listed[0] and listed[0]["last_used_at"] is None

    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as anonymous:  # no cookie: the token is the only credential
        run = _upload(anonymous, repo_id, token)
        assert run.status_code == 201, run.text
        detail = owner.get(f"/api/test-runs/{run.json()['id']}").json()
        assert "github-actions" in detail["environment"]["uploaded_with"]
        assert owner.get(f"/api/repositories/{repo_id}/tokens").json()[0]["last_used_at"] is not None

        other_repo = _repo(make_api()[0], fake_github)
        assert _upload(anonymous, other_repo, token).status_code == 401
        # A token is not a session: it cannot call anything else.
        assert anonymous.get(f"/api/repositories/{repo_id}", headers={"Authorization": f"Bearer {token}"}).status_code == 401
        assert _upload(anonymous, repo_id, "cf_not-a-real-token").status_code == 401

        token_id = listed[0]["id"]
        assert owner.delete(f"/api/repositories/{repo_id}/tokens/{token_id}").status_code == 204
        assert _upload(anonymous, repo_id, token).status_code == 401
        assert owner.get(f"/api/repositories/{repo_id}/tokens").json()[0]["revoked"] is True


def test_only_admins_manage_tokens(make_api, fake_github):
    owner, _ = make_api()
    member, member_u = make_api()
    org = owner.post("/api/organizations", json={"name": "Team"}).json()["id"]
    owner.post(f"/api/organizations/{org}/members", json={"email": member_u["email"], "role": "member"})
    repo_id = _repo(owner, fake_github, org)
    assert member.post(f"/api/repositories/{repo_id}/tokens", json={"name": "ci"}).status_code == 403
    assert member.get(f"/api/repositories/{repo_id}/tokens").status_code == 403
    outsider, _ = make_api()
    assert outsider.get(f"/api/repositories/{repo_id}/tokens").status_code == 404
