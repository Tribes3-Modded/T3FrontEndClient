# Phoenix Rising Unreal lobby preview

This experimental source overlay contains the in-engine Phoenix lobby UI, the native screenshot routes, and the authored Blender Play art. It preserves Starter's Play, Maps, About, Public CTF, Stats, Armor, and Settings layout. The live Rollercoaster backdrop, armor lineup, and weapon finishes come from the separately provisioned preview project.

Starter handles community server selection, matchmaking, lobby codes, ranked data, map downloads, and account settings. This preview supports local CTF and visualization. The Windows test release can include the separately cooked menu using the packaging flow below.

## Run an existing preview locally

Use the isolated UE 5.8 Phoenix preview derived from PlayableFidelity-04. Keep a separate copy of the original research project. The preview copy must already have the licensed local game inputs, Rollercoaster level, armor and weapon showcase support, and Phoenix Unreal assets. The screenshots use the viewport at 1440 × 810. This repository carries PNG source art and C++ only. Keep recovered assets, map packages, generated armory references, cooked data, DLLs, player preferences, and native logs in your local workspace.

1. Apply the files under `Source/` to the same relative paths in your isolated preview copy and build the `TribesRecoveredEditor` Win64 Development target with your existing UE 5.8 toolchain.
2. If reimporting the theme, use the authored `PhoenixPlayPlate.png` and `PhoenixPlayIgnition.png` in `Content/Phoenix/Theme` and the existing preview's theme-authoring workflow. The ignition atlas contains 36 frames in four columns, each 480 × 144 pixels.
3. Run `python experimental/unreal-lobby/run_preview.py --project <path-to-TribesRecovered.uproject> --check` to confirm the source and local inputs before playtesting.
4. Drop `--check` and pass `--engine <UE-5.8-root> --backend <T3BackEndServer-checkout>` to open the preview under the shared native resource gate. Add `--gallery` to capture all six submenus and both Armor tabs without starting a match.

The runner prints the saved evidence path under the isolated project's `Saved/PhoenixRuns`. Open Play in the lobby to review the server toolbar, live-match table, roster, and lobby forms in their Starter positions. The Unreal view displays the offline state for those community controls.

## Test with GameServer01

Download and verify the Windows Dev Starter ZIP for the test release. Extract it to a separate folder. Run the preview with `--test-starter <path-to-extracted-Client-Files>` alongside `--project`, `--engine`, and `--backend`. The runner checks the test channel, the packaged GameServer01 entry, and the local Starter runtime before opening the preview.

Open **Play** and choose **Connect in Dev Starter**. The Unreal preview closes before the extracted Starter opens and uses its normal test-channel login with GameServer01 preferred. Create or join your match in Starter. It handles device sign-in, the host's release check, map preparation and retail gameplay. Relaunch the preview to return to the Unreal menu.

## Package as the Windows Dev Starter opening screen

Build the versioned Windows test release with a verified portable playtest ZIP and its SHA-256. Pass `--unreal-menu-archive <zip> --unreal-menu-sha256 <sha256>` to `tools/build_client_release.py`. For the paired release orchestrator, set `PHOENIX_STARTER_UNREAL_ARCHIVE` and `PHOENIX_STARTER_UNREAL_SHA256` in the test build environment. The builder copies the cooked `Menu/` tree and records its archive hash in release provenance. The versioned release supplies its own Dev Starter files and server list.

In that release, **Start Phoenix Rising.bat** and the usual Starter shortcut open Unreal in fullscreen. **Play → Connect in Dev Starter** opens the desktop lobby for GameServer01 once the Unreal process exits. Closing Unreal closes the launcher. Use `Start Phoenix Rising.bat --classic` for direct desktop access. A failed Unreal start also opens the desktop lobby. Versioned reconnects go straight to the desktop lobby.
