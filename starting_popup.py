"""The "Starting Phoenix Rising" window, shown while the Starter works and the game has no window yet.

It runs as a process of its own, so it never waits on the Starter and a fault in it never stops a start.
The Starter only starts it (``show``) and may tell it to go (``close``). The window decides the rest itself:
it closes when the game has a window, when the Starter shows any window of its own (the classic launcher, an
update offer, an error), when the Starter has gone, and always after ``TIMEOUT`` seconds. It never takes the
keyboard or mouse: it is a tool window that cannot be activated.

It shows the Phoenix Rising picture over a dark band with the words, a moving bar and the release's version.
When the picture cannot be drawn it is the plain window with the words and the bar.

Windows only. The Linux Starter has a native window that already says what it is doing.
PHOENIX_START_POPUP=0 turns it off.

The Starter can also talk through it (#462), so a launch has one window: ``say`` replaces the words and shows
real progress, and ``ask`` puts a question with buttons in the band and waits for the answer. They go through
two small files named after the Starter's process id (``talk_path``). While the Starter talks, the time limit
counts from its last line, and a question never times out on the window's side.

Under the step the picture window rotates a smaller light-hearted line from ``starting_quips.json`` (#493).
The step stays the main line and is always the real one; no line shows with a question or an error.
"""
import json
import os
import sys
import tempfile
import time

TITLE = 'Starting Phoenix Rising'
SWITCH = 'PHOENIX_START_POPUP'
TIMEOUT = 180.0  # the hard limit: the window never stays longer than this
GRACE = 6.0  # kept this long after its Starter has gone, while that Starter's chosen release starts
POLL_MS = 200
GAMES = frozenset({'tribesrivals.exe', 'tribesrecovered.exe'})
STARTER_WINDOW = (120, 60)  # a window of the Starter at least this large is one the player can see
GAME_WINDOW = (200, 100)
REPLACED = 'Local\\PhoenixRisingStartingWindowV1'  # a newer window sets this, so two are never shown
CLOSE = 'Local\\PhoenixRisingStartingWindowV1-{}'  # set by the Starter with that process id
ART = 'branding/phoenix-starting.jpg'  # beside this file, in a release and in the source
WIDTH = 720  # of the window at 100% display scaling; its shape is 16:9
BAND, WORDS, VERSION, BAR, TRACK = 0x212325, 0xEEF0F2, 0xEDB24D, 0xFE8C1F, 0x373639  # red, green, blue
QUIP = 0x9EA3A8  # the light-hearted line: quieter than the step
QUIPS = 'starting_quips.json'  # beside this file, in a release and in the source
QUIP_FIRST, QUIP_EVERY = 2.0, 4.0  # seconds before the first line, and between lines

_close_event = None  # kept open by the Starter, so the event outlives a window that has not started yet
_process = None  # the window's process, so the Starter knows whether it can talk through it
CANNOT_ASK = -1  # the window's answer when it could not make buttons: the Starter asks its own way
BUTTON_ID = 100  # the first button's control id; WM_COMMAND carries it when the button is clicked


def talk_path(owner, kind):
    """``kind`` 'say' (Starter to window, JSON) or 'answer' (window to Starter, a button index)."""
    return os.path.join(tempfile.gettempdir(), f'phoenix-starting-{int(owner)}.{kind}')


def _atomic(path, raw):
    temporary = f'{path}.{os.getpid()}.tmp'
    with open(temporary, 'wb') as stream:
        stream.write(raw)
    os.replace(temporary, path)


def showing():
    """Starter: True while its window's process runs, so ``say`` and ``ask`` reach the player."""
    try:
        return _process is not None and _process.poll() is None
    except Exception:  # noqa: BLE001
        return False


