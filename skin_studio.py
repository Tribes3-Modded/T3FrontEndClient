"""Local design library and Starter editor. Only equipped, opted-in recipes leave the profile."""
from functools import lru_cache
import json
import math
import os
import sys
from pathlib import Path

from player_profile import _atomic, _child, _read, weapon_skin_choices
from skin_contract import validate_designs


FILE = 'skin-studio.json'
MAX_BYTES = 512 * 1024
MAX_DESIGNS = 512
SURFACE_SIZE = 256
DEFAULT = dict(base='#206D82', accent='#7AFAD8', metallic=65, glow=20, decal='stripe')


def _valid_name(name):
    return isinstance(name, str) and 0 < len(name) <= 80 and name == name.strip() and name.isprintable()


def _key(name, design):
    # A downloaded name can never replace a player's design or inherit its share setting.
    if 'official' in design:
        return design['target'], 'official', design['official']
    return design['target'], 'local', name.casefold()


def _checked(document):
    if (not isinstance(document, dict) or set(document) != {'format', 'items'}
            or type(document['format']) is not int or document['format'] != 1
            or not isinstance(document['items'], list) or len(document['items']) > MAX_DESIGNS):
        raise ValueError('Unsupported Skin Studio profile.')
    entries = {}
    for item in document['items']:
        if (not isinstance(item, dict) or set(item) != {'name', 'design', 'shared', 'equipped'}
                or not _valid_name(item['name']) or type(item['shared']) is not bool
                or type(item['equipped']) is not bool):
            raise ValueError('Invalid saved skin.')
        design, = validate_designs([item['design']])
        key = _key(item['name'], design)
        if key in entries:
            raise ValueError('Duplicate saved skin.')
        entries[key] = dict(item, design=design)
    validate_designs([v['design'] for v in entries.values() if v['equipped']])
    return entries


