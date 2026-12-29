# Phoenix Rising Unreal lobby

This experimental source overlay contains the in-engine Phoenix lobby UI, the native screenshot routes, and the authored Blender Play art. It preserves Starter's Play, Maps, About, Public CTF, Stats, Armor, and Settings layout. The live Rollercoaster backdrop, armor lineup, and weapon finishes come from the separately provisioned preview project.

The packaged Windows menu hosts the live Play, Maps, Public CTF, Ranked, Stats, Armor, Weapons, About, and Settings panels over the borderless fullscreen Unreal scene. Windows treats the panel surface as owned by the Unreal window, with a single launcher entry on the taskbar. The panels use the existing Starter connection, match, content and preference handling. The standalone Unreal preview supports local CTF and visualization.

## Set up a local authoring workspace

Use Unreal Engine 5.8 on Windows with its C++ toolchain, your own TRIBES 3:
Rivals install, the local `TribesRecovered` source scaffold, and an uncooked
UE 5.8 Content export for the lobby. The scaffold supplies the base module,
targets, plugins, configuration, and generated armory grip references. The
uncooked export supplies the Rollercoaster level, scene, and retail-derived
armor and weapon inputs. The game installation provides the retail source
when preparing these inputs. The authoring export must contain editable
Unreal packages. The scaffold and the full input-export recipes remain local.
A clean release build fetches the cooked menu directly.

Run the setup from a current client checkout:

```powershell
py -3 experimental/unreal-lobby/setup_preview.py --retail <TRIBES3-install> --seed <scaffold> --content <uncooked-Content> --output <new-preview>
```

The script creates a new Unreal project from those local inputs and applies
the Git overlay. Keep the scaffold, recovered assets, cooked data, and
machine-specific settings outside Git.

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

The Windows Dev builder downloads the ZIP selected by `DEV_UNREAL_MENU_TAG`
and `DEV_UNREAL_MENU_ASSET` in `tools/build_client_release.py`. It checks
`DEV_UNREAL_MENU_SHA256` before opening the archive. The paired release tool
can build Dev with no local menu ZIP or menu environment variables. The
release records the archive hash, source tag, and asset filename.

Local qualification can still use `--unreal-menu-archive <zip>` with
`--unreal-menu-sha256 <sha256>`. The ZIP must match the reviewed pin. The
`--unreal-menu-from-release <tag>` option can reuse the verified Menu files
from a previous Dev installer whose provenance records the same pin.

### Cook and publish a menu update

1. Provision the preview, author the scene and armor assets as described
   below, and reimport the Git theme PNGs if they changed. Use a verified
   source scaffold with PAK output enabled and IoStore disabled.
2. Cook the default Rollercoaster level in Windows Development. The helper
   takes the shared native resource gate and saves the cook output and logs
   outside Git.

   ```powershell
   py -3 experimental/unreal-lobby/cook_menu.py cook --engine <UE-5.8> --project <preview>/TribesRecovered.uproject --output <new-cook>
   ```

3. Use the staged Windows folder printed by the cook command.
   Use the same cooked shared armor packages and catalog you verified below.
   Repeat `--extra-pak` for each extra scene or armor shard that the main
   staged PAK does not carry. Each shipped file must be at most 512 MiB.

   ```powershell
   py -3 experimental/unreal-lobby/cook_menu.py package --stage <cook>/Windows --output <new-menu.zip> --armor-catalog <Phoenix-Cooked-Armor.json> --extra-pak <armor-shard.pak>
   Get-FileHash -Algorithm SHA256 -LiteralPath <new-menu.zip>
   ```

4. Test the packaged menu in a disposable Dev Starter install, including
   Home, the Armor and Weapons previews, Play handoff, and Exit. Use a unique
   asset filename on an existing Dev prerelease. Keep the previous archive
   available for builds that still pin it.

   ```powershell
   gh release upload <test-prerelease-tag> <new-menu.zip> --repo Tribes3-Modded/T3FrontEndClient
   ```

5. In the same menu-change PR, update `DEV_UNREAL_MENU_TAG`,
   `DEV_UNREAL_MENU_ASSET`, and `DEV_UNREAL_MENU_SHA256` with the published
   asset. Build a new Windows Dev package with no local menu override and
   verify that its `SOURCE-INFO.json` identifies the new asset and hash.

The archive must include a menu that supports the in-window panels. The launcher reports a startup error if the cooked menu and Starter disagree. Use `Start Phoenix Rising.bat --classic` when you explicitly need the standalone desktop window.

Run `author_scene_materials.py` through the Unreal Python commandlet in the isolated UE 5.8 project. Cook all three materials under `/Game/Phoenix/Scene` for Windows SM5. The lobby applies animated water to the oasis and layers translucent blowing sand over the dune surface.

## Cook the armor catalog

Use the current community armor catalog for the class and suit keys. Run `prepare_shared_armor_catalog.py --help` for the inputs and run the script with the retained retail suit recipes, part bindings, and texture sources. It stages one copy of each shared mesh and texture. Run `author_shared_armor.py` through the Unreal Python commandlet in the isolated project with the generated authoring plan. Cook the authored dyes, staged parts, and staged textures for Windows. The recipe references the normal and curvature maps at runtime, so include those packages explicitly in the cook. Each menu PAK must fit the Starter release limit of 512 MiB.

Place `Phoenix-Cooked-Armor.json` beside the menu PAKs under `Menu/TribesRecovered/Content/Paks`. Version 2 defines shared `parts` (mesh, normal, and curvature object paths), shared `dyes` (material instance paths), and `suits` grouped by class and community suit key. Each fixed named suit references its body parts, jetpack, and dye. Game default entries reference the existing stock mesh and material. The menu assembles the body, binds each part's surface textures and the selected dye, and attaches the jetpack to the backpack bone. Custom choices use the player's own combination.

Run `check_cooked_armor.py` with `--catalog`, `--index`, `--unrealpak`, and one `--pak` per menu PAK. Use `--report` to save the results outside Git. The check exits with an error if a fixed entry or an indexed package is missing. Use a native Home preview to verify the three displayed suits, idle animation, and material assignments.

### A second read-only lobby view (#351)

For a simultaneous UE 5.8 preview, pass `-PhoenixLobbyView="<private retail panel directory>"`
using the folder containing the running Starter`s panel-page.txt. Only lobby-view-v1.txt
is needed. Never point two controllers at the same page request. Both views show
the room phase and player count. A stale caption disappears after seven seconds.
The interactive desktop panels remain separate. Capturing the entire join, match
and return with a single OBS game source still needs an end-to-end check.
