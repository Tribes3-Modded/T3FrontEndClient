import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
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

    updates = ()
    clicks = ()

    def update(self, talk):
        self.updates = (*self.updates, talk)

    def take_click(self):
        clicks = list(self.clicks)
        if clicks and self.updates and self.updates[-1]['buttons']:
            self.clicks = tuple(clicks[1:])
            return clicks[0]
        return None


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


class TalkingThroughTheWindow(unittest.TestCase):
    """#462: one window on launch. The Starter's words, progress and question go into the Starting window."""

    def setUp(self):
        import tempfile
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        patcher = patch('tempfile.gettempdir', return_value=self.folder.name)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.process = unittest.mock.Mock()
        self.process.poll.return_value = None
        patcher = patch.object(starting_popup, '_process', self.process)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_say_writes_a_line_the_window_reads_back(self):
        self.assertTrue(starting_popup.say('Updating to X: 3 of 10 files…', done=3, total=10, owner=OWNER))
        talk = starting_popup.read_talk(starting_popup.talk_path(OWNER, 'say'))
        self.assertEqual((talk['words'], talk['done'], talk['total'], talk['buttons']),
                         ('Updating to X: 3 of 10 files…', 3, 10, []))

    def test_without_a_window_nothing_is_said_or_asked(self):
        self.process.poll.return_value = 0
        self.assertFalse(starting_popup.say('hello', owner=OWNER))
        self.assertIsNone(starting_popup.ask('Update?', ('Update now', 'Not now'), owner=OWNER))

    def test_ask_waits_for_the_clicked_button_then_removes_the_buttons(self):
        answer = starting_popup.talk_path(OWNER, 'answer')

        def click(_seconds):
            Path(answer).write_text('1', encoding='ascii')

        self.assertEqual(starting_popup.ask('Update?', ('Update now', 'Not now'), owner=OWNER, sleep=click), 1)
        talk = starting_popup.read_talk(starting_popup.talk_path(OWNER, 'say'))
        self.assertEqual((talk['words'], talk['buttons']), ('Update?', []))

    def test_a_window_that_cannot_make_buttons_hands_the_question_back(self):
        answer = starting_popup.talk_path(OWNER, 'answer')
        def cannot(_seconds):
            Path(answer).write_text(str(starting_popup.CANNOT_ASK), encoding='ascii')
        self.assertIsNone(starting_popup.ask('Update?', ('Update now', 'Not now'), owner=OWNER, sleep=cannot))

    def test_the_window_shows_each_new_line_and_hands_back_a_click(self):
        starting_popup.say('Update?', buttons=('Update now', 'Not now'), owner=OWNER)
        desktop, clock = FakeDesktop([[], [], [(400, 'tribesrivals.exe', 1920, 1080)]]), Clock()
        desktop.clicks = (0,)
        starting_popup.run(OWNER, emit=lambda _line: None, desktop=desktop, clock=clock, sleep=clock.sleep)
        self.assertEqual([talk['words'] for talk in desktop.updates], ['Update?'])
        self.assertEqual(Path(starting_popup.talk_path(OWNER, 'answer')).read_text(encoding='ascii'), '0')

    def test_a_question_keeps_the_window_past_the_time_limit(self):
        self.assertIsNone(close_reason(TIMEOUT * 3, told=False, owner_gone_for=None, windows=(), owner=OWNER,
                                       own=OWN, asking=True))
        self.assertEqual(close_reason(TIMEOUT, told=False, owner_gone_for=GRACE, windows=(), owner=OWNER,
                                      own=OWN, asking=True), f'time limit of {TIMEOUT:.0f} s')

    def test_bad_lines_are_ignored(self):
        path = Path(starting_popup.talk_path(OWNER, 'say'))
        for raw in (b'not json', b'[]', b'{"words": 3, "time": 1}', b'{"words": "x"}',
                    b'{"words": "x", "buttons": ["a", "b", "c", "d"], "time": 1}'):
            path.write_bytes(raw)
            self.assertIsNone(starting_popup.read_talk(path), raw)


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
        import ctypes
        from ctypes import wintypes

        # A Windows venv can expose its launcher as sys.executable even when a different image is running.
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        get_image = kernel.GetModuleFileNameW
        get_image.argtypes = (wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD)
        get_image.restype = wintypes.DWORD
        image = ctypes.create_unicode_buffer(32768)
        length = get_image(None, image, len(image))
        self.assertTrue(0 < length < len(image), 'Could not read the current Windows process image')
        expected = Path(image.value).name.casefold()

        desktop = starting_popup.Desktop(os.getpid())
        self.assertTrue(desktop.owner_running())
        self.assertFalse(desktop.told_to_close())
        self.assertEqual(desktop.program(os.getpid()), expected)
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


class LightHeartedLines(unittest.TestCase):
    """#493: a smaller line rotates under the real step; it never replaces the step, an error or a question."""

    def test_the_shipped_lines_load_short_and_include_the_flags(self):
        lines = starting_popup.load_quips(ROOT)
        self.assertGreaterEqual(len(lines), 20)
        self.assertIn('Sending flags out for cleaning…', lines)
        self.assertTrue(all(0 < len(line) <= 80 for line in lines))

    def test_a_missing_or_broken_file_gives_no_lines(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(starting_popup.load_quips(folder), [])
            Path(folder, starting_popup.QUIPS).write_text('{"lines": [3, "", "' + 'x' * 90 + '", "Ok…"]}',
                                                           encoding='utf-8')
            self.assertEqual(starting_popup.load_quips(folder), ['Ok…'])
            Path(folder, starting_popup.QUIPS).write_text('not json', encoding='utf-8')
            self.assertEqual(starting_popup.load_quips(folder), [])

    def test_lines_rotate_every_few_seconds_while_the_window_shows(self):
        desktop, clock = FakeDesktop([[]] * 600 + [[(400, 'tribesrivals.exe', 1920, 1080)]]), Clock()
        shown = []
        desktop.show_quip = lambda line: shown.append((round(clock.now, 1), line))
        desktop.windows = lambda: [(400, 'tribesrivals.exe', 1920, 1080)] if clock.now > 11 else []
        with patch('starting_popup.load_quips', return_value=['One…', 'Two…']):
            starting_popup.run(OWNER, emit=lambda _line: None, desktop=desktop, clock=clock, sleep=clock.sleep)
        self.assertEqual([line for _, line in shown], ['One…', 'Two…', 'One…'])
        self.assertGreaterEqual(shown[0][0], starting_popup.QUIP_FIRST)
        self.assertGreaterEqual(shown[1][0] - shown[0][0], starting_popup.QUIP_EVERY - .1)

    def test_errors_and_questions_hide_the_line(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder, \
                patch('starting_popup.tempfile.gettempdir', return_value=folder), \
                patch('starting_popup.showing', return_value=True):
            path = starting_popup.talk_path(OWNER, 'say')
            starting_popup.say('Checking for updates…', owner=OWNER)
            self.assertTrue(starting_popup.read_talk(path)['quips'])
            starting_popup.say('The update failed. Starting your current release.', owner=OWNER, quips=False)
            self.assertFalse(starting_popup.read_talk(path)['quips'])
            starting_popup.say('Update now?', buttons=('Yes', 'No'), owner=OWNER)
            self.assertFalse(starting_popup.read_talk(path)['quips'])
