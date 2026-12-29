"""Check the Linux Starter feed before importing the native launcher."""
from contextlib import contextmanager, ExitStack
import fcntl
import json
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
UPDATE_STATE = '.linux-starter-update'


class StarterBusy(ValueError):
    pass


def private_area():
    data = Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    if not data.is_absolute():
        raise ValueError('XDG_DATA_HOME must be an absolute path.')
    directory = data/'ClanWarsUbuntuStarter'
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink() or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ValueError('Clan Wars Ubuntu Starter data must be private to your Linux user.')
    return directory


@contextmanager
def exclusive(path):
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, 'rb') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StarterBusy('Clan Wars already has this session open.') from exc
        yield


def launch_release(folder, args):
    from linux_release import ENTRY

    mode = '--ubuntu-dispatch' if args[:1] == ['--dispatch'] else '--ubuntu-native'
    arguments = args[1:] if mode == '--ubuntu-dispatch' else args
    os.execv('/bin/sh', ['/bin/sh', str(folder / ENTRY), mode, *arguments])


def shortcut_channel(args):
    """The Stable and Test menu entries start with ``--channel stable|test``, for this launch only.

    Returns (the other arguments, the release folder to start or None). Only a leading channel argument is
    read, and it never stops the Starter. A player's own launch also adds both menu entries once."""
    import linux_release
    rest, folder = args, None
    if args and (args[0] == '--channel' or args[0].startswith('--channel=')):
        from release_channel import channel_argument
        count = 2 if args[0] == '--channel' else 1
        rest = args[count:]
        try:
            channel, _ = channel_argument(args[:count])
            folder = linux_release.shortcut_folder(ROOT, channel)
            print(f'Shortcut channel {channel}: starting {folder or "the saved release"}', file=sys.stderr)
        except (OSError, ValueError, RuntimeError) as exc:
            print('Starting without the shortcut channel:', exc, file=sys.stderr)
    if not rest:
        try:
            linux_release.write_menu_entries(ROOT)
        except (OSError, ValueError, RuntimeError) as exc:
            print('Linux menu entries skipped:', exc, file=sys.stderr)
    return rest, folder


def main(args=None):
    os.umask(0o077)
    args = sys.argv[1:] if args is None else list(args)
    sys.path[:0] = [str(ROOT), str(ROOT/'lib')]
    versioned = (ROOT/'linux-support.json').is_file() and (ROOT/'linux_release.py').is_file()
    if versioned:
        from linux_release import active_folder, base_folder
        shortcut = None
        if ROOT == base_folder(ROOT):
            args, shortcut = shortcut_channel(args)
        saved = active_folder(ROOT)
        active = shortcut or saved
        if ROOT == base_folder(ROOT) and active != ROOT:
            launch_release(active, args)
    if args:
        from ubuntu_starter import main as launch_native
        return launch_native(args)

    from starter_update import LINUX_CHANNEL, inside, launch_updated

    state = private_area()
    if versioned:
        from ubuntu_starter import main as launch_native
        with exclusive(state/'starter.lock'):
            if (ROOT/'player_key_backup.py').is_file():
                import shutil
                from player_key_backup import before_login
                from ubuntu_starter import snap_state, steam_snap_common
                common = steam_snap_common(shutil.which('steam'), Path.home())
                if not before_login(state, shared=snap_state(common) if common else None):
                    return 0
            result = launch_native([], owned_state=state)
        selected = active_folder(ROOT)
        if result == 0 and selected != saved and selected != ROOT:  # switched in Settings
            launch_release(selected, [])
        return result

    with exclusive(state/'starter.lock'), ExitStack() as steam:
        updates = inside(ROOT, UPDATE_STATE)

        def launch(on_ready=None):
            if on_ready is None:
                steam.close()

            def ready():
                on_ready()
                steam.close()

            from ubuntu_starter import main as launch_native
            return launch_native([], owned_state=state, on_ready=ready if on_ready else None)

        with (ROOT/'package-manifest.json').open('rb') as manifest:
            inventory = json.load(manifest)
        if inventory.get('linux_starter_update_channel') != LINUX_CHANNEL:
            return launch()
        try:
            steam.enter_context(exclusive(state/'steam-session.lock'))
        except StarterBusy:
            if (updates/'pending').exists():
                raise StarterBusy('Close TRIBES 3 so Clan Wars can finish recovering its last update.')
            return launch()
        try:
            updates.mkdir(exist_ok=True)
        except OSError as exc:
            print('Linux Starter update skipped:', exc, file=sys.stderr)
            return launch()
        return launch_updated(ROOT, updates, launch, channel=LINUX_CHANNEL)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Clan Wars Ubuntu Starter: {exc}', file=sys.stderr)
        sys.exit(1)
