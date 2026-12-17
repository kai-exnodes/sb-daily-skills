from __future__ import annotations

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import json
import tempfile
import unittest

import render_review
from render_review import ACTION_TYPES, build_status_proposals

PRIORITY_MAP = {
    "This Week": {"jira": "Highest", "release": "🔴"},
    "Next Week": {"jira": "High", "release": "🟠"},
    "This Month": {"jira": "Medium", "release": "🟢"},
    "Next Month": {"jira": "Low", "release": "🟢"},
}


def make_config(jira_verified=True):
    lists = {
        "tasks": {"name": "TASKS", "id": "L-tasks"},
        "bugs": {"name": "BUGS AND PRIORITY", "id": "L-bugs"},
        "inProgress": {"name": "JIRA IN PROGRESS", "id": "L-prog"},
        "testing": {"name": "TESTING & COMPLETE", "id": "L-test"},
        "release": {"name": "BUILD RELEASE", "id": "L-rel"},
        "notes": {"name": "NOTES", "id": "L-notes"},
    }
    return {
        "version": 1,
        "workspace": "/tmp/ws",
        "repos": {"mobile": None, "fe": None, "be": None, "pencil": None, "docs": "/tmp/docs"},
        "productOwner": {"name": "Danh", "trelloMemberId": "M-po", "trelloUsername": "danh123"},
        "trello": {
            "boardId": "B1", "boardUrl": "https://trello.com/b/B1",
            "lists": lists,
            "fields": {
                "priority": {"id": "F-prio", "options": {"This Week": "o1", "Next Week": "o2",
                                                          "This Month": "o3", "Next Month": "o4"}},
                "buildVersion": {"id": "F-bv"},
            },
        },
        "jira": {"mcpPrefix": "mcp__claude_ai_Atlassian_MCP__", "cloudId": "C1", "projectKey": "SBV3",
                 "issueTypes": {"bug": "10001", "task": "10002"},
                 "buildVersionField": {"kind": "fixVersions", "id": "fixVersions"}, "labels": ["ds"]},
        "priorityMap": json.loads(json.dumps(PRIORITY_MAP)),
        "pencil": {"designFile": None},
        "verified": {"trello": True, "jira": jira_verified, "pencil": True, "at": "2026-12-16T10:00:00Z"},
    }


def board_card(id_short, list_key, list_name, platform, module, title, priority=None,
               build_version=None, images=None):
    prefix = ""
    if platform and module:
        prefix = f"[{platform} • {module}] "
    elif module:
        prefix = f"[{module}] "
    return {"id": f"C{id_short}", "idShort": id_short, "name": prefix + title,
            "platform": platform, "module": module, "title": title,
            "url": f"https://trello.com/c/x{id_short}", "listKey": list_key, "listName": list_name,
            "desc": "", "dateLastActivity": "2026-12-15T09:00:00Z", "priority": priority,
            "buildVersion": build_version, "comments": [], "attachments": [],
            "images": list(images or [])}


def make_board():
    return {"boardId": "B1", "takenAt": "2026-12-16T14:30:00Z",
            "lists": {"tasks": {"id": "L-tasks", "name": "TASKS"}},
            "cards": [
                board_card(512, "tasks", "TASKS", "Windows POS", "Appointments", "UI Opt"),
                board_card(513, "tasks", "TASKS", "Windows POS", "Appointments", "Done thing"),
                board_card(505, "tasks", "TASKS", None, "Billing", "Refunds"),
                board_card(600, "tasks", "TASKS", None, None, "Loose card"),
                board_card(544, "bugs", "BUGS AND PRIORITY", "iOS", "Checkout", "Crash on pay",
                           priority="Next Week", build_version="1.9.3", images=["assets/544-1.png"]),
                board_card(545, "bugs", "BUGS AND PRIORITY", "iOS", "Checkout", "Odd total",
                           images=["assets/545-1.png"]),
                board_card(531, "testing", "TESTING & COMPLETE", "Windows POS", "Appointments", "Drag fix"),
                board_card(566, "tasks", "TASKS", "Web", "Reports", "Export CSV", priority="This Week",
                           build_version="2.0.0"),
                board_card(567, "tasks", "TASKS", "Web", "Reports", "Filter"),
            ]}


