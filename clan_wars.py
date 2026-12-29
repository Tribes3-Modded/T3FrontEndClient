"""Apply Phoenix Rising branding around the Direct Starter (T3FrontEndClient#166)."""
import os
import tkinter as tk


TITLE = 'Phoenix Rising (TRIBES 3 community edition)'
NOTICE_ENV = 'PHOENIX_STARTER_NOTICE'  # set by clan_wars_windows.pyw when the in-game menu fell back


def launch(root, *, on_ready):
    import desktop_launcher
    from direct_client import main

    base_desktop = desktop_launcher.Desktop

    class PhoenixRisingDesktop(base_desktop):
        def __init__(self, window, *args, **kwargs):
            super().__init__(window, *args, **kwargs)
            window.title(TITLE)
            # The window and taskbar keep the launcher's Phoenix Rising v3 icon (branding/phoenix.ico).
            for label in self.sidebar.winfo_children():
                if not isinstance(label, tk.Label):
                    continue
                if label.cget('text') == 'TRIBES 3':
                    label.configure(text='Phoenix Rising', font=('Segoe UI', 18, 'bold'))
                elif label.cget('text') == 'COMMUNITY STARTER':
                    label.configure(text='TRIBES 3  ·  COMMUNITY EDITION', wraplength=165, justify='left')
            # Why the in-game menu did not open: this window is the fallback (#427).
            notice = os.environ.pop(NOTICE_ENV, '')
            if notice:
                self.show_release_progress(notice)

    desktop_launcher.Desktop = PhoenixRisingDesktop
    try:
        main(root, on_ready=on_ready)
    finally:
        desktop_launcher.Desktop = base_desktop
