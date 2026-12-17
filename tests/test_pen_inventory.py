from __future__ import annotations


import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

import pen_inventory
from pen_inventory import (
    BLANK_PEN,
    inventory,
    load_pen,
    new_blank_pen,
    scan,
    strip_json_comments,
    to_markdown,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pen"
FLAT = FIXTURES / "flat.pen"
PAGES = FIXTURES / "pages.pen"


def find_node(nodes, node_id):
    for node in nodes:
        if node.get("id") == node_id:
            return node
        found = find_node(node.get("children", []), node_id)
        if found is not None:
            return found
    return None


class StripJsonCommentsTest(unittest.TestCase):
    def test_line_comment_removed_newline_kept(self):
        self.assertEqual(strip_json_comments('{"a": 1} // tail\n'), '{"a": 1} \n')

    def test_line_comment_at_end_without_newline(self):
        self.assertEqual(strip_json_comments('{"a": 1} // tail'), '{"a": 1} ')

    def test_only_a_comment(self):
        self.assertEqual(strip_json_comments("// only"), "")

    def test_inline_block_comment_becomes_space(self):
        self.assertEqual(strip_json_comments("a/*x*/b"), "a b")

    def test_multiline_block_comment_keeps_newlines(self):
        self.assertEqual(strip_json_comments("a/*\n\n*/b"), "a\n\nb")

    def test_unterminated_block_comment_drops_rest(self):
        self.assertEqual(strip_json_comments("1 /* open"), "1 ")

    def test_slashes_inside_strings_survive(self):
        text = '{"url": "https://x.y/z", "c": "/* keep */", "d": "a // b"}'
        self.assertEqual(strip_json_comments(text), text)

    def test_escaped_quote_does_not_end_string(self):
        text = '{"a": "say \\"hi\\" // still string"} // gone'
        self.assertEqual(strip_json_comments(text), '{"a": "say \\"hi\\" // still string"} ')
        self.assertEqual(json.loads(strip_json_comments(text)), {"a": 'say "hi" // still string'})

    def test_escaped_backslash_before_closing_quote(self):
        text = '{"p": "C:\\\\"} // gone'
        self.assertEqual(json.loads(strip_json_comments(text)), {"p": "C:\\"})

    def test_empty_text(self):
        self.assertEqual(strip_json_comments(""), "")


class LoadPenTest(unittest.TestCase):
    def test_flat_fixture_loads_and_string_with_slashes_survives(self):
        doc = load_pen(FLAT)
        self.assertEqual(doc["version"], "2.6")
        help_text = find_node(doc["children"], "txt-help")
        self.assertEqual(help_text["content"], "Help: https://example.com/help // not a comment")
        button_text = find_node(doc["children"], "txt-button")
        self.assertEqual(button_text["content"], "Sign in /* not a comment */")

    def test_non_object_top_level_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "list.pen"
            path.write_text("[1, 2]", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_pen(path)

class DeepTreeTest(unittest.TestCase):
    def test_walk_is_not_recursive(self):
        leaf = {"type": "frame", "id": "deep", "name": "Deep", "reusable": True}
        node = leaf
        for _ in range(5000):
            node = {"type": "frame", "children": [node]}
        components = inventory({"children": [node]})["components"]
        self.assertEqual(components, [{"id": "deep", "name": "Deep"}])

    def test_walk_keeps_document_order(self):
        doc = {"children": [
            {"id": "a", "reusable": True, "children": [{"id": "a1", "reusable": True}]},
            {"id": "b", "reusable": True},
        ]}
        self.assertEqual([c["id"] for c in inventory(doc)["components"]], ["a", "a1", "b"])


class InventoryTest(unittest.TestCase):
    def test_flat_layout(self):
        inv = inventory(load_pen(FLAT))
        self.assertEqual(
            inv["screens"],
            [
                {"id": "frm-login", "name": "Login", "page": None, "width": 390, "height": 844},
                {"id": "frm-home", "name": "Home", "page": None, "width": 390, "height": 844},
            ],
        )
        self.assertEqual(inv["components"], [{"id": "cmp-button", "name": "Button/Primary"}])
        self.assertEqual(inv["variables"], ["color.primary", "spacing.md"])

    def test_pages_layout(self):
        inv = inventory(load_pen(PAGES))
        self.assertEqual(
            inv["screens"],
            [
                {"id": "frm-signin", "name": "Sign in", "page": "Auth", "width": 1280, "height": 800},
                {"id": "frm-reset", "name": "Reset password", "page": "Auth", "width": 1280, "height": 800},
                {"id": "frm-calendar", "name": "Calendar", "page": "Booking", "width": 1280, "height": 800},
            ],
        )
        self.assertEqual(inv["components"], [{"id": "cmp-input", "name": "Input/Text"}])
        self.assertEqual(inv["variables"], ["color.bg"])

    def test_empty_document(self):
        self.assertEqual(inventory({}), {"screens": [], "components": [], "variables": []})

    def test_variables_as_list(self):
        doc = {"children": [], "variables": [{"name": "a"}, "b", {"value": 1}]}
        self.assertEqual(inventory(doc)["variables"], ["a", "b"])

    def test_reusable_must_be_true(self):
        doc = {"children": [{"type": "frame", "id": "f", "name": "F", "reusable": "yes"}]}
        self.assertEqual(inventory(doc)["components"], [])


class ScanTest(unittest.TestCase):
    def test_walks_dirs_and_skips_git_and_node_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "sub").mkdir()
            (root / ".git").mkdir()
            (root / "node_modules" / "pkg").mkdir(parents=True)
            shutil.copy(FLAT, root / "a.pen")
            shutil.copy(PAGES, root / "sub" / "b.pen")
            shutil.copy(FLAT, root / ".git" / "hidden.pen")
            shutil.copy(FLAT, root / "node_modules" / "pkg" / "dep.pen")
            (root / "notes.txt").write_text("not a pen file", encoding="utf-8")

            results = scan([root])

            self.assertEqual([r["file"] for r in results], [str(root / "a.pen"), str(root / "sub" / "b.pen")])
            self.assertEqual([s["name"] for s in results[0]["screens"]], ["Login", "Home"])
            self.assertEqual([s["page"] for s in results[1]["screens"]], ["Auth", "Auth", "Booking"])
            self.assertNotIn("error", results[0])

    def test_file_path_and_missing_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "nope"
            results = scan([str(FLAT), str(missing)])
            self.assertEqual(results[0]["file"], str(FLAT))
            self.assertEqual(results[0]["components"], [{"id": "cmp-button", "name": "Button/Primary"}])
            self.assertEqual(
                results[1],
                {"file": str(missing), "screens": [], "components": [], "variables": [], "error": "not found"},
            )

    def test_bad_json_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.pen"
            bad.write_text("{ not json", encoding="utf-8")
            results = scan([tmp])
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0]["file"], str(bad))
            self.assertTrue(results[0]["error"].startswith("cannot read: "))
            self.assertEqual(results[0]["screens"], [])

    def test_uppercase_extension_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(FLAT, Path(tmp) / "A.PEN")
            results = scan([tmp])
            self.assertEqual([r["file"] for r in results], [str(Path(tmp) / "A.PEN")])
            self.assertNotIn("error", results[0])


