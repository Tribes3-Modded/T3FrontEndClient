# M2: CTF objective parity: flags, turrets, scoring (client side)

- Status: in progress
- Updated: 2026-12-24
- Target: not set
- Repos: client, backend

## Goal

The client shows CTF objectives, flags and scores the way the host reports them, for every player, through joins and leaves.

## Done when

- [ ] Flag, score and generator HUD state agree across clients after joins and leaves.
- [ ] Flag indicators are readable without blocking the view.
- [ ] Each issue below is verified in game where it affects gameplay, and closed.

## Issues

- [ ] #32 HUD sync: scores (and generator icons) inconsistent across clients after joins/leaves (follow-up to #21)
- [ ] #43 Feature request: red border around the team flag icon when the enemy has it
- [ ] #44 Flag indicators are too large: reduce to about 1/4 size and reposition to not block site line

- [ ] #139 Per-player in-world flag marker size in Starter Settings
- [ ] #202 HUD: Flag icon jitters while following the carrier
- [ ] #206 HUD: Clamp flag does not keep the icon on the left or right edge
- [ ] #203 Show the current score target on the CTF HUD
- [ ] #491 Flag marker size does not apply during a match, and the home icon can drop onto the flag
- [ ] #416 Flag indicators missing on Arx Novena and detached on Drydock
- [ ] #511 Retail maps get extra local flag stands (#503 regression)
- [ ] #516 Dropped flag has no icon while on screen
- [ ] #517 Map Tool maps: no moving-flag icon and no stand lift
- [ ] #522 Stand icon lifted while its flag is carried or dropped near the stand
- [ ] #526 Map Tool maps: home flag shows the stand icon, not the flag icon
- [ ] #534 Dropped flag icon disappears mid-flight on Map Tool maps
- [ ] #545 Map Tool stands show the away diamond at match start and after a rejoin
- [ ] #584 Guard the client flag handoff and radar together with host death drops
- [ ] #640 Turrets: follow live aim, recoil and state poses with TA's controls
- [ ] #648 Draw TA's base turret on retail turrets: model, live aim, fire and impact effects
- [ ] #660 Client release lacks turret_anim.lua; players dropped from TA-BASE maps
- [ ] #692 TA-BASE maps: no health bar on base objectives (TA draws one per objective)
- [ ] #780 Retail maps show two objective health bars; use the game's own widget instead of ours
- [ ] #713 Objective health bars cover the target; move them above its on-screen top
- [ ] #715 Objective bars trail the target when the view moves (updated once a second)
- [ ] #753 TA force fields: owners see a field they can pass, rolled fields colour-matched; lobby force field rules (T3BackEndServer#995)

## Progress log

