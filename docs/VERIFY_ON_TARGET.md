# Verify on the target device

Run these checks once on the device that has the project repos and connections, before
the first live `/ds:status`. Run them again after updating Claude Code, the Trello MCP
version or the pen.dev extension. Don't run them on the device the plugin is written on.

Each check lists its steps and the expected result. Write what you saw in the results
table at the end. A failed check names what to change before going live.

Placeholders: `<clone>` is a local clone of this repo (used to run the scripts by hand),
`<test-ws>` is the test workspace folder, `<run>` is a run folder such as
`<test-ws>/runs/2026-12-16-1430`.

## 0. Prerequisites

| Step | Expected |
|---|---|
| `claude --version`, then `/status` inside Claude Code | Signed in with a claude.ai account |
| `python3 --version` | 3.9 or newer |
| `npx --version` | Prints a version |
| `test -n "$TRELLO_API_KEY" && test -n "$TRELLO_TOKEN" && echo set` | `set` |
| `code --list-extensions --show-versions \| grep -i pen` | The pen.dev extension and its version (these checks were written for 0.6.68) |
| `/plugin marketplace add kai-exnodes/sb-daily-skills`, `/plugin install ds@ds`, restart | Typing `/ds:` lists `/ds:init`, `/ds:status`, `/ds:take-action` |
| `git clone https://github.com/kai-exnodes/sb-daily-skills.git <clone>` then `cd <clone> && python3 -m unittest discover -s tests -v` | All tests `OK` |

## 1. Sandbox setup

1. **Test board.** In Trello, open the real board → menu → **Copy board**, keep cards,
   name it `SALON V1 – ds test`. Add your own account as a member.
2. **Sandbox Jira project.** Create a project (for example key `DSTEST`) with `Bug` and
   `Task` issue types and the same priority scheme as the real project. Under
   **Releases**, create the version `0.0.1-ds-test`.
3. **Test workspace.** `mkdir -p <test-ws> && cd <test-ws> && claude`, then `/ds:init`.
   Use the test board URL and `DSTEST`. For the PO, use **your own** Trello username, so
   you can write "approved" comments in check 9.

Expected: `/ds:init` ends with a summary, `.ds/config.json` exists, `verified.trello`
and `verified.jira` are `true`, and `knowledge/INDEX.md` exists.

## 2. Bundled Trello MCP tool names (`mcp__plugin_ds_trello__*`)

1. In `<test-ws>`, run `/mcp`. Find the Trello server that comes from the `ds` plugin and
   check it is **connected**. Open it and look at its tools.
2. Ask Claude: "List the exact names of every tool you have whose name contains `trello`."
3. Run `/agents`, open `apply-agent` from the `ds` plugin, and look at its tools.

Expected: the names are `mcp__plugin_ds_trello__<tool>`, including
`mcp__plugin_ds_trello__get_card`, `…get_card_comments`, `…get_cards_by_list_id`,
`…download_attachment`, `…add_comment`, `…move_card`, `…update_card_custom_field` and
`…attach_file_to_card`. `apply-agent` shows those tools and no unknown-tool warnings.

If the prefix is different: the agents silently lose their Trello tools. Replace
`mcp__plugin_ds_trello__` in every `agents/*.md` `tools:` line and in
`tests/test_plugin_structure.py`, release, and reinstall before going live.

## 3. `${CLAUDE_PLUGIN_ROOT}` in skills and agents

**3a. Skills.** In an empty scratch folder, start `claude` and run `/ds:init`. Watch the
first Bash command (the location check).

