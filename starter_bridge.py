"""Move an old Direct Starter (from before versioned releases) to the newest stable release (#179).

Old Starters update only from the signed feed of the server in their invitation, which may replace a fixed
list of files and add none. ``tools/build_starter_update.py --bridge`` appends this module to the published
``direct_client.py`` of that feed, with ``release_contract.py`` and ``release_installs.py`` embedded, and
wraps ``main``. Every other file of the old Starter stays byte-identical.

On start the old Starter then:
  1. hands over to the release it already moved to, if there is one;
  2. otherwise installs the newest stable release beside its own files (record from the GitHub release, files
     from the content store, every file checked by hash, files already on disk reused) and starts it;
  3. if anything fails, opens as it always did and offers the download page.

It must run inside the r106 package as it is: Python 3.13, tkinter and ``starter_update.GitHubRedirect``.
It uses nothing else from newer Starters, and it never raises into the old Starter.
"""
import importlib.util
import os
import sys
import threading
import traceback
import types
from pathlib import Path

EMBEDDED_ORDER = ('release_contract', 'starter_tls', 'release_installs')  # Load release_installs dependencies first.
DOWNLOAD_PAGE = 'https://github.com/Tribes3-Modded/T3FrontEndClient/releases/latest'
TITLE = 'Phoenix Rising'
WORKING = 'Phoenix Rising has a new Starter. Updating now…'
FAILED = ('Phoenix Rising has a new Starter, and this one could not update itself:\n\n{reason}\n\n'
          'Open the download page now? This Starter opens either way.')


def load_embedded(sources, *, modules=None, find=importlib.util.find_spec):
    """Make the embedded modules importable where the package does not have them as files."""
    modules = sys.modules if modules is None else modules
    for name in EMBEDDED_ORDER:
        if name not in sources or name in modules or find(name) is not None:
            continue
        module = types.ModuleType(name)
        module.__file__ = f'<starter bridge: {name}.py>'
        modules[name] = module
        try:
            exec(compile(sources[name], module.__file__, 'exec'), module.__dict__)  # noqa: S102 - signed source
        except BaseException:
            del modules[name]
            raise


def active(root):
    """True for an old base Starter on Windows: not a versioned release, and not a copy inside releases/."""
    from release_installs import built_as_release
    return os.name == 'nt' and not built_as_release(root)


def accept(on_ready):
    """Tell the old updater this revision works, so it keeps it instead of restoring the one before."""
    if on_ready is not None:
        on_ready()


def migrate(root, *, progress=None, switch=None):
    """Install and select the newest stable release; the folder to start."""
    from release_installs import STABLE, base_folder, switch_release
    folder = (switch or switch_release)(root, STABLE, progress=progress)
    if Path(folder).resolve() == base_folder(root):
        raise RuntimeError('The newest stable release is this Starter.')
    return folder


def migrate_with_window(root, *, switch=None, tk=None):
    """Run migrate() behind a small progress window. Returns (folder, None) or (None, reason)."""
    if tk is None:
        import tkinter as tk
    state = {'done': 0, 'total': None, 'folder': None, 'error': None, 'finished': False}

    def report(done, total):
        state.update(done=done, total=total)

    def work():
        try:
            state['folder'] = migrate(root, progress=report, switch=switch)
        except BaseException as exc:  # noqa: BLE001 - reported to the player, never raised into the Starter
            traceback.print_exc()
            state['error'] = str(exc) or type(exc).__name__
        finally:
            state['finished'] = True

    window = tk.Tk()
    try:
        window.title(TITLE)
        window.resizable(False, False)
        window.protocol('WM_DELETE_WINDOW', lambda: None)  # a half-finished install resumes; closing adds nothing
        tk.Label(window, text=WORKING, font=('Segoe UI', 11, 'bold'), padx=28, pady=14).pack()
        status = tk.StringVar(master=window, value='Checking the newest release…')
        tk.Label(window, textvariable=status, font=('Segoe UI', 10), padx=28).pack()
        tk.Label(window, text='Your maps and settings are kept.', font=('Segoe UI', 9), padx=28, pady=14).pack()
        window.update_idletasks()
        x = (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2
        y = (window.winfo_screenheight() - window.winfo_reqheight()) // 3
        window.geometry(f'+{max(x, 0)}+{max(y, 0)}')

        def poll():
            if state['finished']:
                window.quit()
                return
            total = state['total']
            if total is None:
                status.set('Checking which files you already have…')
            elif total == 0:
                status.set('Everything is already here. Starting it…')
            else:
                status.set(f'Downloading {state["done"]} of {total} files…')
            window.after(250, poll)

        threading.Thread(target=work, name='starter-bridge', daemon=True).start()
        window.after(250, poll)
        window.mainloop()
    finally:
        window.destroy()
    return state['folder'], state['error']


def offer_download_page(reason, *, ask=None, browse=None):
    """After a failed move: one question, then the old Starter opens as usual."""
    try:
        if ask is None:
            import tkinter as tk
            from tkinter import messagebox
            hidden = tk.Tk()
            hidden.withdraw()
            try:
                wanted = messagebox.askyesno(TITLE, FAILED.format(reason=reason), parent=hidden)
            finally:
                hidden.destroy()
        else:
            wanted = ask(FAILED.format(reason=reason))
        if wanted:
            if browse is None:
                import webbrowser
                browse = webbrowser.open
            browse(DOWNLOAD_PAGE)
    except Exception:  # noqa: BLE001 - never in the way of opening the old Starter
        traceback.print_exc()


def start(root, old_main, *, on_ready=None, window=migrate_with_window, launch=None, chosen=None,
          failed=offer_download_page):
    """The old Starter's entry: hand over, or move to the newest stable release, or run old_main as before."""
    try:
        if active(root):
            from release_installs import chosen_install, launch_install
            launch = launch or launch_install
            folder = (chosen or chosen_install)(root)
            reason = None
            if folder is None:
                folder, reason = window(root)
            if folder is not None:
                launch(Path(folder))
                accept(on_ready)  # only after the release started: a failed start restores the old Starter
                return None
            failed(reason or 'The update did not finish.')
    except Exception:  # noqa: BLE001 - the old Starter must always open
        traceback.print_exc()
    return old_main(root, on_ready=on_ready)
