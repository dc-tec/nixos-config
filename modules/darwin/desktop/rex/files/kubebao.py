"""Read-only data for the KubeBao block. No background worker or local database."""

import http.client
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).parent))

import workspaces as ws

OVERVIEW = "KubeBao · Overview"
FLAVOR = "org.kubebao.review"
IMPACT = "org.kubebao.impact"
ARCHITECTURE = "org.kubebao.architecture"
# Only these repositories are queried. Never infer GitHub destinations from a
# checkout, a branch, or a customer workspace. A missing entry is local only.
GITHUB = {
    "Lifecycle Operator": "openbao-operator",
    "Config Operator": "openbao-config-operator",
    "Operator Client": "openbao-operator-client",
    "CLI": "openbao-operator-cli",
    "Console": "openbao-operator-console",
}
DESKS = {"Lifecycle Operator": "http://127.0.0.1:7341"}


def repositories():
    groups = json.loads(ws.CONFIG.read_text())
    return {
        label: ws.local_path(path)
        for group in ("KubeBao · Platform", "KubeBao · Developer Tools")
        for label, path in groups[group]["tabs"].items()
    }


def git(path, *args):
    try:
        return subprocess.check_output(
            [
                "git",
                "--no-optional-locks",
                "-c",
                "core.fsmonitor=false",
                "-C",
                path,
                *args,
            ],
            text=True,
            errors="replace",
            stderr=subprocess.DEVNULL,
            timeout=2,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def identify(path, roots):
    """Match the common Git directory, including linked worktrees outside ~/projects."""
    args = ("rev-parse", "--path-format=absolute")
    top = git(path, *args, "--show-toplevel")
    if top:
        common = Path(git(path, *args, "--git-common-dir"))
        for name, root in roots.items():
            if common == root / ".git":
                return name, Path(top)
    raise ValueError("Open a KubeBao repository or one of its worktrees first.")


def checkout_for_review(win, focused):
    # Rex hides a block's private options from session.view. Resolve the
    # workspace from the terminals beneath a repository panel.
    if focused["label"] == "KubeBao":
        return ""
    paths = set()
    roots = repositories()
    for pane in win["layers"][0]["blocks"]:
        if pane.get("creator_name") != "com.superlogical.terminal":
            continue
        proc = (
            ws.rex("block", "call", "-b", pane["block_id"], "process").get("foreground")
            or {}
        )
        if proc.get("cwd"):
            try:
                name, path = identify(proc["cwd"], roots)
            except ValueError:
                continue
            if name == focused["label"]:
                paths.add(str(path))
    if len(paths) != 1:
        raise ValueError("Open the panel from the intended worktree's terminal.")
    return paths.pop()


def open_view(req):
    # All mutations are confined to the Rex layout.
    flavor = {"impact": IMPACT, "explore": ARCHITECTURE}.get(req["view"], FLAVOR)
    block = {"flavor": flavor, "label": "KubeBao"}
    layout = {"block": block}
    if req["view"] == "overview":
        sessions = ws.rex("ls", "--json")["sessions"]
        sid = ws.session_id(sessions, OVERVIEW)
        if not sid:
            return ws.create(OVERVIEW, [{"window_label": "Overview", "layout": layout}])
        for window in ws.api("view", session_id=sid)["windows"]:
            if any(
                b.get("flavor") == FLAVOR
                for layer in window["layers"]
                for b in layer["blocks"]
            ):
                return {"session_id": sid, "window_id": window["window_id"]}
        new = ws.api(
            "new_window", session_id=sid, window_label="Overview", layout=layout
        )
        return {"session_id": sid, "window_id": new["window_id"]}

    if flavor == ARCHITECTURE and req.get("repo"):
        sid = ws.session_id(ws.rex("ls", "--json")["sessions"], OVERVIEW)
        if not sid:
            raise ValueError("The KubeBao overview is not open.")
    else:
        sid = req["session"]
    view = ws.api("view", session_id=sid)
    wid = req.get("window") or view["active_window_id"]
    win = next(w for w in view["windows"] if w["window_id"] == wid)
    for layer in win["layers"]:
        for item in layer["blocks"]:
            if item.get("flavor") == block["flavor"]:
                ws.api("focus_block", session_id=sid, block_id=item["block_id"])
                return {}
    bid = req.get("block") or win["focused_block_id"]
    focused = next(
        b for layer in win["layers"] for b in layer["blocks"] if b["block_id"] == bid
    )
    options = {"session": sid, "return_block": bid, "window": wid}
    if flavor == ARCHITECTURE and req.get("repo"):
        if focused.get("flavor") != FLAVOR:
            raise ValueError("Select the KubeBao overview first.")
        options["checkout"] = str(repositories()[req["repo"]])
    elif flavor != FLAVOR and focused.get("flavor") == FLAVOR:
        options["checkout"] = checkout_for_review(win, focused)
    else:
        proc = ws.rex("block", "call", "-b", bid, "process").get("foreground") or {}
        if not proc.get("cwd"):
            raise ValueError("The focused pane has no checkout.")
        name, path = identify(proc["cwd"], repositories())
        options["checkout"] = str(path)
        block["label"] = name
        if flavor == ARCHITECTURE:
            options["directory"] = str(Path(proc["cwd"]).resolve().relative_to(path))
    block["options"] = options
    if flavor == IMPACT:
        block["label"] = "Client impact"
    elif flavor == ARCHITECTURE:
        block["label"] = "Architecture"
    ws.api(
        "new_layer",
        session_id=sid,
        window_id=wid,
        bounds=[0.06, 0.07, 0.88, 0.86],
        layout=layout,
        focus=True,
    )
    return {}


# One fixed GraphQL query per refresh. Only the public repository names above
# leave the computer. Do not send local information, even in query variables.
QUERY = """
  nameWithOwner
  latestRelease { tagName }
  releases(first:1) { nodes { tagName isPrerelease } }
  pullRequests(states:OPEN,first:12,orderBy:{field:UPDATED_AT,direction:DESC}) {
    totalCount
    nodes {
      number title headRefName headRefOid isDraft reviewDecision mergeable
      reviewThreads(first:50) { totalCount nodes { isResolved } }
      commits(last:1) { nodes { commit { oid statusCheckRollup { state } } } }
    }
  }
  recent:pullRequests(states:MERGED,first:1,orderBy:{field:UPDATED_AT,direction:DESC}) {
    nodes { number title headRefOid headRefName }
  }
"""


def github(names):
    targets = [name for name in names if name in GITHUB]
    if not targets:
        return {}
    terms = [
        f'r{i}:repository(owner:"kubebao",name:"{GITHUB[n]}"){{{QUERY}}}'
        for i, n in enumerate(targets)
    ]
    try:
        result = subprocess.run(
            [
                "gh",
                "api",
                "--hostname",
                "github.com",
                "graphql",
                "-f",
                "query=query RexKubeBao {" + " ".join(terms) + "}",
            ],
            cwd=Path.home(),
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"},
            timeout=7,
            capture_output=True,
            check=False,
        )
        data = json.loads(result.stdout).get("data") or {}
        return {name: data.get(f"r{i}") for i, name in enumerate(targets)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def read_desk(base, route):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly())
    try:
        with client.open(base + "/api/v1/" + route, timeout=2) as response:
            payload = json.load(response)
            return (
                payload
                if isinstance(payload, dict) and "error" not in payload
                else None
            )
    except urllib.error.HTTPError as error:
        if error.code == 404 and re.fullmatch(r"pulls/\d+", route):
            return {"untracked": True}
    except (OSError, ValueError, http.client.HTTPException):
        pass
    return None


def changed_files(path):
    flags = ("--name-only", "--no-ext-diff", "--no-textconv", "-z")
    files = set(git(path, "diff", *flags, "HEAD", "--").split("\0"))
    ref = (
        git(path, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        or "origin/main"
    )
    files.update(git(path, "diff", *flags, ref + "...HEAD", "--").split("\0"))
    return files - {""}


def clean(s):
    return " ".join(
        re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", str(s)).split()
    )


def row(repo, title, badge, detail, lines=(), url=None, desk=None, tone="blue"):
    return {
        "repo": repo,
        "title": clean(title),
        "badge": clean(badge),
        "detail": clean(detail),
        "lines": [clean(line) for line in lines if line],
        "url": url,
        "desk": desk,
        "tone": tone,
    }


def review_status(pull, head):
    if not pull:
        return "Desk unavailable"
    if pull.get("untracked"):
        return "Not tracked"
    latest = pull.get("latest_review") or {}
    job = next((j for j in pull.get("jobs", []) if j["head"] == head), {})
    if job.get("state") in ("queued", "running", "failed", "cancelled", "blocked"):
        return "Review " + job["state"]
    if not latest:
        return "No review"
    if not head or latest.get("head") != head:
        return "Review stale"
    if latest.get("status") != "complete":
        return "Review " + (latest.get("status") or "unknown")
    return f"Reviewed · {latest.get('findings', '?')} findings"


def pull_row(name, base, pr, merged, desk, records, local_head):
    head = pr["headRefOid"]
    number = pr["number"]
    badge, tone = "Merged" if merged else "Open", "muted" if merged else "blue"
    detail = []
    lines = [
        f"{pr['headRefName']}   {head[:10]}"
        + ("   ·   local HEAD" if head == local_head else "")
    ]
    if not merged:
        commits = (pr.get("commits") or {}).get("nodes") or []
        commit = commits[0]["commit"] if commits else {}
        rollup = commit.get("statusCheckRollup") if commit.get("oid") == head else None
        checks = rollup["state"] if rollup else "UNKNOWN"
        threads = pr.get("reviewThreads")
        count = "?"
        if threads:
            nodes = threads["nodes"]
            count = str(sum(not t["isResolved"] for t in nodes))
            if threads["totalCount"] > len(nodes):
                count += "+"
        detail += [f"CI {checks.lower()}", f"{count} unresolved"]
        lines.append(
            "GitHub   "
            + (pr.get("reviewDecision") or "No decision").replace("_", " ").lower()
            + "   ·   "
            + (pr.get("mergeable") or "unknown").lower()
        )
        if checks in ("FAILURE", "ERROR") or pr.get("mergeable") == "CONFLICTING":
            badge, tone = "Check PR", "red"
        elif count != "0" or pr.get("reviewDecision") == "CHANGES_REQUESTED":
            badge, tone = "Discuss", "amber"
        if pr.get("isDraft"):
            detail.insert(0, "Draft")
    link = None
    if desk:
        pull, findings, work = records
        state = review_status(pull, head)
        detail.append(state)
        if (
            not merged
            and state
            in (
                "Review stale",
                "Review failed",
                "Review cancelled",
                "Review blocked",
                "No review",
                "Desk unavailable",
                "Not tracked",
            )
            and tone == "blue"
        ):
            badge, tone = "Review", "amber"
        latest = (pull or {}).get("latest_review") or {}
        if latest:
            lines.append(
                f"Latest review   {latest['head'][:10]}   ·   {latest['status']}   ·   risk {latest.get('risk', 'unknown')}"
            )
            if (
                not merged
                and tone == "blue"
                and latest.get("findings")
                and latest["head"] == head
            ):
                badge, tone = "Findings", "amber"
            if latest.get("run"):
                link = desk + "/reviews/" + quote(latest["run"], safe="")
        if findings is not None:
            history = findings["findings"] or []
            lines.append(
                f"History   {len(history)} findings   ·   {sum(f.get('outcome') == 'fixed' for f in history)} fixed"
            )
            lines.extend(
                f"#{f['id']}  {f.get('verdict') or 'undecided'}   {f['title']}"
                for f in history
                if f.get("outcome") != "fixed"
            )
        elif latest:
            lines.append("Finding history unavailable")
        if work is not None:
            lines.extend(
                f"W-{w['id']}   {w['state']}   {w['title']}"
                for w in work["items"] or []
            )
        else:
            lines.append("Work links unavailable")
    return row(
        name,
        f"#{number}  {pr['title']}",
        badge,
        "  ·  ".join(detail) or name,
        lines,
        base + "/pull/" + str(number),
        link,
        tone,
    )


def desk_rows(pages, name, base, info, files):
    stats = []
    for page, key in (
        ("Work", "work"),
        ("Security", "scan-findings"),
        ("Decisions", "architecture/decisions"),
    ):
        if info[key] is None:
            pages[page].append(
                row(name, "Review Desk unavailable", "Offline", name, tone="red")
            )
            stats.append(page + " unavailable")
    work = info["work"]
    if work:
        prog = work["progress"]
        stats.append(f"Work   {prog['ready']} ready   ·   {prog['blocked']} blocked")
        items = work.get("items") or []
        for w in sorted(
            items, key=lambda w: (not w.get("ready"), w["kind"] == "issue", w["id"])
        ):
            state = "Ready" if w.get("ready") else w["state"].replace("_", " ").title()
            parent = f"   ·   parent W-{w['parent']}" if w.get("parent") else ""
            lines = [
                w.get("description"),
                w.get("acceptance") and "Acceptance   " + w["acceptance"],
            ]
            if w.get("depends_on"):
                lines.append(
                    "Dependencies   " + ", ".join(f"W-{n}" for n in w["depends_on"])
                )
            pages["Work"].append(
                row(
                    name,
                    f"W-{w['id']}  {w['title']}",
                    state,
                    w["kind"].title()
                    + parent
                    + "   ·   "
                    + (w.get("owner") or "Unassigned"),
                    lines,
                    desk=base + f"/work/{w['id']}",
                    tone="green" if w.get("ready") else "blue",
                )
            )
    scans = info["scan-findings"]
    if scans:
        active = [
            f for f in scans.get("findings") or [] if f["state"] in ("open", "changed")
        ]
        levels = ["critical", "high", "medium", "low", "info"]

        def severity(f):
            level = f["severity"].lower()
            return (level not in levels, levels.index(level) if level in levels else 5)

        stats.append(f"Security   {len(active)} open or changed")
        for f in sorted(active, key=severity):
            path = f.get("anchor_path") or f["path"]
            pages["Security"].append(
                row(
                    name,
                    f["title"],
                    f["severity"].title(),
                    f["state"].title() + "   ·   " + path,
                    [
                        f"Recorded by {f['source']}   ·   {f['scan_revision'][:10]}",
                        f.get("subsystem"),
                    ],
                    desk=base + "/security#scan-" + quote(str(f["id"]), safe=""),
                    tone="red" if severity(f)[1] < 2 else "amber",
                )
            )
    drift = info["architecture/drift"]
    if drift:
        stats.append(
            f"Architecture   {drift['status']}   ·   {drift.get('first_parent_commits', '?')} first-parent commits since map"
        )
        pages["Decisions"].append(
            row(
                name,
                "Architecture map",
                drift["status"].title(),
                f"Map {drift['baseline'][:9]}   ·   last fetched {drift.get('target', '')[:9]}",
                [f"{a['name']}   ·   {a['status']}" for a in drift.get("areas") or []],
                desk=base + "/architecture#drift",
                tone="green" if drift["status"] == "current" else "amber",
            )
        )
    else:
        stats.append("Architecture drift unavailable")
    guide = info["architecture/decisions"]
    if guide:
        choices = []
        for d in guide.get("items") or []:
            refs = [("Code", x) for x in d["code"]] + [("Test", x) for x in d["tests"]]
            hit = any(x["path"] in files for _, x in refs)
            fresh = guide["freshness"]
            lines = ["Permits   " + d["permits"], "Holds   " + d["holds"]]
            lines.extend(f"{label}   {x['path']}:{x['line']}" for label, x in refs)
            choices.append(
                (
                    not hit,
                    row(
                        name,
                        d["question"],
                        fresh.title(),
                        ("Changed file   ·   " if hit else "")
                        + d["owner"]
                        + "   ·   "
                        + guide["verified_at"][:9],
                        lines,
                        desk=base + "/architecture#decision-" + quote(d["id"], safe=""),
                        tone="amber" if fresh != "current" else "green",
                    ),
                )
            )
        pages["Decisions"].extend(r for _, r in sorted(choices, key=lambda p: p[0]))
    return stats


def snapshot(checkout=None):
    roots = repositories()
    if checkout:
        name, root = identify(checkout, roots)
        roots = {name: root}
    pages = {
        key: []
        for key in ("Projects", "Pulls", "Work", "Security", "Decisions", "Releases")
    }
    with ThreadPoolExecutor(max_workers=8) as pool:
        github_job = pool.submit(github, list(roots))
        desk_jobs = {}
        for name in roots:
            if name in DESKS:
                desk_jobs[name] = {
                    key: pool.submit(read_desk, DESKS[name], route)
                    for key, route in (
                        ("work", "work?state=unfinished&repo=kubebao/" + GITHUB[name]),
                        ("scan-findings", "scan-findings"),
                        ("architecture/drift", "architecture/drift"),
                        ("architecture/decisions", "architecture/decisions"),
                    )
                }
        branches = {}
        for name, root in roots.items():
            branches[name] = (
                git(root, "branch", "--show-current") or "detached",
                git(root, "rev-parse", "--verify", "HEAD"),
            )
        files = changed_files(Path(checkout)) if checkout and desk_jobs else set()
        remote = github_job.result()
        for name, root in roots.items():
            branch, head = branches[name]
            label = f"{branch}   ·   {head[:9]}" if head else "Checkout unavailable"
            lines = [label]
            badge, tone = "Local", "muted"
            extra = []
            data = remote.get(name)
            if data and (not data.get("pullRequests") or not data.get("recent")):
                data = None
            url = None
            desk = DESKS.get(name)
            info = {k: f.result() for k, f in desk_jobs.get(name, {}).items()}
            if desk and any(
                info[k] and info[k].get("repo") not in (None, "kubebao/" + GITHUB[name])
                for k in ("architecture/decisions", "architecture/drift")
            ):
                info = {key: None for key in info}
                desk = None
                extra.append("Desk repository mismatch")
            if name in GITHUB:
                url = "https://github.com/kubebao/" + GITHUB[name]
                if (
                    data
                    and data.get("nameWithOwner", "").lower()
                    != "kubebao/" + GITHUB[name]
                ):
                    data = None
                if not data:
                    extra.append("GitHub unavailable")
                    badge, tone = "Offline", "red"
                    pages["Pulls"].append(
                        row(
                            name,
                            "GitHub unavailable",
                            badge,
                            "Check gh authentication or connectivity",
                            url=url,
                            tone=tone,
                        )
                    )
                    pages["Releases"].append(
                        row(name, "GitHub unavailable", badge, name, url=url, tone=tone)
                    )
                else:
                    pulls = data["pullRequests"]
                    live = pulls["nodes"]
                    count = pulls["totalCount"]
                    badge, tone = f"{count} open", "blue" if count else "green"
                    if count > len(live):
                        lines.append(
                            f"Showing {len(live)} of {count} open PRs by last update."
                        )
                    recent = data["recent"]["nodes"]
                    rows = [(pr, False) for pr in live] + [(pr, True) for pr in recent]
                    jobs = {}
                    if desk:
                        for pr, _ in rows:
                            n = pr["number"]
                            jobs[n] = [
                                pool.submit(read_desk, desk, path)
                                for path in (
                                    f"pulls/{n}",
                                    f"pulls/{n}/findings",
                                    f"work?pr={n}",
                                )
                            ]
                    attention = 0
                    for pr, merged in rows:
                        records = [f.result() for f in jobs.get(pr["number"], [])]
                        entry = pull_row(name, url, pr, merged, desk, records, head)
                        if entry["tone"] in ("red", "amber"):
                            attention += 1
                        pages["Pulls"].append(entry)
                    if attention:
                        extra.append(f"Needs attention · {attention}")
                        tone = "amber"
                    if count > len(live):
                        pages["Pulls"].append(
                            row(
                                name,
                                "More pull requests on GitHub",
                                "Partial",
                                f"Showing {len(live)} of {count} open PRs",
                                url=url + "/pulls",
                                tone="amber",
                            )
                        )
                    latest = (data.get("latestRelease") or {}).get("tagName")
                    tags = (data.get("releases") or {}).get("nodes") or []
                    release = tags[0] if tags else {}
                    title = release.get("tagName") or "No published release"
                    kind = (
                        "Preview"
                        if release.get("isPrerelease")
                        else ("Release" if tags else "None")
                    )
                    pages["Releases"].append(
                        row(
                            name,
                            title,
                            kind,
                            "Latest stable   ·   " + (latest or "unavailable"),
                            url=url + "/releases",
                            tone="amber" if kind == "Preview" else "blue",
                        )
                    )
                    if tags:
                        lines.append("Latest release   " + title)
            if desk:
                lines += desk_rows(pages, name, desk, info, files)
                extra.append("Review Desk" if info["work"] else "Desk unavailable")
            else:
                lines.append("Review Desk is not connected for this repository.")
            pages["Projects"].append(
                row(
                    name,
                    name,
                    badge,
                    "   ·   ".join(extra) or label,
                    lines,
                    url + "/pulls" if url else None,
                    desk,
                    tone,
                )
            )
        pages["Pulls"].sort(
            key=lambda r: ("red", "amber", "blue", "muted").index(r["tone"])
        )
    return {
        "pages": pages,
        "time": datetime.now().astimezone().strftime("%H:%M:%S"),
        "scope": next(iter(roots)) if checkout else "",
    }


if __name__ == "__main__":
    try:
        request = json.load(sys.stdin)
        if request.get("view") in ("overview", "context", "impact", "explore"):
            answer = open_view(request)
        elif request.get("view") in ("architecture", "package"):
            import architecture

            if request["view"] == "package":
                answer = architecture.details(request)
            else:
                answer = architecture.snapshot(request)
        elif request.get("view") in ("compare_client", "source"):
            import impact

            if request["view"] == "source":
                answer = impact.open_source(request)
            else:
                answer = impact.snapshot(request.get("checkout"))
        else:
            answer = snapshot(request.get("checkout"))
        print(json.dumps(answer, ensure_ascii=False, separators=(",", ":")))
    except (
        ValueError,
        KeyError,
        OSError,
        StopIteration,
        subprocess.SubprocessError,
    ) as error:
        sys.exit(f"KubeBao: {error}")
