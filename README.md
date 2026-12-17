# ds: daily Trello and Jira work for Claude Code

`ds` is a Claude Code plugin for the person who runs a product's Trello board day to day.
It reads the board, the project's repos and docs, and the linked Jira issues. It judges
what each card needs and drafts comments, Jira issues, UI mockups, priorities and
release-plan lines. Everything is shown on one local review page, and **nothing reaches
Trello or Jira until you approve it there**.

| Skill | What it does |
|---|---|
| `/ds:init` | Records a project's repos, docs, Pencil designs, Product Owner (PO), Trello board and Jira project, then builds the project knowledge base |
| `/ds:status` | Triages the board: task verdicts and impact, bug summaries and reproduction steps, UI drafts, priorities, release candidates. One review page, then applies what you approved |
| `/ds:take-action` | Turns PO-approved Trello cards into Jira Tasks, links them both ways and moves the cards to `JIRA IN PROGRESS` |

Type the skills with the `ds:` prefix. Plain `/init` and `/status` are Claude Code
built-ins and are not affected.

## The skills

### `/ds:init`: set up a project

Run it once per project, inside that project's workspace folder:

```
mkdir -p ~/work/salon-workspace
cd ~/work/salon-workspace
claude
> /ds:init
```

It asks one question at a time and checks each answer straight away:

1. Mobile, FE and BE repo paths (each optional; press enter to skip)
2. Pencil design repo and its main `.pen` file (optional; falls back to `<workspace>/designs/`)
3. Docs repo path (required)
4. Trello board URL (required). It proposes which list is TASKS, BUGS AND PRIORITY,
   JIRA IN PROGRESS, TESTING & COMPLETE, BUILD RELEASE and NOTES for you to confirm, and
   finds the `Priority` and `Build Version` custom fields
5. PO name and Trello username (required; must be a board member)
6. Jira project key (required). It checks the project, the `Bug` and `Task` issue types,
   the priority values and the build-version field
7. The priority table (defaults shown: This Week → Highest 🔴, Next Week → High 🟠,
   This Month → Medium 🟢, Next Month → Low 🟢)

A connection that isn't working doesn't block setup: the answer is saved as unverified
and you are told how to fix it. It then writes `.ds/config.json` and starts
`knowledge-agent`, which builds `knowledge/` from the repos, the docs, the NOTES cards and
the `.pen` files.

Running `/ds:init` again in a folder that already has a config offers: update some
fields, rebuild the knowledge base only, or cancel. It refuses to run inside the plugin
repo itself.

### `/ds:status`: triage the board

```
> /ds:status
> /ds:status resume
> /ds:status --dry-run
```

`--dry-run` stops once the review page is up and never applies anything (bug triage
still posts its "Being checked" comment). `/ds:status resume` can apply that run later.

Stages: preflight → refresh knowledge → snapshot → triage → design → plan → review →
apply → summary.

- **Preflight** checks each connection with a read call. Trello missing stops the run.
  Jira missing disables the Jira actions on the review page. Pencil missing skips UI
  drafts (those cards show "UI needed, not drafted").
- **Refresh knowledge** updates only the module files whose repo changed since the last scan.
- **Snapshot** saves the board once (`board.json`, card images in `assets/`). Every later
  stage reads the snapshot.
- **Triage** runs `task-triage-agent` (TASKS: done / needs action / unclear, with evidence,
  impact, questions and a design brief) and `bug-triage-agent` (BUGS AND PRIORITY:
  summary, steps to reproduce or what's missing, a Jira bug draft).
- **Design** asks you to open `runs/<id>/drafts.pen` in VS Code, checks that exactly that
  file is focused, and has `design-agent` draw one frame per card and export PNGs.
- **Plan** has `planning-agent` recommend one Trello Priority per undone card and list
  release candidates with the exact line to add to the build's plan card.
- **Review** opens the review page (below). **Apply** runs only what you approved.

Every stage is recorded in `runs/<id>/state.json`. If anything stops the run (you close
Claude Code, the review server times out, an apply step fails), `/ds:status resume`
continues the latest unfinished run from where it stopped. Steps already done are never
repeated.

### `/ds:take-action`: PO-approved cards to Jira

```
> /ds:take-action
> /ds:take-action resume
```

For each undone card in TASKS and BUGS AND PRIORITY without a linked Jira issue,
`jira-draft-agent` finds the PO's latest comment (ignoring comments `ds` posted) and
classifies it as approved, changes requested, question, or none. Approved cards get a
Jira Task draft. You review the drafts (with the PO comment beside each). Then
`apply-agent` creates the Task, uploads the images, adds the Trello link to Jira, attaches
the Jira link to the card and moves the card to `JIRA IN PROGRESS`.

It is safe to run again after an interruption: before creating an issue, `apply-agent`
searches Jira for the label `trello-<idShort>` and reuses the issue it finds.

## Requirements on the device that runs `ds`

All of these are per device. None of them travel with the plugin.

| Need | Why | How |
|---|---|---|
| Claude Code, signed in with a **claude.ai account** | The Jira connector only loads with a claude.ai login (not an API key, Bedrock or Vertex) | `claude`, then `/login` |
| **Atlassian connector** connected | Jira reads and writes | claude.ai → Settings → Connectors (claude.ai/customize/connectors) → Atlassian → Connect. Check it shows in `/mcp` |
| **Python 3.9+** | The helper scripts (standard library only, nothing to install) | `python3 --version` |
| **Node.js with `npx`** | Runs the bundled Trello MCP server `@delorenj/mcp-server-trello@1.8.1` | `npx --version` |
| `TRELLO_API_KEY` and `TRELLO_TOKEN` in your shell | Trello access for the MCP server and the scripts | See below |
| **VS Code with the pen.dev extension** | UI drafts (optional; without it, `/ds:status` skips the design step) | Install "Pencil" (pen.dev) from the VS Code marketplace |
| `git` | Knowledge refresh compares each repo's `HEAD` | `git --version` |

### Trello key and token

1. Open https://trello.com/power-ups/admin and create a Power-Up (any name, in a
   workspace you belong to). Open it and generate a new **API key**.
