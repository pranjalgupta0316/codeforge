"""Language, test-file and framework detection from paths and manifest files."""

import json
import re
import tomllib
from pathlib import PurePosixPath

EXTENSION_LANGUAGES: dict[str, str] = {
    ".py": "Python",
    ".pyi": "Python",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".tsx": "TypeScript",
    ".java": "Java",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".scala": "Scala",
    ".go": "Go",
    ".rs": "Rust",
    ".rb": "Ruby",
    ".php": "PHP",
    ".c": "C",
    ".h": "C",
    ".cc": "C++",
    ".cpp": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".cs": "C#",
    ".swift": "Swift",
    ".m": "Objective-C",
    ".dart": "Dart",
    ".sh": "Shell",
    ".bash": "Shell",
    ".ps1": "PowerShell",
    ".html": "HTML",
    ".css": "CSS",
    ".scss": "SCSS",
    ".vue": "Vue",
    ".svelte": "Svelte",
    ".sql": "SQL",
    ".md": "Markdown",
    ".rst": "reStructuredText",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
    ".xml": "XML",
}

SPECIAL_FILENAMES = {"Dockerfile": "Dockerfile", "Makefile": "Makefile", "Jenkinsfile": "Groovy"}

# Languages that count toward "code" statistics (config/docs excluded).
CODE_LANGUAGES = {
    "Python",
    "JavaScript",
    "TypeScript",
    "Java",
    "Kotlin",
    "Scala",
    "Go",
    "Rust",
    "Ruby",
    "PHP",
    "C",
    "C++",
    "C#",
    "Swift",
    "Objective-C",
    "Dart",
    "Shell",
    "PowerShell",
    "Vue",
    "Svelte",
    "HTML",
    "CSS",
    "SCSS",
    "SQL",
}

# Directories that are generated or vendored; skipped entirely during analysis.
IGNORED_DIRS = {
    ".git",
    "node_modules",
    "dist",
    "build",
    "vendor",
    "__pycache__",
    ".venv",
    "venv",
    "env",
    "target",
    ".next",
    ".nuxt",
    "coverage",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".tox",
    ".idea",
    ".vscode",
    "bower_components",
    ".gradle",
    "out",
    ".turbo",
    ".cache",
}

_TEST_PATTERNS = [
    re.compile(r"(^|/)(tests?|__tests__|spec|specs|e2e)/"),
    re.compile(r"(^|/)test_[^/]+\.py$"),
    re.compile(r"_test\.(py|go)$"),
    re.compile(r"\.(test|spec)\.[jt]sx?$"),
    re.compile(r"(^|/)[^/]+Test\.(java|kt)$"),
]


def detect_language(path: str) -> str | None:
    p = PurePosixPath(path)
    if p.name in SPECIAL_FILENAMES:
        return SPECIAL_FILENAMES[p.name]
    return EXTENSION_LANGUAGES.get(p.suffix.lower())


def is_test_path(path: str) -> bool:
    return any(pattern.search(path) for pattern in _TEST_PATTERNS)


def is_ignored(path: str) -> bool:
    return any(part in IGNORED_DIRS for part in PurePosixPath(path).parts[:-1])


# name in manifest -> display name
_JS_FRAMEWORKS = {
    "react": "React",
    "next": "Next.js",
    "vue": "Vue",
    "nuxt": "Nuxt",
    "svelte": "Svelte",
    "@sveltejs/kit": "SvelteKit",
    "@angular/core": "Angular",
    "express": "Express",
    "fastify": "Fastify",
    "@nestjs/core": "NestJS",
    "koa": "Koa",
    "hono": "Hono",
    "electron": "Electron",
    "vite": "Vite",
    "jest": "Jest",
    "vitest": "Vitest",
    "mocha": "Mocha",
    "@playwright/test": "Playwright",
    "cypress": "Cypress",
    "tailwindcss": "Tailwind CSS",
    "prisma": "Prisma",
    "typeorm": "TypeORM",
    "@tanstack/react-query": "TanStack Query",
    "redux": "Redux",
    "graphql": "GraphQL",
}
_PY_FRAMEWORKS = {
    "fastapi": "FastAPI",
    "django": "Django",
    "flask": "Flask",
    "starlette": "Starlette",
    "sqlalchemy": "SQLAlchemy",
    "alembic": "Alembic",
    "celery": "Celery",
    "pydantic": "Pydantic",
    "pytest": "pytest",
    "numpy": "NumPy",
    "pandas": "pandas",
    "torch": "PyTorch",
    "tensorflow": "TensorFlow",
    "scikit-learn": "scikit-learn",
    "aiohttp": "aiohttp",
    "tornado": "Tornado",
    "langchain": "LangChain",
    "streamlit": "Streamlit",
    "requests": "Requests",
    "httpx": "HTTPX",
}


