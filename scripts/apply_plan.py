"""Turn review decisions into ordered apply steps, and keep applied.log.

apply-agent asks this script what to do next (`next`) and tells it what it did
(`record`). Because every finished step is in applied.log, a resumed run never
repeats a step that already succeeded.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from pathlib import Path

from ds_common import now_iso, read_json

ORDER = ("trello_comment", "ask_more_info", "trello_attach_ui", "jira_create_bug",
         "jira_create_task", "set_priority", "release_append")
STEPS = {
    "trello_comment":   ["trello_comment"],
    "ask_more_info":    ["trello_comment"],
    "trello_attach_ui": ["trello_attach_png", "pen_copy"],
    "jira_create_bug":  ["jira_create", "jira_attach_images", "jira_remote_link", "trello_attach_jira_url", "trello_move_in_progress"],
    "jira_create_task": ["jira_create", "jira_attach_images", "jira_remote_link", "trello_attach_jira_url", "trello_move_in_progress"],
    "set_priority":     ["trello_priority", "jira_priority"],
    "release_append":   ["plan_append", "trello_build_version"],
}
RESULTS = ("ok", "skipped", "skipped_stale", "failed")

DONE_RESULTS = ("ok", "skipped", "skipped_stale")
ALL_STEPS = tuple(sorted({step for steps in STEPS.values() for step in steps}))
LOG_NAME = "applied.log"
PROPOSALS_NAME = "proposals.json"
DECISIONS_NAME = "decisions.json"


class FreshnessError(Exception):
    """decisions.json is missing, older than proposals.json, or for another run."""


def effective_action(item: dict, decision: dict | None) -> dict | None:
    """The action to carry out for one review item, or None.

    None when there is no decision, the decision is "rejected" (or unknown),
    the item is disabled, or its action type is "none". "approved" returns a
    copy of the action. "edited" returns a copy with decision["edits"] applied,
    but only for keys listed in item["editable"]; other edited keys are ignored.
    """
    if not decision:
        return None
    action = item.get("action") or {}
    if item.get("disabled") or action.get("type", "none") == "none":
        return None
    status = decision.get("status")
    if status == "approved":
        return copy.deepcopy(action)
    if status == "edited":
        result = copy.deepcopy(action)
        edits = decision.get("edits") or {}
        for key in item.get("editable") or []:
            if key in edits:
                result[key] = copy.deepcopy(edits[key])
        return result
    return None


def _log_path(run_dir) -> Path:
    return Path(run_dir) / LOG_NAME


def load_log(run_dir) -> list[dict]:
    """All records in applied.log, oldest first. Unreadable lines are skipped."""
    path = _log_path(run_dir)
    if not path.exists():
        return []
    records = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                # A line cut short by a crash is not a completed step.
                continue
            if isinstance(rec, dict):
                records.append(rec)
    return records


def _latest(log: list[dict], item_id: str, step: str) -> dict | None:
    for rec in reversed(log):
        if rec.get("itemId") == item_id and rec.get("step") == step:
            return rec
    return None


def is_done(log: list[dict], item_id: str, step: str) -> bool:
    """True when the latest record for (item, step) is ok, skipped or skipped_stale."""
    rec = _latest(log, item_id, step)
    return rec is not None and rec.get("result") in DONE_RESULTS


def ref_of(log: list[dict], item_id: str, step: str) -> str | None:
    """The ref of the latest "ok" record for (item, step), or None."""
    for rec in reversed(log):
        if rec.get("itemId") == item_id and rec.get("step") == step and rec.get("result") == "ok":
            return rec.get("ref")
    return None


def _steps_for_item(run_dir, item_id) -> list[str] | None:
    """The STEPS of the item's action type, or None when the item cannot be found."""
    try:
        proposals = read_json(Path(run_dir) / PROPOSALS_NAME)
        for item in proposals.get("items") or []:
            if item.get("id") == item_id:
                return STEPS.get((item.get("action") or {}).get("type"))
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return None


