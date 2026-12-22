# MC Host

A web panel for running Minecraft servers on your own machine, in the spirit of Pterodactyl or Crafty Controller but without the setup. It's plain Python 3 with no dependencies.

The interface is in Vietnamese.

## Running

```sh
./mc-host.sh          # start the panel and open http://localhost:8765
./mc-host.sh status
./mc-host.sh stop     # stops the panel only, game servers keep running
./mc-host.sh clean    # remove leftover files, asks before each one
```

Game servers run detached from the panel, so restarting the panel never takes a server down.

Java is picked automatically per Minecraft version from the system and from Prism Launcher's downloaded runtimes.

## Server types

| | |
|---|---|
| Vanilla | Mojang |
| Paper, Purpur, Folia | PaperMC / Purpur API |
| Spigot | built locally with BuildTools (needs git) |
| Fabric, Quilt | official installers |
| Forge, NeoForge | official installers |
| Velocity, Waterfall, BungeeCord | PaperMC / SpigotMC |
| Bedrock Dedicated Server | Minecraft download API |
| Custom jar | anything else (Mohist, Arclight, ...) |

A server can also be created from a world `.zip`, a Modrinth modpack (search or `.mrpack`), or an existing server folder. Imported maps and folders are inspected first for version, datapacks and resource packs.

## Features

- Start / stop / restart / kill, live console with command history, CPU / RAM / player graphs
- Every `server.properties` option with descriptions, MOTD preview, server icon, resource pack hosting
- Gamerules read from and written to the world, applied live if the server is running
- Plugin / mod / datapack install from Modrinth, with dependencies and update checks
- File manager: edit, upload, download, zip / unzip
- Players: ops, whitelist, bans, kicks (editable while the server is offline)
- Backups while running, restore, retention, and an optional autosave on shutdown
- Scheduled backups, restarts with in-game warnings, commands and announcements
- Incremental sync of server folders to Google Drive (or any rclone remote)
- Auto-start and auto-restart after a crash
- Optional password and LAN access

## Notes

- Open the server port in your firewall for LAN play. Bedrock needs TCP and UDP on the same port, plus UDP 7551 to show up in the LAN list.
- If the machine's IP changes while a server hosts a resource pack, restart that server. A fixed DHCP lease avoids this.
- Forge / NeoForge for 1.x are installed with Java 8 because their installers fail on newer Java; the server itself runs on the version it needs.
- Forge 26.2 (65.1.7) crashes as a dedicated server due to a Forge bug.
- CurseForge isn't supported since it requires an API key.

## Data layout

```
data/maps/<id>/      one folder per server: config, state, server/, rp/
data/backups/<id>/
data/jars/           shared vanilla server jars
data/tools/          BuildTools, Quilt installer
```

## Tests

```sh
python3 -m unittest discover -s tests
```