2. On the API key page, follow the **Token** link, allow access, and copy the token.
3. Add both to your shell profile (for zsh, `~/.zshrc`):
   ```
   export TRELLO_API_KEY="your-api-key"
   export TRELLO_TOKEN="your-token"
   ```
4. Open a new terminal, start `claude`, and check that `trello` shows as connected in `/mcp`.

The key and token are only read from the environment. `ds` never writes them to a file
or prints them. Comments that `ds` posts appear under the account that owns the token.

### Pencil (pen.dev)

Opening any `.pen` file in VS Code with the pen.dev extension **automatically adds a
`pencil` MCP server to `~/.claude.json` and an `mcp__pencil` allow rule to
`~/.claude/settings.json`**. `ds` doesn't add these itself. Restart Claude Code after
the first time you open a `.pen` file so the `pencil` tools load.

## Install

```
/plugin marketplace add kai-exnodes/sb-daily-skills
/plugin install ds@ds
```

Restart Claude Code, then check that `/ds:init`, `/ds:status` and `/ds:take-action`
appear when you type `/ds:`. If the GitHub repo is private, the device needs git access
to it first (for example `gh auth login`).

Update later with:

```
/plugin marketplace update ds
```

Before the first live run on a new device, work through
[`docs/VERIFY_ON_TARGET.md`](docs/VERIFY_ON_TARGET.md).

## Workspace model

- **One folder per project** (for example `~/work/salon-workspace/`). Run `/ds:init`
  there, and always start `claude` in that folder for that project.
- This repo holds only the plugin. All project data lives in the workspace:

  ```
  <workspace>/
    .ds/config.json        repos, PO, Trello ids, Jira project, priority table
    knowledge/             INDEX.md, modules/*.md, screens.md, .sources.json
    designs/               Pencil fallback folder when no Pencil repo is given
    runs/<YYYY-MM-DD-HHMM>/
      state.json  board.json  assets/
      triage-tasks.json  triage-bugs.json  design.json  plan.json  jira-drafts.json
      drafts.pen  ui/<idShort>.png
      proposals.json  review.html  decisions.json  applied.log
  ```

- **The config is not portable between machines.** It stores local folder paths. On
  another device, run `/ds:init` there; it rebuilds the knowledge base from that
  device's repos.
- Secrets are never stored in the workspace.

## The review page

1. When triage, design and planning finish, `/ds:status` (or `/ds:take-action`) starts a
   small server on `127.0.0.1` and prints a line like
   `DS_REVIEW_URL=http://127.0.0.1:53817/`. Open it in a browser.
2. Tabs: **Tasks · Bugs · Priorities · Release** (take-action shows only Tasks), grouped
   by module. The page shows when the board snapshot was taken.
3. Each item shows the card link, the verdict and evidence, and the proposed action.
   Choose **Approve**, **Edit** (comment text, Jira summary and description, priority,
   build version, release line, heading) or **Reject**, and add a note if you like.
   "Approve all" works per tab or group. UI drafts show as images. Bugs that can't be
   reproduced have a "What to ask the reporter" box; it can't be approved empty.
4. Choices are kept in the browser until you press **Submit**, which saves
   `decisions.json` in the run folder. If the server isn't reachable, **Copy decisions**
   puts the same JSON on the clipboard to paste into the chat.
5. Type `done` in Claude Code. `apply-agent` then carries out the approved items in
   order: Trello comments, UI attachments, Jira issues and links, priorities, release
   lines. It re-reads each target first and skips anything that changed since the
   snapshot (`skipped_stale`). Then you get a summary of what was pushed, skipped and failed.