class ToMarkdownTest(unittest.TestCase):
    def test_flat_and_pages(self):
        results = [
            {"file": "app.pen", **inventory(load_pen(FLAT))},
            {"file": "web.pen", **inventory(load_pen(PAGES))},
        ]
        expected = (
            "## app.pen\n"
            "\n"
            "| Screen | Page | Size |\n"
            "|---|---|---|\n"
            "| Login | — | 390x844 |\n"
            "| Home | — | 390x844 |\n"
            "\n"
            "Components: Button/Primary\n"
            "\n"
            "## web.pen\n"
            "\n"
            "| Screen | Page | Size |\n"
            "|---|---|---|\n"
            "| Sign in | Auth | 1280x800 |\n"
            "| Reset password | Auth | 1280x800 |\n"
            "| Calendar | Booking | 1280x800 |\n"
            "\n"
            "Components: Input/Text\n"
        )
        self.assertEqual(to_markdown(results), expected)

    def test_no_screens_missing_size_pipes_and_errors(self):
        results = [
            {"file": "empty.pen", "screens": [], "components": [], "variables": []},
            {
                "file": "odd.pen",
                "screens": [{"id": "f", "name": "A|B", "page": None, "width": None, "height": 10.0}],
                "components": [],
                "variables": [],
            },
            {"file": "bad.pen", "screens": [], "components": [], "variables": [], "error": "not found"},
        ]
        expected = (
            "## empty.pen\n"
            "\n"
            "No screens.\n"
            "\n"
            "Components: none\n"
            "\n"
            "## odd.pen\n"
            "\n"
            "| Screen | Page | Size |\n"
            "|---|---|---|\n"
            "| A\\|B | — | — |\n"
            "\n"
            "Components: none\n"
            "\n"
            "## bad.pen\n"
            "\n"
            "Error: not found\n"
        )
        self.assertEqual(to_markdown(results), expected)

    def test_float_sizes_print_as_integers(self):
        results = [{"file": "f.pen", "screens": [{"id": "s", "name": "S", "page": None, "width": 390.0, "height": 844.5}],
                    "components": [], "variables": []}]
        self.assertIn("| S | — | 390x844.5 |", to_markdown(results))

    def test_no_results(self):
        self.assertEqual(to_markdown([]), "No .pen files found.\n")


