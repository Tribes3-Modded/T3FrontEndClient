"""Host the community panels in an Unreal-owned borderless Windows surface."""
import ctypes as C
from ctypes import wintypes as W
import json
import os
import re
import struct
from queue import SimpleQueue
from threading import Event, Thread


PAGE_BOUNDS = {
    'play': (.235, .055, .975, .964),
    'matches': (.235, .139, .975, .964),
    'create': (.235, .151, .610, .675),
    'code': (.235, .151, .610, .565),
    'maps': (.235, .055, .975, .945),
    'about': (.235, .055, .920, .925),
    'public': (.235, .055, .975, .945),
    'ranked': (.235, .145, .975, .945),
    'stats': (.235, .055, .975, .945),
    'armor': (.235, .570, .975, .955),
    'weapons': (.235, .570, .975, .955),
    'settings': (.235, .055, .965, .925),
}
PAGES = {'home', *PAGE_BOUNDS}
CLASSES = ('Light', 'Medium', 'Heavy')
COOKED_ARMOR_INDEX = 'Menu/TribesRecovered/Content/Paks/Phoenix-Cooked-Armor.json'
COOKED_ARMOR_INDEX_LIMIT = 256 * 1024
COOKED_MESH_PATH = re.compile(r'/Game/[A-Za-z0-9_/]+\.[A-Za-z0-9_]+')


def cooked_armor_asset_paths(entry, index):
    if isinstance(entry, str):
        paths = (entry,)
    elif not isinstance(entry, dict):
        return ()
    elif set(entry) == {'mesh', 'material'}:
        paths = (entry['mesh'], entry['material'])
    else:
        parts = entry.get('parts')
        if not isinstance(parts, list) or not 2 <= len(parts) <= 8:
            return ()
        if index.get('version') == 2:
            if set(entry) != {'parts', 'attachment', 'dye'}:
                return ()
            try:
                library = index['parts']
                records = [library[key] for key in (*parts, entry['attachment'])]
                paths = tuple(part[asset] for part in records for asset in ('mesh', 'normal', 'curvature'))
                paths += (index['dyes'][entry['dye']],)
            except (KeyError, TypeError):
                return ()
        else:
            if set(entry) - {'parts', 'attachment'}:
                return ()
            paths = (*parts, entry['attachment']) if 'attachment' in entry else tuple(parts)
    return paths if all(isinstance(path, str) and COOKED_MESH_PATH.fullmatch(path) for path in paths) else ()


def cooked_armor_suit_index(index):
    return index['suits'] if index.get('version') == 2 else index


def packaged_armor_suits(root):
    try:
        with (root / COOKED_ARMOR_INDEX).open('rb') as stream:
            raw = stream.read(COOKED_ARMOR_INDEX_LIMIT + 1)
        if len(raw) > COOKED_ARMOR_INDEX_LIMIT:
            raise ValueError('Cooked armor index exceeds its size limit.')
        index = json.loads(raw)
        if not isinstance(index, dict):
            raise ValueError('Cooked armor index must be an object.')
        records = cooked_armor_suit_index(index)
        if not isinstance(records, dict) or set(records) != set(CLASSES):
            raise ValueError('Cooked armor index must contain all three classes.')
    except FileNotFoundError:
        return frozenset()
    return frozenset((weight, key) for weight, entries in records.items()
                     if isinstance(entries, dict) for key, entry in entries.items()
                     if re.fullmatch(r'[a-z0-9-]{1,48}', key) and cooked_armor_asset_paths(entry, index))


def atomic_bytes(path, payload):
    pending = path.with_suffix('.pending')
    with pending.open('wb') as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())  # The armory slots outlive the session: never publish zeros (#427).
    pending.replace(path)


def panel_rectangle(page, width, height, requested_height=None, *, footer_height=0):
    if page == 'home':
        x = round(.235 * width)
        foot = round(.977 * height)
        available = round(.975 * width) - x
        span = min(available, max(min(530, round(.20 * width)), min(330, round(.59 * height))))
        return x, max(0, foot - footer_height), span, min(foot, footer_height)

    left, top, right, bottom = PAGE_BOUNDS[page]
    x, y = round(left * width), round(top * height)
    edge, foot = round(right * width), round(bottom * height)
    compact = width < 1120 or height < 700
    if page in ('create', 'code'):
        edge = max(edge, min(round(.975 * width), x + min(480, round(.80 * height))))
    if width > 2.15 * height:
        edge = min(edge, x + round(1.72 * height))
    if footer_height:
        foot = min(round(.974 * height), foot + footer_height)
    if requested_height is not None:
        if page in ('armor', 'weapons'):
            if footer_height:
                y = round((.12 if compact else .22) * height)
            elif compact:
                y = round(.21 * height)
            y = max(y, foot - requested_height)
        else:
            foot = min(foot, y + requested_height)
    return x, y, max(1, edge - x), max(1, foot - y)


