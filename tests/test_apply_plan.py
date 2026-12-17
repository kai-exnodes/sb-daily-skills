from __future__ import annotations


import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import contextlib
import io
import json
import os
import tempfile
import unittest

import apply_plan
from ds_common import write_json_atomic

RUN_ID = "2026-12-16-1430"
T0 = 1_700_000_000


def make_card(id_short):
    return {"id": "card%d" % id_short, "idShort": id_short, "title": "Card %d" % id_short,
            "url": "https://trello.com/c/abc%d" % id_short, "list": "TASKS",
            "module": "Appointments", "platform": "Windows POS"}


def make_item(item_id, action, editable=(), disabled=False, id_short=512, tab="tasks"):
    return {"id": item_id, "tab": tab, "group": "Windows POS • Appointments",
            "card": make_card(id_short),
            "verdict": {"value": "needs_action", "evidence": ["latest comment"]},
            "summary": "Summary", "details": {"affects": [], "questions": [], "uiStatus": None},
            "action": action, "editable": list(editable), "assets": [],
            "disabled": disabled, "disabledReason": "Jira not connected" if disabled else None}


def comment_item(id_short=512, text="Please confirm the flow."):
    return make_item("tasks-%d-comment" % id_short,
                     {"type": "trello_comment", "cardId": "card%d" % id_short, "text": text},
                     editable=("text",), id_short=id_short)


def ask_item(id_short=544):
    return make_item("bugs-%d-ask" % id_short,
                     {"type": "ask_more_info", "cardId": "card%d" % id_short,
                      "text": "Which device and build?"},
                     editable=("text",), id_short=id_short, tab="bugs")


def ui_item(id_short=512):
    return make_item("tasks-%d-ui" % id_short,
                     {"type": "trello_attach_ui", "cardId": "card%d" % id_short, "idShort": id_short,
                      "png": "ui/%d.png" % id_short, "frameId": "frame%d" % id_short},
                     id_short=id_short)


def jira_item(kind="jira_create_bug", id_short=545, disabled=False):
    tab = "bugs" if kind == "jira_create_bug" else "tasks"
    suffix = "jira" if kind == "jira_create_bug" else "task"
    return make_item("%s-%d-%s" % (tab, id_short, suffix),
                     {"type": kind, "cardId": "card%d" % id_short, "idShort": id_short,
                      "cardUrl": "https://trello.com/c/abc%d" % id_short,
                      "summary": "[Windows POS • Appointments] Crash on save",
                      "description": "## Summary\nCrash.", "priority": "Highest",
                      "labels": ["ds", "trello-%d" % id_short],
                      "images": ["assets/%d-1.png" % id_short], "buildVersion": None},
                     editable=("summary", "description", "priority", "buildVersion"),
                     disabled=disabled, id_short=id_short, tab=tab)


def priority_item(id_short=546, jira_key="SBV3-830"):
    return make_item("priorities-%d-priority" % id_short,
                     {"type": "set_priority", "cardId": "card%d" % id_short, "value": "This Week",
                      "jiraKey": jira_key, "jiraPriority": "Highest"},
                     editable=("value",), id_short=id_short, tab="priorities")


def release_item(id_short=531):
    return make_item("release-%d-release" % id_short,
                     {"type": "release_append", "cardId": "card%d" % id_short, "planCardId": "plan193",
                      "heading": "Tickets", "newHeading": None,
                      "line": "🟢 [#%d Card](https://trello.com/c/abc%d) · Testing & Complete"
                              " · no Jira ticket · ready" % (id_short, id_short),
                      "buildVersion": "1.9.3"},
                     editable=("heading", "newHeading", "line", "buildVersion"),
                     id_short=id_short, tab="release")


def none_item(id_short=600):
    return make_item("tasks-%d-info" % id_short, {"type": "none"}, id_short=id_short)


def approved():
    return {"status": "approved", "edits": {}, "note": ""}


class TempRunMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self._tmp.name) / "runs" / RUN_ID
        self.run_dir.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write_run(self, items, decisions, decisions_run_id=RUN_ID, decisions_age=60):
        proposals_path = self.run_dir / "proposals.json"
        decisions_path = self.run_dir / "decisions.json"
        write_json_atomic(proposals_path, {
            "runId": RUN_ID, "mode": "status", "snapshotAt": "2026-12-16T14:00:00Z",
            "generatedAt": "2026-12-16T14:05:00Z", "jiraEnabled": True, "items": items})
        write_json_atomic(decisions_path, {
            "runId": decisions_run_id, "submittedAt": "2026-12-16T14:30:00Z",
            "decisions": decisions})
        os.utime(proposals_path, (T0, T0))
        os.utime(decisions_path, (T0 + decisions_age, T0 + decisions_age))

    def pairs(self):
        return [(s["itemId"], s["step"]) for s in apply_plan.pending_steps(self.run_dir)]


class EffectiveActionTest(unittest.TestCase):
    def test_no_decision_returns_none(self):
        self.assertIsNone(apply_plan.effective_action(comment_item(), None))

    def test_rejected_returns_none(self):
        decision = {"status": "rejected", "edits": {}, "note": "not now"}
        self.assertIsNone(apply_plan.effective_action(comment_item(), decision))

    def test_approved_returns_a_copy_of_the_action(self):
        item = comment_item()
        action = apply_plan.effective_action(item, approved())
        self.assertEqual(action, item["action"])
        action["text"] = "changed"
        self.assertEqual(item["action"]["text"], "Please confirm the flow.")

    def test_edited_applies_only_editable_keys(self):
        item = jira_item()
        decision = {"status": "edited", "note": "",
                    "edits": {"summary": "[Windows POS • Appointments] Better title",
                              "buildVersion": "1.9.3",
                              "cardId": "someone-else", "labels": ["hacked"]}}
        action = apply_plan.effective_action(item, decision)
        self.assertEqual(action["summary"], "[Windows POS • Appointments] Better title")
        self.assertEqual(action["buildVersion"], "1.9.3")
        self.assertEqual(action["cardId"], "card545")
        self.assertEqual(action["labels"], ["ds", "trello-545"])
        self.assertEqual(item["action"]["summary"], "[Windows POS • Appointments] Crash on save")

    def test_edited_without_edits_keeps_the_action(self):
        item = comment_item()
        action = apply_plan.effective_action(item, {"status": "edited", "note": ""})
        self.assertEqual(action, item["action"])

    def test_disabled_item_returns_none_even_when_approved(self):
        self.assertIsNone(apply_plan.effective_action(jira_item(disabled=True), approved()))

    def test_none_action_returns_none(self):
        self.assertIsNone(apply_plan.effective_action(none_item(), approved()))
