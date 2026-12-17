---
name: status
description: Triage the project's Trello board (task verdicts and impact, bug summaries and repro steps, UI drafts, priorities, release candidates), show one local review page, then apply only what was approved. Run inside a ds project workspace. "/ds:status resume" continues the latest unfinished run; "/ds:status --dry-run" stops after the review page.
argument-hint: "[resume] [--dry-run]"
disable-model-invocation: true
---

# /ds:status

You are the orchestrator of a `/ds:status` run. You run the ds scripts, start the ds agents, start and stop the local review server, and talk to the user. You do **not** judge cards yourself and you do **not** write to Trello or Jira: only `apply-agent` writes, and only the steps the user approved on the review page. The one write outside the review page is `bug-triage-agent`'s `🔍 Being checked` comment (spec D10).

Arguments given: `$ARGUMENTS`

## Rules

1. **No Trello or Jira writes from this session.** Never call `add_comment`, `move_card`, `update_card_custom_field`, `attach_file_to_card`, `createJiraIssue`, `editJiraIssue`, `executeWrite` or `executeDestructive` yourself.
2. **Never call `mcp__plugin_ds_trello__set_active_board` or `mcp__plugin_ds_trello__set_active_workspace`.** They change the board for every project. Always pass `boardId` explicitly.
3. **Secrets.** Never print, echo or write `TRELLO_API_KEY` or `TRELLO_TOKEN`. Only test whether they are set.
4. **Facts only to agents.** Every agent prompt is exactly the Context block shown in its step, with real values filled in. Don't add behavior instructions, opinions or extra rules to agent prompts.
5. **Placeholders.** `<WS>` is the absolute workspace path, `<ROOT>` the absolute plugin root, `<RUN>` the absolute run folder, `<runId>` the run folder's name. Put the literal values into every command, because shell variables do not carry over between Bash calls.
6. **State.** Every stage is recorded with `run_state.py`. Stage names: `created`, `snapshot`, `triaged`, `designed`, `planned`, `review`, `applying`, `done`.
7. **Agent failures.** If an agent errors, or its output file is missing or isn't valid JSON, start that agent once more with the same prompt. If it fails again, continue without it and tell the user which part of the review page will be empty (spec §11).
8. **Waiting for the user.** When a step says "wait", end your turn with the message shown and continue when the user replies.

## Step 0: Arguments

Split `$ARGUMENTS` on spaces:

| Word | Meaning |
|---|---|
| `resume` | Continue the latest unfinished `/ds:status` run (Step 2, resume branch) |
| `--dry-run` | Dry run: stop after printing the review URL. A dry run **never starts apply-agent** and never runs Step 10 or 11 |
| (empty) | New full run |

Any other word: reply `Usage: /ds:status [resume] [--dry-run]` and stop. `resume --dry-run` is allowed: it resumes and stops at the review page.

## Step 1: Preflight

**1.1 Workspace and plugin root.** Run:

```bash
pwd
echo "${CLAUDE_PLUGIN_ROOT}"
```

The first line is `<WS>` and the second is `<ROOT>`. If the second line is empty, stop: "The ds plugin root is not available. Reinstall the plugin with /plugin install ds@ds."

**1.2 Not the plugin repo.**

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ds_common.py" is-plugin-repo "<WS>"
```

If it exits 0, stop: "This folder is the ds plugin repo, not a project workspace. cd to your project workspace and run /ds:status there."

**1.3 Config.**

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ds_common.py" validate --workspace "<WS>"
```

- If `<WS>/.ds/config.json` does not exist, stop: "No ds config in <WS>. Run /ds:init here first."
- If it exits 1, show every printed error line and stop: "The config is incomplete. Fix it with /ds:init (choose 'update some fields')."
- If it prints `OK`, read `<WS>/.ds/config.json` with the Read tool. Keep these values: `trello.boardId`, `trello.lists.*.id` and `.name`, `jira.cloudId`, `jira.projectKey`.

**1.4 Connections.** One read call each. Never a write. If `mcp__plugin_ds_trello__get_lists`, `mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources` or `mcp__pencil__get_app_state` is deferred, load it with ToolSearch (`select:<tool name>`) first. Mark a connection `missing` only after the tool is loaded and the call fails.

