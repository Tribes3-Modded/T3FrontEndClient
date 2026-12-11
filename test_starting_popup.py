import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import starting_popup
from starting_popup import GRACE, TIMEOUT, close_reason

ROOT = Path(__file__).resolve().parent
OWNER, OWN = 100, 200


def reason(elapsed=1.0, *, told=False, gone=None, windows=()):
    return close_reason(elapsed, told=told, owner_gone_for=gone, windows=windows, owner=OWNER, own=OWN)


class FakeDesktop:
    own = OWN

    def __init__(self, looks):
        self.looks, self.calls, self.created, self.destroyed = list(looks), [], 0, 0

    def replace_older(self, sleep):
        self.calls.append('replace')

    def told_to_close(self):
        return False

    def owner_running(self):
        return True

    def windows(self):
        look = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
        if isinstance(look, Exception):
            raise look
        return look

    def create_window(self):
        self.created += 1
        return 7

    def pump(self):
        self.calls.append('pump')

    def destroy(self, window):
        self.destroyed += window == 7


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class StartingWindowRule(unittest.TestCase):
    def test_it_stays_while_the_starter_works_and_nothing_has_a_window(self):
        others = [(300, 'explorer.exe', 1920, 1080), (OWN, 'pythonw.exe', 340, 104), (OWNER, 'pythonw.exe', 0, 0)]
        self.assertIsNone(reason(windows=others))

    def test_it_closes_when_the_game_has_a_window(self):
        for program in ('tribesrivals.exe', 'tribesrecovered.exe'):
            self.assertEqual(reason(windows=[(400, program, 1920, 1080)]), 'the game has a window')
        self.assertIsNone(reason(windows=[(400, 'tribesrivals.exe', 10, 10)]))  # not one a player can see

    def test_it_closes_when_the_starter_shows_any_window_of_its_own(self):
        # The classic launcher, an update offer and an error message are all windows of the Starter.
        self.assertEqual(reason(windows=[(OWNER, 'pythonw.exe', 420, 180)]), 'the Starter has a window')

    def test_it_closes_when_told_and_always_at_the_time_limit(self):
        self.assertEqual(reason(told=True), 'told to close')
        self.assertIsNone(reason(TIMEOUT - 1))
        self.assertEqual(reason(TIMEOUT), f'time limit of {TIMEOUT:.0f} s')

    def test_it_outlives_a_starter_that_hands_over_by_a_short_grace_only(self):
        self.assertIsNone(reason(gone=GRACE - 1))
        self.assertEqual(reason(gone=GRACE), 'the Starter has gone')


class StartingWindowRun(unittest.TestCase):
    def run_window(self, looks):
        desktop, clock, said = FakeDesktop(looks), Clock(), []
        why = starting_popup.run(OWNER, emit=said.append, desktop=desktop, clock=clock, sleep=clock.sleep)
        return why, desktop, clock, said

    def test_it_is_shown_until_the_game_has_a_window_then_removed(self):
        why, desktop, clock, _ = self.run_window([[], [], [(400, 'tribesrivals.exe', 1920, 1080)]])
        self.assertEqual((why, desktop.created, desktop.destroyed), ('the game has a window', 1, 1))
        self.assertEqual(desktop.calls[0], 'replace')  # an older window goes first
        self.assertIn('pump', desktop.calls)  # the bar keeps moving
        self.assertLess(clock.now, 1)

    def test_it_is_not_shown_at_all_when_a_window_is_already_there(self):
        why, desktop, _, said = self.run_window([[(OWNER, 'pythonw.exe', 500, 300)]])
        self.assertEqual((why, desktop.created), ('the Starter has a window', 0))
        self.assertEqual(said, ['Starting window not shown: the Starter has a window.'])

    def test_it_never_stays_past_the_time_limit(self):
        why, desktop, clock, _ = self.run_window([[]])
        self.assertEqual((why, desktop.destroyed), (f'time limit of {TIMEOUT:.0f} s', 1))
        self.assertLess(clock.now, TIMEOUT + 1)

    def test_it_is_removed_when_it_cannot_look_for_the_game(self):
        why, desktop, _, _ = self.run_window([[], OSError('no desktop')])
        self.assertEqual((why, desktop.destroyed), ('it could not look for the game (no desktop)', 1))