def say(words=None, *, done=None, total=None, buttons=(), owner=None, quips=True):
    """Starter: show ``words`` (None: the usual title) with progress ``done`` of ``total`` (None: the moving
    bar), and ``buttons`` in place of the bar. ``quips=False`` (an error) hides the light-hearted line, as
    buttons do. Returns False when no window is showing; never raises."""
    if not showing():
        return False
    try:
        owner = os.getpid() if owner is None else owner
        talk = {'words': words, 'done': done, 'total': total, 'buttons': list(buttons), 'time': time.time(),
                'quips': bool(quips)}
        _atomic(talk_path(owner, 'say'), json.dumps(talk).encode('utf-8'))
        return True
    except Exception as exc:  # noqa: BLE001 - the Starter falls back to its own windows
        print(f'Starting window not updated: {exc}', flush=True)
        return False


def ask(question, buttons, *, owner=None, sleep=time.sleep):
    """Starter: put ``question`` and ``buttons`` in the window and wait for a click. Returns the button's index,
    or None when the window cannot ask (not showing, closed, or no buttons): the caller then asks another way."""
    owner = os.getpid() if owner is None else owner
    answer = talk_path(owner, 'answer')
    try:
        os.remove(answer)
    except OSError:
        pass
    if not say(question, buttons=buttons, owner=owner):
        return None
    while showing():
        try:
            with open(answer, 'rb') as stream:
                value = int(stream.read(16).strip() or b'x')
        except (OSError, ValueError):
            sleep(.1)
            continue
        try:
            os.remove(answer)
        except OSError:
            pass
        if 0 <= value < len(buttons):
            say(question, owner=owner)  # the buttons go; the words stay until the next line
            return value
        return None  # CANNOT_ASK
    return None


def read_talk(path):
    """Window: the Starter's latest line as a dict, or None when there is none or it is unreadable."""
    try:
        with open(path, 'rb') as stream:
            talk = json.loads(stream.read(65536))
    except (OSError, ValueError):
        return None
    if not isinstance(talk, dict) or not isinstance(talk.get('time'), (int, float)):
        return None
    words = talk.get('words')
    buttons = talk.get('buttons') or []
    if words is not None and not isinstance(words, str):
        return None
    if not isinstance(buttons, list) or len(buttons) > 3 or not all(isinstance(b, str) for b in buttons):
        return None
    done, total = talk.get('done'), talk.get('total')
    if not (isinstance(total, int) and total > 0 and isinstance(done, int)):
        done = total = None
    return {'words': words[:200] if words else None, 'done': done, 'total': total, 'buttons': buttons,
            'time': float(talk['time']), 'quips': talk.get('quips') is not False and not buttons}


def enabled(environ=None):
    return os.name == 'nt' and (os.environ if environ is None else environ).get(SWITCH) != '0'


def _kernel():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateEventW.restype = kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    for name in ('SetEvent', 'ResetEvent', 'CloseHandle'):
        getattr(kernel, name).argtypes = (wintypes.HANDLE,)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                  ctypes.POINTER(wintypes.DWORD))
    return kernel


def load_quips(folder):
    """The light-hearted lines beside this file, shuffled; [] when there are none or the file is unreadable."""
    import random

    try:
        with open(os.path.join(str(folder), QUIPS), 'rb') as stream:
            lines = json.loads(stream.read(65536)).get('lines')
    except (OSError, ValueError, AttributeError):
        return []
    if not isinstance(lines, list):
        return []
    lines = [line.strip() for line in lines[:200] if isinstance(line, str) and 0 < len(line.strip()) <= 80]
    random.shuffle(lines)
    return lines


def release_version(folder):
    """The release in ``folder``, for the corner of the window; '' for a build that is not a release."""
    import json
    import re

    try:
        with open(os.path.join(str(folder), 'RELEASE.json'), 'rb') as stream:
            version = json.loads(stream.read(65536)).get('version')
    except (OSError, ValueError, AttributeError):
        return ''
    return version if isinstance(version, str) and re.fullmatch(r'[0-9]{4}(\.[0-9]{1,3}){3}', version) else ''


