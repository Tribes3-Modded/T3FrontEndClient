"""A small "Starting Phoenix Rising" window, shown while the Starter works and the game has no window yet.

It runs as a process of its own, so it never waits on the Starter and a fault in it never stops a start.
The Starter only starts it (``show``) and may tell it to go (``close``). The window decides the rest itself:
it closes when the game has a window, when the Starter shows any window of its own (the classic launcher, an
update offer, an error), when the Starter has gone, and always after ``TIMEOUT`` seconds. It never takes the
keyboard or mouse: it is a tool window that cannot be activated.

Windows only. The Linux Starter has a native window that already says what it is doing.
PHOENIX_START_POPUP=0 turns it off.
"""
import os
import sys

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

_close_event = None  # kept open by the Starter, so the event outlives a window that has not started yet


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
        return (popen or subprocess.Popen)(
            [python, script, '--owner', str(owner)], cwd=str(root), close_fds=True,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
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


def close_reason(elapsed, *, told, owner_gone_for, windows, owner, own):
    """Why the window closes now, or None to stay.

    ``windows`` is each visible top-level window as (process id, program name in lower case, width, height);
    ``owner_gone_for`` is None while the Starter runs, else the seconds since it was seen to have gone."""
    if told:
        return 'told to close'
    if elapsed >= TIMEOUT:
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
        """The window: a frame, the words and a moving bar. It is created as a tool window above the others
        that cannot be activated, and shown without activation, so the window in front stays in front."""
        c, w, user = self.ctypes, self.wintypes, self.user
        gdi, controls = c.WinDLL('gdi32'), c.WinDLL('comctl32')

        class Classes(c.Structure):
            _fields_ = (('size', w.DWORD), ('classes', w.DWORD))

        controls.InitCommonControlsEx(c.byref(Classes(c.sizeof(Classes), 0x20)))  # ICC_PROGRESS_CLASS
        user.CreateWindowExW.restype = w.HWND
        user.CreateWindowExW.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *(c.c_int,) * 4, w.HWND,
                                         w.HMENU, w.HINSTANCE, w.LPVOID)
        user.SendMessageW.argtypes = (w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        gdi.CreateFontW.restype = c.c_void_p
        gdi.CreateFontW.argtypes = (*(c.c_int,) * 5, *(w.DWORD,) * 8, w.LPCWSTR)
        try:
            scale = max(1.0, user.GetDpiForSystem() / 96)
        except (AttributeError, OSError):
            scale = 1.0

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
        user.ShowWindow(frame, 4)  # SW_SHOWNOACTIVATE
        return frame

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

    def reason():
        now = clock()
        if not desktop.owner_running() and not gone_at:
            gone_at.append(now)
        return close_reason(now - started, told=desktop.told_to_close(),
                            owner_gone_for=now - gone_at[0] if gone_at else None,
                            windows=desktop.windows(), owner=owner, own=desktop.own)

    why = reason()
    if why is not None:
        emit(f'Starting window not shown: {why}.')
        return why
    window = desktop.create_window()
    try:
        look_at = 0.0
        while True:
            desktop.pump()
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


def main(argv):
    if len(argv) != 2 or argv[0] != '--owner' or not argv[1].isascii() or not argv[1].isdigit():
        return 2
    if not enabled():
        return 0
    run(int(argv[1]), emit=lambda _line: None)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
