# M4: Sensors, radar and minimap (client side)

- Status: in progress
- Updated: 2026-12-30
- Target: not set
- Repos: client, backend

## Goal

The client radar and minimap show what the host's sensors and power state allow.

## Done when

- [ ] Radar follows sensor power, and the minimap shows no duplicate or stale markers.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #1037 Keep the playfield-centred minimap background visible

- [ ] #34 Minimap flag icons at home, while carried, and after a drop
- [ ] #52 Duplicate minimap flags and stale player chevron colors during a match
- [ ] #510 Minimap opens zoomed in 1.5x on Map Tool maps (zoom factor not frame-relative)
- [ ] #63 Team radar goes offline on the client while a backup sensor still works
- [ ] #205 Give enemy pings aim tolerance while respecting cover
- [ ] #307 Use the custom frame on the in-game radar
- [ ] #524 Minimap hides the flag while it is carried
- [ ] #556 HUD minimap follows the player on Map Tool maps (clamped to the play area)
- [ ] #560 HUD minimap follow is smooth (per-frame loop instead of the 1 s tick)
- [ ] #569 HUD minimap radar sensor and turret icons stay on their actors while the minimap follows the player
- [ ] #586 Keep the visible HUD radar and its border aligned on newer maps

## Progress log

- 2026-12-30: #1037 on dev/t24085. Keep the playfield-centred minimap background visible. 50 radar tests passed. Native map appearance pending.

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M4.
- 2026-11-28: Branch issue-34-minimap-flags restores native CTF minimap flag reconciliation from the reviewed HUD fix. The live Windows r101 and Linux r33 Lua matched main and both lacked this code. Focused Lua tests covered home, carry, drop, return and actor replacement. Signed rollout and in-game visual confirmation remain pending.
- 2026-11-28: Restore the reviewed minimap flag and player chevron handlers and late generator HUD rebind from the verified r92 payload. Replication, actor replacement and roster fixtures passed. Publication and in-game verification remain pending.
- 2026-11-29: Issue #34 on issue-34-restore-minimap-flags restores the archived flag-overlay handling for stale carriers and duplicate native widgets alongside the existing minimap and chevron reconciliation. Fourteen focused Lua HUD tests passed. Signed rollout and native gameplay verification are pending.
- 2026-11-29: dev/aoakeley frames the community minimap from map.json (centre, extent, scale) when a level has no ValWorldSettings, as with converted Map Tool drafts such as DraftT2007. Radar projection fixtures cover the fallback and the unchanged native path; the full client suite passes. In-game check on DraftT2007 and a client release are pending.
- 2026-11-29: Issue #34 follow-up keeps the carried flag visible on the radar and follows the native projection. The regression fixture covers pickup, movement, native re-hide, carrier death, detachment and return. Native in-game verification remains pending.
- 2026-11-29: Tracking only, no change: dev/aoakeley's earlier M4 commits reached main and test in #138's squash merge (499d26a), so their original hashes still show on the branch. Recorded so the milestone check passes for PR #155.
- 2026-11-29: Tracking only, no change: dev/aoakeley commits for M4 reached test in #155's squash merge (243436d), so their hashes still show on the branch. Merging this PR with a merge commit ends that.
- 2026-11-29: Tracking only, no change: earlier M4 commits on dev/aoakeley reached test through squash merges (#155, #158); merging PR #161 with a merge commit makes them part of test's history so this stops recurring.
- 2026-12-01: Tribes3-Modded/Tribes3MapTool#57: retry the native turret minimap binding on an empty converted T2 layer after the declared turrets on both teams replicate. The fixture reproduced missing icons when actors or team IDs arrived late. Retail and already-populated layers retain their original handling. A rendered match still needs to confirm icons and team colors.
- 2026-12-01: Refreshed Tribes3-Modded/T3BackEndServer#244 against Starter test 0f65e77 after the converted-map turret fix merged. The stock Katabatic radar fixture reproduced an empty sensor layer before the fix. The native binder now runs once after the visible map and both sensor teams are ready, preserving stock range, power and populated layers. Forty focused tests, the 507-test Starter suite with 17 skips and 19 shared contracts passed. Rendered retail Katabatic verification is pending.
- 2026-12-02: Issue #205 widens the stock enemy-ping radius for the active local pawn from 150 to 260 cm. In the isolated Katabatic match the native targeting path missed a visible target at a 210 cm offset at stock radius, tagged that offset with the wider radius, and selected the closer-to-crosshair enemy from two visible targets. Range and visibility settings are unchanged. After the Katabatic match countdown and collision registration, stock and widened center trials emitted a location ping with the collider in place and did not tag the enemy. The widened edge emitted no enemy tag behind cover in two replays and tagged the same opponent when clear. On Starter test 2481d6e, source checks passed across 19 shared contracts and 614 tests ran with 18 skips. GameServer01 Dev Starter multiplayer verification is pending.
- 2026-12-03: Issue #34 on dev/t24085 restores the retail radar handoff from the standalone flag to the carrier badge and seeds the badge on a rebuilt widget. Focused Lua tests cover pickup, a rebuilt player widget, death, drop, return and actor replacement. Paired with backend #352. Native multiplayer verification remains pending.
- 2026-12-07: Issue #307 adds the supplied frame as a transparent, input-inert image over the local radar. It follows the native radar slot when it resizes or hides. Focused radar and Windows and Linux packaging tests passed. Native gameplay rendering remains pending.
- 2026-12-08: Refs Tribes3-Modded/Tribes3MapTool#57. Recover the stock turret minimap icons for author-named converted maps using verified equipment counts and the existing native team, world, projection and duplicate checks.
- 2026-12-09: Refs #46 and backend #288. Apply host minimap visibility during private game launch for players and spectators while preserving authored visibility. Native rendering remains pending.
- 2026-12-09: Refs #46 and backend #288. Verify zero sensors in older map layouts before hiding the minimap. Keep the per-match flag separate from authored settings and turret recovery. Native rendering remains pending.
- 2026-12-14: Refs #510. Interpret map zoom as frame multipliers and preserve explicit defaults when limits are omitted. 67 focused tests and 22 shared contracts passed. Beggars Run in-game check pending.
- 2026-12-14: #510: added a test that retail minimaps keep their native zoom and map scale untouched by map.json zoom (DMW: retail size is right). dev/aoakeley PR into test; radar tests pass.
- 2026-12-14: Refs #524, #416. The minimap keeps a carried flag's icon on its carrier (d10ab58's approach, dropped by 13ae302 on Dec 4) next to retail's carrier badge; your own arrow is one switch, on (DMW, Dec 14). Unit tests only; not yet seen in game.
- 2026-12-14: Refs #531 and #532. Recover authored minimap framing and native or PNG backgrounds after reset without overriding pan or zoom.
- 2026-12-16: #556: HUD minimap follows the local pawn on Map Tool maps, clamped to the play area; full-screen map unchanged (dev/aoakeley PR). 4 new radar projection tests pass; not verified in game.
- 2026-12-16: #560: HUD minimap follow moved to a per-frame loop (was the 1 s client tick, visible jumps); falls back to the 1 s follow on error (dev/aoakeley PR). 4 new radar projection tests pass; not verified in game.
- 2026-12-16: #569: HUD minimap radar sensor and turret icons stay on their actors while the minimap follows the player (static icon layers are measured once and shifted by the follow translation only when the game does not move them). dev/aoakeley; radar projection tests pass; not yet verified in game.
- 2026-12-18: dev/t24085 #584 guards both radar flags during carry, detachment, death and actor replacement. The Lua match tick refreshed the minimap across simulated travel. All 62 focused checks passed. In-game radar verification remains pending.
- 2026-12-18: On dev/t24085, #586 aligns the frame to the laid-out HUD and fills gaps around rectangular art with the existing native capture. Local Lua tests cover the geometry, zoom, follow, and fallback. In-game check pending on retail and new maps.
- 2026-12-18: #586 follow-up on dev/t24085. Mirror the map image's rendered position on the terrain behind cropped art. Three new Lua tests reproduced the gap and passed after the fix. Checked both layers over 3,120 simulated frames across 26 cached map descriptors. Native visual check pending.
- 2026-12-18: Refs #586. Use the measured HUD footprint to bound scrolling and restore map art and terrain after a same-scale reset. The new tests reproduced exposed corners and stale slots before the fix and pass after it. Native visual check pending.
- 2026-12-21: Refs #592. Interface saves a live HUD choice between player follow and the fixed playfield center. Use authored coordinates or the native capture origin and preserve full-screen pan. Verified both launch paths, switching and icon projection with 67 offline checks. Live retail and custom map checks pending.
