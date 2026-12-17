from __future__ import annotations

# Combine agent outputs in a run folder into proposals.json and render review.html.
# Item shapes, ids and action fields follow the plan's Shared Interfaces
# (scripts/render_review.py and proposals.json).

import argparse
import json
import os
import sys
from pathlib import Path

import run_state
from ds_common import PRIORITY_VALUES, ConfigError, load_config, now_iso, read_json, write_json_atomic

ACTION_TYPES = ("none", "trello_comment", "trello_attach_ui", "ask_more_info", "jira_create_bug",
                "jira_create_task", "set_priority", "release_append")
TABS = ("tasks", "bugs", "priorities", "release")
JIRA_ACTIONS = ("jira_create_bug", "jira_create_task")
JIRA_DISABLED_REASON = "Jira not connected"
EDITABLE = {
    "none": [],
    "trello_comment": ["text"],
    "trello_attach_ui": [],
    "ask_more_info": ["text"],
    "jira_create_bug": ["summary", "description", "priority", "buildVersion"],
    "jira_create_task": ["summary", "description", "priority", "buildVersion"],
    "set_priority": ["value"],
    "release_append": ["heading", "newHeading", "line", "buildVersion"],
}
PRIORITY_NOTE = ("The Jira priority is the recommended value and stays as it is even if the "
                 "matching priority change is rejected. You can edit it here.")
PO_VERDICT_SUMMARY = {
    "approved": "The PO approved this card, but no Jira Task draft was produced.",
    "changes_requested": "The PO asked for changes. No Jira Task is proposed.",
    "question": "The PO asked a question. No Jira Task is proposed.",
    "none": "No PO approval comment found. No Jira Task is proposed.",
}


def jira_enabled(cfg: dict) -> bool:
    """True only when cfg["verified"]["jira"] is exactly true."""
    return (cfg.get("verified") or {}).get("jira") is True


def jira_priority(cfg: dict, value: str | None) -> str | None:
    """Jira priority name for a Trello Priority value, from cfg["priorityMap"]."""
    if not value:
        return None
    entry = (cfg.get("priorityMap") or {}).get(value)
    if isinstance(entry, dict):
        return entry.get("jira")
    return None


def jira_labels(cfg: dict, id_short) -> list:
    """cfg["jira"]["labels"] + ["trello-<idShort>"], without duplicates, order kept."""
    labels = []
    for label in list((cfg.get("jira") or {}).get("labels") or []) + [f"trello-{id_short}"]:
        if label not in labels:
            labels.append(label)
    return labels


def group_of(card: dict) -> str:
    """'<platform> • <module>', or the module alone, or 'Other'."""
    platform = card.get("platform")
    module = card.get("module")
    if platform and module:
        return f"{platform} • {module}"
    if module:
        return module
    return "Other"


def sort_items(items: list) -> list:
    """Tab order tasks, bugs, priorities, release; then group ('Other' last); then idShort.
    The sort is stable, so items of one card keep the order they were added in."""
    def key(item):
        group = item.get("group") or "Other"
        return (TABS.index(item["tab"]), group == "Other", group.lower(),
                item["card"].get("idShort") or 0)
    return sorted(items, key=key)


def _run_id(run_dir: Path) -> str:
    state_path = run_dir / "state.json"
    if state_path.exists():
        try:
            state = read_json(state_path)
            if isinstance(state, dict) and state.get("runId"):
                return str(state["runId"])
        except ValueError:
            pass
    return run_dir.name


def _load_optional(run_dir: Path, name: str, notices: list, quiet: bool = False) -> dict | None:
    path = run_dir / name
    if not path.exists():
        if not quiet:
            notices.append(f"{name} was not found, so its items are missing from this page.")
        return None
    try:
        data = read_json(path)
    except (OSError, ValueError) as exc:
        notices.append(f"{name} could not be read ({exc}), so its items are missing from this page.")
        return None
    if not isinstance(data, dict):
        notices.append(f"{name} is not a JSON object, so its items are missing from this page.")
        return None
    return data


def _load_board(run_dir: Path) -> dict:
    path = run_dir / "board.json"
    if not path.is_file():
        raise FileNotFoundError(2, "board.json not found", str(path))
    return read_json(path)


def _index_board(board: dict) -> tuple:
    by_id = {}
    by_short = {}
    for card in board.get("cards") or []:
        if card.get("id"):
            by_id[card["id"]] = card
        if card.get("idShort") is not None:
            by_short[card["idShort"]] = card
    return by_id, by_short


def _lookup(index: tuple, entry: dict) -> dict | None:
    by_id, by_short = index
    raw = by_id.get(entry.get("cardId"))
    if raw is None and entry.get("idShort") is not None:
        raw = by_short.get(entry.get("idShort"))
    return raw


