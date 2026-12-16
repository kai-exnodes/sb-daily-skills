# `ds` plugin — design spec

- **Date:** 2026-12-16
- **Status:** Approved 2026-12-16
- **Repo:** `claude-daily-skills` (this repo holds the plugin code only)

## 1. Purpose

`ds` is a Claude Code plugin for the person who runs a product's Trello board day to day.
It does the reading, judging and drafting work, and a person approves every change
before it reaches Trello or Jira.

| Skill | What it does |
|---|---|
| `/ds:init` | Records a project's repos, docs, Pencil designs, Product Owner (PO), Trello board and Jira project, then builds the project knowledge base |
| `/ds:status` | Triages the board: task verdicts and impact, bug summaries and reproduction steps, UI drafts, priorities, release candidates. One review page, then applies what was approved |
| `/ds:take-action` | Turns PO-approved Trello cards into Jira Tasks, links them both ways and moves the cards |

The skills are typed with the plugin prefix (`/ds:init`, `/ds:status`). Plain `/init` and
`/status` are Claude Code built-ins and are not affected.

## 2. Decisions

| # | Decision |
|---|---|
| D1 | One **workspace folder per project** (e.g. `~/work/salon-workspace/`). This repo holds no project data |
| D2 | Repos (Mobile, FE, BE, Pencil, Docs) are given as **local folder paths** |
| D3 | The PO approves by **commenting on the Trello card**. Config stores the PO's Trello member id |
| D4 | `/ds:init` also records the Trello board (list ids, custom field ids) and the Jira project |
| D5 | The card type comes from its **list**: `TASKS`, `BUGS AND PRIORITY`. Whether a card is **done** is judged from its content, comments and linked Jira status |
| D6 | "Put in release" = **append a line** to that build's plan card in `BUILD RELEASE` and set the done card's Build Version. The card itself does not move |
| D7 | The plan card description is **append-only**. Existing text is never changed |
| D8 | Every write goes through a **local review page** (HTML plus a small Python save server) |
| D9 | **One review page per run**, with tabs: Tasks · Bugs · Priorities · Release |
| D10 | The one exception to D8: a fixed "🔍 Being checked" comment on bugs, posted at once, at most once per 7 days per card |
| D11 | **One priority recommendation** per card (Trello Priority). The Jira priority and the release emoji come from a table in config |
| D12 | UI is drafted **automatically during `/ds:status`** for cards that need it, skipping cards whose approved design is still current |
| D13 | `/init` asks for a **Pencil design repo** (optional; defaults to `<workspace>/designs/`) |
| D14 | `/ds:take-action` moves the card to **`JIRA IN PROGRESS`** after creating the Jira Task |
| D15 | Jira issues get **core fields only**: summary, description, type, priority, build version, labels. No assignee, sprint or epic |
| D16 | Knowledge is **refreshed at the start of `/ds:status`**, and only modules whose repo changed are updated |
| D17 | Plugin name **`ds`** |
| D18 | Trello access goes through **`@delorenj/mcp-server-trello@1.8.1`** bundled in the plugin's `.mcp.json`, plus a stdlib Python REST helper for operations the MCP doesn't have |
| D19 | Pencil runs in **editor-open mode**: one design step after triage, one working `.pen` per run, open in pen.dev |
| D20 | Slash commands ship as **skills** (`skills/<name>/SKILL.md`), not the legacy `commands/` |

## 3. Architecture

### 3.1 Plugin layout (this repo)

```
.claude-plugin/
  plugin.json                 name "ds"
  marketplace.json            local marketplace ("source": "./")
.mcp.json                     trello server (delorenj@1.8.1), key and token from env
skills/
  init/SKILL.md
  status/SKILL.md
  take-action/SKILL.md
agents/
  knowledge-agent.md          builds and refreshes knowledge/
  task-triage-agent.md        TASKS: verdicts, impact, design briefs, proposed comments
  bug-triage-agent.md         BUGS: summary, repro steps, Jira bug drafts, "being checked"
  design-agent.md             Pencil: draws all briefs into one .pen, exports PNGs
  planning-agent.md           priorities and release candidates (needs all triage results)
  jira-draft-agent.md         /ds:take-action: PO-approval check and Jira Task drafts
  apply-agent.md              the ONLY agent that writes to Trello or Jira
scripts/                      Python 3 standard library only
  trello_rest.py              snapshot, idShort lookup, image download, safe append
  pen_inventory.py            screens and components from .pen JSON (read-only)
  render_review.py            proposals.json -> review.html
  review_server.py            serves review.html on 127.0.0.1, saves decisions.json
  check_append.py             proves a new description keeps every old line in order
templates/
  review.html                 page shell (tabs, item cards, submit, copy fallback)
  config.example.json
docs/superpowers/specs/       this spec
README.md  CHANGELOG.md
```