class StarterSide(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(starting_popup, '_close_event', None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_show_starts_one_separate_process_for_this_starter(self):
        started, events = [], []
        with patch.object(starting_popup.os, 'name', 'nt'), patch.object(starting_popup, 'interpreter',
                                                                         return_value='py'):
            result = starting_popup.show(ROOT, environ={}, owner=4321, event=lambda name: events.append(name) or 9,
                                         popen=lambda command, **options: started.append((command, options)) or 'p')
        self.assertEqual(result, 'p')
        (command, options), = started
        self.assertEqual(command, ['py', str(ROOT / 'starting_popup.py'), '--owner', '4321'])
        self.assertEqual(options['cwd'], str(ROOT))
        self.assertEqual(events, ['Local\\PhoenixRisingStartingWindowV1-4321'])
        signalled = []
        starting_popup.close(signal=signalled.append)
        self.assertEqual(signalled, [9])

    def test_only_a_python_program_ever_runs_the_window(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(starting_popup.interpreter(folder, r'C:\\x\\Python.exe'), r'C:\\x\\Python.exe')
            self.assertIsNone(starting_popup.interpreter(folder, r'C:\\x\\Phoenix Rising.exe'))  # not itself again
            self.assertIsNone(starting_popup.interpreter(folder, ''))
            packaged = Path(folder, 'python', 'pythonw.exe')
            packaged.parent.mkdir()
            packaged.write_bytes(b'')
            self.assertEqual(starting_popup.interpreter(folder, r'C:\\x\\Phoenix Rising.exe'), str(packaged))
            refuse = lambda *_, **__: self.fail('nothing may start')  # noqa: E731
        with (patch.object(starting_popup.os, 'name', 'nt'), patch.object(starting_popup, 'interpreter',
                                                                          return_value=None), patch('builtins.print')):
            self.assertIsNone(starting_popup.show(ROOT, environ={}, popen=refuse, event=lambda name: 9))

    def test_the_switch_and_other_systems_show_nothing(self):
        refuse = lambda *_, **__: self.fail('nothing may start')  # noqa: E731
        with patch.object(starting_popup.os, 'name', 'nt'):
            self.assertIsNone(starting_popup.show(ROOT, environ={'PHOENIX_START_POPUP': '0'}, popen=refuse,
                                                  event=refuse))
        with patch.object(starting_popup.os, 'name', 'posix'):
            self.assertIsNone(starting_popup.show(ROOT, environ={}, popen=refuse, event=refuse))
        starting_popup.close(signal=refuse)  # nothing was shown, so nothing is told

    def test_a_fault_never_stops_the_start(self):
        def broken(*_, **__):
            raise OSError('no process')
        with (patch.object(starting_popup.os, 'name', 'nt'), patch('builtins.print') as said,
              patch.object(starting_popup, 'interpreter', return_value='py')):
            self.assertIsNone(starting_popup.show(ROOT, environ={}, popen=broken, event=lambda name: 9))
            starting_popup.close(signal=broken)
        self.assertEqual([call.args[0] for call in said.call_args_list],
                         ['Starting window skipped: no process', 'Starting window not told to close: no process'])

    def test_the_process_refuses_anything_but_an_owner(self):
        for argv in ([], ['--owner'], ['--owner', 'x'], ['--owner', '1', '2'], ['--other', '1']):
            self.assertEqual(starting_popup.main(argv), 2)

    def test_the_module_loads_without_the_starter_or_a_window_toolkit(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import starting_popup; "
                "bad = {'tkinter', 'desktop_launcher', 'direct_client'} & set(sys.modules); "
                "raise SystemExit(repr(bad) if bad else 0)")
        done = subprocess.run([sys.executable, '-I', '-c', code, str(ROOT)], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stderr), (0, ''))


class Picture(unittest.TestCase):
    def inside(self, box, part):
        left, top, width, height = box[part]
        self.assertTrue(0 <= left and 0 <= top and width > 0 and height > 0, part)
        self.assertLessEqual(left + width, box['window'][2], part)
        self.assertLessEqual(top + height, box['window'][3], part)

    def test_the_layout_follows_the_mockup_at_every_display_scale(self):
        for scale, screen, width in ((1.0, (1920, 1080), 720), (1.5, (2560, 1440), 1080), (2.0, (3840, 2160), 1440),
                                     (2.0, (1280, 720), 768), (1.0, (3440, 1440), 720)):
            box = starting_popup.layout(scale, screen)
            left, top, wide, high = box['window']
            self.assertEqual((wide, high), (width, width * 9 // 16), (scale, screen))
            self.assertEqual((left, top), ((screen[0] - wide) // 2, (screen[1] - high) // 2))  # centred
            for part in ('art', 'band', 'words', 'bar', 'version'):
                self.inside(box, part)
            art, band, words, bar, version = (box[part] for part in ('art', 'band', 'words', 'bar', 'version'))
            self.assertEqual((art[0], art[1], art[2], band[1], band[1] + band[3]), (0, 0, wide, art[3], high))
            self.assertAlmostEqual(art[3] / high, 836 / 1008, delta=.01)  # the picture keeps its shape
            self.assertAlmostEqual(art[2] / art[3], 1792 / 836, delta=.02)
            self.assertLessEqual(words[1] + words[3], bar[1])  # the words, then the bar, then the version
            self.assertLessEqual(bar[1] + bar[3], version[1])
            self.assertAlmostEqual(bar[0] + bar[2] / 2, wide / 2, delta=1)  # the bar is centred, half as wide
            self.assertAlmostEqual(bar[2] / wide, .49, delta=.01)
            self.assertLess(wide - (version[0] + version[2]), wide * .03)  # the version ends at the right edge
            self.assertGreaterEqual(box['words_size'], 12)
            self.assertLessEqual(box['words_size'], words[3])
            self.assertLessEqual(box['version_size'], version[3])

    def test_the_version_is_the_releases_own_and_absent_for_anything_else(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(starting_popup.release_version(folder), '')  # a source checkout
            for raw, version in ((b'{"format": 1, "channel": "stable", "version": "2026.12.11.012", "client": "x"}',
                                  '2026.12.11.012'),
                                 (b'{"version": "2026.12.11.012<b>"}', ''), (b'{"version": 20261211012}', ''),
                                 (b'{"version": "' + b'9' * 40 + b'"}', ''), (b'["2026.12.11.012"]', ''),
                                 (b'not json', ''), (b'', '')):
                (Path(folder) / 'RELEASE.json').write_bytes(raw)
                self.assertEqual(starting_popup.release_version(folder), version, raw)

    def test_a_picture_that_cannot_be_drawn_leaves_the_plain_window(self):
        class Broken:
            def _window_calls(self):
                return 'user'

            def picture_window(self, user):
                raise OSError('no picture')

            def plain_window(self, user):
                return ('plain', user)

        self.assertEqual(starting_popup.Desktop.create_window(Broken()), ('plain', 'user'))

        class Drawn(Broken):
            def picture_window(self, user):
                return ('picture', user)

            def plain_window(self, user):
                raise AssertionError('the picture window was made')

        self.assertEqual(starting_popup.Desktop.create_window(Drawn()), ('picture', 'user'))

    def test_the_window_is_drawn_at_the_displays_own_scale_and_stays_one_that_cannot_be_activated(self):
        source = (ROOT / 'starting_popup.py').read_text(encoding='utf-8')
        main = source[source.index('def main(argv):'):]
        self.assertLess(main.index('SetProcessDPIAware()'), main.index('run(int(argv[1])'))
        self.assertEqual(source.count('0x08000000 | 0x80 | 0x8, '), 2)  # both windows: no activation, tool, on top
        self.assertEqual(source.count('ShowWindow(frame, 4)'), 2)  # both shown without activation
        self.assertNotIn('WNDPROC', source)  # Windows' own controls draw it; no window procedure in Python


class Shipped(unittest.TestCase):
    def test_every_windows_release_carries_the_picture_the_window_shows(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        from build_client_release import RELEASE_FILES
        self.assertEqual(RELEASE_FILES[starting_popup.ART], starting_popup.ART)
        picture = (ROOT / starting_popup.ART).read_bytes()
        self.assertEqual(picture[:3], b'\xff\xd8\xff')  # a JPEG, which Windows reads without help
        self.assertLess(len(picture), 400_000)

    def test_every_windows_release_carries_it_and_the_starter_uses_it_guarded(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        from build_client_release import RELEASE_FILES
        self.assertEqual(RELEASE_FILES['starting_popup.py'], 'starting_popup.py')
        source = (ROOT / 'branding/clan_wars_windows.pyw').read_text(encoding='utf-8')
        shown = source.index('starting_popup.show(root)')
        self.assertLess(shown, source.index('apply_install_folder_icon(root)'))  # before any other work
        self.assertIn("print('Starting window skipped:', exc)", source[shown:shown + 200])
        self.assertEqual(source.count('end_starting()'), 3)  # defined; after the session; on an error


@unittest.skipUnless(os.name == 'nt', 'the window is a Windows window')
class OnWindows(unittest.TestCase):
    def test_it_finds_this_test_among_the_running_programs(self):
        desktop = starting_popup.Desktop(os.getpid())
        self.assertTrue(desktop.owner_running())
        self.assertFalse(desktop.told_to_close())
        self.assertEqual(desktop.program(os.getpid()), Path(sys.executable).name.casefold())
        self.assertIsInstance(desktop.windows(), list)

    def test_windows_draws_the_picture_the_words_and_the_version_into_one_bitmap(self):
        import ctypes
        from ctypes import wintypes

        class Bitmap(ctypes.Structure):
            _fields_ = (('type', ctypes.c_long), ('width', ctypes.c_long), ('height', ctypes.c_long),
                        ('row', ctypes.c_long), ('planes', wintypes.WORD), ('bits', wintypes.WORD),
                        ('data', ctypes.c_void_p))

        gdi = ctypes.WinDLL('gdi32')
        gdi.GetObjectW.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p)
        gdi.DeleteObject.argtypes = (wintypes.HANDLE,)
        desktop = starting_popup.Desktop(os.getpid())
        box = starting_popup.layout(1.5, (2560, 1440))
        handle = desktop.picture(box, str(ROOT / starting_popup.ART), '2026.12.11.012')
        try:
            found = Bitmap()
            self.assertTrue(gdi.GetObjectW(handle, ctypes.sizeof(found), ctypes.byref(found)))
            self.assertEqual((found.width, found.height), box['window'][2:])
        finally:
            gdi.DeleteObject(handle)
        with self.assertRaises(OSError):
            desktop.picture(box, str(ROOT / 'branding' / 'no-such-picture.jpg'), '')


if __name__ == '__main__':
    unittest.main()
