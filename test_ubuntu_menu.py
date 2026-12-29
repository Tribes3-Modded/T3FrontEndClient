"""The Linux Starter opens a test release in the in-game menu through Steam Proton, or says why not."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
import os
from pathlib import Path
from queue import SimpleQueue
import sys
import tempfile
from threading import Event, Thread
import time
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import Mock, patch

from release_contract import release_file
from release_installs import RECONNECT_SERVER_ENV, STARTER_PAGE_ENV, STARTER_PROFILE_ENV, starter_profile
import ubuntu_menu
from ubuntu_join_worker import serve, status

SERVER = 'a' * 64
TAG = 'test-v2026.12.11.005'


class StartupWindow(unittest.TestCase):
    def test_steam_sees_painted_window_and_question_survives_refresh(self):
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest('Tk unavailable')
        try:
            window = tk.Tk()
        except tk.TclError:
            self.skipTest('No display')
        seen = []

        def inspect_question():
            if len(window.winfo_children()) < 2:
                window.after(25, inspect_question)
                return
            label, row = window.winfo_children()
            seen.append(label.cget('text'))
            row.winfo_children()[0].invoke()

        def work(report, cancelled):
            report('Waiting for Steam')
            return report.ask('Update before launch?', ('Update now', 'Not now'))

        timers = []
        window.bind('<Destroy>', lambda event: [window.after_cancel(t) for t in timers]
                    if event.widget is window else None)
        start = Thread.start

        def check_start(thread):
            seen.append((window.winfo_viewable(), window.winfo_children()[0].cget('text')))
            timers.append(window.after(150, inspect_question))
            timers.append(window.after(3000, lambda: window.tk.call(window.protocol('WM_DELETE_WINDOW'))))
            return start(thread)

        with patch.object(tk, 'Tk', return_value=window), patch.object(Thread, 'start', check_start):
            result = ubuntu_menu.with_status_window(work, initial='Starting Phoenix Rising',
                                                    classic_button=False, tick=.01)
        self.assertEqual(result, 0)
        self.assertEqual(seen, [(1, 'Starting Phoenix Rising'), 'Update before launch?'])


class Folder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.top = Path(temporary.name)
        # The launch log's lines (START_TIME and the rest) are kept here instead of in the test output.
        import phoenix_retail_start
        self.printed = []
        for patcher in (patch.object(phoenix_retail_start, '_start_origin', None),
                        patch('builtins.print', lambda *line, **_: self.printed.append(' '.join(map(str, line))))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def request(self):
        directory = self.top / 'state' / 'joins' / uuid.uuid4().hex
        directory.mkdir(parents=True)
        return directory


class WhenTheMenuIsAsked(Folder):
    def install(self, channel='test', skip=()):
        root = self.top / 'install'
        for name in ubuntu_menu.MENU_FILES:
            if name not in skip:
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).touch()
        (root / 'RELEASE.json').write_bytes(release_file(channel, '2026.12.11.005'))
        return root

    def test_a_test_release_with_the_retail_menu_starts_in_it(self):
        self.assertTrue(ubuntu_menu.menu_release(self.install(), {}))

    def test_a_stable_release_with_the_retail_menu_starts_in_it_too(self):
        self.assertTrue(ubuntu_menu.menu_release(self.install('stable'), {}))
        (self.install('stable') / 'RetailMenu/package.json').unlink()
        self.assertFalse(ubuntu_menu.menu_release(self.install('stable', skip=('RetailMenu/package.json',)), {}))

    def test_the_classic_option_and_a_page_handoff_keep_the_classic_launcher(self):
        root = self.install()
        self.assertFalse(ubuntu_menu.menu_release(root, {ubuntu_menu.CLASSIC_ENV: '1'}))
        self.assertFalse(ubuntu_menu.menu_release(root, {STARTER_PAGE_ENV: 'maps'}))

    def test_a_release_without_the_menu_or_the_windows_python_keeps_the_classic_launcher(self):
        for missing in ('RetailMenu/package.json', 'python/pythonw.exe', 'phoenix_unreal_start.py'):
            with self.subTest(missing), tempfile.TemporaryDirectory() as other:
                self.top = Path(other)
                self.assertFalse(ubuntu_menu.menu_release(self.install(skip=(missing,)), {}))

    def test_an_earlier_steam_handoff_proves_the_launch_option_for_every_release(self):
        state = self.top / 'state'
        state.mkdir()
        self.assertFalse(ubuntu_menu.steam_proved(state))
        (state / 'compatdata').mkdir()  # made by the first handoff, in the data folder all releases share
        self.assertTrue(ubuntu_menu.steam_proved(state))

    def saved_option(self, option, *, app='2687970'):
        """Steam roots holding one account whose settings save ``option`` for ``app``."""
        config = self.top / 'Steam' / 'userdata' / '42' / 'config' / 'localconfig.vdf'
        config.parent.mkdir(parents=True)
        config.touch()
        settings = {'userlocalconfigstore': {'software': {'valve': {'steam': {'apps': {
            app: {'launchoptions': option}}}}}}}

        def read_vdf(path, *, limit, depth):
            self.assertEqual(path, config.resolve())
            self.assertGreaterEqual(limit, 16 * 1024 * 1024)  # this file is far larger than Steam's small ones
            return settings

        return [self.top / 'Steam', self.top / 'missing', self.top / 'Steam'], read_vdf

    def test_the_saved_launch_option_is_enough_without_a_first_join(self):
        handoff = "'/home/pilot/Games/Phoenix Rising/Start Community Starter.sh' --ubuntu-dispatch"
        for option, expected in ((f'/bin/sh {handoff} %command%', True),
                                 (f'PROTON_LOG=1 gamemoderun /bin/sh {handoff} %command%', True),
                                 ("/bin/sh '/old/place/Start Community Starter.sh' --ubuntu-dispatch %command%", False),
                                 ('-nosplash', False), (None, False)):
            with self.subTest(option), tempfile.TemporaryDirectory() as other:
                self.top = Path(other)
                roots, read_vdf = self.saved_option(option)
                self.assertIs(ubuntu_menu.launch_option_saved(roots, '2687970', handoff, read_vdf), expected)

    def test_another_games_option_or_an_unreadable_account_proves_nothing(self):
        handoff = "'/home/pilot/Start Community Starter.sh' --ubuntu-dispatch"
        roots, read_vdf = self.saved_option(f'/bin/sh {handoff} %command%', app='440')
        self.assertFalse(ubuntu_menu.launch_option_saved(roots, '2687970', handoff, read_vdf))

        def damaged(_path, **_limits):
            raise ValueError('Steam config is incomplete.')

        self.assertFalse(ubuntu_menu.launch_option_saved(roots, '2687970', handoff, damaged))
        self.assertFalse(ubuntu_menu.launch_option_saved([self.top / 'nowhere'], '2687970', handoff, read_vdf))

    def test_the_request_names_the_menu_and_a_valid_server_to_reconnect_to(self):
        self.assertEqual(ubuntu_menu.menu_request({}), {'role': 'menu', 'reconnect_server': None, 'opened_at': None})
        self.assertEqual(ubuntu_menu.menu_request({}, opened=12.5)['opened_at'], 12.5)
        self.assertEqual(ubuntu_menu.menu_request({RECONNECT_SERVER_ENV: SERVER})['reconnect_server'], SERVER)
        self.assertIsNone(ubuntu_menu.menu_request({RECONNECT_SERVER_ENV: '../x'})['reconnect_server'])

    def test_a_steam_snap_session_gets_the_players_own_key(self):
        from player_identity import IDENTITY_FILE, load_or_create

        native, shared = self.top / 'native', self.top / 'snap'
        native.mkdir()
        shared.mkdir()
        ubuntu_menu.share_identity(native, shared)
        seed = load_or_create(native)
        self.assertEqual(load_or_create(shared), seed)
        (shared / IDENTITY_FILE).write_text('{"format": 1, "seed": "' + '00' * 32 + '"}', encoding='utf-8')
        ubuntu_menu.share_identity(native, shared)  # the native key wins over a stray second one
        self.assertEqual(load_or_create(shared), seed)


class WaitingForTheMenu(Folder):
    def follow(self, directory, steps=(), **options):
        """Run follow() with a fake clock; each sleep applies the next step to the request folder."""
        lines, now, pending = [], [0.0], list(steps)

        def sleep(_seconds):
            now[0] += 1
            if pending:
                pending.pop(0)()

        result = ubuntu_menu.follow(directory, lines.append, clock=lambda: now[0], sleep=sleep, **options)
        return result, lines

    def test_progress_is_shown_until_the_menu_is_up_and_the_game_closing_ends_the_wait(self):
        directory = self.request()
        result, lines = self.follow(directory, (
            lambda: status(directory, 'starting', progress='Starting Steam Proton…'),
            lambda: status(directory, 'playing'),
            lambda: status(directory, 'finished')))
        self.assertEqual(result, ('closed', None))
        self.assertEqual(lines, [ubuntu_menu.WAITING, 'Starting Steam Proton…', None])

    def test_steam_never_starting_the_game_falls_back_and_withdraws_the_request(self):
        directory = self.request()
        (directory / 'request.json').write_text('{}', encoding='utf-8')
        result, _lines = self.follow(directory, wait=5)
        self.assertEqual(result, ('classic', ubuntu_menu.STEAM_SILENT))
        self.assertTrue((directory / 'cancel').exists())
        self.assertFalse((directory / 'request.json').exists())

    def test_a_failed_start_gives_its_reason_to_the_classic_launcher(self):
        directory = self.request()
        status(directory, 'failed', error=ubuntu_menu.NO_MENU)
        self.assertEqual(self.follow(directory)[0], ('classic', ubuntu_menu.NO_MENU))

    def test_asking_for_the_classic_launcher_closes_the_request_without_a_reason(self):
        directory = self.request()
        status(directory, 'starting', progress=ubuntu_menu.PREPARING)
        self.assertEqual(self.follow(directory, cancelled=lambda: True)[0], ('classic', None))
        self.assertTrue((directory / 'cancel').exists())

    def test_a_release_chosen_in_the_menu_comes_back_with_the_closed_game(self):
        directory = self.request()
        ubuntu_menu.ProtonMenu(directory, self.top).restart({'release': TAG}, reconnect_server=SERVER)
        status(directory, 'finished')
        self.assertEqual(self.follow(directory)[0],
                         ('closed', {'release': TAG, 'channel': None, 'reconnect_server': SERVER}))

    def test_a_malformed_release_choice_is_ignored(self):
        directory = self.request()
        for value in ({'release': '../../x'}, {'channel': 'nightly'}, {'release': TAG, 'channel': 'test'},
                      {'release': TAG, 'folder': '/tmp'}, [], {}):
            with self.subTest(value):
                (directory / ubuntu_menu.SWITCH_FILE).write_text(json.dumps(value), encoding='utf-8')
                self.assertIsNone(ubuntu_menu.read_switch(directory))
        (directory / ubuntu_menu.SWITCH_FILE).write_text(
            json.dumps({'channel': 'stable', 'reconnect_server': 'nope'}), encoding='utf-8')
        self.assertEqual(ubuntu_menu.read_switch(directory),
                         {'release': None, 'channel': 'stable', 'reconnect_server': None})


class SwitchingReleaseFromTheMenu(Folder):
    def releases(self):
        return SimpleNamespace(stage=Mock(return_value='staged'), switch_channel=Mock(return_value='channel'),
                               select=Mock())

    def test_a_server_release_is_installed_selected_and_reconnects_to_that_server(self):
        releases, environ, lines = self.releases(), {}, []
        folder = ubuntu_menu.apply_switch(self.top, {'release': TAG, 'channel': None, 'reconnect_server': SERVER},
                                          lines.append, releases=releases, environ=environ)
        self.assertEqual(folder, 'staged')
        self.assertEqual(releases.stage.call_args.args, (self.top, TAG))
        releases.stage.call_args.kwargs['progress'](3, 9)
        releases.select.assert_called_once_with(self.top, 'staged')
        self.assertEqual(environ, {RECONNECT_SERVER_ENV: SERVER})
        self.assertEqual(lines, [f'Preparing {TAG}…', f'Downloading {TAG}: 3 of 9 files…'])

    def test_a_channel_or_the_newest_stable_release_uses_the_channel_install(self):
        for switch, channel in (({'release': None, 'channel': 'test'}, 'test'),
                                ({'release': 'stable', 'channel': None}, 'stable')):
            with self.subTest(switch):
                releases, environ = self.releases(), {}
                ubuntu_menu.apply_switch(self.top, dict(switch, reconnect_server=None), lambda _line: None,
                                         releases=releases, environ=environ)
                self.assertEqual(releases.switch_channel.call_args.args, (self.top, channel))
                releases.stage.assert_not_called()
                releases.select.assert_called_once_with(self.top, 'channel')
                self.assertEqual(environ, {})

    def present(self, work, **_options):
        return work(lambda _line: None, lambda: False)

    def test_the_native_starter_installs_the_choice_and_exits_to_restart(self):
        directory, releases = self.request(), self.releases()
        ubuntu_menu.ProtonMenu(directory, self.top).restart({'channel': 'stable'})
        status(directory, 'finished')
        with patch.dict(os.environ):
            self.assertEqual(ubuntu_menu.run_native(self.top, directory, present=self.present, releases=releases),
                             ('closed', None))
        releases.select.assert_called_once_with(self.top, 'channel')

    def test_before_game_switch_uses_native_installer_and_guards_success_and_retry(self):
        directory = self.request()
        (self.top / 'RELEASE.json').write_bytes(release_file('test', '2026.12.11.004'))
        ubuntu_menu.ProtonMenu(directory, self.top).restart(
            {'release': TAG, 'before_game': True}, reconnect_server=SERVER)
        status(directory, 'finished')
        for error in (None, OSError('offline')):
            releases = self.releases()
            releases.stage.side_effect = error
            with self.subTest(error=error), patch.dict(os.environ):
                result = ubuntu_menu.run_native(self.top, directory, present=self.present, releases=releases)
                self.assertEqual(result[0], 'retry' if error else 'closed')
                self.assertTrue(ubuntu_menu.menu_request()['release_checked'])
                self.assertNotIn('release_checked', ubuntu_menu.menu_request())
                releases.stage.assert_called_once()
                self.assertEqual(releases.select.call_count, 0 if error else 1)
        releases = self.releases()
        self.assertEqual(ubuntu_menu.run_native(self.top, directory, present=self.present, releases=releases,
                                                wait_for_exit=Mock(side_effect=ValueError('busy'))),
                         ('classic', 'busy'))
        releases.stage.assert_not_called()
        (self.top / 'RELEASE.json').write_bytes(release_file('stable', '2026.12.11.004'))
        releases = self.releases()
        self.assertEqual(ubuntu_menu.run_native(self.top, directory, present=self.present,
                                                releases=releases)[0], 'classic')
        releases.stage.assert_not_called()

    def test_before_game_question_and_download_share_one_native_window(self):
        directory = self.request()
        (self.top / 'RELEASE.json').write_bytes(release_file('test', '2026.12.11.004'))
        for answer, expected in ((0, ('closed', None)), (1, ('retry', None))):
            ubuntu_menu.ProtonMenu(directory, self.top).restart(
                {'release': TAG, 'before_game': True}, reconnect_server=SERVER)
            status(directory, 'finished')
            windows, asked, releases = [], [], self.releases()

            def present(work, **options):
                windows.append(options)
                report = lambda _line: None
                report.ask = lambda question, buttons: asked.append((question, buttons)) or answer
                return work(report, lambda: False)

            with self.subTest(answer=answer), patch.dict(os.environ):
                self.assertEqual(ubuntu_menu.run_native(self.top, directory, present=present, releases=releases),
                                 expected)
                self.assertEqual(len(windows), 1)  # the menu wait, the question and the download: one window
                self.assertEqual(asked[0][1], ('Update now', 'Not now'))
                self.assertIn(TAG, asked[0][0])
                self.assertEqual(releases.stage.call_count, 1 if answer == 0 else 0)

    def test_a_failed_install_opens_the_classic_launcher_with_the_reason(self):
        directory, releases = self.request(), self.releases()
        releases.stage.side_effect = OSError('The download stopped.')
        ubuntu_menu.ProtonMenu(directory, self.top).restart({'release': TAG})
        status(directory, 'finished')
        self.assertEqual(ubuntu_menu.run_native(self.top, directory, present=self.present, releases=releases),
                         ('classic', f'Could not switch to {TAG}. The download stopped.'))
        releases.select.assert_not_called()

    def test_a_menu_that_just_closed_or_never_opened_installs_nothing(self):
        directory, releases = self.request(), self.releases()
        status(directory, 'failed', error='No display.')
        self.assertEqual(ubuntu_menu.run_native(self.top, directory, present=self.present, releases=releases),
                         ('classic', 'No display.'))
        status(directory, 'finished')
        self.assertEqual(ubuntu_menu.run_native(self.top, directory, present=self.present, releases=releases),
                         ('closed', None))
        releases.stage.assert_not_called()


class InsideProton(Folder):
    """The Windows Python end. Everything it calls into is the Windows menu start, replaced here."""

    def serve(self, open_menu, role='menu', **request):
        directory = self.request()
        (directory / 'claimed.json').write_text(json.dumps(dict(request, role=role)), encoding='utf-8')
        self.game, self.workspace = self.top / 'Steam' / 'TRIBES 3', self.top / 'state' / 'game-files'
        start = SimpleNamespace(close_starter_after_menu=open_menu)
        with (patch.dict(sys.modules, phoenix_unreal_start=start),
              patch.dict(os.environ, {'LOCALAPPDATA': str(self.top / 'prefix')})):
            code = serve(directory, self.top / 'package', self.game, self.workspace, None)
        return code, json.loads((directory / 'status.json').read_bytes()), directory

    def test_proton_hands_prelaunch_install_to_native_and_suppresses_only_next_offer(self):
        from release_installs import SKIP_RELEASE_ENV

        def before(root, *, host, prelaunch_switch):
            prelaunch_switch(SimpleNamespace(tag=TAG, server=SERVER))
            return True

        code, outcome, directory = self.serve(before)
        self.assertEqual((code, outcome['status']), (0, 'finished'))
        self.assertEqual(ubuntu_menu.read_switch(directory),
                         dict(release=TAG, channel=None, reconnect_server=SERVER, before_game=True))

        def after(root, *, host, prelaunch_switch):
            self.assertEqual(os.environ.get(SKIP_RELEASE_ENV), '1')
            return True

        self.assertEqual(self.serve(after, release_checked=True)[0], 0)

    def test_the_windows_menu_start_runs_with_the_native_profile_and_steams_game(self):
        import startup_paths
        seen = {}

        def open_menu(root, *, host, prelaunch_switch):
            seen.update(root=root, host=host, profile=starter_profile(),
                        options=startup_paths.installation_options(), server=os.environ[RECONNECT_SERVER_ENV])
            return True

        original = startup_paths.installation_options
        code, outcome, directory = self.serve(open_menu, reconnect_server=SERVER)
        self.assertEqual((code, outcome['status'], outcome['error']), (0, 'finished', None))
        self.assertEqual(seen['root'], self.top / 'package')
        self.assertEqual(seen['profile'], directory.parent.parent)  # the key the classic launcher uses
        self.assertEqual(seen['options'], (str(self.game), self.workspace.resolve()))
        self.assertEqual(seen['server'], SERVER)
        self.assertEqual(seen['host'].__self__.directory, directory)
        self.assertIs(startup_paths.installation_options, original)

    def test_the_request_and_the_menu_on_screen_are_timed_in_the_launch_log(self):
        lines = self.printed

        def open_menu(_root, *, host, prelaunch_switch):
            artifact = self.top / 'run'
            (artifact / 'native').mkdir(parents=True)
            (artifact / 'panel-page.txt').write_text('home\n', encoding='ascii')
            done = Event()
            watcher = Thread(target=host.__self__.watch, args=(artifact, done))
            watcher.start()
            deadline = time.monotonic() + 10
            while not any('menu-on-screen' in line for line in lines) and time.monotonic() < deadline:
                time.sleep(.05)
            done.set()
            watcher.join()
            return True

        code, outcome, _ = self.serve(open_menu, opened_at=time.time() - 30)
        self.assertEqual((code, outcome['status']), (0, 'finished'))
        stages = [line.split('|')[1] for line in lines if line.startswith('START_TIME|')]
        self.assertEqual(stages, ['starter-opened', 'proton-request-read', 'menu-on-screen'])

    def test_each_start_step_shows_in_the_native_window(self):
        # #493: the Linux splash says what the Windows menu start is doing, not one fixed line.
        seen = []

        def open_menu(_root, *, host, prelaunch_switch):
            from phoenix_retail_start import tell
            tell('Checking for updates…')
            seen.append(ubuntu_menu.read_status(host.__self__.directory)['progress'])
            tell('Preparing the game files', 128, 341)
            seen.append(ubuntu_menu.read_status(host.__self__.directory)['progress'])
            return True

        code, outcome, _ = self.serve(open_menu)
        self.assertEqual((code, outcome['status']), (0, 'finished'))
        self.assertEqual(seen, ['Checking for updates…', 'Preparing the game files: 128 of 341'])
        import phoenix_retail_start
        self.assertIsNone(phoenix_retail_start._teller)  # the next start speaks for itself again

    def test_a_time_that_cannot_be_written_never_stops_the_menu(self):
        with (patch('phoenix_retail_start.start_mark', side_effect=OSError('log is full')),
              patch('traceback.print_exc')):
            code, outcome, _ = self.serve(lambda _root, *, host, prelaunch_switch: True)
        self.assertEqual((code, outcome['status']), (0, 'finished'))

    def test_a_menu_that_cannot_start_reports_why(self):
        def broken(_root, *, host, prelaunch_switch):
            raise OSError('The retail menu install is incomplete.')

        with patch('traceback.print_exc'):
            code, outcome, _ = self.serve(broken)
        self.assertEqual((code, outcome['status']), (1, 'failed'))
        self.assertEqual(outcome['error'], 'The retail menu install is incomplete.')
        code, outcome, _ = self.serve(lambda _root, *, host, prelaunch_switch: False)
        self.assertEqual((code, outcome['error']), (1, ubuntu_menu.NOT_A_MENU_RELEASE))

    def test_a_request_withdrawn_before_proton_started_opens_nothing(self):
        directory = self.request()
        (directory / 'claimed.json').write_text('{"role": "menu"}', encoding='utf-8')
        (directory / 'cancel').touch()
        self.assertEqual(serve(directory, self.top, self.top, self.top, None), 0)
        self.assertEqual(json.loads((directory / 'status.json').read_bytes())['status'], 'stopped')

    def host(self, panels, **options):
        directory = self.request()
        artifact = self.top / 'run'
        artifact.mkdir()
        menu = ubuntu_menu.ProtonMenu(directory, self.top, panels=panels, **options)
        return menu, directory, artifact

    def wait(self, ready):
        deadline = time.monotonic() + 10
        while not ready():
            self.assertLess(time.monotonic(), deadline, 'The menu watch did not react.')
            time.sleep(.02)

    def test_the_native_starter_hears_when_the_menu_is_on_screen(self):
        def panels(_run, _command, _root, _environment, artifact, *, releases, retail_session):
            self.assertIs(releases, menu)
            self.assertEqual(retail_session, 'session')
            (artifact / 'panel-page.txt').write_bytes(b'home\n')
            self.wait(lambda: (ubuntu_menu.read_status(directory) or {}).get('status') == 'playing')
            return {'status': 'terminal', 'exit_code': 0}

        menu, directory, artifact = self.host(panels)
        result = menu.host(None, ['game.exe'], self.top, {}, artifact, retail_session='session')
        self.assertEqual(result, {'status': 'terminal', 'exit_code': 0})
        self.assertIsNone(menu.reason)

    def closes_the_game(self, menu, artifact):
        from phoenix_retail_start import CANCEL

        self.wait((artifact / CANCEL).is_file)
        order = json.loads((artifact / CANCEL).read_bytes())
        self.assertEqual(order, {'cancel': True, 'reason': menu.reason})
        raise OSError('The retail Phoenix home exited with code 130.')

    def test_a_game_whose_menu_never_draws_is_closed_with_a_plain_reason(self):
        def panels(_run, _command, _root, _environment, artifact, **_options):
            (artifact / 'native').mkdir()
            (artifact / 'native' / 'execution.json').write_text('{"pid": 1}', encoding='utf-8')
            self.closes_the_game(menu, artifact)

        menu, directory, artifact = self.host(panels, wait=0)
        with self.assertRaises(OSError):
            menu.host(None, ['game.exe'], self.top, {}, artifact)
        self.assertEqual(menu.reason, ubuntu_menu.NO_MENU)

    def test_the_native_starter_can_close_a_game_that_is_still_starting(self):
        def panels(_run, _command, _root, _environment, artifact, **_options):
            self.closes_the_game(menu, artifact)

        menu, directory, artifact = self.host(panels)
        (directory / 'cancel').touch()
        with self.assertRaises(OSError):
            menu.host(None, ['game.exe'], self.top, {}, artifact)
        self.assertEqual(menu.reason, ubuntu_menu.CLOSED_BY_STARTER)

    def test_the_watch_reason_replaces_the_exit_code_message(self):
        def open_menu(_root, *, host, prelaunch_switch):
            host.__self__.reason = ubuntu_menu.NO_MENU
            raise OSError('The retail Phoenix home exited with code 130.')

        with patch('traceback.print_exc'):
            _code, outcome, _ = self.serve(open_menu)
        self.assertEqual(outcome['error'], ubuntu_menu.NO_MENU)


class StartTimes(Folder):
    """Each stage of a menu start is timed in the launch log, the Linux Starter's own stages included."""

    def setUp(self):
        super().setUp()
        import phoenix_retail_start
        self.start = phoenix_retail_start
        self.lines = []

    def mark(self, stage, at, **options):
        self.start.start_mark(stage, clock=lambda: at, emit=self.lines.append, **options)

    def test_the_starters_times_are_written_first_and_every_stage_counts_from_the_earliest(self):
        handed = ubuntu_menu.handoff_times(1000.5, 1012.25, 1015.0)
        self.assertEqual(handed, 'asked-steam=1000.500;steam-handed-over=1012.250;proton-paths-ready=1015.000')
        with patch.dict(os.environ, {self.start_times_env(): handed + ';windows-python=1021.000'}):
            self.mark('proton-request-read', 1024.0, earlier=(('starter-opened', 998.0),))
            self.mark('game-files-staged', 1090.125)
        self.assertEqual([line.split('|')[1] for line in self.lines],
                         ['starter-opened', 'asked-steam', 'steam-handed-over', 'proton-paths-ready',
                          'windows-python', 'proton-request-read', 'game-files-staged'])
        self.assertEqual([line.split('|')[3] for line in self.lines],
                         ['0.000', '2.500', '14.250', '17.000', '23.000', '26.000', '92.125'])
        self.assertEqual(self.lines[0], 'START_TIME|starter-opened|1970-01-01T00:16:38.000+00:00|0.000')

    @staticmethod
    def start_times_env():
        from release_installs import START_TIMES_ENV
        return START_TIMES_ENV

    def test_a_windows_start_counts_from_its_own_first_stage(self):
        with patch.dict(os.environ):
            os.environ.pop(self.start_times_env(), None)
            self.mark('menu-start', 500.0)
            self.mark('game-starting', 503.5)
        self.assertEqual([line.split('|')[1::2] for line in self.lines],
                         [['menu-start', '0.000'], ['game-starting', '3.500']])

    def test_times_that_are_not_times_are_left_out(self):
        handed = 'asked-steam=soon;Bad Name=5;;steam-handed-over=100040;proton-paths-ready=100060;windows-python=7'
        with patch.dict(os.environ, {self.start_times_env(): handed}):
            # not a number, not a stage name, after this moment, and from long before this start
            self.mark('menu-start', 100050.0, earlier=(('starter-opened', None), ('asked-steam', True)))
        self.assertEqual([line.split('|')[1] for line in self.lines], ['steam-handed-over', 'menu-start'])

    def test_the_borderless_switch_asks_for_a_window_the_size_of_the_screen(self):
        said = []
        emit = lambda line, **_: said.append(line)
        commands = self.start.window_commands
        self.assertEqual(commands({}, size=lambda: (1920, 1080), emit=emit), '')  # the default is unchanged
        self.assertEqual(commands({'PHOENIX_MENU_BORDERLESS': '0'}, size=lambda: (1920, 1080), emit=emit), '')
        self.assertEqual(said, [])
        on = {'PHOENIX_MENU_BORDERLESS': '1'}
        self.assertEqual(commands(on, size=lambda: (2560, 1440), emit=emit), ',r.SetRes 2560x1440wf')
        self.assertEqual(said, ['Menu window: borderless 2560x1440 (PHOENIX_MENU_BORDERLESS=1).'])
        self.assertEqual(commands(on, size=lambda: (0, 0), emit=emit), '')  # no screen size: leave the start alone

        def unknown():
            raise OSError('no display')

        self.assertEqual(commands(on, size=unknown, emit=emit), '')

    def test_a_log_that_cannot_be_written_never_stops_the_start(self):
        def full(_line):
            raise OSError('No space left on device')

        self.start.start_mark('menu-start', emit=full)

    def test_the_starter_reads_when_it_began_from_linux(self):
        proc = self.top / 'proc'
        (proc / 'self').mkdir(parents=True)
        fields = ['S'] + ['0'] * 18 + ['25000']  # field 22, the start in clock ticks since boot
        (proc / 'self/stat').write_text('4242 (python3 (x)) ' + ' '.join(fields) + ' 0 0\n', encoding='ascii')
        (proc / 'uptime').write_text('300.00 900.00\n', encoding='ascii')
        with patch('os.sysconf', return_value=100, create=True):
            self.assertEqual(ubuntu_menu.process_started(proc=proc, clock=lambda: 10000.0), 9950.0)
        self.assertIsNone(ubuntu_menu.process_started(proc=self.top / 'missing'))

    def test_a_menu_closed_while_open_is_not_called_a_failed_start(self):
        log = Path('/state/linux-launches/1/bridge.log')
        self.assertEqual(ubuntu_menu.early_exit('menu', 'playing', 0, log),
                         f'The game was closed while the menu was open. Log: {log}')
        for role, last in (('menu', 'starting'), ('player', 'playing'), (None, 'playing')):
            self.assertEqual(ubuntu_menu.early_exit(role, last, 0, log),
                             f'Proton exited with code 0 before reporting game status. Log: {log}')


