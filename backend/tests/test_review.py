from app.code_review.diff import parse_patch
from app.code_review.engine import ChangedFile, review_changes


def patch_for(lines: list[str], start: int = 1) -> str:
    return f"@@ -0,0 +{start},{len(lines)} @@\n" + "\n".join("+" + line for line in lines)


def rules(findings):
    return {f.rule_id for f in findings}


def review_one(path, lines, head=None, base=None, status="added"):
    content = head if head is not None else "\n".join(lines) + "\n"
    findings, _ = review_changes([ChangedFile(path, status, patch_for(lines), content, base)], use_semgrep=False)
    return findings


def test_parse_patch_line_numbers():
    lines = parse_patch("@@ -10,3 +10,4 @@\n ctx\n-old\n+new1\n+new2\n ctx2")
    assert [(d.kind, d.old_line, d.new_line) for d in lines] == [
        ("ctx", 10, 10),
        ("del", 11, None),
        ("add", None, 11),
        ("add", None, 12),
        ("ctx", 12, 13),
    ]


def test_security_rules_python():
    found = review_one(
        "svc.py",
        [
            "def f(user_input, cur, name):",
            "    eval(user_input)",
            "    cur.execute(f\"SELECT * FROM t WHERE n = '{name}'\")",
            "    os.system('ls ' + name)",
            "    data = pickle.loads(blob)",
            "    requests.get(url, verify=False)",
            "    API_KEY = 'sk_live_abcdefghijkl'",
        ],
    )
    assert {"PY-EVAL", "PY-SQL-FORMAT", "PY-SHELL", "PY-PICKLE", "PY-TLS-VERIFY", "SECRET-ASSIGNMENT", "PY-REQUESTS-TIMEOUT"} <= rules(
        found
    )
    eval_finding = next(f for f in found if f.rule_id == "PY-EVAL")
    assert eval_finding.line_start == 2 and eval_finding.severity == "high"
    assert "svc.py:2" in eval_finding.evidence and eval_finding.source == "static" and eval_finding.confidence is None


def test_clean_code_has_no_findings_except_test_note():
    found = review_one("calc.py", ["def add(a: int, b: int) -> int:", "    return a + b"])
    assert rules(found) == {"NO-TEST-CHANGES"}
    found, _ = review_changes(
        [
            ChangedFile("calc.py", "added", patch_for(["def add(a, b):", "    return a + b"]), "def add(a, b):\n    return a + b\n"),
            ChangedFile("tests/test_calc.py", "added", patch_for(["def test_add():", "    assert add(1, 2) == 3"]), None),
        ],
        use_semgrep=False,
    )
    assert found == []


def test_placeholders_and_literal_eval_not_flagged():
    found = review_one("cfg.py", ["password = os.environ['DB_PASSWORD']", "secret = 'changeme-placeholder'", "x = eval('1+1')"])
    assert not {"SECRET-ASSIGNMENT", "PY-EVAL"} & rules(found)


def test_javascript_rules():
    found = review_one(
        "ui.ts",
        [
            "el.innerHTML = userHtml;",
            "try { go() } catch (e) {}",
            "localStorage.setItem('authToken', t)",
            "db.query(`SELECT * FROM u WHERE id = ${id}`)",
        ],
    )
    assert {"JS-XSS-SINK", "JS-EMPTY-CATCH", "JS-TOKEN-STORAGE", "JS-SQL-TEMPLATE"} <= rules(found)


def test_aws_key_is_critical():
    found = review_one("deploy.sh", ["export KEY=AKIAABCDEFGHIJKLMNOP"])
    assert next(f for f in found if f.rule_id == "SECRET-AWS-KEY").severity == "critical"


def test_swallowed_exception_deduplicated():
    found = review_one("w.py", ["try:", "    go()", "except:", "    pass"])
    assert "PY-SWALLOWED-EXCEPTION" in rules(found) and "PY-BARE-EXCEPT" not in rules(found)


