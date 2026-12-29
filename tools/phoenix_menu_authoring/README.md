# Phoenix menu widget

Generate the Phoenix Rising menu with Unreal Engine 5.3.2 on Windows. The commandlet is editor-only. The installed game receives the cooked widget and uses its own UMG classes.

## Build and check

1. Copy this directory into a new scratch directory on a drive with room for Unreal's intermediate files. Set `UE53` to your UE 5.3.2 installation and `TEMP` and `TMP` to the scratch drive. UnrealBuildTool requires the Windows C++ toolchain and a .NET Framework SDK.
2. Build the editor module and save the source widget from the scratch project. Run these commands from the project directory in PowerShell.

```powershell
$project = (Resolve-Path -LiteralPath './PhoenixMenuAuthoring.uproject').Path
$editor = Join-Path $env:UE53 'Engine/Binaries/Win64/UnrealEditor-Cmd.exe'
& (Join-Path $env:UE53 'Engine/Build/BatchFiles/Build.bat') PhoenixMenuAuthoringEditor Win64 Development "-Project=$project" -MaxParallelActions=1
& $editor $project -run=PhoenixMenuBuild -unattended -nop4 -nullrhi -stdout -FullStdOutLogOutput
& $editor $project -run=PhoenixMenuBuild -VerifyOnly -unattended -nop4 -nullrhi -stdout -FullStdOutLogOutput
```

3. Cook the widget for Windows in a fresh Blueprint-only project.

```powershell
$cookRoot = Join-Path (Split-Path -Parent $project) 'CookProject'
$assetDir = Join-Path $cookRoot 'Content/Community/PhoenixMenu'
New-Item -ItemType Directory -Path $assetDir | Out-Null
$cookProject = Join-Path $cookRoot 'PhoenixMenuCook.uproject'
'{"FileVersion":3,"EngineAssociation":"5.3","DisableEnginePluginsByDefault":true}' | Set-Content -LiteralPath $cookProject -Encoding ascii
Copy-Item -LiteralPath './Content/Community/PhoenixMenu/WBP_PhoenixMenu.uasset' -Destination $assetDir
& $editor $cookProject -run=Cook -TargetPlatform=Windows -Package=/Game/Community/PhoenixMenu/WBP_PhoenixMenu -CookSinglePackageNoRefs -NoShaderCompile -unattended -nop4 -nullrhi -stdout -FullStdOutLogOutput
```

4. From `Saved/Cooked/Windows/PhoenixMenuCook/Content/Community/PhoenixMenu` in the cook project, archive the asset and export files together under `PhoenixMenu/`. In the game's local test install the folder belongs under `Topaz/Content/Community/`. Keep the authoring project, source widget and editor binaries out of the deliverable. The game must already have its engine assets.

## Runtime contract

The generated class is `/Game/Community/PhoenixMenu/WBP_PhoenixMenu.WBP_PhoenixMenu_C`. `SetStatus(String)` updates connection text. `SetLobbies(String)` accepts one `id|name|map|players` row per line. `SetProgress(Float, String)` accepts a fraction from zero to one and a status string.

Lua reads and clears `PendingRequest`. The buttons emit `REFRESH`, `JOIN|id`, `MODE|x`, `PAGE|name`, or `QUIT`. Lua owns the viewport, cursor and input state. The Starter owns network requests, travel coordination and game exit.

## Windows test release

The normal Windows test release build downloads the reviewed Air Arena menu
from the release's HTTPS content store at `files/<sha256>`. The builder pins
the size and SHA-256, verifies the widget and lineup inside the ZIP, and
records the archive SHA-256 in `SOURCE-INFO.json`. A missing or mismatched
archive stops the build.

To review a different cook locally, build the UE 5.3.2 widget ZIP as above,
supply the matching generated `local-armor-lineup.lua`, and override the
default with the resulting archive and its SHA-256:

```powershell
python tools/phoenix_menu_authoring/package_retail_menu.py --widget <widget.zip> --lineup <local-armor-lineup.lua> --map DMW_Airarena_TA --output <retail-menu.zip>
$env:PHOENIX_STARTER_RETAIL_ARCHIVE = (Resolve-Path -LiteralPath '<retail-menu.zip>').Path
$env:PHOENIX_STARTER_RETAIL_SHA256 = (Get-FileHash -LiteralPath $env:PHOENIX_STARTER_RETAIL_ARCHIVE -Algorithm SHA256).Hash
```

The Windows test Starter with the retail menu starts an owned
`TribesRivals.exe` process. The Starter downloads the exact menu-map revision
advertised by GameServer01 through the existing content-store cache. The build
bundles the cooked widget, armor lineup and Lua together. Keep cooked assets
outside Git. `PHOENIX_STARTER_CLASSIC=1` opens the Windows desktop fallback.

The retail bridge in [lua/phoenix_retail_menu.lua](../../lua/phoenix_retail_menu.lua)
instantiates the cooked widget in the retail viewport. The Starter panel host handles Play, Maps,
About, Public CTF, Stats, Armor, Weapons, Settings, and the related network calls.
The bridge writes the selected page to the same panel file used by the existing
fullscreen client. Selecting an already open page returns to the home scene.

The [scene definitions](../../lua/phoenix_retail_scenes.lua) supply the camera
and armor positions for the menu map selected by the launcher. Render `SCENES`
in the retail bridge template with the path to that module and `MAP` with the
selected cooked level package. The [showcase module](../../lua/phoenix_retail_showcase.lua)
uses installed armor assets and faces the suits toward the camera. On Home or
Armor, drag a suit left or right to rotate it independently.

- **Air Arena** looks along the Team A platform. Download
  `DMW_Airarena_TA` through the test Starter. In the isolated preview staging
  driver, use `stage_map_scene.cached_scene(workspace, "DMW_Airarena_TA")` to
  verify the cached manifest and retrieve the level package and cooked files.
  Exclude their target folders from the private game's base staging and pass
  the assets to `stage_map_scene.mount_scene(content, assets)` on the same
  NTFS volume. The map's gameplay scripts are outside the menu staging scope.
- **Rollercoaster Bridge** uses the deck height from the converted map and
  faces the dunes. Set `PHOENIX_MENU_SCENE=PhoenixBridge` when running
  `create_oasis.py` to prepare its menu-only world.

The local armor catalog provides the body, four armor segments, jetpack, dye,
and texture references for each suit. Keep the catalog, map, cooked output,
per-install paths, and player state outside Git.

## Optional on-foot roll prototype (#45)

Run the step 2 commandlet twice in a disposable authoring copy with an extra -PlayerRoll argument, once to create the material and once with -VerifyOnly to check the saved graph. The normal widget cook skips shaders. For this experiment cook /Game/Community/PhoenixMenu/M_PhoenixRoll with shaders enabled, shader sharing off and the target D3D11 format. Include both cooked files in the verified menu inventory only for qualification.

The image starts level. Left Ctrl + left Shift with Left or Right rolls the scene at 90 degrees per second. Down with both modifiers restores level. The HUD stays level. Check both camera modes, center aim, weapon appearance, off-axis markers, death, respawn and return to the menu. Rotation exposes black corners. Hold distribution pending checks for projected markers and the native lens blend list.
