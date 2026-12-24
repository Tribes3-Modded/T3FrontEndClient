"""Keeps every window a unit test makes off the screen (#825). Tests only; no part of the Starter imports it.

A test module that can build a window imports this first. On Windows the test process then gets a desktop of its own that
is never shown. Its windows, dialogs and message boxes open there: for the code under test they are really open, and
nobody sees them or loses the keyboard to them. Elsewhere run the tests on a virtual display (xvfb-run)."""
# FIX(test-windows-hidden) #825
# Depends on: every test module that can build a window importing this at its top (test_hidden_windows.py checks it),
# and tkinter.Tk being the only way tests make a first window.
import os

NAME = f'PhoenixRisingUnitTests-{os.getpid()}'

if os.name == 'nt':
    import ctypes
    from ctypes import wintypes

    GENERIC_ALL = 0x10000000
    READ_AND_ENUMERATE = 0x0001 | 0x0040
    UOI_NAME = 2
    WINDOW_CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user = ctypes.WinDLL('user32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    for function, result, arguments in (
            (user.CreateDesktopW, wintypes.HANDLE, (wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD,
                                                    wintypes.DWORD, ctypes.c_void_p)),
            (user.OpenDesktopW, wintypes.HANDLE, (wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)),
            (user.CloseDesktop, wintypes.BOOL, (wintypes.HANDLE,)),
            (user.SetThreadDesktop, wintypes.BOOL, (wintypes.HANDLE,)),
            (user.GetThreadDesktop, wintypes.HANDLE, (wintypes.DWORD,)),
            (user.GetUserObjectInformationW, wintypes.BOOL, (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))),
            (user.EnumDesktopWindows, wintypes.BOOL, (wintypes.HANDLE, WINDOW_CALLBACK, wintypes.LPARAM)),
            (user.IsWindowVisible, wintypes.BOOL, (wintypes.HWND,)),
            (user.GetWindowThreadProcessId, wintypes.DWORD, (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))),
            (user.GetWindowTextW, ctypes.c_int, (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)),
            (kernel.GetCurrentThreadId, wintypes.DWORD, ())):
        function.restype, function.argtypes = result, arguments
    DESKTOP = user.CreateDesktopW(NAME, None, None, 0, GENERIC_ALL, None)

    def thread_desktop():
        """The name of the desktop on which this thread's windows open."""
        name, needed = ctypes.create_unicode_buffer(256), wintypes.DWORD()
        desktop = user.GetThreadDesktop(kernel.GetCurrentThreadId())
        if not user.GetUserObjectInformationW(desktop, UOI_NAME, name, ctypes.sizeof(name), ctypes.byref(needed)):
            raise ctypes.WinError(ctypes.get_last_error())
        return name.value

    def hide_thread():
        """Move this thread to the tests' own desktop. Refuses, rather than let a window reach the screen."""
        if thread_desktop() == NAME:
            return
        if not DESKTOP or not user.SetThreadDesktop(DESKTOP):
            raise RuntimeError('This test window would open on the screen (#825). Import hidden_windows at the top of '
                               'the test module, before anything makes a window.')

    def shown_windows(desktop='Default'):
        """The titles of this process's visible windows on a desktop; 'Default' is the one the user sees."""
        handle = user.OpenDesktopW(desktop, 0, False, READ_AND_ENUMERATE)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        titles = []

        def look(window, _):
            process = wintypes.DWORD()
            user.GetWindowThreadProcessId(window, ctypes.byref(process))
            if process.value == os.getpid() and user.IsWindowVisible(window):
                title = ctypes.create_unicode_buffer(256)
                user.GetWindowTextW(window, title, 256)
                titles.append(title.value)
            return True

        try:
            user.EnumDesktopWindows(handle, WINDOW_CALLBACK(look), 0)
        finally:
            user.CloseDesktop(handle)
        return titles

    hide_thread()
    try:
        import tkinter
    except ImportError:
        pass
    else:
        make_window = tkinter.Tk.__init__

        def hidden_window(self, *args, **kwargs):
            hide_thread()  # Each thread has its own desktop; a new one starts on the user's.
            make_window(self, *args, **kwargs)

        tkinter.Tk.__init__ = hidden_window
