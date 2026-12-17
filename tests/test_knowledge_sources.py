from __future__ import annotations


import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import knowledge_sources
from ds_common import LIST_KEYS, ConfigError, PRIORITY_VALUES, config_path, write_json_atomic
from knowledge_sources import SOURCES_REL, changed_paths, detect_changes, git_head, record_sources

NOW = "2026-12-16T10:00:00Z"


def git(repo, *args):
    """Run git for test setup. Never reads or writes the user's git config."""
    proc = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
         "-c", "init.defaultBranch=main", "-C", str(repo), *args],
        capture_output=True, text=True, check=True,
    )
    return proc.stdout.strip()


def make_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    return path


def commit(repo, files):
    for rel, text in files.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    return git(repo, "rev-parse", "HEAD")


def make_config(repos):
    return {
        "version": 1,
        "repos": repos,
        "productOwner": {"name": "PO", "trelloMemberId": "m1", "trelloUsername": "po"},
        "trello": {
            "boardId": "b1",
            "lists": {k: {"name": k.upper(), "id": "list-" + k} for k in LIST_KEYS},
            "fields": {
                "priority": {"id": "f-priority", "options": {p: "opt-%d" % i for i, p in enumerate(PRIORITY_VALUES)}},
                "buildVersion": {"id": "f-build"},
            },
        },
        "jira": {"projectKey": "SBV3", "labels": ["ds"]},
        "priorityMap": {p: {"jira": j, "release": e} for p, j, e in zip(
            PRIORITY_VALUES, ("Highest", "High", "Medium", "Low"), ("🔴", "🟠", "🟢", "🟢"))},
    }


class GitTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(os.path.realpath(self._tmp.name))
        env = mock.patch.dict(os.environ, {
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CEILING_DIRECTORIES": str(self.root),
        })
        env.start()
        self.addCleanup(env.stop)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()


class GitHeadTest(GitTestCase):
    def test_none_for_missing_path(self):
        self.assertIsNone(git_head(self.root / "does-not-exist"))

    def test_none_for_plain_folder(self):
        plain = self.root / "plain"
        plain.mkdir()
        self.assertIsNone(git_head(plain))

    def test_none_for_repo_without_commits(self):
        self.assertIsNone(git_head(make_repo(self.root / "empty")))

    def test_returns_head_commit(self):
        repo = make_repo(self.root / "repo")
        head = commit(repo, {"a.txt": "one"})
        self.assertEqual(git_head(repo), head)
        self.assertEqual(git_head(str(repo)), head)


class ChangedPathsTest(GitTestCase):
    def test_lists_paths_changed_between_commits(self):
        repo = make_repo(self.root / "repo")
        first = commit(repo, {"a.txt": "one", "keep.txt": "same"})
        second = commit(repo, {"a.txt": "two", "src/b.txt": "new"})
        self.assertEqual(changed_paths(repo, first, second), ["a.txt", "src/b.txt"])

    def test_same_commit_has_no_paths(self):
        repo = make_repo(self.root / "repo")
        head = commit(repo, {"a.txt": "one"})
        self.assertEqual(changed_paths(repo, head, head), [])

    def test_unknown_commit_raises_value_error(self):
        repo = make_repo(self.root / "repo")
        head = commit(repo, {"a.txt": "one"})
        with self.assertRaises(ValueError):
            changed_paths(repo, "0" * 40, head)


