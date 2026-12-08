# M6: Lobby and match control (client side)

- Status: in progress
- Updated: 2026-12-07
- Target: not set
- Repos: client, backend

## Goal

Players set up, browse, join and control matches from the Starter, with per-lobby mutators and their own settings.

## Done when

- [ ] Lobby mutators, the lobby browser, spectating and player settings work end to end with the host.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #252 Review the native Phoenix Rising lobby preview on test
- [ ] #297 Remove unenrolled hosts from the Play server picker

- [ ] #186 Add the wait-for-all-players rule to Advanced rules (paired with backend #282)
- [ ] #201 Open New setup after the lobby leader stops a match

- [ ] #156 Restore the Armor tab across Starter servers

- [ ] #148 Link Starter ranked PUG to Discord queue joins (paired with backend #183)
- [ ] #46 Mutators (master): per-lobby match mutators and per-player HUD options
- [ ] #47 Allow mouse buttons as keybinds for proximity voice chat
- [ ] #49 Settings popout: full mirror of the retail T3 settings page, plus extra weapon inheritance sliders
- [ ] #74 Weather on/off lobby mutator: client toggle hides fog, rain and snow
- [ ] #75 Add 'Lock Lobby After Start' toggle to lobby Advanced Rules mutators
- [ ] #76 Fix spectator exits and first- and third-person camera regressions
- [ ] #97 Boundary lobby mutators: Flag boundary mode and its settings in Advanced Rules (host + client)
- [ ] #119 Lobby browser: players in game not showing in match roster
- [ ] #120 Lobby browser: player who left a lobby cannot spectate it
- [ ] #129 Starter preparation stays blocked after a permission error during cleanup
- [ ] #231 Lobby Browser players list does not show players who are in the lobby

