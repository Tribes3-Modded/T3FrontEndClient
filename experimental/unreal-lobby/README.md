# Phoenix Rising Unreal lobby

This experimental source overlay contains the in-engine Phoenix lobby UI, the native screenshot routes, and the authored Blender Play art. It preserves Starter's Play, Maps, About, Public CTF, Stats, Armor, and Settings layout. The live Rollercoaster backdrop, armor lineup, and weapon finishes come from the separately provisioned preview project.

The packaged Windows menu hosts the live Play, Maps, Public CTF, Ranked, Stats, Armor, Weapons, About, and Settings panels over the borderless fullscreen Unreal scene. Windows treats the panel surface as owned by the Unreal window, with a single launcher entry on the taskbar. The panels use the existing Starter connection, match, content and preference handling. The standalone Unreal preview supports local CTF and visualization.

## Run an existing preview locally

Use the isolated UE 5.8 Phoenix preview derived from PlayableFidelity-04. Keep a separate copy of the original research project. The preview copy must already have the licensed local game inputs, Rollercoaster level, armor and weapon showcase support, and Phoenix Unreal assets. The screenshots use the viewport at 1440 × 810. This repository carries PNG source art and C++ only. Keep recovered assets, map packages, generated armory references, cooked data, DLLs, player preferences, and native logs in your local workspace.

1. Apply the files under `Source/` to the same relative paths in your isolated preview copy and build the `TribesRecoveredEditor` Win64 Development target with your existing UE 5.8 toolchain.
2. If reimporting the theme, use the authored `PhoenixPlayPlate.png` and `PhoenixPlayIgnition.png` in `Content/Phoenix/Theme` and the existing preview's theme-authoring workflow. The ignition atlas contains 36 frames in four columns, each 480 × 144 pixels.
3. Run `python experimental/unreal-lobby/run_preview.py --project <path-to-TribesRecovered.uproject> --check` to confirm the source and local inputs before playtesting.
4. Drop `--check` and pass `--engine <UE-5.8-root> --backend <T3BackEndServer-checkout>` to open the preview under the shared native resource gate. Add `--gallery` to capture all six submenus and both Armor tabs without starting a match.

The runner prints the saved evidence path under the isolated project's `Saved/PhoenixRuns`. Open Play in the lobby to review the server toolbar, live-match table, roster, and lobby forms in their Starter positions. The Unreal view displays the offline state for those community controls.

## Test the packaged menu with GameServer01

Download and verify a Windows Dev Starter ZIP that includes the cooked Unreal menu from this revision. Extract it to a separate folder and run **Start Phoenix Rising.bat**. **Play** opens the full live Play workspace in the same window, with server selection, live matches, the roster, lobby creation, join by code, and access to Ranked PUG 7v7. Click the active navigation button again to return to the lineup. **Exit** closes the launcher.

Check that Play keeps its dimensions when switching views and that each navigation button displays the same gold sweep. The Armor tab previews the current choice in the matching class position in the scene. Saving uses the existing community armor settings, which also restore the lineup on launch. The Weapons tab previews a rotating in-world weapon. Known stock assets use the cooked meshes and streaming mips. Variant previews use their signed or locally imported mesh and texture data at its supplied resolution. Match entry launches the retail game through the existing owned gameplay path.

Check the panel layout on compact, standard, ultrawide, and high-DPI viewports. Live matches, the roster, and both lobby forms share the Play workspace when there is room and stack with scrolling on compact screens. Armor and Weapons dock below the previews and expand upward when the controls need more room. Maps, Public CTF, Ranked, and Stats use the workspace beside the Unreal navigation. Verify that connection, map sync, client preparation, and update messages remain visible when switching from Home to the panels.

## Package as the Windows Dev Starter opening screen

Build the versioned Windows test release with a verified portable playtest ZIP and its SHA-256. Pass `--unreal-menu-archive <zip> --unreal-menu-sha256 <sha256>` to `tools/build_client_release.py`. For the paired release orchestrator, set `PHOENIX_STARTER_UNREAL_ARCHIVE` and `PHOENIX_STARTER_UNREAL_SHA256` in the test build environment. The Windows Dev build requires both inputs and checks the archive against the reviewed DEV_UNREAL_MENU_SHA256 value in tools/build_client_release.py. When the native menu is intentionally updated, verify the staged Windows menu and update that pin in the same PR. When the menu has not changed, a test release can instead reuse it from an earlier test release with `--unreal-menu-from-release <tag>` (or `PHOENIX_STARTER_UNREAL_FROM_RELEASE`). The builder checks that release like a player's install: its GitHub `starter-install.json` pins the client manifest, the manifest pins every file, and its `SOURCE-INFO.json` must record the same pinned menu archive. It then takes only the `Menu/` files from the content store, about 1.1 GB for the current menu. The new release records the source tag and that manifest's SHA-256 under `unreal_menu_from_release`. The builder copies the cooked `Menu/` tree, records its archive hash in release provenance, and supplies the current Dev Starter files and server list.

The archive must include a menu that supports the in-window panels. The launcher reports a startup error if the cooked menu and Starter disagree. Use `Start Phoenix Rising.bat --classic` when you explicitly need the standalone desktop window.

Run `author_scene_materials.py` through the Unreal Python commandlet in the isolated UE 5.8 project to author the two materials under `/Game/Phoenix/Scene`. Cook that directory for Windows SM5. The menu swaps the Rollercoaster dune and oasis meshes to these materials when it opens. The game map assets keep their original materials.

## Cook the armor catalog

Use the current community armor catalog for the class and suit keys. Run `prepare_shared_armor_catalog.py --help` for the inputs and run the script with the retained retail suit recipes, part bindings, and texture sources. It stages one copy of each shared mesh and texture. Run `author_shared_armor.py` through the Unreal Python commandlet in the isolated project with the generated authoring plan. Cook the authored dyes, staged parts, and staged textures for Windows. The recipe references the normal and curvature maps at runtime, so include those packages explicitly in the cook. Each menu PAK must fit the Starter release limit of 512 MiB.

Place `Phoenix-Cooked-Armor.json` beside the menu PAKs under `Menu/TribesRecovered/Content/Paks`. Version 2 defines shared `parts` (mesh, normal, and curvature object paths), shared `dyes` (material instance paths), and `suits` grouped by class and community suit key. Each fixed named suit references its body parts, jetpack, and dye. Game default entries reference the existing stock mesh and material. The menu assembles the body, binds each part's surface textures and the selected dye, and attaches the jetpack to the backpack bone. Custom choices use the player's own combination.

Run `check_cooked_armor.py` with `--catalog`, `--index`, `--unrealpak`, and one `--pak` per menu PAK. Use `--report` to save the results outside Git. The check exits with an error if a fixed entry or an indexed package is missing. Use a native Home preview to verify the three displayed suits, idle animation, and material assignments.
