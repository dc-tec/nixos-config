"""Local Operator Client comparisons for the Rex impact panel."""

import json
import os
import re
import subprocess
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

import kubebao as kb
import workspaces as ws

CLIENT = "Operator Client"
MODULE = "github.com/kubebao/openbao-operator-client"
INDEX = Path(__file__).with_name("impact-index")
PAGES = ("Consumers", "Packages", "Symbols", "Code", "Tests", "Docs")
ERRORS = (OSError, ValueError, subprocess.SubprocessError)
ENV = dict(
    os.environ,
    GOTOOLCHAIN="local",
    GOENV="off",
    GOFLAGS="",
    GOWORK="off",
    GOPROXY="off",
    GIT_NO_LAZY_FETCH="1",
    GIT_NO_REPLACE_OBJECTS="1",
    GIT_OPTIONAL_LOCKS="0",
)


def run(argv, data=None):
    return subprocess.check_output(
        argv, input=data, stderr=subprocess.DEVNULL, timeout=5, env=ENV
    )


def git(root, *args, data=None):
    return run(["git", "-c", "core.fsmonitor=false", "-C", root, *args], data)


def rev(root, ref):
    return git(root, "rev-parse", "--verify", "--end-of-options", ref).decode().strip()


def roots_for(checkout):
    roots = kb.repositories()
    if checkout:
        name, path = kb.identify(checkout, roots)
        roots[name] = path
    return roots


def source_file(root, name):
    rel = Path(name)
    if (
        rel.is_absolute()
        or ".." in rel.parts
        or rel.suffix not in (".go", ".md", ".mdx", ".mod")
    ):
        raise ValueError("Invalid source path")
    path = root / rel
    if path.resolve() != path or not path.is_file():
        raise ValueError("Source unavailable")
    return path


def resolve_symbol(info, symbol):
    matches = [
        line
        for name, line in info.get("Symbols", {}).items()
        if name == symbol or name.endswith("." + symbol)
    ]
    return matches[0] if len(matches) == 1 else None


def open_source(req):
    root = roots_for(req.get("checkout"))[req["repo"]]
    path = source_file(root, req["file"])
    line = int(req["line"])
    if req.get("symbol"):
        payload = {"Architecture": True, "Files": {req["file"]: path.read_text()}}
        info = json.loads(run([INDEX], json.dumps(payload).encode()))
        line = resolve_symbol(info[req["file"]], req["symbol"])
        if not line:
            raise ValueError("The cited symbol moved or is ambiguous")
    if line < 1:
        raise ValueError("Invalid source line")
    editor = ws.terminal(
        root,
        "nvim",
        "--clean",
        "-i",
        "NONE",
        "-n",
        "-M",
        "-R",
        "--cmd",
        # Nixvim prepends plugin paths even with --clean.
        "set runtimepath=$VIMRUNTIME packpath=$VIMRUNTIME nomodeline number cursorline",
        "+nnoremap <silent> q <Cmd>quit<CR>",
        f"+{line}",
        "+normal! zz",
        "--",
        str(path),
    )
    ws.api(
        "new_layer",
        session_id=req["session"],
        window_id=req["window"],
        bounds=[0.03, 0.04, 0.94, 0.92],
        layout=editor,
        focus=True,
    )
    return {}


def manifest(root):
    path = source_file(root, "go.mod")
    mod = json.loads(run(["go", "mod", "edit", "-json", path]))
    if not (mod.get("Module") or {}).get("Path"):
        raise ValueError("Missing module declaration")
    return mod


def eligible(name):
    parts = Path(name).parts
    return not any(
        p in {"vendor", "testdata", "node_modules"} or p.startswith((".", "_"))
        for p in parts
    )


def working_files(root, client=False, *, go_only=False, package=None):
    data = git(
        root,
        "ls-files",
        "-z",
        "--cached",
        "--others",
        "--exclude-standard",
        "--",
        "*.go",
        *([] if go_only else ["*.md", "*.mdx"]),
        "*/go.mod",
    )
    names = set(data.decode().split("\0")) - {""}
    nested = [s[:-6] for s in names if s.endswith("/go.mod") and (root / s).is_file()]
    files = {}
    for name in sorted(names):
        if package is not None and str(Path(name).parent) != package:
            continue
        if (
            not eligible(name)
            or name.endswith("/go.mod")
            or name.startswith(tuple(nested))
        ):
            continue
        if client and (not name.endswith(".go") or name.endswith("_test.go")):
            continue
        if not (root / name).exists() and not (root / name).is_symlink():
            continue  # Unstaged deletion.
        files[name] = source_file(root, name).read_text()
    return files


