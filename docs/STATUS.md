# Damnation 2026 water effects

The client source observes the local and replicated player capsules in Damnation (2026). A crossing at either passable flag basin or a landing on an existing ski lake can trigger a local spray and expanding foam ring. The effect uses a fixed pool of twelve cosmetic meshes authored with the map. Older map packages skip the effect. Rendering and collision stay under the map's control.

Three Lua 5.4 tests cover the contact math for crossings, ski landings and dry ground. The effect requires the matching private map and a client built with `lua/damnation_water.lua`. Live player-triggered effects still require in-game qualification.

# Complete client release r6

The [2026-11-05 r6 complete playtest release](https://github.com/T24085/T3FrontEndClient/releases/tag/windows-2026.11.05-r6) is published. Its 1,445,721,840-byte ZIP was rebuilt from the pinned, fully inventoried r5 archive plus canonical frontend modules and first-person spectator runtime from commit `577b697d4db1128a0061a1d77e29ae338bcce99f`. All 5,522 declared files passed streamed SHA256 verification, all 22 map fingerprints matched a fresh read of the current server, and all six remote asset digests matched locally. The public download returned HTTP 200 with the expected size, ZIP signature and checksum.

Cooked maps, shared map-fingerprint Lua, original-game inventory and Python/Tk/native runtime binaries remain frozen. All 115 source tests and the exact extracted package's Python/Tk/control smoke checks passed. An extra bounded headless spawn check did not establish ready-player evidence and was stopped at the user's request, with owned process cleanup confirmed; it is not represented as a passing spawn qualification. Existing player spawning is confirmed by the user. Off-site multiplayer, loadout and distinct-player spectator confirmation remain separate. The main README now points to r6. No server update/restart was performed for publication.

# Lobby selection and membership recovery

Controls follow-up 2026-11-05: Automatic lobby/live-match polls now run as background work without disabling action buttons. A click during a background read is queued once and runs after that read; foreground operations still disable duplicate actions. The installed r3 update takes effect when Starter is reopened. The user's existing native game was observed running with `REMOTE_PAWN_READY` and has not been stopped.

Preparation follow-up: The reported wait completed in 210.76 seconds, including about 2 GB of cache verification. A warm file-only preparation still took 72.34 seconds. Profiling found serialized link creation dominated staging. Four bounded file workers now stage independent immutable files, with locked cache accounting/output; the same input/output identity, digest, private runtime and one-use descriptor checks remain. The measured warm preparation improved to 50.71 seconds, with staging falling from 53.83 to 34.89 seconds and zero bulk bytes rehashed. This has not restored 6-10-second cold-launch preparation on the two USB staging/package drives. A rejected native-copy trial was reverted. File-count progress is now displayed while Join waits. All 111 client tests pass, including worker overlap/failure cleanup, exclusive private copying, and progress parsing; no additional native game was launched for these probes.

Follow-up 2026-11-05: A lost map POST response could still clear the pending choice even when the server applied it. The r2 client distinguishes connection failures from server rejections, keeps the selected map visible, and reads fresh server state before retrying an idempotent map update. Three failed connection attempts stop automatic retries while Start remains disabled; choosing again retries. Server rejections retain their ordinary behavior. All 103 client tests pass, including replies lost before and after application, bounded outages, and denied selections. The installed client has the r2 modules with a backup; reopening Starter loads them. This works with the already-active r1 server and does not require a server restart.

2026-11-05: Map choices are queued while refreshes run; the latest choice stays visible until the server confirms it, and Start waits for confirmation. Joining checks the displayed map against the returned match before preparing or launching a game. Startup can resume the same verified device's lobby, Create recovers an existing membership, and closing/leaving releases membership in active and finished rooms. Recovery requires the paired backend update; the client remains compatible with older servers.

Validation: 98 discovered tests pass under Python 3.13.5 with the declared development dependencies, including delayed-reply Tk controls, transport recovery, map checks, and updater rollback. Paired source checks pass. The local installed client received only the three recovery modules with a saved backup and refreshed inventory; map inventories were preserved. Small client/server updater ZIPs were prepared outside Git. The paired laptop server update is now active: live pinned TLS from the installed client confirms recovery enabled, all 22 maps, and no stale membership for the testing device. No native multiplayer game was launched for this change. The separate armor/weapon issue below remains unresolved.

# Current source changes

2026-11-05: Spectating is limited to first person while third person remains incomplete. The viewer starts in first person, restores it after native perspective toggles, and keeps F5/F6 player switching and F7 first-person reset. F8 third-person selection is removed. Launcher help and generated playtest instructions match this policy. Dynamic and desktop builders now include the canonical spectator runtime when the verified input declares spectator support.

Validation: all 95 discovered unit tests pass under Python 3.13.5, including seven Lua 5.4/candidate-building regression checks. The paired source check parses 57 Python sources and verifies ten shared contracts. Local Tk tests require TCL_LIBRARY and TK_LIBRARY to point at that interpreter's installed tcl8.6 and tk8.6 directories. This is source and synthetic candidate validation; a full player package, native in-game qualification, installed-client update and deployment have not been performed for this change. Existing session-recovery work is separate.

# Baseline status

Imported on 2026-11-04 from the existing community starter project and verified source inventories. The active source catalog contains 22 maps. This import does not rebuild packages, alter desktop shortcuts, restart services, or change a live game.

Release `windows-2026.11.04-r5` uses the complete Windows r5 player package. Every one of its 5,521 declared files passed streamed SHA-256 verification, and its 22 map fingerprints match a fresh read-only verification of the current server. Source catalog helpers now retain all 22 map choices, including the eight native map identities. This verifies distribution integrity and content compatibility, not a repair of the gameplay issues below.

The real-player join failure was reproduced: one admitted player remained on staging team 3 while the other spawned. The local correction is preserved on the backend branch `fix/multiplayer-join-loadouts`; it was not deployed at import time. A corrected isolated native run spawned one medium and one heavy client, but its overall qualification timed out before the match-start check completed. Missing weapon boxes in the armor/loadout menu remain unresolved. Do not describe either issue as fully fixed or deployed.

The direct-port-forwarding friend handoff is experimental and separate. It has transport/source checks, not complete off-site native qualification.

Maps: Damnation, HighOctane, Scarabrae, Stonehenge, Snowblind, Rollercoaster, SnowblindBlizzard, HighOctane2026, Damnation2026, Scarabrae2026, Stonehenge2026, Snowblind2026, SnowblindBlizzard2026, Rollercoaster2026, Torment, DangerousCrossing, Drydock, Katabatic, Wavemist, Hollow, Raindance, Moonrise.