The current scaffold (`daily-skills`, `commands/my-agent.md`, `agents/my-agent.md`,
`templates/OUTPUT_TEMPLATE.md`) is replaced.

### 3.2 Workspace layout (one per project, created by `/ds:init`)

```
<workspace>/
  .ds/config.json             see section 4
  knowledge/
    INDEX.md                  overview, platforms, module list, glossary, where things live
    modules/<module>.md       business rules, screens, data/APIs, repos, related cards
    screens.md                screen inventory (code + .pen files)
    .sources.json             commit each repo was scanned at, plus scan time
  designs/                    fallback Pencil folder when no Pencil repo is given
  runs/<YYYY-MM-DD-HHMM>/
    state.json                stage reached: snapshot|triaged|designed|planned|review|applying|done
    board.json                Trello snapshot every agent reads
    assets/                   downloaded card images
    triage-tasks.json  triage-bugs.json  plan.json
    drafts.pen  ui/<card#>.png
    proposals.json  review.html  decisions.json  applied.log
```

### 3.3 Roles

- **Skills** run in the main session and **orchestrate**. They check preflight, start
  agents, start and stop the review server, wait for the user and hand decisions to
  `apply-agent`. As in `ennam-ba`'s `dr-agent`, they pass agents **facts only**: paths,
  ids and run folder, never behavior overrides.
- **Agents are leaves.** They don't spawn other agents. Each writes its own output file
  in the run folder, so parallel and sequential execution give the same result.
- **Write access is enforced by tool lists**, not just stated in prompts:

| Agent | Trello | Jira | Pencil | Bash |
|---|---|---|---|---|
| knowledge-agent | read | — | — | yes (git, scripts) |
| task-triage-agent | read | read | — | yes (scripts) |
| bug-triage-agent | read + `add_comment` only | read | — | yes (scripts) |
| design-agent | — | — | full | no |
| planning-agent | read | read | — | yes (scripts) |
| jira-draft-agent | read | read | — | yes (scripts) |
| apply-agent | **write** | **write** | — | yes (uploads, helper) |

"Read" means an explicit `tools:` list of read operations. Jira write operations
(`createJiraIssue`, `editJiraIssue`, `executeWrite`, `executeDestructive`) appear only in
`apply-agent`'s list.

## 4. Config (`.ds/config.json`)

Secrets are **never** stored here. `TRELLO_API_KEY` and `TRELLO_TOKEN` live in the
user's shell environment.

```json
{
  "version": 1,
  "workspace": "/Users/kai/work/salon-workspace",
  "repos": {
    "mobile": "/Users/kai/Develop/salon-mobile",
    "fe": null,
    "be": "/Users/kai/Develop/salon-api",
    "pencil": "/Users/kai/Develop/salon-design",
    "docs": "/Users/kai/Develop/salon-docs"
  },
  "productOwner": { "name": "Danh", "trelloMemberId": "5f…", "trelloUsername": "danh123" },
  "trello": {
    "boardId": "…", "boardUrl": "https://trello.com/b/…",
    "lists": {
      "tasks":      { "name": "TASKS",              "id": "…" },
      "bugs":       { "name": "BUGS AND PRIORITY",  "id": "…" },
      "inProgress": { "name": "JIRA IN PROGRESS",   "id": "…" },
      "testing":    { "name": "TESTING & COMPLETE", "id": "…" },
      "release":    { "name": "BUILD RELEASE",      "id": "…" },
      "notes":      { "name": "NOTES",              "id": "…" }
    },
    "fields": {
      "priority": { "id": "…", "options": { "This Week": "…", "Next Week": "…", "This Month": "…", "Next Month": "…" } },
      "buildVersion": { "id": "…" }
    }
  },
  "jira": {
    "mcpPrefix": "mcp__claude_ai_Atlassian_MCP__",
    "cloudId": "…",
    "projectKey": "SBV3",
    "issueTypes": { "bug": "…", "task": "…" },
    "buildVersionField": { "kind": "fixVersions | custom", "id": "…" },
    "labels": ["ds"]
  },
  "priorityMap": {
    "This Week":  { "jira": "Highest", "release": "🔴" },
    "Next Week":  { "jira": "High",    "release": "🟠" },
    "This Month": { "jira": "Medium",  "release": "🟢" },
    "Next Month": { "jira": "Low",     "release": "🟢" }
  },
  "pencil": { "designFile": "/Users/kai/Develop/salon-design/app.pen" },
  "verified": { "trello": true, "jira": true, "pencil": false, "at": "2026-12-16T10:00:00Z" }
}
```

