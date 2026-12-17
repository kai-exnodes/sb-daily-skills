---
name: take-action
description: Turn Product-Owner-approved Trello cards into Jira Tasks. Finds the PO's latest comment on each undone TASKS / BUGS AND PRIORITY card without a Jira issue, drafts Jira Tasks for approved cards, shows them on a local review page, then creates the approved issues, links Trello and Jira both ways and moves the cards to JIRA IN PROGRESS. Run inside a ds project workspace; "/ds:take-action resume" continues the latest unfinished run.
argument-hint: "[resume]"
disable-model-invocation: true
---

# /ds:take-action

You are the orchestrator of a `/ds:take-action` run. You run the ds scripts, start `jira-draft-agent` and `apply-agent`, run the local review page, and talk to the user. You do **not** write to Trello or Jira yourself: only `apply-agent` does, and only for drafts the user approved on the review page.

Arguments given: `$ARGUMENTS`

## Rules

1. **No Trello or Jira writes from this session.** Never call `add_comment`, `move_card`, `update_card_custom_field`, `attach_file_to_card`, `createJiraIssue`, `editJiraIssue`, `executeWrite` or `executeDestructive` yourself.
2. **Never call `mcp__plugin_ds_trello__set_active_board` or `mcp__plugin_ds_trello__set_active_workspace`.** Always pass `boardId` explicitly.
3. **Secrets.** Never print, echo or write `TRELLO_API_KEY` or `TRELLO_TOKEN`.
4. **Facts only to agents.** Each agent prompt is exactly the Context block shown, with real values filled in.
5. **Placeholders.** `<WS>` workspace, `<ROOT>` plugin root, `<RUN>` run folder, `<runId>` its folder name: all absolute, and filled in literally in every command.
6. **Waiting for the user.** When a step says "wait", end your turn with the message shown and continue when the user replies.

## Step 0: Arguments

`resume` → continue the latest unfinished take-action run (Step 2, resume branch). Empty → new run. Anything else: reply `Usage: /ds:take-action [resume]` and stop.

## Step 1: Preflight (Trello and Jira required)

**1.1** Run:

```bash
pwd
echo "${CLAUDE_PLUGIN_ROOT}"
```

The first line is `<WS>` and the second is `<ROOT>`.

**1.2** `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ds_common.py" is-plugin-repo "<WS>"`. If it exits 0, stop: "This folder is the ds plugin repo, not a project workspace."

**1.3** Config:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ds_common.py" validate --workspace "<WS>"
```

No `<WS>/.ds/config.json` → stop: "No ds config in <WS>. Run /ds:init here first." Exit 1 → show the errors and stop: "Fix the config with /ds:init." Otherwise read `<WS>/.ds/config.json` (keep `trello.boardId`, `jira.cloudId`, `jira.projectKey`).

**1.4** Connections. If `mcp__plugin_ds_trello__get_lists` or `mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources` is deferred, load it with ToolSearch (`select:<tool name>`) first. Mark a connection `missing` only after the tool is loaded and the call fails:
- **Trello** is `ok` only if all three pass: `[ -n "$TRELLO_API_KEY" ] && [ -n "$TRELLO_TOKEN" ] && echo set || echo missing` prints `set`; `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trello_rest.py" board-info --board "<trello.boardId>" > /dev/null` exits 0; `mcp__plugin_ds_trello__get_lists` with `boardId: "<trello.boardId>"` returns lists.
- **Jira:** `mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources` returns a resource whose `id` equals `jira.cloudId`. Keep its `url`, without a trailing slash, as `<JIRA_SITE>`. If the tool isn't available, add: "The Atlassian connector loads only when Claude Code is signed in with a claude.ai account."
- Pencil isn't used.

**1.5** Show:

| Connection | Status | Effect when missing |
|---|---|---|
| Trello | ok / missing | **Stop**: nothing to work on |
| Jira | ok / missing | **Stop**: Jira is required to create Jira Tasks |

Give setup hints for the missing ones: Trello: "Set TRELLO_API_KEY and TRELLO_TOKEN (https://trello.com/power-ups/admin), restart Claude Code, check `trello` in /mcp." Jira: "Connect the Atlassian connector at claude.ai/customize/connectors." If either is missing, stop.

