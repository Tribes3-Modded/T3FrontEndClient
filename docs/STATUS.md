# Vehicle trial in private Direct matches (#258, backend #879)

Use matching Starter and primary Direct host builds. In a private Capture
the Flag lobby on BlueShift 2026.12.20.004, the leader can open **Lobby
mutators > Map and environment** and check **Enable vehicle stations**
before starting. BlueShift already has the two linked pairs. The host
must have TA-BASE 2026.12.20.001 and TA-VEH 2026.12.19.001 synced.

This switch appears on eligible TA-BASE maps with linked stations and
pads. It defaults off and clears on map or mode changes. It is excluded
from saved presets. Maps published with both packs already use them.
Leave installed maps unchanged. The standalone Local Play bundle has
no store-synced vehicle map.

During play, approach your team's powered terminal without the flag.
Release the function keys, press one key, then stay at the terminal
for about four seconds. A blocked pad or loss of power cancels boarding.

The holographic picker displays three rotating vehicle previews in the
match HUD. The bay turns amber when you request it. Read the message
below the controls for host feedback. A highlight only means a request
was made. Use G (changeable in the Starter's settings) beside a friendly vehicle to board.
Walking away, opening a menu or taking a seat clears the picker. If the
artwork cannot be displayed the keyboard prompt remains available.

The five picker PNGs are rendered UI artwork. The three 5 by 5 sheets
hold 25 views each. The deck and selection strip use a 1600 by 900
reference layout. All five ship in the Starter vehicle inventory. The
Direct builder needs its paired picker allowlist before packaging.

| Control | Action |
| --- | --- |
| F5 / F6 / F7 | Grav Cycle / Beowulf / Shrike |
| G (changeable in the Starter's settings) | Pilot a parked vehicle, ride with a teammate or exit |
| F1 / F2 (changeable in Starter settings for the next match) | In a Grav Cycle or Beowulf: move to the free driver's / passenger's seat (when the host allows it) |
| W / S | Forward / reverse |
| Mouse | Shrike yaw and pitch. Bank follows turns. |
| A / D | Turn |
| Left Shift | Boost forward |
| Space / Ctrl | Add vertical thrust up / down |
| Left mouse | Fire the mounted gun from an armed seat |

Release the controls once after boarding or returning from a menu.
The Grav Cycle and Beowulf hover automatically. They have one passenger
seat each. The Shrike is pilot only. To ride along, approach the free
seat without a flag and have the driver slow to 14 km/h or less. Press G (changeable in the Starter's settings).
Each occupant gets a chase camera, seat label and speed
display. Only the driver steers. Spectators can see the craft.

Boarding range is measured from the nearest rotated hull box, including the
overhang at the rear. The allowed gap is 2.4 m horizontally and 2.4 m
vertically. The host still checks occupancy, team and an unobstructed
path. At zero hull health, thrust and turning stop even if a blocked
exit keeps the crew in the vehicle. Exit keys remain active.

Press G (changeable in the Starter's settings) to leave independently. Leave room on
either side of the hull. A passenger can stay after the driver exits.
The empty timer starts when the last rider leaves.

In Gameplay settings, **Take empty TA vehicles after their first drive** defaults to
**Own team only**. With **Either team** selected, the buyer has five seconds from
spawn to board alone. Once the vehicle has been driven and all seats are free,
either team can approach and press the boarding key when offered. The host checks
each request. The vehicle keeps its damage, counts toward the building team's
limit and takes the new driver's team. Only the driver gets field access
(#1115, T3BackEndServer#1033).

For TA-VEH .001, release the left mouse button after seating. When the
hull reading arrives, click to fire or hold for a shot every 1.4
seconds. Steer the hull to aim. The small gold plus marks the next
barrel's direction at 120 m. Close targets may be offset. The Shrike and
Grav Cycle alternate barrels. The Beowulf driver fires the main gun and
the top passenger can fire a separate forward gun. The Grav Cycle rear
seat is unarmed. Mounted shots damage enemy vehicle hulls only.

The chase camera moves in at walls and lowers under overhangs. It eases
back when clear. A failed camera query keeps the last position and
retries. Check for `VEHICLE_VIEW_PROBE_SKIPPED` if the view clips through
scenery. Switching to another camera on the same hull disarms the gun.
If a PlayerState reference drops briefly, the Starter can restore the
chase camera once within one second on the same seat, after the engine
returns the view to its pawn. Firing needs a fresh hull reading and a
trigger release. An intervening camera or seat change cancels recovery.

A shot needs the local chase camera and active controls. A menu, expired
health reading or lost seat disables the trigger. The Starter discards
stale shots and sends exits independently of fire requests. While the
server renews the same confirmed seat, the Starter keeps reading shots.
Initial seat requests and seat changes still run in order. On Windows it checks the
foreground game process. Current observers see the host's shot path as
a light pulse with a third-person bolt trail if resident. The map's fire
sound can fall back to a short resident Light Spinfusor sound. Confirm
both effects in game. A missing cosmetic asset must leave controls usable.

The Starter checks for a walking or falling restart on an acknowledged,
locally owned seat. It applies the host's initial mode once, flying for
the driver or stationary for the passenger. A `VEHICLE_RESTART` line
records a correction. If it cannot verify the API, it reports
`VEHICLE_RESTART_UNAVAILABLE` and keeps the normal host recovery deadline.
A turn check ignores only the current hull's attached crew. Detached
players, obstacles and other craft still block turns.

Asset packs require explicit map selection. The map and host must agree on gameplay
data. A missing or damaged optional model leaves its retail actor visible. An enabled
fleet has no retail hull to show. It requires verified hull, pad and terminal files.

For TA the Starter checks 128 cooked vehicle files and 72 pad and terminal
files. A complete background install also saves the pinned manifests for offline
vehicle joins. It shares the regular pack downloader's cache. If the prepared
game already contains the exact files, they stay in place. Otherwise
the client mounts only the missing pack folders for the private match.
No preview ZIP or manual install is needed.

A T2 fleet requires the map to name both T2-BASE and T2-VEH. The current
channel index must list both exact versions as released. The Starter checks
each manifest against the index and the announced gameplay file, prepares the
three playable hulls with their parts plus the terminal and pad, then verifies
the staged files again before launch. This path has synthetic coverage only.
A released T2 pair and an in-game check are still pending.

For backend #890 and Starter #258, the host spawns ground vehicles
at the linked pad without letting Unreal shift the stock infantry
capsule. The vehicle hull must still clear the pad before deployment
and boarding. Once the host verifies possession it sends the pilot
the vehicle type, instance and team until the first seat confirmation.
If the model is late, the Starter can fit a temporary mesh to the
pilot's acknowledged vehicle pawn. This only works for a recent order
from that player's terminal. A replicated model replaces the local one.
Older builds still use the ordinary replicated model. Update both sides
to get the full fix.

The host supplies each vehicle's identity. The Starter confirms the
occupant's seat every five seconds, including while a menu is open
after boarding. If the vehicle never appears or the client loses it for
15 seconds, the host attempts a safe exit. An obstructed exit retries
until there is room.

The prompt shows deployment and boarding progress. If a request fails,
check for a flag, base power, pad clearance, team limits and cooldown.
The driver and passenger see their current hull health alongside speed.
A missing health reading clears after 12 seconds. A destroyed vehicle
stops while the host looks for a clear way out. Give trapped riders room.

When the optional model cache still contains an older station pack, a
vehicle join prepares the announced versions even for an unchanged map.
The previous cache remains usable on other maps. If an open menu holds
conflicting files, exit the menu session before retrying.

The pilot polls movement every game frame while focused. Observers,
passengers and players on foot keep the regular interval. A blocked
turn leaves the last clear heading available for a reverse turn.

On deployment the Starter waits up to 1.25 seconds for the exact replicated
vehicle. When a local infantry model exposes its jet ignition effect, the
Starter plays a separate one-shot effect at the new craft. Late joins do
not replay deployment. Front, back, left and right hits drive the published
Grav Cycle damage shapes. These cues do not change collision or health.

The client waits for the local player state before starting the fleet.
On controller replacement it can recover an already fitted replica with
the same attachment, mesh, materials, transform and collision state.

A purchase starts two team-coloured lights on the linked pad. They circle
the piston ring and converge over 2.5 seconds. The .002 pad has no source
animation clip. A local copy turns the centre ring once after all 112
joints and a hidden test rotation pass. A failed check keeps the static
mesh and lights. The actor and its collision stay fixed. A cancelled
order restores the mesh immediately, even for observers. Late messages
cannot cancel another purchase. Older hosts can send the pad ID alone.

Vehicle audio follows the map's environmental sound selection. The
Starter checks map overrides first. For TA-ENV it can also match 17
station and vehicle events by the exact wave asset and source name.
The December 20 test index marks TA-ENV as unreleased, so normal sync
skips it. If a vehicle match requests TA audio and TA-ENV is missing,
the Starter can use an already staged T2-ENV pack for vehicles only.
It uses the Outrider engine and boost for the Grav Cycle, the tank for
the Beowulf and the Shrike for the Shrike. It also recognizes the mount,
dismount and Shrike blaster cues. The map's own choices take priority.
No extra download is requested. Other map sounds and music stay as authored.

A mounted shot starts at the reported muzzle and follows the firing hull.
Missing station, boarding, exit and weapon cues can use short retail sounds
already in memory. A silent client can still use the vehicles. Continuous
engine sounds require a compatible environmental sound pack.

When a compatible sound pack is available, test with two clients. Listen
for startup only on deployment, idle and fast engines as the craft moves,
boost while driving and a single explosion on destruction. A clean exit
should stop the engine without an explosion. A late join should hear
the running engines without repeating the station sounds.

Native rendering, handling, audio and health delivery are pending.
Check the charge lights, ignition effect and Grav Cycle deformation
on a second screen. Both tank guns currently follow the hull.

Earlier cooks (TA-VEH up to 2026.12.20.001, TA-BASE up to 2026.12.21.001) had
displaced parts in the cooked tank, terminal and pad vertices: Unreal applied
each bone's bind twice. The Starter repaired them in render copies. TA-VEH
2026.12.21.001 and TA-BASE 2026.12.21.002 are cooked from FBX whose bind
equals each bone's time-0 transform (Tribes3MapTool#460), so Unreal holds
every mesh as TA drew it. The Starter now mounts every cooked file exactly
as published, and the terminal keeps its own drawing bounds (its edge at
Y = -52.29 is inside them). The runtime pose check still runs before they appear.
A hidden vehicle mesh keeps refreshing seat bones when supported, and
showing it leaves its attached riders' visibility alone.

Offline comparison against a corrected UE 5.3 cook matched all 24,474
oriented triangles, both UV sets and surface normals. Check the turret,
side engines and material lighting in motion, including the mirrored panels.
When moving to a corrected pack, retire its pinned layout and retest
the paired host and Starter pins, gun mounts and fresh and warm joins.

On a fatal hit or a vehicle destruction boundary the host sends one
wreck notice. With the full Starter kit, look for one large fireball,
an expanding pressure ring and a trail of rising smoke. Check both a
rider and a distant spectator. The blast uses the last observed position
of that hull. A viewer who never saw the vehicle has no position to use.
Normal exits play no wreck effect.

The short, non-colliding breakup still waits for the hull to leave.
A blocked ejection keeps the real hull and skips the duplicate shell.
Older kits without the optional effect retain their flash and breakup.

The reference for #968 is Longwater's dry carrier strike in
`TheSill/Source/Longwater/SillEffectsTrial.inl` (yard, frame 112).
`SillEffects.inl` supplies the ignition, vent and soot timing.
`SillPressure.inl` and `SillShock.h` supply the wave profile. The Starter
draws it at half scale, with a 28.5 m core and a 49 m wave radius over
1.18 s. A translucent rim replaces the original refractive surface.
Smoke fades out by 10.26 s. Up to eight local effects can coexist.
There is no added force, damage, collision or camera motion.

The same receipt picks one of three positional reports from Longwater's
`TheSill/Source/Longwater/SillMix.h`. The original
`SillAudio::FClip::BakeWarhead(EBlast::Carrier, seed)` uses seeds 12650,
12963 and 13276. To regenerate just those sounds, use the build command
in `tools/export_vehicle_blast.cpp` with the team's original source.
The exporter layers short pitch shifts and early reflections of each
take into its initial crack and pressure hit. The late air wash falls
away under the thunder. Each 2.75 s mono WAV is 24 kHz PCM16 and plays
as one voice. No music, scene mix or third-party recording is included.

The Starter opens the clip paused through WmfMedia, using the game mixer.
The sound starts at the wreck with a 15 m core and fades out by 140 m.
Up to four reports can play at once. An unavailable decoder or a wait
longer than 450 ms leaves playback to the existing map cue if present.
Once playback starts there is no second cue. Check sound and frame time
in the full Windows and Linux kits, including a spectator near the wreck.

The full release ships `runtime-fixes/vehicle_blast.lua`, two PNG sheets
and `vehicle_blast_1.wav` through `vehicle_blast_3.wav` together.
The incremental update file list is unchanged.
To rebuild the textures from the original team's generator outputs,
run `node tools/convert_vehicle_blast.mjs <path-to-TheSill/Saved/VFX>`
with Node 22.2 or later. The converter checks both source hashes and
retains all 64 frames of `Blast.tga` and only the smoke, collar, glint
and ignition cells (5, 6, 7 and 14) of `Impact.tga`. It halves texture
dimensions and softens the glint edge for the 5.3 translucent material.
No Unreal 5.8 packages ship with the client.

The station and pad models start hidden. The Starter checks each bone
against its reference pose before displaying the model. A rejected mesh
leaves collision and the station service in place.

For the Shrike, have an observer watch both rear engines during climb,
level flight and descent. Their exhaust should angle down, return to
neutral and angle up respectively. The front pair stays fixed to avoid
the hull. The client tests the rear joints on a hidden local mesh first.
Look for VEHICLE_NOZZLES_READY in client diagnostics. If the pose cannot
be verified or stops responding, VEHICLE_NOZZLES_STATIC reports the
fallback. The seat anchor stays on the original model and the pawn keeps
its own hull collision.

# Private lobby speed caps (#599, #1045)

During setup, the lobby leader can open **Lobby mutators → Gameplay** and
choose a speed for each armor class, then press **Apply** or Enter.

- **T3** keeps the usual movement settings. This is the default for Light,
  Medium and Heavy. Older presets saved as **Off** still select **T3**.
- A whole number from **1 to 999 km/h** lifts the native limits and caps
  total speed, including vertical movement, at the chosen value.
- **No limit** lifts the native limits without a total speed cap.

A number or **No limit** raises the jet, fall, ski and flag-carrier limits
and sets jet braking to zero. Separate gameplay overrides still apply.
Flag-carrier air drag has its own setting. **Reset to defaults** restores
**T3** for all three classes.

The host and Starter confirm each movement setting by reading it back from
the same player. A number rounded to the game's 32-bit precision counts as
a match. If the field stays unchanged, they retry once after four 25 ms
polls. When the match ends, they restore only settings that still match
the values they applied.

Only supported private hosts show the controls. The host enforces the cap
and the Starter predicts it on the local player. Public and ranked matches
keep their usual settings.

# Skin Studio candidate (#588)

Open **Armor > Skin Studio** to create, save and equip designs. All 18 starting
weapons and the three armor classes have design slots. Use **Download or update
skins** to install the [official library](OFFICIAL_SKINS.md), including the
reviewed materials required for in-game rendering. The editor can save designs
offline. Previews are approximate and use a sample if the model is missing.

Personal designs start private. Checking the sharing option requests visibility
in compatible matches where the server grants access. Owners can still use
private designs when sharing is unavailable. Existing weapon finishes take
precedence for their item. This candidate needs the versioned Starter release
and the paired host change in T3BackEndServer#809 for match sharing. The live
catalog and any purchase flow are outside this source change.

# Starter weapon picker and retail loadout

Armor > Weapons groups the native inventory under Light, Medium, and Heavy.
All lists the complete library and More previews contains models without a
verified retail loadout slot. A number beside a weapon counts its distinct
custom skins in the library, including preview-only variants.

On Windows, choose an installed finish and use **Save skin**.
Starter remembers one finish per weapon across armor classes and applies the
saved finish when the matching weapon is used. Choosing the stock variant
and pressing **Use stock skin** resets that weapon alone. Champion finishes
stay local. The existing supported Light Spinfusor finishes can still be
shared through compatible community matches.

Download the official world materials before joining to see these finishes
in third person. Light Spinfusor uses the native gun and hand socket.
Champion and custom Thumper wraps follow the equipped weapon's skeleton.
First-person projection stays on the view model. If the world materials are
missing or fail verification the native third-person weapon remains visible.
Studio designs use their own world material for armor and third-person guns.

**Set starting weapon** can save a finish and set an item in one starting class
loadout. Up to three slots in that class are retained. **Clear choices** resets
the starting loadouts and finishes on the Weapons tab. Skin Studio designs
and selections are stored separately. The native client checks starting items
against the inventory offered by the match before applying them.

The verified Katabatic inventory offers 18 unique weapons across Light,
Medium, and Heavy. A Windows loopback test with the November 25 contributor
kit confirmed a configured Heavy Bolt Launcher in the spawned player's
replicated primary slot. The multi-finish UI and switch flow are covered by
source fixtures. Live verification is pending. See #216 and
Tribes3-Modded/T3BackEndServer#16.

# Generator-linked interior lighting in portable drafts

The client reads optional lighting links from the verified map descriptor.
It matches replicated native generators by team and approved placement,
then switches a room's baked material slots when its circuit loses or
regains power. A Lua fixture covers same-team circuit isolation, multiple
generators on one circuit, and incomplete replication. A native client
outage and recovery test remains pending.

# Starter Server Browser roster refresh (M6)

Issue #119 restores refresh when a match is selected in the Server Browser.
Starter uses the existing match-list request and shows assigned player names
from its current lobby when that match is selected. Other matches show counts.
The Tk regression test uses the real client transport with a simulated host reply.

# Starter prepared match launch (M6)

Issue #126 fixes a client startup exception after prepared-file validation.
The launch worker now receives the validated projectile settings from the
client entry point. Default joins keep stock settings and configured joins
install the requested settings. The prepared join regression check reproduces
the old exception and verifies both paths through the native launcher handoff.

# Per-map objective cache handoff (M5)

Starter now carries the verified per-map cache selection through game
preparation and launch. The shared-cache error on Beggar's Run occurred
after its verified objective download. Authored objectives always use the
host hash in the selected cache. Existing prepared records using the
legacy shared cache remain supported. See issue #89.

# Starter r95 regression recovery (M6)

Issue #121 reconciles the controls players had before r95 with the current
Starter source. It restores the Phoenix backdrop and launcher skins, map
download queue, lobby-code paste, Steam name fallback, first-launch retail
import and the textured armor viewer. The signed builder embeds the artwork
and viewport through paths already covered by the updater. Local Play,
lobby mutators and the signed map and game runtime remain in the candidate.

Production rollout remains pending after review and qualification of the
signed release from main.

# GameServer01 compatibility candidate

The paired release keeps Public CTF team choices, remaining roster counts,
and rejoin during a locked round. The Maps panel uses the current catalog
with conditional refresh and reads optional authored minimap settings from
the same verified session manifest as map assets. Legacy clients continue
to receive the original manifest format.

The integration checkout combines the boundary and projectile controls,
authored liquid effects, ranked PUG, stable staging recovery, and the
optional Local Play candidate. The local source suites pass. Independent
reviews, final signed packages, native gameplay qualification and production
rollout remain pending. See issue #89 and Tribes3-Modded/T3BackEndServer#86.

# Local Play candidate

Windows Starter packages with the local runtime can start a local host
from Play. Lobby Browser displays a **Local host · This PC** entry
whether or not its remote host responds. Opening the entry uses the
normal lobby and game launch flow with a separate local map workspace.
Play and Lobby Browser both provide the host controls. The local lobby
accepts an editable player name. Starter owns the local service and
removes the browser entry when it stops.

The client pins the TLS identity generated by its own local session,
keeps hostname verification enabled, and uses the same authenticated
UDP bridge as Direct Host. The source tests cover local endpoint policy,
shared file staging, and the offline launcher path. A complete private
Windows package with a frozen 14-map catalog passed the bundled Python
and Tk test of starting, opening, creating a Damnation lobby, and
stopping from Lobby Browser. Shutdown closed the local endpoint and
left the owned Windows Job empty. Native player join remains pending.
See frontend issue #78 and Tribes3-Modded/T3BackEndServer#92.

# Authored mission boundary warnings

The connected client reads opt-in warning markers and the local sound
actor from the cooked map. Crossing the boundary shows a HUD message
and plays the map's cue for the controlling player. The warning service
clears its own label on reentry, death or travel. Source verification
checks that the signed runtime embeds the same code as the offline
preview. Retail runtime HUD and audio qualification remains open.

# Windows stable game cleanup recovery

The owned Windows game wrapper joins a named, kill-on-close Job before it
launches the game. The stable game reservation records that Job's identity
alongside the existing owner evidence. A later launch uses the normal terminal
receipts first. If the receipts are missing after an interruption, it can
release the reservation once Windows confirms the recorded Job is gone. A live
Job or an inconclusive lookup keeps the reservation. Older reservations without
a named Job still require their original cleanup receipts.
The desktop Job evidence can release the reservation even if the previous
session directory has gone away.

The change fits the existing signed Windows update allowlist.

# Local Play candidate

Windows Starter packages with the local runtime can start a local host
from Play. Lobby Browser displays a **Local host · This PC** entry
whether or not its remote host responds. Opening the entry uses the
normal lobby and game launch flow with a separate local map workspace.
Play and Lobby Browser both provide the host controls. The local lobby
accepts an editable player name. Starter owns the local service and
removes the browser entry when it stops.

The client pins the TLS identity generated by its own local session,
keeps hostname verification enabled, and uses the same authenticated
UDP bridge as Direct Host. The source tests cover local endpoint policy,
shared file staging, and the offline launcher path. A complete private
Windows package with a frozen 14-map catalog passed the bundled Python
and Tk test of starting, opening, creating a Damnation lobby, and
stopping from Lobby Browser. Shutdown closed the local endpoint and
left the owned Windows Job empty. Native player join remains pending.
See frontend issue #78 and Tribes3-Modded/T3BackEndServer#92.
# Map-declared soundtrack playback

The candidate restores the signed Direct release's Windows soundtrack
player and reads the choice from the verified map descriptor. It also
resolves cooked tracks by map override, selected pack and default pack.
Cooked assets must use the native music submix. Lua tests exercise candidate
fallback, volume, match-end cleanup, and travel between worlds using the
same track. The Windows helper opened the live desert and ice track blobs in
a silent playback probe. A private Damnation 2026 match selected its
fixture descriptor's desert track and cleared the request when the normal
round timer expired. A separate private match loaded an original cooked
Sound Wave through the map override and played it on the native music
submix. Its component gain changed from 0.40 to 0.20 after the music
setting was halved. Windows reached the memory reserve before this
two-process test could observe round-end cleanup. A standalone test set the
native game state to post-match and confirmed the cooked component stopped
in the same world. See frontend issue #85.

# Small-screen Play lobby

The Play lobby keeps team rosters side by side, groups match setup fields, and keeps the match actions visible at the bottom. Join and create fields collapse while a lobby is active. Supported lobby options such as spectators, bots, and flag indicators are available under **Advanced rules**. At narrower widths, fields and secondary match actions can wrap while preserving their enabled states. See frontend issue #72.

# Private lobby lock

On supported hosts, the lobby leader can change **Lock lobby after start** in
**Advanced rules** until the match starts. The checkbox follows the server's
saved value for everyone in the lobby. The Create Lobby option sets the initial
value. A locked match still allows original players to rejoin. See frontend
issue #75 and backend issue #91.

# Blink cue timing

The owning client applies the authoritative Blink movement and presents one
departure and one arrival. The arrival cue and first-person flash wait for
the movement to reach the player. Nearby observers still receive the native
host cues. The fix for duplicate cues is tracked in frontend issue #60.

# Play and ranked stats

On a host that advertises ranked PUG support, Play offers a 7v7 queue.
Choose a role before joining, or select Flex to fill an open seat. Use
Update queued role to change your preference. Each team has two Cappers
and one each of Medium Offense, Heavy Offense, Medium Defense, Light
Defense and Heavy on Flag. With T3BackEndServer #1488 the queue shows
preferences and the ballot shows your assigned role beside your team.
The match waits for all 14 players to join the game (#1032).
The launcher shows the automatically assigned teams, three-map ballot,
winning map, and server-confirmed loading progress. Launch game verifies the
selected room and map before connecting through the owned client session.

Stats shows the host's ranked leaderboard and individual player totals.
Click rank, μ, record, grabs or flag time to choose the leaderboard sort.
Player search and My stats work against the same rating store. A host
without ranked support continues to expose its existing launcher views.

The retained client modules support the same Windows and native Ubuntu
launch paths. Full native ranked play still requires a 14-player test.

# Private-match fall damage

Starter shows **Fall damage** beside **Flag indicators** when a host
advertises the rule. The lobby leader can change it while setting up the
match, and the lobby reads back the host's selection. It defaults to off.
Damage is calculated and applied by the host. This client candidate remains local.

# Spectator camera modes

The client also applies the body presentation and ski-label repair when the
native death camera follows another player. This path leaves the view target,
input, AFK policy, and respawn under native control. It restores presentation
when the player respawns or the remote view ends.

Spectators start with the chase camera. In open space the camera sits 7.324 m
from a raised pivot and looks down at a steady angle. A world-static sweep
selects a raised or shoulder angle when a nearby wall blocks the usual view.
The camera retracts immediately. It waits for another 32 cm of clearance
before switching back to the usual view near an obstruction. Chase follows
the rendered mesh each game frame when supported, with a 20 ms timer fallback.
The client writes the resulting pose directly to the camera because the
spring arm socket can retain its initial position on a remote actor.

If the game supplies no initial view, the observer starts with the first
ready player. Left and right click move forward and back through team
members in player ID order, including those respawning. A Starter without
the native ID lookup uses a stable order based on player state instead.
If the roster is unavailable, each click requests one native step. The
spectator tracks the selected player's state through death and follows the
replacement pawn once it is ready. A departure releases that selection.
F7 selects first person, F8 selects chase, and middle click
switches between them. Explicit perspective keys also refresh a cached camera
when the controller already reports the requested mode. The selected perspective
persists across target changes and respawns.

**Optional spectator camera roll (#45)** starts off. While watching in either
view, hold **Left Ctrl + Left Shift** and **Left** or **Right** to roll at
90 degrees per second. Release to keep the angle. **Left Ctrl + Left Shift +
Down** removes the offset, including in first person where the original
eye roll remains. Changing targets, respawning or starting another match
clears it. The controls need the game clock and keyboard input. They pause
while the mouse cursor is shown. No settings are saved.

Only the spectator's local lenses rotate. The HUD and minimap stay upright.
Player and death cameras, aim, movement, gravity and hitboxes are unchanged.
A rendered spectator check is pending.
The spectator follows native mesh and material replacements and refreshes
cosmetic overrides that arrive on the original material after the view opens.
The observer HUD also suppresses the default “Text Block” beside “SKI TOGGLE”
and restores the label when the native HUD supplies a value.

First person follows the viewed player's native eye position and field of view
and takes its rotation from the player's replicated aim. When the native
spectator pawn or view is briefly unavailable, the client waits for it and
re-enters the selected perspective once it is ready. This preserves the
spectator-only camera scope.

On the signed Windows r94 and Linux r26 builds, observers still reported
a split body in first person and jitter in chase. This follow-up activates
only the selected viewer lens and holds the full body presentation until
the camera reaches the eye. Chase follows the rendered mesh's interpolated
position and eases replicated heading changes along the shortest arc. The
viewer refreshes skin material overrides on each perspective change.

Remote pawns normally lack the owning client's first-person arms and
weapon. The spectator builds local viewmodel components from the active
weapon descriptor and the stock tactical arms. The arms follow the
weapon's pose and take their primary dye from the player's visible armor.
The components use the native foreground material setting and culling
bounds. The chase view restores the remote avatar and its own materials.

The isolated Unreal fixtures checked camera selection, chase attachment
movement, static clearance, dynamic blockers and the first-person weapon
and arms against the native player view. A rendered multiplayer check
through Starter Live Matches is still required before release, including
remote skin changes, fast skiing and spectating through a respawn. See
frontend issue #76.

# Friendly flag carry border

The CTF score bar draws a red border around the local team's flag icon while
a living opponent carries it. The border clears when the flag detaches or
returns home. It follows the current native HUD icon after a rebuild.

# Community map lighting

A verified objectives descriptor may set `ambient_fill={sky=6,targetSky=3}`
to reduce skylight intensity only when it still matches its cooked value.
The optional `fog` table accepts pairs of cooked and target values for
`FogDensity`, `StartDistance` and `FogMaxOpacity`. Every supplied value must
match before any writes. Without this field the map keeps its cooked lighting.
Re-export and republish older maps that need a lighting adjustment.

Legacy snow requires all 48 local, nonreplicated, collision-free snowfall
groups in the selected world. Authored weather takes precedence. The pinned
compatibility files remain for older launchers pending backend #989.

Two retail references remain under #738. Crossfire supplies the game's
shared minimap render target. Drydock identifies the standalone bootstrap
world where the launcher can start or retry a connection. Neither condition
selects behavior for a conversion. In-game comparison is pending.

# Community minimap capture

Starter matches the loaded level against the community package path. The
capture uses the loaded `ValWorldSettings.MapSize` for its orthographic width
and calls the original widget to use that same scale for markers and zoom.
Same-world cooked meshes from the map's asset group set camera height and
clipping. Maps that already provide a capture use it normally.

The background is captured as soon as the HUD texture is bound. Radar icons
can attach later when both native sensors are available. Regression tests
exercise generated catalog rows for Kata, Minotaur, Beggar's Run and Quagmire,
plus retail and authored-capture controls. This is a local client candidate.
Rendered minimap verification is pending.

# Client staging cleanup

Starter now launches the game from a stable private path per installation and
workspace. Each preparation creates a fresh `client-*` record for the lobby,
profile and log evidence. The game executable and runtime files are reused when
their digests match. Each preparation refreshes its map inventory and removes
stale files inside its private game tree. An exclusive lease and owned Job
receipts keep preparation from changing a running game's files.

The in-game menu runs that same kept game (#394), so one install and channel
has one `TribesRivals.exe` path for the menu and for classic matches. The menu
holds the game's lock for its whole session and removes nothing when it closes.
A match prepared or joined while the menu is open only adds its map files to
the running game (`client.py --prepare-only --menu-open`): nothing is removed
or rewritten, and that mode is refused unless another holder has the lock.
If that cannot be done, the match is prepared in a `client-*` folder of its
own and linked from there, as before, and the log says why
(`CLIENT_MENU_FALLBACK`). If the menu cannot use the kept game at start, it
stages a folder of its own for that start and says why.
`PHOENIX_MENU_OWN_FOLDER=1` forces that older way.
Before then every menu start staged a new `client-*/game`, so Windows, the
graphics driver and the firewall saw a new program each time.

Each menu start, while it holds the native resource gate, removes the
`client-*/game` folders that earlier menu starts left behind and logs each
with its size (folders with a match `session.json` are left for the command
below). It also removes all but the newest 5 `unreal-menu-runs` folders and
trims the map download cache, which is otherwise trimmed only while the kept
game's lock is free.

Starter still retires historical per-session `game` folders after confirmed Job
cleanup. Session logs and saved profiles remain available for troubleshooting
and settings migration.

Run `python tools/cleanup_client_sessions.py --workspace <workspace> --package
<installed-Starter>` for a dry run of historical cleanup. Add `--apply` with
Starter closed to reclaim expired payloads with confirmed terminal Job records.
The command keeps the evidence and reports how many payloads need manual review.

# Map-local weather

The Direct Starter requests verified `lua/<MapId>/objectives.lua` descriptors
with its map inventory. A weather-only edit refreshes the cached revision before
joining, even when the cooked files are identical. The private catalog uses the
selected map and the public catalog prepares weather for map rotation. Omitted
weather uses the existing built-in Lua default. Explicit `weather=false` opts out
of scripted weather. Older hosts can still use descriptors from a full archive.

`lua/weather.lua` animates cooked cosmetic actors for snow, sand, rain, ash
and wind. Set `weather` on the table returned by `descriptor(row)` or on the
top level of a format-1 placement file. Supply `kind` and an ordered
`actors` list with zero-based indices. Optional `density` is the active
fraction (0 to 1), `speed` is in cm/s, and `wind={x,y}` sets world-space
horizontal velocities in cm/s. `tint` and its original alias `color` accept
three linear RGB values (0 to 1) for the cooked material's `WeatherColor`
parameter. Rain and ash need their own cooked meshes or materials.

For rooms and tunnels, add `exclusions={{center_cm={100,-200,250},
half_cm={500,800,300},yaw=90}}` to `weather`. Supply up to 16 boxes with
world-space centers, positive half extents along the box's local axes, and
yaw in degrees about world Z. Each enabled mesh receives the vector
parameters `WeatherBox1_Center`, `WeatherBox1_Half`, and
`WeatherBox1_Axis`, continuing through `WeatherBox16`. `Axis` is the box's
local X direction in world space. The material masks each flake against the
boxes in world space. Author unused slots with zero half extents and ignore
them in the material. The runtime writes the box parameters once at setup.

For the optional whole-weather fade, set `fade_when_camera_inside=true`
and have the material apply its scalar `WeatherOpacity` (default `1`).
The client fades between `1` and `0` in about half a second as the camera
leaves or enters an exclusion. This also fades visible outdoor weather
while the camera is indoors. Use the box mask alone to keep snow visible
outside doors and windows.

A map can also draw its weather itself and declare it under its own name
with a second entry, `weather_drawn` (#383, with
Tribes3-Modded/T3BackEndServer#598, whose `docs/MILF_WEATHER.md` is the
spec): `weather_drawn={kind="leaves",actors={{actor="MyMap_Weather_00",
index=0}},exclusions={...},fade_when_camera_inside=true}`. `kind` is the
map's own name for it (letters, digits and underscore, at most 32); there
is no list of kinds. The actors follow the same rules as in `weather`, and
their materials move the weather round the camera and mask it indoors on
their own. The client sets the `WeatherBox` parameters, fades
`WeatherOpacity` when asked, and hides the actors for Weather Off. It
moves nothing and sets no density, speed, wind or tint. A map may have
`weather`, `weather_drawn` or both. A client from before this entry never
reads it: the weather still shows there, without the indoor fade and
without Weather Off.

For local lighting, set `lighting={actors={"StormLight"},intensity=2500}`
with the names of cooked, movable, non-replicated PointLights and the
intensity in each light's authored units. Use `kind="lighting"` for a
lighting-only descriptor with no particle actors. The source retains
`snowblind_weather.lua` as a compatibility stub. Packages targeting a host
that still fingerprints the original weather file preserve those bytes and
load `weather.lua` for the newer client.

The Windows and Steam Proton wrapper accepts a verified host objectives
snapshot through `--map-objectives`. These descriptors are shipped as
inventoried client files, outside the cooked-map download feed. The signed
Direct Starter release can also stage the tested weather runtime and
Katabatic T2 descriptor in the owned session directory. A signed runtime
takes precedence over the archive's runtime. Verified packaged map descriptors
take precedence over fallback descriptors, including an explicit opt-out.

# Native flag widget callback

Both original flag widgets require the flag actor, current holder info and
previous holder info in OnFlagHeldChanged. The decoded handlers read only
the current holder info. The optional HUD pulse now supplies all three
arguments. A regression checks both callbacks during flag return.

A rendered client with this local candidate processed both at-home flag
states without an optional marker error in a private High Octane 2026
match on GameServer01. The same client received one initialized bot per
team, and both moved. The test ended with its room closed and its Job
empty. The flags stayed home, so this run did not exercise a projected
pickup or toss marker. This client candidate has not been published.

# Flag indicator return reset

The enabled marker now reads the native `HolderInfo.bReturned` flag and
passes return transitions through the original widget's
`OnFlagHeldChanged` handler. The retail Blueprint caches that struct,
clears its return timer and hides the moving objective when returned.
Its Tick also stops tracking a returned flag. The custom pulse now honors
that visibility and ignores a stale holder while the return is replicated.
The original stationary base widgets receive the same flag-state update,
restoring their native home labels from the flag's returned state.

The return regression covers both team flags, delayed owner/movement
cleanup, timer reset, repeated pulses and the next pickup and toss. The
previous implementation fails the same regression. All 187 client tests
pass with seven skipped, and the source check verifies 14 shared contracts.
Signed Direct Starter revision 19 is published on GameServer01. The live
HTTPS index signature and all seven payload hashes were verified. A
disposable copy of the installed revision 18 updated to revision 19
through the live feed, changing only the flag HUD Lua and its inventory.
Live rendered qualification is pending.
The decoded retail widget used for the comparison is retained outside Git
under `verification/flag-indicator-motion-20261028/widget-functions.json`.
The companion base widget decoding and review are under
`verification/flag-indicator-return-20261110/`.

# Community flag indicators and radar scale

The enabled flag indicators follow the replicated flag or carrier from the
client HUD tick. A carried flag uses the native owner or attachment to
distinguish active possession from the old holder that can remain after a
toss. A zero-size native flag canvas uses viewport DPI for placement.

The radar uses the same world width for the scene capture and the original
map widget's projection. Widths come from the playable bounds of 15
community maps, rounded up with ten percent padding about the map origin.
Damnation 2026 uses 155,000 cm. The native zoom, sensor power, and spotting
behavior remain under the original game. Maps without surveyed bounds use
the authored width.

An isolated rendered Damnation 2026 client projected both flag widgets,
bound both radar sensors, and reported a 155,000 cm projection width at
native zoom 1.0. A pickup and toss regression test covers the stale holder.
The signed Direct Starter update is revision 17. It adds radar capture and
sensor binding for the catalog entry for Katabatic T2 2026. A rendered match
used the map's authored 190,000 cm width at native zoom 1.0, projected both
flags, and received one classified bot on each team. The live update index
and Lua payload passed HTTPS verification.

Connected client checks covered all eight 2026 entries in the live catalog.
Each projected both flag markers and used its map-specific radar width at
native zoom 1.0. Damnation and Katabatic T2 ran with rendering enabled.
The remaining maps ran headlessly. Seven maps replicated one bot per team
to the connected client. Rollercoaster lost its live connection after the
HUD checks, then an isolated host using the deployed bot rules confirmed
one classified bot per team.

# Linux Proton r12

The Linux package is built from the published Windows r12 archive and bundles the 22 current map fingerprints from the approved host. The Proton bridge gives the shared Starter and signed updater the Linux CA context and keeps the existing Steam command and owned-process preflight. Steam/Proton multiplayer and Steam Deck Gaming Mode require separate gameplay qualification.

# Windows r12 automatic updates

The Windows Starter checks the signed r12 update channel before loading its desktop modules. The channel can update supported Starter modules and community gameplay Lua. The existing map catalog handles cooked map files, and Steam handles the original game.

The bootstrap verifies an expiry, revision, Windows CNG signature and individual file hashes. It downloads only differing files and holds a folder lock for the lifetime of the desktop app. Interrupted installs and startup failures restore the prior files from the update journal. See [publishing Starter updates](STARTER_UPDATES.md).

# Flag toss release position

The player client seeds the detached flag from its first replicated movement update. The visible flag and its local collision use the same actor root. The handoff applies once after detachment and preserves the server's toss, hit and bounce behavior.

In an isolated Katabatic toss, the baseline proxy started 107.83 cm from its first server position. With the correction, the proxy matched that update in the release frame. All 150 client tests and 13 shared contract checks passed, and all three owned native Jobs finished empty. The loopback client received later movement updates in a burst. Rendered flight and bounce shots during a live match still need a player retest. Native evidence is under `verification/flag-flight-snap-20261108` outside Git.

# Windows r11 host map catalog

Starter reads the approved host’s advertised map IDs and labels. The host can add compatible cooked CTF maps with the current client runtime. The downloaded revision binds the new level definition to its verified inventory before the isolated client selects the level. The starter continues to use the r10 download protocol when connected to an older host.

# Windows r10 map syncing

The Starter checks the connected lobby's map inventory in the background. Existing bundled and cached bytes are reused by SHA-256. A join compares the server's match fingerprint with the available revision and sends the selected revision through the existing owned preparer. A downloaded revision only supplies cooked map files to the isolated game directory. Lua, binaries, the Steam installation and the distributed client files stay outside map syncing. A changed map requiring new runtime or base-game files still needs a client release.

# Post-match Escape candidate - 2026-11-06

The original in-map results widget owns both the final scoreboard and summary tabs. Its original `OnNavigateMenu` action requests the stock `StartMenu` when `Result` is the top route. The private player runtime adds a fallback for Escape only on that owned, visible results widget after the replicated gameplay-ended phase. It defers to the stock handler, skips other routes and ignores the Escape that just closed the original menu. It does not change the desktop launcher.

Private revision `post-match-escape-20261106-r1` is installed on the local community client with a rollback backup. The installed Lua matches the source and preserves the latest Heavy Bolt trail update. All 139 client tests and 12 paired source contracts passed. In an isolated original Katabatic match, the registered fallback callback opened `StartMenu` on the actual final summary. The subsequent close fixture stopped at its Blueprint reflection check. Physical Escape and closing in the rendered game still need a player retest. The paired live server now preserves the original results phase. The stock retail install and public download are outside this activation. Evidence is outside Git at `verification/post-match-escape-20261106/deployment/VERIFICATION.json`.

# Heavy Bolt whiteout follow-up - 2026-11-06

The user's recording shows a large cyan effect covering the view after firing Heavy Bolt and switching weapons. The running client's Lua and event markers confirm the previous stowed-trail correction was loaded; the earlier component-state qualification did not establish that the visible whiteout was fixed.

The private `fix/heavy-bolt-whiteout-r2` candidate excludes stopped/unknown-state projectiles, resets inherited first-person Niagara override parameters when selecting the original world-space trail, and changes each observed live projectile only once. It retains the existing exact local-player, weapon, world and component-owner guards and does not change projectile physics, damage or ammo. These are plausible unguarded cases identified from the clip and original Blueprint inspection, not a confirmed visible root cause.

Validation: all 125 client tests and paired source checks pass, including stopped-effect exclusion, override reset, native asset revisit, new-flight state cleanup, input-release isolation and canonical embedded Lua checks. No native game was launched or stopped for this follow-up. Visual confirmation, installed activation and public release updates remain separate and pending; r7 still contains the previous candidate.

# Flag toss aim server update active - 2026-11-06

The current client passed the pinned-TLS readiness check against private host revision `flag-toss-aim-20261106-r1`. The host supplies the player's aim to the original flag toss. All 134 client and 136 backend tests pass. Grounded toss flight remains for in-game verification.

# All-three Chaingun private server candidate active - 2026-11-06

Private server revision `turret-damage-chain-candidate-20261106-r2` is active after the user's authorized restart. It covers original Light, Medium and Heavy Chaingun main abilities. The existing installed client passes the pinned-TLS readiness check against the fresh server; no download/runtime change is required. All 134 client and 127 backend source tests pass. Sustained incoming damage and actual enemy tracer rendering remain for the user's gameplay test.
# Observation turret capture diagnostic follow-up - 2026-11-06

The test-only repair fixture releases its original input as soon as captured ownership replicates. The paired native Katabatic baseline completed capture and release while both observation turrets still had zero grants. The server's host-only correction verified both original guns equipped; enemy-player fire remains unverified. No client runtime or public release changes. All 134 client tests and paired source checks pass.

# Light / Medium / Heavy Chaingun server extension - 2026-11-06

The paired private server candidate now covers the original Light Chaingun, Medium Chaingun and Heavy Chain Cannon main abilities with the same ownership guards. This requires no player runtime or download change. The user will test sustained damage and opposing-view tracers; no additional native game was launched for this follow-up. Backend source validation passes 127 tests and paired contracts are unchanged.

# Paired private server candidate ready for user testing - 2026-11-06

The paired laptop server now runs private candidate `turret-damage-chain-candidate-20261106-r1`, preserving its latest repair-capture and onboarding fixes. The current installed client passed the pinned-TLS readiness check against the restarted service; no client Lua or release was replaced by this task. All 134 client tests and 126 paired backend tests pass. The user will perform the turret gameplay tests. Incoming damage and opposing Medium Chaingun tracer appearance remain unverified candidates; see the paired backend deployment record. Original game assets, keys, populated settings and native logs remain outside Git.

# Foreign Chaingun delivery observations - 2026-11-06

The private incoming-damage fixture now includes an exact foreign-source native projectile/cue observer, including OnRep events, the actual Niagara trail asset and its visibility fields. Five focused observer simulations and all 134 client tests pass; paired source checks pass. The actual Heavy Gladiator item and mortar secondary slot replace incorrect diagnostic selections. No player runtime was modified. The paired server has a narrow Medium Chaingun prediction-branch candidate awaiting the native comparison; an original host-only inspection confirmed its authored 3P trail and enabled replication defaults, but does not establish peer rendering. Further native launches are paused for the user's Bolt white-screen comparison. No installed client or release was updated.

# Incoming turret damage and tracer diagnostics - 2026-11-06

`fix/turret-damage-chain-visuals` preserves current server-access onboarding and personal-turret diagnostics, adding a private original-input fixture for the paired incoming-damage investigation. It requests original loadout items, verifies the selected native weapon, and records original projectile/trail events. It does not change player Lua runtime, replay effects, grant weapons or establish rendered enemy tracer visibility. All 129 client tests and paired source checks pass. Native incoming-damage results are unresolved; two flight runs stopped at the existing live memory reserve with original Job cleanup confirmed. No installed client or public release was updated. The paired backend's `docs/TURRET_RECEIVE_INVESTIGATION.md` records the candidate, negative evidence and remaining qualification.
# Repair-tool capture diagnostic - 2026-11-06

`diagnostic/retail-center-capture` adds a test-only original repair-tool input fixture for the paired backend Katabatic center fix. It waits for the isolated owned player to be positioned, aims at the original point collision component, selects the original repair slot, discovers the original ability input and presses/releases it. No client runtime, grant, healing or production input behavior changes. A native Heavy-client run observed original InputID 33 and a native four-second neutral-to-blue capture. Its overall harness did not pass: the live-memory reserve stopped it after capture before input-release completion, with all three original Jobs empty. Other teams/maps, recapture and cross-PC behavior remain unqualified. All 129 client tests and paired source checks pass. Public r7 and installed clients are unchanged by this diagnostic source. Additional native tests are paused for the user's Bolt work.

# Automatic server-access setup - 2026-11-06

`feat/tailscale-server-access` adds an optional **Set up server access** window: install/sign into Tailscale, obtain and accept a server-sharing invitation through a public HTTPS bootstrap, then check the existing pinned-TLS lobby connection. Setup work has its own queue and does not clear foreground lobby operations. The paired broker automates device-sharing invitations without adding tailnet members. Only a three-field player bootstrap enters client packages; API tokens and operator/cache files are excluded. New runtime modules are included by the dynamic, desktop and complete-release builders; configured builds accept `--server-access`.

Validation: all 129 client tests and paired source checks pass, including Tk setup controls, TLS/redirect/destination rejection, credential separation and real fixture-ZIP bootstrap inventory/hash audits. Public builds omit the enrollment code and prompt for the one shared playtest code; private builds can preconfigure it.

Private activation is complete: the desktop-shortcut package received only the launcher, two setup modules, player bootstrap and its inventory, with an original-file backup and all 22 map fingerprints/other inventory rows preserved. Its actual bundled Python obtained a real server invitation and connected to the pinned-TLS lobby. Reopen Starter to load the new button. The separate public browser setup page also works with existing r7 clients, so friends do not need a new client release for onboarding: share its stable URL and the one playtest code privately with the group. Provider-backed public-IP HTTPS checks passed the landing page, authorization rejection, API invitation and browser redirect; an external person's actual acceptance and subsequent gameplay remain unverified. r7 and Drive archives are unchanged. The empty lobby was restarted cooperatively through its existing desktop task to activate accepted-share admission; no native game was launched or player interrupted. Evidence is outside Git in `verification/tailscale-onboarding-20261106`.
# Personal turret diagnostic fixture - 2026-11-06

On `fix/personal-turret-fire`, `tools/native_personal_turret.lua` is a development-only original Medium inventory/pack-input fixture for the paired server investigation. It is not included in player runtime or the existing r7 release. Client gameplay source is unchanged; all 121 tests and paired source checks pass. The paired server's isolated two-client original Katabatic run passed original Medium Technician (530) / pack 19 deployment, friendly-only no-fire and enemy targeting/firing with 525 damage while other AI controllers were disabled. All original Jobs ended at zero, with no test mesh override. Other maps, moving targets and cross-PC latency were not qualified; no new client package was published.

# Complete client r7 published

The [2026-11-06 complete r7 playtest release](https://github.com/T24085/T3FrontEndClient/releases/tag/windows-2026.11.06-r7) is public. Its 1,445,723,086-byte ZIP retains the frozen cooked maps and portable/native binaries from the SHA256-pinned r6 parent while overlaying current canonical client source, including `lua/client.lua`. All 5,522 declared files passed streamed SHA256 checks and all 22 map fingerprints match a fresh read of the current server. The exact extracted package passed bundled Python/Tk/control smoke checks, with its original owned Job empty. The included client Lua matches the byte hash used in the Heavy Bolt native firing/stowing run. All 121 release-source tests and paired source checks pass.

All six uploaded asset digests/sizes match locally. The public unauthenticated download returned HTTP 200 with the expected size and ZIP signature, and the public checksum matches. Release source is frontend `9774cd61c61881bb20c5c293c71031e37383c888` with backend reference `09ae7ae52202de365ae091843ceeaf44e9157011`. Visible whiteout confirmation remains pending and is explicitly documented; no additional native game was launched for publication. Private server/client activation below remains separate. Drive archives were not updated.

# Heavy Bolt visual candidate - 2026-11-06

On `fix/weapon-retail-objectives`, a stowed Heavy Bolt uses its original world-space projectile trail after switching weapons. The correction covers the local predicted projectile (which has local authority) and its replicated counterpart, only for the original Heavy Bolt class fired by this exact remote local player. Other weapons and players are excluded. Projectile physics, ammo, damage and per-weapon timing remain native. Visual errors are isolated from input-release handling.

Validation: all 120 client tests and paired source checks pass. The isolated original-game `bolt-r2` qualification (external `verification/katabatic-bolt-20261106`) selected Heavy's alternate primary through the native inventory/loadout request, confirmed the Heavy Bolt grant, fired, switched weapons while the bolt was airborne, and read both projectile copies on the original world-space trail for 20 consecutive samples. Original initial speed remained 11500 cm/s. The actual visible predicted copy and hidden replicated copy were distinguished. All three original outer Jobs ended with zero owned processes. This was a rendered native process, but the whiteout itself was not visually inspected: both available app-control entrypoints failed to initialize with `failed to write kernel assets: The system cannot find the path specified. (os error 3)`.

The paired Katabatic two-client run separately passed both teams' flag returns and one-point captures/resets and all four authored turret initializations. Private activation completed with a saved local backup: only `lua/client.lua` and its package inventory were replaced in the package used by the desktop Starter shortcut. Its bytes match the native-qualified source, all 22 map fingerprints are unchanged, and other inventory rows are preserved. The paired laptop host update is active after an empty-lobby restart through its existing desktop task; pinned TLS confirms readiness, all 22 maps and spectator support, with active capacity 10. External readback evidence is `verification/katabatic-bolt-20261106/deployment/VERIFICATION.json`. Reopen Starter before starting a fresh test. The r7 complete client now publishes the same runtime as a playtest with visible whiteout confirmation still pending. Drive archives remain unchanged; native cross-PC gameplay was not requalified during activation. The diagnostic inventory reader, Blueprint inspection tool and native firing fixture are development-only; original assets, decoded data, executable files and native logs remain outside Git.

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

An admitted player could remain on native staging team 3 while another player spawned. The backend correction is on `fix/multiplayer-join-loadouts` and was installed and activated on the laptop server on 2026-11-04. Readback verified its exact runtime hash, unchanged map fingerprints, all 22 maps and the configured capacity of 10 simultaneous matches. This does not claim ten populated matches were stress-tested.

Fresh isolated native qualifications now observe the staging-team transition, both medium (529) and heavy (531) players spawning, the original match clock advancing, and all five original owned Jobs empty after cleanup. A separate rendered loopback run showed weapon icons and names for light, medium and heavy armor; selecting the original Thumper option updated the menu and the menu returned to gameplay. The earlier 85-second timeout is superseded. These are bounded loopback results, not off-site multiplayer or full-match qualification. The double-shot issue is recorded as fixed based on the user's confirmation. The existing weapon-input fix is already present in the imported frontend.

The direct-port-forwarding friend handoff is experimental and separate. It has transport/source checks, not complete off-site native qualification.

Maps: Damnation, HighOctane, Scarabrae, Stonehenge, Snowblind, Rollercoaster, SnowblindBlizzard, HighOctane2026, Damnation2026, Scarabrae2026, Stonehenge2026, Snowblind2026, SnowblindBlizzard2026, Rollercoaster2026, Torment, DangerousCrossing, Drydock, Katabatic, Wavemist, Hollow, Raindance, Moonrise.

# Team radar with backup sensors

On layouts that declare multiple sensors per team, a connected client
reconciles the native team radar flag from the full set of replicated
sensors. Radar stays online while any sensor still has power and is
operational. The client also waits for all authored sensors before asking
the native minimap binder to populate the sensor layer. The paired backend
change is tracked in Tribes3-Modded/T3BackEndServer issue #38.

## Vehicle observers (backend #932, Starter #258)

The host retries the pad opening once with the same order number. It sends
current vehicle positions and rotations to admitted observers. On a client
without a bound replica, the verified TA model is visual only. It cannot
grant a seat, receive hits or supply collision. A bound replica replaces it.
Without updates the fallback expires after 1.5 seconds. Chase view suppresses
the local first-person Spinfusor ammo and rail energy until camera release.

Check both teams on Blueshift with matching builds. Verify pad opening,
movement, parking, destruction, late join and restoration of first-person
effects. Compare a true replica with the VEHICLE_OBSERVER draw log.
