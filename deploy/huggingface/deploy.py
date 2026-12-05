"""Deploy CodeForge to a Hugging Face Docker Space as a single public demo container.

Usage (from the repository root, logged in with `hf auth login`):
    python deploy/huggingface/deploy.py [--private]

What it does:
  1. Stages the committed backend/ and frontend/ (git archive HEAD) plus this folder's Dockerfile/README.
  2. Creates the Space <user>/codeforge if needed. A public Space exposes its source files.
  3. Stores a freshly generated CODEFORGE_SECRET_KEY as a Space secret (never printed) and sets the
     origin variables, then uploads the staged files. The Space builds and starts on its own.
"""

import argparse
import secrets
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from huggingface_hub import HfApi

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def stage(target: Path) -> None:
    archive = target / "src.tar"
    subprocess.run(["git", "archive", "-o", str(archive), "HEAD", "backend", "frontend"], cwd=ROOT, check=True)  # noqa: S603, S607
    with tarfile.open(archive) as tar:
        tar.extractall(target, filter="data")
    archive.unlink()
    shutil.rmtree(target / "backend" / "tests", ignore_errors=True)
    shutil.rmtree(target / "frontend" / "e2e", ignore_errors=True)
    for name in ("Dockerfile", ".dockerignore", "README.md"):
        shutil.copy(HERE / name, target / name)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--private", action="store_true", help="create the Space as private (app only reachable when signed in to HF)")
    args = parser.parse_args()

    api = HfApi()
    user = api.whoami()["name"]
    repo = f"{user}/codeforge"
    origin = f"https://{user}-codeforge.hf.space"
    api.create_repo(repo, repo_type="space", space_sdk="docker", private=args.private, exist_ok=True)
    api.add_space_secret(repo, "CODEFORGE_SECRET_KEY", secrets.token_urlsafe(48))
    for key, value in {
        "CODEFORGE_FRONTEND_URL": origin,
        "CODEFORGE_BACKEND_PUBLIC_URL": origin,
        "CODEFORGE_CORS_ORIGINS": f'["{origin}"]',
    }.items():
        api.add_space_variable(repo, key, value)
    with tempfile.TemporaryDirectory() as tmp:
        stage(Path(tmp))
        api.upload_folder(repo_id=repo, repo_type="space", folder_path=tmp, commit_message="Deploy CodeForge")
    print(f"Space: https://huggingface.co/spaces/{repo}")
    print(f"App:   {origin}  (first build takes a few minutes)")


if __name__ == "__main__":
    main()
