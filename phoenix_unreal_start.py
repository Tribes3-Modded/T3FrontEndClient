"""Open the packaged in-game menu and host the live community controls."""
import os
from pathlib import Path
from uuid import uuid4

from native_resource_gate import NativeResourceBusy, native_resources
from phoenix_menu_panels import run_fullscreen_panels
from release_contract import read_release_file
from release_installs import RECONNECT_SERVER_ENV, STARTER_PAGE_ENV
from server_group import PATH as SERVER_GROUP_PATH, load


MENU_EXECUTABLE = 'Menu/TribesRecovered/Binaries/Win64/TribesRecovered.exe'
MENU_PAK = 'Menu/TribesRecovered/Content/Paks/TribesRecovered-Windows.pak'
LOBBY = '/Game/Maps/Community/Rollercoaster/Arena_Rollercoaster_2026_P'
MODE = '/Script/TribesRecovered.RecoveredFrontEndGameMode'
HANDOFF = b'gameserver01\n'
HANDOFF_PAGES = frozenset({
    'play', 'maps', 'about', 'public', 'ranked', 'stats', 'armor', 'weapons', 'settings',
})


def handoff_page(raw):
    if raw == HANDOFF:
        return 'play'
    if raw.startswith(HANDOFF) and raw.endswith(b'\n'):
        page = raw[len(HANDOFF):-1].decode('ascii')
        if page in HANDOFF_PAGES:
            return page
    raise ValueError('The Unreal menu sent an invalid handoff.')


# Shown when something else on this PC is running Unreal: a Map Tool map build, a test, or another game window.
BUSY_MESSAGE = ("Phoenix Rising can't start yet: something else on this PC is using Unreal, the engine the game "
                "runs on. Usually that's a Map Tool map build, or another Phoenix Rising or TRIBES 3 window. Close it "
                'or let it finish, then start Phoenix Rising again.')


def run_menu(command, cwd, environment, artifact):
    from owned_native_session import run_owned_job

    try:
        with native_resources(timeout_ms=15000):
            return run_owned_job(command, cwd, environment, artifact, None)
    except NativeResourceBusy as exc:
        raise NativeResourceBusy(BUSY_MESSAGE) from exc


class MenuNotStarted(Exception):
    """The in-game menu failed before the game began, so the classic launcher can open instead."""


def close_starter_after_menu(root, *, run=run_menu, host=run_fullscreen_panels, prelaunch_switch=None):
    """Return True after a packaged fullscreen session, or False for desktop-only builds.

    Stable and test releases behave the same: a release that carries the in-game menu (RetailMenu) starts
    in it, on its own channel's servers. A stable release without it keeps the classic launcher."""
    if (os.environ.get('PHOENIX_STARTER_CLASSIC') == '1'
            or os.environ.get(STARTER_PAGE_ENV) in HANDOFF_PAGES):
        return False
    release = read_release_file((root / 'RELEASE.json').read_bytes())
    retail = (root / 'RetailMenu/package.json').is_file()
    if release['channel'] != 'test' and not retail:
        return False
    group = load((root / SERVER_GROUP_PATH).read_bytes())
    previous = os.environ.get(RECONNECT_SERVER_ENV)
    if release['channel'] == 'test':
        target = next((server for server in group['servers']
                       if server['id'] == 'gameserver01' and server['role'] == 'test'), None)
        if target is None:
            raise ValueError('GameServer01 is missing from the packaged test server group.')
        target = next((server for server in group['servers']
                       if server['server_id'] == previous and server['role'] == 'test'), target)
    else:
        # Production: the sign-in tries this channel's servers in its own order (preferred_group_lobby), so
        # only a server the player was just on is named.
        target = next((server for server in group['servers']
                       if server['server_id'] == previous and server['role'] == 'production'), None)

    profile = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'Tribes3DirectStarter'
    runs = profile / 'unreal-menu-runs'
    runs.mkdir(parents=True, exist_ok=True)
    artifact = runs / uuid4().hex
    executable = root / MENU_EXECUTABLE
    command = [
        str(executable), f'{LOBBY}?game={MODE}', '-PhoenixFrontEnd', '-NoSplash', '-NoSound',
        '-fullscreen', '-dx11', '-NoVSync', '-ExecCmds=t.MaxFPS 30',
        f'-ABSLOG={artifact / "Unreal.log"}',
        f'-PhoenixStarterPanels={artifact / "panel-page.txt"}', '-stdout',
    ]
    if target is not None:
        os.environ[RECONNECT_SERVER_ENV] = target['server_id']
    try:
        if retail:
            from phoenix_retail_start import (ReleaseUpdateNeeded, SKIP_RELEASE_ENV, start,
                                              switch_before_game, update_notice)
            progress = {}
            try:
                try:
                    return start(root, host, progress)
                except ReleaseUpdateNeeded as update:
                    if progress.get('game_started'):
                        raise
                    print(f'Pre-launch release switch to {update.tag}', flush=True)
                    try:
                        if prelaunch_switch is None:
                            switch_before_game(root, update)
                        else:
                            prelaunch_switch(update)
                        return True
                    except Exception as error:
                        update_notice(error)
                    if update.server:
                        os.environ[RECONNECT_SERVER_ENV] = update.server
                    os.environ[SKIP_RELEASE_ENV] = '1'
                    try:
                        return start(root, host, progress)
                    finally:
                        os.environ.pop(SKIP_RELEASE_ENV, None)
            except NativeResourceBusy as exc:
                # FIX(retail-switch-after-cleanup) #1036: a busy session must not fall back to classic.
                # Depends on: the same bounded gate wait as the standalone menu.
                raise NativeResourceBusy(BUSY_MESSAGE) from exc
            except Exception as exc:
                if progress.get('game_started'):
                    raise
                # Nothing of the game ran, so the Starter can still open the classic launcher and say why.
                raise MenuNotStarted(' '.join(str(exc).split()) or type(exc).__name__) from exc
        if not executable.is_file() or not (root / MENU_PAK).is_file():
            raise OSError('The packaged Unreal menu is incomplete.')
        result = host(run, command, root, dict(os.environ), artifact)
    finally:
        if previous is None:
            os.environ.pop(RECONNECT_SERVER_ENV, None)
        else:
            os.environ[RECONNECT_SERVER_ENV] = previous
    if result['status'] != 'terminal' or result['exit_code'] != 0:
        raise OSError(f'The Unreal menu exited with code {result["exit_code"]}.')
    if not (artifact / 'panel-page.txt').is_file():
        raise OSError('The cooked Unreal menu does not support in-window community panels.')
    return True