- **Trello** is `ok` only if all three pass:
  1. `[ -n "$TRELLO_API_KEY" ] && [ -n "$TRELLO_TOKEN" ] && echo set || echo missing` prints `set`.
  2. `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trello_rest.py" board-info --board "<trello.boardId>" > /dev/null` exits 0. Stdout is thrown away. If it fails, keep the stderr message for the warning.
  3. `mcp__plugin_ds_trello__get_lists` with `boardId: "<trello.boardId>"` returns lists. If the tool isn't available, or errors, Trello is `missing`.
- **Jira:** call `mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources`. It is `ok` if one returned resource has `id` equal to `jira.cloudId`. Keep that resource's `url`, without a trailing slash, as `<JIRA_SITE>`. If the tool isn't available, Jira is `missing`, and add the note: "The Atlassian connector loads only when Claude Code is signed in with a claude.ai account." If resources come back but none matches, Jira is `missing`, with the note: "None of your Atlassian sites has cloudId <jira.cloudId>. Re-run /ds:init to update the Jira project."
- **Pencil:** call `mcp__pencil__get_app_state`. It is `ok` if it returns without an error. If the tool isn't available, or errors, Pencil is `missing`.

**1.5 Preflight table.** Show this table with the real statuses, and keep only the Effect text of the rows that are `missing`:

| Connection | Status | Effect when missing |
|---|---|---|
| Trello | ok / missing | **Stop**: nothing to work on |
| Jira | ok / missing | Continue. Jira actions on the review page are disabled ("Jira not connected"). Linked Jira status is not used as evidence |
| Pencil | ok / missing | Continue. No UI drafts; those cards are marked "UI needed, not drafted" |

For each missing connection, add its setup hint:
- Trello: "Set TRELLO_API_KEY and TRELLO_TOKEN in your shell (https://trello.com/power-ups/admin), restart Claude Code, and check that `trello` is connected in /mcp."
- Jira: "Connect the Atlassian connector at claude.ai/customize/connectors."
- Pencil: "Open a .pen file in VS Code with the pen.dev extension. This adds a `pencil` server to ~/.claude.json and an mcp__pencil allow rule to ~/.claude/settings.json."

If Trello is `missing`, stop here.

**1.6 Record what is connected.** Fill in `ok` or `missing` for each connection:

```bash
python3 - "${CLAUDE_PLUGIN_ROOT}/scripts" "<WS>" <trello ok|missing> <jira ok|missing> <pencil ok|missing> <<'PY'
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

`render_review.py` reads `"verified"` to decide whether Jira actions are enabled, so this must run before Step 8.

The `Connections:` line used in every Context block below is `trello=ok jira=<ok|missing> pencil=<ok|missing>`.

## Step 2: Run folder

**New run** (no `resume`):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" new --workspace "<WS>" --mode status
```

The printed path is `<RUN>`, and its last folder name is `<runId>`. The stage is now `created`. Go to Step 3.

**Resume** (`resume` given):

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" latest --workspace "<WS>" --mode status
```

If it exits 1, stop: "There is no unfinished /ds:status run. Start a new one with /ds:status." Otherwise the printed path is `<RUN>`. Read `<RUN>/state.json` and continue from its `stage`:

| Stage in state.json | Continue at |
|---|---|
| `created` | Step 3 |
| `snapshot` | Step 5 (reuses `board.json`) |
| `triaged` | Step 6 |
| `designed` | Step 7 |
| `planned` | Step 8 |
| `review` | Step 9 (restarts the review server; decisions saved in the browser survive) |
| `applying` | Step 11 (apply-agent continues after the last step recorded in `applied.log`) |

Tell the user: "Resuming run <runId> from stage <stage>."

## Step 3: Refresh knowledge

The mode is `refresh` if `<WS>/knowledge/.sources.json` exists, otherwise `build`. Start one Agent with `subagent_type: "ds:knowledge-agent"`, description "Refresh ds knowledge", and this prompt:

```
## Context
- Plugin root: <ROOT>
- Workspace: <WS>
- Run folder: <RUN>
- Config: <WS>/.ds/config.json
- Mode: <refresh|build>
- Connections: trello=ok jira=<ok|missing> pencil=<ok|missing>
## Files to read
1. <WS>/.ds/config.json
2. <WS>/knowledge/INDEX.md
3. <WS>/knowledge/.sources.json
```

If it fails twice, warn "Knowledge refresh failed; triage uses the existing knowledge base" and continue. Show the agent's one-line result (for example "2 modules updated").

## Step 4: Snapshot

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trello_rest.py" snapshot --workspace "<WS>" --run "<RUN>"
```

