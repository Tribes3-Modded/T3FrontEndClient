# M3: Combat, abilities, movement and spawns (client side)

- Status: in progress
- Updated: 2026-12-31
- Target: not set
- Repos: client, backend

## Goal

Weapons, abilities and movement feel right on the client at real latencies.

## Done when

- [ ] Projectile inheritance and ability cues behave as configured at the tested latencies.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #1089 Predict fast crossings of slow force fields between samples
- [ ] #549 Own disc should visibly leave the gun, with its trail on the real path (improvement over retail)

- [x] #41 Projectile inheritance setting missing on many weapons; add per-loadout inheritance presets
- [ ] #45 Discussion: free character orientation on all axes (not locked to the horizon), like Rocket League
- [ ] #60 Blink cues play twice and can precede arrival at high ping

- [ ] #216 Detect and equip the private Holiday Showdown champions skin pack
- [ ] #541 Inheritance dialog shows game defaults as 0/0 and hides unsaved changes
- [ ] #551 Game resends default projectile inheritance around team assignment (follows Tribes3-Modded/T3BackEndServer#740)
- [ ] #957 Shot start visual and native name list: four small follow-ups
- [ ] #1007 Begin-play handlers never run: the runtime has that hook off (shot launch picture inactive)

## Progress log

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M3.
- 2026-11-30: On issue-16-weapon-picker (backend #16), send saved Starter selections through the original native weapon inventory. The November 25 contributor kit on Katabatic reported 18 unique weapons and confirmed the Heavy Bolt Launcher in slot 1 on the spawned Heavy player. Public match and Ubuntu native rollout verification are pending.
- 2026-11-30: On issue-16-weapon-picker, applied a locally selected Light Spinfusor body and chamber finish through the owned player runtime. The Windows contributor kit on retail Katabatic confirmed the stock weapon request and Gilded Fang material assignment after spawn. Live and Linux gameplay remain pending.
- 2026-11-30: PR #176 adds the brighter Gilded Fang Night Finish and Glem Red Vanguard. A Windows contributor-kit match on stock Katabatic applied and rendered both first-person finishes.
- 2026-11-30: On issue-16-spinfusor-retail-alignment, added the corrected ten-finish Light Spinfusor cook to the Windows Starter allowlist while retaining the two previous verified packs. The player confirmed Moo Cow Full Wrap in offline Katabatic. The local Dev 2026.11.30.012 candidate passed community-launch selection, mount, and cleanup checks for the corrected pack. Live community gameplay and shared release are pending.
- 2026-12-01: Fixed the one-second Light Spinfusor skin flash on re-equip. The native Katabatic test confirmed the selected finish on the first sampled frame of four returns and preserved the stock ammo material. Installed the local Dev 2026.12.01.002 package for community-match verification.
- 2026-12-01: On dev/t24085, moved the tested Light Spinfusor fix to the current Dev source for review and verified extraction and staging of the private ten-skin companion archive. A live community match is pending.
- 2026-12-02: Added Windows Starter discovery and equip handling for the Holiday Showdown finishes (#216). Picker, pack verification, and stock restoration passed fixtures. Unreal cook and native qualification are pending.
- 2026-12-02: The #216 Windows cook now embeds material shaders. Starter verifies that exact inventory and binds the cooked materials by their slots. An offline Katabatic capture showed the Emerald Disc finish with the stock ammo display. Native checks for the full pack remain in progress.
- 2026-12-02: Verified all three #216 champion finishes in first person on retail Katabatic, including a Mortar switch to stock and back. Integrated the merged shared weapon renderer while keeping champion equip local. Dev and Stable publication remain pending.
- 2026-12-02: Starter groups weapons by armor class, counts available skins, and saves finishes per weapon (#216). Windows picker, separate pack fallback, and same-component Lua switch fixtures passed from the isolated test-branch worktree. Native multi-finish switching and rollout remain pending.
- 2026-12-02: On the November 25 Windows contributor kit in offline retail Katabatic, one launch with the verified winner pack and all three saved IDs applied Emerald Disc on Light, then Slalom Gold on a distinct Medium pawn after an in-match loadout change (#216). The first attempt exceeded startup time. The Mortar config was staged and its switch was covered by fixtures. Live community verification and publication remain pending.
- 2026-12-02: Issue #60 follow-up staged from test 3ef9509 for dev/t24085. A private Damnation Blink trial with 240 ms added RTT measured 357 ms input-to-departure on current test and 105 ms with the local cue, with host-authoritative arrival and no owner snapback in either case. The host pawn remained damageable with unchanged capsule collision at the move and 300 ms afterward. Rendered feedback and opposing-player hits still need a playtest.
- 2026-12-04: On dev/t24085, restore the r45 third-person ski pose for the local player on current test. Read native movement state, repair the stock animation proxy only during a mismatch, and restore its prior threading setting on exit. Five focused tests cover native blending, camera and pawn changes, and safe cleanup. The archived observer capture lacks the ski state even when the host is skiing. A fresh two-client render check remains pending.
- 2026-12-10: Closed #41 after verifying on Starter test c5eb554 and backend test bb97182 that all 27 projectile families accept both inheritance axes. The official retail guide identifies Shotgun and Shock Lance as hitscan. Grenade Launcher firing behavior stays under backend #391.
- 2026-12-14: Client #541: Starter inheritance dialog now labels greyed sliders 'Game default (not set)' and marks unsaved changes (dev/aoakeley). Dialog test covers it; not checked in the running Starter.
- 2026-12-14: Refs Tribes3-Modded/T3BackEndServer#740 on dev/aoakeley: send the game's own per-category projectile inheritance to the host (ServerSetProjectileInheritanceSetting) once per pawn and on change. Fixture tests only; GS01 check pending.
- 2026-12-15: #551 on dev/aoakeley: inheritance SENT lines carry cat=N, team and server clock, the category list is logged once, and a team change resends the saved set. Fixture tests only; GS01 check pending.
- 2026-12-15: #551: diagnostic inheritance SENT and category-list log lines removed from test as test-only (Tribes3-Modded/T3BackEndServer#751); sends on pawn, change and team change kept. TEST-ONLY probe copy kept outside the repo. Unit tests only.
- 2026-12-21: Refs #551 on dev/t24085. On dd8f0a7 an offline same-team PlayerState replacement stopped the Starter tick and skipped the saved categories. Rebind once ownership settles and keep loadout attempts consumed. Passed 164 targeted tests plus registry and backend peer checks. No live match or send probe. Origin of the reported native defaults remains open.
- 2026-12-22: T3BackEndServer#811 and T3FrontEndClient#724 (T24085) align shared client prediction with held jet input only inside free lift fields. Lua replay passed. Host recharge unchanged and native cause remains open.
- 2026-12-22: #551 (dev/t24085) Recover from interrupted profile reads on team changes. Offline Lua guards cover recovery and failed sends. Native default traffic remains under investigation.
- 2026-12-24: Refs Tribes3-Modded/T3BackEndServer#740 #1174: shots (mesh and trail) start at the shooter as shown and ease onto the real path before the first surface; own and other players' shots, display only (runtime-fixes/projectile_launch_visual.lua, dev/aoakeley local commit). Lua fixtures for six directions, 0-50 m/s and 50-300 ms; not seen in a game.
- 2026-12-24: Refs Tribes3-Modded/T3BackEndServer#740: other players' shots start at the shooter's third-person gun muzzle (MuzzleSocket on GetGunMesh3P), else at the eye, logged as from=muzzle/eye. Local commit on top of ce76f4d; Lua fixtures only, not seen in a game.
- 2026-12-24: Refs Tribes3-Modded/T3BackEndServer#740 review: other players' shots join the real path by 0.25 s and stay native over an 8 m gap; parts looked up at most three times per shot; own shots keep the full blend. Local commit; Lua fixtures only.
- 2026-12-24: T3BackEndServer#1174 (local commit on the shot launch picture): the muzzle path declares SceneComponent DoesSocketExist and GetSocketLocation with signature() like the module's other native calls (a mismatch keeps other players' shots at the eye), and a PROJECTILE_LAUNCH_VISUAL_MUZZLE line counts muzzle and eye starts with reasons after 32 other players' shots and at map end. Offline lupa guards and revert proofs only; the parameter offsets are not confirmed in game.
- 2026-12-27: Refs #957 on dev/aoakeley: the shot start visual keeps its world by address and full name and builds the trace ignore list without empty slots (both copies); check_native_names.py hides a prefix behind a parameter of the same name; retail_native_names.json regenerated from the backend's peer_list (same 152 paths, refused and run-time lists; labels and about text now as written). Fixture and source tests only; not seen in a game.
- 2026-12-29: Refs #45. Optional roll in both spectator views with left Ctrl and left Shift plus Left or Right. Down resets the offset. No movement, gravity, hitbox or player camera changes. Rendered and on-foot work pending. Branch dev/t24085.
- 2026-12-29: Refs #549 and #551. Retry a late disc attachment within the existing three lookups. Invalidate cached settings across a team change even when reads fail. Native trail and resend checks pending. Branch dev/t24085.
- 2026-12-29: Refs #551. Retry interrupted pawn and team reads and forget cached categories across a possession gap. An uncertain send still stops sync. Offline checks only. Native default attribution remains open. Branch dev/t24085.
- 2026-12-29: Refs #45. Draft on-foot post-process roll after tonemapping with the spectator chord. Requires both optional Phoenix material files. Shader cook, marker alignment and rendered checks remain open. Branch dev/t24085.
- 2026-12-29: Refs #45. Load hidden-window setup before testing the launcher camera option. Offline checks only. Branch dev/t24085.
- 2026-12-29: Refs #551 and T3BackEndServer#740. Reconcile changed native projectile categories against saved values on the regular player tick. Offline Lua checks only. Native caller attribution and paired match verification pending. Branch dev/t24085.
- 2026-12-29: Refs #1007. Found while fixing #833: the shipped runtime settings switch the begin-play hook off, so the shot launch picture's begin-play handler never runs (no PROJECTILE_LAUNCH_VISUAL lines in a Dec 29 test match). Filed for after the Wednesday release; a guard now fails on shipped code that registers a hook the recorded settings switch off.
- 2026-12-30: #1007 and duplicate #1008 on dev/t24085. Use one projectile creation notification per retail process and check the shot on the next match frame. Offline tests cover two joins and a world change before delivery. In-game launch logs remain pending.
- 2026-12-30: #1007 on dev/t24085. Ignore background projectile notifications before dispatch. The callback test covers a false or throwing thread check and a normal game frame. Check shot visuals on GS01 after release.
- 2026-12-31: #1089 on dev/t24085, paired T3BackEndServer#1496 and T3FrontEndClient#1089. Count the part of a fast crossing inside the slow zone without adding position trust. Offline movement and field tests only. Paired match and stable speed policy remain open.
