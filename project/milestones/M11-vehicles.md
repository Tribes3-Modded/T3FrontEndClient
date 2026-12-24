# M11: Vehicles (client side)

- Status: in progress
- Updated: 2026-12-24
- Target: not set
- Repos: client, backend

## Goal

Players see replicated vehicles, request one at a friendly terminal and drive it in a private match.

## Done when

- [ ] A player can board, steer and leave safely with a second player observing the same craft.
- [ ] The HUD, sounds, spawn effects and moving parts are verified in game.

## Issues

- [ ] #258 Starter vehicle client, controls and presentation
- [ ] #638 Asset pack animation player: TA station and pad first
- [ ] #790 Play asset pack animations in reverse when a trigger asks (backend #1070)
- [ ] #664 TA station and pad never animate: SetAnimationMode called without its second argument
- [x] #644 Vehicle station and pad stay drawn and solid with stations off (TA behaviour kept)
- [ ] #667 Vehicle order before the match starts closes the client (backend #907)
- [ ] #771 Lobby: setting for how long an empty vehicle stays (backend #1033)
- [ ] #775 Vehicles: drive through players as the host does, and share the run-over settings
- [ ] #774 Vehicles: Tribes: Ascend handling (host + client)
- [ ] #670 Lobby Reset turns vehicle stations off; the host default is now on (backend #918)
- [ ] #708 TA vehicle station health: recognise the station's hidden radar on the client (host + client)
- [ ] #747 Vehicles: the Shrike crosshair jumps side to side with each shot
- [ ] #748 Vehicles: the infantry disc effect stays on screen in vehicle view
- [ ] #749 Vehicles: first-person view is inside the player's chest after exiting (again)
- [ ] #751 Vehicle station works like TA: menu on touch, free to move, seated by teleport (host + client, backend #991) - tracking, after the view fixes
- [ ] #813 Vehicles: view and animations after the vehicle is destroyed under its driver (host + client, backend #1107)
- [ ] #814 Vehicle station and pad: smooth movement while standing on them (host + client)
- [ ] #820 Minimap: the player's own arrow stays behind while driving a vehicle

## Progress log

- 2026-12-21: Backend #944 and Starter #258 on dev/t24085. Match Beowulf seat aim across shots, HUD and visible turret joints. 198 Starter vehicle tests passed locally. Native testing pending.

