import os
import tempfile

# Configure the app for tests before anything imports it.
_db_dir = tempfile.mkdtemp(prefix="codeforge-test-")
os.environ.setdefault("CODEFORGE_DATABASE_URL", f"sqlite:///{_db_dir}/test.db")
os.environ["CODEFORGE_JOBS_INLINE"] = "1"
os.environ["CODEFORGE_ENVIRONMENT"] = "test"
os.environ["CODEFORGE_SECRET_KEY"] = "test-secret-key-that-is-long-enough-123456"
os.environ["CODEFORGE_AUTH_RATE_LIMIT_PER_MINUTE"] = "1000"
os.environ["CODEFORGE_GITHUB_CLIENT_ID"] = "test-client"
os.environ["CODEFORGE_GITHUB_CLIENT_SECRET"] = "test-client-secret"

import itertools  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.common import rate_limit  # noqa: E402
from app.common.db import Base, engine  # noqa: E402
from app.integrations import github  # noqa: E402
from app.main import app  # noqa: E402
from tests.fake_github import FakeGitHub  # noqa: E402

_counter = itertools.count()
CSRF = {"X-CodeForge-CSRF": "1"}


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    rate_limit.reset()
    yield


@pytest.fixture
def fake_github():
    fake = FakeGitHub()
    github.set_transport(fake.transport())
    yield fake
    github.set_transport(None)


class Api:
    """TestClient wrapper that always sends the CSRF header (like the real frontend)."""

    def __init__(self, client: TestClient):
        self.client = client

    def __getattr__(self, method):
        def call(url, **kwargs):
            headers = {**CSRF, **kwargs.pop("headers", {})}
            return getattr(self.client, method)(url, headers=headers, **kwargs)

        return call


def register(client: TestClient, name: str | None = None) -> dict:
    n = next(_counter)
    name = name or f"user{n}"
    resp = client.post(
        "/api/auth/register", json={"email": f"{name}@example.com", "display_name": name, "password": "correct-horse-battery"}, headers=CSRF
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def api(client):
    register(client)
    return Api(client)


@pytest.fixture
def make_api():
    clients = []

    def factory(name: str | None = None):
        c = TestClient(app)
        clients.append(c)
        user = register(c, name)
        return Api(c), user

    yield factory
    for c in clients:
        c.close()