class AppliedLogTest(TempRunMixin, unittest.TestCase):
    def test_load_log_without_file_is_empty(self):
        self.assertEqual(apply_plan.load_log(self.run_dir), [])

    def test_record_appends_one_json_line_per_call(self):
        first = apply_plan.record(self.run_dir, "bugs-545-jira", "jira_create", "ok", ref="SBV3-901")
        apply_plan.record(self.run_dir, "bugs-545-jira", "jira_attach_images", "failed", note="upload 500")
        lines = (self.run_dir / "applied.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0]), first)
        self.assertEqual(set(first), {"itemId", "step", "result", "ref", "note", "at"})
        self.assertEqual(first["itemId"], "bugs-545-jira")
        self.assertEqual(first["ref"], "SBV3-901")
        self.assertIsNone(first["note"])
        self.assertRegex(first["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        log = apply_plan.load_log(self.run_dir)
        self.assertEqual([r["step"] for r in log], ["jira_create", "jira_attach_images"])
        self.assertEqual(log[1]["note"], "upload 500")

    def test_record_rejects_unknown_result_and_step(self):
        with self.assertRaises(ValueError):
            apply_plan.record(self.run_dir, "tasks-512-comment", "trello_comment", "done")
        with self.assertRaises(ValueError):
            apply_plan.record(self.run_dir, "tasks-512-comment", "post_comment", "ok")
        self.assertFalse((self.run_dir / "applied.log").exists())

    def test_record_checks_step_against_the_items_own_action_type(self):
        item = comment_item()
        self.write_run([item], {item["id"]: approved()})
        with self.assertRaises(ValueError) as ctx:
            apply_plan.record(self.run_dir, item["id"], "jira_create", "ok")
        self.assertIn("does not belong", str(ctx.exception))
        self.assertFalse((self.run_dir / "applied.log").exists())
        apply_plan.record(self.run_dir, item["id"], "trello_comment", "ok")
        # An item that proposals.json does not list still accepts any known step.
        apply_plan.record(self.run_dir, "other-item", "jira_create", "ok")

    def test_partial_last_line_is_ignored_and_not_merged(self):
        (self.run_dir / "applied.log").write_text('{"itemId": "tasks-512-comment", "st', encoding="utf-8")
        self.assertEqual(apply_plan.load_log(self.run_dir), [])
        apply_plan.record(self.run_dir, "tasks-512-comment", "trello_comment", "ok", ref="c1")
        log = apply_plan.load_log(self.run_dir)
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["ref"], "c1")

    def test_is_done_for_each_result(self):
        apply_plan.record(self.run_dir, "a", "trello_comment", "ok")
        apply_plan.record(self.run_dir, "b", "trello_comment", "skipped")
        apply_plan.record(self.run_dir, "c", "trello_comment", "skipped_stale")
        apply_plan.record(self.run_dir, "d", "trello_comment", "failed")
        log = apply_plan.load_log(self.run_dir)
        self.assertTrue(apply_plan.is_done(log, "a", "trello_comment"))
        self.assertTrue(apply_plan.is_done(log, "b", "trello_comment"))
        self.assertTrue(apply_plan.is_done(log, "c", "trello_comment"))
        self.assertFalse(apply_plan.is_done(log, "d", "trello_comment"))
        self.assertFalse(apply_plan.is_done(log, "e", "trello_comment"))
        self.assertFalse(apply_plan.is_done(log, "a", "pen_copy"))

    def test_latest_record_wins(self):
        apply_plan.record(self.run_dir, "a", "jira_create", "failed", note="timeout")
        apply_plan.record(self.run_dir, "a", "jira_create", "ok", ref="SBV3-901")
        apply_plan.record(self.run_dir, "b", "plan_append", "ok")
        apply_plan.record(self.run_dir, "b", "plan_append", "failed")
        log = apply_plan.load_log(self.run_dir)
        self.assertTrue(apply_plan.is_done(log, "a", "jira_create"))
        self.assertFalse(apply_plan.is_done(log, "b", "plan_append"))

    def test_ref_of_returns_latest_ok_ref(self):
        apply_plan.record(self.run_dir, "a", "jira_create", "ok", ref="SBV3-900")
        apply_plan.record(self.run_dir, "a", "jira_create", "failed")
        apply_plan.record(self.run_dir, "b", "jira_create", "ok", ref="SBV3-901")
        apply_plan.record(self.run_dir, "b", "jira_create", "ok", ref="SBV3-902")
        apply_plan.record(self.run_dir, "c", "jira_create", "failed", ref="SBV3-903")
        log = apply_plan.load_log(self.run_dir)
        self.assertEqual(apply_plan.ref_of(log, "a", "jira_create"), "SBV3-900")
        self.assertEqual(apply_plan.ref_of(log, "b", "jira_create"), "SBV3-902")
        self.assertIsNone(apply_plan.ref_of(log, "c", "jira_create"))
        self.assertIsNone(apply_plan.ref_of(log, "z", "jira_create"))
class PendingStepsTest(TempRunMixin, unittest.TestCase):
    def test_missing_decisions_raises(self):
        write_json_atomic(self.run_dir / "proposals.json", {"runId": RUN_ID, "items": []})
        with self.assertRaises(apply_plan.FreshnessError):
            apply_plan.pending_steps(self.run_dir)

    def test_missing_proposals_raises(self):
        write_json_atomic(self.run_dir / "decisions.json", {"runId": RUN_ID, "decisions": {}})
        with self.assertRaises(apply_plan.FreshnessError):
            apply_plan.pending_steps(self.run_dir)

    def test_decisions_older_than_proposals_raises(self):
        self.write_run([comment_item()], {"tasks-512-comment": approved()}, decisions_age=-60)
        with self.assertRaises(apply_plan.FreshnessError):
            apply_plan.pending_steps(self.run_dir)

    def test_same_mtime_is_accepted(self):
        self.write_run([comment_item()], {"tasks-512-comment": approved()}, decisions_age=0)
        self.assertEqual(self.pairs(), [("tasks-512-comment", "trello_comment")])

    def test_run_id_mismatch_raises(self):
        self.write_run([comment_item()], {"tasks-512-comment": approved()},
                       decisions_run_id="2026-12-15-0900")
        with self.assertRaises(apply_plan.FreshnessError):
            apply_plan.pending_steps(self.run_dir)

    def test_items_follow_order_and_steps_expand(self):
        items = [release_item(), priority_item(), jira_item("jira_create_task", 566),
                 jira_item("jira_create_bug", 545), ui_item(), ask_item(), comment_item()]
        self.write_run(items, {item["id"]: approved() for item in items})
        self.assertEqual(self.pairs(), [
            ("tasks-512-comment", "trello_comment"),
            ("bugs-544-ask", "trello_comment"),
            ("tasks-512-ui", "trello_attach_png"),
            ("tasks-512-ui", "pen_copy"),
            ("bugs-545-jira", "jira_create"),
            ("bugs-545-jira", "jira_attach_images"),
            ("bugs-545-jira", "jira_remote_link"),
            ("bugs-545-jira", "trello_attach_jira_url"),
            ("bugs-545-jira", "trello_move_in_progress"),
            ("tasks-566-task", "jira_create"),
            ("tasks-566-task", "jira_attach_images"),
            ("tasks-566-task", "jira_remote_link"),
            ("tasks-566-task", "trello_attach_jira_url"),
            ("tasks-566-task", "trello_move_in_progress"),
            ("priorities-546-priority", "trello_priority"),
            ("priorities-546-priority", "jira_priority"),
            ("release-531-release", "plan_append"),
            ("release-531-release", "trello_build_version"),
        ])

    def test_order_is_stable_within_a_type(self):
        items = [comment_item(520), comment_item(510), comment_item(530)]
        self.write_run(items, {item["id"]: approved() for item in items})
        self.assertEqual([p[0] for p in self.pairs()],
                         ["tasks-520-comment", "tasks-510-comment", "tasks-530-comment"])

    def test_rejected_undecided_disabled_and_none_items_are_left_out(self):
        items = [comment_item(512), comment_item(513), comment_item(514),
                 jira_item(disabled=True), none_item()]
        decisions = {"tasks-512-comment": approved(),
                     "tasks-513-comment": {"status": "rejected", "edits": {}, "note": ""},
                     "bugs-545-jira": approved(),
                     "tasks-600-info": approved()}
        self.write_run(items, decisions)
        self.assertEqual(self.pairs(), [("tasks-512-comment", "trello_comment")])

    def test_jira_priority_skipped_when_jira_key_is_null(self):
        items = [priority_item(546, jira_key=None), priority_item(547, jira_key="SBV3-831")]
        self.write_run(items, {item["id"]: approved() for item in items})
        self.assertEqual(self.pairs(), [
            ("priorities-546-priority", "trello_priority"),
            ("priorities-547-priority", "trello_priority"),
            ("priorities-547-priority", "jira_priority"),
        ])

    def test_edited_values_reach_the_step_action(self):
        item = comment_item()
        decision = {"status": "edited", "note": "",
                    "edits": {"text": "🤖 ds: edited text", "cardId": "other"}}
        self.write_run([item], {item["id"]: decision})
        steps = apply_plan.pending_steps(self.run_dir)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0]["action"]["text"], "🤖 ds: edited text")
        self.assertEqual(steps[0]["action"]["cardId"], "card512")

    def test_entry_shape(self):
        item = ui_item()
        self.write_run([item], {item["id"]: approved()})
        first = apply_plan.pending_steps(self.run_dir)[0]
        self.assertEqual(set(first), {"itemId", "step", "action", "card", "needs"})
        self.assertEqual(first["action"], item["action"])
        self.assertEqual(first["card"], item["card"])
        self.assertEqual(first["needs"], {"jiraKey": None})

    def test_done_steps_are_skipped_on_resume(self):
        items = [comment_item(), ui_item()]
        self.write_run(items, {item["id"]: approved() for item in items})
        apply_plan.record(self.run_dir, "tasks-512-comment", "trello_comment", "ok", ref="cmt1")
        apply_plan.record(self.run_dir, "tasks-512-ui", "trello_attach_png", "skipped_stale",
                          note="card moved")
        apply_plan.record(self.run_dir, "tasks-512-ui", "pen_copy", "failed", note="disk full")
        self.assertEqual(self.pairs(), [("tasks-512-ui", "pen_copy")])
        apply_plan.record(self.run_dir, "tasks-512-ui", "pen_copy", "ok")
        self.assertEqual(self.pairs(), [])

    def test_needs_jira_key_comes_from_recorded_jira_create(self):
        item = jira_item("jira_create_bug", 545)
        self.write_run([item], {item["id"]: approved()})
        before = apply_plan.pending_steps(self.run_dir)
        self.assertEqual(before[0]["needs"], {"jiraKey": None})
        apply_plan.record(self.run_dir, "bugs-545-jira", "jira_create", "ok", ref="SBV3-901")
        after = apply_plan.pending_steps(self.run_dir)
        self.assertEqual([s["step"] for s in after], [
            "jira_attach_images", "jira_remote_link", "trello_attach_jira_url",
            "trello_move_in_progress"])
        for step in after:
            self.assertEqual(step["needs"], {"jiraKey": "SBV3-901"})

    def test_unknown_action_type_raises_value_error(self):
        item = make_item("tasks-512-move", {"type": "move_card", "cardId": "card512"})
        self.write_run([item], {item["id"]: approved()})
        with self.assertRaises(ValueError):
            apply_plan.pending_steps(self.run_dir)
    def test_malformed_decisions_raise_value_error(self):
        item = comment_item()
        self.write_run([item], {item["id"]: "approved"})
        with self.assertRaises(ValueError) as ctx:
            apply_plan.pending_steps(self.run_dir)
        self.assertIn("malformed", str(ctx.exception))

    def test_malformed_proposals_raise_value_error(self):
        self.write_run(["not an item"], {})
        with self.assertRaises(ValueError):
            apply_plan.pending_steps(self.run_dir)

    def test_non_object_decisions_file_raises_value_error(self):
        self.write_run([comment_item()], {})
        write_json_atomic(self.run_dir / "decisions.json", ["x"])
        os.utime(self.run_dir / "decisions.json", (T0 + 60, T0 + 60))
        with self.assertRaises(ValueError):
            apply_plan.pending_steps(self.run_dir)


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = apply_plan.main(argv)
    return code, out.getvalue(), err.getvalue()


