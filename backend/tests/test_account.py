"""Organization member management, account export/deletion and CI upload tokens."""


def _delete_me(api, body):
    return api.client.request("DELETE", "/api/auth/me", json=body, headers={"X-CodeForge-CSRF": "1"})


def _team(make_api):
    owner, owner_user = make_api()
    admin, admin_user = make_api()
    member, member_user = make_api()
    org = owner.post("/api/organizations", json={"name": "Team"}).json()
    for u, role in ((admin_user, "admin"), (member_user, "member")):
        assert owner.post(f"/api/organizations/{org['id']}/members", json={"email": u["email"], "role": role}).status_code == 201
    return org["id"], (owner, owner_user), (admin, admin_user), (member, member_user)


def test_member_role_changes_follow_rank_rules(make_api):
    org, (owner, owner_u), (admin, admin_u), (member, member_u) = _team(make_api)
    url = f"/api/organizations/{org}/members"
    assert member.patch(f"{url}/{admin_u['id']}", json={"role": "viewer"}).status_code == 403
    assert admin.patch(f"{url}/{member_u['id']}", json={"role": "viewer"}).json()["role"] == "viewer"
    assert admin.patch(f"{url}/{member_u['id']}", json={"role": "owner"}).status_code == 403
    assert admin.patch(f"{url}/{owner_u['id']}", json={"role": "member"}).status_code == 403
    assert owner.patch(f"{url}/{owner_u['id']}", json={"role": "admin"}).status_code == 409  # last owner
    assert owner.patch(f"{url}/{admin_u['id']}", json={"role": "owner"}).json()["role"] == "owner"
    assert owner.patch(f"{url}/{owner_u['id']}", json={"role": "admin"}).status_code == 200  # another owner exists now
    assert owner.patch(f"{url}/99999", json={"role": "member"}).status_code in (403, 404)


def test_member_removal_and_leaving(make_api):
    org, (owner, owner_u), (admin, admin_u), (member, member_u) = _team(make_api)
    url = f"/api/organizations/{org}/members"
    assert member.delete(f"{url}/{admin_u['id']}").status_code == 403
    assert admin.delete(f"{url}/{owner_u['id']}").status_code == 403
    assert owner.delete(f"{url}/{owner_u['id']}").status_code == 409  # last owner cannot leave
    assert member.delete(f"{url}/{member_u['id']}").status_code == 204  # leaving
    assert member.get(f"{url}").status_code == 404  # no longer a member
    assert admin.delete(f"{url}/{admin_u['id']}").status_code == 204
    names = [m["user_id"] for m in owner.get(url).json()]
    assert names == [owner_u["id"]]


def test_export_contains_own_data_only(make_api):
    me, me_u = make_api()
    other, _ = make_api()
    data = me.get("/api/auth/me/export")
    assert data.status_code == 200 and "attachment" in data.headers["content-disposition"]
    body = data.json()
    assert body["profile"]["email"] == me_u["email"]
    assert all(o["role"] for o in body["organizations"])
    assert any(a["action"] == "user.register" for a in body["audit_events"])
    assert other.get("/api/auth/me/export").json()["profile"]["email"] != me_u["email"]


def test_delete_account_requires_password_and_confirmation(make_api):
    me, _ = make_api()
    assert _delete_me(me, {"password": "correct-horse-battery", "confirm": "nope"}).status_code == 400
    assert _delete_me(me, {"password": "wrong-password-xx", "confirm": "DELETE"}).status_code == 400
    assert me.get("/api/auth/me").status_code == 200


def test_delete_account_removes_private_data_and_keeps_shared_work(make_api, fake_github):
    org, (owner, owner_u), (admin, admin_u), (member, member_u) = _team(make_api)
    shared_repo = owner.post("/api/repositories", json={"full_name": "acme/sample", "organization_id": org}).json()
    personal_repo = member.post("/api/repositories", json={"full_name": "acme/sample"}).json()

    # The only owner of a shared organization cannot delete the account.
    blocked = _delete_me(owner, {"password": "correct-horse-battery", "confirm": "DELETE"})
    assert blocked.status_code == 409 and "Team" in blocked.json()["detail"]

    gone = _delete_me(member, {"password": "correct-horse-battery", "confirm": "DELETE"})
    assert gone.status_code == 204
    assert member.get("/api/auth/me").status_code == 401
    assert owner.get(f"/api/repositories/{shared_repo['id']}").status_code == 200
    assert [m["user_id"] for m in owner.get(f"/api/organizations/{org}/members").json()].count(member_u["id"]) == 0
    login = owner.client.post("/api/auth/login", json={"email": member_u["email"], "password": "correct-horse-battery"})
    assert login.status_code == 401

    from app.common.db import SessionLocal
    from app.repositories.models import Repository

    with SessionLocal() as db:
        assert db.get(Repository, personal_repo["id"]) is None