The server only serves files from the run folder and stops when the run moves on. A
background server lasts at most 2 hours; `/ds:status resume` restarts it, and your
choices survive in the browser.

## Safety rules

- **Only approved writes.** Every Trello or Jira change goes through the review page.
  Only `apply-agent` has Trello or Jira write tools, and it only runs steps listed by
  `scripts/apply_plan.py` from your submitted decisions. Decisions older than the page,
  or from another run, are refused.
- **Read-only agents can't be hard-locked.** The read-only agents that have Bash
  (`knowledge-agent`, `task-triage-agent`, `planning-agent`, `jira-draft-agent`) could
  technically run the `trello_rest.py` append script, because the Trello env keys are
  inherited. Only their prompts forbid it; tool lists cannot enforce it. Only `apply-agent`
  is meant to write.
- **The one exception:** `bug-triage-agent` posts a fixed
  `🔍 Being checked: <date>. Summary to follow.` comment on bug cards as soon as it starts
  on them, at most once per 7 days per card.
- **Plan cards are append-only.** Release lines are added to a build's plan card in
  BUILD RELEASE; existing text is never changed. `scripts/check_append.py` proves every
  original line is still there, in order, before the description is saved. If it can't,
  nothing is written and the card is reported for a manual edit.
- **Markers.** Every comment `ds` posts starts with `🔍 Being checked` or `🤖 ds:`, so it
  can be told apart from your own comments (which use the same account). PO approval
  detection ignores comments with these markers.
- **No resets or deletes.** No agent can delete Jira data, and the Trello tools that
  change the active board (`set_active_board`, `set_active_workspace`) are never used.
- **Idempotent apply.** Each finished step is written to `applied.log`; a resumed run
  skips it.

## Known limitations

- **Jira tool names are fixed.** The agents' `tools:` lists name the Jira tools with the
  claude.ai Atlassian connector prefix `mcp__claude_ai_Atlassian_MCP__`. If the
  connector shows a different prefix on a device (check `/mcp`), the agents won't get
  their Jira tools. Fix it by changing the prefix in the `tools:` line of each file in
  `agents/` (and in `tests/test_plugin_structure.py`). The prefix saved in
  `.ds/config.json` doesn't change the tool lists.
- Jira only works with a claude.ai login (connectors don't load with API keys, Bedrock
  or Vertex).
- Pencil works in editor-open mode: one `.pen` per run, open and focused in VS Code.
- `ds` needs a person at the keyboard (review page, Pencil). Headless runs
  (`claude -p`) are not supported.
- The review page is local to your machine; it can't be shared with the PO yet.
- `ds` doesn't create new release-plan cards; it stops and asks.
- Jira issues get core fields only: no assignee, sprint or epic.

## Layout

```
.claude-plugin/plugin.json        plugin manifest (name ds)
.claude-plugin/marketplace.json   marketplace "ds", plugin source "./"
.mcp.json                         bundled Trello MCP server (npx @delorenj/mcp-server-trello@1.8.1)
skills/init/SKILL.md              /ds:init
skills/status/SKILL.md            /ds:status
skills/take-action/SKILL.md       /ds:take-action
agents/knowledge-agent.md         builds and refreshes knowledge/
agents/task-triage-agent.md       TASKS verdicts, impact, design briefs
agents/bug-triage-agent.md        BUGS summaries, repro steps, "Being checked"
agents/design-agent.md            Pencil drafts and PNG export
agents/planning-agent.md          priorities and release candidates
agents/jira-draft-agent.md        PO approval check and Jira Task drafts
agents/apply-agent.md             the only agent that writes to Trello or Jira
scripts/ds_common.py              JSON io, config validation
scripts/run_state.py              run folders and stages
scripts/check_append.py           append-only description check
scripts/trello_rest.py            Trello REST: snapshot, lookup, safe append
scripts/pen_inventory.py          .pen screens and components
scripts/knowledge_sources.py      repo HEAD tracking for knowledge refresh
scripts/render_review.py          proposals.json and review.html
scripts/review_server.py          local review server
scripts/apply_plan.py             approved steps in order, applied.log
templates/review.html             review page
templates/config.example.json     example .ds/config.json
tests/                            unit tests (offline)
docs/VERIFY_ON_TARGET.md          manual checks on the device that runs ds
docs/superpowers/                 design spec and implementation plan
```

## Development

Run the unit tests from the repo root. They are offline: no network, Trello, Jira,
Pencil or home-folder access, so they run on any machine with Python 3.9+.

```
python3 -m unittest discover -s tests -v
```

Validate the plugin manifest:

```
claude plugin validate .
```

Try a local checkout without installing it (disable the installed `ds` first so the two
don't clash):

```
claude --plugin-dir /path/to/sb-daily-skills
```

Live checks (Trello, Jira, Pencil) run only on the target device; see
[`docs/VERIFY_ON_TARGET.md`](docs/VERIFY_ON_TARGET.md).