def make_triage_tasks():
    return {"cards": [
        {"cardId": "C512", "idShort": 512, "verdict": "needs_action", "evidence": ["No Jira link", "PO asked"],
         "summary": "Needs layout work.", "affects": ["Appointments calendar"], "recommendedAction": "Draft UI",
         "questions": ["Which breakpoint?"], "comment": "🤖 ds: summary for 512", "uiNeeded": True,
         "designBrief": {"screens": ["Calendar"], "states": ["empty"], "reuse": [], "references": []}},
        {"cardId": "C513", "idShort": 513, "verdict": "done", "evidence": ["SBV3-1 Done"],
         "summary": "Done.", "affects": [], "recommendedAction": "", "questions": [], "comment": None,
         "uiNeeded": False, "designBrief": None},
        {"cardId": "C505", "idShort": 505, "verdict": "needs_action", "evidence": [], "summary": "Refunds.",
         "affects": [], "recommendedAction": "", "questions": [], "comment": "🤖 ds: refunds",
         "uiNeeded": True, "designBrief": {"screens": [], "states": [], "reuse": [], "references": []}},
        {"cardId": "C600", "idShort": 600, "verdict": "unclear", "evidence": [], "summary": "Unclear.",
         "affects": [], "recommendedAction": "", "questions": ["Which report?"], "comment": "🤖 ds: question for 600",
         "uiNeeded": False, "designBrief": None},
    ]}


def make_triage_bugs():
    return {"cards": [
        {"cardId": "C544", "idShort": 544, "summary": "App crashes on pay.", "reproducible": "yes",
         "steps": ["Open cart", "Tap Pay"], "expected": "Payment", "actual": "Crash", "missingInfo": None,
         "comment": "🤖 ds: bug summary 544",
         "jiraDraft": {"summary": "[iOS • Checkout] Crash on pay", "description": "## Summary\n…",
                       "labels": ["checkout"]},
         "beingChecked": "posted"},
        {"cardId": "C545", "idShort": 545, "summary": "Total looks odd.", "reproducible": "cannot_reproduce",
         "steps": [], "expected": "", "actual": "", "missingInfo": "Which store and order number?",
         "comment": "", "jiraDraft": None, "beingChecked": "skipped_recent"},
    ]}


def make_design(frames=True):
    if not frames:
        return {"status": "skipped", "reason": "Pencil not connected", "frames": []}
    return {"status": "done", "reason": None,
            "frames": [{"idShort": 512, "frameId": "fr-512", "png": "ui/512.png"}]}


def make_plan():
    return {
        "priorities": [
            {"cardId": "C544", "idShort": 544, "current": "Next Week", "recommended": "This Week",
             "reason": "Crash in checkout.", "jiraKey": "SBV3-830"},
            {"cardId": "C512", "idShort": 512, "current": "This Month", "recommended": "This Month",
             "reason": "Fine as is.", "jiraKey": None},
        ],
        "release": [
            {"cardId": "C531", "idShort": 531, "buildVersion": "1.9.3", "planCardId": "P1",
             "planCardName": "[V1 • Build Plan] Windows 1.9.3 target", "heading": "Appointments",
             "newHeading": None, "line": "🟢 [#531 Drag fix](https://trello.com/c/x531) · Testing & Complete · "
                                         "no Jira ticket · drag works", "note": "Verified in QA."},
        ],
    }


def make_jira_drafts():
    return {"cards": [
        {"cardId": "C566", "idShort": 566, "poComment": {"text": "OK go ahead", "date": "2026-12-15T10:00:00Z"},
         "poVerdict": "approved",
         "draft": {"summary": "[Web • Reports] Export CSV", "description": "## Requirement\n…",
                   "priority": "Low", "labels": ["ds", "trello-566"]},
         "uiPngs": ["ui/566.png"]},
        {"cardId": "C567", "idShort": 567, "poComment": {"text": "Can we also filter by staff?",
                                                         "date": "2026-12-15T11:00:00Z"},
         "poVerdict": "question", "draft": None, "uiPngs": []},
    ]}


