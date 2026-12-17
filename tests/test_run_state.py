from __future__ import annotations


import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import contextlib
import io
import os
import tempfile
import unittest
from datetime import datetime

import run_state
from ds_common import read_json, write_json_atomic
from run_state import MODES, STAGES, get_state, latest_unfinished, new_run, set_stage

ISO_RE = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
NOW = datetime(2026, 12, 16, 14, 30, 59)


def run_main(argv):
    out = io.StringIO()
    err = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = run_state.main(argv)
    return code, out.getvalue(), err.getvalue()


class ConstantsTest(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(
            STAGES,
            ("created", "snapshot", "triaged", "designed", "planned", "review", "applying", "done"),
        )
        self.assertEqual(MODES, ("status", "take-action"))


class NewRunTest(unittest.TestCase):
    def test_creates_folder_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run(tmp, "status", now=NOW)
            self.assertEqual(run_dir, Path(tmp) / "runs" / "2026-12-16-1430")
            self.assertTrue(run_dir.is_dir())
            state = read_json(run_dir / "state.json")
            self.assertEqual(state["runId"], "2026-12-16-1430")
            self.assertEqual(state["mode"], "status")
            self.assertEqual(state["stage"], "created")
            self.assertRegex(state["updatedAt"], ISO_RE)
            self.assertEqual(state["history"], [{"stage": "created", "at": state["updatedAt"]}])

    def test_collision_suffixes(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = new_run(tmp, "status", now=NOW)
            second = new_run(tmp, "take-action", now=NOW)
            third = new_run(tmp, "status", now=NOW)
            self.assertEqual(first.name, "2026-12-16-1430")
            self.assertEqual(second.name, "2026-12-16-1430-2")
            self.assertEqual(third.name, "2026-12-16-1430-3")
            self.assertEqual(get_state(second)["runId"], "2026-12-16-1430-2")
            self.assertEqual(get_state(second)["mode"], "take-action")

    def test_unknown_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                new_run(tmp, "dry-run", now=NOW)
            self.assertFalse((Path(tmp) / "runs").exists())

    def test_default_now(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run(tmp, "status")
            self.assertRegex(run_dir.name, r"^\d{4}-\d{2}-\d{2}-\d{4}$")


class SetStageTest(unittest.TestCase):
    def test_appends_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run(tmp, "status", now=NOW)
            state = set_stage(run_dir, "snapshot")
            state = set_stage(run_dir, "triaged")
            self.assertEqual(state["stage"], "triaged")
            self.assertEqual([h["stage"] for h in state["history"]], ["created", "snapshot", "triaged"])
            for entry in state["history"]:
                self.assertRegex(entry["at"], ISO_RE)
            self.assertEqual(get_state(run_dir), state)
            self.assertEqual(os.listdir(run_dir), ["state.json"])

    def test_unknown_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run(tmp, "status", now=NOW)
            before = get_state(run_dir)
            with self.assertRaises(ValueError):
                set_stage(run_dir, "reviewing")
            self.assertEqual(get_state(run_dir), before)

    def test_non_list_history_is_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run(tmp, "status", now=NOW)
            state = get_state(run_dir)
            state["history"] = "oops"
            write_json_atomic(run_dir / "state.json", state)
            state = set_stage(run_dir, "snapshot")
            self.assertEqual([h["stage"] for h in state["history"]], ["snapshot"])

    def test_corrupt_state_json_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run(tmp, "status", now=NOW)
            (run_dir / "state.json").write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                set_stage(run_dir, "snapshot")
            self.assertEqual(str(ctx.exception), "cannot read state.json: %s" % (run_dir / "state.json"))


class LatestUnfinishedTest(unittest.TestCase):
    def make(self, workspace, minute, mode="status", stage=None):
        run_dir = new_run(workspace, mode, now=datetime(2026, 12, 16, 9, minute))
        if stage:
            set_stage(run_dir, stage)
        return run_dir

    def test_none_without_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(latest_unfinished(tmp))

    def test_newest_unfinished_skips_done(self):
        with tempfile.TemporaryDirectory() as tmp:
            older = self.make(tmp, 5, stage="review")
            self.make(tmp, 10, stage="done")
            self.assertEqual(latest_unfinished(tmp), older)
            newer = self.make(tmp, 20, stage="snapshot")
            self.assertEqual(latest_unfinished(tmp), newer)

    def test_mode_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            status_run = self.make(tmp, 5, mode="status")
            action_run = self.make(tmp, 10, mode="take-action")
            self.assertEqual(latest_unfinished(tmp), action_run)
            self.assertEqual(latest_unfinished(tmp, mode="status"), status_run)
            self.assertEqual(latest_unfinished(tmp, mode="take-action"), action_run)
            set_stage(action_run, "done")
            self.assertIsNone(latest_unfinished(tmp, mode="take-action"))

    def test_suffix_ordering_is_numeric(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = [new_run(tmp, "status", now=NOW) for _ in range(10)]
            self.assertEqual(runs[-1].name, "2026-12-16-1430-10")
            self.assertEqual(latest_unfinished(tmp), runs[-1])

    def test_ignores_foreign_and_broken_folders(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = self.make(tmp, 5)
            (Path(tmp) / "runs" / "notes").mkdir()
            write_json_atomic(Path(tmp) / "runs" / "zzz" / "state.json", {"stage": "created"})
            broken = Path(tmp) / "runs" / "2026-12-16-0959"
            broken.mkdir()
            (broken / "state.json").write_text("{oops", encoding="utf-8")
            (Path(tmp) / "runs" / "2026-12-16-0958").mkdir()
            self.assertEqual(latest_unfinished(tmp), good)


class CliTest(unittest.TestCase):
    def test_new_stage_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = run_main(["new", "--workspace", tmp, "--mode", "status"])
            self.assertEqual(code, 0)
            run_dir = Path(out.strip())
            self.assertTrue(run_dir.is_absolute())
            self.assertEqual(get_state(run_dir)["mode"], "status")

            self.assertEqual(run_main(["stage", "--run", str(run_dir), "snapshot"])[:2], (0, "snapshot\n"))
            self.assertEqual(get_state(run_dir)["stage"], "snapshot")

            code, out, _ = run_main(["latest", "--workspace", tmp, "--mode", "status"])
            self.assertEqual((code, Path(out.strip())), (0, run_dir))

            code, out, _ = run_main(["latest", "--workspace", tmp, "--mode", "take-action"])
            self.assertEqual((code, out), (1, ""))

    def test_stage_unknown_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run(tmp, "status", now=NOW)
            code, out, err = run_main(["stage", "--run", str(run_dir), "bogus"])
            self.assertEqual(code, 1)
            self.assertIn("unknown stage", err)

    def test_stage_corrupt_state_exits_1_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = new_run(tmp, "status", now=NOW)
            (run_dir / "state.json").write_text("{not json", encoding="utf-8")
            code, out, err = run_main(["stage", "--run", str(run_dir), "snapshot"])
            self.assertEqual(code, 1)
            self.assertIn("cannot read state.json: ", err)
            self.assertNotIn("Expecting", err)

    def test_latest_empty_workspace_exits_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run_main(["latest", "--workspace", tmp])[:2], (1, ""))


if __name__ == "__main__":
    unittest.main()
