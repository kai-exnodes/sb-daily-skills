---
name: init
description: Set up ds for one project. Run it from the project's workspace folder. It asks for the repos, docs, Pencil design file, Product Owner, Trello board, Jira project and priority table, checks each answer straight away, writes .ds/config.json and builds the knowledge base.
disable-model-invocation: true
---

# /ds:init

This sets up `ds` for the project whose **workspace folder** is the current folder. The workspace holds `.ds/config.json`, `knowledge/`, `designs/` and `runs/`. The project's code stays in its own repos, and `ds` only reads them.

## Rules

1. **One question at a time.** Ask, wait for the answer, check it straight away, and show the result (`✓`, or `⚠` with what was found). Then go to the next question.
2. **Reads only.** Setup never creates or changes anything in Trello, Jira or Pencil. Never call the Trello MCP tools `set_active_board` or `set_active_workspace`.
3. **No secrets in files or output.** `TRELLO_API_KEY` and `TRELLO_TOKEN` stay in the environment. Check them only with `test -n`, and never print them.
4. **Absolute paths.** Store every path as an absolute path, with `~` expanded.
5. **Connection problems don't block setup.** Save the answer, set `verified.<trello|jira|pencil>` to `false`, show the setup instructions from Step 4, and carry on.
6. **Pass agents facts only** (the Context block in Step 6), never instructions that change their behavior.

## Step 1: Location check

```bash
pwd
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ds_common.py" is-plugin-repo "$PWD"; echo "exit=$?"
echo "${CLAUDE_PLUGIN_ROOT}"
```

- `exit=0` means the current folder is the `ds` plugin repo. Say: "This is the ds plugin's own repo, and project data must not go here. Create a workspace folder for the project (for example `~/work/<project>-workspace/`), open Claude Code there and run `/ds:init` again." **Stop.**
- If `pwd` is the home folder (`$HOME`), say that each project should have its own workspace folder, and ask whether to continue here anyway. Stop unless the user says yes.
- Remember the workspace (the `pwd` output) and the plugin root (the `echo` output) as absolute paths.

## Step 2: Existing config

```bash
test -f .ds/config.json && echo exists || echo none
```

If the config exists, Read `.ds/config.json` and show its main values as a table: repos, PO, board, lists, Jira project, priority table and verified. Then ask the user to choose:

1. **Update some fields.** Show the questions Q1–Q9 with the current value of each, and let the user name the ones to redo. Ask only those, offering the current value as the default ("Enter keeps it"). Keep every other value as it is, then go to Step 4. After Step 5, ask "Rebuild the knowledge base now?", recommending yes when a repo, docs or Pencil path changed. Run Step 6 only if the user says yes.
2. **Rebuild knowledge only.** Go straight to Step 6 with the existing config.
3. **Cancel.** Stop without changing anything.

If there is no config, say what will happen (9 questions, then a knowledge build that may take several minutes), and start at Q1.

## Step 3: Questions

Keep the answers in a draft config shaped exactly like `${CLAUDE_PLUGIN_ROOT}/templates/config.example.json`. Read that file once now.

Run these checks on every folder answer:

```bash
# absolute path, with ~ expanded
python3 -c 'import os,sys; print(os.path.realpath(os.path.expanduser(sys.argv[1])))' "<answer>"
# does the folder exist?
test -d "<absolute path>" && echo ok || echo missing
# is it a git repo? prints the HEAD commit, or not-git
python3 -c 'import sys; sys.path.insert(0, sys.argv[1]); from knowledge_sources import git_head; print(git_head(sys.argv[2]) or "not-git")' "${CLAUDE_PLUGIN_ROOT}/scripts" "<absolute path>"
```

### Q1. Mobile repo path (optional)
Ask: "What is the local folder of the Mobile app repo? Or reply `skip`."
- `skip` → `repos.mobile = null`.
- If the folder is missing, say so and ask again (`skip` is still allowed).
- If the git check prints `not-git`, keep the path and warn: `⚠ not a git repo: knowledge refresh can't track its changes`.

### Q2. FE repo path (optional)
Same as Q1, for `repos.fe` (the web front end).

### Q3. BE repo path (optional)
Same as Q1, for `repos.be` (the back end or API). If it's skipped, note this gap for the final summary: "no BE repo, so API rules are inferred from FE/Mobile calls".