def pinned_files(root, commit):
    """Read the actual pinned tree, never the merge base of divergent branches."""
    entries = {}
    listing = git(root, "ls-tree", "-r", "-z", commit).decode()
    for entry in listing.split("\0"):
        if not entry:
            continue
        meta, name = entry.split("\t", 1)
        if eligible(name):
            entries[name] = meta.split()
    nested = tuple(n[:-6] for n in entries if n.endswith("/go.mod"))
    blobs = {}
    for name, (mode, _, oid) in entries.items():
        if (
            name.endswith(".go")
            and not name.endswith("_test.go")
            and not name.startswith(nested)
        ):
            if not mode.startswith("100"):
                raise ValueError("Unsupported Git object")
            blobs[name] = oid
    data = git(
        root,
        "cat-file",
        "--batch",
        data="".join(oid + "\n" for oid in blobs.values()).encode(),
    )
    files, pos = {}, 0
    for name, oid in blobs.items():
        end = data.index(b"\n", pos)
        header = data[pos:end].decode().split()
        if header[:2] != [oid, "blob"]:
            raise ValueError("Missing pinned source")
        pos = end + 1
        size = int(header[2])
        files[name] = data[pos : pos + size].decode()
        pos += size + 1
    return files


def syntax(files, names=None):
    req = {"Files": {k: v for k, v in files.items() if k.endswith(".go")}}
    if names is not None:
        req.update(Module=MODULE, Names=names)
    result = json.loads(run([INDEX], json.dumps(req).encode()))
    if any(v["Error"] for v in result.values()):
        raise ValueError("Incomplete Go syntax")
    return result


def declarations(index):
    result = {}
    for file, entry in index.items():
        for symbol, decl in entry["Declarations"].items():
            key = (str(Path(file).parent), symbol)
            if key in result:
                # A build-constrained variant cannot be selected by syntax alone.
                raise ValueError("Multiple definitions")
            result[key] = (decl["Digest"], file, decl["Line"], decl["Calls"] or [])
    return result


def changes(before, after):
    """Keep the shortest same-package call path, without mixing revisions."""
    delta = {}
    for key in sorted(before.keys() | after.keys()):
        if key not in before:
            status = "Added"
        elif key not in after:
            status = "Removed"
        elif before[key][0] != after[key][0]:
            status = "Edited"
        else:
            continue
        delta[key] = (status, (after.get(key) or before[key])[1:3], [])
    direct = set(delta)
    for version in (after, before):
        callers = defaultdict(set)
        for key, (_, _, _, calls) in version.items():
            for fn in calls:
                callers[key[0], fn].add(key)
        seen = direct & version.keys()
        queue = deque((key, [key[1]]) for key in sorted(seen))
        while queue:
            target, chain = queue.popleft()
            for key in sorted(callers[target] - seen):
                seen.add(key)
                path = [key[1], *chain]
                queue.append((key, path))
                if key not in delta or len(path) < len(delta[key][2]):
                    delta[key] = ("Via call", after[key][1:3], path)
    return {key: v for key, v in delta.items() if key[1].split(".")[-1][0].isupper()}


def resolve_pin(root, version):
    pseudo = re.search(r"[.-]\d{14}-([0-9a-f]{12,40})(?:\+incompatible)?$", version)
    ref = (
        pseudo.group(1)
        if pseudo
        else "refs/tags/" + version.removesuffix("+incompatible")
    )
    return rev(root, ref + "^{commit}")


def comparison(root, version, current, index, head):
    pin = resolve_pin(root, version)
    tree = rev(root, pin + "^{tree}")
    old = pinned_files(root, pin)
    changed = {p for p in old.keys() | current.keys() if old.get(p) != current.get(p)}
    packages = {str(Path(p).parent) for p in changed}
    before = declarations(syntax(old)) if changed else declarations(index)
    after = declarations(index)
    delta = changes(before, after)
    notes = []
    if pin == head:
        state = "At HEAD"
    elif tree == rev(root, head + "^{tree}"):
        state = "Same tree"
        notes.append("The two commit IDs differ but their complete Git trees match.")
    else:
        state = "Different"
        # Squash merges may preserve a source tree without preserving the commit ID.
        for pair in (
            git(root, "log", "--first-parent", "-256", "--format=%H %T", head)
            .decode()
            .splitlines()
        ):
            sha, candidate = pair.split()
            if candidate == tree:
                if sha != pin:
                    notes.append(
                        f"Pin {pin[:10]} has the same tree as {sha[:10]} on the client branch."
                    )
                break
    if changed:
        state = "Local edits" if state != "Different" else "Review"
    elif state == "Different":
        state = "Same Go"
    indirect = sum(bool(v[2]) for v in delta.values())
    notes.append(
        f"{len(changed)} production Go files differ across {len(packages)} packages. "
        f"{len(delta) - indirect} exports differ. {indirect} more call changed code."
    )
    return state, notes, packages, delta