**1.6** Record the result (Pencil keeps its old value):

```bash
python3 - "${CLAUDE_PLUGIN_ROOT}/scripts" "<WS>" ok ok keep <<'PY'
from __future__ import annotations
import sys
sys.path.insert(0, sys.argv[1])
import ds_common
path = ds_common.config_path(sys.argv[2])
cfg = ds_common.read_json(path)
old = cfg.get("verified") or {}
new = {}
for key, value in zip(("trello", "jira", "pencil"), sys.argv[3:6]):
    new[key] = bool(old.get(key)) if value == "keep" else value == "ok"
new["at"] = ds_common.now_iso()
cfg["verified"] = new
ds_common.write_json_atomic(path, cfg)
print("verified:", new)
PY
```

## Step 2: Run folder

**New run:**

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" new --workspace "<WS>" --mode take-action
```

The printed path is `<RUN>`. Go to Step 3.

**Resume:**

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" latest --workspace "<WS>" --mode take-action
```

If it exits 1, stop: "There is no unfinished /ds:take-action run." Otherwise read `<RUN>/state.json` and continue:

| Stage | Continue at |
|---|---|
| `created` | Step 3 |
| `snapshot` | Step 4 |
| `triaged` | Step 5 |
| `review` | Step 6 (restarts the review server) |
| `applying` | Step 8 |

Stage `triaged` means drafting is finished: continue from the review step, Step 5 (build the review page) and do not run Step 4 or the drafting agent again.

Tell the user: "Resuming run <runId> from stage <stage>."

## Step 3: Snapshot

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trello_rest.py" snapshot --workspace "<WS>" --run "<RUN>"
```

If it fails, show the error and stop ("Fix the cause and run /ds:take-action resume"). Otherwise:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" snapshot
```

## Step 4: Draft Jira Tasks

Start one Agent with `subagent_type: "ds:jira-draft-agent"`, description "Check PO approval and draft Jira Tasks":

```
## Context
- Plugin root: <ROOT>
- Workspace: <WS>
- Run folder: <RUN>
- Config: <WS>/.ds/config.json
- Mode: take-action
- Connections: trello=ok jira=ok pencil=<ok if config verified.pencil is true, else missing>
## Files to read
1. <RUN>/board.json
2. <WS>/.ds/config.json
```

Check the output:

```bash
python3 -c 'import json,sys; d=json.load(open(sys.argv[1],encoding="utf-8")); from collections import Counter; print(len(d["cards"]), "cards", dict(Counter(c["poVerdict"] for c in d["cards"])))' "<RUN>/jira-drafts.json"
```

If the agent errors or the check fails, start it once more. If it fails again, stop: "Drafting failed; nothing was written. Run /ds:take-action resume to retry." Otherwise:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" triaged
```

If no card has `poVerdict` `approved`, say "No PO-approved cards without a Jira issue. Counts: <counts>." Then set the stage to `applying` and `done` (commands in Step 8) and end.

## Step 5: Build the review page

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_review.py" --run "<RUN>" --workspace "<WS>" --mode take-action
```

It writes `proposals.json` and `review.html` and sets the stage to `review`. On failure, show the error and stop ("run /ds:take-action resume").

## Step 6: Review server

6.1 If `<RUN>/server.pid` exists, stop the old server:

```bash
PID="$(cat "<RUN>/server.pid" 2>/dev/null)"; if [ -n "$PID" ] && { [ ! -e "<RUN>/server.stopped" ] || [ "<RUN>/server.pid" -nt "<RUN>/server.stopped" ]; } && ps -p "$PID" -o command= 2>/dev/null | grep -q review_server.py; then kill -TERM "$PID"; fi; true
```

This only stops the review server: it is skipped when `<RUN>/server.stopped` exists and is newer than `<RUN>/server.pid` (the server already exited, so the pid may belong to another program), and it only kills when `ps -p PID -o command=` contains `review_server.py`.

