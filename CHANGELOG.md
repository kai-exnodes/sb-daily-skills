# Changelog

## 0.1.0 (2026-12-16)

First release of `ds`. It replaces the `daily-skills` scaffold.

### Added

- `/ds:init`: records a project's repos, docs, Pencil design repo, Product Owner,
  Trello board (list ids, Priority and Build Version fields) and Jira project in
  `.ds/config.json`, then builds the knowledge base.
- `/ds:status`: knowledge refresh, board snapshot, task and bug triage, Pencil UI drafts,
  priority and release planning, one review page, then applies approved changes.
  `/ds:status resume` continues the latest unfinished run.
- `/ds:take-action`: turns PO-approved cards into Jira Tasks, links Jira and Trello both
  ways and moves the cards to `JIRA IN PROGRESS`.
- Agents: `knowledge-agent`, `task-triage-agent`, `bug-triage-agent`, `design-agent`,
  `planning-agent`, `jira-draft-agent`, `apply-agent`. Only `apply-agent` has Trello and
  Jira write tools (plus `bug-triage-agent`'s "Being checked" comment).
- Scripts (Python 3.9+, standard library only): `ds_common.py`, `run_state.py`,
  `check_append.py`, `trello_rest.py`, `pen_inventory.py`, `knowledge_sources.py`,
  `render_review.py`, `review_server.py`, `apply_plan.py`.
- Local review page (`templates/review.html`) with Approve / Edit / Reject, bulk approve,
  browser-side draft storage and a Copy decisions fallback.
- Bundled Trello MCP server `@delorenj/mcp-server-trello@1.8.1` (`.mcp.json`).
- Offline unit tests and `docs/VERIFY_ON_TARGET.md` for the manual checks on the target
  device.

### Removed

- Scaffold files: `commands/my-agent.md`, `agents/my-agent.md`,
  `templates/OUTPUT_TEMPLATE.md`.

### Known limitations

- Agent Jira tool lists assume the claude.ai Atlassian connector prefix
  `mcp__claude_ai_Atlassian_MCP__`.
- Headless runs are not supported; the review page and Pencil need a person.