def _card_block(raw: dict | None, entry: dict) -> dict:
    if raw is None:
        return {"id": entry.get("cardId"), "idShort": entry.get("idShort"),
                "title": f"Card #{entry.get('idShort')} (not in the snapshot)", "url": None,
                "list": None, "module": None, "platform": None}
    return {"id": raw.get("id"), "idShort": raw.get("idShort"),
            "title": raw.get("title") or raw.get("name") or "", "url": raw.get("url"),
            "list": raw.get("listName"), "module": raw.get("module"), "platform": raw.get("platform")}


def _details(affects=None, questions=None, ui_status=None, **extra) -> dict:
    details = {"affects": list(affects or []), "questions": list(questions or []), "uiStatus": ui_status}
    details.update(extra)
    return details


def _info_item(tab: str, card: dict, jira_on: bool, verdict, summary, details, assets=None) -> dict:
    return _item(tab, "info", card, {"type": "none"}, jira_on, verdict, summary, details, assets)


def _item(tab: str, kind: str, card: dict, action: dict, jira_on: bool, verdict=None,
          summary: str = "", details: dict | None = None, assets=None) -> dict:
    action_type = action["type"]
    if action_type not in ACTION_TYPES:
        raise ValueError(f"unknown action type: {action_type}")
    disabled = action_type in JIRA_ACTIONS and not jira_on
    return {
        "id": f"{tab}-{card['idShort'] if card['idShort'] is not None else card['id']}-{kind}",
        "tab": tab,
        "group": group_of(card),
        "card": card,
        "verdict": verdict,
        "summary": summary or "",
        "details": details if details is not None else _details(),
        "action": action,
        "editable": list(EDITABLE[action_type]),
        "assets": list(assets or []),
        "disabled": disabled,
        "disabledReason": JIRA_DISABLED_REASON if disabled else None,
    }


def _design_frames(run_dir: Path, notices: list) -> dict:
    design = _load_optional(run_dir, "design.json", notices, quiet=True)
    if design is None:
        return {}
    if design.get("status") == "skipped" and design.get("reason"):
        notices.append(f"UI drafts were skipped: {design['reason']}")
    frames = {}
    for frame in design.get("frames") or []:
        if isinstance(frame, dict) and frame.get("png") and frame.get("idShort") is not None:
            frames[frame["idShort"]] = frame
    return frames


def _envelope(run_dir: Path, mode: str, board: dict, jira_on: bool, items: list, notices: list) -> dict:
    if not jira_on:
        notices.append("Jira not connected: Jira actions are disabled on this page.")
    return {"runId": _run_id(run_dir), "mode": mode, "snapshotAt": board.get("takenAt"),
            "generatedAt": now_iso(), "jiraEnabled": jira_on, "notices": notices,
            "items": sort_items(items)}


def _task_items(triage: dict, index: tuple, frames: dict, jira_on: bool) -> list:
    items = []
    for entry in triage.get("cards") or []:
        card = _card_block(_lookup(index, entry), entry)
        id_short = card["idShort"]
        verdict = {"value": entry.get("verdict") or "unclear", "evidence": list(entry.get("evidence") or [])}
        frame = frames.get(id_short)
        if frame:
            ui_status = "UI drafted"
        elif entry.get("uiNeeded"):
            ui_status = "UI needed, not drafted"
        else:
            ui_status = None
        details = _details(entry.get("affects"), entry.get("questions"), ui_status,
                           recommendedAction=entry.get("recommendedAction"))
        comment = entry.get("comment")
        if entry.get("verdict") in ("needs_action", "unclear") and comment:
            action = {"type": "trello_comment", "cardId": card["id"], "text": comment}
            items.append(_item("tasks", "comment", card, action, jira_on, verdict,
                               entry.get("summary"), details))
        else:
            items.append(_info_item("tasks", card, jira_on, verdict, entry.get("summary"), details))
        if frame:
            action = {"type": "trello_attach_ui", "cardId": card["id"], "idShort": id_short,
                      "png": frame["png"], "frameId": frame.get("frameId")}
            items.append(_item("tasks", "ui", card, action, jira_on, verdict,
                               f"Attach the UI draft to #{id_short} and copy its frame into the Pencil repo.",
                               _details(ui_status="UI drafted"), [frame["png"]]))
    return items