class StarterDesktopInsideProton(Folder):
    """The shared Starter desktop asks the Linux Starter for releases instead of the Windows installer."""

    def desktop(self, embedded):
        from desktop_launcher import Desktop

        desktop = SimpleNamespace(embedded=embedded)
        desktop.native_releases = lambda: Desktop.native_releases(desktop)
        return Desktop, desktop

    def test_a_release_switch_is_handed_to_the_native_starter(self):
        menu = ubuntu_menu.ProtonMenu(self.request(), self.top)
        Desktop, desktop = self.desktop(SimpleNamespace(releases=menu))
        self.assertEqual(Desktop.install_server_release(desktop, TAG, None), {'release': TAG})
        self.assertEqual(Desktop.install_release_channel(desktop, 'stable', None), {'channel': 'stable'})
        with patch.dict(sys.modules, linux_release=SimpleNamespace(versions_text=lambda root: f'Beta {TAG}')):
            self.assertEqual(Desktop.installed_release_versions(desktop), f'Beta {TAG}')

    def test_windows_keeps_its_own_installer(self):
        for embedded in (False, SimpleNamespace(releases=None)):
            Desktop, desktop = self.desktop(embedded)
            with patch('release_installs.switch_release', return_value='folder') as switch:
                self.assertEqual(Desktop.install_server_release(desktop, TAG, None), 'folder')
            switch.assert_called_once()

    def test_linux_same_channel_check_only_restarts_after_confirming_a_new_release(self):
        menu = ubuntu_menu.ProtonMenu(self.request(), self.top)
        Desktop, desktop = self.desktop(SimpleNamespace(releases=menu))
        desktop.room = None
        desktop.controls_busy = desktop.closing = False
        desktop.game_status = 'idle'
        desktop.run_async = Mock(return_value=True)
        desktop.start_release_switch = Mock(return_value=True)
        desktop.install_server_release = lambda tag, report: Desktop.install_server_release(desktop, tag, report)
        settings = Mock()
        notice = Mock()

        with (patch('linux_release.available_update') as update,
              patch('desktop_launcher.ask_yes_no') as ask):
            Desktop.check_linux_release_update(desktop, menu.package, settings, notice)
            check, checked = desktop.run_async.call_args.args
            update.return_value = None
            checked(check())
            notice.set.assert_called_with('Your Linux Starter is up to date on this channel.')
            update.side_effect = OSError('offline')
            checked(check())
            notice.set.assert_called_with('Could not check for Linux Starter updates. offline')
            ask.assert_not_called()

            update.side_effect = None
            update.return_value = TAG
            ask.return_value = False
            checked(check())
            desktop.start_release_switch.assert_not_called()
            settings.destroy.assert_not_called()
            ask.return_value = True
            checked(check())
            offered_tag, install = desktop.start_release_switch.call_args.args
            self.assertEqual(offered_tag, TAG)
            self.assertEqual(install(None), {'release': TAG})
            settings.destroy.assert_called_once()

    def panels(self, releases):
        import phoenix_menu_panels

        choice = {'release': TAG}

        class Window:
            def __init__(self, request, _stopped, _suits):
                self.status_file = request.with_name('panel-status.txt')
                self.restart = (choice, SERVER)
                self.moves = SimpleQueue()
                self.positioner = Thread(target=self.moves.get)

        artifact = self.top / 'run'
        artifact.mkdir()
        with (patch.object(phoenix_menu_panels, 'PanelWindow', Window),
              patch('release_installs.launch_install') as windows):
            result = phoenix_menu_panels.run_fullscreen_panels(
                lambda *_args: {'status': 'terminal', 'exit_code': 0}, ['game.exe'], self.top, {}, artifact,
                menu_workdir=self.top, releases=releases)
        self.assertEqual(result['exit_code'], 0)
        return choice, windows

    def test_the_closed_game_tells_the_native_starter_which_release_to_start(self):
        directory = self.request()
        _choice, windows = self.panels(ubuntu_menu.ProtonMenu(directory, self.top))
        windows.assert_not_called()
        self.assertEqual(ubuntu_menu.read_switch(directory),
                         {'release': TAG, 'channel': None, 'reconnect_server': SERVER})

    def test_windows_still_starts_the_release_itself(self):
        choice, windows = self.panels(None)
        windows.assert_called_once_with(choice, reconnect_server=SERVER)


