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
from unittest import mock

import ds_common
from ds_common import (
    CONFIG_REL,
    LIST_KEYS,
    PRIORITY_VALUES,
    ConfigError,
    config_path,
    is_plugin_repo,
    load_config,
    now_iso,
    read_json,
    validate_config,
    write_json_atomic,
)

ROOT = Path(__file__).resolve().parents[1]
OPTIONS_MESSAGE = (
    "trello.fields.priority.options must have exactly these keys: "
    "This Week, Next Week, This Month, Next Month"
)
PRIORITY_MAP_MESSAGE = (
    "priorityMap must have exactly these keys: This Week, Next Week, This Month, Next Month"
)


def make_valid_config():
    return {
        "version": 1,
        "workspace": "/nonexistent/salon-workspace",
        "repos": {
            "mobile": "/nonexistent/salon-mobile",
            "fe": None,
            "be": "/nonexistent/salon-api",
            "pencil": None,
            "docs": "/nonexistent/salon-docs",
        },
        "productOwner": {"name": "Danh", "trelloMemberId": "member-po", "trelloUsername": "danh123"},
        "trello": {
            "boardId": "board-1",
            "boardUrl": "https://trello.com/b/AbC123/salon-v1",
            "lists": {key: {"name": key.upper(), "id": "list-" + key} for key in LIST_KEYS},
            "fields": {
                "priority": {
                    "id": "field-priority",
                    "options": {value: "opt-%d" % i for i, value in enumerate(PRIORITY_VALUES)},
                },
                "buildVersion": {"id": "field-build"},
            },
        },
        "jira": {
            "mcpPrefix": "mcp__claude_ai_Atlassian_MCP__",
            "cloudId": "cloud-1",
            "projectKey": "SBV3",
            "issueTypes": {"bug": "10001", "task": "10002"},
            "buildVersionField": {"kind": "fixVersions", "id": None},
            "labels": ["ds"],
        },
        "priorityMap": {
            "This Week": {"jira": "Highest", "release": "🔴"},
            "Next Week": {"jira": "High", "release": "🟠"},
            "This Month": {"jira": "Medium", "release": "🟢"},
            "Next Month": {"jira": "Low", "release": "🟢"},
        },
        "pencil": {"designFile": None},
        "verified": {"trello": True, "jira": True, "pencil": False, "at": "2026-12-16T10:00:00Z"},
    }


def run_main(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = ds_common.main(argv)
    return code, out.getvalue()


class ConstantsTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(ds_common.PLUGIN_NAME, "ds")
        self.assertEqual(CONFIG_REL, ".ds/config.json")
        self.assertEqual(ds_common.REPO_KEYS, ("mobile", "fe", "be", "pencil", "docs"))
        self.assertEqual(LIST_KEYS, ("tasks", "bugs", "inProgress", "testing", "release", "notes"))
        self.assertEqual(PRIORITY_VALUES, ("This Week", "Next Week", "This Month", "Next Month"))


class JsonIoTest(unittest.TestCase):
    def test_write_creates_parents_and_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "a" / "b" / "data.json"
            write_json_atomic(target, {"name": "Bảo", "n": [1, 2]})
            self.assertEqual(read_json(target), {"name": "Bảo", "n": [1, 2]})
            raw = target.read_text(encoding="utf-8")
            self.assertIn("Bảo", raw)
            self.assertIn('\n  "name"', raw)

    def test_write_leaves_no_temp_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "data.json"
            write_json_atomic(target, {"v": 1})
            write_json_atomic(target, {"v": 2})
            self.assertEqual(os.listdir(tmp), ["data.json"])
            self.assertEqual(read_json(target), {"v": 2})

    def test_failed_write_keeps_old_file_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "data.json"
            write_json_atomic(target, {"v": 1})
            with self.assertRaises(TypeError):
                write_json_atomic(target, {"v": object()})
            self.assertEqual(os.listdir(tmp), ["data.json"])
            self.assertEqual(read_json(target), {"v": 1})

    def test_now_iso_format(self):
        self.assertRegex(now_iso(), r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_config_path(self):
        self.assertEqual(config_path("/w"), Path("/w") / ".ds" / "config.json")


class ValidateConfigTest(unittest.TestCase):
    def test_valid_config(self):
        self.assertEqual(validate_config(make_valid_config()), [])

    def test_optional_keys_may_be_missing_or_null(self):
        cfg = make_valid_config()
        for key in ("workspace", "pencil", "verified"):
            del cfg[key]
        cfg["repos"] = {"docs": "/nonexistent/docs"}
        cfg["jira"] = {"projectKey": "SBV3", "cloudId": None}
        del cfg["productOwner"]["trelloUsername"]
        self.assertEqual(validate_config(cfg), [])

    def test_not_a_dict(self):
        self.assertEqual(validate_config([]), ["config must be a JSON object"])

    def test_version(self):
        for bad in (2, "1", True, None):
            cfg = make_valid_config()
            cfg["version"] = bad
            self.assertIn("version must be 1", validate_config(cfg), bad)

    def test_repos_docs_required(self):
        cfg = make_valid_config()
        cfg["repos"]["docs"] = ""
        self.assertIn("repos.docs is required", validate_config(cfg))
        cfg = make_valid_config()
        del cfg["repos"]
        self.assertIn("repos.docs is required", validate_config(cfg))

    def test_other_repo_must_be_path_or_null(self):
        cfg = make_valid_config()
        cfg["repos"]["fe"] = 5
        self.assertIn("repos.fe must be a path or null", validate_config(cfg))

    def test_product_owner(self):
        cfg = make_valid_config()
        del cfg["productOwner"]["trelloMemberId"]
        cfg["productOwner"]["name"] = "  "
        errors = validate_config(cfg)
        self.assertIn("productOwner.trelloMemberId is required", errors)
        self.assertIn("productOwner.name is required", errors)

    def test_each_list_id_required(self):
        for key in LIST_KEYS:
            cfg = make_valid_config()
            cfg["trello"]["lists"][key]["id"] = None
            self.assertEqual(validate_config(cfg), ["trello.lists.%s.id is required" % key])

    def test_board_and_field_ids(self):
        cfg = make_valid_config()
        del cfg["trello"]["boardId"]
        del cfg["trello"]["fields"]["priority"]["id"]
        cfg["trello"]["fields"]["buildVersion"] = {}
        errors = validate_config(cfg)
        self.assertIn("trello.boardId is required", errors)
        self.assertIn("trello.fields.priority.id is required", errors)
        self.assertIn("trello.fields.buildVersion.id is required", errors)

    def test_priority_options_key_mismatch(self):
        cfg = make_valid_config()
        options = cfg["trello"]["fields"]["priority"]["options"]
        del options["Next Month"]
        options["Later"] = "opt-9"
        self.assertEqual(validate_config(cfg), [OPTIONS_MESSAGE])

    def test_priority_option_id_required(self):
        cfg = make_valid_config()
        cfg["trello"]["fields"]["priority"]["options"]["This Week"] = ""
        self.assertEqual(
            validate_config(cfg), ["trello.fields.priority.options.This Week is required"]
        )

    def test_jira_project_key(self):
        cfg = make_valid_config()
        cfg["jira"]["projectKey"] = None
        self.assertEqual(validate_config(cfg), ["jira.projectKey is required"])

    def test_priority_map(self):
        cfg = make_valid_config()
        del cfg["priorityMap"]["This Week"]["release"]
        self.assertEqual(validate_config(cfg), ["priorityMap.This Week.release is required"])
        cfg = make_valid_config()
        cfg["priorityMap"]["Someday"] = {"jira": "Lowest", "release": "⚪"}
        self.assertEqual(validate_config(cfg), [PRIORITY_MAP_MESSAGE])


class LoadConfigTest(unittest.TestCase):
    def test_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConfigError) as ctx:
                load_config(tmp)
            self.assertIn("/ds:init", str(ctx.exception))

    def test_bad_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".ds" / "config.json"
            path.parent.mkdir()
            path.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ConfigError) as ctx:
                load_config(tmp)
            self.assertIn("not valid JSON", str(ctx.exception))

    def test_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_valid_config()
            cfg["jira"]["projectKey"] = ""
            write_json_atomic(config_path(tmp), cfg)
            with self.assertRaises(ConfigError) as ctx:
                load_config(tmp)
            self.assertEqual(ctx.exception.errors, ["jira.projectKey is required"])

    def test_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_valid_config()
            write_json_atomic(config_path(tmp), cfg)
            self.assertEqual(load_config(tmp), cfg)


