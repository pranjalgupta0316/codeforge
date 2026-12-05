"""Single-container mode: the API also serves the built frontend."""

from fastapi.testclient import TestClient

from app.common.config import Settings, get_settings
from app.main import create_app


def _client(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>spa</html>")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path.parent / "secret.txt").write_text("nope")
    monkeypatch.setenv("CODEFORGE_STATIC_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        return TestClient(create_app())
    finally:
        get_settings.cache_clear()


def test_serves_spa_assets_and_client_routes(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    assert client.get("/").text == "<html>spa</html>"
    assert client.head("/app/tasks").status_code == 200
    deep = client.get("/app/repositories/1")
    assert deep.text == "<html>spa</html>"
    assert "script-src 'self'" in deep.headers["content-security-policy"]
    asset = client.get("/assets/app.js")
    assert asset.text == "console.log(1)" and "immutable" in asset.headers["cache-control"]


def test_api_paths_are_not_swallowed_and_traversal_is_blocked(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    missing = client.get("/api/does-not-exist")
    assert missing.status_code == 404 and missing.json() == {"detail": "Not Found"}
    assert client.get("/api/health").json()["status"] == "ok"
    assert "nope" not in client.get("/..%2Fsecret.txt").text
    assert "nope" not in client.get("/assets/../../secret.txt").text


def test_ephemeral_storage_is_the_only_way_to_use_sqlite_in_production():
    base = {"environment": "production", "secret_key": "x" * 40, "cookie_secure": True, "database_url": "sqlite:///./x.db"}
    try:
        Settings(**base).validate_production()
        raise AssertionError("SQLite must be rejected in production")
    except RuntimeError as exc:
        assert "PostgreSQL" in str(exc)
    Settings(**base, ephemeral_storage=True).validate_production()