It prints `{"cards": N, "images": M, "warnings": [...]}`. If it exits non-zero, show its error message, and stop: "Snapshot failed. Fix the cause and run /ds:status resume." Otherwise:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" snapshot
```

Tell the user: "Snapshot: N cards, M images." and list each `warnings` entry (images that couldn't be downloaded), if any.

## Step 5: Triage (two agents in parallel)

If this is a dry run, first tell the user: "Dry run: nothing is applied, but bug-triage-agent still posts the '🔍 Being checked' comment on bugs that haven't had one in 7 days."

Start **both agents in ONE message**, as two Agent tool calls side by side. If the platform runs them one after the other, that is fine: each writes its own file.

Agent 1: `subagent_type: "ds:task-triage-agent"`, description "Triage TASKS cards":

```
## Context
- Plugin root: <ROOT>
- Workspace: <WS>
- Run folder: <RUN>
- Config: <WS>/.ds/config.json
- Mode: triage
- Connections: trello=ok jira=<ok|missing> pencil=<ok|missing>
## Files to read
1. <RUN>/board.json
2. <WS>/.ds/config.json
3. <WS>/knowledge/INDEX.md
4. <WS>/knowledge/screens.md
```

Agent 2: `subagent_type: "ds:bug-triage-agent"`, description "Triage BUGS cards": the same Context block, word for word.

When both return, check each output:

```bash
python3 -c 'import json,sys; d=json.load(open(sys.argv[1],encoding="utf-8")); print(len(d["cards"]), "cards")' "<RUN>/triage-tasks.json"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1],encoding="utf-8")); print(len(d["cards"]), "cards")' "<RUN>/triage-bugs.json"
```

A check that fails means that agent failed: rerun only that agent once (Rule 7). If it fails again, tell the user "The Tasks tab will be empty" or "The Bugs tab will be empty" and continue. Then:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" triaged
```

## Step 6: Design

Count the design briefs:

```bash
python3 -c 'import json,sys; d=json.load(open(sys.argv[1],encoding="utf-8")); print(sum(1 for c in d.get("cards",[]) if c.get("uiNeeded") and c.get("designBrief")))' "<RUN>/triage-tasks.json"
```

(If `triage-tasks.json` is missing, the count is 0.)

**Skip the design** when Pencil is `missing` (reason `Pencil not connected`) or the count is 0 (reason `No UI briefs`). To skip, write `<RUN>/design.json` with the Write tool:

```json
{"status": "skipped", "reason": "<reason>", "frames": []}
```

then set the stage (below) and go to Step 7.

**Otherwise:**

6.1 Create the working file, unless `<RUN>/drafts.pen` already exists (on resume, reuse it, because it may already hold frames):

```bash
test -f "<RUN>/drafts.pen" || python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pen_inventory.py" new-blank "<RUN>/drafts.pen"
python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "<RUN>/drafts.pen"
```

The second line prints `<PEN>`, the real absolute path.

6.2 Wait. Send: "N cards need UI drafts. Open this file in VS Code with the pen.dev extension and keep its tab focused: `<PEN>`. Reply `opened` when it's open, or `skip` to go on without UI drafts."

6.3 If the user replies `skip`, skip the design with reason `Skipped by user`.

6.4 If the user replies `opened`, run the **file identity check**. Pencil silently falls back to the last-focused `.pen` file, so this check is required. Call `mcp__pencil__get_app_state` and find the path of the open, focused document in its result. Resolve that path with `python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "<reported path>"`. It must equal `<PEN>`.
- If it doesn't match, or no document is open: wait, with "Pencil reports `<reported path or 'no open file'>` as the focused file, not `<PEN>`. Click the drafts.pen tab in VS Code and reply `opened`, or `skip`." Check once more. A second mismatch skips the design with reason `drafts.pen was not the focused Pencil document`.

6.5 After the check passes, start one Agent with `subagent_type: "ds:design-agent"`, description "Draft UI in Pencil":

```
## Context
- Plugin root: <ROOT>
- Workspace: <WS>
- Run folder: <RUN>
- Config: <WS>/.ds/config.json
- Mode: draft
- Connections: trello=ok jira=<ok|missing> pencil=ok
- Pencil file: <PEN>
- UI folder: <RUN>/ui
## Files to read
1. <RUN>/triage-tasks.json
2. <WS>/knowledge/screens.md
3. <WS>/.ds/config.json
```