class StarterProfile(unittest.TestCase):
    def test_the_linux_starter_names_its_native_profile(self):
        with tempfile.TemporaryDirectory() as temporary:
            native = Path(temporary) / 'ClanWarsUbuntuStarter'
            with patch.dict(os.environ, {'LOCALAPPDATA': temporary}):
                os.environ.pop(STARTER_PROFILE_ENV, None)
                self.assertEqual(starter_profile(), Path(temporary) / 'Tribes3DirectStarter')
                os.environ[STARTER_PROFILE_ENV] = str(native)
                self.assertEqual(starter_profile(), native)
                os.environ[STARTER_PROFILE_ENV] = 'relative'
                self.assertEqual(starter_profile(), Path(temporary) / 'Tribes3DirectStarter')


@unittest.skipUnless(sys.platform == 'linux', 'Uses the Linux Starter')
class NativeStarter(Folder):
    def open(self, *, release=True, proved=True, option=None, active=None, steam='/usr/bin/steam', fail=False, cancel=False):
        import ubuntu_starter

        state = self.top / 'state'
        state.mkdir(mode=0o700)
        if proved:
            (state / 'compatdata').mkdir()
        config = self.top / 'Steam' / 'userdata' / '42' / 'config' / 'localconfig.vdf'
        config.parent.mkdir(parents=True)
        if option is not None:  # as Steam writes it, among an account's other settings
            escaped = option.replace('\\', '\\\\').replace('"', '\\"')
            config.write_text('"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n'
                              '\t\t\t{\n\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t\t"' + ubuntu_starter.APP_ID
                              + '"\n\t\t\t\t\t{\n\t\t\t\t\t\t"LastPlayed"\t\t"1765400000"\n'
                              '\t\t\t\t\t\t"LaunchOptions"\t\t"' + escaped + '"\n\t\t\t\t\t}\n\t\t\t\t}\n'
                              '\t\t\t}\n\t\t}\n\t}\n\t"friends"\n\t{\n\t\t"PersonaName"\t\t"Pilot"\n\t}\n}\n',
                              encoding='utf-8')
        events = []
        def start(*args, **kwargs):
            events.append('steam')
            if fail:
                raise OSError('Steam unavailable')

        def show(work, *, initial):
            self.assertIn('Phoenix Rising', initial)
            events.append('window')
            return work(Mock(), lambda: cancel)

        launch, run = Mock(side_effect=start), Mock(side_effect=show)
        with (patch.object(ubuntu_menu, 'menu_release', return_value=release),
              patch.object(ubuntu_starter, 'steam_config_roots', return_value=[self.top / 'Steam']),
              patch('linux_release.active_folder', return_value=active or ubuntu_starter.ROOT),
              patch.object(ubuntu_starter.shutil, 'which', return_value=steam)):
            with patch.object(ubuntu_menu, 'follow', return_value=('closed', None)):
                result = ubuntu_starter.open_menu(state, launch=launch, present=run)
        if launch.called:
            self.assertEqual(events, ['window', 'steam'])
        return result, state, launch, run

    def test_steam_is_handed_one_private_menu_request(self):
        import ubuntu_starter

        with patch.object(ubuntu_menu, 'process_started', return_value=1234.5):
            result, state, launch, run = self.open()
        self.assertEqual(result, ('closed', None))
        (request,) = (state / 'joins').iterdir()
        self.assertEqual(json.loads((request / 'request.json').read_bytes()),
                         {'role': 'menu', 'reconnect_server': None, 'opened_at': 1234.5})
        self.assertEqual((request / 'request.json').stat().st_mode & 0o777, 0o600)
        self.assertEqual(launch.call_args.args[0],
                         ['/usr/bin/steam', '-applaunch', ubuntu_starter.APP_ID, ubuntu_starter.MARKER + request.name])
        run.assert_called_once()

    def test_cancel_before_dispatch_never_starts_steam(self):
        result, state, launch, _ = self.open(cancel=True)
        self.assertEqual(result, ('classic', None))
        launch.assert_not_called()
        self.assertFalse(list((state / 'joins').glob('*/request.json')))

    def test_failed_dispatch_withdraws_request_and_returns_reason(self):
        result, state, launch, _ = self.open(fail=True)
        self.assertEqual(result[0], 'classic')
        self.assertIn('Steam unavailable', result[1])
        launch.assert_called_once()
        self.assertFalse(list((state / 'joins').iterdir()))

    def test_the_launch_option_saved_in_steam_opens_the_menu_before_any_game_was_joined(self):
        import ubuntu_starter

        with patch.object(ubuntu_starter, 'ROOT', Path("/home/pilot/Games/Phoenix's Rising")):
            option = 'PROTON_LOG=1 ' + ubuntu_starter.steam_option()
        with patch.object(ubuntu_starter, 'ROOT', Path("/home/pilot/Games/Phoenix's Rising")):
            result, state, launch, run = self.open(proved=False, option=option, active=Path(
                "/home/pilot/Games/Phoenix's Rising"))
        self.assertEqual(result, ('closed', None))
        launch.assert_called_once()
        self.assertEqual(len(list((state / 'joins').iterdir())), 1)

    def test_a_release_without_the_menu_never_contacts_steam(self):
        result, _state, launch, run = self.open(release=False)
        self.assertIsNone(result)
        launch.assert_not_called()
        run.assert_not_called()

    def test_the_classic_launcher_opens_with_a_reason_when_steam_cannot_be_asked(self):
        for options, reason in (({'steam': None}, ubuntu_menu.NO_STEAM),
                                ({'proved': False}, ubuntu_menu.SETUP_FIRST),
                                ({'proved': False, 'option': '-nosplash'}, ubuntu_menu.SETUP_FIRST),
                                ({'active': Path('/another/release')}, ubuntu_menu.NOT_SAVED_RELEASE)):
            with self.subTest(reason), tempfile.TemporaryDirectory() as other:
                self.top = Path(other)
                result, _state, launch, _run = self.open(**options)
                self.assertEqual(result, ('classic', reason))
                launch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
