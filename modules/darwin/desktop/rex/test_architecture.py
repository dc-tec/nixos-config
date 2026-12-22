"""Exercise the Architecture Explorer against local Git and Review Desk fixtures."""

import json
import sys
from pathlib import Path
from unittest.mock import patch

from test_impact import GitFixture

sys.path.insert(0, str(Path(__file__).parent.resolve() / "files"))
import architecture as arch
import impact as im
import kubebao as kb
import workspaces as ws


class Architecture(GitFixture):
    def test_graph_uses_module_boundary_and_reverses_test_imports(self):
        module = "example.org/m"
        files = {
            "a.go": {"Imports": {module + "/prod": 5, module + "ore/other": 6}},
            "a_test.go": {"Imports": {module + "/prod": 2, module + "/fixture": 3}},
            "prod/read.go": {"Imports": {module + "/missing": 3}},
            "fixture/f.go": {},
        }
        groups, edges = arch.graph(files, module)

        def links(package):
            return {
                r["title"]: r
                for r in arch.link_rows(
                    "Console",
                    package,
                    groups,
                    edges[package],
                    {".": "Entry", "prod": "Storage"},
                )
            }

        root = links(".")
        self.assertEqual(set(root), {"prod", "fixture"})
        self.assertEqual(root["prod"]["badge"], "Imports")
        self.assertEqual(root["prod"]["source"]["line"], 5)
        self.assertIn("Desk areas Entry → Storage", root["prod"]["lines"])
        self.assertEqual(root["fixture"]["badge"], "Test uses")
        self.assertEqual(links("fixture")["."]["badge"], "Used by test")
        self.assertEqual(links("prod")["."]["target"], ".")
        self.assertNotIn("target", links("prod")["missing"])

    def test_linked_checkout_local_edits_and_revision_change(self):
        tree = self.root / "linked checkout"
        self.git(self.client, "worktree", "add", "--detach", tree, "HEAD")
        (tree / "api/read_test.go").write_text(
            "package api\nfunc helperTest(){}\nfunc TestRead(){}\n"
        )
        for path in ("other", "nested", "testdata"):
            (tree / path).mkdir()
            (tree / path / "file.go").write_text("package p\nfunc Bad(")
        (tree / "nested/go.mod").write_text("module example.org/nested\n")
        req = {"checkout": str(tree), "directory": "api"}
        with patch.object(kb, "read_desk", side_effect=AssertionError):
            data = arch.snapshot(req)
        nodes = data["pages"]["Packages"]
        self.assertEqual(
            [(n["key"], n["badge"]) for n in nodes],
            [("api", "Changed"), ("other", "Partial")],
        )
        self.assertEqual(data["scope"], im.CLIENT)
        req.update(head=data["head"], package="api")
        details = arch.details(req)
        self.assertEqual([r["title"] for r in details["Tests"]], ["TestRead"])
        self.assertEqual(details["Tests"][0]["source"]["symbol"], "TestRead")
        self.assertEqual(details["Code"][0]["source"]["line"], 2)
        self.assertEqual(details["History"][0]["title"], "fixture")
        self.git(tree, "commit", "--allow-empty", "-m", "next")
        with self.assertRaisesRegex(ValueError, "HEAD changed"):
            arch.details(req)

    def test_historical_code_and_tests_require_unique_current_symbols(self):
        files = {
            "api/read.go": {"Symbols": {"T.Read": 6, "A.Close": 9, "B.Close": 11}},
            "check/run_test.go": {"Symbols": {"TestRead": 123}},
        }
        decision = {
            "id": "v1",
            "question": "What can read?",
            "owner": "Client",
            "permits": "Read",
            "holds": "Write",
            "code": [
                {"symbol": s, "path": "api/read.go", "line": 88}
                for s in ("Read", "Close", "Removed")
            ],
            "tests": [{"symbol": "TestRead", "path": "check/run_test.go", "line": 88}],
        }
        row = arch.decision_row(
            arch.LIFECYCLE,
            "http://localhost",
            {"freshness": "stale", "verified_at": "a" * 40},
            decision,
            files,
        )
        self.assertEqual(row["badge"], "Stale")
        self.assertEqual(set(row["packages"]), {"api", "check"})
        self.assertIn("2 unresolved", row["detail"])
        self.assertEqual([s["line"] for s in row["sites"]], [6, 123])

    def test_source_preview_resolves_again_after_edit(self):
        req = {
            "repo": im.CLIENT,
            "file": "api/client.go",
            "line": 2,
            "symbol": "Report",
            "window": "w",
            "session": "s",
        }
        path = self.client / "api/client.go"
        path.write_text("\n\n" + self.code)
        with patch.object(ws, "api") as api:
            im.open_source(req)
            cmd = api.call_args.kwargs["layout"]["block"]["options"]["command"]
            self.assertIn("+4", cmd)
            self.assertIn("-M", cmd)
            path.write_text("package api\n")
            with self.assertRaises(ValueError):
                im.open_source(req)
            api.assert_called_once()

    def test_desk_fallbacks_preserve_graph(self):
        self.roots[arch.LIFECYCLE] = self.roots.pop(im.CLIENT)
        with patch.object(kb, "read_desk", side_effect=AssertionError):
            self.assertEqual(arch.snapshot({})["status"], "Module mismatch")
        (self.client / "go.mod").write_text(
            "module github.com/kubebao/openbao-operator\n"
        )
        for response, status in (
            (None, "Desk offline"),
            ({"repo": "another"}, "Desk mismatch"),
            ({"repo": "kubebao/openbao-operator"}, "Desk unavailable"),
        ):
            with patch.object(kb, "read_desk", return_value=response):
                result = arch.snapshot({})
            self.assertEqual(result["status"], status)
            self.assertEqual(result["pages"]["Packages"][0]["key"], "api")
            self.assertEqual(result["pages"]["Decisions"], [])

    def test_desk_evidence_is_scoped_to_area_revision_and_exact_package(self):
        repo = "kubebao/openbao-operator"
        head = "1" * 40
        folder = self.root / head
        area = folder / "areas" / "1"
        area.mkdir(parents=True)
        inventory = {
            "commit": head,
            "repo": repo,
            "areas": [{"name": "API", "packages": ["api"]}],
        }
        (folder / "inventory.json").write_text(json.dumps(inventory))
        run = {
            "area": "API",
            "commit": head,
            "status": "complete",
            "map": {
                "components": [{"key": "api", "responsibility": "Provides clients."}]
            },
        }
        (area / "run.json").write_text(json.dumps(run))
        drift = {
            "repo": repo,
            "baseline": head,
            "status": "stale",
            "design_signals": [
                {
                    "pr": 31,
                    "commit": head,
                    "run": "sample",
                    "title": "Add clients",
                    "paths": ["api/client.go"],
                }
            ],
            "areas": [
                {
                    "name": "API",
                    "records": [
                        {
                            "kind": "invariant",
                            "name": "Read only",
                            "status": "stale",
                            "reviewed_at": head,
                            "citations": [{"path": "api/client.go"}],
                        }
                    ],
                }
            ],
        }
        finding = {
            "id": 1,
            "state": "changed",
            "path": "api/sub/file.go",
            "title": "Saved",
            "severity": "low",
            "source": "Desk",
            "scan_revision": head,
        }
        desk = {
            "architecture/drift": drift,
            "scan-findings": {"findings": [finding, dict(finding, state="closed")]},
        }
        pages = {"Decisions": [], "History": [], "Findings": []}
        with patch.object(arch, "MAPS", self.root):
            status, components, _ = arch.desk_pages(
                arch.LIFECYCLE, desk, {"api/client.go": {}}, pages
            )
            self.assertIn("Map stale", status)
            self.assertEqual(components["api"], ("API", "Provides clients."))
            self.assertTrue(pages["Decisions"][0]["invariant"])
            self.assertEqual(pages["History"][0]["packages"], {"api": True})
            self.assertEqual(
                [r["packages"] for r in pages["Findings"]], [{"api/sub": True}]
            )
            (area / "run.json").write_text(json.dumps(dict(run, commit="2" * 40)))
            self.assertEqual(arch.responsibilities(drift)["api"], ("API", ""))
            (folder / "inventory.json").write_text(
                json.dumps(dict(inventory, repo="wrong"))
            )
            self.assertEqual(arch.responsibilities(drift), {})

    def test_overview_selection_and_overlay_reuse(self):
        block = {"block_id": "review", "label": "KubeBao", "flavor": kb.FLAVOR}
        win = {
            "window_id": "win",
            "focused_block_id": "review",
            "layers": [{"blocks": [block]}],
        }
        view = {"windows": [win], "active_window_id": "win"}
        sessions = {"sessions": [{"session_id": "abc", "label": kb.OVERVIEW}]}
        req = {"view": "explore", "repo": "Console"}
        with (
            patch.object(ws, "rex", return_value=sessions),
            patch.object(ws, "api", return_value=view) as api,
        ):
            kb.open_view(req)
            panel = api.call_args.kwargs["layout"]["block"]
            self.assertEqual(panel["flavor"], kb.ARCHITECTURE)
            self.assertEqual(panel["options"]["checkout"], str(self.consumer))
            self.assertEqual(panel["options"]["return_block"], "review")
            win["layers"].append({"blocks": [dict(panel, block_id="arch")]})
            kb.open_view(req)
            api.assert_called_with("focus_block", session_id="abc", block_id="arch")
