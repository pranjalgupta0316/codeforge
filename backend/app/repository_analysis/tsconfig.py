"""`compilerOptions.paths` / `baseUrl` from tsconfig*.json and jsconfig.json, for import resolution.

Follows TypeScript's rules where they matter for linking files:
- `paths` targets are relative to `baseUrl` when it is set, otherwise to the config that defines them;
- relative `extends` chains inside the repository are followed (package `extends` are ignored);
- the longest matching pattern prefix wins;
- a file uses the configs of its nearest ancestor folder that has any.
"""

import json
import posixpath
from dataclasses import dataclass, field
from pathlib import PurePosixPath

MAX_CONFIG_BYTES = 200_000


@dataclass
class TsConfig:
    directory: str  # repository-relative folder, "" for the root
    base_url: str | None = None  # repository-relative
    paths: list[tuple[str, list[str]]] = field(default_factory=list)  # pattern -> repository-relative targets


def _norm(path: str) -> str:
    out = posixpath.normpath(path)
    return "" if out == "." else out


def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside of strings."""
    out: list[str] = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
        elif ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end == -1 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        elif ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1  # trailing comma
                continue
            out.append(ch)
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def is_config(path: str) -> bool:
    name = PurePosixPath(path).name
    return (name.startswith("tsconfig") and name.endswith(".json")) or name == "jsconfig.json"


def load_configs(contents: dict[str, bytes]) -> list[TsConfig]:
    raw: dict[str, dict] = {}
    for path, data in contents.items():
        if not is_config(path) or len(data) > MAX_CONFIG_BYTES or "node_modules/" in path:
            continue
        try:
            parsed = json.loads(strip_jsonc(data.decode("utf-8", errors="replace")))
        except ValueError:
            continue
        if isinstance(parsed, dict):
            raw[path] = parsed

    resolved: dict[str, tuple[str | None, list[tuple[str, list[str]]]]] = {}

    def effective(path: str, seen: frozenset[str]) -> tuple[str | None, list[tuple[str, list[str]]]]:
        if path in resolved:
            return resolved[path]
        data = raw[path]
        directory = _norm(posixpath.dirname(path))
        base_url: str | None = None
        paths: list[tuple[str, list[str]]] = []
        extends = data.get("extends")
        for parent in extends if isinstance(extends, list) else [extends]:
            if not isinstance(parent, str) or not parent.startswith("."):
                continue
            target = _norm(posixpath.join(directory, parent))
            if not target.endswith(".json"):
                target += ".json"
            if target in raw and target not in seen:
                parent_base, parent_paths = effective(target, seen | {path})
                base_url = parent_base or base_url
                paths = parent_paths or paths
        options = data.get("compilerOptions") if isinstance(data.get("compilerOptions"), dict) else {}
        if isinstance(options.get("baseUrl"), str):
            base_url = _norm(posixpath.join(directory, options["baseUrl"]))
        if isinstance(options.get("paths"), dict):
            root = base_url if base_url is not None else directory
            paths = [
                (pattern, [_norm(posixpath.join(root, t)) for t in targets if isinstance(t, str)])
                for pattern, targets in options["paths"].items()
                if isinstance(pattern, str) and isinstance(targets, list)
            ]
        resolved[path] = (base_url, paths)
        return resolved[path]

    configs = []
    for path in sorted(raw):
        base_url, paths = effective(path, frozenset())
        if base_url is not None or paths:
            configs.append(TsConfig(_norm(posixpath.dirname(path)), base_url, paths))
    return configs


class AliasResolver:
    def __init__(self, configs: list[TsConfig]) -> None:
        self.configs = configs

    def _configs_for(self, file_path: str) -> list[TsConfig]:
        applicable = [c for c in self.configs if c.directory == "" or file_path.startswith(c.directory + "/")]
        if not applicable:
            return []
        nearest = max(len(c.directory) for c in applicable)
        return [c for c in applicable if len(c.directory) == nearest]

    def candidates(self, spec: str, file_path: str) -> list[str] | None:
        """Base paths (without extension) an aliased import may point to.

        None: no alias or baseUrl applies, so the import is not covered by any config.
        """
        out: list[str] = []
        matched = False
        for config in self._configs_for(file_path):
            best: tuple[int, list[str]] | None = None
            for pattern, targets in config.paths:
                if "*" in pattern:
                    prefix, _, suffix = pattern.partition("*")
                    if spec.startswith(prefix) and spec.endswith(suffix) and len(spec) >= len(prefix) + len(suffix):
                        captured = spec[len(prefix) : len(spec) - len(suffix)]
                        if best is None or len(prefix) > best[0]:
                            best = (len(prefix), [t.replace("*", captured, 1) for t in targets])
                elif spec == pattern:
                    best = (len(pattern) + 1, list(targets))
            if best is not None:
                matched = True
                out.extend(best[1])
            if config.base_url is not None:
                out.append(_norm(posixpath.join(config.base_url, spec)))
        return out if matched or out else None

    def is_alias(self, spec: str, file_path: str) -> bool:
        """True when a `paths` pattern (not just baseUrl) matches, i.e. the import is project-internal."""
        for config in self._configs_for(file_path):
            for pattern, _ in config.paths:
                prefix, star, suffix = pattern.partition("*")
                if (star and spec.startswith(prefix) and spec.endswith(suffix)) or spec == pattern:
                    return True
        return False