Check `<RUN>/design.json` is valid JSON with a `status` key (same `python3 -c` check pattern as Step 5, printing `d["status"]`). If the agent fails twice, skip the design with reason `Design agent failed`.

6.6 Pencil `Export` names each PNG after its node id (`ui/<nodeId>.png`), and design-agent has no shell to rename files. Give every exported PNG its card's name, `ui/<idShort>.png` (the contract and spec §6.4 name), and update `design.json` to match. Later runs and `/ds:take-action` find approved UI images by that name. The command is safe to repeat on resume:

```bash
python3 - "${CLAUDE_PLUGIN_ROOT}/scripts" "<RUN>" <<'PY'
from __future__ import annotations
import os, sys
sys.path.insert(0, sys.argv[1])
import ds_common
run = sys.argv[2]
path = os.path.join(run, "design.json")
design = ds_common.read_json(path)
skipped = []
for frame in design.get("frames") or []:
    try:
        want = "ui/%d.png" % int(frame["idShort"])
    except (KeyError, TypeError, ValueError):
        skipped.append(frame.get("idShort"))
        continue
    src = os.path.join(run, frame.get("png") or want)
    dst = os.path.join(run, want)
    if os.path.isfile(src) and os.path.realpath(src) != os.path.realpath(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        os.replace(src, dst)
    if os.path.isfile(dst):
        frame["png"] = want
ds_common.write_json_atomic(path, design)
print(len(design.get("frames") or []), "frames:", [f.get("png") for f in design.get("frames") or []])
if skipped:
    print("SKIPPED frames with a missing or non-integer idShort:", skipped)
PY
```

If the command prints a `SKIPPED` line, tell the user which frames were skipped (missing or non-integer `idShort`) and that their PNGs keep the exported name.

When design-agent drew frames, tell the user: "UI drafts are in `<PEN>`. Save that file in VS Code now (Cmd+S / Ctrl+S): apply copies the saved file to the Pencil repo."

Then, in every branch:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" designed
```

## Step 7: Plan

Start one Agent with `subagent_type: "ds:planning-agent"`, description "Plan priorities and releases":

```
## Context
- Plugin root: <ROOT>
- Workspace: <WS>
- Run folder: <RUN>
- Config: <WS>/.ds/config.json
- Mode: plan
- Connections: trello=ok jira=<ok|missing> pencil=<ok|missing>
## Files to read
1. <RUN>/board.json
2. <RUN>/triage-tasks.json
3. <RUN>/triage-bugs.json
4. <RUN>/design.json
5. <WS>/.ds/config.json
6. <WS>/knowledge/INDEX.md
```

Check `<RUN>/plan.json` is valid JSON (print `len(d["priorities"]), len(d["release"])`). If it fails twice, tell the user "The Priorities and Release tabs will be empty" and continue. Then:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" planned
```

## Step 8: Build the review page

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_review.py" --run "<RUN>" --workspace "<WS>" --mode status
```

This writes `proposals.json` and `review.html` and sets the stage to `review` by itself. If it exits non-zero, show the error and stop: "Building the review page failed. Fix the cause and run /ds:status resume."

## Step 9: Start the review server

9.1 If `<RUN>/server.pid` exists, stop any old server first:

```bash
PID="$(cat "<RUN>/server.pid" 2>/dev/null)"; if [ -n "$PID" ] && { [ ! -e "<RUN>/server.stopped" ] || [ "<RUN>/server.pid" -nt "<RUN>/server.stopped" ]; } && ps -p "$PID" -o command= 2>/dev/null | grep -q review_server.py; then kill -TERM "$PID"; fi; true
```

This only stops the review server: it is skipped when `<RUN>/server.stopped` exists and is newer than `<RUN>/server.pid` (the server already exited, so the pid may belong to another program), and it only kills when `ps -p PID -o command=` contains `review_server.py`.

9.2 Start the server with the Bash tool and `run_in_background: true`:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/review_server.py" --run "<RUN>" --port 0
```

The tool result names the background task's output file, `<OUT>`. Wait for the URL:

```bash
for i in $(seq 1 20); do grep -m1 '^DS_REVIEW_URL=' "<OUT>" && break; sleep 0.5; done
```

