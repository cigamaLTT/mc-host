# Rin: a tsundere companion for your Minecraft server (MCP)

`mcp_server.py` is a stdio MCP server, pure Python. Plug it into any model whose client speaks MCP,
and give the model `persona.md` as its prompt. It needs a server run by MC Host
(`console.log` + `console.fifo`).

```json
{"mcpServers": {"rin": {"command": "python3",
  "args": ["rin/mcp_server.py", "--server", "data/maps/<id>/server", "--state", "data/rin"]}}}
```

The client must allow a tool call to run longer than `--wait` (3000 s by default).
Add `--components` for Minecraft 1.20.5+.

## What she does
- Replies when her name is mentioned, whispers, greets, reacts to deaths and advancements,
  starts a chat when it has been quiet.
- Tells players how to use her: once when she starts, and once to each newcomer.
- Keeps an affection score and notes per player.
- Gives random ordinary items or named food; shows hearts, sounds and small buffs.

She stays in character: the prompt says so, and `say` replaces stock assistant refusals with her
own lines. She does not claim to be human.

## Safety
The model cannot send console commands. It only calls the tools; commands are built from fixed lists,
target online players only, and are rate limited. Still run your client without shell or file tools,
ideally in a sandbox, because players can try to talk the model into things.

Tests: `cd rin && python3 -m unittest`