- 2026-11-27: Milestone created when the client adopted the backend's milestone structure; lists the open client issues for M2.
- 2026-11-28: Reapply the verified native score-bar flag reconciliation for missing widgets, carrier names and dropped status. The focused archived HUD tests passed.
- 2026-11-29: Port the flag-marker 1/4 scale and carrier-lift values from a780b7b onto main on branch fix/44-flag-marker-size. Source tests updated; in-match visual check still needed.
- 2026-11-29: Issue #139 adds a per-player 25%, 50%, 75% or 100% in-world flag marker setting based on PR #140. Starter profile persistence, Windows and Ubuntu join propagation, scaled carrier clearance and edge padding passed source and regression checks. Native gameplay verification is pending.
- 2026-12-02: Client #202 and #206: smooth carried flag tracking and honor the native Clamp Flag setting. Small aim changes around the vertical center keep the previous side until the target clearly changes direction. The published Dev projection reproduced both reports. The candidate applies on Starter test 2481d6e with the Blink fix present. In isolated Katabatic, the native HUD widget held both side anchors with Clamp Flag enabled and kept the stock anchor when disabled. A replay using native projection and fixed world targets reduced anchor movement from 21.94 to 5.94 px and capped fast-motion lag at 8 logical pixels. The Starter suite ran 617 tests with 18 skips, 50 Direct Hosting tests passed and 19 shared contracts passed. A rendered Dev Starter match with a moving remote carrier, camera turns and a settings toggle is pending.
- 2026-12-03: #203 on dev/t24085: the in-match CTF bar shows the replicated score target and updates the existing label when the target changes. The full Starter suite and shared contracts passed. An isolated native Katabatic match verified targets 7 and 11, Unlimited, and unchanged team score text. Networked player verification remains open.
- 2026-12-04: Issues #202 and #206: restore native floating flag objective and stand widgets for carry, drop, return, label, distance fade and Clamp Flag. Retry the stock binders when the match actors arrive late. New profiles use retail sizing and existing size preferences still apply. REA decoded the original cooked widget and its parent. Rendered multiplayer verification is pending.
- 2026-12-11: #416 on dev/t24085. Follow GameState pickup replacements and refresh partial or stale home stand widgets. Retry temporary overlay errors. Lua fixtures reproduce stale references before the fix and pass after it. Native home, carry and drop checks on Drydock and Arx Novena remain open.
- 2026-12-13: Refs #416. Refresh home stands without waiting for the pickup canvas or a complete pickup pair. Native positioning on Drydock and Arx Novena still needs verification.
- 2026-12-13: Refs #416. Keep stand and pickup marker retries independent and reset both when the native overlay changes.
- 2026-12-13: Refs #416, dev/aoakeley. Flag icons drifted off their flags toward the top-left at any saved marker size below 100%. Since Dec 4 (dbaa3de) the size scaled the whole native widget, including its placement. Now only the icon group is scaled, about its own centre. A post-hook on ValRHUIGameOverlay:UpdatePosition lifts loose and home flag icons above the flag mesh top, so they no longer cover the flag up close. Tests cover size 25/50/75/100 x three viewports x UI scale 1/1.33/2, plus carried, off-screen and stand cases. Not yet verified in a native match.
- 2026-12-13: Refs #416. Hide both local home and moving flag canvases when disabled without changing enabled projection or map fingerprints.
- 2026-12-13: Refs #416, dev/aoakeley. test-v2026.12.13.005 kept flag icons on their flags but ignored the saved marker size: #464 sized each icon once when bound, and the retail widget's own update rewrites the icon group's render transform. The size is now written right after each native UpdatePosition, like the position, only when it was reset; the ready report carries the size and a reset or missing icon group is reported once. Tests model the native reset (the #464 code fails 10 of them). Not yet verified in a native match.
- 2026-12-13: Refs #416, dev/aoakeley. A native probe (Katabatic, dev kit, read only) showed the game places flag icons through the inner Container panel during UpdatePosition_Vector only, and home stands have CachedFlag and no Content; .006 resized a missing part and lifted nothing. Marker size now scales Container about the point the game places; home stand icons are lifted above the flag mesh from the game's latest position, so the lift cannot build up; one hook per game process. The dropped state was not covered by the probe; needs DMW's in-game check.
- 2026-12-13: Refs #416, dev/aoakeley. .007: marker size confirmed fixed by DMW, but dropped flags still had no icon. Regression from dbaa3de (Dec 4), which dropped the held-state refresh for the in-world moving-flag widget; the replicated holder can still name the thrower after a drop, so the widget stayed in its carried state and drew nothing. The moving-flag widget is now refreshed with OnFlagHeldChanged from the same corrected holder state the minimap uses, only when its CachedHolderInfo differs. Needs DMW's in-game drop check.
- 2026-12-13: Refs #416, dev/aoakeley (PR #486, 2nd commit). .007: at range the home icon and its distance still covered the flag. The lift now uses Container's render translation (the game owns and can rewrite the slot position; the size's render scale on the same Container survives), and the bottom edge counts the distance text drawn below the icon (+24, ~19.5 tall). Not checked in game; whether the old slot lift was being overwritten is unproven.
- 2026-12-14: Flag marker size now applies during a match on Windows (Linux says rejoin), 100% restores the native size, and a failed read keeps the home icon lift (#491, dev/aoakeley). Lua tests pass; not yet seen in a native match.
- 2026-12-14: Home flag icon keeps its lift when the game rebuilds the stand icon mid-match without its flag link (seen after a live size change on test-v2026.12.14.001); size raised mid-match covered by tests (#491, dev/aoakeley). Not yet seen in game.
- 2026-12-14: PR #494 reworked: the flag marker size is now saved as the real percent ({"sizePercent": 50}) and read the same way by the slider, cold join, Linux handoff and live reread; old step files convert once. The unproven stand-icon relink was dropped (#491, dev/aoakeley). Not yet seen in game.
- 2026-12-14: PR #494: flag marker size slider is now continuous 25-100% (whole percent), snapping to notches at 25/50/75/100 with tick marks and a live % label, per DMW. Tests cover 37% cold/live and snapping; not yet seen in game.
- 2026-12-14: PR #494: a kept stand lift is now stored as size-free parts and rescaled on a live size change (the 904 picture: 25% lift, bigger icon on the flag); a flag top above the screen no longer fails the lift, the icon is lifted up to the top edge. Not yet seen in game.
- 2026-12-14: Flag icons on Map Tool maps (#416, dev/aoakeley): the host's runtime-spawned flag stands never reach clients, so the retail binders built no icons (local probe Dec 14). The client now creates one local, non-colliding BP_FlagStand per team listed in the replicated r_FlagStandData, once per map, replaced if a server stand arrives. Unit tests only; icons not yet seen in a native match.
- 2026-12-14: Refs #511, #416, dev/aoakeley. #503 also made local flag stands on retail maps: the client read the level stands' TeamNum as 0 (host-only write) and thought both teams lacked one (Drydock .005 log). Local stands are now made only when the client has no TopFlagStand of the map's own. Unit tests pass; needs a retail CTF check in game (no FLAG_STAND_LOCAL line).
- 2026-12-14: Refs #516 and #517. Refresh the dropped icon once and supply missing flag widgets only for client-created stands. Native rendering still needs a Dev Starter match.
- 2026-12-14: Refs #517, PR #521. #520's client-built moving-flag widgets now use the retail binder's fixed 100x30 slot instead of auto-size; the icon panel is anchored to the widget's bottom edge, which an auto-sized (empty) widget moves, so native placement could land off retail's. Unit tests only. #516 cause (what our host drops vs retail) still under investigation.
- 2026-12-14: Refs #522, #416. The stand icon lift now follows the flag's own state (returned), not 4 m distance, so a flag carried or dropped next to its stand leaves the stand icon at ground level (DMW acceptance list). Unit tests only; not yet seen in game.
- 2026-12-14: Refs #526, #416. Local flag stands on Map Tool maps now get each flag's held state through their own OnFlagHeldByChanged, at spawn and on every change, so a home flag shows the flag icon, not the stand icon (DMW, Arx Novena, test-v2026.12.15.001). Unit tests only; not yet seen in game.
- 2026-12-14: Refs Tribes3-Modded/T3BackEndServer#727. Keep the original 200 ms seed eligible across delayed owner clear. Record bounded first-second local and replicated positions. Four directional replays passed.
- 2026-12-14: Refs #534, dev/aoakeley. A Drydock probe (Dec 14, retail-bound icon with our sync off, next to a client-built twin) showed retail itself hides a loose flag's icon while it is on screen within about 1.5 m of the camera, and shows it again only on a held change or a view change: after a forward throw it stayed hidden 8.6 s through the flight and on the ground. Both icon kinds behaved alike. By DMW's choice, an improvement over retail: our held-state sync now shows a loose flag's hidden icon again once it is on screen and more than 3 m from the camera (same native call, at most once a second), for retail-bound and client-built icons. Near, carried and home icons are unchanged. Unit tests only; not checked in game.
- 2026-12-14: Refs Tribes3-Modded/T3BackEndServer#727. Remove flight sampling from Starter after backend #738. Retain a single correction within 200 ms.
- 2026-12-14: Client #545 on dev/aoakeley: each stand widget bound to a Map Tool local stand now gets the current held state once when it appears or is replaced, with a FLAG_STAND_LOCAL_RESYNC event. Fixture test fails on old code; native rejoin on GS01 not yet checked.
- 2026-12-15: Refs #554 and #545. Seed the widget holder cache for client-created stands and refresh on binding, team and holder changes. Regression fixture covers late team, widget replacement and callback retry. Native TA and T2 comparisons pending.
- 2026-12-16: Refs Tribes3-Modded/T3BackEndServer#740. Ease the local thrower flag mesh into the replicated path over 120 ms without delaying pickup collision. Test moving throws, immediate catches, native pose overrides and cleanup. Live verification pending.
- 2026-12-18: dev/t24085 #584 registers the flag release and loose icon guards. The player tick installed both hooks once per world across two simulated matches. All 62 focused checks passed. Native throws and moving carrier deaths with T3BackEndServer#796 remain unverified.
- 2026-12-20: T3BackEndServer#937. Repair local stand pickup pairs and refresh reversed taken labels. Lua tests cover both teams and replacement pickups. Native Blueshift labels and the separate colour mutator are pending.
- 2026-12-20: TA base turret client work (#648, T3BackEndServer#872) on dev/aoakeley. Each replicated BP_Topaz_BaseTurret gets pack collision and the TA model, which aims from the actor yaw and RemoteViewPitch within TA's limits and recoils on GameplayCue.Shoot.Fire (runtime-fixes/turret_anim.lua). Offline tests and a revert proof only. Inactive until the contract builds turret gameplay; not verified in game.
- 2026-12-20: TA base turret collision, client side (#648, T3BackEndServer#872) on dev/aoakeley: the shared contract and asset_pack_shapes copies build base_turret with its engine-cylinder CollisionCylinder and keep the retail root capsule's floor only; a replicated turret is matched only once its team reads 1 or 2 (P1 saw -1 at 15 s). Offline tests and a revert proof only; not verified in game; lands with the backend PR in one test release.
- 2026-12-20: flag_stand (T3BackEndServer#872): the client accepts TA-BASE flag stand rows (CLIENT_ROLES) and places none, matching the host; shared contract copy updated. Offline only.
- 2026-12-20: #648/#872: flag_stand removed from CLIENT_ROLES; a TA flag stand has no collision, so no row to refuse (DMW Dec 20, stand is no obstacle); #653. Not checked in game.
- 2026-12-20: #648/#872: client builds a shots-only pack role (TA's vehicle pad) as a weapon hit box only; local branch pad-shots-only-client, follow-up PR after #653. Not checked in game.
- 2026-12-20: T3BackEndServer#872: station cook re-pinned to TA-BASE 2026.12.20.001 as published (manifest 1a0cf192, gated to .008); render repair and bounds key follow it. Not checked in game.
- 2026-12-20: T3BackEndServer#872: asset_pack_contract.py copies the backend's FIX(ta-base-station-repin) comment at TA_STATION_PACK (#657, with T3BackEndServer#898); comment only, pin unchanged. Not checked in game.
- 2026-12-20: T3BackEndServer#903: shared asset_pack_shapes.lua takes the turret's not-yet-on hit box; client.lua keeps one failed generator or turret retail and logs it instead of stopping. Not checked in game.
- 2026-12-20: #660: client releases now carry runtime-fixes/turret_anim.lua; a derived list of the match Lua's runtime files guards every release builder and the release build refuses a package without one; a missing turret animation logs ASSET_PACK_TURRET_ANIM|ok=0 and keeps the model still instead of sending the player home. dev/aoakeley; offline tests and revert proofs only, not verified in game.
- 2026-12-20: Dec 20: re-pinned the vehicle cooks to TA-BASE 2026.12.20.002 (store manifest 54666288) and TA-VEH 2026.12.20.001 (store manifest 431b9292), both rebuilt by Map Tool asset_pack_build.py; render repairs carry over (meshes byte-identical); shared asset_pack_contract.py and vehicle_mounts.lua digest moved with the backend (branch dev/aoakeley). Source tests only; not checked in game.
- 2026-12-21: Refs T3BackEndServer#937 (dev/aoakeley): the Starter Flag colours control drafts (closed by DeadManWalking) were taken off dev/aoakeley by one revert commit so #683 carries only TA-BASE work. The draft work is kept at client e67aa54 (host T3BackEndServer 07669d5) for Panda; nothing of it reached test.
- 2026-12-21: Dec 21: re-pinned the station cook to TA-BASE 2026.12.21.001 (store manifest 026f59f1, pack.json 743e38ab), gated to 2026.12.21.002; terminal and pad render repairs carry over (meshes byte-identical).
- 2026-12-21: The generator and radar loops clear the forced reference pose before playing, so they move in game (#641, #639; test .002 bound them but they stood still).
- 2026-12-21: Refs T3BackEndServer#945. Re-copied asset_pack_shapes.lua from the backend: the turret's root capsule is found by address and full name (floor_kept=0 on every turret on test .003) and keeps the host's explosion channel 15 Block (asset-pack-root-identity, asset-pack-root-explosion).
- 2026-12-21: Refs T3BackEndServer#945. Re-copied asset_pack_shapes.lua: one explosion receiver per pack actor (asset-pack-explosion-receiver); turret fix verified in game on test .004.
- 2026-12-21: Refs T3BackEndServer#945. Re-copied asset_pack_shapes.lua: a pack actor's retail root (radar ActorMesh, generator BoxCollision) is its explosion receiver (asset-pack-retail-root-receiver).
- 2026-12-21: Refs T3BackEndServer#937. Repair late carried or home state on loose flag markers and repeated reversed taken labels on local stands. Both team views covered offline. Live colour behaviour and the lobby mutator remain open.
- 2026-12-21: Refs T3BackEndServer#937. Refresh stale carrier names on dropped score icons using native localized text. Covered both teams and a simultaneous second carry offline. Match verification pending.
- 2026-12-21: Refs T3BackEndServer#945. Client copy of asset_pack_shapes.lua: a WorldStatic part is never the explosion receiver; TA-BASE sensors answer splash on their WorldDynamic retail sphere
- 2026-12-21: #692: TA's objective overlay on TA-BASE pack maps (runtime-fixes/objective_bars.lua): name, shield bar on top (turret, radar) and health bar under it, at TA's sizes and TrHUD colours from TribesGame.u, only while aiming at a pack generator, turret or radar; registry objective-health-bars with 14 guards. Branch dev/aoakeley. Verified: unit tests and registry check; not verified in game (shield readability on retail turret and radar unknown). Vehicle station not covered: ours has no health yet.
- 2026-12-21: Refs T3BackEndServer#945, #951. Verified in game on test .007: TA-BASE sensors take splash and mortar shells explode on pack turrets; registry statuses updated.
- 2026-12-21: Dec 21: #692 bars never showed on test .008 (Blueshift): objective_bars.lua called K2_LineTraceComponent with 8 of its 9 parameters; fixed with a repo-wide arity guard (trace-component-arity) on dev/aoakeley. #710 opened for the same call in damnation_water.lua. Unit tests only; not yet seen in game.
- 2026-12-21: Dec 21: #692 bars passed in game on test .009 Blueshift (DeadManWalking: health bars and all assets work; generator, radar, turret seen). He asked to move them up: opened #713; the name and bars now sit 6 UI units above the projected top of the target's collision box at any distance and FOV (dev/aoakeley). Unit tests only; new placement not yet seen in game.
- 2026-12-21: Dec 21: #713 placement passed on test .010 (DeadManWalking: much better). He saw the bars jiggle: opened #715 (cause: placed from the once-a-second client_tick); the bars now run their own per-frame loop and read each target's box once (dev/aoakeley). Unit tests only; not yet seen in game.
- 2026-12-22: T3BackEndServer#937 (T24085) refresh carried and loose flag widgets once on viewer team change. Lua replay passed. Native colours and the lobby option remain open.
- 2026-12-22: #715 (dev/t24085) recorded DeadManWalking’s test-v2026.12.21.011 check of #716 (eb3aecd). Bars stayed on target and frame rate was fine. All 28 objective bar tests passed on f1008661. Stable rollout pending.
- 2026-12-22: #661 (dev/t24085) dispatches checked turret models by aim data and logs the placement role or static reason. Simulated sentry pose passed. Live T2 and TA sentry coverage awaits packs and host placements.
- 2026-12-22: #640 (dev/t24085) updates active pack turret aim and recoil every 25 ms between match ticks. Offline pose and timer tests cover firing, travel and callback recovery. Native frame cost and state poses remain open.
- 2026-12-22: #640 (dev/t24085) restores independent recoil bones when a kick expires between frames. Added 32 ms and aim-only replays. Live visuals pending.
- 2026-12-22: #753 on dev/aoakeley: lobby Advanced Rules offer who passes force fields and whether shots pass (T3BackEndServer#995), shared community_maps.py re-pinned. The TA field look itself is still open. Unit tests pass; not verified in game.
- 2026-12-22: #753 on dev/aoakeley: the client mirrors the host's force field rules (shots 'none' Box responses, lobby rules from T3ForceFieldRulesV1), so owners don't rubber-band. Unit tests and revert proofs pass; not verified in game.
- 2026-12-22: Client mirror of the vehicle force field pass (T3BackEndServer#995): the prediction sweep leaves out the same fields as the host, with this player as pilot. Not verified in game.
- 2026-12-22: T3BackEndServer#1004 on dev/aoakeley: the lobby offers "Deploying through force fields" (Refused, Allowed), shared community_maps.py re-pinned. The host refuses the placement. Unit tests pass; not proven in game.
- 2026-12-23: #780: our objective bars step aside while the game's own bar for that objective is on screen (component, widget and every parent group visible), checked each aim poll and frame; anything missing or unreadable keeps ours. Registry objective-bars-yield-to-game, 7 guards. Local branch work-780 only, not pushed. Verified: unit tests, registry check; not in game.
- 2026-12-23: #780 step 2 (work-780, local): pack models keep the game's objective overlay, lifted above the model; step 1 review fixes (14add89). Offline tests only; not checked in game.
- 2026-12-23: #780 step 2 review fix (work-780, local): the vehicle station's hidden radar overlay is switched off and a hidden owner counts as not shown, so the station keeps our bar; more lift guards. Offline only.
- 2026-12-24: T3BackEndServer#1171/#1173 (detached, for dev/aoakeley): the flag release handoff limits follow carrier speed and round trip (speed x (age + round trip) + 4 m, 40 m sanity bound; age 0.2 s + round trip, 1 s cap); the thrower's flag art starts at the hands and eases onto the host path over 0.12-0.6 s by distance; every throw logs FLAG_RELEASE_HANDOFF or _SKIPPED (200 per match). Offline lupa guards and revert proofs only; not verified in game.
- 2026-12-24: T3BackEndServer#1171/#1174 (local commit after the handoff limits): the thrower's flag art leads the trailing server flag by velocity x round trip after the release ease, clamped to the stopping distance, 40 m and 10 s, dropped at once on pickup, reattachment or return; FLAG_RELEASE_LEAD log line per throw. Offline lupa flight guards and revert proofs only; not verified in game.
- 2026-12-24: T3BackEndServer#1171 (local commit on the flight lead): a flag return is judged by the flag's speed x the time since its last position change + 10 m, so sparse server updates at speed no longer end the lead; a real return still does. Offline lupa guards and revert proofs only; not verified in game.
