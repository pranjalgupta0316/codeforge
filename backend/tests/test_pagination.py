"""List endpoints accept limit/offset and report the total in X-Total-Count."""


def test_tasks_are_paginated_with_total_header(make_api):
    api, _ = make_api()
    project = api.post("/api/projects", json={"name": "Paging"}).json()
    for i in range(7):
        assert api.post(f"/api/projects/{project['id']}/tasks", json={"title": f"Task {i}"}).status_code == 201

    url = f"/api/projects/{project['id']}/tasks"
    first = api.get(url, params={"limit": 3})
    assert first.status_code == 200
    assert first.headers["x-total-count"] == "7"
    assert [t["title"] for t in first.json()] == ["Task 6", "Task 5", "Task 4"]

    last = api.get(url, params={"limit": 3, "offset": 6})
    assert [t["title"] for t in last.json()] == ["Task 0"]
    assert last.headers["x-total-count"] == "7"

    # filters apply to the total as well
    none_done = api.get(url, params={"status_filter": "done"})
    assert none_done.json() == [] and none_done.headers["x-total-count"] == "0"


def test_pagination_bounds_are_validated(make_api):
    api, _ = make_api()
    assert api.get("/api/projects", params={"limit": 0}).status_code == 422
    assert api.get("/api/projects", params={"limit": 501}).status_code == 422
    assert api.get("/api/projects", params={"offset": -1}).status_code == 422
    ok = api.get("/api/projects")
    assert ok.status_code == 200 and ok.headers["x-total-count"] == str(len(ok.json()))
