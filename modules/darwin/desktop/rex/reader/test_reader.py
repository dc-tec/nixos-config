"""Run with the reader's Nix environment, in a disposable local repository."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import main
import renderer
from rich.cells import cell_len


def text(result):
    return "\n".join("".join(s for _, s in row[2]) for row in result["rows"])


class Rendering(unittest.TestCase):
    def test_metadata_commands_and_links(self):
        raw = """---
title: A guide
verifiedBy:
 - src/api.go
---
## Setup

[Read](sibling.md#example)

{{< command label="configure" title="Sample" >}}
spec:
  size: "1Gi"
{{< /command >}}

{{< callout type="warning" title="Stop here" >}}
Check first.
{{< /callout >}}

{{< checklist title="Check" >}}
- Read this
{{< /checklist >}}"""
        doc = renderer.render(raw, 60)
        self.assertEqual(doc["refs"], [[4, "src/api.go"]])
        self.assertEqual(doc["links"], [[8, "Read", "sibling.md#example"]])
        self.assertEqual(doc["outline"][0][0], 6)
        for t in ("A guide", "YAML", "Sample", "Stop here", "☐  Read this"):
            self.assertIn(t, text(doc))
        self.assertNotIn("verifiedBy", text(doc))
        self.assertIn("verifiedBy", text(renderer.render(raw, 60, source=True)))

    def test_mermaid_layout_and_source(self):
        code = "~~~mermaid\nflowchart LR\nA-->B\n~~~"
        d = renderer.render(code, 40)
        self.assertIn("►", text(d))
        self.assertIn(" A ", text(d))
        self.assertIn(" B ", text(d))
        self.assertIn("A-->B", text(renderer.render(code, 40, source=True)))
        sequence = renderer.render(
            "~~~mermaid\nsequenceDiagram\nAlice->>Bob: Hello\n~~~", 70
        )
        self.assertIn("Hello", text(sequence))
        self.assertTrue(any(r[1] == "diagram" for r in sequence["rows"]))

    def test_unsupported_mermaid_preserves_code(self):
        raw = "~~~mermaid\ngantt\ntitle Build\n~~~"
        self.assertIn("preview unavailable", text(renderer.render(raw, 65)))
        self.assertIn("title Build", text(renderer.render(raw, 65)))

    def test_math_and_currency(self):
        raw = r"""Inline $x_1^2$ and \(y^2\) plus cost $3.50 or $4.00.

$$
\alpha=\frac{a}{b}+\sqrt{n^2}
$$

\[\sum_{i=1}^{n} x_i^2\]

~~~math
\beta \leq 3
~~~

Literal `$x_1$`"""
        value = text(renderer.render(raw, 76))
        for expected in (
            "x₁²",
            "y²",
            "$3.50",
            "$4.00",
            "α=a⁄b+√(n²)",
            "∑ᵢ₌₁ⁿxᵢ²",
            "β≤3",
            "$x_1$",
        ):
            self.assertIn(expected, value)
        self.assertIn(r"\frac{1}", text(renderer.render(r"$\frac{1}$", 48)))

    def test_table_width_and_lines(self):
        md = "|name|field|test|value|\n|---|---|---|---|\n|A|**long** value|B|C|"
        for width in (38, 70):
            doc = renderer.render(md, width)
            self.assertTrue(
                all(cell_len(line) <= width for line in text(doc).splitlines())
            )
            self.assertTrue(any(row[0] == 3 for row in doc["rows"]))

    def test_rendered_diff_with_hidden_change_and_style(self):
        old = "# Header\n\n**Ready**\n\n[Guide](a.md)"
        new = old.replace("**", "").replace("a.md", "b.md")
        doc = renderer.render(new, 60, old=old)
        self.assertEqual([r[3] for r in doc["rows"] if r[3] != " "], ["-", "+"])
        self.assertEqual(len(doc["hunks"]), 1)
        self.assertIn("a.md", text(renderer.render(new, 60, source=True, old=old)))
        self.assertTrue(
            renderer.render(old.replace("a.md", "b.md"), 60, old=old)["fallback"]
        )
        self.assertEqual(renderer.render(old, 60, old=old)["hunks"], [])

    def test_diff_includes_end_of_file_and_tabs(self):
        self.assertIn(
            "No newline", text(renderer.render("# Hello", 60, old="# Hello\n"))
        )
        self.assertIn("→", text(renderer.render("a\tb", 60, source=True, old="a   b")))

    def test_no_html_or_command_execution(self):
        with patch.object(renderer, "mermaid", side_effect=AssertionError):
            data = renderer.render(
                "~~~text\n{{< command >}}\nhello\n{{< /command >}}\n~~~\n\n<script>literal</script>\n\x1b[2J",
                60,
            )
        self.assertIn("{{< command >}}", text(data))
        self.assertIn("<script>literal", text(data))
        self.assertNotIn("\x1b", text(data))


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "docs root"
        self.root.mkdir()
        self.git("init", "-b", "main")
        self.doc = self.root / "file one.md"
        self.doc.write_text("# Old\n")
        (self.root / ".gitignore").write_text("*.local.md\n")
        self.git("add", ".")
        self.git("commit", "-m", "fixture")

    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                self.root,
                "-c",
                "user.name=Rex",
                "-c",
                "user.email=rex@example.org",
                *args,
            ],
            env=dict(main.ENV, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"),
            stderr=subprocess.PIPE,
        )

    def test_drafts_checkout_and_symlinks(self):
        private = self.root.parent / "private.md"
        private.write_text("outside")
        (self.root / "escape.md").symlink_to(private)
        (self.root / "plan.local.md").write_text("a draft")
        (self.root / "new.MD").write_text("a new file")
        self.assertEqual(main.listing(self.root, False), ["file one.md", "new.MD"])
        self.assertEqual(main.listing(self.root, True), ["plan.local.md"])
        for url in (
            "../private.md",
            "..%2Fprivate.md",
            "escape.md",
            "file:///private.md",
            "https://example.com/",
        ):
            with self.assertRaises(ValueError):
                main.follow(self.root, self.doc.name, url)
        self.assertEqual(
            main.follow(self.root, self.doc.name, "file%20one.md#example"),
            {"file": self.doc.name, "anchor": "example"},
        )

    def test_history_and_untracked(self):
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.doc.write_text("# Second\n")
        self.git("commit", "-am", "next")
        self.doc.write_text("# Staged\n")
        self.git("add", ".")
        self.doc.write_text("# Working\n")
        req = {
            "action": "render",
            "root": str(self.root),
            "file": self.doc.name,
            "width": 50,
            "diff": True,
            "base": "head",
        }
        doc = main.handle(req)
        self.assertIn("Second", text(doc))
        self.assertIn("Working", text(doc))
        self.assertNotIn("Staged", text(doc))
        for base in ("parent", "branch"):
            self.assertIn("Old", text(main.handle(dict(req, base=base))))
        (self.root / "draft.md").write_text("# New")
        doc = main.handle(dict(req, file="draft.md"))
        self.assertEqual(doc["rows"][0][-1], "+")
        self.assertIn("new file", doc["base"])

    def test_linked_worktree(self):
        linked = self.root.parent / "linked"
        self.git("worktree", "add", "--detach", linked, "HEAD")
        (linked / "sub").mkdir()
        self.assertEqual(main.project(linked / "sub"), linked)
        (linked / self.doc.name).write_text("# Linked")
        doc = main.handle(
            {
                "action": "render",
                "root": str(linked),
                "file": self.doc.name,
                "width": 70,
            }
        )
        self.assertIn("Linked", text(doc))
        self.assertNotIn("Old", text(doc))

    def test_editor_position(self):
        req = {
            "action": "edit",
            "root": str(self.root),
            "file": self.doc.name,
            "session": "s",
            "window": "w",
            "line": 27,
        }
        with patch.object(main.ws, "api") as api:
            main.handle(req)
        cmd = api.call_args.kwargs["layout"]["block"]["options"]["command"]
        self.assertIn("+27", cmd)
        self.assertEqual(cmd[-1], str(self.doc))


if __name__ == "__main__":
    unittest.main()