def model_bytes(model):
    if model.texture is None:
        return struct.pack('<4sI', b'T3M1', model.count) + bytes(model.vertices)
    return (struct.pack('<4sIHH', b'T3M2', model.count, model.width, model.height)
            + bytes(model.vertices) + model.texture)

GWL_EXSTYLE = -20
GWLP_HWNDPARENT = -8
GWLP_WNDPROC = -4
WM_ACTIVATE = 0x0006
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
SW_HIDE = 0
# Post the change to the surface's thread, show it, and leave focus alone.
SWP_SHOW_FRAME = 0x4000 | 0x0040 | 0x0020 | 0x0010


# Linux (Steam Proton): a click on the panels must not take focus from the fullscreen game. Each focus move
# between the two windows makes the desktop check that the game still answers, and a busy desktop then
# reports "not responding" (GNOME, Dec 11). PHOENIX_PANEL_ACTIVATES=1 restores the Windows behaviour.
PANEL_ACTIVATES_ENV = 'PHOENIX_PANEL_ACTIVATES'
TEXT_ENTRY_CLASSES = frozenset(('Entry', 'TEntry', 'Spinbox', 'TSpinbox', 'Text', 'TCombobox'))


def under_wine():
    try:
        return hasattr(C.WinDLL('ntdll'), 'wine_get_version')
    except (AttributeError, OSError):
        return False


def game_keeps_focus(environ=None, *, wine=None):
    environ = os.environ if environ is None else environ
    return (under_wine() if wine is None else wine) and environ.get(PANEL_ACTIVATES_ENV) != '1'


def takes_typing(widget):
    """True for a control the player types into, as it stands now (a read-only choice list does not count)."""
    try:
        return widget.winfo_class() in TEXT_ENTRY_CLASSES and str(widget.cget('state')) == 'normal'
    except Exception:  # noqa: BLE001 - a destroyed widget or a menu's name string is not a text field
        return False