### Q4. Pencil design repo and main `.pen` file (optional)
Ask: "What is the local folder of the Pencil design repo? Or reply `skip` to use `<workspace>/designs/`."
- **A folder is given.** Check that it exists (git is optional). Then list its `.pen` files with their screen counts:
  ```bash
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/pen_inventory.py" scan "<absolute path>" --format json
  ```
  Propose the file with the most screens as the main design file, and ask the user to confirm it or name another. Check the file with `test -f`; it must end in `.pen`. Save `repos.pencil` and `pencil.designFile` as absolute paths.
- **No `.pen` file is found.** Set `pencil.designFile = null` and warn: "UI drafts will use a generic style until a main `.pen` file is set".
- **`skip`.** Set `repos.pencil = "<workspace>/designs"` and `pencil.designFile = null`. Step 5 creates the folder. Approved UI drafts are copied into `<pencil repo>/ds/` later.

**Pencil connection check.** If the tool `mcp__pencil__get_app_state` is available (load it with ToolSearch `select:mcp__pencil__get_app_state` if it is deferred), call it. A normal answer → `verified.pencil = true`. If the tool is missing or returns an error, set `verified.pencil = false`; Step 4 shows the setup instructions.

### Q5. Docs repo path (required)
Ask: "What is the local folder of the docs repo (requirements, specs, notes)?" This question can't be skipped.
- The folder must exist. Ask again until it does.
- The folder must hold documents:
  ```bash
  find "<absolute path>" -type f \( -iname '*.md' -o -iname '*.mdx' -o -iname '*.txt' -o -iname '*.rst' -o -iname '*.adoc' -o -iname '*.pdf' -o -iname '*.docx' \) -not -path '*/.git/*' -not -path '*/node_modules/*' | head -20
  ```
  If none are found, warn the user and ask "Use it anyway?". On no, ask for the folder again.
- Run the git check as in Q1 (a warning only). Save `repos.docs`.

### Q6. Trello board URL (required)
Ask: "What is the Trello board URL? (for example `https://trello.com/b/AbC123/salon-v1`)"

1. Check that the keys are set:
   ```bash
   test -n "$TRELLO_API_KEY" && test -n "$TRELLO_TOKEN" && echo keys-set || echo keys-missing
   ```