6.2 Start the server with the Bash tool and `run_in_background: true`:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/review_server.py" --run "<RUN>" --port 0
```

Read the URL from the background task's output file `<OUT>`:

```bash
for i in $(seq 1 20); do grep -m1 '^DS_REVIEW_URL=' "<OUT>" && break; sleep 0.5; done
```

`<URL>` is the text after `DS_REVIEW_URL=`. If no line appears within 10 seconds, show `<OUT>`, stop the server (Step 9.2), and stop: "The review server didn't start. Run /ds:take-action resume."

6.3 Wait, with:

"Review page: <URL> (Tasks tab: <n> Jira Task drafts, each shown beside the PO's comment).
1. Approve, Edit or Reject each draft. Items you leave pending are not created.
2. Press **Submit**.
3. Reply `done` here.
If the page can't reach the server, press **Copy decisions** and paste the JSON here. Reply `cancel` to stop without creating anything."

## Step 7: After the user replies

- `cancel`: Step 9.2, then "Stopped. Nothing was created. /ds:take-action resume reopens the page." End.
- **Pasted JSON**: its `runId` must equal `runId` in `<RUN>/proposals.json`, and it must have a `decisions` object. If it's valid, write it to `<RUN>/decisions.json` with the Write tool and continue as for `done`. Otherwise say what's wrong and wait.
- `done`:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/apply_plan.py" next --run "<RUN>" --limit 1
```

  - Exit 1: show the error and stop ("Run /ds:take-action resume after fixing it").
  - Exit 2 (`FreshnessError`): if `kill -0 "$(cat "<RUN>/server.pid")" 2>/dev/null` fails, restart the server (6.2). Wait, with: "I don't see a submission for this page yet. Press Submit on <URL> (or paste the Copy decisions JSON), then reply `done`."
  - `[]`: nothing approved. Set the stage to `applying` then `done` (Step 8 commands) and go to Step 9.
  - A step: Step 8.

## Step 8: Apply

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" applying
```

Start one Agent with `subagent_type: "ds:apply-agent"`, description "Create approved Jira Tasks":

```
## Context
- Plugin root: <ROOT>
- Workspace: <WS>
- Run folder: <RUN>
- Config: <WS>/.ds/config.json
- Mode: take-action
- Connections: trello=ok jira=ok pencil=<ok if config verified.pencil is true, else missing>
- Jira site: <JIRA_SITE>
## Files to read
1. <WS>/.ds/config.json
2. <RUN>/proposals.json
3. <RUN>/decisions.json
4. <RUN>/applied.log (if it exists)
```

For each approved draft, apply-agent checks JQL for label `trello-<idShort>` (and reuses an issue it finds), then creates the Jira Task, uploads the images, adds the Trello web link, attaches the Jira URL to the card and moves the card to JIRA IN PROGRESS.

**Relay apply-agent's final report to the user verbatim.** Then:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/apply_plan.py" next --run "<RUN>" --limit 1
```

- `[]`:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" done
```

- Anything else: leave the stage at `applying`, and say: "Apply stopped at a failed step. Fix the cause, then run /ds:take-action resume. It continues from that step and never repeats a finished one."

## Step 9: Summary and shutdown

9.1

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/apply_plan.py" summary --run "<RUN>"
```

9.2

```bash
PID="$(cat "<RUN>/server.pid" 2>/dev/null)"; if [ -n "$PID" ] && { [ ! -e "<RUN>/server.stopped" ] || [ "<RUN>/server.pid" -nt "<RUN>/server.stopped" ]; } && ps -p "$PID" -o command= 2>/dev/null | grep -q review_server.py; then kill -TERM "$PID"; fi; true
```

This only stops the review server: it is skipped when `<RUN>/server.stopped` exists and is newer than `<RUN>/server.pid` (the server already exited, so the pid may belong to another program), and it only kills when `ps -p PID -o command=` contains `review_server.py`.

9.3 End with:

```
/ds:take-action: run <runId> (<done | stopped at a failed step>)
Jira Tasks: ok <n> · skipped <n> · skipped as stale <n> · failed <n> (steps)
Cards waiting on the PO: <changes_requested and question cards as "#idShort title (verdict)", or "none">
Run folder: <RUN>
```
