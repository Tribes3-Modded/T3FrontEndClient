"""TEST-ONLY: log top-level window z-order of the game and splash processes while a prototype run is going.

Writes one line per change: <seconds>|<z-order list top to bottom>, where each entry is
exe:class:title:visible:topmost:WxH. Stops when the stop file appears.
"""
import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path
import time

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WATCH = ('tribesrivals.exe', 'pythonw.exe', 'python.exe')
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x8


def exe_of(pid, cache={}):
    if pid not in cache:
        name = ''
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if handle:
            buf = ctypes.create_unicode_buffer(520)
            size = wintypes.DWORD(520)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                name = Path(buf.value).name.lower()
            kernel32.CloseHandle(handle)
        cache[pid] = name
    return cache[pid]


GAME_RECT = []
GAME_HWND = []


def snapshot(own_pids):
    rows = []
    GAME_RECT.clear()
    GAME_HWND.clear()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = exe_of(pid.value)
        if exe == 'tribesrivals.exe' or pid.value in own_pids:
            if user32.IsWindowVisible(hwnd):
                cls = ctypes.create_unicode_buffer(128)
                user32.GetClassNameW(hwnd, cls, 128)
                title = ctypes.create_unicode_buffer(128)
                user32.GetWindowTextW(hwnd, title, 128)
                rect = wintypes.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(rect))
                if exe == 'tribesrivals.exe' and cls.value == 'UnrealWindow':
                    GAME_RECT[:] = [rect.left, rect.top, rect.right, rect.bottom]
                    GAME_HWND[:] = [hwnd]
                top = bool(user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)
                rows.append(f'{exe}:{cls.value}:{title.value[:30]}:{"T" if top else "-"}:'
                            f'{rect.right - rect.left}x{rect.bottom - rect.top}')
        return True

    user32.EnumWindows(visit, 0)
    fg = wintypes.DWORD()
    user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), ctypes.byref(fg))
    return ' > '.join(rows) + f' || fg={exe_of(fg.value)}'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stop', type=Path, required=True)
    parser.add_argument('--splash-pid', type=int, default=0)
    parser.add_argument('--clicks', default='', help='TEST-ONLY: seconds at which to post a left click to the game window')
    args = parser.parse_args()
    started = time.monotonic()
    last = None
    next_grab = 0
    clicks = sorted(float(c) for c in args.clicks.split(',') if c)
    frames = args.out.parent / 'frames'
    try:
        from PIL import ImageGrab, ImageStat
    except ImportError:
        ImageGrab = None
    with args.out.open('a', encoding='utf-8') as out:
        while not args.stop.exists() and time.monotonic() - started < 600:
            now = snapshot({args.splash_pid})
            if now != last:
                out.write(f'{time.monotonic() - started:6.2f}|{now}\n')
                out.flush()
                last = now
            elapsed = time.monotonic() - started
            if clicks and elapsed >= clicks[0] and GAME_HWND:
                at = clicks.pop(0)
                # An empty spot on the right of the client area, away from every menu control.
                x, y = 1300, 450
                lparam = (y << 16) | x
                user32.PostMessageW(GAME_HWND[0], 0x0200, 0, lparam)          # WM_MOUSEMOVE
                user32.PostMessageW(GAME_HWND[0], 0x0201, 0x0001, lparam)     # WM_LBUTTONDOWN
                time.sleep(0.12)
                user32.PostMessageW(GAME_HWND[0], 0x0202, 0, lparam)          # WM_LBUTTONUP
                out.write(f'{time.monotonic() - started:6.2f}|CLICK_POSTED|planned={at}|client={x},{y}\n')
                out.flush()
                next_grab = 0
            if ImageGrab and GAME_RECT and elapsed >= next_grab:
                next_grab = elapsed + 0.5
                try:
                    image = ImageGrab.grab(bbox=tuple(GAME_RECT), all_screens=True)
                    frames.mkdir(exist_ok=True)
                    small = image.resize((image.width // 4, image.height // 4))
                    small.save(frames / f'{elapsed:05.1f}.png')
                    mean = sum(ImageStat.Stat(image.convert('L')).mean)
                    out.write(f'{elapsed:6.2f}|FRAME|mean={mean:.1f}|rect={GAME_RECT}\n')
                    out.flush()
                except OSError as error:
                    out.write(f'{elapsed:6.2f}|FRAME_ERROR|{error}\n')
            time.sleep(0.1)


if __name__ == '__main__':
    main()