2. If they are set, read the board:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/trello_rest.py" board-info --board "<url>"
   ```
   It prints `{"boardId","name","url","lists","customFields","members","guess"}`.
3. **List mapping.** Show the `guess` for the six ds lists, and ask the user to confirm it or correct it:

   | ds list | Meaning | Trello list (guess) |
   |---|---|---|
   | tasks | TASKS | … |
   | bugs | BUGS AND PRIORITY | … |
   | inProgress | JIRA IN PROGRESS | … |
   | testing | TESTING & COMPLETE | … |
   | release | BUILD RELEASE | … |
   | notes | NOTES | … |

   When a guess is `null`, show the board's lists numbered and ask which one it is. The six must all be different lists. Save `trello.lists.<key> = {"name", "id"}` from `lists`.
4. **Custom fields.** Find these two in `customFields`:
   - **Priority:** the name is `Priority` (case-insensitive) and the type is `list`. Its `options` must contain `This Week`, `Next Week`, `This Month` and `Next Month` (case-insensitive). Save `trello.fields.priority = {"id", "options": {"This Week": "<optionId>", …}}`, keyed by exactly those four values.
   - **Build Version:** the name is `Build Version` (ignoring case and spaces) and the type is `text`. Save `trello.fields.buildVersion = {"id"}`.
   - **If a field or option is missing,** say exactly what is missing and how to add it in Trello: board menu → Custom Fields, then a **Priority** dropdown with the four options above, or a **Build Version** text field. Wait for `retry`, then run `board-info` again. On `skip`, leave the id `null`; the config won't validate until this is fixed.
5. Save `trello.boardId` and `trello.boardUrl` (the board's `url`).
6. **Trello MCP check.** Call `mcp__plugin_ds_trello__get_lists` with `boardId: "<trello.boardId>"` (load it with ToolSearch `select:mcp__plugin_ds_trello__get_lists` if it is deferred). If it returns the lists, set `verified.trello = true`. If the tool is missing or errors, keep every saved id, set `verified.trello = false`, and show the Trello setup instructions in Step 4: the agents read and write Trello through this server.

**If the keys are missing or `board-info` fails,** show the error (it never contains the key or token), and offer `retry` or `continue`. On `continue`:
- Save `trello.boardUrl`.
- Leave the ids `null` and set `verified.trello = false`.
- In Q7, skip the member check and save only the name and username.

### Q7. Product Owner (required)
Ask: "What are the PO's name and Trello username?"
- Match the username (without `@`, case-insensitive) against `members[].username` from the same `board-info` output. If nothing matches, try `fullName`. Show the match and ask the user to confirm it.
- If the PO isn't a member of the board, say so and ask again.
- Save `productOwner = {"name", "trelloMemberId": "<member id>", "trelloUsername"}`.

### Q8. Jira project key (required)
Ask: "What is the Jira project key? (for example `SBV3`)" The key must match `^[A-Z][A-Z0-9]+$`.

Every call in this question is a **read**. Never create or change anything in Jira.

1. If the tools are deferred, load them with ToolSearch `select:mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources,mcp__claude_ai_Atlassian_MCP__discover,mcp__claude_ai_Atlassian_MCP__executeRead`. If they don't exist, Jira isn't connected:
   - Save `jira.projectKey` and `jira.mcpPrefix = "mcp__claude_ai_Atlassian_MCP__"`.
   - Leave the other Jira keys `null` and set `verified.jira = false`.
   - Go to Q9.
2. Call `mcp__claude_ai_Atlassian_MCP__getAccessibleAtlassianResources` to list the sites. With one site, use its `id` as `cloudId`. With several, ask which one, showing each site's name and URL.
3. **Issue types.**
   1. Call `mcp__claude_ai_Atlassian_MCP__discover` with the goal "list the issue types available in a Jira project". It returns the exact operation and input names (expected: `listJiraProjectIssueTypesMetadata`).
   2. Call `mcp__claude_ai_Atlassian_MCP__executeRead`. Set `name` to that operation and `cloudId` at the top level, and put the project key in `inputs`.
   3. If the project isn't found, say so and ask for the key again.
4. Find the issue types named `Bug` and `Task` (case-insensitive), and save `jira.issueTypes = {"bug": "<id>", "task": "<id>"}`. If one is missing, warn and leave it `null`.
5. **Fields.**
   1. Call `discover` with the goal "get the fields of a Jira issue type for creating issues" (expected: `getJiraIssueTypeMetaWithFields`).
   2. Call `executeRead` once for the Bug type and once for the Task type.
   3. **Priority:** take the `priority` field's `allowedValues[].name` and keep them for Q9.
   4. **Build version:**
      - If a `fixVersions` field is present → `jira.buildVersionField = {"kind": "fixVersions", "id": "fixVersions"}`.
      - Otherwise, look for a custom field whose name contains `build` or `version` (case-insensitive). With one match, save `{"kind": "custom", "id": "customfield_…"}`. With several, ask which. With none, save `null` and warn "Build version won't be set in Jira".
6. Optionally, for the user's information, call `discover` with "list the versions of a Jira project" (expected: `getJiraProjectVersions`) and show the 5 newest unreleased versions.
7. Save `jira.mcpPrefix = "mcp__claude_ai_Atlassian_MCP__"`, `jira.cloudId`, `jira.projectKey` and `jira.labels = ["ds"]`. Set `verified.jira = true`.

### Q9. Priority table
Show the default and ask "OK, or tell me what to change":

| Trello Priority | Jira priority | Release emoji |
|---|---|---|
| This Week | Highest | 🔴 |
| Next Week | High | 🟠 |
| This Month | Medium | 🟢 |
| Next Month | Low | 🟢 |

The four Trello values can't change. If Jira is verified, every Jira priority must be one of the `allowedValues` from Q8: reject any other value and show the allowed list. Save `priorityMap = {"This Week": {"jira", "release"}, …}`.

## Step 4: Connection results

Show:

| Connection | Status |
|---|---|
| Trello | ✓ / ⚠ not connected |
| Jira | ✓ / ⚠ not connected |
| Pencil | ✓ / ⚠ not connected |

For each `⚠`, show its setup instructions:

- **Trello:**
  1. Create an API key and token at https://trello.com/power-ups/admin.
  2. Add `export TRELLO_API_KEY=…` and `export TRELLO_TOKEN=…` to your shell profile.
  3. Restart Claude Code, and check that `trello` is listed in `/mcp`.
  4. Run `/ds:init` → Update some fields → Q6 and Q7.
- **Jira:**
  1. Sign in to Claude Code with your claude.ai account.
  2. Connect the Atlassian connector at claude.ai/customize/connectors.
  3. Run `/ds:init` → Update some fields → Q8.
- **Pencil:** open a `.pen` file in VS Code with the pen.dev extension, then restart Claude Code. **Note:** opening it automatically adds a `pencil` server to `~/.claude.json` and an `mcp__pencil` allow rule to `~/.claude/settings.json`. Pencil is only needed for UI drafts.

Set `verified.at` to the current UTC time:

```bash
date -u +%Y-%m-%dT%H:%M:%SZ
```

## Step 5: Write the config

1. Write the full draft config with the Write tool to `<workspace>/.ds/config.draft.json`. It has these keys: `version` (1), `workspace`, `repos` (all of `mobile`, `fe`, `be`, `pencil` and `docs`), `productOwner`, `trello`, `jira`, `priorityMap`, `pencil` and `verified`.
2. Move it into place atomically, and create the workspace folders. Run this block exactly as shown (the heredoc's closing `PY` must stay at the start of its line):

```bash
python3 - "${CLAUDE_PLUGIN_ROOT}" "$PWD" <<'PY'
import os, sys
sys.path.insert(0, os.path.join(sys.argv[1], "scripts"))
from ds_common import config_path, read_json, write_json_atomic
draft = os.path.join(sys.argv[2], ".ds", "config.draft.json")
write_json_atomic(config_path(sys.argv[2]), read_json(draft))
os.remove(draft)
print(config_path(sys.argv[2]))
PY
mkdir -p knowledge runs
```

When `repos.pencil` is the `designs` fallback, also run `mkdir -p "<workspace>/designs"`.
3. Validate:
   ```bash
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/ds_common.py" validate --workspace "$PWD"
   ```
   - `OK` → continue.
   - If the errors come from a connection marked `⚠` (ids left `null`), list them as "To finish after connecting", and continue.
   - Any other error is a mistake in the draft. Fix the draft and repeat 1–3.
4. Show a summary of:
   - the workspace
   - each repo, with its path and whether it's a git repo
   - the main `.pen` file and the docs repo
   - the PO
   - the board, its list mapping and the custom fields found
   - the Jira project, its issue types and the build-version field
   - the priority table and the connections

## Step 6: Build the knowledge base

Start the knowledge agent with the Agent tool, using `subagent_type: "ds:knowledge-agent"` and exactly this prompt, filled in with absolute paths:

```
## Context
- Plugin root: <plugin root>
- Workspace: <workspace>
- Run folder: none
- Config: <workspace>/.ds/config.json
- Mode: build
- Connections: trello=<ok|missing> jira=<ok|missing> pencil=<ok|missing>
## Files to read
1. <workspace>/.ds/config.json
```

`ok` means `verified.<x>` is `true`. Wait for the agent to finish, and keep its report.

Then make sure the sources were recorded:

```bash
test -f knowledge/.sources.json && echo recorded || python3 "${CLAUDE_PLUGIN_ROOT}/scripts/knowledge_sources.py" record --workspace "$PWD"
```

If that prints `config error:` (the config doesn't validate yet, for example because Trello ids are still `null`), record the sources without validation:

```bash
python3 - "${CLAUDE_PLUGIN_ROOT}" "$PWD" <<'PY'
import json, os, sys
sys.path.insert(0, os.path.join(sys.argv[1], "scripts"))
from ds_common import config_path, read_json
from knowledge_sources import record_sources
print(json.dumps(record_sources(sys.argv[2], read_json(config_path(sys.argv[2]))), indent=2))
PY
```

If the agent fails, retry it once. If it fails again, say so, keep the config, and tell the user to run `/ds:init` → Rebuild knowledge only.

## Step 7: Final summary

```
## ds is set up for <board name>

Config: <workspace>/.ds/config.json  (validate: OK | N items to finish)
Connections: Trello ✓|⚠ · Jira ✓|⚠ · Pencil ✓|⚠

### Knowledge base
- Modules: <n> — <names>
- Screens: <n> from code, <n> from .pen files
- Files: knowledge/INDEX.md, knowledge/screens.md, knowledge/modules/… (<n> files)

### Gaps
- <for example: no BE repo, so API rules are inferred from FE calls>
- <the knowledge-agent's gaps, word for word>

### To finish
- <setup instructions still needed, or "nothing">

Next: run /ds:status
```
