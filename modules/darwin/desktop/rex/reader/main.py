"""Local-only backend for the Rex Markdown reader."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), os.environ.get("REX_READER_LIB", str(HERE.parent / "files"))]
import workspaces as ws

FLAVOR = "org.roel.markdown"
MARKDOWN = (".md", ".markdown", ".mdx")
SKIP = {".git", ".direnv", "node_modules", "vendor", ".venv", "__pycache__", ".cache"}
SKIP_DRAFTS = {"dist", "target", "build", "bin", "release-lines", "result"}
LIMIT = 1024 * 1024
ENV = dict(
    os.environ,
    GIT_NO_LAZY_FETCH="1",
    GIT_OPTIONAL_LOCKS="0",
    GIT_NO_REPLACE_OBJECTS="1",
    GIT_TERMINAL_PROMPT="0",
)


def git(cwd, *args):
    return subprocess.check_output(
        ["git", "-c", "core.fsmonitor=false", "-C", cwd, *args],
        env=ENV,
        stderr=subprocess.DEVNULL,
        timeout=4,
    )


def project(cwd):
    try:
        return Path(
            git(cwd, "rev-parse", "--show-toplevel").decode().rstrip("\n")
        ).resolve()
    except subprocess.CalledProcessError:
        return cwd


def local(root, name):
    if (
        not name
        or Path(name).is_absolute()
        or re.search(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", name)
    ):
        raise ValueError("Invalid local path")
    path = Path(os.path.normpath(root / name))
    if not path.is_relative_to(root) or path.resolve() != path:
        raise ValueError("Path leaves checkout or follows a symlink")
    return path


def document(root, name):
    path = local(root, name)
    if (
        path.suffix.lower() not in MARKDOWN
        or not path.is_file()
        or path.stat().st_size > LIMIT
    ):
        raise ValueError("Choose a local Markdown file up to 1 MiB")
    return path


def candidates(root, drafts):
    if (root / ".git").exists():
        flags = ["--others", "--ignored"] if drafts else ["--cached", "--others"]
        data = git(
            root,
            "ls-files",
            "-z",
            "--exclude-standard",
            *flags,
            "--",
            *(":(icase)*" + s for s in MARKDOWN),
        )
        yield from data.decode(errors="replace").split("\0")
    elif not drafts:
        for folder, dirs, files in os.walk(root, onerror=None):
            dirs[:] = (
                [d for d in dirs if d not in SKIP and not d.startswith(".")]
                if root not in (Path.home(), Path("/"))
                else []
            )
            for name in files:
                if name.lower().endswith(MARKDOWN):
                    yield str((Path(folder) / name).relative_to(root))


def listing(root, drafts):
    names = set()
    for name in candidates(root, drafts):
        if drafts and (
            name.startswith(".") or SKIP_DRAFTS.intersection(Path(name).parts[:-1])
        ):
            continue
        if not name or SKIP.intersection(Path(name).parts):
            continue
        try:
            document(root, name)
        except (ValueError, OSError):
            continue
        names.add(name)
    return sorted(
        names, key=lambda p: (p.lower() != "readme.md", p.count("/"), p.casefold())
    )


def follow(root, name, href):
    link = urlsplit(href)
    if link.scheme or link.netloc or link.query:
        raise ValueError("Only local document links are available")
    dest = unquote(link.path)
    if not dest:
        path = document(root, name)
    else:
        if dest.startswith("/"):
            raise ValueError("Choose a relative link")
        current = document(root, name)
        path = None
        # Hugo treats foo.md as foo/ when resolving relative page links.
        bases = [current.parent]
        if (
            current.stem not in ("index", "_index")
            and (root / "website/content").is_dir()
        ):
            bases.append(current.with_suffix(""))
        for base in bases:
            for suffix in ("", ".md", "/index.md", "/_index.md", "/README.md"):
                rel = str(base.relative_to(root) / (dest.rstrip("/") + suffix))
                try:
                    path = document(root, rel)
                    break
                except (ValueError, OSError):
                    continue
            if path:
                break
        if not path:
            raise ValueError("No matching document in this checkout")
    return {"file": str(path.relative_to(root)), "anchor": unquote(link.fragment)}


def baseline(root, name, base):
    if not (root / ".git").exists():
        raise ValueError("Diff requires a Git checkout")
    try:
        if base == "branch":
            try:
                ref = (
                    git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
                    .decode()
                    .strip()
                )
            except subprocess.CalledProcessError:
                ref = "origin/main"
            sha = git(root, "merge-base", "HEAD", ref).decode().strip()
            label = "merge base with " + ref
        else:
            label = {"head": "HEAD", "parent": "HEAD^"}[base]
            sha = (
                git(root, "rev-parse", "--verify", label + "^{commit}").decode().strip()
            )
    except subprocess.CalledProcessError as e:
        if base == "head" and not git(
            root, "ls-files", "--stage", "--", ":(literal)" + name
        ):
            return "New file", ""
        raise ValueError("Comparison revision unavailable") from e
    label += " " + sha[:8]
    entry = git(root, "ls-tree", "-z", sha, "--", ":(literal)" + name)
    if not entry:
        return label + " · new file", ""
    mode, kind, oid = entry.split(b"\t", 1)[0].decode().split()
    if (
        not mode.startswith("100")
        or kind != "blob"
        or int(git(root, "cat-file", "-s", oid)) > LIMIT
    ):
        raise ValueError("Unsupported Git file")
    return label, git(root, "cat-file", "blob", oid).decode()


def floating(req, block):
    ws.api(
        "new_layer",
        session_id=req["session"],
        window_id=req["window"],
        bounds=[0.04, 0.04, 0.92, 0.92],
        layout={"block": block},
        focus=True,
    )


def launch(req):
    sid = req["session"]
    view = ws.api("view", session_id=sid)
    wid = req.get("window") or view["active_window_id"]
    win = next(w for w in view["windows"] if w["window_id"] == wid)
    for layer in win["layers"]:
        for block in layer["blocks"]:
            if block["flavor"] == FLAVOR:
                ws.api("focus_block", session_id=sid, block_id=block["block_id"])
                return {}
    bid = req.get("block") or win["focused_block_id"]
    proc = ws.rex("block", "call", "-b", bid, "process").get("foreground") or {}
    if not proc.get("cwd"):
        raise ValueError("Open the reader from a local terminal")
    cwd = Path(proc["cwd"]).resolve(strict=True)
    root = project(cwd)
    opts = {"root": str(root), "session": sid, "window": wid, "return_block": bid}
    floating(opts, {"flavor": FLAVOR, "label": "Markdown", "options": opts})
    return {}


def open_file(root, req, path):
    edit = req["action"] == "edit"
    if not edit:
        path = local(root, req["ref"])
        if req["action"] == "explore":
            import kubebao as kb

            kb.identify(root, kb.repositories())
            if not (path.is_dir() or (path.is_file() and path.suffix == ".go")):
                raise ValueError("Choose a Go reference in a KubeBao repository")
            folder = path if path.is_dir() else path.parent
            # Rex doesn't expose the owning block ID to all plugin contexts.
            view = ws.api("view", session_id=req["session"])
            origin = next(
                block["block_id"]
                for window in view["windows"]
                if window["window_id"] == req["window"]
                for layer in window["layers"]
                for block in layer["blocks"]
                if block["flavor"] == FLAVOR
            )
            opts = {
                "session": req["session"],
                "window": req["window"],
                "return_block": origin,
                "checkout": str(root),
                "directory": str(folder.relative_to(root)),
            }
            floating(
                req,
                {"flavor": kb.ARCHITECTURE, "label": "Architecture", "options": opts},
            )
            return {}
        if not path.is_file() or path.suffix.lower() not in (
            ".go",
            ".yaml",
            ".yml",
            ".json",
            ".toml",
            ".ts",
            ".tsx",
            ".py",
            ".md",
            ".sh",
            ".rs",
            ".proto",
        ):
            raise ValueError("Choose a source file")
    flags = (
        []
        if edit
        else [
            "--clean",
            "-i",
            "NONE",
            "-n",
            "-M",
            "-R",
            "--cmd",
            "set runtimepath=$VIMRUNTIME packpath=$VIMRUNTIME",
            "+nnoremap <silent> q <Cmd>quit<CR>",
        ]
    )
    line = max(1, int(req["line"])) if edit else 1
    editor = ws.terminal(
        root,
        "nvim",
        *flags,
        "--cmd",
        "set nomodeline",
        f"+{line}",
        "+normal! zz",
        "--",
        str(path),
    )
    floating(req, editor["block"])
    return {}


def handle(req):
    action = req["action"]
    if action == "launch":
        return launch(req)
    root = Path(req["root"])
    if not root.is_absolute() or root.resolve() != root or not root.is_dir():
        raise ValueError("Checkout unavailable")
    if action == "list":
        return {"files": listing(root, req.get("drafts"))}
    name = req["file"]
    path = document(root, name)
    if action == "link":
        return follow(root, name, req["href"])
    if action in ("edit", "preview", "explore"):
        return open_file(root, req, path)
    stat = path.stat()
    stamp = f"{stat.st_ino}:{stat.st_mtime_ns}:{stat.st_size}"
    if action == "stat":
        return {"stamp": stamp}
    if action != "render":
        raise ValueError("Unexpected action")
    from renderer import render

    label, old = baseline(root, name, req["base"]) if req.get("diff") else ("", None)
    raw = path.read_text(encoding="utf-8-sig")
    data = render(raw, req["width"], req.get("source"), old)
    data.update(stamp=stamp, base=label)
    return data


if __name__ == "__main__":
    try:
        result = handle(json.load(sys.stdin))
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    except (
        ValueError,
        KeyError,
        OSError,
        StopIteration,
        subprocess.SubprocessError,
    ) as err:
        message = (
            str(err)
            if type(err) is ValueError
            else "Document or local tool unavailable"
        )
        print(json.dumps({"error": message}))
