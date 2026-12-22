"""Explore one checked-out Go module, optionally enriched by the local Review Desk."""

import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import impact
import kubebao as kb
import workspaces as ws

LIFECYCLE = "Lifecycle Operator"
MAPS = ws.ROOT / "work/review-desk/.reviews/maps"
DESK_ROUTES = ("architecture/drift", "architecture/decisions", "scan-findings")


def checkout(request):
    roots = kb.repositories()
    path = request.get("checkout")
    if path:
        return kb.identify(path, roots)
    return LIFECYCLE, roots[LIFECYCLE]


def outline(root, package=None):
    files = impact.working_files(root, go_only=True, package=package)
    if not files:
        raise ValueError("No Go sources in this checkout or package")
    request = json.dumps({"Architecture": True, "Files": files}).encode()
    return json.loads(impact.run([impact.INDEX], request))


def package_of(file):
    return str(Path(file).parent)


def changes(root):
    flags = ["diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z"]
    local = impact.git(root, *flags, "HEAD", "--", "*.go")
    new = impact.git(root, "ls-files", "-oz", "--exclude-standard", "--", "*.go")
    try:
        base = impact.git(root, *flags, "origin/main...HEAD", "--", "*.go")
    except impact.ERRORS:
        base = b""
    return {package_of(f) for f in (local + new + base).decode().split("\0") if f}


def graph(files, module):
    """Use physical imports, including separate evidence for test-only edges."""
    groups = defaultdict(list)
    edges = defaultdict(lambda: defaultdict(list))
    for file, entry in files.items():
        src = package_of(file)
        groups[src].append(file)
        for path, line in entry.get("Imports", {}).items():
            if path != module and not path.startswith(module + "/"):
                continue
            dst = "." if path == module else path[len(module) + 1 :]
            if src == dst:
                continue
            test = file.endswith("_test.go")
            edges[src][dst, "out"].append((test, file, line))
            edges[dst][src, "in"].append((test, file, line))
    return groups, edges


