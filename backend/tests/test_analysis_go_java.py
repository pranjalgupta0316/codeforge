"""Go and Java parsing: symbols, doc comments, complexity and import resolution."""

from app.repository_analysis.analyzer import analyze_files
from app.repository_analysis.parsers import parse_source

GO_SERVER = b"""// Package server serves HTTP.
package server

import (
	"fmt"
	"net/http"

	"example.com/shop/internal/store"
	"github.com/go-chi/chi/v5"
)

// Server holds the routes.
type Server struct{ db store.DB }

// Handler is anything that serves.
type Handler interface{ Serve() }

// Start runs the server.
// It blocks.
func (s *Server) Start(port int) error {
	if port <= 0 || port > 65535 {
		return fmt.Errorf("bad port")
	}
	switch port {
	case 80:
	case 443:
	}
	return http.ListenAndServe(fmt.Sprint(port), chi.NewRouter())
}

func helper() { f := func() { if true {} }; f() }
"""

JAVA_SERVICE = b"""package com.acme.shop.service;

import java.util.List;
import com.acme.shop.model.Order;
import com.acme.shop.util.*;
import static com.acme.shop.util.Strings.trim;
import org.springframework.stereotype.Service;

/** Places orders. */
@Service
public class OrderService {
    /** Totals the order. */
    public int total(List<Order> orders, boolean vip) {
        int sum = 0;
        for (Order o : orders) { sum += o.price(); }
        if (vip && sum > 100) { sum -= 10; }
        switch (sum) { case 1: break; default: break; }
        return sum > 0 ? sum : 0;
    }

    OrderService() {}

    enum Status { NEW, PAID }
}
"""


def test_go_symbols_docs_and_complexity():
    parsed = parse_source("internal/server/server.go", GO_SERVER)
    assert parsed is not None and not parsed.parse_errors
    assert parsed.doc == "Package server serves HTTP."
    by_name = {s.name: s for s in parsed.symbols}
    assert by_name["Server"].kind == "class" and by_name["Server"].signature == "type Server struct"
    assert by_name["Handler"].signature == "type Handler interface"
    start = by_name["Start"]
    assert start.kind == "method" and start.parent == "Server"
    assert start.doc == "Start runs the server.\nIt blocks."
    assert start.complexity == 5  # 1 + if + || + 2 cases
    assert by_name["helper"].complexity == 1  # the closure's if is not counted
    assert set(parsed.imports) == {"fmt", "net/http", "example.com/shop/internal/store", "github.com/go-chi/chi/v5"}


def test_java_symbols_docs_and_complexity():
    parsed = parse_source("src/main/java/com/acme/shop/service/OrderService.java", JAVA_SERVICE)
    assert parsed is not None and not parsed.parse_errors
    by_name = {s.name: s for s in parsed.symbols if s.kind == "class"}
    assert by_name["OrderService"].signature == "class OrderService" and by_name["OrderService"].kind == "class"
    total = [s for s in parsed.symbols if s.name == "total"][0]
    assert total.parent == "OrderService" and total.doc == "Totals the order."
    assert total.complexity == 6  # 1 + for + if + && + case + ternary (default is not counted)
    assert by_name["Status"].signature == "enum Status" and by_name["Status"].parent == "OrderService"
    assert "com.acme.shop.util.*" in parsed.imports and "com.acme.shop.util.Strings.trim" in parsed.imports


def test_go_and_java_imports_resolve_to_repository_files():
    files = {
        "go.mod": b"module example.com/shop\n\ngo 1.22\n",
        "cmd/shop/main.go": b'package main\n\nimport "example.com/shop/internal/server"\n\nfunc main() { server.Run() }\n',
        "internal/server/server.go": GO_SERVER,
        "internal/server/server_test.go": b"package server\n",
        "internal/store/store.go": b"package store\n\ntype DB struct{}\n",
        "internal/store/memory.go": b"package store\n",
        "src/main/java/com/acme/shop/service/OrderService.java": JAVA_SERVICE,
        "src/main/java/com/acme/shop/model/Order.java": b"package com.acme.shop.model;\npublic record Order(int price) {}\n",
        "src/main/java/com/acme/shop/util/Strings.java": b"package com.acme.shop.util;\npublic class Strings {}\n",
        "src/main/java/com/acme/shop/util/Money.java": b"package com.acme.shop.util;\npublic class Money {}\n",
        "src/main/java/com/acme/shop/App.java": b"package com.acme.shop;\npublic class App { public static void main(String[] a) {} }\n",
    }
    result = analyze_files(files)
    by_path = {f.path: f for f in result.files}
    assert by_path["cmd/shop/main.go"].internal_deps == ["internal/server/server.go"]  # test files excluded
    assert by_path["internal/server/server.go"].internal_deps == ["internal/store/memory.go", "internal/store/store.go"]
    assert by_path["src/main/java/com/acme/shop/service/OrderService.java"].internal_deps == [
        "src/main/java/com/acme/shop/model/Order.java",
        "src/main/java/com/acme/shop/util/Money.java",
        "src/main/java/com/acme/shop/util/Strings.java",
    ]
    external = {e["name"] for e in result.summary["external_dependencies"]}
    assert {"github.com/go-chi/chi", "org.springframework"} <= external
    assert not external & {"fmt", "net/http", "java.util"}
    entry = {e["path"] for e in result.summary["entry_points"]}
    assert {"cmd/shop/main.go", "src/main/java/com/acme/shop/App.java"} <= entry
    assert result.summary["stats"]["parsed_files"] == len(files) - 1  # every .go/.java file except go.mod


