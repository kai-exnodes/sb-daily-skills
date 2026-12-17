"""Run folders and stages for ds runs: <workspace>/runs/<YYYY-MM-DD-HHMM>[-N]/state.json.

CLI:
  python3 run_state.py new --workspace W --mode status|take-action   -> prints the run dir
  python3 run_state.py stage --run R STAGE                            -> prints the new stage
  python3 run_state.py latest --workspace W [--mode M]                -> prints the dir, or exit 1
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

from ds_common import now_iso, read_json, write_json_atomic

STAGES = ("created", "snapshot", "triaged", "designed", "planned", "review", "applying", "done")
MODES = ("status", "take-action")
RUNS_DIR = "runs"
STATE_FILE = "state.json"

_RUN_ID_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}-\d{4})(?:-(\d+))?$")


def _run_sort_key(name: str):
    match = _RUN_ID_RE.match(name)
    if not match:
        return None
    return (match.group(1), int(match.group(2) or 1))


def new_run(workspace, mode, now: datetime | None = None) -> Path:
    """Create <workspace>/runs/<YYYY-MM-DD-HHMM>[-2,-3...]/ with a fresh state.json.

    The folder name uses `now` (default: local time). Timestamps inside are UTC (now_iso).
    """
    if mode not in MODES:
        raise ValueError("unknown mode %r; expected one of: %s" % (mode, ", ".join(MODES)))
    if now is None:
        now = datetime.now()
    runs = Path(workspace) / RUNS_DIR
    runs.mkdir(parents=True, exist_ok=True)
    base = now.strftime("%Y-%m-%d-%H%M")
    n = 1
    while True:
        run_id = base if n == 1 else "%s-%d" % (base, n)
        run_dir = runs / run_id
        try:
            run_dir.mkdir()
            break
        except FileExistsError:
            n += 1
    at = now_iso()
    state = {
        "runId": run_id,
        "mode": mode,
        "stage": "created",
        "updatedAt": at,
        "history": [{"stage": "created", "at": at}],
    }
    write_json_atomic(run_dir / STATE_FILE, state)
    return run_dir


def get_state(run_dir) -> dict:
    return read_json(Path(run_dir) / STATE_FILE)


def set_stage(run_dir, stage) -> dict:
    """Set the run's stage and append it to history. ValueError on an unknown stage."""
    if stage not in STAGES:
        raise ValueError("unknown stage %r; expected one of: %s" % (stage, ", ".join(STAGES)))
    path = Path(run_dir) / STATE_FILE
    try:
        state = get_state(run_dir)
    except ValueError:
        raise ValueError("cannot read state.json: %s" % path)
    if not isinstance(state, dict):
        raise ValueError("cannot read state.json: %s" % path)
    at = now_iso()
    state["stage"] = stage
    state["updatedAt"] = at
    if not isinstance(state.get("history"), list):
        state["history"] = []
    state["history"].append({"stage": stage, "at": at})
    write_json_atomic(Path(run_dir) / STATE_FILE, state)
    return state


def latest_unfinished(workspace, mode: str | None = None) -> Path | None:
    """Newest run (by runId) whose stage is not "done", optionally only for one mode."""
    runs = Path(workspace) / RUNS_DIR
    if not runs.is_dir():
        return None
    candidates = []
    for child in runs.iterdir():
        key = _run_sort_key(child.name)
        if key is None or not child.is_dir():
            continue
        try:
            state = get_state(child)
        except (OSError, ValueError):
            continue
        if not isinstance(state, dict) or state.get("stage") == "done":
            continue
        if mode is not None and state.get("mode") != mode:
            continue
        candidates.append((key, child))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[-1][1]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="run_state.py", description="ds run folders and stages")
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    p_new = sub.add_parser("new", help="create a run folder and print its path")
    p_new.add_argument("--workspace", required=True)
    p_new.add_argument("--mode", required=True, choices=MODES)
    p_stage = sub.add_parser("stage", help="set a run's stage")
    p_stage.add_argument("--run", required=True)
    p_stage.add_argument("stage")
    p_latest = sub.add_parser("latest", help="print the newest unfinished run, or exit 1")
    p_latest.add_argument("--workspace", required=True)
    p_latest.add_argument("--mode", choices=MODES, default=None)
    args = parser.parse_args(argv)

    if args.command == "new":
        print(new_run(args.workspace, args.mode).resolve())
        return 0
    if args.command == "stage":
        try:
            state = set_stage(args.run, args.stage)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        except OSError as exc:
            print("cannot read state.json in %s: %s" % (args.run, exc), file=sys.stderr)
            return 1
        print(state["stage"])
        return 0
    found = latest_unfinished(args.workspace, args.mode)
    if found is None:
        return 1
    print(found.resolve())
    return 0


if __name__ == "__main__":
    sys.exit(main())
