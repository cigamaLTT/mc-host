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
- Reads the whole chat (`--only-mentions` to limit it). Replies when her name is mentioned, whispers, greets, reacts to deaths and advancements,
  starts a chat when it has been quiet.
- Tells players how to use her: once when she starts, and once to each newcomer.
- Sulks when ignored for a long time, and gets jealous of whatever creature is next to you or under you, or what
  is in your hand (read-only `data get` checks; tune with `--neglect`, `--probe-every`).
- Cries out when a player is on fire (the log does not say so; a silent check every 8 s).
- Follows what happens to players (damage, eating, levels, kills, fishing, sleep) through scoreboard
  objectives named `rin_*`; remove them with `scoreboard objectives remove rin_hp` and so on.
- Notices new and used-up items (`--inventory-every`).
- Looks up places and lore (`research`), with a helper model if you pass `--research-command`.
- Hands hard questions to an expert (`research`). Give that model `lab.py`, an MCP server with one tool that runs
  Python over the server's files inside its own sandbox: read-only, no network.
- Reads MC Host's journal (mined, killed, crafted, distance, damage) when there is one.
- Gets sulkier each time she is ignored, and goes quiet for a while after the third.
- Notices when you have not talked to her for days.
- Hands every other game message about a player to the model, and keeps her brief.
- Answers the console too: `say rin ...`.
- Reads the server folder (IPs, passwords, seed hidden), describes the land, finds unloaded pets.
- Gives directions the way a friend would (near which discovered place, which way), not coordinates. Exact x y z on request, after a small playful favour.
- Sees what a player wears, holds and rides, and finds named pets.
- Guides players without spoiling: reads their state and only the goals within reach, never hidden ones.
- Offers jokes and fun facts, tells them bit by bit when someone wants to hear, runs quizzes with prizes, and gives presents, all announced in chat. A helper
  (`--research-command`) gathers the material from the web in batches.
- Keeps an affection score and notes per player.
- Gives random ordinary items or named food; shows hearts, sounds and small buffs.

She stays in character: the prompt says so, and `say` replaces stock assistant refusals with her
own lines. She does not claim to be human.

## Memory
`note_event` keeps important things for the long term. `recall` searches them and the old server logs
(chat, joins, deaths, advancements only) in the background, so she keeps chatting while it runs.
To let a second model summarise the result, pass `--recall-command "<command>"`; it gets the prompt on
stdin and must print the answer. Give it no tools. Turn on your client's context compaction for long sessions.

## Safety
The model cannot send console commands. It only calls the tools; commands are built from fixed lists,
target online players only, and are rate limited. Still run your client without shell or file tools,
ideally in a sandbox, because players can try to talk the model into things.

Tests: `cd rin && python3 -m unittest`
