"""Local project index for the Rex command palette. No background scan or cache."""

import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

HOME = Path.home()
ROOTS = (HOME / "projects/work", HOME / "projects/personal")
SCRATCH = HOME / ".t3/scratch"
EXCLUDED = HOME / "projects/secretz"
# Rex invokes this script with Python isolated mode. Import only its sibling module.
if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).parent))

import workspaces as ws


def git(directory, *args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", directory, *args],
        stderr=subprocess.DEVNULL,
        timeout=3,
    ).decode("utf-8", "replace")


def children(directory):
    if directory.is_dir():
        for path in directory.iterdir():
            if not path.name.startswith(".") and not path.is_symlink() and path.is_dir():
                yield path


def projects():
    # Project roots and one level of collections such as work/kubebao.
    for root in ROOTS:
        for directory in children(root):
            if (directory / ".git").exists():
                yield directory
            else:
                nested = [p for p in children(directory) if (p / ".git").exists()]
                yield from nested or [directory]


def checkouts(project):
    if not (project / ".git").exists():
        return [(project, project, "", "", False)]
    raw = git(project, "worktree", "list", "--porcelain", "-z")
    rows = []
    main = None
    for record in raw.split("\0\0"):
        if not record:
            continue
        fields = dict(part.partition(" ")[::2] for part in record.split("\0"))
        path = Path(fields["worktree"]).resolve()
        if main is None:
            main = path
        if (
            "bare" in fields
            or "prunable" in fields
            or not (path / ".git").exists()
            or path.is_relative_to(EXCLUDED)
            or main.is_relative_to(EXCLUDED)
        ):
            continue
        head = fields.get("HEAD", "")[:9]
        branch = fields.get("branch", "").removeprefix("refs/heads/")
        rows.append((path, main, branch or "detached " + head, head, path != main))
    return rows


def pane(info):
    session, window, block = info
    proc = ws.rex("block", "call", "-b", block["block_id"], "process").get("foreground") or {}
    if proc.get("cwd"):
        return {
            "cwd": Path(proc["cwd"]).resolve(),
            "program": proc["name"],
            "session": session["session_id"],
            "window": window["window_id"],
            "block": block["block_id"],
            "label": session["label"] + " / " + (window.get("label") or "Terminal"),
            "focused": window.get("focused_block_id") == block["block_id"],
        }


def panes(pool, current, sessions):
    blocks = []
    for s in sessions:
        view = ws.rex("session", "inspect", s["session_id"], "--json")
        for w in view.get("windows") or []:
            if (w.get("label") or "").startswith("Compare · "):
                continue
            for layer in w["layers"]:
                for b in layer.get("blocks") or []:
                    if b["creator_name"] == "com.superlogical.terminal":
                        blocks.append((s, w, b))
    return sorted(
        filter(None, pool.map(pane, blocks)),
        key=lambda p: (p["session"] != current, not p["focused"]),
    )


def short(path):
    return "~/" + str(path.relative_to(HOME)) if path.is_relative_to(HOME) else str(path)


def scan(project):
    try:
        return checkouts(project)
    except (OSError, subprocess.SubprocessError) as err:
        # A stale Git checkout must not disable navigation everywhere else.
        print(f"Skipped {project}: {err}", file=sys.stderr)
        return []


def index(pool, opened, routes=None):
    routes = routes or {}
    # Process .git files last so worktrees found with their main repo cost no extra Git call.
    roots, links = [], []
    for project in projects():
        (links if (project / ".git").is_file() else roots).append(project)
    items = {}
    for paths in (roots, links):
        for batch in pool.map(scan, (p for p in paths if p not in items)):
            for path, main, branch, head, linked in batch:
                items[path] = {
                    "path": str(path),
                    "name": main.name,
                    "group": routes[main][0]
                    if main in routes
                    else ("Personal" if main.is_relative_to(ROOTS[1]) else "Work"),
                    "branch": branch,
                    "head": head,
                    "linked": linked,
                }
    # Include nested activity directories, for example the recovery lab.
    for path, (workspace, title, _) in routes.items():
        if path not in items and path.is_dir() and not (path / ".git").exists():
            items[path] = {
                "path": str(path),
                "name": title,
                "group": workspace,
                "branch": "",
                "head": "",
                "linked": False,
            }
    for p in opened:
        cwd = p["cwd"]
        root = next((d for d in (cwd, *cwd.parents) if d in items), None)
        if root is None and cwd.is_relative_to(SCRATCH):
            root = cwd
            items[root] = {
                "path": str(root),
                "name": root.name,
                "group": "Scratch",
                "branch": "",
                "head": "",
                "linked": False,
            }
        if root is not None:
            items[root].setdefault("opened", []).append(p["program"])

    def order(row):
        return (
            "opened" not in row,
            row["linked"],
            not row["group"].startswith("KubeBao · "),
            row["group"] != "OpenBao · Ecosystem",
            row["group"],
            row["name"].casefold(),
            row["branch"],
            row["path"],
        )

    result = []
    for row in sorted(items.values(), key=order):
        title = "  ·  ".join(filter(None, (row["group"], row["name"], row["branch"])))
        detail = row["head"] if row["branch"] else "Folder"
        if row["linked"]:
            detail = "Worktree · " + detail
        icon = "branch" if row["linked"] else "folder"
        if "opened" in row:
            detail, icon = "Open · " + ", ".join(row["opened"]), "terminal"
        result.append(
            {
                "id": row["path"],
                "title": title,
                "subtitle": short(Path(row["path"])),
                "detail": detail,
                "icon": icon,
            }
        )
    return result