def record(run_dir, item_id, step, result, ref=None, note=None) -> dict:
    """Append one record to applied.log and return it.

    ValueError for a result not in RESULTS or a step not in STEPS. When
    proposals.json lists the item, the step must belong to that item's own action
    type; otherwise any known step is accepted.
    """
    if result not in RESULTS:
        raise ValueError("unknown result %r; expected one of: %s" % (result, ", ".join(RESULTS)))
    if step not in ALL_STEPS:
        raise ValueError("unknown step %r; expected one of: %s" % (step, ", ".join(ALL_STEPS)))
    allowed = _steps_for_item(run_dir, item_id)
    if allowed is not None and step not in allowed:
        raise ValueError("step %r does not belong to item %s; expected one of: %s"
                         % (step, item_id, ", ".join(allowed)))
    rec = {"itemId": item_id, "step": step, "result": result, "ref": ref, "note": note, "at": now_iso()}
    path = _log_path(run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    needs_newline = False
    if path.exists() and path.stat().st_size > 0:
        with path.open("rb") as fh:
            fh.seek(-1, os.SEEK_END)
            needs_newline = fh.read(1) != b"\n"
    with path.open("a", encoding="utf-8") as fh:
        if needs_newline:
            # A crash left a partial line; start this record on a fresh line.
            fh.write("\n")
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    return rec


def _load_fresh(run_dir: Path) -> tuple[dict, dict]:
    proposals_path = run_dir / PROPOSALS_NAME
    decisions_path = run_dir / DECISIONS_NAME
    if not proposals_path.exists():
        raise FreshnessError("proposals.json is missing in %s" % run_dir)
    if not decisions_path.exists():
        raise FreshnessError("decisions.json is missing in %s: submit the review page first" % run_dir)
    if decisions_path.stat().st_mtime < proposals_path.stat().st_mtime:
        raise FreshnessError("decisions.json is older than proposals.json: "
                             "review the current page and submit again")
    proposals = read_json(proposals_path)
    decisions = read_json(decisions_path)
    if decisions.get("runId") != proposals.get("runId"):
        raise FreshnessError("decisions.json runId %r does not match proposals.json runId %r"
                             % (decisions.get("runId"), proposals.get("runId")))
    return proposals, decisions


def pending_steps(run_dir) -> list[dict]:
    """Every step still to do, in apply order.

    Items are sorted by ORDER (stable within a type), steps follow STEPS, done
    steps are left out, and "jira_priority" is left out when action.jiraKey is
    null. Each entry: {"itemId","step","action","card","needs":{"jiraKey"}},
    where needs.jiraKey is the ref recorded for this item's "jira_create" step.
    """
    run_dir = Path(run_dir)
    try:
        proposals, decisions_doc = _load_fresh(run_dir)
        decisions = decisions_doc.get("decisions") or {}
        chosen = []
        for index, item in enumerate(proposals.get("items") or []):
            action = effective_action(item, decisions.get(item.get("id")))
            if action is None:
                continue
            kind = action.get("type")
            if kind not in STEPS:
                raise ValueError("item %s has unknown action type %r" % (item.get("id"), kind))
            chosen.append((ORDER.index(kind), index, item, action))
        chosen.sort(key=lambda entry: (entry[0], entry[1]))
    except (KeyError, AttributeError, TypeError) as exc:
        raise ValueError("malformed proposals.json or decisions.json in %s: %s: %s"
                         % (run_dir, type(exc).__name__, exc)) from exc

    log = load_log(run_dir)
    pending = []
    for _order, _index, item, action in chosen:
        item_id = item.get("id")
        for step in STEPS[action["type"]]:
            if step == "jira_priority" and not action.get("jiraKey"):
                continue
            if is_done(log, item_id, step):
                continue
            pending.append({
                "itemId": item_id,
                "step": step,
                "action": action,
                "card": item.get("card"),
                "needs": {"jiraKey": ref_of(log, item_id, "jira_create")},
            })
    return pending


def summarize(run_dir) -> dict:
    """Counts per result, using only the latest record of each (item, step)."""
    latest = {}
    for rec in load_log(run_dir):
        latest[(rec.get("itemId"), rec.get("step"))] = rec.get("result")
    counts = {result: 0 for result in RESULTS}
    for result in latest.values():
        if result in counts:
            counts[result] += 1
    return counts


def _print_json(data) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="apply_plan.py",
                                     description="Ordered apply steps and applied.log for a ds run.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_next = sub.add_parser("next", help="print the pending steps as JSON")
    p_next.add_argument("--run", required=True, help="run folder")
    p_next.add_argument("--limit", type=int, default=None, help="print at most N steps")

    p_record = sub.add_parser("record", help="append one result to applied.log")
    p_record.add_argument("--run", required=True, help="run folder")
    p_record.add_argument("item", help="item id, e.g. bugs-544-jira")
    p_record.add_argument("step", help="step name, e.g. jira_create")
    p_record.add_argument("result", choices=RESULTS)
    p_record.add_argument("--ref", default=None, help="Jira key, comment id or attachment id")
    p_record.add_argument("--note", default=None, help="short reason or detail")

    p_summary = sub.add_parser("summary", help="print counts per result")
    p_summary.add_argument("--run", required=True, help="run folder")

    args = parser.parse_args(argv)

    if args.command == "next":
        try:
            steps = pending_steps(args.run)
        except FreshnessError as exc:
            print("FRESHNESS: %s" % exc, file=sys.stderr)
            return 2
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if args.limit is not None:
            steps = steps[:max(args.limit, 0)]
        _print_json(steps)
        return 0

    if args.command == "record":
        try:
            rec = record(args.run, args.item, args.step, args.result, ref=args.ref, note=args.note)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        _print_json(rec)
        return 0

    _print_json(summarize(args.run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
