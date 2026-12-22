"""Test Rex discovery and routing with temporary Git repositories."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent / "files"))
import kubebao as kb
import projects as p
import workspaces as ws


class Projects(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        work = home / "projects/work"
        personal = home / "projects/personal"
        mocks = patch.multiple(
            p,
            HOME=home,
            ROOTS=(work, personal),
            SCRATCH=home / ".t3/scratch",
            EXCLUDED=home / "projects/secretz",
        )
        mocks.start()
        self.addCleanup(mocks.stop)
        self.root = work / "kubebao" / "repo 'one'"
        self.root.mkdir(parents=True)
        self.link = personal / "linked tree"
        self.detached = home / ".t3/worktrees/checkout ü"
        self.git("init", "--initial-branch=main")
        self.git(
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "--no-gpg-sign",
            "-m",
            "fixture",
        )
        self.git("worktree", "add", "-b", "feature/demo", self.link)
        self.git("worktree", "add", "--detach", self.detached)

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        subprocess.run(
            ["git", "-C", self.root, *args], env=env, check=True, capture_output=True
        )

    def rows(self, *panes):
        with ThreadPoolExecutor(2) as pool:
            return {Path(row["id"]): row for row in p.index(pool, panes)}

    def test_kubebao_context(self):
        roots = {"Lifecycle Operator": self.root}
        for path in (self.root, self.link, self.detached):
            self.assertEqual(kb.identify(path, roots), ("Lifecycle Operator", path))
        with self.assertRaises(ValueError):
            kb.identify(p.HOME, roots)
        (self.link / "test.go").write_text("package test")
        self.git("-C", self.link, "add", "test.go")
        self.assertIn("test.go", kb.changed_files(self.link))

    def test_context_returns_to_its_original_pane(self):
        win = {
            "window_id": "tab",
            "focused_block_id": "editor",
            "layers": [{"blocks": [{"block_id": "editor"}, {"block_id": "shell"}]}],
        }
        view = {"active_window_id": "tab", "windows": [win]}
        with (
            patch.object(kb, "repositories", return_value={"Runtime": self.root}),
            patch.object(ws, "api", return_value=view) as api,
            patch.object(
                ws, "rex", return_value={"foreground": {"cwd": str(self.link)}}
            ),
        ):
            request = {"session": "platform", "view": "context"}
            self.assertEqual(kb.open_view(request), {})
            method, kwargs = api.call_args
            self.assertEqual(method, ("new_layer",))
            block = kwargs["layout"]["block"]
            self.assertEqual(block["options"]["return_block"], "editor")
            self.assertEqual(block["options"]["checkout"], str(self.link))
            win["layers"].append({"blocks": [dict(block, block_id="panel")]})
            kb.open_view(request)
            api.assert_called_with(
                "focus_block", session_id="platform", block_id="panel"
            )

    def test_kubebao_review_head(self):
        latest = {"head": "old", "status": "complete", "findings": 0}
        pull = {"latest_review": latest}
        self.assertEqual(kb.review_status(pull, "new"), "Review stale")
        latest.update(head="new", status="failed")
        self.assertEqual(kb.review_status(pull, "new"), "Review failed")
        latest.update(status="complete")
        self.assertEqual(kb.review_status(pull, "new"), "Reviewed · 0 findings")
        pull["jobs"] = [{"head": "new", "state": "running"}]
        self.assertEqual(kb.review_status(pull, "new"), "Review running")
        self.assertEqual(kb.review_status(None, "new"), "Desk unavailable")

    def test_kubebao_threads_and_ci_are_independent(self):
        pr = {
            "number": 15,
            "title": "Fix",
            "headRefName": "topic",
            "headRefOid": "new",
            "reviewThreads": {"totalCount": 72, "nodes": [{"isResolved": False}]},
            "commits": {
                "nodes": [
                    {
                        "commit": {
                            "oid": "old",
                            "statusCheckRollup": {"state": "SUCCESS"},
                        }
                    }
                ]
            },
        }
        rec = (
            {"latest_review": {"head": "new", "status": "complete", "findings": 0}},
            {"findings": []},
            {"items": []},
        )
        row = kb.pull_row(
            "Lifecycle Operator",
            "https://github.com/kubebao/openbao-operator",
            pr,
            False,
            "http://127.0.0.1:7341",
            rec,
            "old",
        )
        self.assertIn("CI unknown", row["detail"])
        self.assertIn("1+ unresolved", row["detail"])
        self.assertEqual(row["tone"], "amber")

    def test_kubebao_local_only(self):
        with (
            patch.object(kb, "repositories", return_value={"Runtime": self.root}),
            patch.object(kb, "read_desk") as desk,
            patch.object(kb.subprocess, "run", wraps=subprocess.run) as run,
        ):
            pages = kb.snapshot(self.link)["pages"]
            desk.assert_not_called()
            self.assertTrue(
                all(call.args[0][0] == "git" for call in run.call_args_list)
            )
            self.assertEqual(pages["Projects"][0]["badge"], "Local")

    def test_kubebao_outage(self):
        with (
            patch.object(
                kb, "repositories", return_value={"Lifecycle Operator": self.root}
            ),
            patch.object(kb, "read_desk", return_value=None),
            patch.object(kb, "github", return_value={}),
        ):
            pages = kb.snapshot()["pages"]
            for name in (
                "Projects",
                "Pulls",
                "Releases",
                "Security",
                "Work",
                "Decisions",
            ):
                self.assertEqual(pages[name][0]["badge"], "Offline")

    def test_workspace_catalog(self):
        projects = p.HOME / "projects"
        public = p.HOME / "workspaces.json"
        private = p.HOME / "workspaces.local.json"
        tab = {"tabs": {"Editor": str(self.root.relative_to(projects))}}
        public.write_text(json.dumps({"Platform": tab}))
        with patch.multiple(ws, ROOT=projects, CONFIG=public, PRIVATE_CONFIG=private):
            self.assertEqual(list(ws.catalog()), ["Platform"])
            customer = projects / "work/client"
            repo = customer / "project with spaces"
            (repo / ".git").mkdir(parents=True)
            (customer / "notes").mkdir()
            (customer / "link").symlink_to(repo)
            private.write_text(json.dumps({"Customer": {"directory": "work/client"}}))
            self.assertEqual(
                ws.catalog(),
                {
                    "Platform": [("Editor", self.root, "editor")],
                    "Customer": [(repo.name, repo, "editor")],
                },
            )
            private.write_text(json.dumps({"Other": tab}))
            with self.assertRaises(ValueError):
                ws.catalog()

    def test_git_paths_and_branches(self):
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        self.assertIn("repo 'one'  ·  feature/demo", rows[self.link]["title"])
        self.assertIn("detached ", rows[self.detached]["title"])
        self.assertEqual(rows[self.root]["icon"], "folder")
        self.assertEqual(rows[self.link]["icon"], "branch")

    def test_routing_worktrees_and_nested_activity(self):
        lab = self.root / "lab"
        lab.mkdir()
        routes = {
            self.root: ("Platform", "Recovery", "editor"),
            lab: ("Operations", "Recovery Lab", "shell"),
        }
        for path in (self.link, self.detached):
            checkout = p.resolve(path, [], False, routes)
            self.assertEqual(checkout["workspace"], "Platform")
            self.assertEqual(checkout["layout"], "editor")
            self.assertEqual(checkout["label"], "Recovery · " + checkout["branch"])
        opened = [{"cwd": lab, "program": "zsh", "block": "lab"}]
        self.assertFalse(p.resolve(self.root, opened, False, routes)["panes"])
        activity = p.resolve(lab, opened, False, routes)
        self.assertEqual(activity["workspace"], "Operations")
        self.assertEqual(activity["panes"][0]["block"], "lab")

    def test_stale_and_excluded_worktrees(self):
        self.git("worktree", "add", "--detach", p.EXCLUDED / "private")
        self.detached.rename(self.detached.with_name("unregistered"))
        self.assertEqual(set(self.rows()), {self.root, self.link})
        with self.assertRaises(ValueError):
            p.resolve(self.detached, [], False)
        with self.assertRaises(ValueError):
            p.resolve(p.EXCLUDED / "private", [], False)

    def test_new_worktree_and_duplicates(self):
        self.git("worktree", "add", "-b", "feature/more", p.ROOTS[0] / ".worktrees/new")
        with ThreadPoolExecutor(2) as pool:
            rows = p.index(pool, [])
        self.assertEqual(len(rows), 4)
        self.assertEqual(len({r["id"] for r in rows}), 4)

    def test_existing_panes_and_nested_repo(self):
        first = {"cwd": self.link / "subdir", "program": "nvim", "block": "one"}
        second = {"cwd": self.link, "program": "zsh", "block": "two"}
        rows = self.rows(first, second)
        self.assertEqual(next(iter(rows)), self.link)
        self.assertEqual(rows[self.link]["detail"], "Open · nvim, zsh")
        self.assertEqual(len(p.resolve(self.link, [first, second], False)["panes"]), 2)
        (first["cwd"] / ".git").mkdir(parents=True)
        self.assertEqual(p.resolve(self.link, [first], False)["panes"], [])

    def test_status_and_origin(self):
        self.assertEqual(p.resolve(self.root, [], True)["status"], "Clean")
        (self.root / "new file").touch()
        self.git("remote", "add", "origin", "git@example.org:org/project.git")
        result = p.resolve(self.root, [], True)
        self.assertEqual(result["status"], "1 change")
        self.assertEqual(result["url"], "https://example.org/org/project")
        self.assertNotIn("status", p.resolve(self.root, [], False))

    def test_web_paths(self):
        for url in [
            "https://user:pass@example.org/x/y.git?key=abc",
            "ssh://git@example.org/x/y.git",
        ]:
            self.assertEqual(p.web_url(url), "https://example.org/x/y")
        for url in [
            "file:///tmp/foo",
            "weird/path",
            "ssh://example.org/../../root",
            "javascript:void(0)",
        ]:
            self.assertIsNone(p.web_url(url))

    def test_project_folders_and_scratch(self):
        folder = p.ROOTS[1] / "lesson"
        folder.mkdir()
        (p.ROOTS[1] / "alias").symlink_to(self.root)
        scratch = p.SCRATCH / "task"
        scratch.mkdir(parents=True)
        self.assertNotIn(scratch, self.rows())
        rows = self.rows({"cwd": scratch, "program": "zsh"})
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[folder]["detail"], "Folder")
        self.assertIn(scratch, rows)


if __name__ == "__main__":
    unittest.main()