def write(run_dir, name, data):
    (Path(run_dir) / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def make_status_run(tmp, design=True, plan=True, jira_verified=True):
    run_dir = Path(tmp) / "runs" / "2026-12-16-1430"
    run_dir.mkdir(parents=True)
    write(run_dir, "state.json", {"runId": "2026-12-16-1430", "mode": "status", "stage": "planned",
                                  "updatedAt": "2026-12-16T14:40:00Z", "history": []})
    write(run_dir, "board.json", make_board())
    write(run_dir, "triage-tasks.json", make_triage_tasks())
    write(run_dir, "triage-bugs.json", make_triage_bugs())
    if design:
        write(run_dir, "design.json", make_design())
    if plan:
        write(run_dir, "plan.json", make_plan())
    return run_dir, make_config(jira_verified)


def by_id(proposals):
    return {item["id"]: item for item in proposals["items"]}


class StatusProposalsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir, self.cfg = make_status_run(self.tmp.name)
        self.p = build_status_proposals(self.run_dir, self.cfg)
        self.items = by_id(self.p)

    def tearDown(self):
        self.tmp.cleanup()

    def test_envelope(self):
        self.assertEqual(self.p["runId"], "2026-12-16-1430")
        self.assertEqual(self.p["mode"], "status")
        self.assertEqual(self.p["snapshotAt"], "2026-12-16T14:30:00Z")
        self.assertRegex(self.p["generatedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertTrue(self.p["jiraEnabled"])
        self.assertEqual(self.p["notices"], [])

    def test_item_ids(self):
        self.assertEqual(sorted(self.items), sorted([
            "tasks-512-comment", "tasks-512-ui", "tasks-513-info", "tasks-505-comment", "tasks-600-comment",
            "bugs-544-summary", "bugs-544-jira", "bugs-545-ask",
            "priorities-544-priority", "priorities-512-priority", "release-531-release",
        ]))

    def test_every_action_type_known(self):
        for item in self.p["items"]:
            self.assertIn(item["action"]["type"], ACTION_TYPES)
            self.assertEqual(sorted(item), sorted(["id", "tab", "group", "card", "verdict", "summary",
                                                   "details", "action", "editable", "assets", "disabled",
                                                   "disabledReason"]))

    def test_task_comment_item(self):
        item = self.items["tasks-512-comment"]
        self.assertEqual(item["tab"], "tasks")
        self.assertEqual(item["group"], "Windows POS • Appointments")
        self.assertEqual(item["card"], {"id": "C512", "idShort": 512, "title": "UI Opt",
                                        "url": "https://trello.com/c/x512", "list": "TASKS",
                                        "module": "Appointments", "platform": "Windows POS"})
        self.assertEqual(item["verdict"], {"value": "needs_action", "evidence": ["No Jira link", "PO asked"]})
        self.assertEqual(item["summary"], "Needs layout work.")
        self.assertEqual(item["details"]["affects"], ["Appointments calendar"])
        self.assertEqual(item["details"]["questions"], ["Which breakpoint?"])
        self.assertEqual(item["details"]["uiStatus"], "UI drafted")
        self.assertEqual(item["action"], {"type": "trello_comment", "cardId": "C512",
                                          "text": "🤖 ds: summary for 512"})
        self.assertEqual(item["editable"], ["text"])
        self.assertFalse(item["disabled"])
        self.assertIsNone(item["disabledReason"])

    def test_task_ui_item(self):
        item = self.items["tasks-512-ui"]
        self.assertEqual(item["action"], {"type": "trello_attach_ui", "cardId": "C512", "idShort": 512,
                                          "png": "ui/512.png", "frameId": "fr-512"})
        self.assertEqual(item["editable"], [])
        self.assertEqual(item["assets"], ["ui/512.png"])

    def test_done_task_is_info_with_no_action(self):
        self.assertEqual(self.items["tasks-513-info"]["action"], {"type": "none"})
        self.assertEqual(self.items["tasks-513-info"]["editable"], [])
        self.assertIsNone(self.items["tasks-513-info"]["details"]["uiStatus"])

    def test_unclear_task_with_questions_posts_its_comment(self):
        item = self.items["tasks-600-comment"]
        self.assertEqual(item["action"], {"type": "trello_comment", "cardId": "C600",
                                          "text": "🤖 ds: question for 600"})
        self.assertEqual(item["verdict"]["value"], "unclear")
        self.assertEqual(item["details"]["questions"], ["Which report?"])

    def test_ui_needed_without_frame(self):
        self.assertEqual(self.items["tasks-505-comment"]["details"]["uiStatus"], "UI needed, not drafted")
        self.assertNotIn("tasks-505-ui", self.items)

    def test_groups(self):
        self.assertEqual(self.items["tasks-505-comment"]["group"], "Billing")
        self.assertEqual(self.items["tasks-600-comment"]["group"], "Other")

    def test_bug_yes(self):
        summary = self.items["bugs-544-summary"]
        self.assertEqual(summary["action"], {"type": "trello_comment", "cardId": "C544",
                                             "text": "🤖 ds: bug summary 544"})
        self.assertEqual(summary["assets"], ["assets/544-1.png"])
        self.assertEqual(summary["verdict"]["value"], "yes")
        self.assertEqual(summary["details"]["steps"], ["Open cart", "Tap Pay"])
        jira = self.items["bugs-544-jira"]
        self.assertEqual(jira["action"], {
            "type": "jira_create_bug", "cardId": "C544", "idShort": 544,
            "cardUrl": "https://trello.com/c/x544", "summary": "[iOS • Checkout] Crash on pay",
            "description": "## Summary\n…", "priority": "Highest", "labels": ["ds", "trello-544"],
            "images": ["assets/544-1.png"], "buildVersion": "1.9.3"})
        self.assertEqual(jira["editable"], ["summary", "description", "priority", "buildVersion"])
        self.assertFalse(jira["disabled"])

    def test_bug_jira_item_notes_priority_is_independent_of_set_priority(self):
        jira = self.items["bugs-544-jira"]
        self.assertIn("recommended", jira["summary"])
        self.assertIn("rejected", jira["summary"])
        self.assertIn("recommended", jira["details"]["priorityNote"])
        self.assertIn("rejected", jira["details"]["priorityNote"])

    def test_bug_jira_priority_falls_back_to_card_priority(self):
        plan = make_plan()
        plan["priorities"] = []
        write(self.run_dir, "plan.json", plan)
        items = by_id(build_status_proposals(self.run_dir, self.cfg))
        self.assertEqual(items["bugs-544-jira"]["action"]["priority"], "High")

    def test_bug_cannot_reproduce(self):
        item = self.items["bugs-545-ask"]
        self.assertEqual(item["action"], {"type": "ask_more_info", "cardId": "C545",
                                          "text": "Which store and order number?"})
        self.assertEqual(item["editable"], ["text"])
        self.assertEqual(item["details"]["missingInfo"], "Which store and order number?")
        self.assertNotIn("bugs-545-jira", self.items)

    def test_priorities(self):
        change = self.items["priorities-544-priority"]
        self.assertEqual(change["action"], {"type": "set_priority", "cardId": "C544", "value": "This Week",
                                            "jiraKey": "SBV3-830", "jiraPriority": "Highest"})
        self.assertEqual(change["editable"], ["value"])
        self.assertIn("Crash in checkout.", change["summary"])
        same = self.items["priorities-512-priority"]
        self.assertEqual(same["action"], {"type": "none"})
        self.assertEqual(same["editable"], [])

    def test_release(self):
        item = self.items["release-531-release"]
        self.assertEqual(item["action"], {
            "type": "release_append", "cardId": "C531", "planCardId": "P1", "heading": "Appointments",
            "newHeading": None, "line": make_plan()["release"][0]["line"], "buildVersion": "1.9.3"})
        self.assertEqual(item["editable"], ["heading", "newHeading", "line", "buildVersion"])
        self.assertEqual(item["summary"], "Verified in QA.")
        self.assertEqual(item["details"]["planCardName"], "[V1 • Build Plan] Windows 1.9.3 target")
        self.assertEqual(item["card"]["list"], "TESTING & COMPLETE")

    def test_ordering(self):
        ids = [item["id"] for item in self.p["items"]]
        self.assertEqual(ids, [
            "tasks-505-comment",
            "tasks-512-comment", "tasks-512-ui", "tasks-513-info",
            "tasks-600-comment",
            "bugs-544-summary", "bugs-544-jira", "bugs-545-ask",
            "priorities-544-priority", "priorities-512-priority",
            "release-531-release",
        ])

    def test_labels_and_priority_map_come_from_config(self):
        self.cfg["jira"]["labels"] = ["ds", "salon"]
        self.cfg["priorityMap"]["This Week"]["jira"] = "P0"
        items = by_id(build_status_proposals(self.run_dir, self.cfg))
        self.assertEqual(items["bugs-544-jira"]["action"]["labels"], ["ds", "salon", "trello-544"])
        self.assertEqual(items["bugs-544-jira"]["action"]["priority"], "P0")
        self.assertEqual(items["priorities-544-priority"]["action"]["jiraPriority"], "P0")


class StatusJiraDisabledTest(unittest.TestCase):
    def test_jira_items_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp, jira_verified=False)
            p = build_status_proposals(run_dir, cfg)
        items = by_id(p)
        self.assertFalse(p["jiraEnabled"])
        self.assertIn("Jira not connected: Jira actions are disabled on this page.", p["notices"])
        jira = items["bugs-544-jira"]
        self.assertTrue(jira["disabled"])
        self.assertEqual(jira["disabledReason"], "Jira not connected")
        for item_id in ("bugs-544-summary", "bugs-545-ask", "tasks-512-comment", "release-531-release"):
            self.assertFalse(items[item_id]["disabled"], item_id)
        prio = items["priorities-544-priority"]
        self.assertFalse(prio["disabled"])
        self.assertIsNone(prio["action"]["jiraKey"])
        self.assertIn("SBV3-830", prio["details"]["jiraNote"])

    def test_missing_verified_block_means_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp)
            del cfg["verified"]
            p = build_status_proposals(run_dir, cfg)
        self.assertFalse(p["jiraEnabled"])


class StatusOptionalFilesTest(unittest.TestCase):
    def test_missing_design_means_no_frames_and_no_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp, design=False)
            p = build_status_proposals(run_dir, cfg)
        items = by_id(p)
        self.assertNotIn("tasks-512-ui", items)
        self.assertEqual(items["tasks-512-comment"]["details"]["uiStatus"], "UI needed, not drafted")
        self.assertEqual(p["notices"], [])

    def test_skipped_design_adds_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp, design=False)
            write(run_dir, "design.json", make_design(frames=False))
            p = build_status_proposals(run_dir, cfg)
        self.assertIn("UI drafts were skipped: Pencil not connected", p["notices"])
        self.assertNotIn("tasks-512-ui", by_id(p))

    def test_missing_plan_drops_priorities_and_release_with_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp, plan=False)
            p = build_status_proposals(run_dir, cfg)
        tabs = {item["tab"] for item in p["items"]}
        self.assertEqual(tabs, {"tasks", "bugs"})
        self.assertEqual(len(p["notices"]), 1)
        self.assertIn("plan.json", p["notices"][0])
        self.assertEqual(by_id(p)["bugs-544-jira"]["action"]["priority"], "High")

    def test_invalid_triage_json_adds_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp)
            (run_dir / "triage-bugs.json").write_text("{not json", encoding="utf-8")
            p = build_status_proposals(run_dir, cfg)
        self.assertFalse([item for item in p["items"] if item["tab"] == "bugs"])
        self.assertTrue(any("triage-bugs.json" in n for n in p["notices"]))

    def test_unplaced_release_candidates_add_notices(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp)
            plan = make_plan()
            plan["unplaced"] = [{"cardId": "C533", "idShort": 533,
                                 "reason": "No BUILD RELEASE plan card for 1.9.4"}]
            plan["."] = [{"cardId": "C534", "idShort": 534, "reason": "No BUILD RELEASE plan cards"}]
            write(run_dir, "plan.json", plan)
            p = build_status_proposals(run_dir, cfg)
        self.assertEqual(len(p["notices"]), 2)
        self.assertIn("#533", p["notices"][0])
        self.assertIn("No BUILD RELEASE plan card for 1.9.4", p["notices"][0])
        self.assertIn("#534", p["notices"][1])

    def test_load_optional_oserror_becomes_notice(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp)
            real = render_review.read_json

            def flaky(path):
                if Path(path).name == "triage-bugs.json":
                    raise PermissionError(13, "denied")
                return real(path)

            render_review.read_json = flaky
            try:
                p = build_status_proposals(run_dir, cfg)
            finally:
                render_review.read_json = real
        self.assertFalse([item for item in p["items"] if item["tab"] == "bugs"])
        self.assertTrue(any("triage-bugs.json" in n for n in p["notices"]))

    def test_info_items_for_stub_cards_without_id_short_do_not_collide(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp)
            write(run_dir, "triage-tasks.json", {"cards": [
                {"cardId": "CX1", "idShort": None, "verdict": "done", "summary": "a"},
                {"cardId": "CX2", "idShort": None, "verdict": "done", "summary": "b"}]})
            p = build_status_proposals(run_dir, cfg)
        ids = [item["id"] for item in p["items"] if item["tab"] == "tasks"]
        self.assertEqual(sorted(ids), ["tasks-CX1-info", "tasks-CX2-info"])

    def test_missing_board_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp)
            (run_dir / "board.json").unlink()
            with self.assertRaises(FileNotFoundError):
                build_status_proposals(run_dir, cfg)

    def test_run_id_falls_back_to_folder_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_status_run(tmp)
            (run_dir / "state.json").unlink()
            p = build_status_proposals(run_dir, cfg)
        self.assertEqual(p["runId"], "2026-12-16-1430")