def item(
    repo, title, badge, detail, lines=(), tone="blue", *, package=None, source=None
):
    result = kb.row(repo, title, badge, detail, lines, tone=tone)
    if package:
        result["package"] = package
    if source:
        target, file, line = source
        result["source"] = {"repo": target, "file": file, "line": line}
    return result


def inspect_consumer(pages, name, root, client, head, current, index):
    mod = manifest(root)
    requirement = next(
        (r for r in mod.get("Require") or [] if r["Path"] == MODULE), None
    )
    if not requirement:
        return item(
            name,
            name,
            "No pin",
            "No client requirement in go.mod",
            [
                "Indirect dependencies, API use and other contracts are outside this comparison."
            ],
            "muted",
            source=(name, "go.mod", 1),
        )
    version = requirement["Version"]
    lines = (root / "go.mod").read_text().splitlines()
    pin_line = next(
        (i for i, line in enumerate(lines, 1) if MODULE in line and version in line), 1
    )
    replaced = any(
        r["Old"]["Path"] == MODULE and r["Old"].get("Version", version) == version
        for r in mod.get("Replace") or []
    )
    notes = [
        f"Requires {version}",
        f"Checkout   {root.name}   ·   {rev(root, 'HEAD')[:10]}",
    ]
    if requirement.get("Indirect"):
        notes.append("The requirement is marked indirect.")
    packages, delta = set(), {}
    if replaced:
        state = "Replaced"
        notes.append("Active go.mod replacement. The declared pin is not compared.")
    else:
        try:
            state, comparison_notes, packages, delta = comparison(
                client, version, current, index, head
            )
            notes += comparison_notes
        except ERRORS:
            state = "Unknown"
            notes.append(
                "Could not resolve the local pin or parse its source. No comparison available."
            )
    known = state not in ("Unknown", "Replaced")
    names = {str(Path(f).parent): v["Package"] for f, v in index.items()}
    files = working_files(root)
    refs = syntax(files, names)
    imports = defaultdict(list)
    uses = defaultdict(list)
    for file, entry in refs.items():
        for ref in entry["References"] or []:
            pkg, symbol = ref["Package"], ref["Name"]
            loc = (file, ref["Line"])
            if symbol:
                uses[pkg, symbol].append((*loc, ref["Function"]))
            else:
                imports[pkg].append(loc)
    hits = uses.keys() & delta.keys()
    touched = imports.keys() & packages
    via = sum(bool(delta[key][2]) for key in hits)
    summary = (
        f"{len(touched)}/{len(imports)} imports changed · {len(hits) - via} direct · {via} via calls"
        if known
        else "Comparison unavailable"
    )
    for key in sorted(hits)[:5]:
        notes.append(
            f"{key[0]}."
            + " → ".join(delta[key][2] or [key[1]])
            + f"   ·   {delta[key][0]}"
        )
    notes.insert(0, summary)
    notes.append(
        "Direct matches are qualified Go references. Package changes can also affect callers indirectly."
    )
    if not known:
        notes.append("Verify the effective client version before planning an update.")
    elif packages:
        notes.append(
            "Check affected tests and documentation before updating the pin. Tests were not run."
        )
    else:
        notes.append(
            "No production Go source changes to coordinate. Compatibility is unverified."
        )
    package_rows(pages["Packages"], name, imports, packages, delta, hits, known)
    symbol_rows(pages["Symbols"], name, delta, uses)
    reference_rows(pages, name, uses, packages, delta, known)
    doc_rows(pages["Docs"], name, files, version, uses.keys() | delta.keys())
    return item(
        name,
        name,
        state,
        summary if known else version,
        notes,
        "amber" if not known or packages else "green",
        source=(name, "go.mod", pin_line),
    )


def package_rows(rows, name, imports, packages, delta, hits, known):
    for pkg in sorted(imports.keys() | packages):
        sites = imports[pkg]
        symbols = [sym for p, sym in delta if p == pkg]
        direct = sorted(sym for p, sym in hits if p == pkg)
        if not known:
            badge, tone = "Unknown", "amber"
        elif not sites:
            badge, tone = "No import", "muted"
        elif direct:
            badge, tone = (
                "Matched",
                "red"
                if any(delta[pkg, s][0] == "Removed" for s in direct)
                else "amber",
            )
        elif pkg in packages:
            badge, tone = "Package", "blue"
        else:
            badge, tone = "Same", "muted"
        rows.append(
            item(
                name,
                pkg,
                badge,
                f"{len(sites)} importing files"
                + (f" · {len(symbols)} affected exports" if known else ""),
                [
                    "Relevant references   " + ", ".join(direct) if direct else "",
                    "Imported by"
                    if sites
                    else "No import found in the consumer sources.",
                    *(f"{file}:{line}" for file, line in sites),
                ],
                tone,
                package=pkg,
                source=(name, *sites[0]) if sites else None,
            )
        )


