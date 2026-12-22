"""Read local Markdown into styled terminal rows. No HTML, command or link execution."""

import re
from difflib import SequenceMatcher

from markdown_it import MarkdownIt
from markdown_it.tree import SyntaxTreeNode
from mdit_py_plugins.dollarmath import dollarmath_plugin
from mdit_py_plugins.texmath import texmath_plugin
from notation import math_text, mermaid
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Token
from rich.console import Console
from rich.text import Text

parser = (
    MarkdownIt("commonmark", {"html": False})
    .enable(["strikethrough", "table"])
    .use(dollarmath_plugin, allow_digits=False, allow_space=False, allow_labels=False)
    .use(texmath_plugin, delimiters="brackets")
)
console = Console()


def spans(text):
    runs = []
    colors = [text.style or "fg"] * len(text)
    for s in text.spans:
        colors[s.start : s.end] = [s.style] * (s.end - s.start)
    for ch, c in zip(text.plain, colors):
        if runs and runs[-1][0] == c:
            runs[-1][1] += ch
        else:
            runs.append([c, ch])
    return runs


def rich(node, style="fg"):
    style = {
        "strong": "bold",
        "link": "link",
        "em": "em",
        "code_inline": "inline",
        "s": "muted",
    }.get(node.type, style)
    if node.type in ("softbreak", "hardbreak"):
        return Text(" " if node.type == "softbreak" else "\n")
    if node.type == "image":
        return Text("▧ " + (node.content or "Image"), "muted")
    if node.type == "math_inline":
        return Text(math_text(node.content), "math")
    if not node.children:
        return Text(node.content, style)
    t = Text()
    for child in node.children:
        t.append(rich(child, style))
    return t


def code_lines(text, language):
    try:
        lexer = get_lexer_by_name(language)
    except ValueError:
        lexer = get_lexer_by_name("text")
    line = Text()
    for typ, part in lex(text, lexer):
        color = next(
            (
                k
                for family, k in (
                    (Token.Comment, "muted"),
                    (Token.Keyword, "violet"),
                    (Token.Name.Tag, "key"),
                    (Token.Name.Builtin, "key"),
                    (Token.Name.Function, "key"),
                    (Token.Literal.String, "val"),
                    (Token.Literal.Number, "num"),
                    (Token.Punctuation, "muted"),
                    (Token.Operator, "violet"),
                )
                if typ in family
            ),
            "fg",
        )
        for i, s in enumerate(part.split("\n")):
            if i:
                yield line
                line = Text()
            if s:
                line.append(s, color)
    if line:
        yield line


def clean(raw):
    return re.sub(
        r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]",
        "",
        raw.replace("\r\n", "\n"),
    )