def test_visibility_drives_public_api_for_breaking_change_checks():
    from app.code_review.engine import _public_api

    go_api = _public_api(GO_SERVER.decode(), "internal/server/server.go")
    assert {"Server", "Handler", "Server.Start"} <= set(go_api) and "helper" not in go_api
    java = "package a;\npublic class A {\n  public void open() {}\n  private void hidden() {}\n}\n"
    assert set(_public_api(java, "src/a/A.java")) == {"A", "A.open"}


def test_go_and_java_stack_frames_map_to_repository_files():
    from app.debugging.analysis import extract_frames, to_repo_path

    java = (
        "java.lang.IllegalStateException: empty cart\n"
        "\tat com.acme.shop.service.OrderService.total(OrderService.java:17)\n"
        "\tat com.acme.shop.service.OrderService$Inner.run(OrderService.java:30)\n"
        "\tat java.util.ArrayList.forEach(ArrayList.java:1596)\n"
    )
    go = (
        "panic: runtime error: index out of range\n\n"
        "goroutine 1 [running]:\n"
        "example.com/shop/internal/server.(*Server).Start(0xc000012345, 0x50)\n"
        "\t/home/ci/work/shop/internal/server/server.go:27 +0x1d\n"
        "    server_test.go:12: expected 2, got 3\n"
    )
    known = {
        "src/main/java/com/acme/shop/service/OrderService.java",
        "internal/server/server.go",
        "internal/server/server_test.go",
    }
    jf = extract_frames(java)
    assert [(f.function, f.line) for f in jf[:2]] == [("OrderService.total", 17), ("OrderService.run", 30)]
    assert to_repo_path(jf[0].path, known) == "src/main/java/com/acme/shop/service/OrderService.java"
    assert to_repo_path(jf[2].path, known) is None  # JDK frame
    gf = extract_frames(go)
    assert ("example.com/shop/internal/server.(*Server).Start", 27) == (gf[0].function, gf[0].line)
    assert to_repo_path(gf[0].path, known) == "internal/server/server.go"
    assert gf[1].path == "server_test.go" and gf[1].line == 12


def _review(path, source):
    from app.code_review.engine import ChangedFile, review_changes

    lines = source.splitlines()
    patch = f"@@ -0,0 +1,{len(lines)} @@\n" + "\n".join("+" + line for line in lines)
    findings, _ = review_changes([ChangedFile(path, "added", patch, source)], use_semgrep=False)
    return {(f.rule_id, f.line_start) for f in findings}


def test_go_review_rules():
    src = "\n".join(
        [
            "package db",  # 1
            'rows, err := db.Query(fmt.Sprintf("SELECT * FROM t WHERE id=%s", id))',  # 2
            'db.Exec("DELETE FROM t WHERE id=" + id)',  # 3
            'db.Query("SELECT * FROM t WHERE id=$1", id)',  # 4 safe
            "n, _ := strconv.Atoi(s)",  # 5
            "_ = f.Close()",  # 6
            "tls := &tls.Config{InsecureSkipVerify: true}",  # 7
            'cmd := exec.Command("sh", "-c", userInput)',  # 8
            'cmd2 := exec.Command("git", "status")',  # 9 safe
            "h := md5.Sum(data)",  # 10
            "for _, x := range xs {}",  # 11 safe (blank range var)
        ]
    )
    found = _review("internal/db/db.go", src)
    assert {("GO-SQL-FORMAT", 2), ("GO-SQL-FORMAT", 3), ("GO-IGNORED-ERROR", 5), ("GO-IGNORED-ERROR", 6)} <= found
    assert {("GO-TLS-INSECURE", 7), ("GO-SHELL-EXEC", 8), ("GO-WEAK-HASH", 10)} <= found
    assert not {r for r in found if r[1] in (4, 9, 11) and r[0].startswith("GO-")}


def test_java_review_rules():
    src = "\n".join(
        [
            "class Repo {",  # 1
            '  ResultSet r = st.executeQuery("SELECT * FROM t WHERE id=" + id);',  # 2
            '  PreparedStatement p = c.prepareStatement("SELECT * FROM t WHERE id=?");',  # 3 safe
            "  try { run(); } catch (IOException e) {}",  # 4
            "  catch (Exception e) { e.printStackTrace(); }",  # 5
            '  System.out.println("debug");',  # 6
            "  Runtime.getRuntime().exec(cmd);",  # 7
            "  ObjectInputStream in = new ObjectInputStream(socket.getInputStream());",  # 8
            '  MessageDigest md = MessageDigest.getInstance("MD5");',  # 9
            "}",
        ]
    )
    found = _review("src/main/java/a/Repo.java", src)
    expected = {
        ("JAVA-SQL-CONCAT", 2),
        ("JAVA-EMPTY-CATCH", 4),
        ("JAVA-PRINT-STACK-TRACE", 5),
        ("JAVA-PRINT-STACK-TRACE", 6),
        ("JAVA-RUNTIME-EXEC", 7),
        ("JAVA-DESERIALIZATION", 8),
        ("JAVA-WEAK-HASH", 9),
    }
    assert expected <= found
    assert not {r for r in found if r[1] == 3 and r[0].startswith("JAVA-")}
    # Console output in tests is fine.
    assert not {r for r in _review("src/test/java/a/RepoTest.java", src) if r[0] == "JAVA-PRINT-STACK-TRACE"}