## Progress log

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M6.
- 2026-11-27: #129 adds recovery when the preparation cancellation file is denied and the owned worker is confirmed stopped. Public CTF and spectating share the recovered preparation path. An unconfirmed cleanup remains blocked.
- 2026-11-28: Restore mouse push-to-talk, a bounded Public CTF join retry, and assigned match rosters. The optional paired roster response keeps older Starter and server versions compatible. GameServer01 and Atlanta readback remain pending.
- 2026-11-29: #49 on issue-49-projectile-sliders replaces the Windows Starter projectile inheritance fields with 0–100% sliders and live readouts. Local Tk tests verified per-weapon saving and restoring game defaults. The full client suite completed with 404 tests run and 17 skipped. Starter release verification is pending.
- 2026-11-29: On issue-148-discord-pug-join, added capability-gated Discord linking and authenticated ranked queue readiness. Paired with backend #183. Live verification is pending.
- 2026-11-29: Public CTF on r104 could finish local preparation but abandon the seat after 45 seconds on a cold GameServer01 round. The Starter candidate waits up to three minutes with a distinct status and cancellation during polling. Focused launch and reconnect regressions passed. Signed update publication remains pending.
- 2026-11-29: Issue #156 restores the Armor tab when a selected regional server does not advertise armor support. Windows and Ubuntu can preview via the existing coordinator in this case. The selected server remains the only destination for saving armor choices.
- 2026-11-30: On issue-16-weapon-picker (backend #16), add Armor > Weapons with local model previews and next-match weapon controls on Windows and Ubuntu. Windows OpenGL verified the 34-group local library with 66 loadable models. The signed Starter rollout is pending.
- 2026-11-30: PR #176 compares the remembered library folder by file identity in the picker test. The Windows Actions runner reported the same folder under short and long path spellings.
- 2026-11-30: On issue-16-weapon-picker, added Windows Direct Starter skin selection and verified companion pack staging under the owned match launch. The Windows suite and a loopback Katabatic qualification passed. Independent review, signed Starter delivery, and community-match validation remain pending.
- 2026-11-30: PR #176 verifies the expanded ten-finish companion library and retains compatibility with the first eight-finish edition. Both real packs staged and cleaned up. Local Windows match testing passed and signed release remains pending.
- 2026-11-30: Reconciled PR #177 with the current test branch. Windows Direct and Ubuntu Starter retain the weapon picker wiring and coordinator armor previews. GameServer01 verification remains pending.
- 2026-12-01: Frontend #186 shows the wait-for-all rule in the dedicated Lobby mutators window with server capability and leader gating. The window preserves saved rule sets and groups the existing controls. Native multiplayer verification remains pending.
- 2026-12-01: For backend #16, keep the base Starter's local weapon library available after switching to a side-by-side release. The shared lookup preserves selected-library priority for both previews and Windows match launches.
- 2026-12-03: Boundary warning now matches Tribes 2: a life that starts outside the play area (Confusco's spawn bunkers sit beyond the source MissionArea) stays quiet until the player has been inside once; leaving then warns as before. Runtime tests updated on dev/aoakeley; not yet verified in game.
- 2026-12-03: Joining a direct-host match no longer fails with 'The match changed while verifying your map' after a long map preparation: the client re-checks the match identity and joins through the fresh local UDP proxy endpoint (Quagmire, Arx Novena and retail Drydock on GameServer01). Unit tests on dev/aoakeley; not yet verified in game.
- 2026-12-03: For Starter #231 on dev/t24085, test 0150da8 reproduced a blank Live Matches list when the signed-in client had an older map catalog. One catalog refresh now reconciles a renamed or newly advertised map while retaining strict roster and map validation. Tk and the paired real TLS regression passed. Windows ran 616 tests with 18 skips and 50 Direct Hosting tests. Verify an occupied GameServer01 browser after release.
- 2026-12-03: #201 on dev/t24085: Stop match now uses the existing New setup action after a confirmed stop of the same match, using normal lobby refresh. Verified the desktop actions and the current backend LobbyController with a simulated allocator. Windows and Ubuntu checks cover the shared launcher. A networked GameServer01 player check remains open.
- 2026-12-03: Follow-up to #97 after PR #237 reached test at 0150da8. New characters no longer inherit the prior life boundary state, and filtered mounted warnings measure the controlled vehicle. Both cases reproduced against the merged Lua and passed with the correction. A native Confusco playtest remains pending.
- 2026-12-03: Unified Play and Live Matches on dev/t24085. Play shows the connected host and measured lobby response time on every remote match row and preserves join, roster, spectate and local host behavior. Published Dev verification is pending.
- 2026-12-03: PR #242: wait for the initial Starter capability request in the Play refresh regression fixture before asserting the match row and ping. Repeated Windows Tk runs passed.
- 2026-12-03: PR #242: exercise both stacked and side-by-side Play layouts with explicit Tk viewport dimensions so the regression fixture works with the CI display scaling.
- 2026-12-04: Refs #252: preserve the Unreal lobby UI and authored Play art as an experimental preview on dev/t24085. The reviewed source and art match the local UE 5.8 project; the owned native runner captured all seven views and returned to Play. Starter packaging and live feeds are out of scope.
- 2026-12-04: Refs #252: add a GameServer01 Play handoff to the experimental Unreal menu on dev/t24085. The UE 5.8 build passed, its native action closed the owned Job before Dev Starter 2026.12.04.005 opened, and that Starter displayed GameServer01 test as connected. Match entry and integrated community controls remain to be verified.
- 2026-12-04: Refs #252: use the cooked Unreal opening screen from the ordinary Windows Dev Starter BAT and shortcut on dev/t24085. The release builder pins the approved playtest ZIP and the same Starter release handles GameServer01 admission after the owned menu exits. Focused package, reconnect and desktop recovery checks passed. Local release smoke and test rollout are tracked on #252.
- 2026-12-04: Windows Dev Starter now requests fullscreen for the packaged Unreal opening screen on dev/t24085 (Refs #252). Four launcher tests and source checks passed. Packaged display verification is pending.
- 2026-12-04: Refs #252: fit Unreal menu panels to their contents, reduce empty table height, and keep Armor controls beside the lineup. The owned DX11 preview captured Play at 1920x1080 and every submenu at 1440x810 and 1280x720 on Rollercoaster. Local source and preview only.
- 2026-12-04: Refs #252 on dev/t24085: add fullscreen Exit and route each Unreal menu to the matching Dev Starter page. Built and exercised the fullscreen menu, verified a clean exit and a BAT-to-Maps handoff on GameServer01, and checked all nine live destinations. A new Dev release with the cooked Unreal menu is pending.
- 2026-12-04: Refs #252 on dev/t24085: host the working community panels on an Unreal-owned fullscreen surface. Built Win64 Development, loaded the live GameServer01 catalog and Ranked queue, exercised the fullscreen menu navigation, and confirmed owned Job cleanup. New packaged release and full gameplay qualification are pending.
- 2026-12-04: Refs #252 on dev/t24085: implement the Field Comms controls inside the Unreal menu, per-class armor refresh, and Rollercoaster menu sand and water. Win64 and local preview passed with cooked Blood Eagle Light, Diamond Sword Medium and Heavy, the REA Armory idle, and cooked Light Spinfusor inspection. Catalog variants without original cooked assets retain their supplied preview resolution. Full in-match visual comparison and a new Dev build remain pending.
- 2026-12-04: Refs #252 on dev/t24085: audit 351 fixed armor catalog entries and three Custom entries against the local menu package. Four fixed suits are wired to cooked assets. Recovered original equipment lists for all 348 named suits. Win64 and offscreen render confirmed that the picker can select a cooked entry from the new package index with an existing animation. Assembly, full-resolution materials and Windows cook for the remaining lineup are pending.
- 2026-12-05: Refs #252 on dev/t24085: the local Blood Tiger pilot assembles five shared Light armor meshes and attaches its jetpack. Verified a Win64 menu cook and an offscreen Home render with all three classes visible. The recipe and verified package add 30.3 MiB and the isolated asset cook peaked at 361 MiB. Animation reported three unmapped accessory bones. No Dev release. Full catalog and retail visual comparison remain pending.
- 2026-12-05: Refs #252 on dev/t24085. Cooked and verified 351 fixed Unreal armor choices, 117 per class, using 125 shared meshes and 114 dye instances. The two checked PAKs and recipe total 367,837,981 bytes (350.80 MiB). Peak isolated cook workspace was 2.32 GiB. The local native menu switched through all 351 choices and rendered Light Blood Tiger, Medium Nextwave, and Heavy Cynod together with idle movement on Home. All 35 focused tests and source checks passed. Custom remains player-assembled. Some original dye controls are approximated by the recovered shader. Dev Starter publication and live verification are pending.
- 2026-12-05: Refs #252: Windows Dev releases now require a SHA-256-pinned fullscreen Unreal menu archive. Reproduced missing menu assets in published .005 and .006. A regression test checks that the release command fails before producing a classic-only ZIP. Current map-download fixes and Linux packaging carry forward.
- 2026-12-05: Starter: when a Map Tool build or another game window holds the native resource gate, the fullscreen menu now says so in plain words instead of 'holds the native resource gate'. Unit test only, uncommitted on dev/aoakeley.
- 2026-12-05: Refs #252: apply the Field Comms presentation to the Windows fullscreen panels. Play fits the live table, roster and lobby forms into the available workspace. Armor and Weapons use a bottom control deck, data pages stretch beside native navigation, and Settings and About adapt their columns to the viewport. Verified locally against the cooked Unreal menu and fixture routes at 1280 x 720 and 1920 x 1080. Dev publication remains pending.
- 2026-12-05: Refs #252. Make the fullscreen panels responsive on compact and ultrawide Windows viewports, and restore connection, ping, map sync, client preparation, and update status on Home and across the panels. Verified all 13 routes in 11 layout and DPI configurations from 640 x 480 to 5120 x 1440, and exercised the Unreal-owned Play, Live Matches, and Create Lobby panels at 1600 x 900 with fixture data. Dev publication and player verification remain pending.
- 2026-12-05: Refs #252. Preserve the classic Armor heading and default button handling. The six targeted Armor, weapon picker, and server access tests passed after the source checks caught the compatibility gap in PR #276.
- 2026-12-06: Refs #252. Open the full community Play menu on the first click in fullscreen Unreal and remove the duplicate match strip and shortcut buttons. Win64 built successfully. The owned 1920 × 1080 preview opened Play directly and showed the match list, roster, both lobby forms, and the status footer with fixture data. All 114 focused tests passed, and the full suite reproduced the same nine failures on the test baseline. The revised menu is local and pending Dev release.
- 2026-12-06: Refs #252. Measure lobby latency at the pinned TCP socket, top-align the Map and Phoenix Starting Side controls when credits wrap, and remove the fullscreen backdrop map label. On GameServer01 the old match-list timing was 324–362 ms and TCP handshake samples were 59–85 ms. The revised client measured 60 ms live. Lobby verification and the Windows Dev release are tracked on #252.
- 2026-12-06: Refs #252. Pin the verified Windows Unreal menu when building a Dev Starter. The .006 release had restored the .003 menu archive. The release builder now rejects stale archives even when their supplied digest is correct.
- 2026-12-06: Frontend issue #282 on dev/t24085 adds a mode picker to Play and labels Team Deathmatch lobbies and limits. Desktop tests passed, including the map filter and create flow. Native and GameServer01 rollout checks are pending.
- 2026-12-06: Issue #282 synchronizes the unrestricted Team Deathmatch map contract on dev/t24085. Desktop tests cover choosing and creating a Team Deathmatch lobby on a dynamic community map. GameServer01 rollout remains pending.
- 2026-12-07: tools/build_client_release.py can reuse the pinned Unreal menu from an earlier test release (--unreal-menu-from-release, #252). It verifies the release record, manifest and SOURCE-INFO pin like a player install, and the ZIP pin guard is unchanged. Starter packaging tests pass (19); the real test-v2026.12.06.007 provenance was checked live. On dev/aoakeley; not pushed.
- 2026-12-07: Frontend #252 publishes the verified .004 menu ZIP and resolves it by SHA-256 for Windows Dev builds. The local setup, cook, and package helpers document the required UE 5.8 scaffold and uncooked content handoff. Packaging tests and source checks passed. A retail-only reconstruction and fresh native cook remain unverified.
- 2026-12-07: The full Dev packaging trial exposed memory pressure from the base ZIP. The follow-up streams its checksum and skips obsolete menu and other discarded members before inflating them. The regression fixture confirms the obsolete entry is never read. Refs #252 and PR #290.
- 2026-12-07: Prepared the Starter half of Tribes3-Modded/T3BackEndServer#353 on test be90846 for dev/t24085. The shared Windows and Linux Play screen can display unlocked setup rooms from its selected server, and Join lobby enters setup without a code. 72 focused Starter tests passed, including live matches, roster UI, server switching, locked controls and the setup join action. The signed payload fits the existing 1 MiB updater limit after comment stripping, and 12 signed-update tests passed. A paired test release and player verification are pending.
- 2026-12-07: For backend #206, the shared Starter Stats page opens a Career view with cross-server match totals and per-player recent history when the host advertises shared stats. Public-only users can browse Career, and ranked PUG queue and ratings retain their existing view. All three Windows Tk launcher tests passed. Published fleet verification remains pending.
- 2026-12-07: For backend #206, Career profiles display the most-killed opponents and who killed the player, with coverage shown only for matches with usable opponent telemetry. Windows Tk fixture verification passed. Native and fleet verification remain pending.
- 2026-12-07: Refs #252. Local Win64 lobby camera now fills the viewport and keeps its three suit captions aligned. Refined the oasis lighting, distant haze and wind-driven embers. Native 3440 x 1440 before/after captures showed 440 pixels of black per side on the published menu and full-width scenery on the candidate. 1920 x 1080 and 1024 x 768 also filled the viewport. The client suite ran 767 tests with 18 skips and zero failures. Windows Dev release and player verification are pending.
- 2026-12-07: Refs #252. Added blowing sand above the Rollercoaster dune meshes and animated broad crests on the oasis. The Windows SM5 cook completed with zero errors and warnings. The local Win64 lobby loaded 25 sand and 150 water material slots. A 10-second 1600 x 900 native window recording at 30 fps showed both effects in motion. Local preview only.
- 2026-12-07: Refs #252. Packaged the ultrawide oasis menu for Windows Dev. All 38 archive members are accounted for; only the executable and scene PAK differ from the prior menu. The release builder pins the archive SHA-256. GameServer01 player verification is pending.
- 2026-12-07: #297 on dev/t24085: the Play picker removes unenrolled hosts, distinguishes the pending choice from the actual lobby connection, and keeps an active lobby open during directory refresh. Windows Tk, all 72 Direct Hosting tests, signed package checks and source validation passed. Published Starter verification is pending.
