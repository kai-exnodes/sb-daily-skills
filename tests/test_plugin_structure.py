from __future__ import annotations

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import json
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]

AGENT_NAMES = (
    "knowledge-agent",
    "task-triage-agent",
    "bug-triage-agent",
    "design-agent",
    "planning-agent",
    "jira-draft-agent",
    "apply-agent",
)
SKILL_NAMES = ("init", "status", "take-action")
REMOVED_SCAFFOLD = (
    "commands/my-agent.md",
    "agents/my-agent.md",
    "templates/OUTPUT_TEMPLATE.md",
)

T = "mcp__plugin_ds_trello__"
J = "mcp__claude_ai_Atlassian_MCP__"
P = "mcp__pencil__"

_TRIAGE_TOOLS = [
    "Read", "Write", "Glob", "Grep", "Bash",
    T + "get_card", T + "get_card_comments", T + "download_attachment",
    J + "getJiraIssue", J + "searchJiraIssuesUsingJql",
]

# The agent permission table from the plan's Shared Interfaces, as data.
EXPECTED_TOOLS = {
    "knowledge-agent": [
        "Read", "Write", "Edit", "Glob", "Grep", "Bash",
        T + "get_card", T + "get_cards_by_list_id",
    ],
    "task-triage-agent": list(_TRIAGE_TOOLS),
    "bug-triage-agent": list(_TRIAGE_TOOLS) + [T + "add_comment"],
    "design-agent": [
        "Read", "Write", "Glob",
        P + "get_app_state", P + "read_skill", P + "execute", P + "get_style",
    ],
    "planning-agent": [
        "Read", "Write", "Glob", "Grep", "Bash",
        T + "get_card",
        J + "getJiraIssue", J + "searchJiraIssuesUsingJql",
    ],
    "jira-draft-agent": [
        "Read", "Write", "Glob", "Grep", "Bash",
        T + "get_card", T + "get_card_comments",
        J + "searchJiraIssuesUsingJql",
    ],
    "apply-agent": [
        "Read", "Write", "Bash",
        T + "get_card", T + "add_comment", T + "move_card",
        T + "update_card_custom_field", T + "attach_file_to_card",
        J + "getJiraIssue", J + "searchJiraIssuesUsingJql",
        J + "createJiraIssue", J + "editJiraIssue",
        J + "executeRead", J + "executeWrite",
    ],
}

TRELLO_WRITE_TOOLS = {
    T + name
    for name in (
        "add_comment", "update_comment", "delete_comment", "move_card",
        "update_card_custom_field", "update_card_details", "attach_file_to_card",
        "attach_image_to_card", "attach_data_to_card", "attach_image_data_to_card",
        "add_card_to_list", "archive_card", "set_active_board", "set_active_workspace",
    )
}
JIRA_WRITE_TOOLS = {
    J + name
    for name in (
        "createJiraIssue", "editJiraIssue", "addOrEditJiraIssueComment",
        "transitionJiraIssue", "executeWrite", "executeDestructive",
    )
}
WRITE_TOOLS = TRELLO_WRITE_TOOLS | JIRA_WRITE_TOOLS
WRITE_EXCEPTIONS = {("bug-triage-agent", T + "add_comment")}
FORBIDDEN_TOOLS = {
    J + "executeDestructive",
    T + "set_active_board",
    T + "set_active_workspace",
    "Agent",
}


