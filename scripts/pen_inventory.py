#!/usr/bin/env python3
"""Read Pencil (.pen) files: screens, reusable components and variables.

Existing .pen files are only read, never written. The one write is
new_blank_pen, which creates a new file and refuses to overwrite one.

CLI:
  pen_inventory.py scan PATH... [--format json|markdown]
  pen_inventory.py new-blank PATH
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from pathlib import Path
from typing import Any, Iterator

BLANK_PEN = {"version": "2.6", "children": []}
SKIP_DIRS = (".git", "node_modules")


def strip_json_comments(text: str) -> str:
    """Remove // line comments and /* */ block comments that are outside strings.

    A line comment keeps its newline. A block comment becomes its newlines,
    or one space if it has none, so tokens on either side stay apart.
    An unterminated block comment removes the rest of the text.
    """
    out = []
    i = 0
    n = len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            end = text.find("\n", i)
            if end == -1:
                break
            i = end
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                break
            newlines = text.count("\n", i, end)
            out.append("\n" * newlines if newlines else " ")
            i = end + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def load_pen(path) -> dict:
    text = Path(path).read_text(encoding="utf-8-sig")
    doc = json.loads(strip_json_comments(text))
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: top level is not a JSON object")
    return doc


def _children(node: dict) -> list:
    kids = node.get("children")
    if not isinstance(kids, list):
        return []
    return [k for k in kids if isinstance(k, dict)]


def _walk(nodes: list) -> Iterator[dict]:
    stack = list(reversed(nodes))
    while stack:
        node = stack.pop()
        yield node
        stack.extend(reversed(_children(node)))


def _screen(node: dict, page: Any) -> dict:
    return {
        "id": node.get("id"),
        "name": node.get("name"),
        "page": page,
        "width": node.get("width"),
        "height": node.get("height"),
    }


def _variable_names(variables: Any) -> list:
    if isinstance(variables, dict):
        return [str(k) for k in variables]
    if isinstance(variables, list):
        names = []
        for v in variables:
            if isinstance(v, str):
                names.append(v)
            elif isinstance(v, dict) and v.get("name") is not None:
                names.append(str(v["name"]))
        return names
    return []


def inventory(doc: dict) -> dict:
    top = _children(doc)
    screens = []
    pages = [c for c in top if c.get("type") == "page"]
    if pages:
        for page in pages:
            for child in _children(page):
                if child.get("type") == "frame":
                    screens.append(_screen(child, page.get("name")))
    else:
        for child in top:
            if child.get("type") == "frame":
                screens.append(_screen(child, None))
    components = [
        {"id": n.get("id"), "name": n.get("name")}
        for n in _walk(top)
        if n.get("reusable") is True
    ]
    return {
        "screens": screens,
        "components": components,
        "variables": _variable_names(doc.get("variables")),
    }


def _pen_files(root: Path) -> list:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in filenames:
            if name.lower().endswith(".pen"):
                found.append(Path(dirpath) / name)
    return sorted(found, key=str)


def _error_result(file: str, error: str) -> dict:
    return {"file": file, "screens": [], "components": [], "variables": [], "error": error}


def scan(paths: list) -> list:
    results = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            files = _pen_files(p)
        elif p.is_file():
            files = [p]
        else:
            results.append(_error_result(str(p), "not found"))
            continue
        for f in files:
            try:
                results.append({"file": str(f), **inventory(load_pen(f))})
            except (OSError, ValueError) as exc:
                results.append(_error_result(str(f), f"cannot read: {exc}"))
    return results


def _cell(value: Any) -> str:
    if value is None or value == "":
        return "—"
    return str(value).replace("|", "\\|").replace("\n", " ")


def _num(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _size(screen: dict) -> str:
    width, height = screen.get("width"), screen.get("height")
    if width is None or height is None:
        return "—"
    return f"{_num(width)}x{_num(height)}"


def to_markdown(results: list) -> str:
    if not results:
        return "No .pen files found.\n"
    blocks = []
    for r in results:
        lines = [f"## {r['file']}", ""]
        if r.get("error"):
            lines.append(f"Error: {r['error']}")
        else:
            if r["screens"]:
                lines.append("| Screen | Page | Size |")
                lines.append("|---|---|---|")
                for s in r["screens"]:
                    lines.append(f"| {_cell(s.get('name'))} | {_cell(s.get('page'))} | {_size(s)} |")
            else:
                lines.append("No screens.")
            lines.append("")
            names = [_cell(c.get("name")) for c in r["components"]]
            lines.append("Components: " + (", ".join(names) if names else "none"))
        blocks.append("\n".join(lines) + "\n")
    return "\n".join(blocks)


def new_blank_pen(path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        fh = open(p, "x", encoding="utf-8")
    except FileExistsError:
        raise FileExistsError(f"{p} already exists") from None
    with fh:
        json.dump(copy.deepcopy(BLANK_PEN), fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    return p


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="pen_inventory.py", description="Read .pen files; create a blank .pen file.")
    sub = parser.add_subparsers(dest="command", required=True)
    p_scan = sub.add_parser("scan", help="list screens, components and variables")
    p_scan.add_argument("paths", nargs="+", metavar="PATH")
    p_scan.add_argument("--format", choices=("json", "markdown"), default="json")
    p_new = sub.add_parser("new-blank", help="write a blank .pen file (never overwrites)")
    p_new.add_argument("path", metavar="PATH")
    args = parser.parse_args(argv)

    if args.command == "scan":
        results = scan(args.paths)
        if args.format == "markdown":
            sys.stdout.write(to_markdown(results))
        else:
            print(json.dumps(results, indent=2, ensure_ascii=False))
        return 0
    try:
        written = new_blank_pen(args.path)
    except FileExistsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(str(written))
    return 0


if __name__ == "__main__":
    sys.exit(main())