def _bug_items(triage: dict, index: tuple, cfg: dict, recommended: dict, jira_on: bool) -> list:
    items = []
    for entry in triage.get("cards") or []:
        raw = _lookup(index, entry)
        card = _card_block(raw, entry)
        id_short = card["idShort"]
        images = list((raw or {}).get("images") or [])
        reproducible = entry.get("reproducible")
        verdict = {"value": reproducible or "unclear", "evidence": []}
        details = _details(steps=list(entry.get("steps") or []), expected=entry.get("expected"),
                           actual=entry.get("actual"), missingInfo=entry.get("missingInfo"),
                           beingChecked=entry.get("beingChecked"))
        summary = entry.get("summary")
        if reproducible == "yes":
            if entry.get("comment"):
                action = {"type": "trello_comment", "cardId": card["id"], "text": entry["comment"]}
                items.append(_item("bugs", "summary", card, action, jira_on, verdict, summary, details, images))
            else:
                items.append(_info_item("bugs", card, jira_on, verdict, summary, details, images))
            draft = entry.get("jiraDraft")
            if isinstance(draft, dict) and draft.get("summary"):
                value = recommended.get(card["id"]) or (raw or {}).get("priority")
                action = {"type": "jira_create_bug", "cardId": card["id"], "idShort": id_short,
                          "cardUrl": card["url"], "summary": draft["summary"],
                          "description": draft.get("description") or "",
                          "priority": jira_priority(cfg, value), "labels": jira_labels(cfg, id_short),
                          "images": images, "buildVersion": (raw or {}).get("buildVersion")}
                items.append(_item("bugs", "jira", card, action, jira_on, verdict,
                                   f"Create a Jira Bug for #{id_short}. {PRIORITY_NOTE}",
                                   _details(affects=draft.get("labels"), priorityNote=PRIORITY_NOTE), images))
        elif reproducible == "cannot_reproduce":
            action = {"type": "ask_more_info", "cardId": card["id"], "text": entry.get("missingInfo") or ""}
            items.append(_item("bugs", "ask", card, action, jira_on, verdict, summary, details, images))
        else:
            items.append(_info_item("bugs", card, jira_on, verdict, summary, details, images))
    return items


def _priority_items(plan: dict, index: tuple, cfg: dict, jira_on: bool) -> list:
    items = []
    for entry in plan.get("priorities") or []:
        card = _card_block(_lookup(index, entry), entry)
        current = entry.get("current")
        recommended = entry.get("recommended")
        reason = entry.get("reason") or ""
        details = _details(current=current, recommended=recommended, jiraKey=entry.get("jiraKey"))
        if recommended in PRIORITY_VALUES and recommended != current:
            jira_key = entry.get("jiraKey") if jira_on else None
            if entry.get("jiraKey") and not jira_on:
                details["jiraNote"] = f"Jira not connected: the priority of {entry['jiraKey']} is not changed."
            action = {"type": "set_priority", "cardId": card["id"], "value": recommended,
                      "jiraKey": jira_key, "jiraPriority": jira_priority(cfg, recommended)}
            summary = f"{current or 'No priority'} → {recommended}. {reason}".strip()
            items.append(_item("priorities", "priority", card, action, jira_on, None, summary, details))
        else:
            summary = f"No change ({current or 'No priority'}). {reason}".strip()
            items.append(_item("priorities", "priority", card, {"type": "none"}, jira_on, None, summary, details))
    return items


def _release_items(plan: dict, index: tuple, jira_on: bool) -> list:
    items = []
    for entry in plan.get("release") or []:
        card = _card_block(_lookup(index, entry), entry)
        action = {"type": "release_append", "cardId": card["id"], "planCardId": entry.get("planCardId"),
                  "heading": entry.get("heading"), "newHeading": entry.get("newHeading"),
                  "line": entry.get("line") or "", "buildVersion": entry.get("buildVersion")}
        details = _details(planCardName=entry.get("planCardName"))
        items.append(_item("release", "release", card, action, jira_on, None, entry.get("note") or "", details))
    return items


def build_status_proposals(run_dir, cfg: dict) -> dict:
    """proposals dict for /ds:status. board.json is required; the other files are optional."""
    run_dir = Path(run_dir)
    board = _load_board(run_dir)
    index = _index_board(board)
    jira_on = jira_enabled(cfg)
    notices = []
    tasks = _load_optional(run_dir, "triage-tasks.json", notices)
    bugs = _load_optional(run_dir, "triage-bugs.json", notices)
    plan = _load_optional(run_dir, "plan.json", notices)
    frames = _design_frames(run_dir, notices)
    recommended = {}
    for entry in (plan or {}).get("priorities") or []:
        if entry.get("cardId") and entry.get("recommended") in PRIORITY_VALUES:
            recommended[entry["cardId"]] = entry["recommended"]
    items = []
    if tasks is not None:
        items += _task_items(tasks, index, frames, jira_on)
    if bugs is not None:
        items += _bug_items(bugs, index, cfg, recommended, jira_on)
    if plan is not None:
        items += _priority_items(plan, index, cfg, jira_on)
        items += _release_items(plan, index, jira_on)
    # planning-agent writes these under "."; "unplaced" is accepted as an alias
    for entry in list((plan or {}).get("unplaced") or []) + list((plan or {}).get(".") or []):
        if isinstance(entry, dict):
            label = f"#{entry.get('idShort')}" if entry.get("idShort") is not None else str(entry.get("cardId"))
            notices.append(f"Release item {label} was not placed on a plan card: "
                           f"{entry.get('reason') or 'no plan card found'}.")
    return _envelope(run_dir, "status", board, jira_on, items, notices)


