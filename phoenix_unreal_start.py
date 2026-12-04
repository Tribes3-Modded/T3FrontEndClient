"""Open the packaged Windows test menu and continue into the same Starter release."""
import os
from pathlib import Path
from uuid import uuid4

from native_resource_gate import NativeResourceBusy, native_resources
from release_contract import read_release_file
from release_installs import RECONNECT_SERVER_ENV
from server_group import PATH as SERVER_GROUP_PATH, load


MENU_EXECUTABLE = 'Menu/TribesRecovered/Binaries/Win64/TribesRecovered.exe'
MENU_PAK = 'Menu/TribesRecovered/Content/Paks/TribesRecovered-Windows.pak'
LOBBY = '/Game/Maps/Community/Rollercoaster/Arena_Rollercoaster_2026_P'
MODE = '/Script/TribesRecovered.RecoveredFrontEndGameMode'
HANDOFF = b'gameserver01\n'


def run_menu(command, cwd, environment, artifact):
    from owned_native_session import run_owned_job

    with native_resources(timeout_ms=15000):
        return run_owned_job(command, cwd, environment, artifact, None)


def close_starter_after_menu(root, *, run=run_menu):
    """Return True if the Unreal menu handled launch without a desktop handoff."""
    if os.environ.get('PHOENIX_STARTER_CLASSIC') == '1' or os.environ.get(RECONNECT_SERVER_ENV):
        return False
    try:
        release = read_release_file((root / 'RELEASE.json').read_bytes())
        if release['channel'] != 'test':
            return False
        executable = root / MENU_EXECUTABLE
        if not executable.is_file() or not (root / MENU_PAK).is_file():
            raise OSError('The packaged Unreal menu is incomplete.')
        group = load((root / SERVER_GROUP_PATH).read_bytes())
        target = next((server for server in group['servers']
                       if server['id'] == 'gameserver01' and server['role'] == 'test'), None)
        if target is None:
            raise ValueError('GameServer01 is missing from the packaged test server group.')

        profile = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'Tribes3DirectStarter'
        runs = profile / 'unreal-menu-runs'
        runs.mkdir(parents=True, exist_ok=True)
        artifact = runs / uuid4().hex
        handoff = artifact / 'starter-handoff.txt'
        command = [
            str(executable), f'{LOBBY}?game={MODE}', '-PhoenixFrontEnd', '-NoSplash', '-NoSound',
            '-windowed', '-ResX=1440', '-ResY=810', '-dx11', '-NoVSync',
            f'-ABSLOG={artifact / "Unreal.log"}', f'-PhoenixStarterHandoff={handoff}', '-stdout',
        ]
        result = run(command, root / 'Menu', dict(os.environ), artifact)
        if result['status'] != 'terminal' or result['exit_code'] != 0:
            raise OSError(f'The Unreal menu exited with code {result["exit_code"]}.')
        if handoff.is_file():
            if handoff.read_bytes() != HANDOFF:
                raise ValueError('The Unreal menu sent an invalid handoff.')
            os.environ[RECONNECT_SERVER_ENV] = target['server_id']
            return False
        with (artifact / 'stdout.log').open('rb') as stream:
            if not any(b'PHOENIX_NATIVE_MENU_READY' in line for line in stream):
                raise OSError('The Unreal menu closed before it was ready.')
        return True
    except (NativeResourceBusy, OSError, ValueError) as error:
        print(f'Opening the desktop Starter after an Unreal menu startup issue: {error}', flush=True)
        return False
