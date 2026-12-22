"""Named Rex sessions, repository routing and local terminal layouts."""

import json
import subprocess
from pathlib import Path

ROOT = Path.home() / "projects"
CONFIG = Path(__file__).with_name("workspaces.json")
PRIVATE_CONFIG = Path.home() / ".config/rex/workspaces.local.json"


def local_path(relative):
    path = ROOT / relative
    if (
        not any(path.is_relative_to(ROOT / root) for root in ("work", "personal"))
        or path.resolve() != path
    ):
        raise ValueError(f"Expected a local project path under work/ or personal/: {relative}")
    return path


def catalog():
    """Map each workspace to its ordered list of (title, directory, layout) tuples."""
    groups = {}
    seen = set()
    definitions = json.loads(CONFIG.read_text())
    if PRIVATE_CONFIG.is_file():
        definitions.update(json.loads(PRIVATE_CONFIG.read_text()))
    for name, spec in definitions.items():
        tabs = []
        if "directory" in spec:
            directory = local_path(spec["directory"])
            if directory.is_dir():
                for path in sorted(directory.iterdir()):
                    if (
                        not path.name.startswith(".")
                        and not path.is_symlink()
                        and (path / ".git").exists()
                    ):
                        tabs.append((path.name, path, "editor"))
        for title, value in spec.get("tabs", {}).items():
            options = {"path": value} if isinstance(value, str) else value
            tabs.append((title, local_path(options["path"]), options.get("layout", "editor")))
        for _, path, layout in tabs:
            if path in seen or layout not in ("editor", "shell"):
                raise ValueError(f"Duplicate path or unknown layout in {name}: {path}")
            seen.add(path)
        if tabs:
            groups[name] = tabs
    return groups


def routes(groups):
    return {
        path: (name, title, layout) for name, tabs in groups.items() for title, path, layout in tabs
    }


def rex(*args):
    cmd = ["rex", "--autostart=false", *args]
    result = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=6)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "Rex command failed")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def api(method, **args):
    return rex("api", "call", "session." + method, json.dumps(args))


def session_id(sessions, name):
    matches = [s["session_id"] for s in sessions if s["label"] == name]
    if len(matches) > 1:
        raise ValueError(
            f"More than one Rex session is named {name}. Rename one before opening it."
        )
    return matches[0] if matches else None


def choices(groups, sessions):
    rows = []
    for name, tabs in groups.items():
        active = any(s["label"] == name for s in sessions)
        rows.append(
            {
                "title": name,
                "id": name,
                "icon": "terminal" if active else "folder",
                "subtitle": " · ".join(t[0] for t in tabs),
                "detail": "Open"
                if active
                else f"{len(tabs)} tab" + ("s" if len(tabs) != 1 else ""),
            }
        )
    return rows


def terminal(path, *command):
    if not path.is_dir() or path.resolve() != path:
        raise ValueError(f"Directory is unavailable: {path}")
    options = {"cwd": str(path)}
    if command:
        options["command"] = list(command)
    return {"block": {"flavor": "com.superlogical.terminal.shell", "options": options}}


def split(first, second, direction="vertical", ratio=0.75):
    return {"split": {"direction": direction, "ratio": ratio, "before": first, "after": second}}


def window(title, path, layout="editor"):
    if layout == "editor":
        content = split(terminal(path, "nvim"), terminal(path))
    elif layout == "shell":
        content = terminal(path)
    elif layout in ("nvim", "lazygit"):
        content = terminal(path, layout)
    else:
        raise ValueError("Unknown tab layout")
    return {"window_label": title, "layout": content}


def comparison(left, right, title):
    if left == right:
        raise ValueError("Select two different checkouts.")
    editors = split(
        terminal(left, "nvim", "-R", "-n"), terminal(right, "nvim", "-R", "-n"), "horizontal", 0.5
    )
    return {"window_label": title, "layout": split(editors, terminal(left))}


def create(name, windows):
    result = api("create", label=name, initial_windows=windows)
    sid = result["session_id"]
    wid = result["initial_windows"][0]["window_id"]
    if len(windows) > 1:
        api("focus_window", session_id=sid, window_id=wid)
    return {"session_id": sid, "window_id": wid}


def open_group(groups, sessions, name):
    tabs = groups[name]
    sid = session_id(sessions, name)
    if sid is None:
        return create(name, [window(*t) for t in tabs])
    # Opening a single checkout can create a partial workspace. Fill only missing tabs.
    view = api("view", session_id=sid)
    titles = {w.get("label") for w in view.get("windows") or []}
    if name != "Socratic Tutor":
        missing = [window(*tab) for tab in tabs if tab[0] not in titles]
        for tab in missing:
            api("new_window", session_id=sid, focus=False, **tab)
    # Selecting just the session can show its first tab in the macOS client.
    target = {"session_id": sid}
    if view.get("active_window_id"):
        target["window_id"] = view["active_window_id"]
    return target


def open_tab(sessions, current, project, path, action, other=None):
    workspace = project.get("workspace")
    sid = session_id(sessions, workspace) if workspace else current
    label = project["label"]
    if other:
        title = "Compare · " + label[:52] + " ↔ " + other["label"][:52]
        tab = comparison(path, Path(other["path"]), title)
    elif action == "default":
        tab = window(label, path, project.get("layout", "shell"))
    elif action in ("shell", "nvim", "lazygit"):
        tab = window(f"{label} · {action}", path, action)
    else:
        raise ValueError("Unknown project action.")
    if not sid:
        return create(workspace, [tab])
    if other:
        for w in api("view", session_id=sid).get("windows") or []:
            if w.get("label") == title:
                return {"session_id": sid, "window_id": w["window_id"]}
    result = api("new_window", session_id=sid, **tab)
    return {"session_id": sid, "window_id": result["window_id"]}
