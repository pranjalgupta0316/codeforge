"""tsconfig/jsconfig `paths` and `baseUrl` aliases in the import graph."""

from app.repository_analysis.analyzer import analyze_files
from app.repository_analysis.tsconfig import strip_jsonc


def test_strip_jsonc_keeps_strings_intact():
    text = '{\n  // comment\n  "url": "http://x.dev/*not-a-comment*/",  /* block */\n  "list": [1, 2,],\n}\n'
    import json

    assert json.loads(strip_jsonc(text)) == {"url": "http://x.dev/*not-a-comment*/", "list": [1, 2]}


def test_paths_baseurl_extends_and_nearest_config():
    files = {
        # Root base config, extended by the web app (relative extends, comments, trailing commas).
        "tsconfig.base.json": b"""{
          // shared
          "compilerOptions": { "baseUrl": ".", "paths": { "#shared/*": ["packages/shared/src/*"], }, },
        }""",
        "apps/web/tsconfig.json": b'{ "extends": "../../tsconfig.base.json" }',
        "apps/web/tsconfig.app.json": b"""{
          "compilerOptions": { "paths": { "~ui/*": ["./src/components/*"], "@app/config": ["./src/config.ts"] } }
        }""",
        "apps/web/src/main.tsx": b"""import { Button } from '~ui/Button'
import config from '@app/config'
import { fmt } from '#shared/format'
import { gone } from '~ui/Missing'
import React from 'react'
""",
        "apps/web/src/components/Button.tsx": b"export const Button = () => null\n",
        "apps/web/src/config.ts": b"export default {}\n",
        "packages/shared/src/format.ts": b"export const fmt = (x: string) => x\n",
        # A second app whose config has only baseUrl, and one with no config at all.
        "apps/admin/jsconfig.json": b'{ "compilerOptions": { "baseUrl": "src" } }',
        "apps/admin/src/index.js": b"import api from 'lib/api'\nimport lodash from 'lodash'\n",
        "apps/admin/src/lib/api.js": b"export default {}\n",
        "tools/script.ts": b"import x from '~ui/Button'\n",
    }
    result = analyze_files(files)
    by_path = {f.path: f for f in result.files}
    assert by_path["apps/web/src/main.tsx"].internal_deps == [
        "apps/web/src/components/Button.tsx",
        "apps/web/src/config.ts",
        "packages/shared/src/format.ts",
    ]
    assert by_path["apps/admin/src/index.js"].internal_deps == ["apps/admin/src/lib/api.js"]
    # tools/ is outside apps/web, so its "~ui" import is not resolved by that app's config.
    assert by_path["tools/script.ts"].internal_deps == []
    external = {e["name"]: e["references"] for e in result.summary["external_dependencies"]}
    assert {"react", "lodash"} <= set(external) and "#shared" not in external
    # Inside apps/web, "~ui/Missing" is an alias (not a package) even though the file is absent;
    # only tools/script.ts, which no config covers, counts "~ui" as a package.
    assert external["~ui"] == 1
