"""Local-only identity management before the Starter signs in (#248)."""
import json
import os
from pathlib import Path
import stat
import tempfile

import player_identity as identity

REQUEST = 'manage-player-key.next'
NOTICE = ('Your player key keeps your identity and stats across PCs. Anyone with a copy can sign in as you. '
          'Save it on private, encrypted storage. Never send it to anyone or include it in a bug report.')


def read_key(path):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError('Expected a regular key file.')
    with path.open('rb') as stream:
        raw = stream.read(4097)
    try:
        if len(raw) > 4096:
            raise ValueError
        data = json.loads(raw.decode('utf-8'))
        if (type(data) is not dict or set(data) != {'format', 'seed'}
                or type(data['format']) is not int or data['format'] != identity.FORMAT):
            raise ValueError
        seed = bytes.fromhex(data['seed'])
        if len(seed) != 32:
            raise ValueError
        return seed
    except (ValueError, TypeError, RecursionError):
        raise ValueError('Invalid Phoenix Rising player key.') from None


def fingerprint(seed):
    return identity.player_id(identity.public_key(seed))


def write_verified(fd, path, seed):
    with os.fdopen(fd, 'wb') as output:
        output.write(json.dumps({'format': identity.FORMAT, 'seed': seed.hex()}).encode() + b'\n')
        output.flush()
        os.fsync(output.fileno())
    if read_key(path) != seed:
        raise ValueError('Could not verify the saved player key.')


def export_key(profile, destination):
    seed = read_key(profile / identity.IDENTITY_FILE)
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        write_verified(fd, destination, seed)
    except BaseException:
        destination.unlink(missing_ok=True)
        raise


def restore_key(profile, source, confirm):
    seed = read_key(source)
    target = profile / identity.IDENTITY_FILE
    try:
        old = read_key(target)
    except FileNotFoundError:
        current = 'No key on this PC'
    except ValueError:
        current = 'Unreadable key'
    else:
        if old == seed:
            return True
        current = fingerprint(old)
    if not confirm(current, fingerprint(seed)):
        return False
    fd, temp = tempfile.mkstemp(dir=profile, prefix='.player-restore-')
    temp = Path(temp)
    try:
        write_verified(fd, temp, seed)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return True


def before_login(profile, *, shared=None, close_splash=None):
    """Run in the native Starter, before any server selection or Proton key copy."""
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    requests = [folder / REQUEST for folder in (profile, shared) if folder is not None]
    try:
        read_key(profile / identity.IDENTITY_FILE)
        state = 'ready'
    except FileNotFoundError:
        state = 'new'
    except (ValueError, OSError):
        state = 'damaged'
    if state == 'ready' and not any(path.is_file() for path in requests):
        return True
    if close_splash:
        close_splash()
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    window = tk.Tk()
    window.title('Phoenix Rising · Player key')
    window.resizable(False, False)
    proceed = False

    def confirm(current, new):
        return messagebox.askyesno('Restore player key?',
            f'Current: {current}\nRestore: {new}\n\nThis replaces the local key for all channels. '
            'Back up your current key first. Stats are not merged. Close other Starters before restoring.',
            parent=window, default='no')

    def restore():
        name = filedialog.askopenfilename(parent=window, title='Choose your private player key')
        if not name:
            return
        try:
            if restore_key(profile, Path(name), confirm):
                finish()
        except (ValueError, OSError):
            messagebox.showerror('Restore failed', 'Choose a valid player key and check folder access.', parent=window)

    def export():
        name = filedialog.asksaveasfilename(parent=window, title='Save to private storage', initialdir=Path.home(),
            initialfile='Phoenix-Rising-Player-Key.json', defaultextension='.json', confirmoverwrite=False)
        if not name:
            return
        try:
            if state == 'new':
                identity.load_or_create(profile)
            export_key(profile, Path(name))
        except (ValueError, OSError):
            messagebox.showerror('Backup failed', 'Choose a new filename on writable private storage.', parent=window)
            return
        messagebox.showinfo('Backup verified', 'Keep this private file safe. Never share it.', parent=window)

    def finish():
        nonlocal proceed
        proceed = True
        window.destroy()

    body = ttk.Frame(window, padding=20)
    body.pack()
    title = {'new': 'New PC? Restore before playing.', 'damaged': 'Restore your unreadable player key.',
             'ready': 'Back up or restore your player key.'}[state]
    ttk.Label(body, text=title, font=('TkDefaultFont', 13, 'bold')).pack(anchor='w')
    ttk.Label(body, text=NOTICE + ' Reopen from Settings → Phoenix Settings → Player key.',
              wraplength=420, justify='left').pack(anchor='w', pady=12)
    ttk.Button(body, text='Restore player key…', command=restore).pack(side='left')
    if state != 'damaged':
        ttk.Button(body, text='Back up player key…', command=export).pack(side='left', padx=8)
        ttk.Button(body, text='Continue', command=finish).pack(side='right')
    window.mainloop()
    if proceed:
        for path in requests:
            if path.is_file():
                path.unlink()
    return proceed
