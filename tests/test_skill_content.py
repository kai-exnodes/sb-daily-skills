from __future__ import annotations

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import json
import unittest

from ds_common import LIST_KEYS, PRIORITY_VALUES, REPO_KEYS, validate_config

ROOT = Path(__file__).resolve().parents[1]


def read(rel_path):
    """Text of a repo file, path relative to the repo root. FileNotFoundError when missing."""
    return (ROOT / rel_path).read_text(encoding="utf-8")


def frontmatter_value(text, key):
    """Value of a `key: value` line in the frontmatter block, or None."""
    if not text.startswith("---\n"):
        return None
    head = text.split("---", 2)[1]
    for line in head.splitlines():
        name, sep, value = line.partition(":")
        if sep and name.strip() == key:
            return value.strip()
    return None


class TestInitSkill(unittest.TestCase):
    """skills/init/SKILL.md — /ds:init (spec §5)."""

    PATH = "skills/init/SKILL.md"

    def setUp(self):
        self.text = read(self.PATH)

    def test_frontmatter(self):
        self.assertEqual(frontmatter_value(self.text, "name"), "init")
        self.assertEqual(frontmatter_value(self.text, "disable-model-invocation"), "true")
        self.assertTrue(frontmatter_value(self.text, "description"))

    def test_script_invocations(self):
        for needle in (
            'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ds_common.py" is-plugin-repo',
            'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trello_rest.py" board-info --board',
            'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ds_common.py" validate --workspace',
            'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/knowledge_sources.py" record --workspace',
            'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pen_inventory.py" scan',
            "from knowledge_sources import git_head",
            "write_json_atomic",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_nine_questions_in_order(self):
        positions = [self.text.index("### Q%d." % n) for n in range(1, 10)]
        self.assertEqual(positions, sorted(positions))

    def test_location_check_comes_first(self):
        self.assertLess(self.text.index("is-plugin-repo"), self.text.index("### Q1."))

    def test_existing_config_menu(self):
        for needle in ("Update some fields", "Rebuild knowledge only", "Cancel"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_trello_mapping_and_fields(self):
        for needle in ("guess", "Priority", "Build Version", "This Week", "Next Month", "members"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_jira_checks_are_reads_only(self):
        for needle in (
            "mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources",
            "mcp__claude_ai_Atlassian_MCP__executeRead",
            "listJiraProjectIssueTypesMetadata",
            "getJiraIssueTypeMetaWithFields",
            "allowedValues",
            "fixVersions",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)
        for forbidden in ("createJiraIssue", "editJiraIssue", "executeWrite", "executeDestructive",
                          "transitionJiraIssue"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, self.text)

    def test_pencil_check_and_auto_config_notice(self):
        for needle in ("mcp__pencil__get_app_state", "~/.claude.json", "~/.claude/settings.json"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_unverified_connections_dont_block(self):
        for needle in ("verified.", "https://trello.com/power-ups/admin",
                       "claude.ai/customize/connectors", "TRELLO_API_KEY", "TRELLO_TOKEN"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_starts_knowledge_agent_in_build_mode(self):
        for needle in ('subagent_type: "ds:knowledge-agent"', "## Context", "- Plugin root:",
                       "- Run folder: none", "- Mode: build", "- Connections: trello="):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_never_sets_active_board(self):
        self.assertIn("Never call the Trello MCP tools `set_active_board` or `set_active_workspace`", self.text)


class TestKnowledgeAgent(unittest.TestCase):
    """agents/knowledge-agent.md — build/refresh knowledge (spec §5.6, §6.1)."""

    PATH = "agents/knowledge-agent.md"

    def setUp(self):
        self.text = read(self.PATH)

    def test_name(self):
        self.assertEqual(frontmatter_value(self.text, "name"), "knowledge-agent")

    def test_script_invocations(self):
        for needle in (
            'pen_inventory.py" scan',
            "--format markdown",
            'knowledge_sources.py" changes --workspace',
            'knowledge_sources.py" record --workspace',
            "from knowledge_sources import record_sources",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_never_relies_on_plugin_root_variable(self):
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", self.text)
        self.assertIn('python3 "<Plugin root>/scripts/', self.text)

    def test_both_modes(self):
        for needle in ("## Build mode", "## Refresh mode", "build | refresh"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_output_files(self):
        for needle in ("knowledge/INDEX.md", "knowledge/screens.md", "knowledge/modules/<module-slug>.md",
                       "knowledge/modules/<module-slug>/index.md"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_module_template_sections_in_order(self):
        start = self.text.index("### Module file template")
        sections = ("## Purpose", "## Platforms", "## Screens", "## Business rules", "## Data & APIs",
                    "## Repos & paths", "## Related Trello cards", "## Open questions")
        positions = [self.text.index(s, start) for s in sections]
        self.assertEqual(positions, sorted(positions))

    def test_notes_cards_sources(self):
        for needle in ("board.json", "mcp__plugin_ds_trello__get_cards_by_list_id", "mcp__plugin_ds_trello__get_card"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_preserves_user_content(self):
        self.assertIn("Never delete user-written content", self.text)
        self.assertIn("never change, move or delete it", self.text)


class TestConfigExample(unittest.TestCase):
    """templates/config.example.json — example .ds/config.json (spec §4)."""

    PATH = "templates/config.example.json"

    def setUp(self):
        self.text = read(self.PATH)
        self.cfg = json.loads(self.text)

    def test_passes_validate_config(self):
        self.assertEqual(validate_config(self.cfg), [])

    def test_has_every_key(self):
        self.assertEqual(set(self.cfg["repos"]), set(REPO_KEYS))
        self.assertEqual(set(self.cfg["trello"]["lists"]), set(LIST_KEYS))
        self.assertEqual(set(self.cfg["trello"]["fields"]["priority"]["options"]), set(PRIORITY_VALUES))
        self.assertEqual(set(self.cfg["priorityMap"]), set(PRIORITY_VALUES))
        for key in ("mcpPrefix", "cloudId", "projectKey", "issueTypes", "buildVersionField", "labels"):
            with self.subTest(key=key):
                self.assertIn(key, self.cfg["jira"])
        self.assertIn("designFile", self.cfg["pencil"])
        self.assertEqual(set(self.cfg["verified"]), {"trello", "jira", "pencil", "at"})

    def test_ids_are_obviously_fake(self):
        trello = self.cfg["trello"]
        ids = [trello["boardId"], trello["fields"]["priority"]["id"], trello["fields"]["buildVersion"]["id"],
               self.cfg["productOwner"]["trelloMemberId"]]
        ids += [v["id"] for v in trello["lists"].values()]
        ids += list(trello["fields"]["priority"]["options"].values())
        for value in ids:
            with self.subTest(value=value):
                self.assertTrue(value.startswith("000000"), value)
        self.assertEqual(self.cfg["jira"]["cloudId"], "00000000-0000-0000-0000-000000000000")
        self.assertIn("example", self.cfg["workspace"])

    def test_holds_no_secrets(self):
        self.assertNotIn("TRELLO_API_KEY", self.text)
        self.assertNotIn("token", self.text.lower())


class TestTaskTriageAgent(unittest.TestCase):
    """agents/task-triage-agent.md — TASKS triage (spec §6.3)."""

    PATH = "agents/task-triage-agent.md"

    def setUp(self):
        self.text = read(self.PATH)

    def test_name(self):
        self.assertEqual(frontmatter_value(self.text, "name"), "task-triage-agent")

    def test_inputs_and_output(self):
        for needle in ("triage-tasks.json", "board.json", "knowledge/INDEX.md", "knowledge/screens.md",
                       "- Mode: triage"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_never_refetches_the_board(self):
        self.assertIn("Never list or re-fetch the board", self.text)

    def test_verdict_rules(self):
        for needle in ("needs_action", "unclear", "`Done`", "`Tested`", "`Ready for Production`",
                       r"[A-Z][A-Z0-9]+-\d+", "mcp__claude_ai_Atlassian_MCP__getJiraIssue",
                       "mcp__claude_ai_Atlassian_MCP__searchJiraIssuesUsingJql", "jira=ok", "trello-<idShort>"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_evidence_strongest_first(self):
        jira = self.text.index("**Linked Jira status**")
        comments = self.text.index("**Latest comments**")
        checklists = self.text.index("**Description checklists")
        self.assertLess(jira, comments)
        self.assertLess(comments, checklists)

    def test_design_brief_rules(self):
        for needle in ("uiNeeded", "designBrief", "ds-ui-", "description unchanged", "screens.md",
                       '"references"'):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_comment_style(self):
        for needle in ("🤖 ds:", "**Summary:**", "**Affects:**", "**Questions:**"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_ignores_ds_markers_as_evidence(self):
        self.assertIn("`🔍 Being checked` or `🤖 ds:`", self.text)

    def test_writes_validated_output(self):
        for needle in ("write_json_atomic", ".triage-tasks.draft.json"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_never_relies_on_plugin_root_variable(self):
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", self.text)

    def test_holds_no_write_tools(self):
        tools = frontmatter_value(self.text, "tools")
        for tool in ("add_comment", "createJiraIssue", "editJiraIssue", "executeWrite"):
            with self.subTest(tool=tool):
                self.assertNotIn(tool, tools)


class TestBugTriageAgent(unittest.TestCase):
    """agents/bug-triage-agent.md — BUGS triage and "being checked" (spec §6.3, D10)."""

    PATH = "agents/bug-triage-agent.md"

    def setUp(self):
        self.text = read(self.PATH)

    def test_name(self):
        self.assertEqual(frontmatter_value(self.text, "name"), "bug-triage-agent")

    def test_inputs_and_output(self):
        for needle in ("triage-bugs.json", "board.json", "- Mode: triage"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_being_checked_exact_text(self):
        self.assertIn("🔍 Being checked: <YYYY-MM-DD>. Summary to follow.", self.text)

    def test_seven_day_rule(self):
        for needle in ("7 days", "timedelta(days=7)", "mcp__plugin_ds_trello__get_card_comments",
                       "mcp__plugin_ds_trello__add_comment"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_records_outcome(self):
        self.assertIn("posted|skipped_recent|failed", self.text)

    def test_only_write_is_being_checked(self):
        self.assertIn("This is your only write", self.text)
        tools = frontmatter_value(self.text, "tools")
        self.assertTrue(tools.endswith("mcp__plugin_ds_trello__add_comment"))
        for tool in ("createJiraIssue", "editJiraIssue", "executeWrite", "move_card"):
            with self.subTest(tool=tool):
                self.assertNotIn(tool, tools)

    def test_repro_and_missing_info(self):
        for needle in ("cannot_reproduce", "missingInfo", "Precondition: ", "Steps to reproduce"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_jira_draft_format(self):
        for needle in ("[Platform • Module] title", "## Summary", "## Steps to reproduce", "## Expected",
                       "## Actual", "## Environment", "## Attachments", "## Trello"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_done_bugs_listed_as_skipped(self):
        self.assertIn('"skipped": [{"cardId"', self.text)

    def test_writes_validated_output(self):
        for needle in ("write_json_atomic", ".triage-bugs.draft.json"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_never_relies_on_plugin_root_variable(self):
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", self.text)


class TestDesignAgent(unittest.TestCase):
    """agents/design-agent.md — Pencil drafting (spec §6.4)."""

    PATH = "agents/design-agent.md"

    def setUp(self):
        self.text = read(self.PATH)

    def test_name(self):
        self.assertEqual(frontmatter_value(self.text, "name"), "design-agent")

    def test_inputs(self):
        for needle in ("- Mode: draft", "- Pencil file:", "- UI folder:", "triage-tasks.json", "board.json",
                       "pencil.designFile"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_identity_check_before_drawing(self):
        self.assertIn("mcp__pencil__get_app_state", self.text)
        self.assertIn('"reason": "wrong or no document focused"', self.text)
        check = self.text.index("## Step 2: Identity check")
        guides = self.text.index("## Step 3: Read Pencil's guides")
        draw = self.text.index("## Step 5: Draw")
        self.assertLess(check, guides)
        self.assertLess(guides, draw)

    def test_reads_pencil_skill_first(self):
        for needle in ("mcp__pencil__read_skill", "execute.md", "pen-schema.md"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_draws_and_exports(self):
        for needle in ("mcp__pencil__execute", "filePath", "#<idShort> <title>", "FindEmptySpace",
                       "Export([", '"png"', "{scale: 2}", "mcp__pencil__get_style"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_records_exported_path(self):
        for needle in ("design.json", "<nodeId>.png", '"png": "ui/'):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_never_uses_screenshots_as_deliverables(self):
        self.assertIn("Never use `TakeScreenshot`", self.text)

    def test_no_shell_trello_or_jira_tools(self):
        tools = frontmatter_value(self.text, "tools")
        for tool in ("Bash", "mcp__plugin_ds_trello__", "mcp__claude_ai_Atlassian_MCP__"):
            with self.subTest(tool=tool):
                self.assertNotIn(tool, tools)

    def test_never_relies_on_plugin_root_variable(self):
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", self.text)


class TestPlanningAgent(unittest.TestCase):
    """agents/planning-agent.md — priorities and release candidates (spec §6.5)."""

    PATH = "agents/planning-agent.md"
    LINE = ("{emoji} [#{idShort} {title}]({cardUrl}) · {Trello list} · "
            "{Jira KEY status | no Jira ticket} · {one-line note}")

    def setUp(self):
        self.text = read(self.PATH)

    def test_name(self):
        self.assertEqual(frontmatter_value(self.text, "name"), "planning-agent")

    def test_inputs_and_output(self):
        for needle in ("- Mode: plan", "board.json", "triage-tasks.json", "triage-bugs.json", "plan.json",
                       '"skipped"'):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_priorities(self):
        for needle in ("This Week", "Next Week", "This Month", "Next Month", "inProgress", '"current"',
                       '"recommended"', '"jiraKey"', "no change", "priorityMap"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_release_candidates(self):
        for needle in (r"#<idShort>\b", "from check_append import heading_text", "newHeading",
                       "buildVersion", "Ready for Production", '"unplaced"'):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_line_format(self):
        self.assertIn(self.LINE, self.text)

    def test_build_version_source_order(self):
        card = self.text.index("1. The card's `buildVersion` field")
        jira = self.text.index("2. The linked Jira issue's `fixVersions`")
        plan = self.text.index("3. The chosen plan card's version")
        self.assertLess(card, jira)
        self.assertLess(jira, plan)

    def test_writes_validated_output(self):
        for needle in ("write_json_atomic", ".plan.draft.json"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_never_writes_to_trello_or_jira(self):
        tools = frontmatter_value(self.text, "tools")
        for tool in ("add_comment", "update_card_custom_field", "createJiraIssue", "editJiraIssue",
                     "executeWrite"):
            with self.subTest(tool=tool):
                self.assertNotIn(tool, tools)

    def test_never_relies_on_plugin_root_variable(self):
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", self.text)


class TestStatusSkill(unittest.TestCase):
    """skills/status/SKILL.md — /ds:status orchestration (spec §6)."""

    PATH = "skills/status/SKILL.md"

    def setUp(self):
        self.text = read(self.PATH)

    def test_deferred_tools_loaded_before_connection_missing(self):
        for needle in ("deferred", "ToolSearch", "mcp__plugin_ds_trello__get_lists",
                       "getAccessibleAtlassianResources", "mcp__pencil__get_app_state",
                       "only after the tool is loaded and the call fails"):
            self.assertIn(needle, self.text)

    def test_server_kill_is_guarded(self):
        self.assertNotIn('kill -TERM "$(cat', self.text)
        self.assertGreaterEqual(self.text.count("review_server.py; then kill -TERM"), 2)
        for needle in ("server.stopped", "-nt", "ps -p", "-o command=", "review_server.py"):
            self.assertIn(needle, self.text)

    def test_idshort_guard_and_wording(self):
        self.assertIn("except (KeyError, TypeError, ValueError)", self.text)
        self.assertIn("SKIPPED", self.text)
        self.assertIn("stage commands are in Step 11", self.text)
        self.assertIn("Run /ds:init here first", self.text)

    def frontmatter(self):
        self.assertTrue(self.text.startswith("---\n"), "SKILL.md must start with frontmatter")
        return self.text.split("---", 2)[1]

    def test_frontmatter(self):
        head = self.frontmatter()
        self.assertIn("name: status", head)
        self.assertIn("description:", head)
        self.assertIn("argument-hint:", head)
        self.assertIn("disable-model-invocation: true", head)

    def test_script_commands(self):
        for needle in (
            'ds_common.py" is-plugin-repo',
            'ds_common.py" validate --workspace',
            'run_state.py" new --workspace',
            "--mode status",
            'run_state.py" latest --workspace',
            'trello_rest.py" board-info --board',
            'trello_rest.py" snapshot --workspace',
            'pen_inventory.py" new-blank',
            'render_review.py" --run',
            'review_server.py" --run',
            'apply_plan.py" next --run',
            'apply_plan.py" summary --run',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_sets_every_stage(self):
        for stage in ("snapshot", "triaged", "designed", "planned", "applying", "done"):
            with self.subTest(stage=stage):
                self.assertIn('stage --run "<RUN>" ' + stage, self.text)
        self.assertIn("| `review` |", self.text)

    def test_arguments(self):
        self.assertIn("--dry-run", self.text)
        self.assertIn("resume", self.text)
        self.assertIn("never starts apply-agent", self.text)

    def test_preflight(self):
        for needle in (
            "mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources",
            "mcp__pencil__get_app_state",
            "mcp__plugin_ds_trello__get_lists",
            "Jira not connected",
            "UI needed, not drafted",
            "run /ds:init",
            '"verified"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_agents(self):
        for agent in ("knowledge-agent", "task-triage-agent", "bug-triage-agent",
                      "design-agent", "planning-agent", "apply-agent"):
            with self.subTest(agent=agent):
                self.assertIn('"ds:' + agent + '"', self.text)
        self.assertIn("ONE message", self.text)
        self.assertIn("## Context", self.text)
        self.assertIn("- Plugin root:", self.text)

    def test_review_server_handling(self):
        for needle in ("run_in_background", "DS_REVIEW_URL=", "server.pid", "kill -TERM",
                       "`done`", "`opened`", "`skip`", "verbatim"):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_never_sets_active_board(self):
        self.assertIn("Never call `mcp__plugin_ds_trello__set_active_board`", self.text)


class TestApplyAgent(unittest.TestCase):
    """agents/apply-agent.md — the only agent with Trello/Jira write tools (spec §6.7, §9)."""

    PATH = "agents/apply-agent.md"
    TOOLS = ("Read, Write, Bash, mcp__plugin_ds_trello__get_card, mcp__plugin_ds_trello__add_comment, "
             "mcp__plugin_ds_trello__move_card, mcp__plugin_ds_trello__update_card_custom_field, "
             "mcp__plugin_ds_trello__attach_file_to_card, mcp__claude_ai_Atlassian_MCP__getJiraIssue, "
             "mcp__claude_ai_Atlassian_MCP__searchJiraIssuesUsingJql, mcp__claude_ai_Atlassian_MCP__createJiraIssue, "
             "mcp__claude_ai_Atlassian_MCP__editJiraIssue, mcp__claude_ai_Atlassian_MCP__executeRead, "
             "mcp__claude_ai_Atlassian_MCP__executeWrite")

    def setUp(self):
        self.text = read(self.PATH)

    def test_frontmatter(self):
        self.assertTrue(self.text.startswith("---\n"))
        head = self.text.split("---", 2)[1]
        self.assertIn("name: apply-agent", head)
        self.assertIn("model: inherit", head)
        self.assertIn("tools: " + self.TOOLS + "\n", head)

    def test_loop_commands(self):
        for needle in ('apply_plan.py" next --run', "--limit 20", 'apply_plan.py" record --run',
                       'apply_plan.py" summary --run', 'trello_rest.py" append --workspace'):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_every_step_has_instructions(self):
        for step in ("trello_comment", "trello_attach_png", "pen_copy", "jira_create",
                     "jira_attach_images", "jira_remote_link", "trello_attach_jira_url",
                     "trello_move_in_progress", "trello_priority", "jira_priority",
                     "plan_append", "trello_build_version"):
            with self.subTest(step=step):
                self.assertIn("### `" + step + "`", self.text)

    def test_idempotency_and_markers(self):
        for needle in (
            'labels = "trello-<idShort>"',
            "listJiraIssueRemoteIssueLinks",
            "createJiraIssueRemoteIssueLink",
            "uploadAttachmentToJiraIssue",
            "🤖 ds:",
            "ds-ui-<idShort>.png",
            "skipped_stale",
            "file://",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_attach_png_skips_only_this_runs_own_attachment(self):
        # An old ds-ui-<idShort>.png from an earlier run must not block attaching a re-drafted
        # UI; only one dated after this run's board.json takenAt (a crash/resume) is skipped.
        step = self.text.split("### `trello_attach_png`", 1)[1].split("\n### ", 1)[0]
        for needle in ("ds-ui-<idShort>.png", "later than `takenAt` in `<RUN>/board.json`",
                       "UI already attached by this run", "at or before `takenAt`",
                       "never a reason to skip", "as UTC times"):
            with self.subTest(needle=needle):
                self.assertIn(needle, step)
        self.assertNotIn("one is named `ds-ui-<idShort>.png`, record `skipped`", self.text)
        self.assertIn("Read `takenAt` from `<RUN>/board.json`", self.text)

    def test_results_vocabulary(self):
        for result in ("ok", "skipped", "skipped_stale", "failed"):
            self.assertIn("`" + result + "`", self.text)


class TestTakeActionSkill(unittest.TestCase):
    """skills/take-action/SKILL.md — /ds:take-action orchestration (spec §9)."""

    PATH = "skills/take-action/SKILL.md"

    def setUp(self):
        self.text = read(self.PATH)

    def test_deferred_tools_loaded_before_connection_missing(self):
        for needle in ("deferred", "ToolSearch", "mcp__plugin_ds_trello__get_lists",
                       "getAccessibleAtlassianResources",
                       "only after the tool is loaded and the call fails"):
            self.assertIn(needle, self.text)

    def test_server_kill_is_guarded(self):
        self.assertNotIn('kill -TERM "$(cat', self.text)
        self.assertGreaterEqual(self.text.count("review_server.py; then kill -TERM"), 2)
        for needle in ("server.stopped", "-nt", "ps -p", "-o command=", "review_server.py"):
            self.assertIn(needle, self.text)

    def test_resume_at_triaged_is_explicit(self):
        self.assertIn("do not run Step 4", self.text)
        self.assertIn("Run /ds:init here first", self.text)

    def test_frontmatter(self):
        self.assertTrue(self.text.startswith("---\n"))
        head = self.text.split("---", 2)[1]
        self.assertIn("name: take-action", head)
        self.assertIn("description:", head)
        self.assertIn("argument-hint:", head)
        self.assertIn("disable-model-invocation: true", head)

    def test_script_commands(self):
        for needle in (
            'ds_common.py" validate --workspace',
            'run_state.py" new --workspace',
            "--mode take-action",
            'run_state.py" latest --workspace',
            'trello_rest.py" board-info --board',
            'trello_rest.py" snapshot --workspace',
            'render_review.py" --run',
            'review_server.py" --run',
            'apply_plan.py" next --run',
            'apply_plan.py" summary --run',
            "run_in_background",
            "DS_REVIEW_URL=",
            "kill -TERM",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_jira_required(self):
        self.assertIn("mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources", self.text)
        self.assertIn("Jira is required", self.text)

    def test_stages_and_agents(self):
        for stage in ("snapshot", "triaged", "applying", "done"):
            with self.subTest(stage=stage):
                self.assertIn('stage --run "<RUN>" ' + stage, self.text)
        self.assertIn('"ds:jira-draft-agent"', self.text)
        self.assertIn('"ds:apply-agent"', self.text)
        self.assertIn("- Mode: take-action", self.text)
        self.assertIn("verbatim", self.text)
        self.assertIn("Never call `mcp__plugin_ds_trello__set_active_board`", self.text)


class TestJiraDraftAgent(unittest.TestCase):
    """agents/jira-draft-agent.md — PO approval check and Jira Task drafts (spec §9)."""

    PATH = "agents/jira-draft-agent.md"
    TOOLS = ("Read, Write, Glob, Grep, Bash, mcp__plugin_ds_trello__get_card, "
             "mcp__plugin_ds_trello__get_card_comments, mcp__claude_ai_Atlassian_MCP__searchJiraIssuesUsingJql")

    def setUp(self):
        self.text = read(self.PATH)

    def test_frontmatter(self):
        self.assertTrue(self.text.startswith("---\n"))
        head = self.text.split("---", 2)[1]
        self.assertIn("name: jira-draft-agent", head)
        self.assertIn("model: inherit", head)
        self.assertIn("tools: " + self.TOOLS + "\n", head)

    def test_output_and_po_rules(self):
        for needle in (
            "jira-drafts.json",
            "productOwner.trelloMemberId",
            "🔍",
            "🤖 ds:",
            "approved",
            "changes_requested",
            "question",
            '"none"',
            "priorityMap",
            "trello-<idShort>",
            "ds-ui-<idShort>.png",
            "triage-tasks.json",
            "uiPngs",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.text)

    def test_description_sections(self):
        for heading in ("## Requirement", "## Latest ds summary", "## Affected modules", "## UI", "## Trello"):
            with self.subTest(heading=heading):
                self.assertIn(heading, self.text)
