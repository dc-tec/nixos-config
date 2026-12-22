"""Exercise the impact index against local Git fixtures without any network."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).parent.resolve()
sys.path.insert(0, str(HERE / "files"))
import impact as im
import kubebao as kb
import workspaces as ws


class GitFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        index = Path(temp.name) / "impact-index"
        subprocess.run(
            ["go", "build", "-o", index, "."],
            cwd=HERE / "impact-index",
            env=im.ENV,
            check=True,
        )
        helper = patch.object(im, "INDEX", index)
        helper.start()
        cls.addClassCleanup(helper.stop)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.client = self.root / "operator client"
        self.consumer = self.root / "console"
        self.roots = {im.CLIENT: self.client, "Console": self.consumer}
        self.enterContext(
            patch.object(kb, "repositories", side_effect=lambda: self.roots.copy())
        )
        for folder in self.roots.values():
            folder.mkdir()
            self.git(folder, "init", "-b", "main")
        (self.client / "go.mod").write_text(f"module {im.MODULE}\n\ngo 1.24\n")
        (self.client / "api").mkdir()
        self.code = "package api\nfunc Report() int { return helper() }\nfunc helper() int { return 1 }\n"
        (self.client / "api/client.go").write_text(self.code)
        self.commit(self.client)
        self.pin = im.rev(self.client, "HEAD")
        self.mod = f"module example.org/app\n\ngo 1.24\nrequire {im.MODULE} v0.2.1-0.20261222120100-{self.pin[:12]}\n"
        (self.consumer / "go.mod").write_text(self.mod)
        self.app = f'package app\nimport obs "{im.MODULE}/api"\nfunc Run() int {{ return obs.Report() }}\n'
        (self.consumer / "main.go").write_text(self.app)
        (self.consumer / "app_test.go").write_text(
            self.app.replace("Run()", "TestView()")
        )
        (self.consumer / "README.md").write_text("# Test\nSee api.Report for results\n")
        self.commit(self.consumer)

    def git(self, folder, *args):
        env = dict(im.ENV, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        return subprocess.check_output(
            [
                "git",
                "-C",
                folder,
                "-c",
                "user.name=Rex",
                "-c",
                "user.email=rex@example.org",
                *args,
            ],
            env=env,
            stderr=subprocess.PIPE,
        )

    def commit(self, folder):
        self.git(folder, "add", ".")
        self.git(folder, "commit", "-m", "fixture")


class Impact(GitFixture):
    def snapshot(self, checkout=""):
        return im.snapshot(checkout)["pages"]

    def test_exact_pin_and_separate_sources(self):
        pages = self.snapshot()
        self.assertEqual(pages["Consumers"][0]["badge"], "At HEAD")
        self.assertEqual(pages["Symbols"], [])
        self.assertEqual(
            pages["Code"][0]["source"],
            {"repo": "Console", "file": "main.go", "line": 3},
        )
        self.assertEqual(pages["Docs"][0]["source"]["line"], 2)
        self.assertIn("TestView", pages["Tests"][0]["lines"][-1])

    def test_same_git_tree_tag_and_local_edits(self):
        self.git(self.client, "tag", "v0.2.0")
        (self.consumer / "go.mod").write_text(
            self.mod.split(" v0.2.1-")[0] + " v0.2.0\n"
        )
        self.git(self.client, "commit", "--allow-empty", "-m", "other commit")
        self.assertEqual(self.snapshot()["Consumers"][0]["badge"], "Same tree")
        (self.client / "api/client.go").write_text(
            self.code.replace("return 1", "return 2")
        )
        (self.client / "api/new.go").write_text("package api\nfunc New(){}\n")
        pages = self.snapshot()
        self.assertEqual(pages["Consumers"][0]["badge"], "Local edits")
        self.assertEqual(pages["Code"][0]["badge"], "Via call")
        self.assertIn("Report → helper", pages["Tests"][0]["lines"])
        self.assertEqual({r["badge"] for r in pages["Symbols"]}, {"Added", "Via call"})

    def test_linked_client_and_consumer_worktrees(self):
        client, app = self.root / "topic", self.root / "detached"
        self.git(self.client, "worktree", "add", "--detach", client)
        self.git(self.consumer, "worktree", "add", "--detach", app)
        (client / "api/client.go").write_text("package api\n")
        self.git(client, "add", "api/client.go")
        (app / "main.go").write_text(
            self.app + "func More() int { return obs.Report() }\n"
        )
        pages = self.snapshot(client)
        self.assertEqual(pages["Code"][0]["badge"], "Removed")
        self.assertEqual(pages["Code"][0]["tone"], "red")
        self.assertNotIn("source", pages["Symbols"][0])
        self.assertEqual(len(self.snapshot(app)["Code"][0]["sites"]), 2)
        self.assertEqual(self.snapshot()["Code"][0]["badge"], "Reference")

    def test_equivalent_history_and_direct_edit(self):
        self.git(self.client, "commit", "--allow-empty", "-m", "squash")
        (self.client / "api/client.go").write_text(
            self.code.replace("return helper()", "return 3")
        )
        self.commit(self.client)
        pages = self.snapshot()
        self.assertIn("same tree", str(pages["Consumers"][0]["lines"]))
        self.assertEqual(pages["Code"][0]["badge"], "Edited")
        self.assertEqual(pages["Symbols"][0]["source"]["repo"], im.CLIENT)

    def test_missing_pin_replacement_and_invalid_source(self):
        mod = self.consumer / "go.mod"
        mod.write_text(self.mod.replace(self.pin[:12], "deadbeeef123"))
        self.assertEqual(self.snapshot()["Consumers"][0]["badge"], "Unknown")
        mod.write_text(self.mod + f"replace {im.MODULE} => ../different\n")
        pages = self.snapshot()
        self.assertEqual(pages["Consumers"][0]["badge"], "Replaced")
        self.assertEqual(pages["Code"][0]["badge"], "Unknown")
        mod.write_text("module example.org/app\n")
        self.assertEqual(self.snapshot()["Consumers"][0]["badge"], "No pin")
        mod.write_text(self.mod)
        (self.consumer / "main.go").write_text("package incomplete\nfunc Broken(")
        self.assertEqual(self.snapshot()["Consumers"][0]["badge"], "Unknown")

    def test_nested_modules_and_source_boundary(self):
        nested = self.consumer / "sub"
        nested.mkdir()
        (nested / "go.mod").write_text("module example.org/sub\n")
        (nested / "main.go").write_text("invalid")
        self.assertEqual(self.snapshot()["Consumers"][0]["badge"], "At HEAD")
        (self.consumer / "link.go").symlink_to(self.client / "api/client.go")
        for file in ("link.go", "../operator client/go.mod", "/tmp/test.go"):
            with self.assertRaises(ValueError):
                im.source_file(self.consumer, file)

    def test_impact_action_keeps_origin_and_reuses_overlay(self):
        base = {"label": "KubeBao", "flavor": kb.FLAVOR, "block_id": "base"}
        win = {
            "window_id": "win",
            "focused_block_id": "base",
            "layers": [{"blocks": [base]}],
        }
        view = {"windows": [win], "active_window_id": "win"}
        with (
            patch.object(ws, "api", return_value=view) as api,
            patch.object(ws, "rex") as rex,
        ):
            req = {"view": "impact", "session": "platform"}
            kb.open_view(req)
            block = api.call_args.kwargs["layout"]["block"]
            self.assertEqual(block["options"]["return_block"], "base")
            self.assertEqual(block["flavor"], kb.IMPACT)
            win["layers"].append({"blocks": [dict(block, block_id="overlay")]})
            kb.open_view(req)
            api.assert_called_with(
                "focus_block", session_id="platform", block_id="overlay"
            )
            rex.assert_not_called()


if __name__ == "__main__":
    unittest.main()