def build_take_action_proposals(run_dir, cfg: dict) -> dict:
    """proposals dict for /ds:take-action: one Tasks tab built from jira-drafts.json."""
    run_dir = Path(run_dir)
    board = _load_board(run_dir)
    index = _index_board(board)
    jira_on = jira_enabled(cfg)
    notices = []
    drafts = _load_optional(run_dir, "jira-drafts.json", notices)
    items = []
    for entry in (drafts or {}).get("cards") or []:
        raw = _lookup(index, entry)
        card = _card_block(raw, entry)
        id_short = card["idShort"]
        po_comment = entry.get("poComment") if isinstance(entry.get("poComment"), dict) else None
        po_verdict = entry.get("poVerdict") or "none"
        evidence = [po_comment["text"]] if po_comment and po_comment.get("text") else []
        verdict = {"value": po_verdict, "evidence": evidence}
        details = _details(poComment=po_comment, poVerdict=po_verdict)
        draft = entry.get("draft")
        ui_pngs = list(entry.get("uiPngs") or [])
        if po_verdict == "approved" and isinstance(draft, dict) and draft.get("summary"):
            priority = jira_priority(cfg, (raw or {}).get("priority")) or draft.get("priority")
            action = {"type": "jira_create_task", "cardId": card["id"], "idShort": id_short,
                      "cardUrl": card["url"], "summary": draft["summary"],
                      "description": draft.get("description") or "", "priority": priority,
                      "labels": jira_labels(cfg, id_short), "images": ui_pngs,
                      "buildVersion": (raw or {}).get("buildVersion")}
            items.append(_item("tasks", "task", card, action, jira_on, verdict,
                               f"The PO approved #{id_short}. Create a Jira Task.", details, ui_pngs))
        else:
            summary = PO_VERDICT_SUMMARY.get(po_verdict, PO_VERDICT_SUMMARY["none"])
            items.append(_info_item("tasks", card, jira_on, verdict, summary, details, ui_pngs))
    return _envelope(run_dir, "take-action", board, jira_on, items, notices)


PLACEHOLDER = "/*__DS_PROPOSALS__*/null"
TEMPLATE_PATH = Path(__file__).resolve().parents[1] / "templates" / "review.html"


def render_html(proposals: dict, template_path) -> str:
    """Put the proposals JSON into the page template.

    "</" becomes "<\\/" so text such as "</script>" inside a proposal cannot end the
    script element, and "<!--" becomes "<\\u0021--". Both are still valid JSON and
    JavaScript for the same text.
    """
    template = Path(template_path).read_text(encoding="utf-8")
    if PLACEHOLDER not in template:
        raise ValueError(f"{template_path} does not contain {PLACEHOLDER}")
    data = json.dumps(proposals, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\u0021--")
    return template.replace(PLACEHOLDER, data, 1)


def _write_text_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(str(tmp), str(path))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build proposals.json and review.html for a ds run.")
    parser.add_argument("--run", required=True, help="run folder")
    parser.add_argument("--workspace", required=True, help="project workspace folder")
    parser.add_argument("--mode", required=True, choices=run_state.MODES)
    parser.add_argument("--no-jira", action="store_true",
                        help="treat Jira as not connected for this run (preflight found it missing)")
    args = parser.parse_args(argv)
    run_dir = Path(args.run).resolve()
    try:
        cfg = load_config(args.workspace)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    if args.no_jira:
        cfg = dict(cfg)
        cfg["verified"] = dict(cfg.get("verified") or {}, jira=False)
    try:
        if args.mode == "status":
            proposals = build_status_proposals(run_dir, cfg)
        else:
            proposals = build_take_action_proposals(run_dir, cfg)
    except FileNotFoundError as exc:
        print(f"missing file: {exc.filename}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"invalid input: {exc}", file=sys.stderr)
        return 1
    write_json_atomic(run_dir / "proposals.json", proposals)
    _write_text_atomic(run_dir / "review.html", render_html(proposals, TEMPLATE_PATH))
    run_state.set_stage(run_dir, "review")
    counts = {}
    for item in proposals["items"]:
        counts[item["tab"]] = counts.get(item["tab"], 0) + 1
    print(json.dumps({"items": len(proposals["items"]), "tabs": counts,
                      "notices": proposals["notices"],
                      "proposals": str(run_dir / "proposals.json"),
                      "html": str(run_dir / "review.html")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
