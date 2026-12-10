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

Lua reads and clears `PendingRequest`. The buttons emit `REFRESH`, `JOIN|id`, `MODE|x`, or `QUIT`. Lua owns the viewport, cursor and input state. The Starter owns network requests, travel coordination and game exit. This project does not install a bridge or select a new default launcher.