## 5. `/ds:init`

1. **Location check.** If the current folder is the plugin repo, warn and stop.
2. **Existing config.** If `.ds/config.json` exists, offer: update some fields /
   rebuild knowledge only / cancel.
3. **Questions, one at a time, each checked straight away:**

| # | Question | Required | Check |
|---|---|---|---|
| 1–3 | Mobile, FE, BE repo paths | optional (skip) | folder exists; warn if not a git repo |
| 4 | Pencil design repo path, and the main `.pen` file in it | optional; fallback `<workspace>/designs/` | folder and file exist |
| 5 | Docs repo path | **required** | folder exists and holds documents |
| 6 | Trello board URL | **required** | `get_lists` works; the agent proposes the list mapping and you confirm it; custom fields `Priority` and `Build Version` are found (`get_board_custom_fields`) and their ids and option ids saved |
| 7 | PO name and Trello username | **required** | member of the board (`get_board_members`); member id saved |
| 8 | Jira project key | **required** | connector found (prefix and cloudId saved); project exists; `Bug` and `Task` exist; every mapped priority is in the priority field's allowed values; the build-version field is resolved (`fixVersions` or a custom field) |
| 9 | Priority table | default shown | confirm or edit |

4. **Connection problems don't block setup.** If Trello, Jira or Pencil isn't connected,
   the answer is saved with `verified.<x> = false`, and setup instructions are shown:
   - Trello: set `TRELLO_API_KEY` and `TRELLO_TOKEN` (https://trello.com/power-ups/admin),
     restart Claude Code, check `trello` in `/mcp`.
   - Jira: connect the Atlassian connector at claude.ai/customize/connectors.
   - Pencil: open a `.pen` file in VS Code with the pen.dev extension. **Tell the user**
     that this automatically adds a `pencil` server to `~/.claude.json` and an `mcp__pencil`
     allow rule to `~/.claude/settings.json`.
5. Write `.ds/config.json` and show a summary.
6. **Start `knowledge-agent` (full build):**
   - Sources: every repo given, the docs repo, the `NOTES` list cards and the `.pen` files.
     The `.pen` screen and component list comes from `scripts/pen_inventory.py`, which
     reads `.pen` JSON directly, strips comments, and handles both the frame-only and
     the page/frame layouts.
   - Output: `knowledge/INDEX.md`, `modules/<module>.md` (split further when a module is
     large), `screens.md`, and `.sources.json` with each repo's `HEAD` commit.
   - Module names follow the board's card titles (`[Platform • Module]`) where possible,
     so cards and knowledge line up.
7. **Final summary:** modules and screens found, files written, gaps (for example
   "no BE repo, so API rules are inferred from FE calls").

## 6. `/ds:status`

```
0 Preflight → 1 Refresh knowledge → 2 Snapshot → 3 Triage ‖ → 4 Design → 5 Plan
→ 6 Review → 7 Apply → 8 Summary
```

Every stage updates `runs/<id>/state.json`. `/ds:status resume` continues the latest
unfinished run from its last stage.

### 6.0 Preflight
- No config → stop: "run /ds:init".
- Check each connection with a read call. Warn about each one that fails:

| Missing | Effect |
|---|---|
| Trello | **Stop**: nothing to work on |
| Jira | Continue. Jira actions on the review page are disabled ("Jira not connected"). Linked Jira status is not used as evidence |
| Pencil | Continue. No UI drafts; those cards are marked "UI needed, not drafted" |

### 6.1 Refresh knowledge
`knowledge-agent` in refresh mode compares each repo's `HEAD` with `.sources.json` and
uses `git diff --stat` to find changed paths. It updates only the affected module files,
plus `screens.md` if `.pen` files changed. If nothing changed, this takes seconds.

### 6.2 Snapshot
`scripts/trello_rest.py snapshot` makes one bulk call per list (with
`customFieldItems=true`), then fetches comments (with author) and attachment metadata for
each card in the triage lists. It writes `board.json`. Image attachments for `TASKS` and
`BUGS AND PRIORITY` cards are downloaded to `assets/`, up to 6 per card. Every later
stage reads this snapshot instead of calling Trello again.

### 6.3 Triage (two agents in parallel)

**task-triage-agent**, for each card in `TASKS`:
- **Verdict:** `done` / `needs_action` / `unclear`, with evidence. Strongest to weakest:
  linked Jira status (Done/Tested/Ready for Production), latest comments, description
  checklists. Each verdict cites what it used.
- **Grouped by** platform and module, taken from the card title.
- **For undone cards:** what the card needs (2–4 sentences); **what it affects**
  (modules, screens and other cards, from the knowledge base); the recommended action;
  open questions; a proposed Trello comment (summary, workflow, questions).
- **UI needed?** If so, a **design brief**: screens, states, components to reuse
  (taken from `screens.md` and the `.pen` inventory), and the card's own screenshots.
  It skips cards that already have an approved `ds` design attached, unless the
  description changed after that attachment.

**bug-triage-agent**, for each card in `BUGS AND PRIORITY` that isn't done:
- First posts `🔍 Being checked: <date>. Summary to follow.`, unless a comment starting
  `🔍 Being checked` is less than 7 days old.
- **Summary** from the description, images, comments and linked Jira.
- **Steps to reproduce** (numbered, with preconditions, expected and actual), or
  `cannot_reproduce` plus **what's missing**: what information would let someone
  reproduce it.
- **Jira bug draft:** summary `[Platform • Module] title`, markdown description
  (summary, steps, expected/actual, environment, images, Trello link), affected modules.

### 6.4 Design (one agent, only when Pencil is connected and briefs exist)
1. The skill creates `runs/<id>/drafts.pen` and asks the user to open it in VS Code
   (pen.dev), then confirms with `get_app_state` that **this exact file** is the open,
   focused document. Pencil silently falls back to the last-focused `.pen` when a path
   isn't open, so the check is required.
2. `design-agent` reads Pencil's own guides first (`read_skill`), then draws **one
   top-level frame per card** (named `#<idShort> <title>`), reusing components from the
   app's design file, and exports PNGs to `runs/<id>/ui/<idShort>.png` (absolute paths).
3. If the editor isn't opened within the wait, or the check fails, it skips this step
   and marks the cards "UI needed, not drafted".

The approved `.pen` frames are copied into the Pencil repo as
`<pencil-repo>/ds/<idShort>-<slug>.pen` during Apply.

### 6.5 Plan (`planning-agent`, after triage and design)
- **Priority** for every undone card in `TASKS`, `BUGS AND PRIORITY` and
  `JIRA IN PROGRESS`: one Trello Priority value plus a reason. The Jira priority and
  emoji come from `priorityMap`. Cards whose current priority already matches are listed
  as "no change".
- **Release candidates:** cards judged `done` (including in `TESTING & COMPLETE`) whose
  `#idShort` doesn't appear in any `BUILD RELEASE` plan card description. For each:
  proposed build version (from the card's field, linked Jira version or the newest open
  plan card), target plan card, the **heading** to file it under, and the exact line:

  ```
  {emoji} [#{idShort} {title}]({cardUrl}) · {Trello list} · {Jira KEY status | no Jira ticket} · {one-line note}
  ```

  The heading is the closest existing module heading in that plan card. If none fits,
  the agent proposes a new heading, placed before the first non-module section (such as
  "Not in …" or "Planning and QA notes").

### 6.6 Review
`render_review.py` combines triage, design and plan output into `proposals.json`
(schema in section 8) and renders `review.html`. The skill starts
`review_server.py --run <dir>` in the background, prints the URL and waits for the user
to type `done`. Section 7 covers the page.

### 6.7 Apply (`apply-agent`)
Runs only when `decisions.json` is newer than `proposals.json`. It works through approved
items in this order, appending each completed step to `applied.log`:

1. Trello comments (task summaries/questions, bug summaries, "need more info" asks)
2. UI: attach PNG to the Trello card; copy the frame into the Pencil repo
3. Jira bugs: create → upload PNG/images → add the Trello web link
4. Trello: attach the Jira URL to the card; move the bug card to `JIRA IN PROGRESS`
5. Priorities: Trello Priority field; Jira priority on linked issues
6. Release: append lines to plan cards (`check_append.py` must pass); set Build Version
   on the done cards

Before each step, `applied.log` is checked, and the step is skipped if it's already
there. It stops at the first failure and reports it, and `/ds:status resume` continues
from that step.

### 6.8 Summary
Counts of pushed, skipped and failed items, with links, and anything left for a person.

## 7. Review page and server

- **Tabs:** Tasks · Bugs · Priorities · Release, each grouped by module.
- **Each item** shows the card link, the verdict and evidence, and every proposed action
  with **Approve / Edit / Reject** and a comment box. Editable fields: comment text,
  Jira summary and description, priority, build version, release line, heading.
- **Bugs that can't be reproduced** get a "What to ask the reporter" box. Its text becomes
  the Trello comment.
- **UI drafts** show the PNG inline.
- **Bulk actions:** approve all in a tab or group.
- **Saving:** Submit POSTs to `127.0.0.1:<port>/decisions`, and the server writes
  `decisions.json` atomically. Decisions are also kept in the browser (`localStorage`)
  until submitted. If the server is unreachable, a **Copy decisions** button puts the JSON
  on the clipboard to paste into chat.
- **Server:** stdlib `http.server`, bound to `127.0.0.1` only, a free port, serves only
  files from the run folder. It writes `server.pid` and `server.stopped` on exit. A
  background task lasts at most 2 hours; `/ds:status resume` restarts it.
- **Staleness:** the page shows when the snapshot was taken. If the board changed since,
  `apply-agent` re-reads each target before writing and skips items whose target changed
  in a way that matters (card moved or deleted, plan card edited where the line would
  go), recording them as `skipped_stale`.

## 8. Data contracts

**`proposals.json`**
```json
{
  "runId": "2026-12-16-1430",
  "snapshotAt": "…",
  "items": [
    {
      "id": "task-512-comment",
      "tab": "tasks",
      "card": { "id": "…", "idShort": 512, "title": "…", "url": "…", "list": "TASKS", "module": "Appointments" },
      "verdict": { "value": "needs_action", "evidence": ["…"] },
      "summary": "…",
      "affects": ["…"],
      "action": { "type": "trello_comment", "text": "…" },
      "assets": ["ui/512.png"]
    }
  ]
}
```
Action types: `trello_comment`, `trello_attach_ui`, `jira_create_bug`,
`jira_create_task`, `link_trello_jira`, `move_card`, `set_priority`,
`release_append`, `set_build_version`, `ask_more_info`.

**`decisions.json`**: `{ "runId", "submittedAt", "decisions": { "<item id>":
{ "status": "approved|edited|rejected", "edits": {…}, "note": "…" } } }`

**`applied.log`**: one JSON line per completed step,
`{ "itemId", "step", "result": "ok|skipped|failed", "ref": "<Jira key / comment id>", "at" }`.

## 9. `/ds:take-action`

1. Preflight as in 6.0, but **Jira is required too**.
2. Snapshot the undone cards in `TASKS` and `BUGS AND PRIORITY` that don't have a linked
   Jira issue.
3. `jira-draft-agent`, for each card:
   - Finds the **PO's latest comment**: the newest comment whose author id is the PO's
     member id, ignoring comments that start with `ds` markers (`🔍`, `🤖 ds:`).
   - Classifies it as `approved` / `changes_requested` / `question` / `none`, and quotes it.
   - For `approved` cards, drafts a Jira Task: summary `[Platform • Module] title`;
     markdown description with the requirement, the latest `/ds:status` summary and
     affected modules (if any), approved UI images and the Trello link; priority from
     the card's Priority via `priorityMap`; labels `ds`, `trello-<idShort>`.
4. Review page (single **Tasks** tab), showing the PO comment beside each draft.
5. `apply-agent`: JQL check on label `trello-<idShort>` (skip if found) → create →
   upload images → add the Trello web link → attach the Jira URL to the card → move the
   card to `JIRA IN PROGRESS`.

## 10. Integration notes

**Trello (`@delorenj/mcp-server-trello@1.8.1`)**
- Plugin `.mcp.json` → `{"trello": {"command": "npx", "args": ["-y", "@delorenj/mcp-server-trello@1.8.1"], "env": {"TRELLO_API_KEY": "${TRELLO_API_KEY}", "TRELLO_TOKEN": "${TRELLO_TOKEN}"}}}`.
- **Never call `set_active_board` / `set_active_workspace`.** They write
  `~/.trello-mcp/config.json`, which overrides the board for every project. Always pass
  `boardId` and list ids explicitly.
- MCP tools used: `get_card`, `get_card_comments`, `add_comment`, `move_card`,
  `update_card_custom_field`, `attach_file_to_card` (file upload), `download_attachment`
  (view only).
- `trello_rest.py` (same key and token, `Authorization: OAuth …` header for downloads)
  handles the bulk snapshot with custom fields, `#idShort` lookup, saving images to disk,
  and description updates. The description update is only written after
  `check_append.py` confirms every original line is still present, in order.
- Comments posted by `ds` use the user's own account, so they carry markers (`🔍`,
  `🤖 ds:`) that tell them apart from the user's own comments.