class PanelWindow:
    keeps_focus = False  # Linux: the game stays the active window (game_keeps_focus)
    typing = False       # ...except while the player types in a text field
    guards = ()

    def __init__(self, request, stopped, cooked_suits):
        self.request = request
        self.status_file = request.with_name('panel-status.txt')
        self.stopped = stopped
        self.hwnd = None
        self.parent = None
        self.restart = None
        self.retail_session = None
        self.releases = None  # Linux: the native Starter installs releases (ubuntu_menu.ProtonMenu)
        self.page = None
        self.placement = None
        self.published = {}
        self.armory = request.parent / 'armory'
        self.cooked_suits = cooked_suits
        self.moves = SimpleQueue()
        self.positioner = Thread(target=self.move_surface, name='Phoenix panel positioning')
        self.user = C.WinDLL('user32', use_last_error=True)
        self.enum_callback = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
        signature = {
            'EnumWindows': (W.BOOL, self.enum_callback, W.LPARAM),
            'IsWindow': (W.BOOL, W.HWND),
            'IsWindowVisible': (W.BOOL, W.HWND),
            'GetWindowThreadProcessId': (W.DWORD, W.HWND, C.POINTER(W.DWORD)),
            'GetClassNameW': (C.c_int, W.HWND, W.LPWSTR, C.c_int),
            'GetClientRect': (W.BOOL, W.HWND, C.POINTER(W.RECT)),
            'ClientToScreen': (W.BOOL, W.HWND, C.POINTER(W.POINT)),
            'GetWindowDpiAwarenessContext': (W.HANDLE, W.HWND),
            'SetThreadDpiAwarenessContext': (W.HANDLE, W.HANDLE),
            'GetParent': (W.HWND, W.HWND),
            'GetWindowLongW': (W.LONG, W.HWND, C.c_int),
            'SetWindowLongW': (W.LONG, W.HWND, C.c_int, W.LONG),
            'SetWindowLongPtrW': (W.LPARAM, W.HWND, C.c_int, W.LPARAM),
            'ShowWindowAsync': (W.BOOL, W.HWND, C.c_int),
            'PostMessageW': (W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM),
            'SetWindowPos': (W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT),
            'CallWindowProcW': (W.LPARAM, C.c_void_p, W.HWND, W.UINT, W.WPARAM, W.LPARAM),
            'SetForegroundWindow': (W.BOOL, W.HWND),
        }
        for name, (result, *parameters) in signature.items():
            function = getattr(self.user, name)
            function.restype = result
            function.argtypes = parameters

    def menu_window(self, pid):
        windows = []

        @self.enum_callback
        def visit(hwnd, _):
            owner = W.DWORD()
            self.user.GetWindowThreadProcessId(hwnd, C.byref(owner))
            if owner.value == pid and self.user.IsWindowVisible(hwnd):
                class_name = C.create_unicode_buffer(64)
                self.user.GetClassNameW(hwnd, class_name, len(class_name))
                if class_name.value == 'UnrealWindow':
                    windows.append(hwnd)
                    return False
            return True

        self.user.EnumWindows(visit, 0)
        return windows[0] if windows else None

    def embed(self, root, parent):
        root.overrideredirect(True)
        root.attributes('-alpha', .93)
        bounds = W.RECT()
        if self.user.GetClientRect(parent, C.byref(bounds)) and bounds.right and bounds.bottom:
            natural = float(root.tk.call('tk', 'scaling'))
            limit = max(1.0, min(bounds.right / 960, bounds.bottom / 620) * (96 / 72))
            root.tk.call('tk', 'scaling', min(natural, limit))
        root.geometry('1x1+50000+50000')
        root.update_idletasks()
        hwnd = self.user.GetParent(root.winfo_id())
        if not hwnd:
            raise OSError('The community panel window was not created.')
        # DXGI's fullscreen swap chain can paint over HWND children. An owned surface
        # composites above the game without a title bar, taskbar button or Alt+Tab entry.
        self.keeps_focus = game_keeps_focus()
        style = self.user.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = (style & ~(WS_EX_APPWINDOW | WS_EX_NOACTIVATE)) | WS_EX_TOOLWINDOW
        self.user.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE if self.keeps_focus else style)
        self.user.SetWindowLongPtrW(hwnd, GWLP_HWNDPARENT, parent)
        if self.user.GetParent(hwnd) != parent:
            raise OSError('The community panel could not attach to the fullscreen launcher.')
        self.hwnd = hwnd
        self.parent = parent
        self.user.ShowWindowAsync(hwnd, SW_HIDE)
        if self.keeps_focus and self.guard_activation(hwnd):
            root.bind_all('<ButtonPress-1>', self.clicked, add='+')
            print('Community panels: the game keeps focus; a text field takes it while you type.', flush=True)
        elif self.keeps_focus:
            # The panels still open; a click gives them focus, as before this guard existed.
            self.keeps_focus = False
            self.user.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
            print('Community panels: could not keep the game focused; a click gives the panels focus.', flush=True)
        root._phoenix_embedded = self

    def guard_activation(self, hwnd):
        """Answer a click's "activate this window?" with no, unless the player is typing in the panel.

        Wine activates a clicked window whatever its style says, so the panel's own window procedure
        has to refuse. Everything else goes to Tk's procedure unchanged."""
        previous = None

        @C.WINFUNCTYPE(W.LPARAM, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        def guarded(window, message, wparam, lparam):
            if message == WM_MOUSEACTIVATE and not self.typing:
                return MA_NOACTIVATE
            if message == WM_ACTIVATE and not wparam & 0xFFFF:
                self.typing = False  # the player clicked the game: poll() puts the style back
            return self.user.CallWindowProcW(previous, window, message, wparam, lparam)

        self.guards = (*self.guards, guarded)  # the window calls it for as long as it lives
        previous = self.user.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, C.cast(guarded, C.c_void_p).value)
        return bool(previous)

    def clicked(self, event):
        wanted = takes_typing(event.widget)
        if wanted and not self.typing:
            self.take_keys(event.widget)
        elif not wanted and self.typing:
            self.return_keys()

    def take_keys(self, widget):
        """Make the panel the active window so the keyboard reaches a text field."""
        if not self.keeps_focus:
            return
        self.typing = True
        self.allow_activation(True)
        widget.focus_force()

    def return_keys(self):
        self.typing = False
        self.allow_activation(False)
        self.user.SetForegroundWindow(self.parent)

    def allow_activation(self, allowed):
        style = self.user.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        wanted = style & ~WS_EX_NOACTIVATE if allowed else style | WS_EX_NOACTIVATE
        if wanted != style:
            self.user.SetWindowLongW(self.hwnd, GWL_EXSTYLE, wanted)

    def move_surface(self):
        # SetWindowPos can synchronously re-enter Tk if called from a Tk callback.
        while (move := self.moves.get()) is not None:
            hwnd, placement = move
            if not self.user.IsWindow(hwnd):
                continue
            if placement is None:
                self.user.ShowWindowAsync(hwnd, SW_HIDE)
            elif not self.user.SetWindowPos(hwnd, None, *placement, SWP_SHOW_FRAME):
                print(f'Could not position the community panel: {C.WinError(C.get_last_error())}', flush=True)

    def restart_after_exit(self, folder, reconnect_server):
        if not self.user.PostMessageW(self.parent, 0x0010, 0, 0):  # WM_CLOSE
            raise C.WinError(C.get_last_error())
        self.restart = folder, reconnect_server

    def publish_model(self, slot, key, name, model):
        if slot not in (*CLASSES, 'inspect') or not key or len(key) > 120:
            raise ValueError('Invalid Unreal armory selection.')
        previous = self.published.get(slot)
        if previous is not None and previous[:2] == (key, model is not None):
            return
        self.armory.mkdir(exist_ok=True)
        # The marker is published last. Distinct filenames keep a reader on the
        # previous geometry if a selection changes while it is loading.
        model_name = f'{slot}-{1 if previous is not None and previous[2] == slot + "-0.t3m" else 0}.t3m'
        if model is not None:
            atomic_bytes(self.armory / model_name, model_bytes(model))
        else:
            model_name = ''
        document = {'key': key, 'name': name[:120], 'model': model_name}
        atomic_bytes(self.armory / (slot + '.json'), json.dumps(document).encode('utf-8'))
        self.published[slot] = key, model is not None, model_name

    def armory_view(self, page):
        self.armory.mkdir(exist_ok=True)
        atomic_bytes(self.armory / 'view.txt', page.encode('ascii'))

    def position(self, desktop, parent, page):
        rect = W.RECT()
        origin = W.POINT()
        if (not self.user.GetClientRect(parent, C.byref(rect)) or not rect.right or not rect.bottom
                or not self.user.ClientToScreen(parent, C.byref(origin))):
            return
        footer = desktop.fullscreen_status
        desktop.refresh_fullscreen_status()
        footer_height = footer.winfo_reqheight()
        if page == 'home':
            requested_height = None
        else:
            requested_height = self.panel_height(desktop, page)
            if requested_height is not None:
                requested_height += footer_height
        if page in ('create', 'code') and desktop.room is not None and not desktop.entry_open:
            page = 'matches'
        x, y, width, height = panel_rectangle(page, rect.right, rect.bottom, requested_height,
                                               footer_height=footer_height)
        desktop.set_fullscreen_status_width(width)
        placement = origin.x + x, origin.y + y, width, height
        if placement == self.placement:
            return
        self.moves.put((self.hwnd, placement))
        self.placement = placement

    def panel_height(self, desktop, page):
        if page in ('armor', 'weapons'):
            desktop.armor_panel.fit_tab()
            return desktop.armor_panel.panel.winfo_reqheight() + 24
        if page in ('create', 'code') and (desktop.room is None or desktop.entry_open):
            return desktop.play_strip.winfo_reqheight() + desktop.play_sections.winfo_reqheight() + 46
        if page in ('about', 'settings'):
            panel = desktop.connection_window if page == 'about' else desktop.settings_window
            credits = getattr(desktop, 'map_credits_window', None)
            if page == 'about' and credits is not None and credits._phoenix_panel.winfo_manager():
                panel = credits
            if panel is not None:
                return panel.winfo_reqheight()
        if page == 'ranked' and desktop.pug_panel is not None and not desktop.pug_panel.roster.winfo_manager():
            return desktop.pug_panel.panel.winfo_reqheight() + 24
        return None

    def start(self, desktop, navigate, parent):
        desktop.build_fullscreen_status()

        def poll():
            if self.stopped.is_set() or not self.user.IsWindow(parent):
                desktop.close()
                return
            if self.keeps_focus and not self.typing:
                self.allow_activation(False)
            page = requested_page(self.request)
            if page is not None:
                if page == 'match':
                    if getattr(self, 'retail_session', None) is not None and self.page != page:
                        self.moves.put((self.hwnd, None))
                        self.placement = None
                        self.page = page
                    desktop.schedule_ui(100, poll)
                    return
                if page == 'home':
                    desktop.show_fullscreen_scene()
                elif page != self.page:
                    if page in ('matches', 'create', 'code'):
                        desktop.set_play_entry_mode(page)
                        navigate(desktop, 'play')
                        if desktop.room is None:
                            desktop.set_entry_open(True)
                            if page == 'code':
                                desktop.code_entry.focus_set()
                                self.take_keys(desktop.code_entry)  # Linux: the player asked to type a code
                    else:
                        desktop.set_play_entry_mode(None)
                        navigate(desktop, page)
                self.position(desktop, parent, page)
                self.page = page
            desktop.schedule_ui(100, poll)

        poll()
        atomic_bytes(self.status_file, b'')