- 2026-12-20: Local #258 and T3BackEndServer#879 candidate. Verified 124 files from the two published packs and exercised both teams and all three vehicles with simulated native objects. Native visuals and handling, the Beowulf asset correction, full combat feedback, effects and audio remain open.
- 2026-12-20: Integrated #631 cache and staging. Checked a fresh 124-file mount and reuse of a 185-file prepared stage. Tested driver binding loss and a separate observer with simulated actors.
- 2026-12-20: Verified F8 passenger boarding, separate chase cameras, speed readout and crew exits in offline paired simulations on both teams. Native seat positions and camera require a playtest.
- 2026-12-20: Added private station replies and confirmed crew hull health. Tested lost player state, exact model rebind, stale notices and both occupied seats offline. Verify native HUD and timing in a paired match.
- 2026-12-20: Added stale pack retirement for vehicle joins, pilot input at frame cadence, turn clearance, a one-shot deployment cue and directional Grav Cycle morphs. Checked both message arrival orders and spectator isolation offline. Verify actual visuals and controls in the private trial.
- 2026-12-20: Added two local charge lights and optional vehicle sounds. Checked 17 bindings against the TA-ENV descriptor and 51 manifest entries. Normal sync skips this unreleased pack. Tested movement without audio, override selection, pilot boost, wreck notices and light cleanup offline. Native playback and lighting need a playtest.
- 2026-12-20: Added an optional lobby station switch on supported private CTF maps. Checked map changes, permissions, the launcher size budget and host/Starter catalog parity on unchanged BlueShift 2026.12.20.004. Native play remains pending.
- 2026-12-20: Applied the #633 reference pose checks to station and pad scenery. Added Shrike rear engine motion with a hidden pose test and recovery if updates stall. Verified spectator, pilot and static fallback paths offline. Rendered handling remains pending.
- 2026-12-20: Verified the Beowulf repair against source geometry and matched host attachment IDs under two pack digests offline. Added optional resident retail cues when a map has no matching sound. Rendered visuals and actual playback still need a private match.
- 2026-12-20: Added brief noncolliding wreck effects on confirmed hull loss. Verified separate skinned parts across 41,134 source triangles. Corrected socket reads to component space for the Shrike nozzles and debris. Checked message order, pose failure, teardown and update inventories offline. Rendered effects still need a playtest.
- 2026-12-20: Added left mouse fire, projected barrel guide, separate trigger delivery and observer shot cues. Simulated drivers on both pads, gunner, menu, exit, replay and cleanup checks passed. Actual input, effects and playback need a native match.
- 2026-12-20: Rebuilt .001 Beowulf surface tangents. Verified positions, normals, both UV sets and all 24,474 triangles against an independent cook. Checked fresh and prepared clients, ordinary joins and the two-material wreck. Native lighting remains pending.
- 2026-12-20: Verified TA-BASE .002 station and pad render copies against all 36,504 source triangle corners. Exercised full-pack staging with purchases enabled and disabled, terminal visibility bounds, rider visibility and hidden bone refresh. Native visuals remain pending.
- 2026-12-20: Tested first possession after walking and falling restarts on all five seats. The local turn sweep excludes only attached riders and the passenger proxy. Verify actual movement, camera and exits with two players.
- 2026-12-20: Tested wall and ceiling clearance on five seats, temporary probe failure and switching to another camera attached to the same hull. Check the view against actual map geometry in game.
- 2026-12-20: Attached weapon sounds at the firing hull and used already staged T2-ENV vehicle sounds on TA vehicle maps missing TA-ENV. Checked map and pack precedence, disabled stations, malformed metadata and lost replicas. Native listening is pending.
- 2026-12-20: Matched F8 hints to the oriented host hull range on both passenger vehicles. A destroyed vehicle accepts exit keys while steering and thrust stay disabled. Native two-player checks remain pending.
- 2026-12-20: Added #879 centre ring motion with hidden joint validation, static fallback and per-order cancellation. Verified teardown and stale events in fixtures. Native visual review is pending.
- 2026-12-20: Restored the chase camera once after a brief PlayerState interruption on the same ride. All pilots and the Beowulf gunner need a fresh health update and trigger release. Tested camera takeover, seat loss and firing in fixtures.
- 2026-12-20: #638 on dev/aoakeley: vehicle_anim.lua plays TA's station and pad sequences for every viewer (station touch cylinder, pad order and T3VehicleBoardV1 boarding, spin on a poseable copy) after the #633 pose check and a pack pose check, else the static model; the BaseRotate spin left vehicle_lights.lua. Lua tests and revert proofs pass; nothing native yet, needs the cooked AnimSequences (Tribes3MapTool#419) and the animated TA-BASE pin (T3BackEndServer#889).
- 2026-12-20: Starter #258 on issue-258-shrike-flight pairs with backend #890. Added mouse steering, velocity-based thrust, banked chase camera and attached-visual lookup. Offline tests cover dive recovery, input gating and duplicate replicas. Private BlueShift and physical mouse checks pending.
- 2026-12-20: #644: DeadManWalking kept TA's behaviour, so the station and pad stay drawn and solid with vehicle stations off (TA has no hide switch). A guard and dependency guard were added (vehicle-stations-off-keep-pads), with no behaviour change. Branch guard-644 (dev/aoakeley after #645). Revert proof done; not verified in game beyond the #644 report.
- 2026-12-20: On issue-258-holographic-station, #258 adds three animated vehicle previews to the local HUD with F5 through F8, request feedback and a text fallback. Paired Direct builder in T3BackEndServer#895. The client suite and 70 focused checks passed. Scripted Katabatic showed the picker and all highlights. Moved it above the loadout prompt after review. Paired BlueShift gameplay remains pending.
- 2026-12-20: On issue-258-driver-bind, #258 and backend #890 fit a temporary pilot model only for the ordered, possessed vehicle while its attachment is missing. Guards cover late models, failed loads, loss of control and stale receipts. BlueShift .004 offline spawned and moved all three vehicles. Network play is pending.
- 2026-12-20: #664: vehicle_anim.lua passes SetAnimationMode both parameters (UE4SS needs every UFunction parameter); on .010 every station and pad went static at the deployed pose. Test fakes now require full arity. dev/aoakeley; offline tests and revert proof, not verified in game.
- 2026-12-20: #667 on dev/aoakeley (backend #907): no vehicle order or boarding before play is live. Locked prompt, local refusal, in-flight order dropped, host 'prematch' reply shown. Guard test passes; not yet seen in a native match.
- 2026-12-20: #670 (backend #918): Reset for lobby mutators restores the host's new default (vehicle stations on where offered) instead of turning them off. Backend #919: the menu's join removes an upgraded pack's old files (TA-VEH 2026.12.19.001 names left after a vehicles-off match blocked every later join); fix id menu-retire-old-pack-files, logged in M6 (#663). Guards pass and fail with each fix reverted. Not verified in game; needs the next test release.
- 2026-12-20: issue-258-observer-visibility pairs backend #932 and Starter #258. Retry the pad notice and draw missing vehicles from current host poses. Hide local Spinfusor energy in chase view. Simulated opponent, ownership and cleanup checks passed. Two-player verification pending.
- 2026-12-20: issue-258-vehicle-exit pairs backend #906 with Starter #258. Use E for boarding and exit, retain left-click fire, remove ride instructions, refresh first-person view and resolve pad animations again on repeat orders. Raised vehicle speeds by 15%. Blueshift .004 passed scripted movement, exit and second possession in the offline kit after a repeat-order crash fix. Multiplayer and rendered view checks pending.
- 2026-12-20: T3BackEndServer#926. Dispatch fresh shots independently of a slow renewal of the same confirmed seat. Show the crew why a shot failed and log each relay outcome once. Offline timing and HUD checks cover the reported path. In-game verification on Blueshift is pending.
- 2026-12-20: T3BackEndServer#926. Fullscreen travel reuses the menu process, so use its native execution receipt for the mounted weapon focus check. A local replay of the .001 Starter lost both shots. With the fix the Direct handler accepted both, and the trigger file survived exit. Windows foreground and process calls were simulated. Live firing remains pending.
- 2026-12-21: #258 and T3BackEndServer#926 on dev/t24085. After the .003 repeat report, show mounted weapon readiness failures on the crew HUD and retain bounded local and relay outcomes in the launcher log. Offline fixtures cover missing hull confirmation, release after blocked input and rejected trigger records. Confirm the actual cause in a test match before closing #926.
- 2026-12-21: Backend #906 and Starter #258. Check the wing arc before tilting the temporary pilot model and hull. Offline Lua tests reproduced blocked tilts and verified that clear movement remains available. Native landing and exit checks pending.
- 2026-12-21: Re-pinned the vehicles to TA-BASE 2026.12.21.002 and TA-VEH 2026.12.21.001, rebuilt from Map Tool 071441f (#460, each FBX bone's bind equal to its time-0 transform), and retired the terminal, pad and tank render repairs and the terminal bounds scale.
- 2026-12-21: #638 on dev/t24085. Skip missing and invalid teammate pawns during station occupancy scans so other players can still trigger deploy and collapse. Added a regression case for both transitions. Hosted CI and in-game verification pending.
- 2026-12-21: #258 on dev/t24085. A wreck now retires observer visuals, spawn effects and late engine audio for that hull. Added three guards for reordered events, duplicates and replacement craft. Hosted checks and a live observer check pending.
- 2026-12-21: #258 and T3BackEndServer#926 on dev/t24085. Keep reading shots during a confirmed seat renewal. An offline Direct replay dropped the shot on 7d957cb and posted it before the delayed seat reply with this change. The .003 match cause and in-game firing remain unverified.
- 2026-12-21: #258 and T3BackEndServer#926 on dev/t24085. Keep the same pilot camera when the fleet replaces a temporary model with its network replica. The offline fleet and relay replay delivered 30 of 30 shots to a mock sender across the three pilot roles, up from zero on 1f65ba1. Native shots and damage still need a match check.
- 2026-12-21: #258 and T3BackEndServer#926. Preserve the original one-second seat recovery window when PlayerState returns before the camera target. Added offline pilot and gunner checks for delayed target recovery, view ownership and expiry. Native verification pending.
- 2026-12-21: #708 (backend #947): optional station health radar on the client: a same-team radar within 100 cm of a vehicle_station placement is the station's, checked before the radar layout match; hidden, collision off, left out of the radar count, sensor groups and minimap (marker removed), drawn by the objective bars as Vehicle Station. Registry client-station-radar, 8 guards with revert proof. Branch dev/aoakeley. Not verified in game; needs the #947 host change.
- 2026-12-22: #258 (T24085) discard old shots after reconnect, exit or changing vehicles, including a return to the same ID. Preserve same-seat renewals. Reproduced four failures before the fix. 104 offline vehicle tests passed. Native verification pending.
- 2026-12-22: #258 (T24085) Show drivers and the tank gunner the local repeat-trigger wait without changing shot timing or masking host refusals (backend #926).
- 2026-12-22: #258 (T24085) Retry Windows sharing conflicts on the owned event file within the original deadline. Invalidate pending trigger checks on reader exit (backend #926).
- 2026-12-22: #748 on dev/aoakeley: chase view now hides every visible component under our own first-person gun (any weapon), not two Heavy Spinfusor assets, and restores them on exit; one VEHICLE_GUN_EFFECTS_HIDDEN line per ride. Guards fail on the old fix. #747: TA's TrVehicle.GetWeaponAim converges both barrels on the camera's aim point, while our bore runs parallel, so the fix waits on a bore decision (#927). #708 station bar and damage passed on test .009. Not yet checked in game.
- 2026-12-22: #749 on dev/aoakeley (PR #750): proven offline that the exit restore never ran when the ride ended a tick before the pawn changed; release() now arms it. Every exit logs one VEHICLE_EXIT_VIEW line (skipped reason, or restored with third person, camera distance and body flag). vehicle-exit-view in game: failed Dec 22; not yet retested.
- 2026-12-22: #747 interim on dev/aoakeley (PR #750): the guide mark sits at the midpoint of all barrels' bores from the mount data, so it no longer jumps on the Shrike and Grav Cycle; one-barrel seats are unchanged. Shots still land about 0.75 m either side until #927 converges them as in TA. Not checked in game.
- 2026-12-22: Added #751 (vehicle station works like TA, paired with backend #991) for tracking only; DeadManWalking wants the view fixes (#749, #747) first. #750 (#748) merged into test.
- 2026-12-23: #771 (backend #1033 step 1), dev/aoakeley: Advanced Rules gains Empty vehicle stays (s); shared community_maps copied with its new pin. Offline dialog tests only; the host applies the setting.
- 2026-12-23: #771 (backend #992): Empty vehicle stays moved from Boundary settings to a new Gameplay settings window drawn from the host's list. Offline tests only.
- 2026-12-23: #775 (backend #1036): the shared vehicle_ground.lua prediction no longer lets players stop a driven hull and leaves the hull's own crew out of every driving sweep. Local detached worktree, not pushed; source tests only.
- 2026-12-23: #774 (backend #1037), dev/aoakeley: vehicles hold a steady speed and slide along walls instead of stopping, the same way on the host. New shared vehicle_motion.lua. Offline tests only, not run in game.
- 2026-12-23: #774: the Shrike's no-throttle slowing moved into the shared vehicle_motion.lua, unchanged; the shared vehicle station file follows the host's empty vehicles (T3BackEndServer#1035). Local, offline tests only.
- 2026-12-23: #774 (backend #1037): the Grav Cycle and the Beowulf drive uphill as in TA. The Grav Cycle slows down as a face gets steeper and stops at about 71 degrees, the Beowulf at about 45. At 66 degrees the Grav Cycle climbs 99 m in 10 s, 136 m boosting (TA: 119 and 181, planned with backend #1037 PR 2). Offline tests only.
- 2026-12-23: T3FrontEndClient#790 (backend #1070), local branch rev1070, not pushed: vehicle_anim.lua plays a trigger row in reverse and resumes a playing sequence by turning its direction; the shared asset_pack_contract.py passes direction and resume. Fake-component tests only; not checked in game.
- 2026-12-23: T3FrontEndClient#790 review (Server manager, approved): dropped an unused field in vehicle_anim.lua. Only the station and pad events fire today; the T2 flag stand case needs flag_taken and flag_home wiring first. Local, not pushed.
- 2026-12-23: T3BackEndServer#1070 flipbook contract fields: the shared asset_pack_contract.py passes flipbooks and threads to the player (local branch fb1070, paired with the backend). vehicle_anim.lua does not read them yet. Not pushed.
- 2026-12-23: T3BackEndServer#1070 flipbook player on local branch fb1070: vehicle_anim.lua keeps a clock per thread, shows the replaced clip again at its own position, and swaps a flipbook's frame texture by its driving thread's time. Fake-component tests only; not checked natively. Not pushed.
- 2026-12-23: T3BackEndServer#1070: contract copy with the review fixes and the parameter list; vehicle_anim.lua swaps every listed parameter. Local.
- 2026-12-23: T3FrontEndClient#795 (T3BackEndServer#1083): vehicle_anim.lua loops a rest the pack marks looping and wraps its thread's clock; the contract passes loop. Local, on fb1070.
- 2026-12-23: T3BackEndServer#1070: a flipbook's last entry survives the 6-decimal rounding of start + duration (T2 plasma barrel Fire ended on frame 0 at its end). Local, on fb1070.
- 2026-12-23: T3FrontEndClient#798 (T3BackEndServer#1086): vehicle_anim.lua shows and hides a model's parts through their bones; contract copy. Local, on fb1070.
- 2026-12-23: T3FrontEndClient#798: review fix (a hide that fails halfway leaves no bone hidden) and visibility_jump (a 0-1 jump switches halfway, T2 tsAnimate.cc:648-655). Local, on fb1070.
- 2026-12-23: #774 (backend #1037), dev/aoakeley: W and S tilt the Grav Cycle in the air as in TA, up to 25 degrees; the Beowulf has no tilt control. Local commit, not pushed; offline tests only, not run in game.
- 2026-12-23: #774 (backend #1037), dev/aoakeley: the Grav Cycle can drive with TA's own push, top speed, gravity and boost energy when the lobby sets full vehicle handling; the status line shows the energy. Today's drive stays the default, and no lobby offers the setting yet. Offline tests only, local commit, not run in game.
- 2026-12-23: T3BackEndServer#1037, #774: the Starter knows the vehicle handling setting, follows the host's word on its boost energy (on, still on, off, too little) and ends a boost the host doesn't answer.
- 2026-12-24: #806: the scenery player holds a clip at a random frame for a trigger's seconds, and a held rest at its first frame (T3BackEndServer#1096). Local, on hold806.
- 2026-12-24: #813 (branch w1107c, local commit, not pushed; backend #1107): the Starter lets go of a vehicle the engine has deleted without touching its parts, the exit view finishes on its own timer after the vehicles stop, and vehicles that stopped on an error with a full clean-up start again 2 s later (at most 3 times a match). Guards with undo proofs; offline tests only, no match run.
- 2026-12-24: #813 / backend #1107 review (Game modes, must-fix): the Starter's vehicle close runs each clean-up step on its own, exit view and gun first; a failed step is reported once (VEHICLE_CLOSE_ERROR) and refuses the restart. Guards break each step in turn; proven to fail without the fix. Offline tests only.
- 2026-12-24: #814 (branch w1105c, local commit, not pushed; backend #1105): placed asset pack parts are built Stationary, so standing on the station or pad is never a moving base. Collision, shots and damage unchanged. Offline tests only.
- 2026-12-24: #775 (w775, local): the Starter's driver stops where the host holds the hull at a player, by the shared vehicle_hold.lua (copied and pinned) and the ground's crowd and evict, which the station now hands it; the pilot's own body and the crew never hold; the turn waits while held. Guards proven by undoing each part, except the owed cut and the boost reading (gap). Needs backend #1044 for the crush numbers. Not pushed, not checked in a match.
- 2026-12-24: Dec 24: #820: the Starter reads a player's pawn team through pawn_team, so a driven hull no longer breaks the minimap and score-bar player refresh (CTF_SCORE_BAR_ERROR|players) or force-field access. Built on wcli, local only; targeted tests pass; whether the arrow then follows the hull is for GS01.
- 2026-12-24: #1107 (wcam, local; backend #1107): after a ride the Starter goes to real third person, waits until the body has settled (detached, walking or falling, collision on, 3 ticks), then first person, never twice in one tick; it checks every 0.25 s for 3 s and starts again up to 4 times. It owes first person back if the player dies meanwhile. Each probe is read on its own; VEHICLE_RIDE_END and VEHICLE_WRECK lines added. GS01 cases replayed in tests; not run in game.
- 2026-12-24: #813 / backend #1107 H2 (wh2c, local, after the client package): the Starter logs the host's end|<vehicle>|<reason> as VEHICLE_RIDE_END|...|seen=host (log only); an older Starter is shown to ignore it. When the view location can't be read, the exit view check measures the camera against the body's eye height. Tests only; not run in game.
- 2026-12-24: T3BackEndServer#1037 (local, not pushed): with Original physics the mouse steers the Grav Cycle and the camera looks where the driver looks; the lobby can choose A and D instead. Tested outside the game only; not driven in a match.