class NewBlankPenTest(unittest.TestCase):
    def test_writes_blank_pen_and_creates_parents(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs" / "2026-12-16-1430" / "drafts.pen"
            written = new_blank_pen(path)
            self.assertEqual(written, path)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"version": "2.6", "children": []})
            self.assertEqual(load_pen(path), BLANK_PEN)

    def test_refuses_to_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "drafts.pen"
            path.write_text('{"version": "2.6", "children": [{"type": "frame"}]}', encoding="utf-8")
            with self.assertRaises(FileExistsError):
                new_blank_pen(path)
            self.assertIn('"frame"', path.read_text(encoding="utf-8"))

    def test_refuses_dangling_symlink_without_creating_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "target.pen"
            link = Path(tmp) / "drafts.pen"
            os.symlink(str(target), str(link))
            with self.assertRaises(FileExistsError) as ctx:
                new_blank_pen(link)
            self.assertIn("already exists", str(ctx.exception))
            self.assertFalse(target.exists())

    def test_blank_pen_constant_not_mutated(self):
        with tempfile.TemporaryDirectory() as tmp:
            new_blank_pen(Path(tmp) / "one.pen")
            self.assertEqual(BLANK_PEN, {"version": "2.6", "children": []})


class CliTest(unittest.TestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pen_inventory.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_scan_json_default(self):
        code, out, _ = self.run_main(["scan", str(FLAT), str(PAGES)])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual([d["file"] for d in data], [str(FLAT), str(PAGES)])
        self.assertEqual(data[1]["variables"], ["color.bg"])

    def test_scan_markdown(self):
        code, out, _ = self.run_main(["scan", str(PAGES), "--format", "markdown"])
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(f"## {PAGES}\n"))
        self.assertIn("| Calendar | Booking | 1280x800 |", out)

    def test_new_blank_then_refuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "drafts.pen"
            code, out, _ = self.run_main(["new-blank", str(path)])
            self.assertEqual(code, 0)
            self.assertEqual(out.strip(), str(path))
            self.assertEqual(load_pen(path), BLANK_PEN)
            code, out, err = self.run_main(["new-blank", str(path)])
            self.assertEqual(code, 1)
            self.assertEqual(out, "")
            self.assertIn("already exists", err)


if __name__ == "__main__":
    unittest.main()