Expected: the command is `python3 "/…/scripts/ds_common.py" …` with a real absolute path
(the plugin's install folder), and it runs. Cancel at the first question. If the command
contains the literal text `${CLAUDE_PLUGIN_ROOT}` and fails, stop: the skills can't find
the scripts on this device.

**3b. Agents.** This shows whether the variable expands inside agent files. `ds` agents
don't rely on it (they get `Plugin root:` in their context block), so either result is
fine; record which one you get.

1. Disable the installed plugin so the probe copy doesn't clash: `claude plugin disable ds@ds`.
2. Make a throwaway copy with a probe agent:
   ```
   git clone https://github.com/kai-exnodes/sb-daily-skills.git "$TMPDIR/ds-probe"
   cat > "$TMPDIR/ds-probe/agents/zz-probe.md" <<'EOF'
   ---
   name: zz-probe
   description: Probe that reports the plugin root text it was given.
   model: inherit
   tools: Read
   ---
   Reply with exactly this line, unchanged: ROOT=${CLAUDE_PLUGIN_ROOT}
   EOF
   python3 - "$TMPDIR/ds-probe/.claude-plugin/plugin.json" <<'EOF'
   import json, sys
   path = sys.argv[1]
   data = json.load(open(path))
   data["agents"].append("./agents/zz-probe.md")
   json.dump(data, open(path, "w"), indent=2)
   EOF
   cd "$TMPDIR" && claude --plugin-dir "$TMPDIR/ds-probe"
   ```
3. Ask: "Run the zz-probe agent from the ds plugin and show me its reply verbatim."
4. Clean up: quit, `rm -rf "$TMPDIR/ds-probe"`, `claude plugin enable ds@ds`.

Expected: `ROOT=/absolute/path` (expands) or `ROOT=${CLAUDE_PLUGIN_ROOT}` (doesn't).

**3c.** During check 8, open the transcript of any agent that runs scripts (for example
`task-triage-agent`). Expected: its Bash commands use the absolute path from the
`Plugin root:` line of its context block, never `${CLAUDE_PLUGIN_ROOT}`.

## 4. Same-message parallel agents

1. In a scratch folder, start `claude` and ask: "In a single message, start two
   general-purpose agents at the same time. Each one runs `date +%s; sleep 30; date +%s`
   with Bash and returns the output. Then show me both outputs."
2. Compare the two start timestamps.

Expected (parallel): the start times are within a few seconds of each other, and the
whole thing takes about 30–40 seconds. If the second agent starts about 30 seconds after
the first, agents run one after another on this device: `ds` still works (triage just
takes longer). Record which.

During check 8, confirm that `/ds:status` starts `task-triage-agent` and
`bug-triage-agent` in the same message.

## 5. Jira `fixVersions` value shape

1. In `<test-ws>`, read `jira.cloudId` from `.ds/config.json`.
2. Ask Claude: "Use `mcp__claude_ai_Atlassian_MCP__createJiraIssue` with cloudId
   `<cloudId>`, project `DSTEST`, issue type `Task`, summary `ds verify fixVersions`,
   and `fields` = `{"fixVersions": [{"name": "0.0.1-ds-test"}]}`. Then read it back with
   `getJiraIssue` and show me the `fixVersions` field exactly."
3. If that is rejected, repeat with `[{"id": "<version id>"}]`, taking the id from
   `getJiraProjectVersions` (through `executeRead`).
4. If `.ds/config.json` has `jira.buildVersionField.kind` = `custom`, repeat with
   `{"<field id>": "0.0.1-ds-test"}` and note the shape that works.
5. Delete the test issue in the Jira web UI (`ds` has no delete tool).

Expected: the issue is created and read back with `fixVersions` holding one entry named
`0.0.1-ds-test`. Record the shape that worked and compare it with the Jira create step in
`agents/apply-agent.md`. If they differ, fix `apply-agent.md` before going live.

## 6. Pencil `Export` with an absolute path (extension 0.6.68)

1. Check the extension version (check 0). These steps were written for 0.6.68.
2. Make two blank files:
   ```
   mkdir -p "$HOME/ds-verify/ui"
   python3 <clone>/scripts/pen_inventory.py new-blank "$HOME/ds-verify/check.pen"
   python3 <clone>/scripts/pen_inventory.py new-blank "$HOME/ds-verify/other.pen"
   code "$HOME/ds-verify/check.pen"
   ```
   The first time a `.pen` file opens, pen.dev adds a `pencil` server to `~/.claude.json`
   and an `mcp__pencil` allow rule to `~/.claude/settings.json`. Restart Claude Code.
3. In `<test-ws>`, ask: "Call `mcp__pencil__get_app_state` and tell me the path of the
   open, focused document." Expected: exactly `$HOME/ds-verify/check.pen`, as an
   absolute path.
4. Focus `other.pen` in VS Code (`code "$HOME/ds-verify/other.pen"`), ask again. Expected:
   it now reports `other.pen`. This is why `ds` checks the focused file before drawing.
   Focus `check.pen` again.
5. Ask: "Read Pencil's guide with `mcp__pencil__read_skill`. In the open document draw one
   390×844 frame named `#0 verify` containing the text `hello`. Export that frame as PNG to
   the absolute path `<your home>/ds-verify/ui/0.png`."
6. `ls -l "$HOME/ds-verify/ui/0.png" && file "$HOME/ds-verify/ui/0.png"`

Expected: a non-empty file, `PNG image data`, at exactly that absolute path. If it is
missing, find where it went (`find "$HOME" -maxdepth 4 -name 0.png -newer "$HOME/ds-verify/check.pen"`)
and record it: `design-agent` must then be changed to export there and move the file.

Keep `$HOME/ds-verify/ui/0.png` for check 7; delete `$HOME/ds-verify` afterwards.

## 7. `attach_file_to_card` with a `file://` URL

1. On the test board, create a card `ds verify attach` in TASKS. Note its number `N`
   (card menu → Share shows `#N`).
2. Get its id: `cd <test-ws> && python3 <clone>/scripts/trello_rest.py lookup --workspace . --short N`
   and copy `"id"`.
3. Ask: "Call `mcp__plugin_ds_trello__attach_file_to_card` for card `<id>` with the file
   URL `file://<your home>/ds-verify/ui/0.png` and the name `0.png`."
4. Open the card in Trello.

Expected: the card shows `0.png` as an uploaded image attachment with a preview, not a
link to a `file://` address. If that fails, try a plain absolute path
(`<your home>/ds-verify/ui/0.png`) and record which form works; compare with the
`trello_attach_png` step in `agents/apply-agent.md`. If neither works, reject UI items on
the review page until it is fixed. Archive the test card afterwards.

## 8. End-to-end dry run on the test board copy

1. In `<test-ws>`, run `/ds:status --dry-run`. It warns first that bug triage still posts
   the "Being checked" comment.
2. Watch the run:
   - the preflight table shows trello, jira and pencil;
   - knowledge refresh, then the snapshot (`<run>/board.json`, images in `<run>/assets/`);
   - both triage agents start in the same message (check 4);
   - the design step asks you to open `<run>/drafts.pen`; open it, confirm, and see the
     frames and `<run>/ui/<idShort>.png` files appear;
   - planning, then a `DS_REVIEW_URL=http://127.0.0.1:<port>/` line.
3. `ls <run>` shows `state.json board.json assets triage-tasks.json triage-bugs.json
   design.json plan.json proposals.json review.html`, and `cat <run>/state.json` shows
   stage `review`.
4. On the test board, the only new comments are `🔍 Being checked: <date>. Summary to follow.`
   on undone bug cards. No card moved, no field changed. In Jira, no new issue.
5. Open the review page. Expected: tabs Tasks · Bugs · Priorities · Release; the snapshot
   time; UI PNGs inline; an empty "What to ask the reporter" box can't be approved.
6. Reply `stop`. Expected: the server stops (`<run>/server.stopped` exists), no
   `decisions.json`, and `state.json` still shows stage `review`.
7. Run `/ds:status resume`. Expected: "Resuming run <runId> from stage review" and a new
   `DS_REVIEW_URL=` line. **Reject every item**, press **Submit**, and type `done`.
   Expected: `<run>/decisions.json` exists; apply does nothing;
   `python3 <clone>/scripts/apply_plan.py summary --run <run>` prints all zeros; the run
   ends at stage `done`; Trello and Jira are unchanged.
8. Run `/ds:status --dry-run` again on the same day. Expected: no second "Being checked" comment
   on the cards that already have one.

## 9. Crash-and-resume idempotency

On the test board and the sandbox project only.

1. Run `/ds:status`. On the review page approve a small set covering every action type:
   one task comment, one "ask the reporter", one UI attachment, one Jira bug, one
   priority change on a card with a linked Jira issue, and one release line. Submit,
   type `done`.
2. In another terminal: `tail -f <run>/applied.log`.
3. Each time a new line appears, interrupt Claude Code (Esc, or quit it), start `claude`
   again in `<test-ws>` and run `/ds:status resume`. Repeat until the run reaches `done`.
4. At least once, interrupt **between a write and its log line**: stop Claude as soon as
   the comment (or Jira issue) appears, before `applied.log` gets the line. Then resume.

Expected:
- `python3 <clone>/scripts/apply_plan.py next --run <run>` prints `[]`, and the latest
  record for every step in `applied.log` is `ok`, `skipped` or `skipped_stale`.
- Trello: each approved comment appears **once**, with its `🤖 ds:` marker; one PNG
  attachment; one Jira link attachment; the bug card moved once to JIRA IN PROGRESS;
  the Priority field set; the plan card has the release line **once** and every earlier
  line unchanged; the Build Version field set.
- Jira: JQL `labels = "trello-<idShort>"` finds exactly **one** issue, with one remote
  link back to the Trello card and the images attached once.
- After the write-before-log interruption: still no duplicate. If there is one, report
  it: `apply-agent` must re-read the target before writing.

Then `/ds:take-action`:
1. On a TASKS card without a Jira link, comment `Approved, go ahead` (you are the PO in
   the test config).
2. Run `/ds:take-action`, approve the draft, type `done`, and interrupt right after the
   Jira issue is created. Run `/ds:take-action` again and approve again.

Expected: one Jira Task (JQL `labels = "trello-<idShort>"` returns one issue), one Trello
link, and the card in JIRA IN PROGRESS once.

## Results

| # | Check | Result (pass / fail / note) | Date |
|---|---|---|---|
| 0 | Prerequisites | | |
| 1 | Sandbox setup | | |
| 2 | Trello tool names `mcp__plugin_ds_trello__*` | | |
| 3 | `${CLAUDE_PLUGIN_ROOT}` (skills: must expand; agents: record) | | |
| 4 | Same-message parallel agents (record) | | |
| 5 | `fixVersions` shape that works | | |
| 6 | Pencil Export absolute path (extension version) | | |
| 7 | `attach_file_to_card` form that works | | |
| 8 | End-to-end dry run | | |
| 9 | Crash-and-resume, no duplicates | | |

Go live only when 0–3 and 5–9 pass. Check 4 is informational.