def parse_frontmatter(text):
    """Parse the block between the leading '---' lines as single-line 'key: value' pairs."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("file does not start with a '---' frontmatter line")
    meta = {}
    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            return meta
        if not stripped or stripped.startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            raise ValueError("frontmatter line is not 'key: value': %r" % line)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        meta[key.strip()] = value
    raise ValueError("frontmatter has no closing '---' line")


def split_tools(value):
    return [part.strip() for part in value.split(",") if part.strip()]


def agent_path(name):
    return ROOT / "agents" / (name + ".md")


def skill_path(name):
    return ROOT / "skills" / name / "SKILL.md"


def existing_agents():
    return [name for name in AGENT_NAMES if agent_path(name).exists()]


def agent_tools(name):
    meta = parse_frontmatter(agent_path(name).read_text(encoding="utf-8"))
    return split_tools(meta.get("tools", ""))


class FrontmatterParserTest(unittest.TestCase):
    def test_parses_key_value_pairs(self):
        text = "---\nname: x-agent\ndescription: Does: many things\nmodel: inherit\n---\n# Body\nname: ignored\n"
        meta = parse_frontmatter(text)
        self.assertEqual(meta, {"name": "x-agent", "description": "Does: many things", "model": "inherit"})

    def test_strips_matching_quotes(self):
        meta = parse_frontmatter('---\nargument-hint: "[resume]"\n---\n')
        self.assertEqual(meta["argument-hint"], "[resume]")

    def test_missing_frontmatter_raises(self):
        with self.assertRaises(ValueError):
            parse_frontmatter("# Title\n")

    def test_unclosed_frontmatter_raises(self):
        with self.assertRaises(ValueError):
            parse_frontmatter("---\nname: x\n")

    def test_split_tools(self):
        self.assertEqual(split_tools(" Read, Write ,Bash,, "), ["Read", "Write", "Bash"])


class ManifestTest(unittest.TestCase):
    def load(self, rel):
        return json.loads((ROOT / rel).read_text(encoding="utf-8"))

    def test_plugin_json(self):
        data = self.load(".claude-plugin/plugin.json")
        self.assertEqual(data["name"], "ds")
        self.assertEqual(data["version"], "0.1.0")
        self.assertTrue(data["description"].strip())
        self.assertEqual(data["author"]["name"], "Kai")
        self.assertEqual(data["skills"], "./skills/")
        self.assertNotIn("commands", data)

    def test_plugin_json_lists_exactly_the_seven_agents(self):
        data = self.load(".claude-plugin/plugin.json")
        self.assertEqual(data["agents"], ["./agents/%s.md" % name for name in AGENT_NAMES])

    def test_agents_folder_holds_only_listed_agents(self):
        folder = ROOT / "agents"
        found = sorted(p.stem for p in folder.glob("*.md")) if folder.is_dir() else []
        for name in found:
            self.assertIn(name, AGENT_NAMES, "agents/%s.md is not listed in plugin.json" % name)

    def test_marketplace_json(self):
        data = self.load(".claude-plugin/marketplace.json")
        self.assertEqual(data["name"], "ds")
        self.assertEqual(data["owner"]["name"], "Kai")
        self.assertEqual(len(data["plugins"]), 1)
        plugin = data["plugins"][0]
        self.assertEqual(plugin["name"], "ds")
        self.assertEqual(plugin["source"], "./")
        self.assertTrue(plugin["description"].strip())
        self.assertTrue(data["description"].strip())

    def test_mcp_json_trello_server_pinned(self):
        data = self.load(".mcp.json")
        self.assertEqual(list(data["mcpServers"].keys()), ["trello"])
        server = data["mcpServers"]["trello"]
        self.assertEqual(server["command"], "npx")
        self.assertEqual(server["args"], ["-y", "@delorenj/mcp-server-trello@1.8.1"])
        self.assertEqual(
            server["env"],
            {"TRELLO_API_KEY": "${TRELLO_API_KEY}", "TRELLO_TOKEN": "${TRELLO_TOKEN}"},
        )

    def test_mcp_json_holds_no_literal_secrets(self):
        data = self.load(".mcp.json")
        for name, value in data["mcpServers"]["trello"]["env"].items():
            self.assertRegex(value, r"^\$\{[A-Z_]+\}$", "%s must reference an env var" % name)

    def test_gitignore_ignores_python_caches(self):
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        for entry in (".DS_Store", ".vscode/", "__pycache__/", "*.pyc"):
            self.assertIn(entry, lines)

    def test_scaffold_files_removed(self):
        for rel in REMOVED_SCAFFOLD:
            self.assertFalse((ROOT / rel).exists(), "%s should be deleted" % rel)


class PermissionTableTest(unittest.TestCase):
    """Checks the table itself, so it holds even before any agent file exists."""

    def test_table_covers_all_agents(self):
        self.assertEqual(sorted(EXPECTED_TOOLS), sorted(AGENT_NAMES))

    def test_table_respects_write_rules(self):
        for name, tools in EXPECTED_TOOLS.items():
            for tool in tools:
                self.assertNotIn(tool, FORBIDDEN_TOOLS, "%s: %s" % (name, tool))
                if tool in WRITE_TOOLS and name != "apply-agent":
                    self.assertIn((name, tool), WRITE_EXCEPTIONS, "%s: %s" % (name, tool))

    def test_table_has_no_duplicates(self):
        for name, tools in EXPECTED_TOOLS.items():
            self.assertEqual(len(tools), len(set(tools)), name)


class _AgentChecks:
    agent = ""

    def setUp(self):
        self.path = agent_path(self.agent)
        if not self.path.exists():
            self.skipTest("agents/%s.md not written yet" % self.agent)
        self.text = self.path.read_text(encoding="utf-8")
        self.meta = parse_frontmatter(self.text)

    def test_name_matches_filename(self):
        self.assertEqual(self.meta.get("name"), self.agent)

    def test_description_not_empty(self):
        self.assertTrue(self.meta.get("description", "").strip())

    def test_model_inherit(self):
        self.assertEqual(self.meta.get("model"), "inherit")

    def test_no_allowed_tools_key(self):
        self.assertNotIn("allowedTools", self.meta)
        self.assertNotIn("allowed-tools", self.meta)

    def test_tools_exactly_match_table(self):
        self.assertEqual(split_tools(self.meta.get("tools", "")), EXPECTED_TOOLS[self.agent])

    def test_no_agent_tool(self):
        self.assertNotIn("Agent", split_tools(self.meta.get("tools", "")))

    def test_body_not_empty(self):
        body = self.text.split("\n---\n", 1)[1]
        self.assertGreater(len(body.strip()), 200)


class KnowledgeAgentTest(_AgentChecks, unittest.TestCase):
    agent = "knowledge-agent"


class TaskTriageAgentTest(_AgentChecks, unittest.TestCase):
    agent = "task-triage-agent"


class BugTriageAgentTest(_AgentChecks, unittest.TestCase):
    agent = "bug-triage-agent"


class DesignAgentTest(_AgentChecks, unittest.TestCase):
    agent = "design-agent"


class PlanningAgentTest(_AgentChecks, unittest.TestCase):
    agent = "planning-agent"


class JiraDraftAgentTest(_AgentChecks, unittest.TestCase):
    agent = "jira-draft-agent"


class ApplyAgentTest(_AgentChecks, unittest.TestCase):
    agent = "apply-agent"


class GlobalToolRulesTest(unittest.TestCase):
    def setUp(self):
        self.agents = existing_agents()
        if not self.agents:
            self.skipTest("no agent files written yet")

    def test_only_apply_agent_holds_write_tools(self):
        for name in self.agents:
            for tool in agent_tools(name):
                if tool in WRITE_TOOLS and name != "apply-agent":
                    self.assertIn(
                        (name, tool), WRITE_EXCEPTIONS,
                        "%s must not hold write tool %s" % (name, tool),
                    )

    def test_nobody_holds_forbidden_tools(self):
        for name in self.agents:
            for tool in agent_tools(name):
                self.assertNotIn(tool, FORBIDDEN_TOOLS, "%s holds %s" % (name, tool))


class _SkillChecks:
    skill = ""

    def setUp(self):
        self.path = skill_path(self.skill)
        if not self.path.exists():
            self.skipTest("skills/%s/SKILL.md not written yet" % self.skill)
        self.text = self.path.read_text(encoding="utf-8")
        self.meta = parse_frontmatter(self.text)

    def test_name_matches_dir(self):
        self.assertEqual(self.meta.get("name"), self.skill)

    def test_description_not_empty(self):
        self.assertTrue(self.meta.get("description", "").strip())

    def test_disable_model_invocation(self):
        self.assertEqual(self.meta.get("disable-model-invocation"), "true")

    def test_scripts_referenced_through_plugin_root(self):
        for match in re.finditer(r"python3 +(\S+\.py)", self.text):
            self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/", match.group(1), match.group(0))


class InitSkillTest(_SkillChecks, unittest.TestCase):
    skill = "init"


class StatusSkillTest(_SkillChecks, unittest.TestCase):
    skill = "status"


class TakeActionSkillTest(_SkillChecks, unittest.TestCase):
    skill = "take-action"


class ReleaseDocsTest(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def read(self, rel):
        return (self.ROOT / rel).read_text(encoding="utf-8")

    def test_readme_mentions_skills_env_and_install_source(self):
        text = self.read("README.md")
        for needle in ("/ds:init", "/ds:status", "/ds:take-action", "TRELLO_API_KEY",
                       "TRELLO_TOKEN", "kai-exnodes/sb-daily-skills", "/plugin install ds@ds",
                       "https://trello.com/power-ups/admin", "mcp__claude_ai_Atlassian_MCP__",
                       "python3 -m unittest discover -s tests -v"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_readme_says_read_only_agents_are_not_hard_locked(self):
        text = " ".join(self.read("README.md").split())
        for needle in ("could technically run the `trello_rest.py` append script",
                       "Only their prompts forbid it", "tool lists cannot enforce it",
                       "Only `apply-agent` is meant to write"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_readme_has_no_scaffold_leftovers(self):
        text = self.read("README.md")
        for needle in ("TODO", "my-agent", "daily-skills:"):
            with self.subTest(needle=needle):
                self.assertNotIn(needle, text)

    def test_changelog_matches_plugin_version(self):
        import json
        version = json.loads(self.read(".claude-plugin/plugin.json"))["version"]
        self.assertEqual(version, "0.1.0")
        changelog = self.read("CHANGELOG.md")
        self.assertIn("## %s" % version, changelog)
        self.assertIn("/ds:take-action", changelog)

    def test_verify_on_target_covers_spec_checks(self):
        text = self.read("docs/VERIFY_ON_TARGET.md")
        for needle in ("fixVersions", "parallel", "CLAUDE_PLUGIN_ROOT", "0.6.68",
                       "attach_file_to_card", "file://", "mcp__plugin_ds_trello__",
                       "applied.log", "/ds:status resume"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
