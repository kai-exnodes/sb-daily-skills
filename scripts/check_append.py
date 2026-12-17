"""Append-only checks and safe line insertion for Trello card descriptions.

Used before any description write: the new text must keep every non-blank line
of the old text, in the same order (spec D7, section 6.7).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

DEFAULT_BEFORE_MARKERS = ("Not in", "Planning and QA notes")

_MD_HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
_BOLD_LINE = re.compile(r"^\*\*([^*]+)\*\*:?$")


def heading_text(line: str) -> str | None:
    """Return the text of a heading line, or None if the line is not a heading.

    Headings are markdown `#`..`######` lines and lines that are bold and nothing
    else (`**Tickets**`, `**Tickets:**`). Bullets and plain text are not headings.
    """
    s = line.strip()
    m = _MD_HEADING.match(s)
    if m:
        text = m.group(1).strip()
        if text.startswith("**") and text.endswith("**") and len(text) > 4:
            text = text[2:-2].strip()
        return text or None
    m = _BOLD_LINE.match(s)
    if m:
        text = m.group(1).strip().rstrip(":").strip()
        return text or None
    return None


def _content_lines(text: str) -> list[str]:
    return [ln.rstrip() for ln in text.split("\n") if ln.strip()]


def is_append_only(old: str, new: str) -> tuple[bool, str]:
    """True when every non-blank old line (rstrip) appears in new, in the same order."""
    new_lines = _content_lines(new)
    pos = 0
    for line in _content_lines(old):
        while pos < len(new_lines) and new_lines[pos] != line:
            pos += 1
        if pos == len(new_lines):
            return False, "missing line: " + line
        pos += 1
    return True, ""


def _find_heading(lines: list[str], wanted: str) -> int | None:
    target = (heading_text(wanted) or wanted.strip()).lower()
    for i, line in enumerate(lines):
        text = heading_text(line)
        if text is not None and text.lower() == target:
            return i
    return None


def _insert_into_section(lines: list[str], idx: int, new_lines: list[str]) -> list[str]:
    end = len(lines)
    for j in range(idx + 1, len(lines)):
        if heading_text(lines[j]) is not None:
            end = j
            break
    last = idx
    for j in range(idx + 1, end):
        if lines[j].strip():
            last = j
    return lines[: last + 1] + list(new_lines) + lines[last + 1:]


def insert_lines(desc: str, lines: list[str], heading: str | None = None,
                 new_heading: str | None = None,
                 before_markers: tuple[str, ...] = DEFAULT_BEFORE_MARKERS) -> str:
    """Insert lines into a description without changing any existing line.

    - heading found (case-insensitive): lines go after the last non-blank line of
      that section; a section ends at the next heading line or at the end.
    - else new_heading given: if a heading with that text already exists, use that
      section; otherwise insert a "### <new_heading>" block before the first heading
      whose text starts with a before_marker, or at the end.
    - else: ValueError.
    """
    doc = desc.split("\n") if desc.strip() else []
    new_lines = [ln.rstrip() for ln in lines]
    for wanted in (heading, new_heading):
        if wanted and wanted.strip():
            idx = _find_heading(doc, wanted)
            if idx is not None:
                return "\n".join(_insert_into_section(doc, idx, new_lines))
    if not (new_heading and new_heading.strip()):
        if heading is None or not heading.strip():
            raise ValueError("no heading given and no new_heading to create")
        raise ValueError("heading not found: " + heading)
    markers = tuple(m.lower() for m in before_markers)
    at = len(doc)
    for i, line in enumerate(doc):
        text = heading_text(line)
        if text is not None and text.lower().startswith(markers):
            at = i
            break
    block = ["### " + new_heading.strip()] + new_lines
    if at > 0 and doc[at - 1].strip():
        block = [""] + block
    if at == len(doc) or doc[at].strip():
        block = block + [""]
    return "\n".join(doc[:at] + block + doc[at:])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Exit 0 if NEW_FILE keeps every non-blank line of OLD_FILE in order.")
    parser.add_argument("old_file")
    parser.add_argument("new_file")
    args = parser.parse_args(argv)
    try:
        old = Path(args.old_file).read_text(encoding="utf-8")
        new = Path(args.new_file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print("error: " + str(exc), file=sys.stderr)
        return 2
    ok, reason = is_append_only(old, new)
    if ok:
        print("OK")
        return 0
    print(reason)
    return 1


if __name__ == "__main__":
    sys.exit(main())
