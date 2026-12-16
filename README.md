# daily-skills — Claude Code Plugin

TODO: one line on what this plugin does.

## Commands

| Command | Description | Example |
|---------|-------------|---------|
| `/daily-skills:my-agent` | TODO | `/daily-skills:my-agent <target>` |

## Agents

| Agent | Purpose |
|-------|---------|
| `my-agent` | TODO |

## How the pieces fit

```
/daily-skills:my-agent  (commands/my-agent.md)
   │  reads files, builds a ## Context block, asks nothing
   ▼
daily-skills:my-agent   (agents/my-agent.md)
   │  does the work in its own context, writes output from templates/
   ▼
Final Summary  ──► relayed verbatim to the user
```

## Layout

```
.claude-plugin/
  plugin.json        plugin manifest (name = command namespace)
  marketplace.json   lets this folder be added as a local marketplace
commands/            slash commands (shown as skills): /daily-skills:<file-name>
agents/              subagents: daily-skills:<name>
templates/           files agents fill in; referenced via ${CLAUDE_PLUGIN_ROOT}
```

## Local Development

```bash
# one-off session with the plugin loaded
claude --plugin-dir /Users/kai/Develop/claude-daily-skills
```

Or install it from this folder as a local marketplace:

```
/plugin marketplace add /Users/kai/Develop/claude-daily-skills
/plugin install daily-skills@daily-skills
```

After editing files, run `/plugin marketplace update daily-skills` (or restart) to reload.

## Adding another command + agent pair

1. Copy `agents/my-agent.md` → `agents/<name>.md`, set `name: <name>`
2. Copy `commands/my-agent.md` → `commands/<name>.md`, set `subagent_type: "daily-skills:<name>"`
3. Add `"./agents/<name>.md"` to `agents` in `.claude-plugin/plugin.json`
