from __future__ import annotations


import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import check_append
from check_append import DEFAULT_BEFORE_MARKERS, heading_text, insert_lines, is_append_only

RELEASE_PLAN = """# Windows POS 1.9.3 build plan

Target: **Fri 19 Dec** · Owner: Kai · Store rollout after QA sign-off

## What's in 1.9.3

**Appointments**
- 🔴 [#512 UI Opt for booking grid](https://trello.com/c/aB12cD34) · Jira In Progress · SBV3-781 In Progress · grid redraw on resize
- 🟢 [#498 Reschedule by drag](https://trello.com/c/eF56gH78) · Testing & Complete · SBV3-770 Tested · ok on Surface Go

**Checkout**
- 🟠 [#505 Split tip between staff](https://trello.com/c/iJ90kL12) · Testing & Complete · SBV3-775 Tested · needs QA on iPad

**Tickets**
- 🟢 [#520 Ticket printing](https://trello.com/c/mN34oP56) · Testing & Complete · no Jira ticket · verified on Epson TM-m30

## Not in 1.9.3
- [#530 Loyalty points] moved to 1.9.4

## Planning and QA notes
- Regression pass Thursday morning
- Build to stores Friday 18:00
"""

NEW_TICKET_LINE = ("🟢 [#531 Reprint last ticket](https://trello.com/c/qR78sT90) · Testing & Complete"
                   " · SBV3-784 Tested · reprint button on receipt screen")


class HeadingTextTests(unittest.TestCase):
    def test_markdown_headings(self):
        self.assertEqual(heading_text("# Windows POS 1.9.3 build plan"), "Windows POS 1.9.3 build plan")
        self.assertEqual(heading_text("## What's in 1.9.3"), "What's in 1.9.3")
        self.assertEqual(heading_text("### Reports  "), "Reports")

    def test_bold_line_is_heading(self):
        self.assertEqual(heading_text("**Tickets**"), "Tickets")
        self.assertEqual(heading_text("**Tickets:**"), "Tickets")
        self.assertEqual(heading_text("  **Checkout**  "), "Checkout")

    def test_plain_and_bullet_lines_are_not_headings(self):
        self.assertIsNone(heading_text("Regression pass Thursday morning"))
        self.assertIsNone(heading_text("- **Tickets**"))
        self.assertIsNone(heading_text("- 🟢 [#520 Ticket printing](https://trello.com/c/x)"))
        self.assertIsNone(heading_text("Target: **Fri 19 Dec** · Owner: Kai"))
        self.assertIsNone(heading_text("#512 is not a heading"))
        self.assertIsNone(heading_text(""))
        self.assertIsNone(heading_text("***"))


class IsAppendOnlyTests(unittest.TestCase):
    OLD = "Line A\nLine B\nLine C"

    def test_pure_append(self):
        self.assertEqual(is_append_only(self.OLD, self.OLD + "\nLine D"), (True, ""))

    def test_insertion_in_middle(self):
        self.assertEqual(is_append_only(self.OLD, "Line A\nNew 1\nLine B\nNew 2\nLine C"), (True, ""))

    def test_identical(self):
        self.assertEqual(is_append_only(self.OLD, self.OLD), (True, ""))

    def test_dropped_line(self):
        self.assertEqual(is_append_only(self.OLD, "Line A\nLine C"), (False, "missing line: Line B"))

    def test_reordered_lines(self):
        ok, reason = is_append_only(self.OLD, "Line B\nLine A\nLine C")
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("missing line: "))

    def test_edited_line(self):
        self.assertEqual(is_append_only(self.OLD, "Line A\nLine B edited\nLine C"),
                         (False, "missing line: Line B"))

    def test_blank_line_differences_ignored(self):
        self.assertEqual(is_append_only("Line A\n\nLine B\n\n\nLine C\n", "Line A\nLine B\nLine C"), (True, ""))
        self.assertEqual(is_append_only("Line A\nLine B", "\n\nLine A\n\n\nLine B\n\n"), (True, ""))

    def test_trailing_whitespace_ignored(self):
        self.assertEqual(is_append_only("Line A   \nLine B\t", "Line A\nLine B  "), (True, ""))

    def test_leading_whitespace_is_significant(self):
        ok, _ = is_append_only("  - nested", "- nested")
        self.assertFalse(ok)

    def test_empty_old_is_always_append_only(self):
        self.assertEqual(is_append_only("", "anything"), (True, ""))