class HelpersTest(unittest.TestCase):
    def test_group_of(self):
        self.assertEqual(render_review.group_of({"platform": "V1", "module": "Build Plan"}), "V1 • Build Plan")
        self.assertEqual(render_review.group_of({"platform": None, "module": "Billing"}), "Billing")
        self.assertEqual(render_review.group_of({"platform": None, "module": None}), "Other")

    def test_jira_labels_dedup(self):
        cfg = {"jira": {"labels": ["ds", "trello-7"]}}
        self.assertEqual(render_review.jira_labels(cfg, 7), ["ds", "trello-7"])
        self.assertEqual(render_review.jira_labels({"jira": {}}, 7), ["trello-7"])

    def test_jira_priority(self):
        cfg = {"priorityMap": PRIORITY_MAP}
        self.assertEqual(render_review.jira_priority(cfg, "Next Month"), "Low")
        self.assertIsNone(render_review.jira_priority(cfg, None))
        self.assertIsNone(render_review.jira_priority(cfg, "Someday"))


from render_review import build_take_action_proposals


def make_take_action_run(tmp, jira_verified=True, drafts=True):
    run_dir = Path(tmp) / "runs" / "2026-12-16-1500"
    run_dir.mkdir(parents=True)
    write(run_dir, "state.json", {"runId": "2026-12-16-1500", "mode": "take-action", "stage": "planned",
                                  "updatedAt": "2026-12-16T15:05:00Z", "history": []})
    write(run_dir, "board.json", make_board())
    if drafts:
        write(run_dir, "jira-drafts.json", make_jira_drafts())
    return run_dir, make_config(jira_verified)


