"""An in-memory GitHub REST API double, served through httpx.MockTransport."""

import base64
import io
import json
import re
import tarfile
from dataclasses import dataclass, field

import httpx


@dataclass
class FakeRepo:
    full_name: str
    refs: dict[str, dict[str, str]]  # sha -> {path: content}
    branches: dict[str, str]  # branch -> sha
    private: bool = False
    pulls: dict[int, dict] = field(default_factory=dict)


def make_tarball(prefix: str, files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, content in files.items():
            data = content.encode()
            info = tarfile.TarInfo(f"{prefix}/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


SAMPLE_FILES = {
    "README.md": "# Sample\n",
    "requirements.txt": "fastapi\nsqlalchemy\npytest\n",
    "app/__init__.py": "",
    "app/main.py": '"""Application entry point."""\nfrom fastapi import FastAPI\nfrom app.users import get_user\n\napp = FastAPI()\n\n@app.get("/users/{uid}")\ndef read_user(uid: int):\n    return get_user(uid)\n',
    "app/users.py": '"""User lookup helpers."""\nfrom app import db\n\n\ndef get_user(uid: int):\n    """Fetch a user by id."""\n    return db.query_user(uid)\n\n\nclass UserService:\n    def authenticate(self, email, password):\n        if not email:\n            return None\n        return db.query_user(email)\n',
    "app/db.py": "from app import users\n\n\ndef query_user(uid):\n    return {'id': uid}\n",
    "tests/test_users.py": "from app.users import get_user\n\n\ndef test_get_user():\n    assert get_user(1)['id'] == 1\n",
    "web/src/index.ts": "import { render } from './view';\nimport React from 'react';\nexport function boot(): void { render(); }\n",
    "web/src/view.ts": "/** Renders the view */\nexport const render = () => { if (a && b) { return 1 } return 2 };\nexport class Widget { draw() { return 1 } }\n",
}

BASE_SHA = "a" * 40
HEAD_SHA = "b" * 40

PR_HEAD_FILES = {
    **SAMPLE_FILES,
    "app/users.py": SAMPLE_FILES["app/users.py"].replace("def get_user(uid: int):", "def get_user(uid: int, include_deleted=[]):")
    + "\n\ndef run(cmd):\n    import subprocess\n    subprocess.run(cmd, shell=True)\n",
}
PR_PATCH = """@@ -3,7 +3,7 @@ from app import db


-def get_user(uid: int):
+def get_user(uid: int, include_deleted=[]):
     \"\"\"Fetch a user by id.\"\"\"
     return db.query_user(uid)

@@ -12,3 +12,8 @@ class UserService:
         if not email:
             return None
         return db.query_user(email)
+
+
+def run(cmd):
+    import subprocess
+    subprocess.run(cmd, shell=True)
"""


class FakeGitHub:
    def __init__(self) -> None:
        self.repos: dict[str, FakeRepo] = {}
        self.calls: list[str] = []
        self.add_repo("acme/sample", {BASE_SHA: SAMPLE_FILES, HEAD_SHA: PR_HEAD_FILES}, {"main": BASE_SHA, "feature": HEAD_SHA})
        self.repos["acme/sample"].pulls[7] = {
            "number": 7,
            "title": "Add run helper",
            "body": "Adds a helper",
            "state": "open",
            "user": {"login": "dev"},
            "base": {"ref": "main", "sha": BASE_SHA},
            "head": {"ref": "feature", "sha": HEAD_SHA},
            "html_url": "https://github.com/acme/sample/pull/7",
            "additions": 6,
            "deletions": 1,
            "updated_at": "2026-11-01T00:00:00Z",
            "files": [{"filename": "app/users.py", "status": "modified", "additions": 6, "deletions": 1, "patch": PR_PATCH}],
        }

    def add_repo(self, full_name: str, refs: dict[str, dict[str, str]], branches: dict[str, str], private: bool = False) -> None:
        self.repos[full_name] = FakeRepo(full_name, refs, branches, private)

    def _json(self, data, status=200) -> httpx.Response:
        return httpx.Response(status, content=json.dumps(data), headers={"content-type": "application/json"})

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(f"{request.method} {path}")
        if request.url.host == "github.com" and path == "/login/oauth/access_token":
            return self._json({"access_token": "gho_fake", "scope": "repo"})
        if path == "/user":
            return self._json({"id": 4242, "login": "octo", "name": "Octo Cat", "email": "octo@example.com", "avatar_url": None})
        if path == "/user/repos":
            return self._json(
                [
                    {
                        "full_name": r.full_name,
                        "description": None,
                        "private": r.private,
                        "language": "Python",
                        "stargazers_count": 1,
                        "pushed_at": None,
                        "default_branch": "main",
                    }
                    for r in self.repos.values()
                ]
            )
        m = re.match(r"^/repos/([^/]+/[^/]+)(/.*)?$", path)
        if not m or m.group(1) not in self.repos:
            return self._json({"message": "Not Found"}, 404)
        repo = self.repos[m.group(1)]
        rest = m.group(2) or ""
        if rest == "":
            return self._json(
                {
                    "id": abs(hash(repo.full_name)) % 10**8,
                    "full_name": repo.full_name,
                    "description": "Sample repo",
                    "default_branch": "main",
                    "private": repo.private,
                    "language": "Python",
                    "stargazers_count": 3,
                    "html_url": f"https://github.com/{repo.full_name}",
                    "pushed_at": "2026-11-01T00:00:00Z",
                }
            )
        if mm := re.match(r"^/commits/(.+)$", rest):
            ref = mm.group(1)
            sha = repo.branches.get(ref, ref if ref in repo.refs else None)
            return self._json({"sha": sha}) if sha else self._json({"message": "No commit"}, 404)
        if mm := re.match(r"^/tarball/(.+)$", rest):
            files = repo.refs.get(mm.group(1))
            if files is None:
                return self._json({"message": "Not Found"}, 404)
            return httpx.Response(200, content=make_tarball(f"acme-sample-{mm.group(1)[:7]}", files))
        if mm := re.match(r"^/contents/(.+)$", rest):
            ref = request.url.params.get("ref", "main")
            sha = repo.branches.get(ref, ref)
            content = repo.refs.get(sha, {}).get(mm.group(1))
            if content is None:
                return self._json({"message": "Not Found"}, 404)
            return self._json(
                {"type": "file", "size": len(content), "encoding": "base64", "content": base64.b64encode(content.encode()).decode()}
            )
        if rest == "/pulls":
            return self._json([{k: v for k, v in p.items() if k != "files"} for p in repo.pulls.values()])
        if mm := re.match(r"^/pulls/(\d+)(/files)?$", rest):
            pr = repo.pulls.get(int(mm.group(1)))
            if pr is None:
                return self._json({"message": "Not Found"}, 404)
            if mm.group(2):
                return self._json(pr["files"] if request.url.params.get("page", "1") == "1" else [])
            return self._json({k: v for k, v in pr.items() if k != "files"})
        return self._json({"message": "Not Found"}, 404)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