class PluginRepoTest(unittest.TestCase):
    def write_manifest(self, root, text):
        manifest = Path(root) / ".claude-plugin" / "plugin.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(text, encoding="utf-8")

    def test_true_for_ds_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.write_manifest(tmp, json.dumps({"name": "ds", "version": "0.1.0"}))
            self.assertTrue(is_plugin_repo(tmp))

    def test_false_for_other_plugin_missing_or_bad_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(is_plugin_repo(tmp))
            self.write_manifest(tmp, json.dumps({"name": "other"}))
            self.assertFalse(is_plugin_repo(tmp))
        with tempfile.TemporaryDirectory() as tmp:
            self.write_manifest(tmp, "{broken")
            self.assertFalse(is_plugin_repo(tmp))

    def test_this_repo_is_the_plugin_repo(self):
        self.assertTrue(is_plugin_repo(ROOT))


class CliTest(unittest.TestCase):
    def test_validate_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_json_atomic(config_path(tmp), make_valid_config())
            self.assertEqual(run_main(["validate", "--workspace", tmp]), (0, "OK\n"))

    def test_validate_errors_one_per_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = make_valid_config()
            cfg["trello"]["lists"]["tasks"]["id"] = ""
            cfg["jira"]["projectKey"] = ""
            write_json_atomic(config_path(tmp), cfg)
            code, out = run_main(["validate", "--workspace", tmp])
            self.assertEqual(code, 1)
            self.assertEqual(
                out.splitlines(), ["trello.lists.tasks.id is required", "jira.projectKey is required"]
            )

    def test_validate_missing_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out = run_main(["validate", "--workspace", tmp])
            self.assertEqual(code, 1)
            self.assertIn("Run /ds:init first.", out)

    def test_load_config_unreadable_is_config_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = config_path(tmp)
            path.parent.mkdir(parents=True)
            path.write_text("{}", encoding="utf-8")
            with mock.patch.object(ds_common, "read_json", side_effect=PermissionError("denied")):
                with self.assertRaises(ConfigError) as ctx:
                    load_config(tmp)
            self.assertIn(str(path), str(ctx.exception))
            self.assertIn("cannot read", str(ctx.exception))

    def test_is_plugin_repo_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run_main(["is-plugin-repo", tmp]), (1, "no\n"))
            manifest = Path(tmp) / ".claude-plugin" / "plugin.json"
            write_json_atomic(manifest, {"name": "ds"})
            self.assertEqual(run_main(["is-plugin-repo", tmp]), (0, "yes\n"))


if __name__ == "__main__":
    unittest.main()