class TakeActionProposalsTest(unittest.TestCase):
    def test_approved_card_becomes_jira_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_take_action_run(tmp)
            p = build_take_action_proposals(run_dir, cfg)
        self.assertEqual(p["mode"], "take-action")
        self.assertEqual(p["runId"], "2026-12-16-1500")
        self.assertEqual([item["id"] for item in p["items"]], ["tasks-566-task", "tasks-567-info"])
        item = p["items"][0]
        self.assertEqual(item["tab"], "tasks")
        self.assertEqual(item["group"], "Web • Reports")
        self.assertEqual(item["action"], {
            "type": "jira_create_task", "cardId": "C566", "idShort": 566,
            "cardUrl": "https://trello.com/c/x566", "summary": "[Web • Reports] Export CSV",
            "description": "## Requirement\n…", "priority": "Highest", "labels": ["ds", "trello-566"],
            "images": ["ui/566.png"], "buildVersion": "2.0.0"})
        self.assertEqual(item["editable"], ["summary", "description", "priority", "buildVersion"])
        self.assertEqual(item["assets"], ["ui/566.png"])
        self.assertEqual(item["verdict"], {"value": "approved", "evidence": ["OK go ahead"]})
        self.assertEqual(item["details"]["poComment"]["text"], "OK go ahead")
        self.assertFalse(item["disabled"])

    def test_other_verdicts_are_display_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_take_action_run(tmp)
            p = build_take_action_proposals(run_dir, cfg)
        item = p["items"][1]
        self.assertEqual(item["action"], {"type": "none"})
        self.assertEqual(item["editable"], [])
        self.assertEqual(item["verdict"]["value"], "question")
        self.assertEqual(item["details"]["poComment"]["text"], "Can we also filter by staff?")
        self.assertIn("question", item["summary"])

    def test_draft_priority_used_when_card_has_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_take_action_run(tmp)
            board = make_board()
            for card in board["cards"]:
                if card["idShort"] == 566:
                    card["priority"] = None
            write(run_dir, "board.json", board)
            p = build_take_action_proposals(run_dir, cfg)
        self.assertEqual(p["items"][0]["action"]["priority"], "Low")

    def test_jira_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_take_action_run(tmp, jira_verified=False)
            p = build_take_action_proposals(run_dir, cfg)
        self.assertFalse(p["jiraEnabled"])
        self.assertTrue(p["items"][0]["disabled"])
        self.assertEqual(p["items"][0]["disabledReason"], "Jira not connected")
        self.assertFalse(p["items"][1]["disabled"])

    def test_missing_drafts_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir, cfg = make_take_action_run(tmp, drafts=False)
            p = build_take_action_proposals(run_dir, cfg)
        self.assertEqual(p["items"], [])
        self.assertTrue(any("jira-drafts.json" in n for n in p["notices"]))


