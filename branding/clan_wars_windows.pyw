import ctypes
import os
from pathlib import Path
import sys
import traceback

from starter_update import DIRECT_CHANNEL, run_startup


root = Path(__file__).resolve().parent
os.environ['TCL_LIBRARY'] = str(root/'python/tcl/tcl8.6')
os.environ['TK_LIBRARY'] = str(root/'python/tcl/tk8.6')
log = Path(os.environ.get('LOCALAPPDATA') or Path.home())/'Tribes3DirectStarter/launcher.log'
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('PhoenixRising.Starter')
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('a', encoding='utf-8', buffering=1) as stream:
        sys.stdout = sys.stderr = stream
        def end_starting():
            try:
                import starting_popup
                starting_popup.close()
            except Exception as exc:  # noqa: BLE001 - the window also closes by itself
                print('Starting window not told to close:', exc)

        try:  # "Starting Phoenix Rising", until the game or the Starter has a window (starting_popup.py)
            import starting_popup
            starting_popup.show(root)
        except Exception as exc:  # noqa: BLE001 - a start never fails because of this window
            print('Starting window skipped:', exc)
        try:
            from starter_shortcut import apply_install_folder_icon
            apply_install_folder_icon(root)
        except (ImportError, OSError) as exc:
            print('Install folder icon skipped:', exc)
        try:
            def shortcut_folder(root):
                """The Stable and Test shortcuts pass --channel stable|test, for this launch only
                (release_channel.shortcut_folder): the release folder to start, or None as usual."""
                try:
                    from release_channel import channel_argument, shortcut_folder
                    channel, _ = channel_argument(sys.argv[1:])
                    folder = None if channel is None else shortcut_folder(root, channel)
                    if channel is not None:
                        print(f'Shortcut channel {channel}: starting {folder or "the saved release"}')
                    return folder
                except Exception as exc:  # noqa: BLE001 - a bad argument never stops the Starter
                    print(f'Starting without the shortcut channel: {exc}')
                    return None

            # FIX(local-play-options) #1085: --local-play and its options reach the classic Starter for this launch.
            # Depends on: release_channel.local_play_argument; the bat passing its options on (%*).
            def local_play_request():
                """--local-play and its options (#1085): carried to the Starter for this launch and its restarts.
                A wrong value stops here, and the message box says what is wrong."""
                if not any(item.split('=')[0] in ('--local-play', '--map', '--mode', '--bots', '--score', '--start')
                           for item in sys.argv[1:]):
                    return
                try:
                    from release_channel import LOCAL_PLAY_ENV, local_play_argument
                except ImportError:
                    raise ValueError('This Starter has no Local Play start options.') from None
                request, _ = local_play_argument(sys.argv[1:])
                if request is not None:
                    import json
                    os.environ[LOCAL_PLAY_ENV] = json.dumps(request)
                    os.environ['PHOENIX_STARTER_CLASSIC'] = '1'  # Local Play runs in the classic Starter
                    print('Local Play start options:', os.environ[LOCAL_PLAY_ENV])

            local_play_request()

            def launch(on_ready):
                try:
                    if (root / 'player_key_backup.py').is_file():
                        from player_key_backup import before_login
                        from release_installs import starter_profile
                        if not before_login(starter_profile(), close_splash=end_starting):
                            return
                    if (root / 'phoenix_unreal_start.py').is_file():
                        from phoenix_unreal_start import close_starter_after_menu
                        try:
                            if close_starter_after_menu(root):
                                return
                        except Exception as exc:
                            # Only a menu that failed before the game began falls back to the classic launcher.
                            if type(exc).__name__ != 'MenuNotStarted':
                                raise
                            traceback.print_exc()
                            print(f'The in-game menu could not start, so the classic launcher opens: {exc}',
                                  flush=True)
                            # Say why in the window, as the Linux Starter does (#427): never a silent fallback.
                            os.environ['PHOENIX_STARTER_NOTICE'] = f'The in-game menu could not start: {exc}'[:300]
                    from clan_wars import launch as start
                    start(root, on_ready=on_ready)
                finally:
                    end_starting()
            try:  # T3BackEndServer#190: versioned releases side by side
                from release_installs import built_as_release, start_chosen
            except ImportError:  # a package from before versioned releases
                run_startup(root, launch, channel=DIRECT_CHANNEL)
            else:
                folder = shortcut_folder(root)
                if folder is not None and folder != root:
                    from release_installs import launch_install
                    launch_install(folder)
                elif folder is not None:
                    launch(None)  # this base install is that channel's newest release
                elif not start_chosen(root):
                    if built_as_release(root):
                        launch(None)
                    else:
                        run_startup(root, launch, channel=DIRECT_CHANNEL)
        except Exception:
            traceback.print_exc()
            end_starting()
            raise
except Exception as exc:
    ctypes.windll.user32.MessageBoxW(None, str(exc)+'\n\nLog: '+str(log),
                                   'Phoenix Rising', 0x10)
