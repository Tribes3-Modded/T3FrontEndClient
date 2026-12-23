# Tribes 3 Mod Community Edition: Phoenix Rising

Phoenix Rising is a community mod and launcher for TRIBES 3: Rivals. Create private Capture the Flag lobbies, join Public CTF, or spectate a live match. The same community service supports the Windows launcher and the native Ubuntu launcher preview.

[Download and play](#download-and-play) · [Source preview](#source-preview) · [Starter screenshots](#starter-screenshots) · [Map gallery](#map-gallery) · [Developer setup](#developer-setup)

![Rollercoaster 2026 authoring preview with turquoise oasis water between sandstone dunes](docs/media/rollercoaster-oasis.webp)

*Rollercoaster (2026) · Oasis and dune authoring preview.*

## Download and play

Install TRIBES 3: Rivals in Steam and sign in. Get a current player package or invitation from your host or playtest organizer.

Download from the [release page](https://github.com/Tribes3-Modded/T3FrontEndClient/releases): the latest release is Stable, pre-releases are Beta (Dev). Each release page has these same steps.

### Install on Windows

1. Install **TRIBES 3: Rivals** in Steam and sign in to Steam.
2. Download `Phoenix-Rising-Starter-Windows.zip` (Beta: `Phoenix-Rising-Starter-Windows-Dev.zip`).
3. Extract the whole ZIP to a new folder. Keep the **Client Files** folder beside `Start Phoenix Rising.bat`.
4. Run `Start Phoenix Rising.bat`. It checks your Steam copy of TRIBES 3 on first use and opens the in-game menu. Windows needs no Steam launch option.

Keep using the same folder: the Starter updates itself.

### Install on Linux

1. Install **TRIBES 3: Rivals** in Steam and sign in to Steam.
2. Download `Phoenix-Rising-Starter-Linux.run` (Beta: `Phoenix-Rising-Starter-Linux-Dev.run`) to your Downloads folder.
3. Open a terminal and run:

```sh
sh ~/Downloads/Phoenix-Rising-Starter-Linux.run
```

4. **First install only** (or after installing to a new folder), save the Steam launch option:
   1. In the Phoenix Rising Classic launcher, click **Steam Setup** in the left sidebar, then **Copy Launch Option**.
   2. In Steam: Library → right-click **TRIBES 3: Rivals** → **Properties**.
   3. **Compatibility:** tick "Force the use of a specific Steam Play compatibility tool" and pick a Proton version.
   4. **General → Launch Options:** paste the whole line, including `%command%` at the end, replacing anything already there. Close the window.
   5. Close the launcher and start Phoenix Rising again; it opens the in-game menu.

The launch option line looks like this:

```
/bin/sh '<install folder>/Start Community Starter.sh' --ubuntu-dispatch %command%
```

**Steam Setup → Copy Launch Option** gives the exact line for your install.

Without this line you get the Classic launcher instead of the in-game menu. Updates and Stable/Beta switches made from inside the Starter keep it. Update from inside the Starter: running a newly downloaded installer creates a new versioned folder, and you would have to redo Steam Setup. [Desktop shortcut and troubleshooting](docs/LINUX_NATIVE_LAUNCH.md)

The launcher verifies the original Steam files on first use and can reuse verified files later. An enrolled launcher receives signed updates for its platform and verifies required maps from the host.

The [GitHub Community Starter r12 prerelease](https://github.com/T24085/T3FrontEndClient/releases/tag/windows-2026.11.08-r12) contains the November 8 Windows and Linux/Proton packages. Use the instructions and server access for that release.

## Play and spectate

- **Lobbies** — Create a lobby or join by code. The lobby shows Children of The Phoenix and Diamond Sword. The host controls available maps, rules, and spectator access.
- **Public CTF** — Join an open team or request a balanced seat when the host offers Public CTF. Bots fill open playing slots and players can vote on the next map.
- **Server Browser** — Browse live matches and select **Spectate** when seats are available.
- **Maps, Armor, and Settings** — Browse the host map catalog, preview and save armor choices, and configure supported options such as proximity voice and keybind import.

## Current release source

The November 22 Direct rollout was verified with Windows Starter r76 and Ubuntu Preview 7 signed update 9. The changes added team selection and rosters for Public CTF on both platforms and kept the map catalog visible during downloads.

| Platform | Published source |
| :--- | :--- |
| Windows Starter r76 | [Windows release changes](https://github.com/T24085/T3FrontEndClient/commit/c13f455fc92f119fbdc6cd30d8e7e49392b4a6f5) |
| Ubuntu Preview 7 update 9 | [Ubuntu release changes](https://github.com/T24085/T3FrontEndClient/commit/34efaa9) |

The [paired backend](https://github.com/T24085/T3BackEndServer) documents host setup and the server components used for the rollout.

## Source preview

The November 24 source sync brings together the ranked launcher, Starter skins,
native Ubuntu handoff changes, radar and mission-boundary client support, and
water splash fixes in the [current client preview](https://github.com/T24085/T3FrontEndClient/tree/sync/current-source-2026-11-24).
See the [paired host preview](https://github.com/T24085/T3BackEndServer/tree/sync/current-source-2026-11-24)
and the [client validation notes](https://github.com/T24085/T3FrontEndClient/blob/sync/current-source-2026-11-24/docs/STATUS.md).

- [Bot training and dashboard source](https://github.com/T24085/T3FrontEndClient/tree/sync/2026-11-24/feat/local-bot-training/tools/bot_training)
- [Regional Starter](https://github.com/T24085/T3FrontEndClient/tree/feat/regional-friend-host)
- [Native Ubuntu join diagnostics](https://github.com/T24085/T3FrontEndClient/tree/sync/2026-11-24/feat/native-ubuntu-starter)
- [Rust and Unreal client experiments](https://github.com/T24085/T3FrontEndClient/tree/feat/rust-unreal-client)
- [November 24 worktree snapshots](https://github.com/T24085/T3FrontEndClient/branches/all?query=sync%2F2026-11-24)

Use **Download and play** for the published installers.

## Starter screenshots

| Private lobby | Live matches |
| :--- | :--- |
| [![Clan Wars Starter showing team rosters, map selection, and match rules](docs/media/starter-lobby.png)](docs/media/starter-lobby.png) | [![Clan Wars Starter listing live maps, players, and available spectator seats](docs/media/starter-live-matches.png)](docs/media/starter-live-matches.png) |
| Assign teams, pick starting sides, and configure rules offered by the host. | Select a match to watch. Use **F7** for first person, **F8** for chase view, and left or right click to switch players. |

*Starter screenshots use sample players, lobby codes, and matches.*

## Map gallery

| Stonehenge (2026) | Snowblind (2026) |
| :--- | :--- |
| [![Aerial view of the northern lake chain on Stonehenge 2026](docs/media/stonehenge-northern-lakes.webp)](docs/media/stonehenge-northern-lakes.webp) | [![A turquoise lake surrounded by snow-covered slopes on Snowblind 2026](docs/media/snowblind-winter-basin.webp)](docs/media/snowblind-winter-basin.webp) |
| Northern lakes across the valley. | Winter basin and layered snow terrain. |

| Damnation (2026) | Scarabrae (2026) |
| :--- | :--- |
| [![Damnation 2026 flag basin from water level with a stone structure ahead](docs/media/damnation-basin.webp)](docs/media/damnation-basin.webp) | [![Scarabrae 2026 authoring preview with a lake below wooded slopes](docs/media/scarabrae-lake.webp)](docs/media/scarabrae-lake.webp) |
| East basin from an in-game water test. | Lakeside terrain and forest authoring preview. |

| High Octane (2026) | Heavy Bolt playtest |
| :--- | :--- |
| [![Bright green acid shoreline on High Octane 2026](docs/media/high-octane-acid.webp)](docs/media/high-octane-acid.webp) | [![First-person Heavy Bolt view facing a floating base during an isolated playtest](docs/media/heavy-bolt-playtest.webp)](docs/media/heavy-bolt-playtest.webp) |
| In-game acid pool and shoreline. | In-game capture from a weapon and effects test. |

## Developer setup

New here? Follow [CONTRIBUTING.md](CONTRIBUTING.md), from access to your first merged pull request.

The client repository contains the desktop launcher, player preparation and storage cleanup, signed updates, map sync, and client-side Lua for weather, radar, lighting, and spectating. Clone the [paired backend](https://github.com/T24085/T3BackEndServer) beside this checkout to validate shared protocol files.

Use Python 3.13 and run these commands from the repository root.

```powershell
python -m pip install -r requirements-dev.txt
python tools/check_source.py --peer ../T3BackEndServer
python -m unittest discover -s . -p "test_*.py" -v
```

[Development and release inputs](docs/DEVELOPMENT.md) · [Player release verification](docs/PLAYER-RELEASES.md) · [Current validation and known issues](docs/STATUS.md)

Game binaries, cooked maps, and private configuration are supplied separately. The gallery includes playtest captures and editor previews from different development builds. See the release notes for the contents of a particular download.