import contextlib
import io

import run_state
from render_review import PLACEHOLDER, TEMPLATE_PATH, main, render_html


def embedded_json(html):
    start = html.index("const PROPOSALS = ") + len("const PROPOSALS = ")
    end = html.index(";\n", start)
    return html[start:end]


class RenderHtmlTest(unittest.TestCase):
    def test_template_has_placeholder_and_page_parts(self):
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        self.assertIn("const PROPOSALS = /*__DS_PROPOSALS__*/null;", template)
        for text in ("Tasks", "Bugs", "Priorities", "Release", '"/decisions"', '"ds-review-"',
                     "Copy decisions", "Approve all in this tab", "Submit decisions"):
            self.assertIn(text, template)
        self.assertNotRegex(template, r"<(script|link|img)[^>]+(src|href)=\"https?:")

    def test_replaces_placeholder(self):
        proposals = {"runId": "r1", "mode": "status", "snapshotAt": "t", "generatedAt": "t",
                     "jiraEnabled": True, "notices": [], "items": []}
        html = render_html(proposals, TEMPLATE_PATH)
        self.assertNotIn(PLACEHOLDER, html)
        self.assertEqual(json.loads(embedded_json(html)), proposals)
        self.assertIn("/decisions", html)
        for tab in ("Tasks", "Bugs", "Priorities", "Release"):
            self.assertIn(tab, html)

    def test_script_close_in_text_is_escaped(self):
        template = TEMPLATE_PATH.read_text(encoding="utf-8")
        evil = "</script><script>alert(1)</script><!-- x"
        proposals = {"runId": "r1", "mode": "status", "snapshotAt": "t", "generatedAt": "t",
                     "jiraEnabled": True, "notices": [evil], "items": [{"id": "tasks-1-info", "summary": evil}]}
        html = render_html(proposals, TEMPLATE_PATH)
        self.assertEqual(html.count("</script>"), template.count("</script>"))
        self.assertEqual(html.count("<!--"), template.count("<!--"))
        self.assertIn("<\\/script>", html)
        self.assertEqual(json.loads(embedded_json(html)), proposals)

    def test_non_ascii_kept(self):
        proposals = {"runId": "r1", "items": [{"group": "Windows POS • Appointments", "summary": "🔴 ok"}]}
        html = render_html(proposals, TEMPLATE_PATH)
        self.assertIn("Windows POS • Appointments", html)
        self.assertIn("🔴 ok", html)

    def test_template_without_placeholder_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.html"
            bad.write_text("<html></html>", encoding="utf-8")
            with self.assertRaises(ValueError):
                render_html({"runId": "r1", "items": []}, bad)


