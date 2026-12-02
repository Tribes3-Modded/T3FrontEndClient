# M8: Self-hosting, local play and environments (client side)

- Status: in progress
- Updated: 2026-12-01
- Target: not set
- Repos: client, backend

## Goal

Players can host and join locally, Starter updates stay verified, and development, test and production stay apart.

## Done when

- [ ] Local play works from the Starter.
- [ ] Starter updates stay on the verified sync path.
- [ ] Development, test and production Starters run side by side without affecting each other.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #78 Local play: start a local host from Starter and join it from the server list
- [ ] #89 Keep signed Starter releases on the verified per-map sync path
- [ ] #123 Starter: environment-aware installs (development, test, production) with separate feeds and servers
- [ ] #151 Full Starter release built to the release contract (test-v tag, starter-install.json, no bundled maps, v3 icons)
- [ ] #170 Starter version label too long for the sidebar: the end is cut off
- [ ] #172 Release switch downloads every file and shows no progress
- [ ] #179 Old Starter bridge update: move r105/r106 installs to the newest stable release
- [ ] #181 Starter offers a newer release on every start even when no server of its channel runs it

## Progress log

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M8.
- 2026-11-28: `feat/regional-server-picker` adds server selection in Windows and Linux Starter using the configured coordinator directory and host-bound enrollment (Tribes3-Modded/T3BackEndServer#23). The selected host owns the browser, lobby and match connection. Live regional gameplay remains pending.
- 2026-11-28: Branch issue-23-atlanta-default selects the listed, enrolled Atlanta server when the Clan Wars Windows and Ubuntu Starter open, so Create Lobby starts there. GameServer01 remains available through the selector and on fallback. Direct Hosting tests covered Create Lobby routing and fallback, and the live directory returned Atlanta. Native join and signed feed rollout remain pending.
- 2026-11-28: For #89, reproduced the slow r102 local cache scan and added per-map status updates and progress. Enabled explicit downloads once the verified map index arrives, even while local checks continue.
- 2026-11-29: Store-first map downloads (T3BackEndServer#202, dev/aoakeley): MapSync fetches each map file from the host's advertised content store (capability contentStore) and falls back to the host for the same hash; every file is still checked against the host's manifest, redirects are refused, and three misses in a row switch the store off until the next connection. map_sync_contract.py synced with the backend. 425 client tests pass; live: five real files downloaded from the public R2 store with the host connection disabled. Not released in a Starter build yet.
- 2026-11-29: Tracking only, no change: dev/aoakeley commits for M8 reached test in #155's squash merge (243436d), so their hashes still show on the branch. Merging this PR with a merge commit ends that.
- 2026-11-29: Version awareness phase 3 (T3BackEndServer#190, dev/aoakeley): release_contract.py shared with the backend; code_sets.py reads this Starter's RELEASE.json and the server's announced release and works out which client code set the server needs; the launcher records it and tells the player when theirs differs. 429 tests pass. Switching code sets (phase 4) not built yet.
- 2026-11-29: Version awareness phase 4 (T3BackEndServer#190, dev/aoakeley): release_installs.py keeps side-by-side Starter releases as complete trees of hard links into one hash-addressed file store (a second release costs only its changed files), pinned by a starter-install.json record signed with the existing Starter key; the base Starter starts the selected release (a release never redirects); the launcher offers once to switch to the server's release and back to stable. 438 tests pass. Not yet published: no release has an install record or client manifest until the release tool (phase 5).
- 2026-11-29: Release trust is GitHub only (DeadManWalking, T3BackEndServer#204): starter-install.json is plain JSON fetched only from the GitHub release (redirects limited to GitHub hosts) and pins the client manifest hash; no signing key. Store downloads now wait out 429/503 (r2.dev rate-limits: 58 refusals in ~4,500 requests during a check) instead of counting them as misses. 439 tests pass.
- 2026-11-29: Server group without a coordinator (T3BackEndServer#205, dev/aoakeley): player_identity.py and server_group.py plus servers/server-group.json shared with the backend; group_connect.py loads the built-in list, refreshes it from Cloudflare and keeps the last good copy, and logs players in to listed servers by key. The Direct Starter joins Atlanta by key first and falls back to the invitation and GameServer01; the server picker lists the group and logs in by key, falling back to a coordinator ticket for servers not yet updated. build_desktop_client.py now ships the release and server-group modules (phase 3/4 modules were missing: a built Starter would have failed on connect), guarded by a test. 441 tests pass.
- 2026-11-29: Starter checks GitHub for updates at startup (T3BackEndServer#205): three seconds after opening, the launcher asks the public client repo for the newest release of its channel (stable via the latest-release link, test via the releases list) and offers once to switch through the side-by-side installer; offline or GitHub down, it keeps playing on its release. 442 tests pass.
- 2026-11-30: Full Starter release (#151): Panda built r107 from main af93b13 (14 Windows / 19 Linux maps bundled, untagged, rendered test pending). The release contract was posted on #151 and T3BackEndServer#190: build from test as test-v2026.11.30.001 with starter-install.json, no bundled maps, the v3 icons (#159) and the server-group/release modules; the signed r107/r38 feed update may ship separately but must not carry test code. A local test-branch client copy played on GameServer01: converted-T2 interiors switch to emergency lighting and back.
- 2026-11-30: Full Starter release (#151, dev/aoakeley): tools/build_client_release.py builds the release Starter (pinned base, source as the feed and build_direct.py package it, v3 icons, retail maps only, server list from T3ServerGroup), with starter-install.json and the store manifest. A fresh 31 MB install played on GameServer01 by player key. Fixed on the way: stale lib/dynamic_destination.py, unsigned launcher EXE left out (antivirus), Direct entry now starts chosen releases, Starters log in only to their own environment's servers, GameServer01 UDP range. Not yet: publish step.
- 2026-11-30: Release Starter layout (#151): Phoenix-Rising-Starter-Windows.zip with only Start Clan Wars.bat in its root and everything else in Client Files (desktop.ini dropped); fixed name so the stable latest/download link never changes. Windows only for now; Linux placeholders on the release page.
- 2026-11-30: Release checksums (T3BackEndServer#216): the Starter's SHA256SUMS.txt is written with LF endings so Linux sha256sum -c reads it.
- 2026-11-30: Phoenix Rising branding (#166): releases ship Start Phoenix Rising.bat; window, sidebar and Windows app ID say Phoenix Rising and the v3 icon is no longer overridden by the old Clan Wars icon.
- 2026-11-30: #166: release-built Starters offer once to create a Phoenix Rising desktop shortcut (.lnk with the v3 icon, Windows only; Linux will need its own method or none). The Direct Starter now also schedules the startup check for a newer release of its channel, which only the older Community Starter path did.
- 2026-11-30: Starter ZIP name says the channel (T3BackEndServer#221): Phoenix-Rising-Starter-Windows-Dev.zip for dev releases, Phoenix-Rising-Starter-Windows.zip for stable.
- 2026-11-30: #170: the Starter's version label reads 'Dev build <version>' or 'Release <version>' so it fits the sidebar (the end of '(pre-release)' was cut off).
- 2026-11-30: #172: a release switch reuses the files the install already has (base Starter and installed releases, checked by size and SHA-256), so it downloads only what changed; the window shows checking, 'Downloading <release>: n of N files' and starting. Found when a fresh 005 Starter switched itself to 006 on GameServer01 (it worked, but fetched all ~1,069 files silently).
- 2026-11-30: #173: the shared map package check (compare_map_packages.py, root and lib copies) ignores unlisted files under content/Community/SoundPacks/, paired with T3BackEndServer#230, which blocked every match start on GameServer01. Client suite and paired contract check pass on dev/aoakeley; no Starter downloads packs yet.
- 2026-11-30: #179: bridge for old Direct Starters. starter_bridge.py and tools/build_starter_update.py --bridge build a last Direct revision in which only direct_client.py changes; it installs the newest stable release and hands over to it. Verified on an untouched r106 install: its own updater accepted r107 (signature check replaced; the certificate is not on this PC), and under its own Python the bridge installed v2026.11.30.011 from the real GitHub release and content store (35 of 1075 files downloaded) and handed over on a second start. Not verified: a signed revision through a live feed, and the new Starter actually starting from the old shortcut. dev/aoakeley.
- 2026-11-30: #181 opened: a release Starter offers the newest published release of its channel on every start, even when no server of that channel runs it (seen Dec 1 when a test release was published before the test server was updated). Not started.
- 2026-12-01: #172 follow-up: the Server Browser hid the Play panel that contained release switch progress. The desktop now shows the check, download, restart, and failure messages in a status bar shared by every panel. A Windows Tk test reproduced the hidden status and exercises the mapped progress, failure, and restart messages at the minimum window size.
- 2026-12-01: #181: Prepared for dev/t24085 from test at 0d206d2. Starter offers the connected host release after capabilities arrive, and ignores a queued or accepted offer if the host has since announced a different release. Removed the independent GitHub startup offer. The full 495-test suite passed (17 skipped), both generated launcher payloads compiled, and all 19 paired contracts passed. Windows Dev release and player verification are pending.
- 2026-12-01: #170: Reproduced clipped Dev and Stable labels in published Windows packages with scaled Tk fonts. The sidebar label now fills its allotted width and wraps the full version when needed. Both package fixtures passed at 100%, 125%, and 150% scaling, and the full 495-test suite passed with 17 skips. Staged against test 0d206d2 for a standalone review after #181. Published build and player check pending.
- 2026-12-01: For #181, dev/t24085 passes the selected server identity across a release restart. The new Starter tries that server first within its channel. The multi-server regression and isolated picker checks passed. Published release and player verification remain pending.
- 2026-12-01: Client #173 packages the map catalog and matching verifier together. The retail-only Starter can verify its runtime inventory without a cooked content folder. Optional sound packs leave fingerprints unchanged, and unrelated unlisted files still fail verification.
- 2026-12-01: Client #173 packages the map catalog, matching verifier and boundary validation together. The retail-only Starter can verify its runtime inventory without a cooked content folder. Optional sound packs leave fingerprints unchanged, and unrelated unlisted files still fail verification.
- 2026-12-01: Client #172: verify cached release objects and restore damaged installs before reuse. Healthy installed releases remain usable offline. A broken selected release falls back to the base Starter and can be repaired on the next switch. A packaged Dev restart and player check are pending.