def layout(scale, screen):
    """Where each part of the picture window goes, as (left, top, width, height) in pixels, on a display of
    ``screen`` (width, height) at ``scale`` (1.0 is 100%). The picture takes the top, the band the rest; in the
    band the words sit over the bar, and the version sits in the bottom right corner."""
    width = min(int(WIDTH * scale), screen[0] * 6 // 10, screen[1] * 6 // 10 * 16 // 9)
    height = width * 9 // 16
    art = height * 836 // 1008
    band = height - art
    bar = (width * 49 // 100, max(6, band * 15 // 100))
    return {'window': ((screen[0] - width) // 2, (screen[1] - height) // 2, width, height),
            'art': (0, 0, width, art), 'band': (0, art, width, band),
            'words': (0, art, width, band * 42 // 100),
            'bar': ((width - bar[0]) // 2, art + band * 42 // 100, *bar),
            'version': (0, art + band * 64 // 100, width - width * 16 // 1000, band - band * 64 // 100),
            # Centred under the bar, clear of the version in the corner.
            'quip': (width * 14 // 100, art + band * 60 // 100, width * 66 // 100, band - band * 60 // 100),
            'words_size': max(12, width * 16 // WIDTH), 'version_size': max(10, width * 13 // WIDTH),
            'quip_size': max(10, width * 13 // WIDTH)}


def interpreter(root, executable=None):
    """The Python that runs the window: the release's own, else this process's when it is plainly Python.
    Never any other program: a Starter built as its own program would start itself again."""
    packaged = os.path.join(str(root), 'python', 'pythonw.exe')
    if os.path.isfile(packaged):
        return packaged
    executable = sys.executable if executable is None else executable
    name = os.path.basename(executable or '').casefold()
    return executable if name in ('python.exe', 'pythonw.exe') else None


def show(root, *, environ=None, popen=None, owner=None, event=None):
    """Starter: start the window's process. Returns it, or None; never raises."""
    global _close_event
    try:
        if not enabled(environ):
            return None
        import subprocess

        owner = os.getpid() if owner is None else owner
        if _close_event is None:
            _close_event = (event or (lambda name: _kernel().CreateEventW(None, True, False, name)))(
                CLOSE.format(owner))
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'starting_popup.py')
        python = interpreter(root)
        if python is None:
            print('Starting window skipped: this Starter has no Python program of its own to run it.', flush=True)
            return None
        global _process
        _process = (popen or subprocess.Popen)(
            [python, script, '--owner', str(owner)], cwd=str(root), close_fds=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return _process
    except Exception as exc:  # noqa: BLE001 - a start never fails because of this window
        print(f'Starting window skipped: {exc}', flush=True)
        return None


def close(*, signal=None):
    """Starter: tell its window to go. Safe to call at any time, and when none was shown."""
    try:
        if _close_event is not None:
            (signal or (lambda handle: _kernel().SetEvent(handle)))(_close_event)
    except Exception as exc:  # noqa: BLE001
        print(f'Starting window not told to close: {exc}', flush=True)


def close_reason(elapsed, *, told, owner_gone_for, windows, owner, own, asking=False):
    """Why the window closes now, or None to stay.

    ``windows`` is each visible top-level window as (process id, program name in lower case, width, height);
    ``owner_gone_for`` is None while the Starter runs, else the seconds since it was seen to have gone.
    ``elapsed`` counts from the Starter's last line when it talks; a question (``asking``) has no limit."""
    if told:
        return 'told to close'
    if elapsed >= TIMEOUT and not (asking and owner_gone_for is None):
        return f'time limit of {TIMEOUT:.0f} s'
    for process, program, width, height in windows:
        if process == own:
            continue
        if process == owner and width >= STARTER_WINDOW[0] and height >= STARTER_WINDOW[1]:
            return 'the Starter has a window'
        if program in GAMES and width >= GAME_WINDOW[0] and height >= GAME_WINDOW[1]:
            return 'the game has a window'
    if owner_gone_for is not None and owner_gone_for >= GRACE:
        return 'the Starter has gone'
    return None


class Desktop:
    """The Windows calls the window needs, kept apart so the rule above is tested without them."""

    def __init__(self, owner):
        import ctypes
        from ctypes import wintypes

        self.ctypes, self.wintypes = ctypes, wintypes
        self.kernel = _kernel()
        self.user = ctypes.WinDLL('user32', use_last_error=True)
        self.user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        self.user.IsWindowVisible.argtypes = self.user.IsIconic.argtypes = (wintypes.HWND,)
        self.user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        self.user.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        self.user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        self.user.DestroyWindow.argtypes = (wintypes.HWND,)
        self.user.PeekMessageW.argtypes = (ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                           wintypes.UINT, wintypes.UINT)
        self.user.TranslateMessage.argtypes = self.user.DispatchMessageW.argtypes = (
            ctypes.POINTER(wintypes.MSG),)
        self.callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        self.user.EnumWindows.argtypes = (self.callback, wintypes.LPARAM)
        self.owner, self.own = owner, os.getpid()
        self.programs = {}
        self.replaced = self.kernel.CreateEventW(None, True, False, REPLACED)
        self.told = self.kernel.CreateEventW(None, True, False, CLOSE.format(owner))
        self.process = self.kernel.OpenProcess(0x00100000, False, owner)  # SYNCHRONIZE
        self.frame = self.bar = self.label = self.box = self.art = None
        self.version, self.words, self.buttons, self.clicked = '', None, [], None
        self.quip, self.quips_shown = None, True

    def replace_older(self, sleep):
        """Close a window an earlier Starter left (it started this release), then listen for the next one."""
        if self.replaced:
            self.kernel.SetEvent(self.replaced)
            sleep(POLL_MS * 2 / 1000)
            self.kernel.ResetEvent(self.replaced)

    def told_to_close(self):
        return any(handle and self.kernel.WaitForSingleObject(handle, 0) == 0
                   for handle in (self.replaced, self.told))

    def owner_running(self):
        # Without a handle the Starter cannot be watched, so it counts as gone and the grace period ends it.
        return bool(self.process) and self.kernel.WaitForSingleObject(self.process, 0) != 0

    def program(self, process):
        if process not in self.programs:
            name = ''
            handle = self.kernel.OpenProcess(0x1000, False, process)  # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                try:
                    size = self.wintypes.DWORD(1024)
                    text = self.ctypes.create_unicode_buffer(size.value)
                    if self.kernel.QueryFullProcessImageNameW(handle, 0, text, self.ctypes.byref(size)):
                        name = text.value.replace('/', '\\').rpartition('\\')[2].casefold()
                finally:
                    self.kernel.CloseHandle(handle)
            self.programs[process] = name
        return self.programs[process]

    def windows(self):
        found = []

        def visit(hwnd, _):
            if self.user.IsWindowVisible(hwnd) and not self.user.IsIconic(hwnd):
                process, box = self.wintypes.DWORD(), self.wintypes.RECT()
                self.user.GetWindowThreadProcessId(hwnd, self.ctypes.byref(process))
                if process.value != self.own and self.user.GetWindowRect(hwnd, self.ctypes.byref(box)):
                    found.append((process.value, self.program(process.value),
                                  box.right - box.left, box.bottom - box.top))
            return True

        self.user.EnumWindows(self.callback(visit), 0)
        return found

    def create_window(self):
        """The window, created as a tool window above the others that cannot be activated, and shown without
        activation, so the window in front stays in front. It is the picture window; when that cannot be
        made (no picture file, or a drawing call failed) it is the plain one."""
        user = self._window_calls()
        try:
            return self.picture_window(user)
        except Exception:  # noqa: BLE001 - the plain window still says what is happening
            return self.plain_window(user)

    def _window_calls(self):
        c, w, user = self.ctypes, self.wintypes, self.user

        class Classes(c.Structure):
            _fields_ = (('size', w.DWORD), ('classes', w.DWORD))

        c.WinDLL('comctl32').InitCommonControlsEx(c.byref(Classes(c.sizeof(Classes), 0x20)))  # progress bars
        user.CreateWindowExW.restype = w.HWND
        user.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *(c.c_int,) * 4, w.HWND,
                                         w.HMENU, w.HINSTANCE, w.LPVOID)
        user.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        return user

    def scale(self):
        try:
            return max(1.0, self.user.GetDpiForSystem() / 96)
        except (AttributeError, OSError):
            return 1.0

    def picture(self, box, art, version, words=TITLE, quip=None):
        """One bitmap for the whole window: the picture scaled to the top, the band, the words and the
        version. Windows draws it (GDI+), so the Starter needs no picture library of its own."""
        c = self.ctypes
        plus = c.WinDLL('gdiplus')

        class Startup(c.Structure):
            _fields_ = (('version', c.c_uint32), ('callback', c.c_void_p), ('no_thread', c.c_int),
                        ('no_codecs', c.c_int))

        class Box(c.Structure):
            _fields_ = tuple((name, c.c_float) for name in ('left', 'top', 'width', 'height'))

        def call(name, *arguments):
            status = getattr(plus, name)(*arguments)
            if status:
                raise OSError(f'{name} failed ({status})')

        def made(name, *arguments):
            handle = c.c_void_p()
            call(name, *arguments, c.byref(handle))
            return handle

        def ink(colour):
            return made('GdipCreateSolidFill', c.c_uint32(0xFF000000 | colour))

        def write(text, faces, size, where, colour, side):
            family = None
            for face in faces:
                try:
                    family = made('GdipCreateFontFamilyFromName', face, None)
                    break
                except OSError:
                    continue
            if family is None:
                raise OSError('no font for the words')
            font = made('GdipCreateFont', family, c.c_float(size), 0, 2)  # regular; the size is in pixels
            form = made('GdipCreateStringFormat', 0x1000, 0)  # one line
            call('GdipSetStringFormatAlign', form, side)
            call('GdipSetStringFormatLineAlign', form, 1)  # centred in the height
            call('GdipDrawString', canvas, text, -1, font, c.byref(Box(*where)), form, ink(colour))

        token = c.c_size_t()
        call('GdiplusStartup', c.byref(token), c.byref(Startup(1, None, 0, 0)), None)
        source = made('GdipLoadImageFromFile', art)
        try:
            target = made('GdipCreateBitmapFromScan0', *box['window'][2:], 0, 0x22009, None)  # 32 bits, opaque
            canvas = made('GdipGetImageGraphicsContext', target)
            call('GdipSetInterpolationMode', canvas, 7)  # high-quality bicubic
            call('GdipSetPixelOffsetMode', canvas, 4)
            call('GdipSetTextRenderingHint', canvas, 4)  # anti-aliased
            width, height = c.c_uint(), c.c_uint()
            call('GdipGetImageWidth', source, c.byref(width))
            call('GdipGetImageHeight', source, c.byref(height))
            rim = made('GdipCreateImageAttributes')
            call('GdipSetImageAttributesWrapMode', rim, 3, c.c_uint32(0), 0)  # mirrored: no dark rim
            call('GdipDrawImageRectRectI', canvas, source, *box['art'], 0, 0, width.value, height.value, 2,
                 rim, None, None)
            call('GdipFillRectangleI', canvas, ink(BAND), *box['band'])
            write(words, ('Segoe UI', 'Arial'), box['words_size'], box['words'], WORDS, 1)
            if version:
                write(version, ('Consolas', 'Courier New'), box['version_size'], box['version'], VERSION, 2)
            if quip and 'quip' in box:
                write(quip, ('Segoe UI', 'Arial'), box['quip_size'], box['quip'], QUIP, 1)
            bitmap = c.c_void_p()
            call('GdipCreateHBITMAPFromBitmap', target, c.byref(bitmap), c.c_uint32(0xFF000000 | BAND))
            plus.GdipDeleteGraphics(canvas)
            plus.GdipDisposeImage(target)
            return bitmap.value
        finally:
            plus.GdipDisposeImage(source)  # the picture file is not kept open while the window shows

    def picture_window(self, user):
        c, w = self.ctypes, self.wintypes
        box = layout(self.scale(), (user.GetSystemMetrics(0), user.GetSystemMetrics(1)))
        folder = os.path.dirname(os.path.abspath(__file__))
        self.box, self.art, self.version = box, os.path.join(folder, *ART.split('/')), release_version(folder)
        bitmap = self.picture(box, self.art, self.version)
        if not bitmap:
            raise OSError('the picture could not be drawn')
        # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST; WS_POPUP | WS_CLIPCHILDREN | SS_BITMAP
        frame = user.CreateWindowExW(0x08000000 | 0x80 | 0x8, 'STATIC', '', 0x80000000 | 0x02000000 | 0xE,
                                     *box['window'], None, None, None, None)
        if not frame:
            raise OSError('the window could not be created')
        try:
            user.SendMessageW(frame, 0x172, 0, bitmap)  # STM_SETIMAGE: the control draws and redraws it
            bar = user.CreateWindowExW(0, 'msctls_progress32', '', 0x40000000 | 0x10000000 | 0x8 | 0x1,
                                       *box['bar'], frame, None, None, None)  # PBS_MARQUEE | PBS_SMOOTH
            if bar:
                theme = c.WinDLL('uxtheme').SetWindowTheme
                theme.argtypes = (w.HWND, w.LPCWSTR, w.LPCWSTR)
                theme(bar, '', '')  # the plain bar takes the two colours below; the themed one is green

                def colour(value):
                    return (value & 0xFF) << 16 | value & 0xFF00 | value >> 16

                user.SendMessageW(bar, 0x409, 0, colour(BAR))  # PBM_SETBARCOLOR
                user.SendMessageW(bar, 0x2001, 0, colour(TRACK))  # PBM_SETBKCOLOR
                user.SendMessageW(bar, 0x40A, 1, 30)  # PBM_SETMARQUEE
            self.frame, self.bar = frame, bar
            user.ShowWindow(frame, 4)  # SW_SHOWNOACTIVATE
        except Exception:
            user.DestroyWindow(frame)
            raise
        return frame

    def plain_window(self, user):
        """A frame, the words and a moving bar."""
        c, gdi = self.ctypes, self.ctypes.WinDLL('gdi32')
        gdi.CreateFontW.restype = c.c_void_p
        gdi.CreateFontW.argtypes = (*(c.c_int,) * 5, *(self.wintypes.DWORD,) * 8, self.wintypes.LPCWSTR)
        scale = self.scale()

        def px(value):
            return int(value * scale)

        width, height = px(340), px(104)
        left = (user.GetSystemMetrics(0) - width) // 2
        top = (user.GetSystemMetrics(1) - height) // 2
        # WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST; WS_POPUP | WS_CLIPCHILDREN | WS_BORDER
        frame = user.CreateWindowExW(0x08000000 | 0x80 | 0x8, 'STATIC', '', 0x80000000 | 0x02000000 | 0x00800000,
                                     left, top, width, height, None, None, None, None)
        if not frame:
            raise OSError('the window could not be created')
        # The words fill the frame, one line down, so the whole window has one background; the bar lies on top.
        label = user.CreateWindowExW(0, 'STATIC', '\n' + TITLE, 0x40000000 | 0x10000000 | 0x04000000 | 0x1,
                                     0, 0, width, height, frame, None, None, None)  # child, visible, centred
        bar = user.CreateWindowExW(0, 'msctls_progress32', '', 0x40000000 | 0x10000000 | 0x8,  # PBS_MARQUEE
                                   px(40), px(64), width - px(80), px(16), frame, None, None, None)
        font = gdi.CreateFontW(-px(17), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, 'Segoe UI')
        if label and font:
            user.SendMessageW(label, 0x30, font, 1)  # WM_SETFONT
        if bar:
            user.SendMessageW(bar, 0x40A, 1, 30)  # PBM_SETMARQUEE
        self.frame, self.bar, self.label = frame, bar, label
        self.box = {'bar': (px(40), px(64), width - px(80), px(16))}
        user.ShowWindow(frame, 4)  # SW_SHOWNOACTIVATE
        return frame

    # --- The Starter talking through the window (#462) ---------------------------------------------------

    def _bar(self, done, total):
        user, bar = self.user, self.bar
        if not bar:
            return
        user.GetWindowLongW.argtypes = user.SetWindowLongW.argtypes = (self.wintypes.HWND, self.ctypes.c_int)
        user.SetWindowLongW.argtypes = (self.wintypes.HWND, self.ctypes.c_int, self.ctypes.c_long)
        style = user.GetWindowLongW(bar, -16)  # GWL_STYLE
        if total:
            user.SendMessageW(bar, 0x40A, 0, 0)  # PBM_SETMARQUEE off
            user.SetWindowLongW(bar, -16, style & ~0x8)  # no PBS_MARQUEE: a bar that fills
            user.SendMessageW(bar, 0x406, 0, total)  # PBM_SETRANGE32
            user.SendMessageW(bar, 0x402, max(0, min(done, total)), 0)  # PBM_SETPOS
        else:
            user.SetWindowLongW(bar, -16, style | 0x8)
            user.SendMessageW(bar, 0x40A, 1, 30)

    def update(self, talk):
        """Show the Starter's latest line: its words, its progress, and its buttons in place of the bar."""
        user, words = self.user, talk['words'] or TITLE
        quips = talk.get('quips', True)
        if words != self.words or quips != self.quips_shown:
            self.words, self.quips_shown = words, quips
            if self.label:
                user.SetWindowTextW.argtypes = (self.wintypes.HWND, self.wintypes.LPCWSTR)
                user.SetWindowTextW(self.label, '\n' + words)
            else:
                self.redraw()
        if talk['buttons'] != self.buttons:
            for button in getattr(self, 'controls', []):
                user.DestroyWindow(button)
            self.controls, self.buttons, self.clicked = [], list(talk['buttons']), None
            if self.buttons:
                left, top, width, height = self.box['bar']
                height = max(height * 3, 28)
                gap = 12
                each = (width - gap * (len(self.buttons) - 1)) // len(self.buttons)
                for index, text in enumerate(self.buttons):
                    control = user.CreateWindowExW(0, 'BUTTON', text, 0x40000000 | 0x10000000,  # child, visible
                                                   left + index * (each + gap), top - height // 3, each, height,
                                                   self.frame, BUTTON_ID + index, None, None)
                    if not control:
                        raise OSError('the buttons could not be made')
                    self.controls.append(control)
            if self.bar:
                user.ShowWindow(self.bar, 0 if self.buttons else 5)  # SW_HIDE / SW_SHOW
        if not self.buttons:
            self._bar(talk['done'], talk['total'])

    def redraw(self):
        """Draw the picture again with the current step and, unless hidden, the light-hearted line."""
        if not self.art or self.label:
            return
        bitmap = self.picture(self.box, self.art, self.version, self.words or TITLE,
                              self.quip if self.quips_shown else None)
        old = self.user.SendMessageW(self.frame, 0x172, 0, bitmap)  # STM_SETIMAGE
        if old:
            self.ctypes.WinDLL('gdi32').DeleteObject(self.ctypes.c_void_p(old))

    def show_quip(self, line):
        """The next light-hearted line, under the step. The plain window has no room for it."""
        self.quip = line
        if self.quips_shown:
            self.redraw()

    def take_click(self):
        """A button released over itself since the last look. The window has no procedure of its own, so its
        buttons are watched: pressed on one look (BM_GETSTATE, BST_PUSHED), then let go over the button."""
        c, w, user = self.ctypes, self.wintypes, self.user
        for index, control in enumerate(getattr(self, 'controls', [])):
            pushed = bool(user.SendMessageW(control, 0xF2, 0, 0) & 0x4)
            if pushed:
                self.clicked = ('pressed', index)
            elif self.clicked == ('pressed', index):
                self.clicked = None
                point, box = w.POINT(), w.RECT()
                user.GetCursorPos(c.byref(point))
                user.GetWindowRect(control, c.byref(box))
                if box.left <= point.x < box.right and box.top <= point.y < box.bottom:
                    return index
        return None

    def pump(self):
        message = self.wintypes.MSG()
        while self.user.PeekMessageW(self.ctypes.byref(message), None, 0, 0, 1):  # PM_REMOVE
            self.user.TranslateMessage(self.ctypes.byref(message))
            self.user.DispatchMessageW(self.ctypes.byref(message))

    def destroy(self, window):
        self.user.DestroyWindow(window)


def run(owner, *, emit=print, desktop=None, clock=None, sleep=None):
    import time

    clock, sleep = clock or time.monotonic, sleep or time.sleep
    desktop = desktop or Desktop(owner)
    desktop.replace_older(sleep)
    started = clock()
    gone_at = []
    said, answer = talk_path(owner, 'say'), talk_path(owner, 'answer')
    heard = {'time': None, 'at': started, 'asking': False}

    def listen():
        """Show the Starter's newest line (#462) and hand a clicked button back to it."""
        talk = read_talk(said)
        if talk is not None and talk['time'] != heard['time']:
            heard.update(time=talk['time'], at=clock(), asking=bool(talk['buttons']))
            try:
                desktop.update(talk)
            except Exception as exc:  # noqa: BLE001 - the Starter asks its own way instead
                emit(f'Starting window could not show the Starter\'s line: {exc}')
                if talk['buttons']:
                    _atomic(answer, str(CANNOT_ASK).encode('ascii'))
        clicked = desktop.take_click()
        if clicked is not None:
            _atomic(answer, str(clicked).encode('ascii'))

    def reason():
        now = clock()
        if not desktop.owner_running() and not gone_at:
            gone_at.append(now)
        return close_reason(now - heard['at'], told=desktop.told_to_close(),
                            owner_gone_for=now - gone_at[0] if gone_at else None,
                            windows=desktop.windows(), owner=owner, own=desktop.own, asking=heard['asking'])

    why = reason()
    if why is not None:
        emit(f'Starting window not shown: {why}.')
        return why
    window = desktop.create_window()
    quips = load_quips(os.path.dirname(os.path.abspath(__file__)))
    quip_at, quip_index = clock() + QUIP_FIRST, 0
    try:
        look_at = 0.0
        while True:
            desktop.pump()
            if quips and clock() >= quip_at:
                quip_at = clock() + QUIP_EVERY
                try:
                    show = getattr(desktop, 'show_quip', None)
                    if show is not None:
                        show(quips[quip_index % len(quips)])
                    quip_index += 1
                except Exception as exc:  # noqa: BLE001 - the line is extra; the window keeps its job
                    emit(f'Starting window could not show its next line: {exc}')
                    quips = []
            try:
                listen()
            except Exception as exc:  # noqa: BLE001 - the words are extra; the window keeps its job
                emit(f'Starting window could not listen to the Starter: {exc}')
            if clock() >= look_at:
                look_at = clock() + POLL_MS / 1000
                try:
                    why = reason()
                except Exception as exc:  # noqa: BLE001 - a window that cannot look around does not stay
                    why = f'it could not look for the game ({exc})'
                if why is not None:
                    return why
            sleep(.02)
    finally:
        desktop.destroy(window)
        if gone_at:  # the Starter has gone, so nobody reads these any more
            for path in (said, answer):
                try:
                    os.remove(path)
                except OSError:
                    pass


def main(argv):
    if len(argv) != 2 or argv[0] != '--owner' or not argv[1].isascii() or not argv[1].isdigit():
        return 2
    if not enabled():
        return 0
    try:  # draw at the display's own scale: Windows would otherwise stretch the picture soft
        import ctypes

        ctypes.WinDLL('user32').SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass
    run(int(argv[1]), emit=lambda _line: None)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