def parse(raw, width):
    width = max(32, min(110, int(width)))
    lines = clean(raw).expandtabs(4).splitlines()
    title = ""
    refs = []
    links = []
    headings = []
    out = []
    source = 1

    def add(text=None, kind=""):
        out.append([source, kind, spans(text) if text else []])

    def wrap(text, w):
        return list(text.wrap(console, max(1, w), overflow="fold")) or [Text("")]

    def para(text, mark="", color="muted", kind=""):
        for n, t in enumerate(wrap(text, width - len(mark))):
            add(
                Text(mark if not n or mark == "│  " else " " * len(mark), color).append(
                    t
                ),
                kind,
            )

    def gap():
        if out and out[-1][2]:
            add()

    start = 0
    if lines[:1] == ["---"] and "---" in lines[1:]:
        start = lines.index("---", 1) + 1
        inside = False
        for num, line in enumerate(lines[:start], 1):
            if line.startswith("title:"):
                title = line[6:].strip().strip("\"'")
                source = num
            if line.strip() == "verifiedBy:":
                inside = True
            elif inside and re.match(r"\s+- ", line):
                refs.append([num, line.strip()[2:].strip("'\"")])
            elif line and not line.startswith(" "):
                inside = False
        if title:
            para(Text(title, "title"), "▰  ", "key", "title")
            gap()

    def table(node):
        nonlocal source
        first = source
        rows = [
            [rich(cell, "bold" if cell.type == "th" else "fg") for cell in row.children]
            for part in node.children
            for row in part.children
        ]
        n = len(rows[0])
        space = width - 3 * (n - 1)
        if space < n * 9:
            for i, row in enumerate(rows[1:]):
                source = first + i + 2
                for label, value in zip(rows[0], row):
                    para(Text(label.plain + "  ", "key").append(value))
                gap()
            return
        sizes = [max(6, max(c.cell_len for c in column)) for column in zip(*rows)]
        sizes = [min(space, v) for v in sizes]
        while sum(sizes) > space:
            sizes[sizes.index(max(sizes))] -= 1
        for i, row in enumerate(rows):
            source = first + i + (i > 0)
            parts = [wrap(t, k) for k, t in zip(sizes, row)]
            for j in range(max(map(len, parts))):
                line = Text()
                for col, size in enumerate(sizes):
                    cell = parts[col][j] if j < len(parts[col]) else Text()
                    if col:
                        line.append(" │ ", "dim")
                    line.append(cell)
                    line.append(" " * (size - cell.cell_len))
                add(line, "th" if not i else "td")
            if not i:
                add(Text("─┼─".join("─" * s for s in sizes), "dim"), "td")

    def code(data, language, caption, n):
        nonlocal source
        if language.lower() in ("math", "latex", "tex"):
            para(Text(math_text(data.strip()), "math"), "  ", "key", "math")
            return
        if language.lower() == "mermaid":
            diagram = mermaid(data)
            if diagram:
                wide = max(Text(row).cell_len for row in diagram) > width
                para(
                    Text("MERMAID", "key").append(
                        "   ← → pan" if wide else "", "muted"
                    ),
                    "◇  ",
                    "dim",
                )
                for row in diagram:
                    add(Text(row, "diagram"), "diagram")
                return
            caption = "Source · preview unavailable"
        label = language.upper() or "TEXT"
        para(
            Text(label, "key").append(("   " + caption) if caption else "", "muted"),
            "╭─ ",
            "dim",
            "code",
        )
        for i, t in enumerate(code_lines(data, language)):
            source = n + i
            for j, part in enumerate(wrap(t, width - 4)):
                add(Text("│   " if not j else "│ ↳ ", "dim").append(part), "code")
        add(Text("╰" + "─" * (width - 1), "dim"), "code")

    def blocks(md, offset, prefix="", tone="muted", compact=False):
        nonlocal source
        for node in SyntaxTreeNode(parser.parse(md)).children:
            source = offset + node.map[0] if node.map else offset
            tag = node.type
            for child in node.walk():
                if child.type == "link":
                    links.append(
                        [source, rich(child).plain, child.attrGet("href") or ""]
                    )
            if not compact:
                gap()
            if tag == "heading":
                depth = int(node.tag[1])
                headings.append([source, len(out), rich(node).plain, depth])
                para(
                    rich(node, "title" if depth < 2 else "head"),
                    "▰  " if depth == 1 else "§  " if depth == 2 else "›  ",
                    "key" if depth < 3 else "muted",
                    "title" if depth == 1 else "head",
                )
            elif tag in ("math_block", "math_block_eqno"):
                code(node.content, "math", "", source)
            elif tag in ("fence", "code_block"):
                code(
                    node.content,
                    (node.info.split() or ["text"])[0],
                    "",
                    source + (tag == "fence"),
                )
            elif tag == "table":
                table(node)
            elif tag in ("ordered_list", "bullet_list"):
                for i, item in enumerate(node.children):
                    for j, child in enumerate(item.children):
                        source = offset + (child.map or node.map)[0]
                        marker = (
                            (
                                str((node.attrGet("start") or 1) + i) + ". "
                                if tag == "ordered_list"
                                else "•  "
                            )
                            if not j
                            else "   "
                        )
                        t = rich(child)
                        if t.plain[:4].lower() in ("[x] ", "[ ] "):
                            marker = "☑  " if t.plain[1] != " " else "☐  "
                            t = t[4:]
                        para(t, prefix + marker, "key")
            elif tag == "blockquote":
                for child in node.children:
                    para(rich(child), "│  ", "violet", "quote")
            elif tag == "hr":
                add(Text("─" * width, "dim"))
            elif tag == "paragraph":
                para(rich(node), prefix, tone, "quote" if prefix else "")

    cursor = start
    body = "\n".join(lines)
    short = re.compile(
        r"^{{< (command|callout|checklist)\b([^\n]*?) >}}\n(.*?)^{{< /\1 >}}[ \t]*$",
        re.DOTALL | re.MULTILINE,
    )
    plain = parser.parse(body)
    fenced = [t.map for t in plain if t.type in ("fence", "code_block") and t.map]
    for match in short.finditer(body):
        idx = body.count("\n", 0, match.start())
        if idx < cursor or any(a <= idx < b for a, b in fenced):
            continue
        blocks("\n".join(lines[cursor:idx]), cursor + 1)
        tag, args, data = match.groups()
        attrs = dict(re.findall(r'(\w+)="([^"]*)"', args))
        cursor = idx + 2 + data.count("\n")
        source = idx + 1
        gap()
        caption = attrs.get("title", "")
        if tag == "command":
            lang = "yaml" if re.match(r"^[\w.-]+:", data) else "bash"
            code(data, lang, caption, idx + 2)
        elif tag == "checklist":
            para(Text(caption, "head"), "☷  ", "key")
            blocks(
                re.sub(r"^- ", "- [ ] ", data, flags=re.MULTILINE),
                idx + 2,
                compact=True,
            )
        else:
            color = "num" if attrs.get("type") in ("danger", "warning") else "key"
            para(
                Text(caption or attrs.get("type", "Note").title(), color),
                "◆  ",
                color,
                "quote",
            )
            blocks(data, idx + 2, "│  ", color, True)
    blocks("\n".join(lines[cursor:]), cursor + 1)
    return {
        "title": title,
        "rows": out,
        "outline": headings,
        "refs": refs,
        "links": links,
        "source": lines,
    }


