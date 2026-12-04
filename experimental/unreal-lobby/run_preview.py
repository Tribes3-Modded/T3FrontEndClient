"""Run the reviewed lobby UI in an already provisioned Unreal reconstruction."""

from argparse import ArgumentParser
import os
from pathlib import Path
import sys
from uuid import uuid4


OVERLAY = Path(__file__).resolve().parent
CLIENT_REPO = OVERLAY.parents[1]
LOBBY = "/Game/Maps/Community/Rollercoaster/Arena_Rollercoaster_2026_P"
MODE = "/Script/TribesRecovered.RecoveredFrontEndGameMode"
SUBMENUS = ("maps", "about", "public", "stats", "armor", "weapons", "settings")
REQUIRED_CONTENT = (
    "Content/Maps/Community/Rollercoaster/Arena_Rollercoaster_2026_P.umap",
    "Content/Phoenix/PhoenixRising.uasset",
    "Content/Phoenix/Theme/PhoenixPlayPlate.uasset",
    "Content/Phoenix/Theme/PhoenixPlayIgnition.uasset",
    "Content/Phoenix/Theme/MM_PhoenixSceneHaze.uasset",
    "Binaries/Win64/UnrealEditor-TribesRecovered.dll",
)


def check_project(project):
    problems = []
    if not project.is_file() or project.name != "TribesRecovered.uproject":
        return ["Pass the TribesRecovered.uproject from the isolated lobby preview."]
    root = project.parent
    for relative in REQUIRED_CONTENT:
        if not (root / relative).is_file():
            problems.append(f"Missing {relative}")
    for source in sorted((OVERLAY / "Source").rglob("*")):
        if not source.is_file():
            continue
        relative = source.relative_to(OVERLAY)
        target = root / relative
        if (not target.is_file()
                or target.read_bytes().replace(b"\r\n", b"\n") != source.read_bytes().replace(b"\r\n", b"\n")):
            problems.append(f"Preview source differs: {relative}")
    for source in sorted((OVERLAY / "Content/Phoenix/Theme").glob("*.png")):
        relative = source.relative_to(OVERLAY)
        target = root / relative
        if not target.is_file() or target.read_bytes() != source.read_bytes():
            problems.append(f"Preview art input differs: {relative}")
    return problems


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path, help="Isolated TribesRecovered.uproject.")
    parser.add_argument("--engine", type=Path, help="Local Unreal Engine 5.8 installation root.")
    parser.add_argument("--backend", type=Path, help="T3BackEndServer checkout for the shared resource gate.")
    parser.add_argument("--check", action="store_true", help="Verify local inputs without launching Unreal.")
    parser.add_argument("--gallery", action="store_true", help="Capture all submenus and close the preview.")
    args = parser.parse_args()
    project = args.project.resolve()
    problems = check_project(project)
    if problems:
        parser.exit(2, "\n".join(problems) + "\n")
    if args.check:
        print("The local project has the reviewed overlay and required inputs.")
        return 0
    if os.name != "nt":
        parser.error("This preview runner requires Windows.")
    if not args.engine or not args.backend:
        parser.error("--engine and --backend are required to run the preview.")
    engine = args.engine.resolve() / "Engine/Binaries/Win64/UnrealEditor.exe"
    backend = args.backend.resolve()
    if not engine.is_file() or not (backend / "native_resource_gate.py").is_file():
        parser.error("Could not find the Unreal editor or the backend's native resource gate.")

    sys.path[:0] = [str(CLIENT_REPO), str(backend)]
    from native_resource_gate import native_resources
    from owned_native_session import run_owned_job

    root = project.parent
    runs = root / "Saved/PhoenixRuns"
    runs.mkdir(parents=True, exist_ok=True)
    artifact = runs / f"frontend-review-{uuid4().hex[:12]}"
    command = [
        str(engine), str(project), f"{LOBBY}?game={MODE}", "-game", "-PhoenixFrontEnd",
        "-NoSplash", "-NoP4", "-AssetGatherAll=false", "-NoSound", "-NoZenAutoLaunch",
        "-ddc=InstalledNoZenLocalFallback", "-windowed", "-ResX=1440", "-ResY=810",
        "-dx11", "-NoVSync", f"-ABSLOG={artifact / 'Unreal.log'}", "-stdout", "-FullStdOutLogOutput",
    ]
    if args.gallery:
        command.append(f"-PhoenixSubmenuGallery={artifact}")
    environment = dict(os.environ)
    environment["UE-LocalDataCachePath"] = str(root / "DerivedDataCache")
    print(f"Preview evidence: {artifact}", flush=True)
    with native_resources(timeout_ms=20000):
        result = run_owned_job(command, root, environment, artifact, 180 if args.gallery else None)
    if args.gallery and result["exit_code"] == 0:
        missing = [name for name in SUBMENUS if not (artifact / f"{name}-menu.png").is_file()]
        if missing:
            parser.exit(2, "Missing gallery captures: " + ", ".join(missing) + "\n")
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