class InsertLinesTests(unittest.TestCase):
    DESC = "## Alpha\n- a1\n- a2\n\n## Beta\n- b1\n\n## Not in this build\n- x\n"

    def test_insert_into_existing_section_after_last_non_blank_line(self):
        out = insert_lines(self.DESC, ["- a3"], heading="Alpha")
        self.assertEqual(out, "## Alpha\n- a1\n- a2\n- a3\n\n## Beta\n- b1\n\n## Not in this build\n- x\n")

    def test_heading_match_is_case_insensitive(self):
        out = insert_lines(self.DESC, ["- b2"], heading="beta")
        self.assertIn("- b1\n- b2\n\n## Not in this build", out)

    def test_heading_given_with_markdown_prefix(self):
        out = insert_lines(self.DESC, ["- b2"], heading="## Beta")
        self.assertIn("- b1\n- b2\n", out)

    def test_bold_heading_section(self):
        desc = "**Tickets**\n- t1\n**Checkout**\n- c1"
        self.assertEqual(insert_lines(desc, ["- t2"], heading="tickets"), "**Tickets**\n- t1\n- t2\n**Checkout**\n- c1")

    def test_empty_section_inserts_right_after_heading(self):
        desc = "## Alpha\n## Beta\n- b1"
        self.assertEqual(insert_lines(desc, ["- a1"], heading="Alpha"), "## Alpha\n- a1\n## Beta\n- b1")

    def test_last_section_runs_to_end(self):
        desc = "## Alpha\n- a1\n\n"
        self.assertEqual(insert_lines(desc, ["- a2"], heading="Alpha"), "## Alpha\n- a1\n- a2\n\n")

    def test_multiple_lines_keep_order(self):
        out = insert_lines(self.DESC, ["- a3", "- a4"], heading="Alpha")
        self.assertIn("- a2\n- a3\n- a4\n", out)

    def test_new_heading_before_not_in_marker(self):
        out = insert_lines(self.DESC, ["- g1"], heading="Gamma", new_heading="Gamma")
        self.assertEqual(out, "## Alpha\n- a1\n- a2\n\n## Beta\n- b1\n\n### Gamma\n- g1\n\n## Not in this build\n- x\n")

    def test_new_heading_before_planning_marker(self):
        desc = "## Alpha\n- a1\n## Planning and QA notes\n- n1"
        out = insert_lines(desc, ["- g1"], new_heading="Gamma")
        self.assertEqual(out, "## Alpha\n- a1\n\n### Gamma\n- g1\n\n## Planning and QA notes\n- n1")

    def test_new_heading_marker_match_is_case_insensitive(self):
        desc = "## Alpha\n- a1\n## NOT IN 1.9.3\n- x"
        out = insert_lines(desc, ["- g1"], new_heading="Gamma")
        self.assertLess(out.index("### Gamma"), out.index("## NOT IN 1.9.3"))

    def test_new_heading_appended_at_end_without_marker(self):
        desc = "## Alpha\n- a1"
        self.assertEqual(insert_lines(desc, ["- g1"], new_heading="Gamma"), "## Alpha\n- a1\n\n### Gamma\n- g1\n")

    def test_new_heading_into_empty_description(self):
        self.assertEqual(insert_lines("", ["- g1"], new_heading="Gamma"), "### Gamma\n- g1\n")

    def test_new_heading_that_already_exists_reuses_section(self):
        desc = "## Alpha\n- a1\n\n### Gamma\n- g1\n\n## Not in this build\n- x"
        out = insert_lines(desc, ["- g2"], heading="Missing", new_heading="gamma")
        self.assertEqual(out.count("### Gamma"), 1)
        self.assertIn("- g1\n- g2\n", out)

    def test_custom_before_markers(self):
        desc = "## Alpha\n- a1\n## Later\n- l1"
        out = insert_lines(desc, ["- g1"], new_heading="Gamma", before_markers=("Later",))
        self.assertLess(out.index("### Gamma"), out.index("## Later"))

    def test_default_markers(self):
        self.assertEqual(DEFAULT_BEFORE_MARKERS, ("Not in", "Planning and QA notes"))

    def test_value_error_when_heading_missing_and_no_new_heading(self):
        with self.assertRaises(ValueError):
            insert_lines(self.DESC, ["- z"], heading="Nope")
        with self.assertRaises(ValueError):
            insert_lines(self.DESC, ["- z"])

    def test_results_are_append_only(self):
        for kwargs in ({"heading": "Alpha"}, {"heading": "beta"}, {"new_heading": "Gamma"}):
            out = insert_lines(self.DESC, ["- new"], **kwargs)
            self.assertEqual(is_append_only(self.DESC, out), (True, ""), kwargs)

    def test_heading_none_message(self):
        with self.assertRaises(ValueError) as ctx:
            insert_lines("Some text", ["- x"], heading=None)
        self.assertNotIn("None", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            insert_lines("Some text", ["- x"], heading="Missing")
        self.assertEqual(str(ctx.exception), "heading not found: Missing")


class ReleasePlanFixtureTests(unittest.TestCase):
    def test_insert_under_bold_tickets_heading(self):
        new = insert_lines(RELEASE_PLAN, ["- " + NEW_TICKET_LINE], heading="Tickets")
        self.assertEqual(is_append_only(RELEASE_PLAN, new), (True, ""))
        lines = new.split("\n")
        i = lines.index("- " + NEW_TICKET_LINE)
        self.assertTrue(lines[i - 1].startswith("- 🟢 [#520 Ticket printing]"))
        self.assertEqual(lines[i + 1], "")
        self.assertEqual(lines[i + 2], "## Not in 1.9.3")

    def test_insert_under_checkout_case_insensitive(self):
        new = insert_lines(RELEASE_PLAN, ["- 🟢 [#540 Gift card balance](https://trello.com/c/u1) · x"],
                           heading="checkout")
        self.assertEqual(is_append_only(RELEASE_PLAN, new), (True, ""))
        self.assertLess(new.index("#540"), new.index("**Tickets**"))
        self.assertGreater(new.index("#540"), new.index("#505"))

    def test_new_heading_goes_before_not_in_section(self):
        new = insert_lines(RELEASE_PLAN, ["- 🟢 [#541 Daily sales export](https://trello.com/c/v2) · y"],
                           heading="Reports", new_heading="Reports")
        self.assertEqual(is_append_only(RELEASE_PLAN, new), (True, ""))
        self.assertLess(new.index("### Reports"), new.index("## Not in 1.9.3"))
        self.assertGreater(new.index("### Reports"), new.index("#520"))

    def test_editing_an_existing_line_is_rejected(self):
        broken = RELEASE_PLAN.replace("needs QA on iPad", "QA done")
        ok, reason = is_append_only(RELEASE_PLAN, broken)
        self.assertFalse(ok)
        self.assertIn("#505 Split tip between staff", reason)


class MainTests(unittest.TestCase):
    def _run(self, old, new):
        with tempfile.TemporaryDirectory() as tmp:
            old_p = Path(tmp) / "old.md"
            new_p = Path(tmp) / "new.md"
            old_p.write_text(old, encoding="utf-8")
            new_p.write_text(new, encoding="utf-8")
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = check_append.main([str(old_p), str(new_p)])
            return code, buf.getvalue()

    def test_exit_0_when_append_only(self):
        new = insert_lines(RELEASE_PLAN, ["- " + NEW_TICKET_LINE], heading="Tickets")
        code, out = self._run(RELEASE_PLAN, new)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), "OK")

    def test_exit_1_and_reason_when_line_dropped(self):
        code, out = self._run("Line A\nLine B\n", "Line A\n")
        self.assertEqual(code, 1)
        self.assertEqual(out.strip(), "missing line: Line B")

    def test_exit_2_when_file_missing(self):
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(err):
            code = check_append.main([str(Path(tmp) / "nope.md"), str(Path(tmp) / "nope2.md")])
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().startswith("error: "))

    def test_exit_2_when_file_not_utf8(self):
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(err):
            bad = Path(tmp) / "bad.md"
            bad.write_bytes(b"\xff\xfe\x00bad")
            good = Path(tmp) / "good.md"
            good.write_text("ok\n", encoding="utf-8")
            code = check_append.main([str(bad), str(good)])
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().startswith("error: "))

    def test_cli_subprocess(self):
        script = str(Path(__file__).resolve().parents[1] / "scripts" / "check_append.py")
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "old.md"
            new = Path(tmp) / "new.md"
            old.write_text("A\nB\n", encoding="utf-8")
            new.write_text("A\nB\nC\n", encoding="utf-8")
            proc = subprocess.run([sys.executable, script, str(old), str(new)],
                                  capture_output=True, text=True)
            self.assertEqual((proc.returncode, proc.stdout.strip()), (0, "OK"))
            new.write_text("A\n", encoding="utf-8")
            proc = subprocess.run([sys.executable, script, str(old), str(new)],
                                  capture_output=True, text=True)
            self.assertEqual((proc.returncode, proc.stdout.strip()), (1, "missing line: B"))


if __name__ == "__main__":
    unittest.main()