**Jira (claude.ai Atlassian connector)**
- The prefix and cloudId come from config, never hard-coded.
- Create: `createJiraIssue` (issueType, priority by name, labels, markdown description,
  `fields` for the build version).
- Link: `createJiraIssueRemoteIssueLink` through `executeWrite`. A duplicate link can't
  be deleted, so call `listJiraIssueRemoteIssueLinks` first.
- Images: `uploadAttachmentToJiraIssue` in two phases. Phase 1 returns an upload command,
  which is run with Bash.
- Metadata for `/ds:init`: `listJiraProjectIssueTypesMetadata`,
  `getJiraIssueTypeMetaWithFields` (priorities come from the priority field's allowed
  values), `getJiraProjectVersions`.
- Connectors load only with a claude.ai login (not API key, Bedrock and so on). The
  preflight reports this clearly.

**Pencil (pen.dev MCP, editor-open mode)**
- Tools: `get_app_state`, `read_skill`, `execute`, `get_style`. Don't hard-code older
  tool names. The agent reads `read_skill` first.
- It only acts on **open** documents, and silently falls back to the last-focused file.
  So: one design agent, one file, an identity check before drawing, absolute paths.
- Scripts read `.pen` JSON but never write it.

## 11. Error handling

| Situation | Behavior |
|---|---|
| No config | Stop: "run /ds:init" |
| Repo path no longer exists | Warn; skip that repo in the refresh; note it in the summary |
| Trello rate limit (MCP or helper) | Back off and retry 3 times, then fail the step |
| An agent fails or returns invalid JSON | Retry once; then continue without its tab and say so on the page |
| Pencil not opened or wrong file focused | Skip design; cards marked "UI needed, not drafted" |
| Review server dies | `/ds:status resume` restarts it; decisions survive in `localStorage` |
| User never submits | The run stays at `review`; nothing is written except "being checked" comments |
| Apply step fails | Stop, report, keep `applied.log`; `resume` continues from that step |
| Target changed since snapshot | Skip that item (`skipped_stale`) and list it in the summary |
| `check_append.py` fails | Never write that description; report the plan card for a manual edit |