def test_complexity_and_loop_query_only_on_changed_code():
    branches = "\n".join(f"    if x == {i}:\n        return {i}" for i in range(20))
    head = f"def big(x):\n{branches}\n    return -1\n\ndef loop(items, db):\n    for i in items:\n        db.execute('SELECT 1', i)\n"
    total = head.count("\n")
    # Only the loop function was changed
    patch = f"@@ -0,0 +{total - 2},3 @@\n+def loop(items, db):\n+    for i in items:\n+        db.execute('SELECT 1', i)"
    found, _ = review_changes([ChangedFile("m.py", "modified", patch, head, None)], use_semgrep=False)
    assert "PERF-CALL-IN-LOOP" in rules(found) and "COMPLEXITY" not in rules(found)
    # Now the big function is touched too
    patch2 = "@@ -1,1 +1,1 @@\n+def big(x):"
    found2, _ = review_changes([ChangedFile("m.py", "modified", patch2, head, None)], use_semgrep=False)
    assert "COMPLEXITY" in rules(found2)


def test_breaking_change_detection():
    base = "def public(a, b):\n    pass\n\ndef removed():\n    pass\n\ndef _private():\n    pass\n"
    head = "def public(a):\n    pass\n"
    found, _ = review_changes([ChangedFile("lib.py", "modified", "@@ -1,1 +1,1 @@\n+def public(a):", head, base)], use_semgrep=False)
    assert {"BREAKING-SYMBOL-REMOVED", "BREAKING-SIGNATURE"} <= rules(found)
    removed = [f for f in found if f.rule_id == "BREAKING-SYMBOL-REMOVED"]
    assert len(removed) == 1 and "removed" in removed[0].title
    deleted, _ = review_changes([ChangedFile("lib.py", "removed", None, None, base)], use_semgrep=False)
    assert "BREAKING-FILE-REMOVED" in rules(deleted)


def test_duplication_detection():
    block = [f"    total_{i} = compute_value(item, {i})" for i in range(7)]
    found, _ = review_changes(
        [
            ChangedFile("a.py", "added", patch_for(["def a(item):", *block]), None),
            ChangedFile("b.py", "added", patch_for(["def b(item):", *block]), None),
        ],
        use_semgrep=False,
    )
    dup = [f for f in found if f.rule_id == "DUPLICATION"]
    assert len(dup) == 1 and "a.py" in dup[0].evidence


def test_review_api_workflow(api, fake_github):
    repo = api.post("/api/repositories", json={"full_name": "acme/sample", "analyze": False}).json()
    listing = api.get(f"/api/repositories/{repo['id']}/github-pulls").json()
    assert listing[0]["number"] == 7 and listing[0]["imported_id"] is None

    pr = api.post(f"/api/repositories/{repo['id']}/pulls", json={"number": 7}).json()
    assert pr["latest_review"]["status"] == "succeeded"
    detail = api.get(f"/api/pulls/{pr['id']}").json()
    assert detail["files"][0]["path"] == "app/users.py"
    assert any(line["kind"] == "add" and "shell=True" in line["text"] for line in detail["files"][0]["lines"])

    review = api.get(f"/api/reviews/{pr['latest_review']['id']}").json()
    by_rule = {f["rule_id"]: f for f in review["findings"]}
    assert {"PY-SHELL", "PY-MUTABLE-DEFAULT", "BREAKING-SIGNATURE", "NO-TEST-CHANGES"} <= set(by_rule)
    shell = by_rule["PY-SHELL"]
    assert shell["line_start"] == 19 and shell["verification"] == "deterministic rule match"

    # Approval is blocked while a high finding is open
    blocked = api.post(f"/api/reviews/{review['id']}/verdict", json={"verdict": "approve"})
    assert blocked.status_code == 409
    # Dismissing a high finding needs a justification
    assert api.patch(f"/api/findings/{shell['id']}", json={"status": "dismissed"}).status_code == 400
    assert api.patch(f"/api/findings/{shell['id']}", json={"status": "accepted", "note": "Will fix"}).status_code == 200

    comment = api.post(
        f"/api/reviews/{review['id']}/comments",
        json={"body": "Use an argument list here", "file_path": "app/users.py", "line": 19, "finding_id": shell["id"]},
    )
    assert comment.status_code == 201
    approved = api.post(f"/api/reviews/{review['id']}/verdict", json={"verdict": "approve", "note": "Fix tracked"})
    assert approved.status_code == 200 and approved.json()["verdict"] == "approve"
    assert len(approved.json()["comments"]) == 1

    # Re-importing keeps decisions on the old review and a new review can run
    again = api.post(f"/api/pulls/{pr['id']}/reviews")
    assert again.status_code == 202
    assert len(api.get(f"/api/pulls/{pr['id']}").json()["reviews"]) == 2