`<URL>` is the text after `DS_REVIEW_URL=`. If no line appears within 10 seconds, show the contents of `<OUT>`, stop the server (Step 12.2), and stop: "The review server didn't start. Run /ds:status resume to try again."

9.3 **Dry run:** send the message below and end the run here. A dry run never starts apply-agent and never runs Steps 10 and 11.

"Dry run complete. Review page: <URL> (snapshot from <board.json takenAt>). Nothing will be applied. The run stays at stage `review`: `/ds:status resume` can apply it later. Reply `stop` when you're finished looking, and I'll shut the page down."

When the user replies `stop`, do Step 12.2 only.

9.4 **Normal run:** wait, with:

"Review page: <URL>
1. Open it, then Approve, Edit or Reject each item. Items you leave pending are not applied.
2. Press **Submit**.
3. Reply `done` here.
If the page can't reach the server, press **Copy decisions** and paste the JSON here instead. Reply `cancel` to stop without applying anything."

## Step 10: After the user replies

- `cancel`: do Step 12.2, then say "Stopped. Nothing was applied. The run stays at `review`; /ds:status resume reopens the page." End.
- **Pasted JSON**: parse it. It must have `runId` equal to `runId` in `<RUN>/proposals.json`, and a `decisions` object. If not, say what's wrong and wait again. If it's valid, write it to `<RUN>/decisions.json` with the Write tool, then continue as for `done`.
- `done`: run

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/apply_plan.py" next --run "<RUN>" --limit 1
```

  - **Exit 1**: show the error and stop: "The decisions can't be applied: <error>. Run /ds:status resume after fixing it."
  - **Exit 2** (`FreshnessError`: `decisions.json` is missing, older than `proposals.json`, or from another run): check the server is alive with `kill -0 "$(cat "<RUN>/server.pid")" 2>/dev/null && echo alive`. If it isn't, restart it (Step 9.2) and use the new URL. Then wait, with: "I don't see a submission for this page yet. Press Submit on <URL> (or paste the Copy decisions JSON), then reply `done`."
  - **Prints `[]`**: nothing was approved. Set the stage to `applying` and then to `done` (the `applying` and `done` stage commands are in Step 11) and go to Step 12.
  - **Prints a step**: go to Step 11.

## Step 11: Apply

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" applying
```

Start one Agent with `subagent_type: "ds:apply-agent"`, description "Apply approved decisions":

```
## Context
- Plugin root: <ROOT>
- Workspace: <WS>
- Run folder: <RUN>
- Config: <WS>/.ds/config.json
- Mode: status
- Connections: trello=ok jira=<ok|missing> pencil=<ok|missing>
- Jira site: <JIRA_SITE, or none when Jira is missing>
## Files to read
1. <WS>/.ds/config.json
2. <RUN>/proposals.json
3. <RUN>/decisions.json
4. <RUN>/applied.log (if it exists)
```

**Relay apply-agent's final report to the user verbatim**, with no summarizing or rewording. Then check whether anything is left:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/apply_plan.py" next --run "<RUN>" --limit 1
```

- `[]`: everything approved is handled:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_state.py" stage --run "<RUN>" done
```

- Anything else (apply stopped at a failure): leave the stage at `applying`, and tell the user: "Apply stopped at a failed step. Fix the cause, then run /ds:status resume. It continues from that step and never repeats a finished one."

## Step 12: Summary and shutdown

12.1 Counts for the whole run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/apply_plan.py" summary --run "<RUN>"
```

12.2 Stop the review server:

```bash
PID="$(cat "<RUN>/server.pid" 2>/dev/null)"; if [ -n "$PID" ] && { [ ! -e "<RUN>/server.stopped" ] || [ "<RUN>/server.pid" -nt "<RUN>/server.stopped" ]; } && ps -p "$PID" -o command= 2>/dev/null | grep -q review_server.py; then kill -TERM "$PID"; fi; true
```

This only stops the review server: it is skipped when `<RUN>/server.stopped` exists and is newer than `<RUN>/server.pid` (the server already exited, so the pid may belong to another program), and it only kills when `ps -p PID -o command=` contains `review_server.py`.

12.3 End with:

```
/ds:status: run <runId> (<done | stopped at a failed step>)
Applied: ok <n> · skipped <n> · skipped as stale <n> · failed <n>
Run folder: <RUN>
Left for a person: <stale items, rejected plan-card appends and failures from apply-agent's report, or "nothing">
```
