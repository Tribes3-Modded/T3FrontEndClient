# Clan Wars Rust client for Unreal 5.3

This Windows x64 test client joins the Clan Wars Rust host over loopback or an opt-in private Tailscale connection. Unreal draws the terrain, solid geometry, pilots, discs, flags, and HUD from the server's map and match state. The Rust library checks the map fingerprint and provides the terrain grid and box geometry. The host owns movement, collision, damage, and scoring.

## Build an isolated copy

1. Copy this `rust-client` directory to a build directory outside Git. Set `$project` below to the copy.
2. Build the matching backend checkout with `cargo build --release --locked` inside its `rust-stage1` directory. Use a Cargo target directory outside the checkout.
3. Put `include/tribes_rust.h` and the matching `release/tribes_rust.dll` in `$project/RustSdk/`. Copy `maps/crosswind-divide` from the backend checkout into the build directory beside the project. Keep the sample map's manifest and member files together.
4. With Unreal Engine 5.3, the Windows C++ toolchain, and the .NET Framework SDK available to UnrealBuildTool, build the editor target. Set `$engine` to the Unreal installation directory, which contains `Engine/`. Use the workspace's cooperative native-resource gate for build and game runs in the shared research environment.

```powershell
& "$engine/Engine/Build/BatchFiles/Build.bat" TribesRustClientEditor Win64 Development "-Project=$project/TribesRustClient.uproject" -NoHotReloadFromIDE -NoEngineChanges
```

With a shared UE 5.3.1 source build, `-Module=TribesRustClient` limits the build to the project module. That mode skips the final module registration step. After a successful module build, run the matching UnrealBuildTool with `-Mode=WriteMetadata -Version=2` and `-Input=` set to the build's project `Intermediate/Build/Win64/x64/TribesRustClientEditor/Development/TargetMetadata.dat`. This writes the project receipt and registers the module for that engine build.

## Join a test match

Set `$map` to the copied `crosswind-divide` directory. Set `$server` to the backend's `release/tribes-stage1.exe`. Run the following commands in separate shells.

```powershell
& $server host 127.0.0.1:36741 $map
```

```powershell
& "$engine/Engine/Binaries/Win64/UnrealEditor.exe" "$project/TribesRustClient.uproject" /Engine/Maps/Entry -game -windowed -ResX=1280 -ResY=720 "-T3RustMap=$map" -T3RustEndpoint=127.0.0.1:36741
```

Use **WASD** to move, **mouse** to look, **Left Shift** to ski, **Space** to jet, and **left mouse** to fire. Add `-T3RustTeam=red` to join Red. Omit `-T3RustMap` when joining a host using embedded Drift Yard.

The disc follows the reticle's pitch and yaw. Shooting at the ground near your feet trades health for lift. The client displays each impact at the position sent by the Rust host. `-T3RustDiscJumpReplay` runs and records a ground-impact replay against an open test host, then exits.

For a capture replay, launch the Unreal client with `-T3RustAutoplay -T3RustExitOnCapture` and run `& $server bot red 127.0.0.1:36741`. You can also pass `-T3RustScreenshot=<absolute-png-path>` to capture the result. The client's `T3_RUST_SCENE_READY` and `T3_RUST_CAPTURE` log lines report when it validates the map and receives a score event.

The local pilot and camera use Rust movement prediction. Jet energy responds locally, and a carried flag follows the pilot's predicted position after the host confirms possession. Match events, health and scoring come from the host. The automated capture replay logs `T3_RUST_PREDICTION` when it presents a local position ahead of the latest host snapshot.

## Open from the Clan Wars Starter

Start the backend’s `run_rust_lobby.py` with the Rust release executable, the map package folders and a TLS certificate for `localhost`. Run the Startup client from the frontend checkout with the same local port and the signing CA for that certificate. Use an isolated staging workspace for each launcher instance.

```powershell
python desktop_launcher.py --port 38443 --rust-editor $editor --rust-project $uproject --rust-maps $mapRoot --rust-ca $ca --rust-device 127.0.0.2 --workspace $workspace
```

Choose a different loopback device for the other lobby member. The Starter gives Unreal each player's roster ticket through its owned process environment. The map fingerprint must match before the local scene reports loaded. The host then runs one shared countdown for the roster.

When the Rust lobby serves an approved map package, the Starter downloads and validates it before launching Unreal. `--rust-maps` is optional and points to local authored packages. The immutable download cache lives inside the selected Starter workspace.

The lobby leader can restart a Rust match from the Restart menu, with options to reset or keep the score and clock. The Starter shows the restart notice during the countdown.

For a private Tailscale playtest, use the host's TLS certificate name, Tailscale IPv4 address and configured match port range. Use the exact same map package and a Rust SDK built from the matching backend revision.

```powershell
python desktop_launcher.py --hostname $lobbyName --server-address $tailnetAddress --port 38443 --rust-match-ports 38450 38459 --rust-editor $editor --rust-project $uproject --rust-maps $mapRoot --rust-ca $ca --workspace $workspace
```

This client uses prototype meshes. Remote play, production art and retail gameplay parity are future milestones.
