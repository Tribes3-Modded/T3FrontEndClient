"""The desktop shortcut offer: once per player (#1100), Windows .lnk files with the v3 icon (#166).

A base Starter that understands --channel gets two: Stable and Test (#154)."""
import hidden_windows  # noqa: F401  Keep Starter launch tests off the visible desktop.
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import starter_shortcut as sc
from release_contract import release_file


class StarterShortcut(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        top = Path(self.temp.name).resolve()
        self.root, self.profile, self.desktop = top / 'Phoenix' / 'Client Files', top / 'profile', top / 'Desktop'
        (self.root / 'python').mkdir(parents=True)
        (self.root / sc.ICON).parent.mkdir(parents=True)
        (self.root / 'python' / 'pythonw.exe').write_bytes(b'python')
        (self.root / sc.ICON).write_bytes(b'icon')
        (self.root / 'RELEASE.json').write_bytes(release_file('test', '2026.11.30.005'))
        self.desktop.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    @mock.patch.object(sc.os, 'name', 'nt')
    def test_offered_once_per_release_install(self):
        self.assertTrue(sc.should_offer(self.root, self.profile, self.desktop))
        sc.remember(self.root, self.profile, False)
        self.assertFalse(sc.should_offer(self.root, self.profile, self.desktop))  # "No" is remembered

    @mock.patch.object(sc.os, 'name', 'nt')
    def test_an_answer_from_any_folder_counts(self):
        """Guard for shortcut-asked-once: a player who answered in one install is not asked in another (a test kit)."""
        other = self.root.parent.parent / 'Kit' / 'Client Files'
        (other / 'python').mkdir(parents=True)
        (other / 'RELEASE.json').write_bytes(release_file('test', '2026.12.31.901'))
        sc.remember(other, self.profile, True)
        self.assertFalse(sc.should_offer(self.root, self.profile, self.desktop))

    @mock.patch.object(sc.os, 'name', 'nt')
    def test_answers_saved_before_the_change_are_kept(self):
        """Guard for shortcut-asked-once: an answer file from an earlier Starter, under any key, stops the question."""
        self.profile.mkdir()
        (self.profile / sc.ANSWERS).write_text('{"d:\\\\old\\\\client files": false}', encoding='utf-8')
        self.assertFalse(sc.should_offer(self.root, self.profile, self.desktop))
        (self.profile / sc.ANSWERS).write_text('{not json', encoding='utf-8')  # unreadable: asked once more
        self.assertTrue(sc.should_offer(self.root, self.profile, self.desktop))

    @mock.patch.object(sc.os, 'name', 'nt')
    def test_not_offered_for_older_packages_release_copies_or_an_existing_shortcut(self):
        (self.desktop / sc.NAME).write_bytes(b'lnk')
        self.assertFalse(sc.should_offer(self.root, self.profile, self.desktop))
        (self.desktop / sc.NAME).unlink()
        copy = self.root.parent / 'releases' / 'test-v2026.11.30.005'
        copy.mkdir(parents=True)
        (copy / 'RELEASE.json').write_bytes(release_file('test', '2026.11.30.005'))
        self.assertFalse(sc.should_offer(copy, self.profile, self.desktop))
        (self.root / 'RELEASE.json').unlink()
        self.assertFalse(sc.should_offer(self.root, self.profile, self.desktop))

    @unittest.skipUnless(os.name == 'nt', 'Explorer folder icons are Windows-only')
    def test_install_folder_icon_is_relative_and_idempotent(self):
        (self.root / sc.FOLDER_ICON).write_bytes(b'folder icon')
        self.assertTrue(sc.apply_install_folder_icon(self.root))
        ini = self.root / 'desktop.ini'
        contents = ini.read_text(encoding='utf-16')
        self.assertIn('IconResource=branding\\icons\\phoenix_rising_folder_v3.ico,0', contents)
        ini_attrs = ini.stat().st_file_attributes
        self.assertTrue(ini_attrs & stat.FILE_ATTRIBUTE_HIDDEN)
        self.assertTrue(ini_attrs & stat.FILE_ATTRIBUTE_SYSTEM)
        self.assertTrue(self.root.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)
        last_write = ini.stat().st_mtime_ns
        self.assertTrue(sc.apply_install_folder_icon(self.root))
        self.assertEqual(ini.stat().st_mtime_ns, last_write)
        self.assertFalse((self.root.parent / 'desktop.ini').exists())

    @unittest.skipUnless(os.name == 'nt', 'Explorer folder icons are Windows-only')
    def test_install_folder_icon_preserves_player_configuration(self):
        (self.root / sc.FOLDER_ICON).write_bytes(b'folder icon')
        ini = self.root / 'desktop.ini'
        ini.write_bytes(b'user customization')
        self.assertFalse(sc.apply_install_folder_icon(self.root))
        self.assertEqual(ini.read_bytes(), b'user customization')
        self.assertFalse(self.root.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY)

    def test_shortcut_starts_this_installs_python_with_the_v3_icon(self):
        calls = []

        def run(args, env, **kw):
            calls.append((args, env))
            Path(env['T3_LINK']).write_bytes(b'lnk')
            return mock.Mock(returncode=0, stderr='')

        link = sc.create(self.root, self.desktop, run=run)
        self.assertEqual(link, self.desktop / 'Phoenix Rising.lnk')
        args, env = calls[0]
        self.assertEqual(args[:2], ['powershell', '-NoProfile'])
        self.assertEqual(env['T3_TARGET'], str(self.root / 'python' / 'pythonw.exe'))
        self.assertEqual(env['T3_ARGUMENTS'], f'-B "{self.root / "clan_wars_windows.pyw"}"')
        self.assertEqual(env['T3_ICON'], str(self.root / sc.ICON))
        self.assertNotIn(str(self.root), args[-1])  # paths travel as variables, never inside the script

    def test_a_failed_shortcut_is_reported(self):
        with self.assertRaises(OSError):
            sc.create(self.root, self.desktop, run=lambda *a, **k: mock.Mock(returncode=1, stderr='denied'))


class StableAndTestShortcuts(StarterShortcut):
    """One install, two shortcuts: "Phoenix Rising" on Stable and "Phoenix Rising (Test)" on Beta."""

    def setUp(self):
        super().setUp()
        (self.root / sc.ENTRY).write_text('from release_channel import channel_argument, prefer\n', encoding='utf-8')

    def run_powershell(self, calls):
        def run(args, env, **kw):
            calls.append(env)
            Path(env['T3_LINK']).write_bytes(b'lnk')
            return mock.Mock(returncode=0, stderr='')
        return run

    @unittest.skipUnless(os.name == 'nt', 'Windows Start menu shortcuts')
    def test_start_menu_shortcuts_use_the_base_install_and_approved_icon(self):
        runtime = self.root.parent / 'releases' / 'test-v2026.11.30.006'
        runtime.mkdir(parents=True)
        (runtime / 'RELEASE.json').write_bytes(release_file('test', '2026.11.30.006'))
        programs = self.desktop.parent / 'Redirected Programs'
        calls = []
        links = sc.create_start_menu_shortcuts(runtime, programs=programs, run=self.run_powershell(calls))
        self.assertEqual(links, [programs / 'Phoenix Rising' / sc.SHORTCUTS[channel]
                                 for channel in ('stable', 'test')])
        self.assertEqual([env['T3_ARGUMENTS'] for env in calls],
                         [f'-B "{self.root / sc.ENTRY}" --channel {channel}' for channel in ('stable', 'test')])
        self.assertEqual({env['T3_ICON'] for env in calls}, {str(self.root / sc.ICON)})
        self.assertEqual(list(self.desktop.iterdir()), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows Start menu shortcuts')
    def test_start_menu_reports_a_shell_timeout_for_retry(self):
        programs = self.desktop.parent / 'Programs'
        timed_out = mock.Mock(side_effect=sc.subprocess.TimeoutExpired('powershell', 30))
        with self.assertRaisesRegex(OSError, 'did not finish creating the Start menu shortcuts'):
            sc.create_start_menu_shortcuts(self.root, programs=programs, run=timed_out)

    def test_both_shortcuts_start_the_base_install_on_their_own_channel(self):
        calls = []
        links = sc.create_all(self.root, self.desktop, run=self.run_powershell(calls))
        self.assertEqual(links, [self.desktop / 'Phoenix Rising.lnk', self.desktop / 'Phoenix Rising (Test).lnk'])
        entry = self.root / 'clan_wars_windows.pyw'
        self.assertEqual([env['T3_ARGUMENTS'] for env in calls],
                         [f'-B "{entry}" --channel stable', f'-B "{entry}" --channel test'])
        self.assertEqual({env['T3_TARGET'] for env in calls}, {str(self.root / 'python' / 'pythonw.exe')})
        self.assertEqual({env['T3_ICON'] for env in calls}, {str(self.root / sc.ICON)})
        self.assertIn('test servers', calls[1]['T3_DESCRIPTION'])

    def test_a_release_makes_shortcuts_that_point_at_the_base_install(self):
        copy = self.root.parent / 'releases' / 'test-v2026.12.04.011'
        copy.mkdir(parents=True)
        (copy / 'RELEASE.json').write_bytes(release_file('test', '2026.12.04.011'))
        (copy / sc.ENTRY).write_text('', encoding='utf-8')
        calls = []
        sc.create_all(copy, self.desktop, run=self.run_powershell(calls))
        self.assertTrue(all(env['T3_FOLDER'] == str(self.root) for env in calls))

    @mock.patch.object(sc.os, 'name', 'nt')
    def test_offered_while_either_shortcut_is_missing_and_once_per_install(self):
        (self.desktop / sc.NAME).write_bytes(b'lnk')  # the single shortcut from before
        self.assertTrue(sc.should_offer(self.root, self.profile, self.desktop))
        (self.desktop / sc.SHORTCUTS['test']).write_bytes(b'lnk')
        self.assertFalse(sc.should_offer(self.root, self.profile, self.desktop))
        (self.desktop / sc.SHORTCUTS['test']).unlink()
        sc.remember(self.root, self.profile, False)
        self.assertFalse(sc.should_offer(self.root, self.profile, self.desktop))

    @mock.patch.object(sc.os, 'name', 'nt')
    def test_an_earlier_no_to_the_single_shortcut_is_not_asked_again(self):
        # Replaced by shortcut-asked-once (#1100): the pair was offered once more after a base update; now any answer
        # counts, and Settings' shortcut buttons make the pair later.
        (self.root / sc.ENTRY).write_text('', encoding='utf-8')  # an older base: one shortcut
        sc.remember(self.root, self.profile, False)
        self.assertEqual(sc.channels(self.root), (None,))
        (self.root / sc.ENTRY).write_text('channel_argument', encoding='utf-8')
        self.assertEqual(sc.channels(self.root), ('stable', 'test'))
        self.assertFalse(sc.should_offer(self.root, self.profile, self.desktop))

    def test_not_offered_for_older_packages_release_copies_or_an_existing_shortcut(self):
        pass  # replaced above: a base that understands --channel is offered from its releases too

    def test_an_invalid_channel_is_refused(self):
        with self.assertRaises(ValueError):
            sc.create(self.root, self.desktop, channel='beta', run=self.run_powershell([]))


if __name__ == '__main__':
    unittest.main()


class RankedShortcutTests(unittest.TestCase):
    def test_ranked_shortcut_requires_complete_link(self):
        from starter_shortcut import start_ranked
        with mock.patch.object(sc, 'ranked_command'), mock.patch.dict(os.environ), \
                mock.patch('os.chdir'), mock.patch('runpy.run_path') as run:
            for suffix in ('?other', '/path', '#more'):
                with self.assertRaises(ValueError):
                    start_ranked(Path.cwd(), ['--discord-ranked', 'phoenixranked://open/' + 'c' * 48 + suffix])
            run.assert_not_called()

    def test_fixed_command_and_ranked_handoff(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from starter_shortcut import ranked_command, start_ranked, ENTRY
        from release_installs import STARTER_PAGE_ENV, RECONNECT_SERVER_ENV

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'Starter Test'
            (root / 'python').mkdir(parents=True)
            for name in ('python/pythonw.exe', ENTRY, 'starter_shortcut.py'):
                (root / name).touch()
            server = 'a' * 64
            command = ranked_command(root, server)
            self.assertTrue(command.endswith(' "%1"'))
            self.assertIn('--discord-ranked ' + server, command)
            with patch.dict(os.environ), patch('os.chdir'), patch('runpy.run_path') as run:
                with self.assertRaises(ValueError):
                    start_ranked(root, ['--discord-ranked', 'https://invalid.example'])
                run.assert_not_called()
                with self.assertRaises(ValueError):
                    start_ranked(root, ['--discord-ranked', server, 'phoenixranked://open/bad'])
                start_ranked(root, ['--discord-ranked', server, 'phoenixranked://open/' + 'b' * 48])
                self.assertEqual(os.environ['PHOENIX_RANKED_INVITE'], 'b' * 48)
                self.assertEqual(os.environ[STARTER_PAGE_ENV], 'ranked')
                self.assertEqual(os.environ[RECONNECT_SERVER_ENV], server)
                run.assert_called_once_with(str(root / ENTRY), run_name='__main__')


class QuestionAtStartTest(unittest.TestCase):
    def test_a_start_into_a_match_is_never_asked(self):
        """Guard for shortcut-asked-once: Local Play start options, a lobby to reopen and a ranked link skip it."""
        source = (Path(__file__).resolve().parent / 'experimental/direct-hosting/src/direct_client.py').read_text(
            encoding='utf-8')
        asked = source.index('gui.schedule_ui(1500, gui.offer_desktop_shortcut)')
        condition = source.rindex('\n', 0, source.rindex('if ', 0, asked))
        self.assertIn('if embedded is None and local_request is None and action is None and not ranked_invite:',
                      source[condition:asked])
        self.assertLess(source.index("local_request = window_state.pop('local_play', None)"), asked)
        self.assertLess(source.index("ranked_invite = bool(os.environ.get('PHOENIX_RANKED_INVITE'))"),
                        source.index('gui=DirectDesktop(window,lobby,factory,'))  # before its panel takes it
        self.assertEqual(source.count('offer_desktop_shortcut'), 1)

