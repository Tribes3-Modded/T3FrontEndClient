"""Run the reviewed lobby UI in an already provisioned Unreal reconstruction."""

from argparse import ArgumentParser
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4


OVERLAY = Path(__file__).resolve().parent
CLIENT_REPO = OVERLAY.parents[1]
LOBBY = "/Game/Maps/Community/Rollercoaster/Arena_Rollercoaster_2026_P"
MODE = "/Script/TribesRecovered.RecoveredFrontEndGameMode"
SERVER = "gameserver01"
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


def test_starter(folder):
    """Resolve the installed test release and GameServer01 identity before launch."""
    from release_contract import read_release_file
    from server_group import PATH as SERVER_GROUP_PATH, load

    release = read_release_file((folder / "RELEASE.json").read_bytes())
    if release["channel"] != "test":
        raise ValueError("Use the Windows Dev Starter release for GameServer01.")
    servers = load((folder / SERVER_GROUP_PATH).read_bytes())["servers"]
    target = next((server for server in servers if server["id"] == SERVER and server["role"] == "test"), None)
    if target is None:
        raise ValueError("The Dev Starter release does not list GameServer01.")
    python = folder / "python/pythonw.exe"
    entry = folder / "clan_wars_windows.pyw"
    if not python.is_file() or not entry.is_file():
        raise ValueError("Use the complete extracted Dev Starter Client Files folder.")
    return [str(python), "-B", str(entry)], target["server_id"]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path, help="Isolated TribesRecovered.uproject.")
    parser.add_argument("--engine", type=Path, help="Local Unreal Engine 5.8 installation root.")
    parser.add_argument("--backend", type=Path, help="T3BackEndServer checkout for the shared resource gate.")
    parser.add_argument("--check", action="store_true", help="Verify local inputs without launching Unreal.")
    parser.add_argument("--gallery", action="store_true", help="Capture all submenus and close the preview.")
    parser.add_argument("--test-starter", type=Path, help="Extracted Windows Dev Starter Client Files folder.")
    args = parser.parse_args()
    if args.gallery and args.test_starter:
        parser.error("Run the gallery separately from the GameServer01 playtest.")
    starter_command = None
    if args.test_starter:
        sys.path.insert(0, str(CLIENT_REPO))
        args.test_starter = args.test_starter.resolve()
        try:
            starter_command, server_id = test_starter(args.test_starter)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))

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
    handoff = artifact / "starter-handoff.txt"
    if starter_command:
        command.append(f"-PhoenixStarterHandoff={handoff}")
    if args.gallery:
        command.append(f"-PhoenixSubmenuGallery={artifact}")
    environment = dict(os.environ)
    environment["UE-LocalDataCachePath"] = str(root / "DerivedDataCache")
    print(f"Preview evidence: {artifact}", flush=True)
    with native_resources(timeout_ms=20000):
        result = run_owned_job(command, root, environment, artifact, 180 if args.gallery else None)
    if starter_command and result["status"] == "terminal" and result["exit_code"] == 0 and handoff.is_file():
        from phoenix_unreal_start import handoff_page
        from release_installs import RECONNECT_SERVER_ENV, STARTER_PAGE_ENV

        try:
            with handoff.open("rb") as stream:
                page = handoff_page(stream.read(64))
        except (OSError, ValueError):
            parser.exit(2, "The preview sent an invalid GameServer01 handoff.\n")
        # Start after the Unreal Job closes and the native resource gate is released.
        env = {**os.environ, RECONNECT_SERVER_ENV: server_id, STARTER_PAGE_ENV: page}
        print(f"Opening Dev Starter for GameServer01 from {args.test_starter}.", flush=True)
        try:
            subprocess.Popen(starter_command, cwd=args.test_starter, env=env, close_fds=True)
        except OSError as exc:
            parser.exit(2, f"Could not open Dev Starter: {exc}\n")
    if args.gallery and result["exit_code"] == 0:
        missing = [name for name in SUBMENUS if not (artifact / f"{name}-menu.png").is_file()]
        if missing:
            parser.exit(2, "Missing gallery captures: " + ", ".join(missing) + "\n")
    return result["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