def desk_snapshot(repo):
    base = kb.DESKS.get(repo)
    if not base:
        return {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        return dict(
            zip(
                DESK_ROUTES,
                pool.map(lambda key: kb.read_desk(base, key), DESK_ROUTES),
                strict=True,
            )
        )


def load_map_file(folder, file):
    # Only read regular files under the map revision selected by the local API.
    if not file.is_relative_to(folder) or file.resolve() != file or not file.is_file():
        raise ValueError("Unavailable map file")
    return json.loads(file.read_text())


def responsibilities(drift):
    """Use only the complete area reports for this exact repository and baseline."""
    commit = drift.get("baseline", "")
    if not re.fullmatch("[0-9a-f]{40}", commit):
        return {}
    folder = MAPS / commit
    results = {}
    try:
        inventory = load_map_file(folder, folder / "inventory.json")
        if inventory["repo"] != drift["repo"] or inventory["commit"] != commit:
            return {}
        for area in inventory.get("areas", []):
            for package in area["packages"]:
                results[package] = (area["name"], "")
        for file in sorted((folder / "areas").glob("*/run.json")):
            area = load_map_file(folder, file)
            if area["status"] != "complete" or area["commit"] != commit:
                continue
            for entry in area["map"]["components"]:
                package = entry["key"]
                if package in results and results[package][0] == area["area"]:
                    results[package] = (area["area"], entry["responsibility"])
    except (OSError, ValueError, TypeError, KeyError):
        return {}
    return results


def attach(row, packages):
    row["packages"] = dict.fromkeys(packages, True)
    return row


def decision_row(repo, base, guide, decision, files):
    # The Desk's old and adjusted lines describe its own revisions. Only use
    # a unique symbol in the cited local file for a navigation target.
    check = decision.get("check") or {}
    status = check.get("status") or guide.get("freshness") or "unknown"
    details = [
        "Permits   " + decision["permits"],
        "Holds   " + decision["holds"],
        "Desk baseline   " + guide["verified_at"][:10] + "   ·   " + guide["freshness"],
    ]
    sites, packages = [], set()
    unresolved = []
    for kind, key in (("Code", "code"), ("Test", "tests")):
        for ref in decision[key]:
            file, symbol = ref["path"], ref["symbol"]
            packages.add(package_of(file))
            line = impact.resolve_symbol(files.get(file, {}), symbol)
            if line:
                label = kb.clean(f"{kind}   {symbol}   {file}:{line}")
                sites.append(
                    {
                        "repo": repo,
                        "file": file,
                        "line": line,
                        "label": label,
                        "symbol": symbol,
                    }
                )
                details.append(label)
            else:
                unresolved.append(f"{kind}   {symbol}   {file} · no unique local match")
    details[:0] = unresolved
    details.extend((check.get("reasons") or [])[:4])
    result = kb.row(
        repo,
        decision["question"],
        status.title(),
        decision["owner"] + (f" · {len(unresolved)} unresolved" if unresolved else ""),
        details,
        desk=base + "/architecture#decision-" + quote(decision["id"], safe=""),
        tone="blue" if status == "current" else "amber",
    )
    if sites:
        result.update(source=sites[0], sites=sites)
    return attach(result, packages)


def desk_pages(repo, desk, files, pages):
    """An absent, mismatched or stale Desk must never override local dependencies."""
    if not desk:
        return "Local only", {}, {}
    base = kb.DESKS[repo]
    origin = "kubebao/" + kb.GITHUB[repo]
    drift, guide, scans = (desk.get(key) for key in DESK_ROUTES)
    if any(x and x.get("repo") != origin for x in (drift, guide)) or (
        scans and scans.get("repo", origin) != origin
    ):
        return "Desk mismatch", {}, {}
    if not drift and not guide:
        return "Desk offline", {}, {}
    status = "Map " + drift["status"] if drift else "Map offline"
    components = responsibilities(drift) if drift else {}
    areas = {key: area for key, (area, _) in components.items()}
    if drift:
        for signal in drift.get("design_signals") or []:
            number = int(signal["pr"])
            row = kb.row(
                repo,
                signal["title"],
                "Design",
                f"PR #{number} · {signal['commit'][:10]}",
                ["Review Desk   " + status, *signal["paths"]],
                f"https://github.com/{origin}/pull/{number}",
                base + "/reviews/" + quote(signal["run"], safe=""),
            )
            pages["History"].append(
                attach(row, {package_of(p) for p in signal["paths"]})
            )
    if guide:
        for decision in guide.get("items") or []:
            pages["Decisions"].append(decision_row(repo, base, guide, decision, files))
    else:
        status += " · decisions offline"
    for area in (drift or {}).get("areas") or []:
        for record in area.get("records") or []:
            if record["kind"] != "invariant":
                continue
            paths = sorted(
                {
                    ref["path"]
                    for ref in record.get("citations") or []
                    if ref.get("path") in files
                }
            )
            if paths:
                row = kb.row(
                    repo,
                    record["name"],
                    record["status"].title(),
                    "Invariant · " + area["name"],
                    ["Desk revision   " + record["reviewed_at"][:10], *paths],
                    desk=base + "/architecture",
                    tone="muted",
                )
                row["invariant"] = True
                pages["Decisions"].append(attach(row, {package_of(p) for p in paths}))
    if scans is not None:
        for finding in scans.get("findings") or []:
            if finding["state"] not in ("open", "changed"):
                continue
            file = finding.get("anchor_path") or finding["path"]
            severity = finding["severity"]
            row = kb.row(
                repo,
                finding["title"],
                severity.title(),
                file,
                [
                    finding["state"].title()
                    + "   ·   recorded by "
                    + finding["source"],
                    "Scan revision   " + finding["scan_revision"][:10],
                    "Saved finding · verify the current source in Review Desk.",
                ],
                desk=base + "/security#scan-" + quote(str(finding["id"]), safe=""),
                tone="red" if severity.lower() in ("critical", "high") else "amber",
            )
            pages["Findings"].append(attach(row, [package_of(file)]))
    else:
        status += " · findings offline"
    return status, components, areas


def link_rows(repo, package, groups, edges, areas):
    rows = []
    for (other, direction), sites in sorted(
        edges.items(), key=lambda pair: (pair[0][1] != "out", pair[0][0])
    ):
        test, file, line = min(sites)
        outgoing = direction == "out"
        label = "Imports" if outgoing else "Used by"
        if test:
            label = "Test uses" if outgoing else "Used by test"
        src, dst = (package, other) if outgoing else (other, package)
        boundary = ""
        if areas.get(src) and areas.get(dst) and areas[src] != areas[dst]:
            boundary = f"Desk areas   {areas[src]} → {areas[dst]}"
        row = impact.item(
            repo,
            other,
            label,
            f"{file}:{line}",
            [
                f"{src} → {dst}",
                boundary,
                f"Importing files   {len(sites)}" + (" · tests only" if test else ""),
            ],
            "muted" if test else "blue" if outgoing else "lilac",
            source=(repo, file, line),
        )
        if other in groups:
            row["target"] = other
        else:
            row.update(badge="Missing", tone="amber")
        rows.append(row)
    return rows


def snapshot(request):
    repo, root = checkout(request)
    head = impact.rev(root, "HEAD")
    module = impact.manifest(root)["Module"]["Path"]
    mismatch = repo in kb.DESKS and module != "github.com/kubebao/" + kb.GITHUB[repo]
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = None if mismatch else pool.submit(desk_snapshot, repo)
        files = outline(root)
        groups, edges = graph(files, module)
        changed = changes(root)
        desk = job.result() if job else {}
    pages = {"Packages": [], "Decisions": [], "Findings": [], "History": []}
    try:
        status, components, areas = desk_pages(repo, desk, files, pages)
        if mismatch:
            status = "Module mismatch"
    except (KeyError, ValueError, AttributeError, TypeError):
        status, components, areas = "Desk unavailable", {}, {}
        for rows in pages.values():
            rows.clear()
    directory = request.get("directory")
    decisions = defaultdict(list)
    for row in pages["Decisions"]:
        if row.get("invariant"):
            continue
        for pkg in row["packages"]:
            decisions[pkg].append(row["title"])
    for pkg, paths in groups.items():
        paths.sort()
        prod = [f for f in paths if not f.endswith("_test.go")]
        bad = [f for f in paths if files[f].get("Error")]
        imports = sum(direction == "out" for _, direction in edges[pkg])
        area, description = components.get(pkg, ("", ""))
        doc = next((files[f]["Doc"] for f in prod if files[f].get("Doc")), "")
        summary = f"Imports {imports} · used by {len(edges[pkg]) - imports} · tests {len(paths) - len(prod)}"
        lines = [doc[:560], f"Go files   {len(paths)}   ·   {summary}"]
        if description:
            lines.append(
                f"Desk · {status} · {desk['architecture/drift']['baseline'][:10]}   {description[:620]}"
            )
        lines.extend(decisions[pkg][:4])
        if bad:
            lines.insert(0, "Incomplete syntax · " + ", ".join(bad[:5]))
            badge, tone = "Partial", "amber"
        elif pkg in changed:
            badge, tone = "Changed", "blue"
        elif decisions[pkg]:
            count = len(decisions[pkg])
            badge, tone = (
                ("1 decision" if count == 1 else f"{count} decisions"),
                "lilac",
            )
        elif not prod:
            badge, tone = "Tests", "muted"
        else:
            badge, tone = "Package", "muted"
        row = impact.item(
            repo,
            pkg,
            badge,
            area or summary,
            lines,
            tone,
            source=(repo, (prod or paths)[0], 1),
        )
        row["key"] = pkg
        row["links"] = link_rows(repo, pkg, groups, edges[pkg], areas)
        if area:
            row["desk"] = kb.DESKS[repo] + "/architecture"
        pages["Packages"].append(row)
    pages["Packages"].sort(
        key=lambda row: (
            row["key"] != directory,
            row["key"] not in changed,
            row["key"].startswith("test/"),
            -len(decisions[row["key"]]),
            row["key"],
        )
    )
    if impact.rev(root, "HEAD") != head:
        raise ValueError("Checkout changed during scan")
    incomplete = sum(bool(v.get("Error")) for v in files.values())
    if incomplete:
        status += f" · parse errors in {incomplete}"
    return {
        "pages": pages,
        "scope": repo,
        "head": head,
        "status": kb.clean(status),
        "time": datetime.now().astimezone().strftime("%H:%M:%S"),
    }


def commits(repo, root, files, head):
    params = [":(top,literal)" + p for p in files]
    raw = impact.git(
        root,
        "log",
        "-12",
        "--no-show-signature",
        "--format=%H%x00%cs%x00%s",
        "-z",
        head,
        "--",
        *params,
    )
    parts = raw.decode(errors="replace").split("\0")
    result = []
    for i in range(0, len(parts) - 2, 3):
        sha, date, title = parts[i : i + 3]
        pr = re.search(r"\(#(\d+)\)$", title)
        link = None
        if repo in kb.GITHUB:
            target = "pull/" + pr[1] if pr else "commit/" + sha
            link = "https://github.com/kubebao/" + kb.GITHUB[repo] + "/" + target
        result.append(
            kb.row(
                repo,
                title,
                "Git",
                date + " · " + sha[:10],
                [sha],
                url=link,
                tone="muted",
            )
        )
    return result


def details(request):
    repo, root = checkout(request)
    if impact.rev(root, "HEAD") != request["head"]:
        raise ValueError("HEAD changed. Refresh the graph.")
    files = outline(root, request["package"])
    pages = {"Code": [], "Tests": []}
    for path, info in sorted(files.items()):
        test = path.endswith("_test.go")
        group = pages["Tests" if test else "Code"]
        symbols = info.get("Symbols", {})
        if test:
            symbols = {
                s: n
                for s, n in symbols.items()
                if s.startswith(("Test", "Example", "Benchmark", "Fuzz"))
            }
        for symbol, line in sorted(symbols.items(), key=lambda pair: pair[1]) or [
            (Path(path).name, 1)
        ]:
            label = "Test" if test else "Source"
            if info.get("Error"):
                label = "Partial"
            elif not symbols:
                label = "File"
            group.append(
                impact.item(
                    repo,
                    symbol,
                    label,
                    f"{Path(path).name}:{line}",
                    [path],
                    tone="amber" if info.get("Error") else "blue",
                    source=(repo, path, line),
                )
            )
            if symbols:
                group[-1]["source"]["symbol"] = symbol
    if impact.rev(root, "HEAD") != request["head"]:
        raise ValueError("HEAD changed. Refresh the graph.")
    pages["History"] = commits(repo, root, files, request["head"])
    return pages