def requested_page(path):
    try:
        with path.open('rb') as stream:
            data = stream.read(32)
        page = data.decode('ascii').removesuffix('\n')
    except (OSError, UnicodeError):
        return None
    return page if data.endswith(b'\n') and (page in PAGES or page == 'match') else None


def run_fullscreen_panels(run, command, root, environment, artifact, *, menu_workdir=None, retail_session=None,
                          releases=None):
    """Run an owned Unreal menu while Tk processes the live panels.

    ``releases`` is given only by the Linux Starter, whose menu runs inside Proton: the Starter desktop asks
    it for a release switch, and it is told to restart instead of the Windows release launcher."""
    if menu_workdir is None:
        menu_workdir = root / 'Menu'
    stopped = Event()
    outcome = []
    request = artifact / 'panel-page.txt'
    owner = artifact / 'native' if retail_session is not None else artifact
    result_path = owner / 'execution.json'

    def supervise():
        try:
            outcome.append(run(command, menu_workdir, environment, owner))
        except Exception as error:
            outcome.append(error)
        finally:
            stopped.set()

    panels = PanelWindow(request, stopped, packaged_armor_suits(root))
    panels.retail_session = retail_session
    panels.releases = releases
    worker = Thread(target=supervise, name='Phoenix menu supervisor')
    panels.positioner.start()
    worker.start()
    try:
        while not stopped.wait(.10):
            if requested_page(request) is None:
                continue
            try:
                record = json.loads(result_path.read_bytes())
                pid = record['pid']
            except (KeyError, OSError, ValueError):
                continue
            parent = panels.menu_window(pid)
            if parent is not None:
                atomic_bytes(panels.status_file, 'Connecting to the community server…'.encode('utf-8'))
                try:
                    from direct_client import main
                    panels.user.SetThreadDpiAwarenessContext(panels.user.GetWindowDpiAwarenessContext(parent))
                    main(root, embedded=(panels, parent))
                except Exception as error:
                    print(f'Fullscreen community panels failed: {error}', flush=True)
                # A connection error or release restart can close the panels first.
                if not stopped.is_set() and panels.restart is None:
                    failed_page = requested_page(request)
                    atomic_bytes(panels.status_file,
                                 b'Community controls closed. Return home and select a menu to reconnect.')
                    while not stopped.wait(.15) and requested_page(request) in (None, failed_page):
                        pass
                    panels.page = panels.placement = None
                if panels.restart is not None:
                    break
    finally:
        worker.join()
        panels.moves.put(None)
        panels.positioner.join()
    result = outcome[0]
    if isinstance(result, Exception):
        raise result
    if panels.restart is not None and result['status'] == 'terminal' and result['exit_code'] == 0:
        folder, server = panels.restart
        if releases is not None:
            releases.restart(folder, reconnect_server=server)
        else:
            from release_installs import launch_install
            launch_install(folder, reconnect_server=server)
    return result
