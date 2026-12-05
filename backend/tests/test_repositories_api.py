def connect(api, full_name="acme/sample"):
    resp = api.post("/api/repositories", json={"full_name": full_name})
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_connect_and_analyze_repository(api, fake_github):
    repo = connect(api)
    assert repo["latest_snapshot"]["status"] == "succeeded"  # jobs run inline in tests
    snap_id = repo["latest_snapshot"]["id"]

    snapshot = api.get(f"/api/snapshots/{snap_id}").json()
    assert snapshot["commit_sha"] == "a" * 40
    assert snapshot["summary"]["stats"]["functions"] >= 3

    files = api.get(f"/api/snapshots/{snap_id}/files").json()
    assert "app/users.py" in {f["path"] for f in files}

    detail = api.get(f"/api/snapshots/{snap_id}/file", params={"path": "app/users.py"}).json()
    assert detail["content"].startswith('"""User lookup helpers."""')
    assert "app/main.py" in detail["dependents"]
    assert {s["name"] for s in detail["symbols"]} >= {"get_user", "UserService", "authenticate"}
    assert "# `app/users.py`" in detail["documentation"]

    results = api.get(f"/api/snapshots/{snap_id}/search", params={"q": "how are users authenticated"}).json()["results"]
    assert results and results[0]["name"] in ("authenticate", "UserService", "users.py")

    defs = api.get(f"/api/snapshots/{snap_id}/definitions", params={"name": "get_user"}).json()
    assert defs == [{"path": "app/users.py", "line": 5, "kind": "function", "parent": None, "signature": "def get_user(uid: int)"}]


def test_connect_errors(api, fake_github):
    assert api.post("/api/repositories", json={"full_name": "acme/missing"}).status_code == 404
    assert api.post("/api/repositories", json={"full_name": "../../etc"}).status_code == 422
    connect(api)
    assert api.post("/api/repositories", json={"full_name": "acme/sample"}).status_code == 409


def test_analysis_failure_is_recorded(api, fake_github):
    repo = connect(api)
    resp = api.post(f"/api/repositories/{repo['id']}/analyze", json={"ref": "no-such-branch"})
    assert resp.status_code == 202
    snaps = api.get(f"/api/repositories/{repo['id']}/snapshots").json()
    assert snaps[0]["status"] == "failed" and "Not found" in snaps[0]["error"]


def test_users_cannot_access_each_others_repositories(make_api, fake_github):
    alice, _ = make_api("alice")
    bob, _ = make_api("bob")
    repo = connect(alice)
    snap = repo["latest_snapshot"]["id"]
    assert bob.get(f"/api/repositories/{repo['id']}").status_code == 404
    assert bob.get(f"/api/snapshots/{snap}/files").status_code == 404
    assert bob.delete(f"/api/repositories/{repo['id']}").status_code == 404
    assert bob.get("/api/repositories").json() == []


def test_org_roles_are_enforced(make_api, fake_github):
    owner, _ = make_api("owner")
    viewer, viewer_user = make_api("viewer")
    org = owner.post("/api/organizations", json={"name": "Team"}).json()
    assert owner.post(f"/api/organizations/{org['id']}/members", json={"email": viewer_user["email"], "role": "viewer"}).status_code == 201
    repo = owner.post("/api/repositories", json={"full_name": "acme/sample", "organization_id": org["id"]}).json()
    assert viewer.get(f"/api/repositories/{repo['id']}").status_code == 200
    assert viewer.post(f"/api/repositories/{repo['id']}/analyze", json={}).status_code == 403
    assert viewer.delete(f"/api/repositories/{repo['id']}").status_code == 403
    assert viewer.post(f"/api/organizations/{org['id']}/members", json={"email": "x@example.com"}).status_code == 403
    assert owner.delete(f"/api/repositories/{repo['id']}").status_code == 204


def test_github_repo_listing_requires_link(api, fake_github):
    assert api.get("/api/github/repos").status_code == 400