class RecordSourcesTest(GitTestCase):
    def test_writes_sources_file_for_non_null_repos(self):
        mobile = make_repo(self.root / "mobile")
        mobile_head = commit(mobile, {"app.txt": "x"})
        docs = make_repo(self.root / "docs")
        docs_head = commit(docs, {"README.md": "# docs"})
        plain = self.root / "be-plain"
        plain.mkdir()
        cfg = make_config({"mobile": str(mobile), "fe": None, "be": str(plain), "pencil": "", "docs": str(docs)})

        data = record_sources(self.workspace, cfg, now=NOW)

        expected = {
            "scannedAt": NOW,
            "repos": {
                "mobile": {"path": str(mobile), "head": mobile_head},
                "be": {"path": str(plain), "head": None},
                "docs": {"path": str(docs), "head": docs_head},
            },
        }
        self.assertEqual(data, expected)
        written = json.loads((self.workspace / SOURCES_REL).read_text(encoding="utf-8"))
        self.assertEqual(written, expected)

    def test_default_now_is_iso_utc(self):
        docs = make_repo(self.root / "docs")
        commit(docs, {"README.md": "# docs"})
        data = record_sources(self.workspace, make_config({"docs": str(docs)}))
        self.assertRegex(data["scannedAt"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

class GitMissingTest(GitTestCase):
    def test_git_head_none_when_git_cannot_run(self):
        docs = self.root / "docs"
        docs.mkdir()
        with mock.patch.object(knowledge_sources.subprocess, "run", side_effect=FileNotFoundError("git")):
            self.assertIsNone(git_head(docs))

    def test_changed_paths_value_error_when_git_cannot_run(self):
        with mock.patch.object(knowledge_sources.subprocess, "run", side_effect=FileNotFoundError("git")):
            with self.assertRaises(ValueError) as ctx:
                changed_paths(self.root, "a" * 40, "b" * 40)
        self.assertIn("git diff failed", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, FileNotFoundError)

    def test_detect_changes_not_git_when_git_cannot_run(self):
        docs = self.root / "docs"
        docs.mkdir()
        with mock.patch.object(knowledge_sources.subprocess, "run", side_effect=FileNotFoundError("git")):
            entry = detect_changes(self.workspace, make_config({"docs": str(docs)}))["docs"]
        self.assertEqual(entry["status"], "not_git")


class LoadReposConfigTest(GitTestCase):
    def test_bad_json_config_chains_cause(self):
        path = config_path(self.workspace)
        path.parent.mkdir(parents=True)
        path.write_text("{ broken", encoding="utf-8")
        with self.assertRaises(ConfigError) as ctx:
            knowledge_sources.load_repos_config(self.workspace)
        self.assertIn("is not valid JSON", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, ValueError)

    def test_cli_bad_json_config_exits_1(self):
        path = config_path(self.workspace)
        path.parent.mkdir(parents=True)
        path.write_text("{ broken", encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = knowledge_sources.main(["changes", "--workspace", str(self.workspace)])
        self.assertEqual(code, 1)
        self.assertIn("config error", err.getvalue())


class DetectChangesTest(GitTestCase):
    def test_every_status(self):
        mobile = make_repo(self.root / "mobile")
        mobile_head = commit(mobile, {"app.txt": "x"})
        fe = make_repo(self.root / "fe")
        fe_old = commit(fe, {"index.js": "1"})
        be = make_repo(self.root / "be")
        be_head = commit(be, {"api.py": "x"})
        pencil = self.root / "pencil-plain"
        pencil.mkdir()
        record_sources(self.workspace, make_config(
            {"mobile": str(mobile), "fe": str(fe), "be": str(be), "pencil": str(pencil), "docs": None}), now=NOW)

        fe_new = commit(fe, {"index.js": "2", "feature/new.js": "y"})
        shutil.rmtree(be)
        docs = make_repo(self.root / "docs")
        docs_head = commit(docs, {"README.md": "# docs"})
        cfg = make_config({"mobile": str(mobile), "fe": str(fe), "be": str(be), "pencil": str(pencil), "docs": str(docs)})

        changes = detect_changes(self.workspace, cfg)

        self.assertEqual(changes, {
            "mobile": {"status": "unchanged", "old": mobile_head, "new": mobile_head, "paths": []},
            "fe": {"status": "changed", "old": fe_old, "new": fe_new, "paths": ["feature/new.js", "index.js"]},
            "be": {"status": "missing", "old": be_head, "new": None, "paths": []},
            "pencil": {"status": "not_git", "old": None, "new": None, "paths": []},
            "docs": {"status": "new", "old": None, "new": docs_head, "paths": []},
        })

    def test_all_new_without_sources_file(self):
        docs = make_repo(self.root / "docs")
        head = commit(docs, {"README.md": "# docs"})
        changes = detect_changes(self.workspace, make_config({"docs": str(docs)}))
        self.assertEqual(changes, {"docs": {"status": "new", "old": None, "new": head, "paths": []}})

    def test_null_and_empty_repos_are_skipped(self):
        docs = make_repo(self.root / "docs")
        commit(docs, {"README.md": "# docs"})
        cfg = make_config({"mobile": None, "fe": "", "docs": str(docs)})
        record_sources(self.workspace, cfg, now=NOW)
        self.assertEqual(list(detect_changes(self.workspace, cfg)), ["docs"])

    def test_moved_repo_path_counts_as_new(self):
        old_docs = make_repo(self.root / "docs-old")
        commit(old_docs, {"README.md": "# docs"})
        record_sources(self.workspace, make_config({"docs": str(old_docs)}), now=NOW)
        moved = self.root / "docs-moved"
        shutil.copytree(old_docs, moved)
        changes = detect_changes(self.workspace, make_config({"docs": str(moved)}))
        self.assertEqual(changes["docs"]["status"], "new")

    def test_unreachable_old_commit_reports_error(self):
        docs = make_repo(self.root / "docs")
        head = commit(docs, {"README.md": "# docs"})
        write_json_atomic(self.workspace / SOURCES_REL, {
            "scannedAt": NOW, "repos": {"docs": {"path": str(docs), "head": "0" * 40}}})
        entry = detect_changes(self.workspace, make_config({"docs": str(docs)}))["docs"]
        self.assertEqual(entry["status"], "changed")
        self.assertEqual(entry["new"], head)
        self.assertEqual(entry["paths"], [])
        self.assertIn("git diff failed", entry["error"])

    def test_corrupt_sources_file_treated_as_absent(self):
        docs = make_repo(self.root / "docs")
        commit(docs, {"README.md": "# docs"})
        target = self.workspace / SOURCES_REL
        target.parent.mkdir(parents=True)
        target.write_text("{ broken", encoding="utf-8")
        self.assertEqual(detect_changes(self.workspace, make_config({"docs": str(docs)}))["docs"]["status"], "new")


class CliTest(GitTestCase):
    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = knowledge_sources.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_record_then_changes(self):
        docs = make_repo(self.root / "docs")
        first = commit(docs, {"README.md": "# docs"})
        write_json_atomic(config_path(self.workspace), make_config({"docs": str(docs)}))

        code, out, _ = self.run_main(["record", "--workspace", str(self.workspace)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["repos"], {"docs": {"path": str(docs), "head": first}})
        self.assertTrue((self.workspace / SOURCES_REL).is_file())

        second = commit(docs, {"guide.md": "new"})
        code, out, _ = self.run_main(["changes", "--workspace", str(self.workspace)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {
            "docs": {"status": "changed", "old": first, "new": second, "paths": ["guide.md"]}})

    def test_missing_config_exits_1(self):
        code, out, err = self.run_main(["changes", "--workspace", str(self.workspace)])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("config error", err)

    def test_incomplete_config_still_records(self):
        # /ds:init saves null Trello ids when Trello isn't connected yet; only repos matter here.
        docs = make_repo(self.root / "docs")
        head = commit(docs, {"README.md": "# docs"})
        cfg = make_config({"docs": str(docs)})
        cfg["trello"]["boardId"] = None
        write_json_atomic(config_path(self.workspace), cfg)
        code, out, _ = self.run_main(["record", "--workspace", str(self.workspace)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["repos"], {"docs": {"path": str(docs), "head": head}})


if __name__ == "__main__":
    unittest.main()