def diff_rows(before, after):
    """Match rendered rows including styled runs. Deletions use the next live line."""

    def keys(rows):
        return [(kind, tuple(map(tuple, runs))) for _, kind, runs in rows]

    matcher = SequenceMatcher(
        None, keys(before), keys(after), autojunk=max(len(before), len(after)) > 3000
    )
    out = []
    hunks = []
    for op, a, b, x, y in matcher.get_opcodes():
        if op != "equal":
            hunks.append(len(out) + 1)
            line = after[min(x, len(after) - 1)][0] if after else 1
            for old in before[a:b]:
                out.append([line, old[1], old[2], "-"])
        for new in after[x:y]:
            out.append([*new, "+" if op != "equal" else " "])
    return out, hunks


def render(raw, width, source=False, old=None):
    columns = width - (2 if old is not None else 0)
    result = parse(raw, columns)

    def plain(content):
        lines = clean(content).replace("\t", "→   ").splitlines()
        rows = [[n, "source", [["fg", line]]] for n, line in enumerate(lines, 1)]
        if (
            old is not None
            and content
            and not content.endswith("\n")
            and raw.endswith("\n") != old.endswith("\n")
        ):
            rows.append(
                [len(lines), "source", [["muted", "No newline at end of file"]]]
            )
        return rows

    if source:
        result["rows"] = plain(raw)
    if old is not None:
        before = plain(old) if source else parse(old, columns)["rows"]
        rows, hunks = diff_rows(before, result["rows"])
        if not hunks and not source and old != raw:
            rows, hunks = diff_rows(plain(old), plain(raw))
            result["fallback"] = True
        result.update(rows=rows, hunks=hunks)
    del result["source"]
    return result
