# Clan Wars Rust client for Unreal 5.3

This Windows x64 test client joins the Clan Wars Rust host over loopback. Unreal draws the terrain, solid geometry, pilots, discs, flags, and HUD from the server's map and match state. The Rust library checks the map fingerprint and provides the terrain grid and box geometry. The host owns movement, collision, damage, and scoring.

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

For a capture replay, launch the Unreal client with `-T3RustAutoplay -T3RustExitOnCapture` and run `& $server bot red 127.0.0.1:36741`. You can also pass `-T3RustScreenshot=<absolute-png-path>` to capture the result. The client's `T3_RUST_SCENE_READY` and `T3_RUST_CAPTURE` log lines report when it validates the map and receives a score event.

The local pilot and camera use Rust movement prediction. Jet energy responds locally, and a carried flag follows the pilot's predicted position after the host confirms possession. Match events, health and scoring come from the host. The automated capture replay logs `T3_RUST_PREDICTION` when it presents a local position ahead of the latest host snapshot.

This client uses prototype meshes. Production art, the Starter and lobby integration, and remote play are future milestones.