def symbol_rows(rows, name, delta, uses):
    for (pkg, symbol), (change, (file, line), chain) in delta.items():
        refs = uses.get((pkg, symbol), [])
        title = pkg + "." + symbol
        rows.append(
            item(
                name,
                title,
                change,
                f"{len(refs)} references · {file}:{line}",
                [
                    " → ".join(chain),
                    (
                        "Pinned declaration"
                        if change == "Removed"
                        else "Client declaration"
                    )
                    + f"   {file}:{line}",
                    "Receiver methods are not resolved." if "." in symbol else "",
                    *(f"{f}:{n}   {fn}" for f, n, fn in refs),
                ],
                "red" if refs and change == "Removed" else "amber" if refs else "muted",
                package=pkg,
                source=(CLIENT, file, line) if change != "Removed" else None,
            )
        )


def reference_rows(pages, name, uses, packages, delta, known):
    muted = "muted" if known else "amber"
    for (pkg, symbol), locations in uses.items():
        for page, test in (("Code", False), ("Tests", True)):
            sites = [
                (f, n, fn) for f, n, fn in locations if f.endswith("_test.go") == test
            ]
            if not sites:
                continue
            change = delta.get((pkg, symbol))
            badge = (
                change[0] if change else "Package" if pkg in packages else "Reference"
            )
            tone = (
                "red"
                if badge == "Removed"
                else "amber"
                if change
                else "blue"
                if pkg in packages
                else muted
            )
            file, line, _ = sites[0]
            entry = item(
                name,
                pkg + "." + symbol,
                badge if known else "Unknown",
                f"{file}:{line}",
                [
                    " → ".join(change[2]) if change else "",
                    f"{len(sites)} references"
                    + (" in test source · not executed" if test else ""),
                    *(f"{f}:{n}   {fn}" for f, n, fn in sites),
                ],
                tone,
                package=pkg,
                source=(name, file, line),
            )
            if len(sites) > 1:
                entry["sites"] = [
                    {"repo": name, "file": f, "line": n, "label": kb.clean(f"{f}:{n}")}
                    for f, n, _ in sites
                ]
            pages[page].append(entry)


def doc_rows(rows, name, files, version, symbols):
    terms = [MODULE, version, "openbao-operator-client", "shared client"]
    terms += [f"{pkg}.{sym}" for pkg, sym in symbols]
    pattern = re.compile("|".join(map(re.escape, terms)), re.IGNORECASE)
    for file, text in files.items():
        if not file.endswith((".md", ".mdx")):
            continue
        matches = [
            (n, s.strip())
            for n, s in enumerate(text.splitlines(), 1)
            if pattern.search(s)
        ]
        if matches:
            rows.append(
                item(
                    name,
                    file,
                    "Mention",
                    f"{len(matches)} matching lines",
                    [f"L{n}   {s[:220]}" for n, s in matches],
                    source=(name, file, matches[0][0]),
                )
            )


def snapshot(checkout=""):
    roots = roots_for(checkout)
    client = roots.pop(CLIENT)
    if manifest(client)["Module"]["Path"] != MODULE:
        raise ValueError("Operator Client module mismatch")
    head = rev(client, "HEAD")
    current = working_files(client, client=True)
    if not current:
        raise ValueError("Client source unavailable")
    index = syntax(current)
    pages = {k: [] for k in PAGES}
    for name, root in roots.items():
        try:
            result = inspect_consumer(pages, name, root, client, head, current, index)
        except ERRORS:
            result = item(
                name,
                name,
                "Unknown",
                "Check the local checkout, go.mod and Go syntax",
                tone="red",
            )
        pages["Consumers"].append(result)
    if rev(client, "HEAD") != head:
        raise ValueError("Client changed during comparison")
    for rows in pages.values():
        rows.sort(
            key=lambda r: (
                ("red", "amber", "blue", "green", "muted").index(r["tone"]),
                r["repo"],
                r["title"],
            )
        )
    return {
        "pages": pages,
        "time": datetime.now().astimezone().strftime("%H:%M:%S"),
        "scope": "",
        "client": head[:10],
        "checkout": kb.clean(Path(checkout).name) if checkout else "",
    }
