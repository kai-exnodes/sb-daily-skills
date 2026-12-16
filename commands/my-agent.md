---
description: Orchestrate my-agent — gathers context, then hands off to the subagent (TODO: describe the purpose)
argument-hint: [target] [extra]
allowed-tools: Agent, Read, Glob, Grep
---

# my-agent Orchestrator

**Target:** $1
**Extra:** $2

Invoke the `my-agent` subagent for the given target. This command only gathers context
and hands off; all real work happens inside the agent.

---

## Orchestrator Rules (Non-Negotiable)

1. **Context only.** Pass only facts to the agent: file paths, IDs, project state. Never add
   behavior instructions, question lists, or workflow overrides. The agent owns its workflow.
2. **No pre-flight questions.** Do not ask the user anything before invoking the agent.
   Gather what you need by reading files.
   - TODO: list any exceptions (facts that can't be read from files and must not be guessed).
3. **Relay verbatim.** Copy the agent's Final Summary to the user exactly. Do not
   summarize, paraphrase, or add your own summary.

---

## Step 1: Gather Context (read in parallel)

TODO: list what to read to build the context block. Examples:

1. Locate the target matching `$1` (e.g. Glob `docs/**/$1*`)
2. Read the project's `CLAUDE.md` if present
3. List existing outputs to determine the next ID / filename

If the target is not found: HALT and tell the user `Target "$1" not found.`

---

## Step 2: Invoke the Agent

Call the Agent tool with `subagent_type: "daily-skills:my-agent"` and pass ONLY this prompt,
filled from Step 1. Add nothing else.

```
Run my-agent for "[TARGET]".

## Context

- Target: [TARGET]
- Target path: [path found in Step 1]
- Extra: [$2, or "none"]
- Existing outputs: [list, or "none"]
- File to create: [path]

## Files to Read

Read these in parallel at the start:
1. ${CLAUDE_PLUGIN_ROOT}/templates/OUTPUT_TEMPLATE.md
2. [target path]
```

---

## Step 3: Relay Final Summary

When the agent finishes, copy its entire Final Summary to the user verbatim. Prepend a
single line only if the agent hit an error.