def _req_name(line: str) -> str | None:
    line = line.split("#", 1)[0].strip()
    if not line or line.startswith("-"):
        return None
    match = re.match(r"([A-Za-z0-9_.\-]+)", line)
    return match.group(1).lower().replace("_", "-") if match else None


def detect_frameworks(manifests: dict[str, str]) -> list[dict]:
    """``manifests`` maps manifest path -> text. Returns [{name, evidence}] without duplicates."""
    found: dict[str, str] = {}

    def add(name: str, evidence: str) -> None:
        found.setdefault(name, evidence)

    for path, text in manifests.items():
        name = PurePosixPath(path).name
        try:
            if name == "package.json":
                data = json.loads(text)
                deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
                for dep, label in _JS_FRAMEWORKS.items():
                    if dep in deps:
                        add(label, f"{path}: {dep}")
                if "typescript" in deps:
                    add("TypeScript", f"{path}: typescript")
            elif name.startswith("requirements") and name.endswith(".txt"):
                for line in text.splitlines():
                    dep = _req_name(line)
                    if dep and dep in _PY_FRAMEWORKS:
                        add(_PY_FRAMEWORKS[dep], f"{path}: {dep}")
            elif name == "pyproject.toml":
                data = tomllib.loads(text)
                deps = list(data.get("project", {}).get("dependencies", []))
                for group in data.get("project", {}).get("optional-dependencies", {}).values():
                    deps.extend(group)
                deps.extend(data.get("tool", {}).get("poetry", {}).get("dependencies", {}).keys())
                for raw in deps:
                    dep = _req_name(raw)
                    if dep and dep in _PY_FRAMEWORKS:
                        add(_PY_FRAMEWORKS[dep], f"{path}: {dep}")
            elif name == "go.mod":
                add("Go modules", path)
                for mod, label in {"gin-gonic/gin": "Gin", "labstack/echo": "Echo", "gofiber/fiber": "Fiber"}.items():
                    if mod in text:
                        add(label, f"{path}: {mod}")
            elif name == "Cargo.toml":
                add("Cargo", path)
                for crate, label in {"actix-web": "Actix Web", "axum": "Axum", "tokio": "Tokio", "rocket": "Rocket"}.items():
                    if re.search(rf"^\s*{re.escape(crate)}\s*=", text, re.M):
                        add(label, f"{path}: {crate}")
            elif name in ("pom.xml", "build.gradle", "build.gradle.kts"):
                add("Maven" if name == "pom.xml" else "Gradle", path)
                if "spring-boot" in text:
                    add("Spring Boot", f"{path}: spring-boot")
            elif name == "Gemfile":
                if re.search(r"gem ['\"]rails['\"]", text):
                    add("Ruby on Rails", f"{path}: rails")
            elif name == "composer.json" and "laravel/framework" in text:
                add("Laravel", f"{path}: laravel/framework")
            elif name in ("Dockerfile", "docker-compose.yml", "docker-compose.yaml", "compose.yaml"):
                add("Docker", path)
        except (ValueError, tomllib.TOMLDecodeError):
            continue  # malformed manifest: ignore rather than fail the whole analysis
    return [{"name": n, "evidence": e} for n, e in sorted(found.items())]


MANIFEST_NAMES = {
    "package.json",
    "pyproject.toml",
    "go.mod",
    "Cargo.toml",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "Gemfile",
    "composer.json",
    "Dockerfile",
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yaml",
    "setup.py",
    "setup.cfg",
}


def is_manifest(path: str) -> bool:
    name = PurePosixPath(path).name
    return name in MANIFEST_NAMES or (name.startswith("requirements") and name.endswith(".txt"))