class CliTest(TempRunMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        items = [comment_item(), jira_item("jira_create_bug", 545)]
        self.write_run(items, {item["id"]: approved() for item in items})

    def test_next_prints_pending_steps_as_json(self):
        code, out, _ = run_main(["next", "--run", str(self.run_dir)])
        self.assertEqual(code, 0)
        steps = json.loads(out)
        self.assertEqual(len(steps), 6)
        self.assertEqual(steps[0]["itemId"], "tasks-512-comment")
        self.assertEqual(steps[1]["step"], "jira_create")

    def test_next_limit(self):
        code, out, _ = run_main(["next", "--run", str(self.run_dir), "--limit", "2"])
        self.assertEqual(code, 0)
        self.assertEqual([s["step"] for s in json.loads(out)], ["trello_comment", "jira_create"])

    def test_next_reports_freshness_error_with_exit_2(self):
        os.utime(self.run_dir / "decisions.json", (T0 - 60, T0 - 60))
        code, out, err = run_main(["next", "--run", str(self.run_dir)])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("FRESHNESS:", err)

    def test_record_then_next(self):
        code, out, _ = run_main(["record", "--run", str(self.run_dir), "bugs-545-jira",
                                 "jira_create", "ok", "--ref", "SBV3-901", "--note", "created"])
        self.assertEqual(code, 0)
        rec = json.loads(out)
        self.assertEqual((rec["itemId"], rec["step"], rec["result"], rec["ref"], rec["note"]),
                         ("bugs-545-jira", "jira_create", "ok", "SBV3-901", "created"))
        code, out, _ = run_main(["next", "--run", str(self.run_dir)])
        steps = json.loads(out)
        self.assertNotIn(("bugs-545-jira", "jira_create"), [(s["itemId"], s["step"]) for s in steps])
        self.assertEqual(steps[1]["needs"]["jiraKey"], "SBV3-901")

    def test_record_rejects_bad_result(self):
        with self.assertRaises(SystemExit):
            run_main(["record", "--run", str(self.run_dir), "tasks-512-comment",
                      "trello_comment", "done"])

    def test_record_rejects_bad_step_with_exit_1(self):
        code, _, err = run_main(["record", "--run", str(self.run_dir), "tasks-512-comment",
                                 "post_comment", "ok"])
        self.assertEqual(code, 1)
        self.assertIn("unknown step", err)

    def test_next_malformed_input_exits_1_cleanly(self):
        item = comment_item()
        self.write_run([item], {item["id"]: "approved"})
        code, out, err = run_main(["next", "--run", str(self.run_dir)])
        self.assertEqual((code, out), (1, ""))
        self.assertIn("malformed", err)
        self.assertNotIn("Traceback", err)

    def test_record_step_of_another_action_type_exits_1(self):
        code, _, err = run_main(["record", "--run", str(self.run_dir), "tasks-512-comment",
                                 "jira_create", "ok"])
        self.assertEqual(code, 1)
        self.assertIn("does not belong", err)

    def test_summary_counts_latest_result_per_step(self):
        run_main(["record", "--run", str(self.run_dir), "bugs-545-jira", "jira_create", "failed"])
        run_main(["record", "--run", str(self.run_dir), "bugs-545-jira", "jira_create", "ok",
                  "--ref", "SBV3-901"])
        run_main(["record", "--run", str(self.run_dir), "tasks-512-comment", "trello_comment",
                  "skipped_stale", "--note", "card archived"])
        run_main(["record", "--run", str(self.run_dir), "bugs-545-jira", "jira_attach_images",
                  "failed", "--note", "upload 500"])
        code, out, _ = run_main(["summary", "--run", str(self.run_dir)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out),
                         {"ok": 1, "skipped": 0, "skipped_stale": 1, "failed": 1})

    def test_summary_without_log_is_all_zero(self):
        code, out, _ = run_main(["summary", "--run", str(self.run_dir)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"ok": 0, "skipped": 0, "skipped_stale": 0, "failed": 0})