## 12. Testing

All testing and the checks in section 14 run on the **target device** (the one with the
project repos and connections), not on the device the plugin is written on. The plugin is
distributed from `https://github.com/kai-exnodes/sb-daily-skills` and installed there with
`/plugin marketplace add kai-exnodes/sb-daily-skills`.

- **Scripts** (`trello_rest.py`, `pen_inventory.py`, `render_review.py`,
  `review_server.py`, `check_append.py`): `unittest` with recorded Trello JSON and sample
  `.pen` files (both layouts). `check_append.py` gets deliberately broken cases: a line
  dropped, reordered or changed.
- **Agents:** dry-run mode (`/ds:status --dry-run`) that stops after the review page.
  It's run against a copy of the board ("SALON V1 – ds test") before going live.
- **Apply:** a sandbox Jira project and a test Trello board, with a forced crash after
  each step to show that `resume` doesn't duplicate anything.
- **Manual check before the first live run:** confirm `fixVersions` value shape, Pencil
  `Export` path handling, same-message parallel agents, and `${CLAUDE_PLUGIN_ROOT}`
  expansion in agent files.

## 13. Out of scope (for now)

- Sharing the review page with the PO (could move to a private Claude artifact later;
  the page is built so only its save mechanism changes).
- Assignee, sprint or epic selection in Jira.
- Creating new release-plan cards (the agent stops and asks).
- Headless runs (`claude -p`), since Pencil and the review page both need a person.

## 14. To verify during implementation

1. The shape of `fixVersions` values in `createJiraIssue`'s `fields` (a test issue).
2. Whether several `Agent` calls in one message run in parallel; the design works if not.
3. `${CLAUDE_PLUGIN_ROOT}` expansion inside agent markdown (docs disagree); fallback:
   the skill passes absolute script paths in the agent's context block.
4. Pencil `Export` with an absolute output path on extension 0.6.68.
5. `attach_file_to_card` with a local file path in delorenj 1.8.1.