def web_url(remote):
    # Only use a host and project path. Discard credentials, query and fragment.
    if remote.startswith("git@"):
        remote = "ssh://" + remote.replace(":", "/", 1)
    url = urlsplit(remote)
    if url.scheme not in ("https", "ssh") or not url.hostname:
        return None
    if not re.fullmatch(r"[a-z0-9.-]+", url.hostname):
        return None
    path = url.path.removesuffix(".git")
    if not re.fullmatch(r"/[\w.-]+(?:/[\w.-]+)+", path) or ".." in path.split("/"):
        return None
    return "https://" + url.hostname + path


def resolve(path, opened, details, routes=None):
    routes = routes or {}
    if (
        path.resolve() != path
        or path.is_relative_to(EXCLUDED)
        or not path.is_dir()
        or not os.access(path, os.X_OK)
    ):
        raise ValueError("That directory is no longer available. Reopen the picker.")
    found = []
    for p in opened:
        cwd = p["cwd"]
        if not cwd.is_relative_to(path):
            continue
        # A terminal in a nested repo belongs to that repo, not its parent.
        while cwd != path and cwd not in routes and not (cwd / ".git").exists():
            cwd = cwd.parent
        if cwd == path:
            found.append({k: v for k, v in p.items() if k != "cwd"})
    result = {"panes": found, "label": path.name[:100]}
    if path in routes:
        result["workspace"], result["label"], result["layout"] = routes[path]
    if not (path / ".git").exists():
        return result
    entry = next((row for row in checkouts(path) if row[0] == path), None)
    if not entry:
        raise ValueError("The worktree changed. Reopen the picker.")
    _, main, branch, _, linked = entry
    if main in routes:
        result["workspace"], result["label"], result["layout"] = routes[main]
    if linked:
        result["label"] = (routes.get(main, (None, main.name))[1] + " · " + branch)[:100]
    result["branch"] = branch
    if details:
        try:
            status = git(path, "status", "--porcelain=v1", "--untracked-files=normal")
            changes = len(status.splitlines())
            result["status"] = (
                "Clean" if not changes else "1 change" if changes == 1 else f"{changes} changes"
            )
        except subprocess.SubprocessError:
            result["status"] = "Status unavailable"
        try:
            result["url"] = web_url(git(path, "remote", "get-url", "origin").strip())
        except (ValueError, subprocess.SubprocessError):
            pass
    return result


def main():
    request = json.load(sys.stdin)
    sessions = ws.rex("ls", "--json")["sessions"]
    current = request["session"]
    if current not in {s["session_id"] for s in sessions}:
        raise ValueError("Open the picker from a local Rex session.")
    groups = ws.catalog()
    if request.get("list_workspaces"):
        return ws.choices(groups, sessions)
    if request.get("workspace"):
        return ws.open_group(groups, sessions, request["workspace"])

    routes = ws.routes(groups)
    with ThreadPoolExecutor(max_workers=6) as pool:
        if request.get("action"):
            path = Path(request["path"])
            project = resolve(path, [], False, routes)
            other = None
            if request["action"] == "compare":
                second = Path(request["second"])
                other = resolve(second, [], False, routes)
                other["path"] = str(second)
            return ws.open_tab(sessions, current, project, path, request["action"], other)
        opened = panes(pool, current, sessions)
        if request.get("path"):
            return resolve(Path(request["path"]), opened, request.get("details"), routes)
        return index(pool, opened, routes)


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f"Project picker: {error}")