class SkinLibrary:
    """One equipped design per target. Names and permission preferences stay in this file."""

    def __init__(self, state):
        self.path = _child(Path(state), FILE)
        try:
            raw = _read(self.path, MAX_BYTES)
        except FileNotFoundError:
            self.entries = {}
        else:
            self.entries = _checked(json.loads(raw))

    def equipped(self, target):
        return next((k for k, v in self.entries.items() if k[0] == target and v['equipped']), None)

    def _save(self, entries):
        doc = {'format': 1, 'items': list(entries.values())}
        checked = _checked(doc)
        raw = json.dumps(doc, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        if len(raw) > MAX_BYTES:
            raise ValueError('Your design library is full.')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if SkinLibrary(self.path.parent).entries != self.entries:
            raise ValueError('Another window changed your library. Reopen Skin Studio.')
        _atomic(self.path, raw)
        self.entries = checked

    def put(self, name, design, *, shared=False, equip=False):
        if not _valid_name(name):
            raise ValueError('Choose a name from 1 to 80 characters.')
        design, = validate_designs([design])
        key = _key(name, design)
        entries = self.entries.copy()
        if key not in entries and len(entries) >= MAX_DESIGNS:
            raise ValueError('Your design library is full. Delete an unused design first.')
        old = self.equipped(key[0])
        if equip and old:
            entries[old] = dict(entries[old], equipped=False)
        entries[key] = dict(name=name, design=design, shared=shared, equipped=equip or key == old)
        self._save(entries)
        return key

    def unequip(self, target):
        key = self.equipped(target)
        if key:
            self._save({**self.entries, key: dict(self.entries[key], equipped=False)})

    def remove(self, key):
        self._save({k: v for k, v in self.entries.items() if k != key})


def equipped_designs(state, *, shared=False):
    """A missing or unreadable local file never blocks play or publishes a stale choice."""
    if state is None:
        return []
    try:
        library = SkinLibrary(state)
        return validate_designs([v['design'] for v in library.entries.values()
                                 if v['equipped'] and (not shared or v['shared'])])
    except (OSError, ValueError, RecursionError):
        return []


@lru_cache(maxsize=4)
def _pattern(decal):
    """Match the cook's UV masks in tools/create_studio_materials.py. Cache masks, never player colors."""
    def fade(a, b, value):
        t = min(1, max(0, (value - a) / (b - a)))
        return 1 - t * t * (3 - 2 * t)

    size = SURFACE_SIZE
    mask = bytearray()
    for y in range(size):
        v = (y + .5) / size
        py = (v * 2) % 1 - .5
        for x in range(size):
            u = (x + .5) / size
            px = (u * 2) % 1 - .5
            band = abs((v * 5 + u * 1.25) % 1 - .5)
            trim = fade(.012, .02, band)
            if decal == 'stripe':
                shape = abs(py + px * .6)
            elif decal == 'chevron':
                shape = abs(py - abs(px) * .52 + .1)
            elif decal == 'star':
                angle = math.atan2(px, py)
                t = abs((angle * .795774715 + .5) % 1 - .5) * 1.25663706
                shape = math.hypot(px, py) * math.cos(.99 - t) - .185
            else:
                shape = 1
            mask.append(round(255 * max(trim, fade(.062, .07, shape))))
    return bytes(mask)


def _texture(design):
    base = bytes.fromhex(design['base'][1:])
    accent = bytes.fromhex(design['accent'][1:])
    # Approximate emissive output in the OpenGL preview without brightening the base.
    gain = (1 + design['glow'] * .02) ** (1 / 2.2)
    colors = [bytes(min(255, round(b + (a * gain - b) * step / 255)) for b, a in zip(base, accent))
              for step in range(256)]
    return b''.join(map(colors.__getitem__, _pattern(design['decal'])))


def _assets(panel):
    # The signed updater inlines the current viewport into direct_client. Prefer
    # that copy over a possibly stale standalone module from an older install.
    bundled = sys.modules.get(type(panel).__module__)
    if hasattr(bundled, 'StudioViewport'):
        return bundled
    import armor_viewport
    return armor_viewport


def _preview_model(panel, name, libraries):
    """Use already loaded suits or a local, bounded .t3m. Never fetch a player-specified URL."""
    if name.endswith(' armor'):
        weight = name.split()[0]
        suit = getattr(panel, 'selected', {}).get(weight)
        model = panel.models.get((weight, suit))
        if model is not None:
            return model
        if suit and panel.model_directory:
            directory = panel.model_directory
            filename = f'{weight.lower()}-{suit}.t3m'
        else:
            return None
    else:
        weapons = panel.weapons
        candidates = [(weapons.model_directory, weapons.catalog or {})]
        candidates.extend((folder / 'models', catalog) for folder, catalog in libraries)
        for directory, catalog in candidates:
            views = catalog.get(name, {})
            if not views and name in ('Chaingun', 'Light Chaingun', 'Chain Cannon'):
                views = catalog.get('Minigun', {})
            filenames = [f for view in ('First person', 'Third person', 'Shared')
                         for f in views.get(view, {}).values() if f]
            if filenames and directory:
                filename = views.get('First person', {}).get(name) or filenames[0]
                break
        else:
            return None
    directory = directory.resolve(strict=True)
    path = (directory / filename).resolve(strict=True)
    if path.parent != directory or not path.is_file():
        raise ValueError('Invalid local preview model.')
    return _assets(panel).read_model(path)


def open_studio(panel, equip_options, *, package=None, refresh=None):
    """Open or focus the one editor belonging to this Armor panel."""
    from tkinter import messagebox
    active = getattr(panel, 'skin_studio', None)
    if active is not None and active.window.winfo_exists():
        active.window.deiconify()
        active.window.lift()
        return active.window
    try:
        if panel.weapons.state is None:
            raise ValueError('No profile available.')
        library = SkinLibrary(panel.weapons.state)
    except (OSError, ValueError, RecursionError):
        messagebox.showerror('Skin Studio', 'The local skin library could not be read. '
                             'Your saved file has been left untouched.', parent=panel.panel)
        return None
    panel.skin_studio = SkinStudio(panel, library, equip_options, package, refresh)
    return panel.skin_studio.window



class SkinStudio:
    """A private workbench. A server can limit publication, never saving, equipping or previewing."""

    def __init__(self, panel, library, equip_options, package, refresh):
        import tkinter as tk
        from tkinter import ttk
        from desktop_launcher import ACCENT, BG, MUTED, PANEL, TEXT

        self.panel, self.library, self.package = panel, library, package
        self.refresh, self.official = refresh, {}
        self.targets = {name: 'weapon:' + str(next(iter(slots.values()))[2])
                        for name, slots in equip_options.items()}
        self.targets.update({f'{weight} armor': 'armor:' + weight.lower() for weight in panel.classes})
        self.window = win = tk.Toplevel(panel.panel)
        win.title('Skin Studio  ·  Phoenix Rising')
        win.configure(bg=BG, padx=20, pady=16)
        parent = panel.panel.winfo_toplevel()
        if parent.state() != 'withdrawn':
            win.transient(parent)
        win.protocol('WM_DELETE_WINDOW', self.close)
        win.bind('<Escape>', lambda _: self.close())

        def label(parent, text='', color=MUTED, size=10, bold=False, **kwargs):
            return tk.Label(parent, text=text, bg=parent['bg'], fg=color, justify='left', anchor='w',
                            font=('Segoe UI', size, 'bold' if bold else 'normal'), **kwargs)

        def button(parent, title, command, primary=False):
            return tk.Button(parent, text=title, command=command, bg=ACCENT if primary else '#263e52',
                             fg=BG if primary else TEXT, activebackground='#60ffe2', activeforeground=BG,
                             relief='flat', padx=12, pady=5, cursor='hand2', font=('Segoe UI', 10, 'bold'))

        top = tk.Frame(win, bg=BG)
        top.pack(fill='x', pady=(0, 12))
        label(top, 'Skin Studio', TEXT, 21, True).pack(side='left')
        if refresh:
            button(top, 'Get official skins', self.sync).pack(side='right')
        self.message = tk.StringVar(win, 'Create and save on this device. Sharing is optional.')
        label(win, textvariable=self.message, color=ACCENT, wraplength=760).pack(side='bottom', fill='x', pady=(10, 0))
        body = tk.Frame(win, bg=BG)
        body.pack(fill='both', expand=True)
        editor = tk.Frame(body, bg=PANEL, padx=16, pady=12)
        editor.pack(side='right', fill='y', padx=(16, 0))
        left = tk.Frame(body, bg=BG)
        left.pack(side='left', fill='both', expand=True)
        label(left, 'WEAPON OR ARMOR', bold=True, size=9).pack(anchor='w')
        self.target_picker = ttk.Combobox(left, values=list(self.targets), state='readonly', width=31)
        self.target_picker.pack(fill='x', pady=(3, 10))
        self.target_picker.bind('<<ComboboxSelected>>', lambda _: self.load_target())
        label(left, 'DESIGN', bold=True, size=9).pack(anchor='w')
        row = tk.Frame(left, bg=BG)
        row.pack(fill='x', pady=(2, 10))
        button(row, 'New', self.new).pack(side='right', padx=(8, 0))
        self.picker = ttk.Combobox(row, state='readonly', width=20)
        self.picker.pack(side='left', fill='x', expand=True)
        self.picker.bind('<<ComboboxSelected>>', lambda _: self.select())
        self.current = tk.StringVar(win)
        self.notice = tk.StringVar(win)
        label(left, textvariable=self.notice, color='#F6C78C', size=9, wraplength=385).pack(side='bottom', fill='x')
        label(left, textvariable=self.current, color=TEXT, bold=True, wraplength=365).pack(side='bottom', fill='x')
        self.caption = tk.StringVar(win)
        label(left, textvariable=self.caption, size=9, wraplength=375).pack(side='bottom', fill='x', pady=8)
        frame = tk.Frame(left, bg=PANEL, width=405, height=265)
        frame.pack(fill='both', expand=True)
        frame.pack_propagate(False)
        self.canvas = tk.Frame(frame, bg=PANEL, cursor='fleur', takefocus=True)
        self.canvas.pack(fill='both', expand=True)
        self.flat = tk.Label(frame, bg=PANEL)
        self.viewport = self.model = None
        self.pending = None

        label(editor, 'DESIGN NAME', bold=True, size=9).pack(anchor='w')
        self.name = tk.StringVar(win)
        self.name_field = ttk.Entry(editor, textvariable=self.name, width=31)
        self.name_field.pack(fill='x', pady=(4, 9))
        self.name.trace_add('write', lambda *_: self.shared.set(False))
        self.swatches = {}
        row = tk.Frame(editor, bg=PANEL)
        row.pack(fill='x')
        for key in ('base', 'accent'):
            group = tk.Frame(row, bg=PANEL)
            group.pack(side='left', fill='both', expand=True, padx=(0, 6) if key == 'base' else (6, 0))
            label(group, key.upper(), bold=True, size=9).pack(anchor='w')
            swatch = button(group, '', lambda k=key: self.choose_color(k))
            swatch.pack(fill='x', pady=(4, 9))
            self.swatches[key] = swatch
        self.scales = {}
        self.percentages = {}
        for key in ('metallic', 'glow'):
            bar = tk.Frame(editor, bg=PANEL)
            bar.pack(fill='x')
            label(bar, key.capitalize(), TEXT).pack(side='left')
            value = self.percentages[key] = tk.IntVar(win)
            label(bar, textvariable=value, color=ACCENT, bold=True).pack(side='right')
            scale = tk.Scale(editor, from_=0, to=100, variable=value, showvalue=False, orient='horizontal',
                             sliderlength=16, width=10, relief='flat', highlightthickness=0, bg=ACCENT,
                             troughcolor='#0c1725', activebackground=TEXT, command=lambda _: self.preview())
            scale.pack(fill='x', pady=(2, 6))
            self.scales[key] = scale
        row = tk.Frame(editor, bg=PANEL)
        row.pack(fill='x', pady=(2, 8))
        label(row, 'Decal', TEXT).pack(side='left')
        self.decal = ttk.Combobox(row, values=('None', 'Stripe', 'Chevron', 'Star'), state='readonly', width=14)
        self.decal.pack(side='right')
        self.decal.bind('<<ComboboxSelected>>', lambda _: self.preview())
        self.shared = tk.BooleanVar(win)
        self.opt_in = tk.Checkbutton(editor, text='Show to other players', variable=self.shared,
                                     selectcolor=BG, bg=PANEL, fg=TEXT, activebackground=PANEL,
                                     activeforeground=ACCENT, font=('Segoe UI', 10, 'bold'), highlightthickness=0)
        self.opt_in.pack(anchor='w')
        self.permission = tk.StringVar(win)
        label(editor, textvariable=self.permission, wraplength=280, size=9).pack(fill='x', pady=(1, 10))
        self.apply = button(editor, 'Save and equip', lambda: self.save(True), True)
        self.apply.pack(fill='x')
        actions = tk.Frame(editor, bg=PANEL)
        actions.pack(fill='x', pady=(8, 0))
        self.draft = button(actions, 'Save draft', lambda: self.save(False))
        self.draft.pack(side='left')
        self.unequip_button = button(actions, 'Unequip', self.unequip)
        self.unequip_button.pack(side='left', padx=6)
        self.delete = button(actions, 'Delete', self.remove)
        self.delete.pack(side='right')

        name = panel.weapons.weapon_family()
        if panel.sections.select() == str(panel.suits_panel):
            name = f'{panel.weight.get()} armor'
        self.target_picker.set(name if name in self.targets else 'Light Spinfusor')
        self.reload_official()
        self.load_target()
        win.bind('<FocusIn>', lambda event: self.update_access() if event.widget == win else None)
        win.update_idletasks()
        win.minsize(win.winfo_reqwidth(), win.winfo_reqheight())

    def close(self):
        if self.pending is not None:
            self.window.after_cancel(self.pending)
        self.panel.skin_studio = None
        self.window.destroy()

    @property
    def target(self):
        return self.targets[self.target_picker.get()]

    def sync(self):
        try:
            result = self.refresh()
        except (OSError, ValueError, RuntimeError):
            self.message.set('Official skins could not be refreshed. Your local designs are still available.')
            return
        if isinstance(result, str):
            self.message.set(result)

    def reload_official(self):
        from skin_materials import verify_studio_materials

        self.libraries = list(self.panel.studio_libraries())
        self.materials_ready = False
        for directory, _ in self.libraries:
            try:
                verify_studio_materials(directory / 'SkinStudio')
            except (OSError, ValueError):
                continue
            self.materials_ready = True
            break
        try:
            from official_skins import official_designs
            self.official = official_designs(self.panel.weapons.state, self.package)
        except (ImportError, OSError, ValueError, RecursionError):
            self.message.set('Official catalog unavailable. Local designs are still available.')
        if hasattr(self, 'keys'):
            # Refresh the dropdown only. Never discard edits when a background download finishes.
            key = self.key
            self.update_list(key)
            if key and key[1] == 'official':
                self.select()
            self.load_model()
            self.update_access()
            self.preview()

    def load_target(self):
        self.load_model()
        self.update_list(self.library.equipped(self.target))
        self.select()

    def load_model(self):
        name = self.target_picker.get()
        try:
            self.model = _preview_model(self.panel, name, self.libraries)
        except (OSError, ValueError):
            self.model = None
        self.weapon_preview = self.model is not None and self.target.startswith('weapon:')
        if self.model is None:
            self.model = _assets(self.panel).material_sample()
            self.caption.set('Material sample · No local model for this item. Drag to rotate, scroll to zoom.')
        else:
            self.caption.set('Drag to rotate · Scroll to zoom · Home to reset\nApproximate preview. Decal placement varies in game.')

    def update_list(self, selected):
        self.keys = [None]
        labels = ['New personal design']
        current = self.library.equipped(self.target)
        if current:
            label = 'Selected' if not self.materials_ready else 'Equipped'
            if current[1] == 'official' and self.requires_access(current[2]):
                label = 'Unavailable'
            self.current.set(label + ' · ' + self.library.entries[current]['name'])
        else:
            self.current.set('No Studio design equipped')
        self.unequip_button.configure(state='normal' if current else 'disabled')
        for key, item in self.library.entries.items():
            if key[0] == self.target and key[1] == 'local':
                labels.append('Personal · ' + item['name'])
                self.keys.append(key)
        for ident, item in self.official.items():
            if item['design']['target'] == self.target:
                label = 'Official · ' if not self.requires_access(ident) else 'Preview · '
                labels.append(label + item['name'])
                self.keys.append((self.target, 'official', ident))
        self.picker.configure(values=labels)
        self.picker.current(self.keys.index(selected) if selected in self.keys else 0)

    def new(self):
        self.picker.current(0)
        self.select()

    def requires_access(self, ident):
        entry = self.official.get(ident)
        return (not entry or entry.get('requiresGrant', False)
                and ident not in getattr(self.panel.lobby, 'official_skins', ()))

    def update_access(self):
        self.locked = False
        if self.key and self.key[1] == 'official':
            self.locked = self.requires_access(self.key[2])
            permitted = getattr(self.panel.lobby, 'official_skins', ())
            allowed = isinstance(permitted, (list, set, tuple, frozenset, dict)) and self.key[2] in permitted
        else:
            allowed = getattr(self.panel.lobby, 'can_share_designs', False) is True
        self.opt_in.configure(state='disabled' if self.locked else 'normal')
        if self.locked:
            self.permission.set('Preview only. This official skin requires access from the server to equip.')
        elif allowed:
            self.permission.set('Sharing available here. Save and equip to apply. Your design name stays private.')
        else:
            self.permission.set('Private on this server. Save your choice for servers where you have sharing access.')
        self.blocked = (self.target.startswith('weapon:') and
                        self.target.split(':')[1] in weapon_skin_choices(self.panel.weapons.saved_loadout))
        self.apply.configure(state='disabled' if self.blocked or self.locked else 'normal')
        current = self.library.equipped(self.target)
        if self.blocked:
            hint = 'A saved weapon finish takes priority. Choose its stock variant in Weapons and use stock skin first.'
        elif getattr(self.panel, 'preview_hint', ''):
            hint = self.panel.preview_hint
        elif not self.materials_ready:
            hint = 'Game materials missing. Get official skins and rejoin to see your designs in game.'
        elif current and current[1] == 'official' and current not in self.keys:
            hint = 'The selected official design is unavailable. Update the library or pick another design.'
        else:
            hint = ''
        self.notice.set(hint)

    def select(self):
        self.key = self.keys[self.picker.current()]
        record = self.library.entries.get(self.key)
        official = self.key and self.key[1] == 'official'
        if official:
            item = self.official[self.key[2]]
            name, design = item['name'].strip(), item['design']
        else:
            name = record['name'] if record else ''
            design = record['design'] if record else DEFAULT
        self.update_access()
        if official:
            self.message.set('Official finish. Choose New to create a personal design.')
        elif record:
            self.message.set('Change the name to save a separate copy.')
        else:
            self.message.set('Create and save on this device. Sharing is optional.')
        self.name.set(name)
        self.shared.set(bool(record and record['shared']))
        self.name_field.configure(state='readonly' if official else 'normal')
        self.delete.configure(state='normal' if record and not official else 'disabled')
        self.draft.configure(text='Save changes' if record and record['equipped'] else 'Save draft',
                             state='disabled' if official else 'normal')
        self.decal.configure(state='disabled' if official else 'readonly')
        self.decal.set(design['decal'].capitalize())
        for key, scale in self.scales.items():
            scale.configure(state='normal')
            scale.set(design[key])
            scale.configure(state='disabled' if official else 'normal')
        for key in self.swatches:
            self.set_color(key, design[key], official)
        self.preview()

    def choose_color(self, key):
        from tkinter import colorchooser
        _, color = colorchooser.askcolor(color=self.swatches[key]['text'], parent=self.window,
                                        title=f'Choose {key} color')
        if color:
            self.set_color(key, color.upper(), False)
            self.preview()

    def set_color(self, key, color, locked):
        r, g, b = bytes.fromhex(color[1:])
        ink = '#0a111b' if .299 * r + .587 * g + .114 * b > 150 else 'white'
        self.swatches[key].configure(text=color, bg=color, fg=ink, disabledforeground=ink,
                                     state='disabled' if locked else 'normal')

    def design(self):
        return {'target': self.target, 'decal': self.decal.get().lower(),
                **{k: v['text'] for k, v in self.swatches.items()},
                **{k: v.get() for k, v in self.scales.items()}}

    def preview(self):
        if self.pending is None:
            self.pending = self.window.after_idle(self.render)

    def render(self):
        import tkinter as tk
        self.pending = None
        design = self.design()
        pixels = _texture(design)
        if os.name == 'nt':
            try:
                if not self.viewport:
                    self.viewport = _assets(self.panel).StudioViewport(self.canvas)
                self.viewport.preview(self.model, pixels, SURFACE_SIZE, design['metallic'],
                                      weapon=self.weapon_preview)
                return
            except (tk.TclError, OSError):
                pass
        self.canvas.pack_forget()
        self.flat.pack(fill='both', expand=True)
        header = f'P6\n{SURFACE_SIZE} {SURFACE_SIZE}\n255\n'.encode('ascii')
        self.flat.image = tk.PhotoImage(master=self.flat, data=header + pixels, format='PPM')
        self.flat.configure(image=self.flat.image)
        self.caption.set('Flat sample · 3D lighting unavailable. Metallic and glow are still saved.')

    def save(self, equip):
        from tkinter import messagebox
        self.update_access()
        if self.locked or (equip and self.blocked):
            return
        name, design = self.name.get().strip(), self.design()
        if self.key and self.key[1] == 'official':
            design = {'target': self.target, 'official': self.key[2]}
        key = _key(name, design)
        if key != self.key and key in self.library.entries:
            self.message.set('That name is already saved for this item. Pick it from the list to edit it.')
            return
        try:
            key = self.library.put(name, design, shared=self.shared.get(), equip=equip)
        except (OSError, ValueError, RecursionError) as exc:
            messagebox.showerror('Could not save design', str(exc), parent=self.window)
            return
        self.update_list(key)
        self.select()
        if self.library.entries[key]['equipped']:
            status = 'Equipped' if self.materials_ready and not self.blocked else 'Selection saved'
            visibility = 'Sharing requested where authorized.' if self.shared.get() else 'Only you can see this design.'
            self.message.set(f'{status} · {visibility}')
        else:
            self.message.set('Draft saved on this device. Equip to use it.')

    def unequip(self):
        try:
            self.library.unequip(self.target)
        except (OSError, ValueError, RecursionError):
            self.message.set('Could not update your library. Reopen Skin Studio and try again.')
            return
        self.update_list(self.key)
        self.select()
        self.message.set('Studio design removed from this item. Saved designs are unchanged.')

    def remove(self):
        from tkinter import messagebox
        if not messagebox.askyesno('Delete design', 'Delete this saved design from this device?',
                                   default='no', parent=self.window):
            return
        try:
            self.library.remove(self.key)
        except (OSError, ValueError, RecursionError):
            self.message.set('Could not update your library. Reopen Skin Studio and try again.')
            return
        self.update_list(self.library.equipped(self.target))
        self.select()
        self.message.set('Deleted the saved design.')