class RenderCliTest(unittest.TestCase):
    def make_workspace(self, tmp, cfg):
        workspace = Path(tmp) / "ws"
        (workspace / ".ds").mkdir(parents=True)
        (workspace / ".ds" / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        return workspace

    def test_status_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = self.make_workspace(tmp, make_config())
            run_dir = run_state.new_run(workspace, "status")
            write(run_dir, "board.json", make_board())
            write(run_dir, "triage-tasks.json", make_triage_tasks())
            write(run_dir, "triage-bugs.json", make_triage_bugs())
            write(run_dir, "design.json", make_design())
            write(run_dir, "plan.json", make_plan())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = main(["--run", str(run_dir), "--workspace", str(workspace), "--mode", "status"])
            self.assertEqual(code, 0)
            proposals = json.loads((run_dir / "proposals.json").read_text(encoding="utf-8"))
            self.assertEqual(proposals["runId"], run_dir.name)
            self.assertEqual(len(proposals["items"]), 11)
            html = (run_dir / "review.html").read_text(encoding="utf-8")
            self.assertEqual(json.loads(embedded_json(html)), proposals)
            self.assertEqual(run_state.get_state(run_dir)["stage"], "review")
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["items"], 11)
            self.assertEqual(summary["tabs"], {"tasks": 5, "bugs": 3, "priorities": 2, "release": 1})

    def test_no_jira_flag_disables_jira_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = self.make_workspace(tmp, make_config())
            run_dir = run_state.new_run(workspace, "status")
            write(run_dir, "board.json", make_board())
            write(run_dir, "triage-bugs.json", make_triage_bugs())
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["--run", str(run_dir), "--workspace", str(workspace), "--mode", "status",
                             "--no-jira"])
            self.assertEqual(code, 0)
            proposals = json.loads((run_dir / "proposals.json").read_text(encoding="utf-8"))
            self.assertFalse(proposals["jiraEnabled"])
            self.assertTrue(by_id(proposals)["bugs-544-jira"]["disabled"])
            cfg = json.loads((workspace / ".ds" / "config.json").read_text(encoding="utf-8"))
            self.assertTrue(cfg["verified"]["jira"])

    def test_take_action_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = self.make_workspace(tmp, make_config())
            run_dir = run_state.new_run(workspace, "take-action")
            write(run_dir, "board.json", make_board())
            write(run_dir, "jira-drafts.json", make_jira_drafts())
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["--run", str(run_dir), "--workspace", str(workspace), "--mode", "take-action"])
            self.assertEqual(code, 0)
            proposals = json.loads((run_dir / "proposals.json").read_text(encoding="utf-8"))
            self.assertEqual([item["id"] for item in proposals["items"]], ["tasks-566-task", "tasks-567-info"])
            self.assertTrue((run_dir / "review.html").exists())
            self.assertEqual(run_state.get_state(run_dir)["stage"], "review")

    def test_missing_config_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "ws"
            workspace.mkdir()
            run_dir = run_state.new_run(workspace, "status")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = main(["--run", str(run_dir), "--workspace", str(workspace), "--mode", "status"])
            self.assertEqual(code, 1)
            self.assertIn("config error", err.getvalue())
            self.assertFalse((run_dir / "proposals.json").exists())

    def test_missing_board_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = self.make_workspace(tmp, make_config())
            run_dir = run_state.new_run(workspace, "status")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                code = main(["--run", str(run_dir), "--workspace", str(workspace), "--mode", "status"])
            self.assertEqual(code, 1)
            self.assertIn("board.json", err.getvalue())
            self.assertEqual(run_state.get_state(run_dir)["stage"], "created")
