"""The Stable/Beta switch (#154): channel choice, shortcuts, server filtering and content index selection."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import release_channel as rc
import release_installs as ri
import server_group
from release_contract import RELEASE_FILE, parse_tag, release_file

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'experimental' / 'direct-hosting' / 'src'))
import group_connect  # noqa: E402


def server(ident, role):
    return {'id': ident, 'name': ident.upper(), 'region': 'Somewhere', 'role': role}


def listing(*releases):
    return json.dumps([{'tag_name': tag, 'prerelease': pre, 'draft': draft} for tag, pre, draft in releases]).encode()


class ChannelChoice(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve() / 'Client Files'
        self.root.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_the_running_release_is_the_channel(self):
        (self.root / RELEASE_FILE).write_bytes(release_file('test', '2026.12.02.001'))
        self.assertEqual(rc.current(self.root), 'test')
        (self.root / RELEASE_FILE).write_bytes(release_file('stable', '2026.12.02.002'))
        self.assertEqual(rc.current(self.root), 'stable')

    def test_an_unreleased_or_damaged_build_has_no_channel(self):
        self.assertIsNone(rc.current(self.root))
        (self.root / RELEASE_FILE).write_text('{"format": 1, "channel": "nightly"}', encoding='utf-8')
        self.assertIsNone(rc.current(self.root))
        self.assertEqual(rc.picker_text(None), 'Unreleased build')

    def test_stable_is_the_default_and_beta_is_the_test_channel(self):
        self.assertEqual(rc.DEFAULT, 'stable')
        self.assertEqual(rc.label('stable'), 'Stable')
        self.assertEqual(rc.label('test'), 'Beta')
        self.assertEqual(rc.picker_text('test'), 'Beta: test servers')
        self.assertEqual(rc.picker_text('stable'), 'Stable: production servers')
        self.assertIn('can break', rc.DESCRIPTIONS['test'])
        with self.assertRaises(ValueError):
            rc.label('production')


class ServerFiltering(unittest.TestCase):
    SERVERS = [server('atl1', 'production'), server('gameserver01', 'test'), server('nrt1', 'production'),
               server('pao1', 'production')]

    def test_each_channel_lists_only_its_own_servers(self):
        self.assertEqual([s['id'] for s in rc.servers_for(self.SERVERS, 'stable')], ['atl1', 'nrt1', 'pao1'])
        self.assertEqual([s['id'] for s in rc.servers_for(self.SERVERS, 'test')], ['gameserver01'])

    def test_roles_match_the_server_group_and_the_group_login(self):
        for channel in ('stable', 'test'):
            role = rc.server_role(channel)
            self.assertEqual(server_group.ROLES[role], channel)
            self.assertEqual(group_connect.ROLE[channel], role)
            self.assertEqual(rc.servers_for(self.SERVERS, channel),
                             group_connect.channel_servers(self.SERVERS, channel))

    def test_the_shipped_server_group_splits_cleanly(self):
        servers = server_group.load((ROOT / server_group.PATH).read_bytes())['servers']
        stable, beta = rc.servers_for(servers, 'stable'), rc.servers_for(servers, 'test')
        self.assertTrue(stable)
        self.assertEqual(len(stable) + len(beta), len(servers))
        self.assertFalse({s['id'] for s in stable} & {s['id'] for s in beta})

    def test_an_unknown_channel_is_refused(self):
        with self.assertRaises(ValueError):
            rc.servers_for(self.SERVERS, 'nightly')


class ContentIndex(unittest.TestCase):
    def test_each_channel_reads_its_own_index(self):
        self.assertEqual(rc.content_index('stable'), 'index/production.json')
        self.assertEqual(rc.content_index('test'), 'index/test.json')

    def test_the_index_is_named_by_the_server_role(self):
        # T3BackEndServer content_index.index_key(role) names the store object index/<role>.json.
        for channel in ('stable', 'test'):
            self.assertEqual(rc.content_index(channel), f'index/{rc.server_role(channel)}.json')
        with self.assertRaises(ValueError):
            rc.content_index('production')


class NewestRelease(unittest.TestCase):
    RELEASES = listing(('v2026.12.02.002', False, False), ('test-v2026.12.02.001', True, False),
                       ('test-v2026.12.03.001', True, True),  # a draft is not published
                       ('v2026.12.04.001', True, False),  # a stable tag marked pre-release is not stable
                       ('test-v2026.11.30.012', True, False), ('windows-2026.11.04-r5', True, False))

    def test_newest_published_release_of_each_channel(self):
        self.assertEqual(rc.newest_tag('test', self.RELEASES), 'test-v2026.12.02.001')
        self.assertEqual(rc.newest_tag('stable', self.RELEASES), 'v2026.12.02.002')

    def test_versions_sort_by_date_and_count_not_listing_order(self):
        releases = listing(('test-v2026.12.02.001', True, False), ('test-v2026.12.02.010', True, False),
                           ('test-v2026.12.02.002', True, False))
        self.assertEqual(rc.newest_tag('test', releases), 'test-v2026.12.02.010')

    def test_no_release_and_bad_listings(self):
        self.assertIsNone(rc.newest_tag('test', listing(('v2026.12.02.002', False, False))))
        for raw in (b'not json', b'{"tag_name": "x"}', None):
            with self.assertRaises(ValueError):
                rc.newest_tag('test', raw)

    def test_each_channel_needs_its_own_newest_tag(self):
        self.assertEqual(rc.needed_release('stable', listing=lambda: self.RELEASES), 'v2026.12.02.002')
        self.assertEqual(rc.needed_release('test', listing=lambda: self.RELEASES), 'test-v2026.12.02.001')
        self.assertEqual(rc.needed_release('stable', listing=lambda: listing()), ri.STABLE)
        with self.assertRaises(ValueError):
            rc.needed_release('test', listing=lambda: listing())


STABLE_TAG, BETA_TAG, NEWER_BETA = 'v2026.12.02.002', 'test-v2026.12.02.001', 'test-v2026.12.03.001'


class Switching(unittest.TestCase):
    """Beta is opt-in; once installed both stay, switching is instant, and servers stay in the chosen channel."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.top = Path(self.temp.name).resolve()  # CI temp folders can be 8.3 short names
        self.base = self.top / 'Client Files'
        self.base.mkdir()
        (self.base / 'clan_wars_windows.pyw').write_text('', encoding='utf-8')
        (self.base / RELEASE_FILE).write_bytes(release_file('stable', STABLE_TAG[1:]))
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def add_release(self, tag):
        channel, version = parse_tag(tag)
        folder = self.top / 'releases' / tag
        folder.mkdir(parents=True)
        data = release_file(channel, version)
        (folder / RELEASE_FILE).write_bytes(data)
        row = {'path': RELEASE_FILE, 'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
        (folder / 'package-manifest.json').write_text(json.dumps({'files': [row]}), encoding='utf-8')
        return folder

    def switch_release(self, root, needed, *, progress=None):
        self.calls.append(needed)
        folder = self.top / 'releases' / needed
        if not folder.is_dir():
            folder = self.add_release(needed)
        elif not ri._installed_release_is_intact(folder, needed):
            shutil.rmtree(folder)
            folder = self.add_release(needed)  # the repair
        ri.select(root, needed)
        return folder

    def switch(self, channel, releases=None):
        source = (lambda: releases) if releases is not None else self.offline
        return rc.switch(self.base, channel, listing=source, switch_release=self.switch_release)

    @staticmethod
    def offline():
        raise OSError('GitHub is unreachable.')

    def test_a_stable_install_has_no_beta_until_the_player_opts_in(self):
        self.assertEqual(rc.versions_text(self.base), f'Stable {STABLE_TAG} (current) / Beta not installed')
        folder = self.switch('stable', NewestRelease.RELEASES)
        self.assertEqual(folder, self.base.resolve())
        self.assertEqual(self.calls, [])  # nothing from the test channel is downloaded
        self.assertEqual(ri.selected_channel(self.base), 'stable')

    def test_settings_identify_the_running_copy_with_newer_releases_installed(self):
        stable = self.add_release('v2026.12.03.002')
        beta = self.add_release(BETA_TAG)
        newest = self.add_release(NEWER_BETA)
        ri.select(self.base, NEWER_BETA, channel='test')
        selection = (self.top / ri.SELECTION).read_bytes()
        self.assertEqual(rc.versions_text(self.base),
                         f'Stable {STABLE_TAG} (current) · {stable.name} installed\nBeta {NEWER_BETA}')
        self.assertEqual(rc.versions_text(beta),
                         f'Stable {stable.name}\nBeta {BETA_TAG} (current) · {NEWER_BETA} installed')
        self.assertEqual(rc.versions_text(newest), f'Stable {stable.name} / Beta {NEWER_BETA} (current)')
        self.assertEqual((self.top / ri.SELECTION).read_bytes(), selection)

    def test_settings_do_not_guess_the_running_tag_from_a_saved_choice(self):
        newer = self.add_release('v2026.12.03.002')
        ri.select(self.base, newer.name, channel='stable')
        record = self.base / RELEASE_FILE
        record.unlink()
        self.assertEqual(rc.versions_text(self.base), f'Stable {newer.name} / Beta not installed')
        record.write_bytes(b'broken')
        self.assertEqual(rc.versions_text(self.base), f'Stable {newer.name} / Beta not installed')

    def test_first_beta_choice_installs_the_newest_test_release_and_remembers_it(self):
        folder = self.switch('test', NewestRelease.RELEASES)
        self.assertEqual(self.calls, [BETA_TAG])
        self.assertEqual(folder.name, BETA_TAG)
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (BETA_TAG, 'test'))
        self.assertEqual(ri.chosen_install(self.base), folder)
        self.assertEqual(rc.versions_text(self.base), f'Stable {STABLE_TAG} (current) / Beta {BETA_TAG}')

    def test_switching_between_installed_releases_downloads_nothing(self):
        self.add_release(BETA_TAG)
        self.assertEqual(self.switch('test', NewestRelease.RELEASES).name, BETA_TAG)
        self.assertEqual(self.switch('stable', NewestRelease.RELEASES), self.base.resolve())
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (None, 'stable'))
        self.assertEqual(self.switch('test', NewestRelease.RELEASES).name, BETA_TAG)
        self.assertEqual(self.calls, [])

    def test_a_damaged_installed_release_is_repaired_not_selected(self):
        beta = self.add_release(BETA_TAG)
        (beta / 'package-manifest.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(OSError):
            self.switch('test')  # offline: nothing to repair from, so nothing changes
        self.assertIsNone(ri.selected_channel(self.base))
        self.assertEqual(self.switch('test', NewestRelease.RELEASES).name, BETA_TAG)
        self.assertEqual(self.calls, [BETA_TAG])
        self.assertEqual(ri.chosen_install(self.base), beta)

    def test_installed_release_is_used_when_github_is_out_of_reach(self):
        self.add_release(BETA_TAG)
        self.assertEqual(self.switch('test').name, BETA_TAG)
        self.assertEqual(self.switch('stable'), self.base.resolve())
        self.assertEqual(self.calls, [])

    def test_damaged_newest_offline_uses_the_newest_intact_same_channel_release(self):
        self.add_release('test-v2026.11.30.012')
        previous = self.add_release(BETA_TAG)
        newest = self.add_release(NEWER_BETA)
        (newest / 'package-manifest.json').write_text('{}', encoding='utf-8')
        self.assertEqual(self.switch('test'), previous)
        self.assertEqual(ri.chosen_install(self.base), previous)
        self.assertEqual(ri.selected_channel(self.base), 'test')
        self.assertEqual(self.calls, [])

    def test_failed_repair_uses_an_older_intact_install(self):
        previous = self.add_release(BETA_TAG)
        newest = self.add_release(NEWER_BETA)
        (newest / 'package-manifest.json').write_text('{}', encoding='utf-8')
        available = listing((NEWER_BETA, True, False))

        def failed_repair(root, needed, *, progress=None):
            self.calls.append(needed)
            raise ri.InstallError('Store unavailable.')

        folder = rc.switch(self.base, 'test', listing=lambda: available, switch_release=failed_repair)
        self.assertEqual(folder, previous)
        self.assertEqual(ri.chosen_install(self.base), previous)
        self.assertEqual(self.calls, [NEWER_BETA])

    def test_a_usable_newer_install_survives_an_older_release_listing(self):
        newer = self.add_release(NEWER_BETA)
        self.add_release(BETA_TAG)
        self.assertEqual(self.switch('test', listing((BETA_TAG, True, False))), newer)
        self.assertEqual(self.calls, [])
        self.assertEqual(ri.chosen_install(self.base), newer)

    def test_no_beta_and_no_github_changes_nothing(self):
        ri.select(self.base, None, channel='stable')
        for releases in (None, listing((STABLE_TAG, False, False))):
            with self.assertRaises((OSError, ValueError)):
                self.switch('test', releases)
        self.assertEqual(self.calls, [])
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (None, 'stable'))

    def test_a_channel_updates_only_when_it_has_a_newer_release(self):
        self.add_release(BETA_TAG)
        newer = listing((STABLE_TAG, False, False), (BETA_TAG, True, False), (NEWER_BETA, True, False))
        self.assertEqual(self.switch('test', newer).name, NEWER_BETA)
        self.assertEqual(self.calls, [NEWER_BETA])
        self.assertEqual(ri.selected_channel(self.base), 'test')

    def test_a_failed_download_falls_back_to_the_installed_release(self):
        self.add_release(BETA_TAG)
        newer = listing((NEWER_BETA, True, False))

        def broken(*_args, **_kwargs):
            raise ri.InstallError('Store unavailable.')
        folder = rc.switch(self.base, 'test', listing=lambda: newer, switch_release=broken)
        self.assertEqual(folder.name, BETA_TAG)
        self.assertEqual(ri.selected_channel(self.base), 'test')

    def test_servers_move_an_install_only_within_the_chosen_channel(self):
        beta = self.add_release(BETA_TAG)
        ri.select(self.base, BETA_TAG, channel='test')
        self.assertEqual(rc.chosen(beta), 'test')
        self.assertFalse(rc.follows(beta, ri.STABLE))  # a stable server never flips Beta
        self.assertFalse(rc.follows(beta, STABLE_TAG))
        self.assertTrue(rc.follows(beta, NEWER_BETA))
        ri.select(self.base, None, channel='stable')
        self.assertFalse(rc.follows(self.base, NEWER_BETA))  # a test server never flips Stable
        self.assertTrue(rc.follows(self.base, ri.STABLE))

    def test_without_a_saved_choice_the_running_release_is_the_channel(self):
        beta = self.add_release(BETA_TAG)
        self.assertEqual(rc.chosen(beta), 'test')
        self.assertEqual(rc.chosen(self.base), 'stable')
        self.assertIsNone(rc.chosen(self.top))  # an unreleased build follows any server
        self.assertTrue(rc.follows(self.top, NEWER_BETA))

    def test_picking_a_release_keeps_the_chosen_channel(self):
        ri.select(self.base, BETA_TAG, channel='test')
        ri.select(self.base, NEWER_BETA)  # a server offer within the channel
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (NEWER_BETA, 'test'))
        ri.select(self.base, None)
        self.assertEqual(ri.selected_channel(self.base), 'test')
        self.assertIsNone(json.loads((self.top / ri.SELECTION).read_text(encoding='utf-8'))['tag'])
        ri.select(self.base, None, channel=None)
        self.assertFalse((self.top / ri.SELECTION).exists())
        with self.assertRaises(ri.InstallError):
            ri.select(self.base, None, channel='nightly')

    def test_a_selection_from_an_older_starter_still_reads(self):
        (self.top / ri.SELECTION).write_text(json.dumps({'format': 1, 'tag': BETA_TAG}), encoding='utf-8')
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (BETA_TAG, None))


class ShortcutChannel(unittest.TestCase):
    """The Stable and Test shortcuts pick a channel for one launch; the saved choice is never changed."""
    add_release = Switching.add_release
    switch_release = Switching.switch_release
    tearDown = Switching.tearDown

    def setUp(self):
        Switching.setUp(self)
        self.addCleanup(os.environ.pop, rc.LAUNCH_ENV, None)
        os.environ.pop(rc.LAUNCH_ENV, None)

    def test_the_argument_is_read_in_both_spellings_and_the_rest_kept(self):
        self.assertEqual(rc.channel_argument([]), (None, []))
        self.assertEqual(rc.channel_argument(['--channel', 'test']), ('test', []))
        self.assertEqual(rc.channel_argument(['x', '--channel=stable', 'y']), ('stable', ['x', 'y']))
        for bad in (['--channel'], ['--channel', 'beta'], ['--channel=production']):
            with self.assertRaises(ValueError):
                rc.channel_argument(bad)

    def test_an_installed_channel_starts_for_this_launch_only(self):
        folder = self.add_release(BETA_TAG)
        ri.select(self.base, None, channel='stable')
        self.assertEqual(rc.shortcut_folder(self.base, 'test'), folder)
        self.assertEqual(rc.chosen(self.base), 'test')  # this launch follows test servers
        self.assertTrue(rc.follows(self.base, NEWER_BETA))
        self.assertFalse(rc.follows(self.base, ri.STABLE))
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (None, 'stable'))  # unchanged
        os.environ.pop(rc.LAUNCH_ENV)  # the next launch without the shortcut
        self.assertEqual(rc.chosen(self.base), 'stable')
        self.assertEqual(self.calls, [])  # an installed channel downloads nothing

    def test_the_stable_shortcut_starts_the_base_install_while_beta_is_saved(self):
        self.add_release(BETA_TAG)
        ri.select(self.base, BETA_TAG, channel='test')
        self.assertEqual(rc.shortcut_folder(self.base, 'stable'), self.base.resolve())
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (BETA_TAG, 'test'))

    def test_a_channel_not_installed_yet_installs_without_saving(self):
        self.assertIsNone(rc.shortcut_folder(self.base, 'test'))
        self.assertEqual(rc.launch_request(self.base), 'test')
        folder = rc.switch(self.base, 'test', listing=lambda: NewestRelease.RELEASES,
                           switch_release=self.switch_release, save=False)
        self.assertEqual(folder.name, BETA_TAG)
        self.assertEqual(os.environ[rc.LAUNCH_ENV], 'test')

    def test_server_switches_during_a_shortcut_launch_are_not_saved(self):
        self.add_release(BETA_TAG)
        ri.select(self.base, None, channel='stable')
        os.environ[rc.LAUNCH_ENV] = 'test'
        record = json.dumps({'tag': NEWER_BETA}).encode()
        with unittest.mock.patch('release_installs.install', return_value=self.top / 'x') as install:
            ri.switch_release(self.base, NEWER_BETA, fetch_record=lambda _tag: record)
        install.assert_called_once()
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (None, 'stable'))

    def test_choosing_in_settings_saves_and_ends_the_launch_only_channel(self):
        self.add_release(BETA_TAG)
        os.environ[rc.LAUNCH_ENV] = 'test'
        rc.switch(self.base, 'test', listing=lambda: NewestRelease.RELEASES, switch_release=self.switch_release)
        self.assertNotIn(rc.LAUNCH_ENV, os.environ)
        self.assertEqual((ri.selected(self.base), ri.selected_channel(self.base)), (BETA_TAG, 'test'))

    def test_the_saved_choice_survives_a_restart(self):
        self.add_release(BETA_TAG)
        rc.switch(self.base, 'test', listing=lambda: NewestRelease.RELEASES, switch_release=self.switch_release)
        # A restart reads the choice from release-selection.json again; nothing is kept in memory.
        self.assertTrue((self.top / ri.SELECTION).is_file())
        self.assertEqual(ri.chosen_install(self.base).name, BETA_TAG)
        self.assertEqual(rc.chosen(self.base), 'test')

    def test_no_install_is_requested_for_the_running_channel_or_an_unreleased_build(self):
        os.environ[rc.LAUNCH_ENV] = 'stable'
        self.assertIsNone(rc.launch_request(self.base))
        os.environ[rc.LAUNCH_ENV] = 'nonsense'
        self.assertIsNone(rc.launch_request(self.base))
        os.environ.pop(rc.LAUNCH_ENV)
        (self.base / RELEASE_FILE).unlink()
        self.assertIsNone(rc.shortcut_folder(self.base, 'test'))
        self.assertNotIn(rc.LAUNCH_ENV, os.environ)

    def test_a_damaged_release_is_never_started_by_a_shortcut(self):
        folder = self.add_release(BETA_TAG)
        (folder / RELEASE_FILE).write_bytes(b'{}')
        self.assertIsNone(rc.shortcut_folder(self.base, 'test'))

    def test_a_shortcut_explains_why_the_channel_cannot_switch(self):
        from unittest.mock import Mock, patch
        from desktop_launcher import Desktop
        for room, game, busy, reason in (
                ({}, 'idle', False, 'Leave your lobby before switching to Beta.'),
                ({}, 'playing', True, 'Leave your lobby before switching to Beta.'),
                (None, 'playing', False, 'Close TRIBES 3 before switching to Beta.'),
                (None, 'playing', True, 'Close TRIBES 3 before switching to Beta.'),
                (None, 'idle', True, 'Starter is busy. Wait for it to finish, then switch to Beta.')):
            with self.subTest(reason=reason, busy=busy):
                app = Mock(closing=False, room=room, controls_busy=busy, game_status=game)
                with (patch('release_channel.chosen', return_value=None),
                      patch('release_channel.launch_request', return_value='test'),
                      patch('desktop_launcher.show_message') as message):
                    Desktop.follow_launch_channel(app)
                message.assert_called_once_with('Release channel', reason, parent=app.root)
                app.show_release_progress.assert_called_once_with(reason)
                app.start_release_switch.assert_not_called()

    def test_a_shortcut_explains_a_refused_worker_start(self):
        from unittest.mock import Mock, patch
        from desktop_launcher import Desktop
        app = Mock(closing=False, room=None, controls_busy=False, game_status='finished')
        app.start_release_switch.return_value = False
        with (patch('release_channel.chosen', return_value=None),
              patch('release_channel.launch_request', return_value='stable'),
              patch('desktop_launcher.show_message') as message):
            Desktop.follow_launch_channel(app)
        app.start_release_switch.assert_called_once()
        reason = 'Starter is busy. Wait for it to finish, then switch to Stable.'
        message.assert_called_once_with('Release channel', reason, parent=app.root)
        app.show_release_progress.assert_called_once_with(reason)

    def test_the_starter_logs_its_channel_and_installs_a_missing_one_without_saving(self):
        from unittest.mock import Mock, patch
        from desktop_launcher import Desktop
        app = Mock(closing=False, room=None, controls_busy=False, game_status='idle')
        app.start_release_switch.return_value = True
        app.install_shortcut_channel = Desktop.install_shortcut_channel.__get__(app)
        with (patch('release_channel.launch_channel', return_value='test'),
              patch('release_channel.chosen', return_value='stable'),
              patch('release_channel.launch_request', return_value='test'),
              patch('desktop_launcher.starter_version', return_value='Release 2026.12.02.002'),
              patch('builtins.print') as log):
            Desktop.follow_launch_channel(app)
        self.assertEqual(log.call_args.args[0], 'Starter channel: Stable (production servers, Beta shortcut, '
                                                'this launch only); Release 2026.12.02.002')
        name, install = app.start_release_switch.call_args.args
        self.assertEqual(name, 'the newest Beta release')
        with patch('release_channel.switch', return_value=Path('folder')) as switch:
            self.assertEqual(install('report'), Path('folder'))
        self.assertEqual(switch.call_args.kwargs['save'], False)
        app.start_release_switch.reset_mock()
        with (patch('release_channel.launch_channel', return_value=None),
              patch('release_channel.chosen', return_value='stable'),
              patch('release_channel.launch_request', return_value=None), patch('builtins.print') as log):
            Desktop.follow_launch_channel(app)
        self.assertIn('saved choice', log.call_args.args[0])
        app.start_release_switch.assert_not_called()


class ServerOffers(unittest.TestCase):
    """A connected server's release is offered only within the chosen channel (#154)."""

    def offer(self, chosen, announced):
        from unittest.mock import Mock, patch
        from desktop_launcher import Desktop
        running = {'channel': 'test', 'version': '2026.12.02.001', 'client': BETA_TAG}
        app = Mock(map_sync=None, room=None, current_panel='lobbies')
        with patch('code_sets.running_release', return_value=running),                 patch('release_channel.chosen', return_value=chosen):
            Desktop.set_capabilities(app, {'release': announced})
        return app

    def test_a_stable_server_never_flips_a_beta_starter(self):
        app = self.offer('test', {'channel': 'stable', 'version': '2026.12.02.002', 'client': STABLE_TAG})
        self.assertIsNone(app.release_needed)
        app.schedule_ui.assert_not_called()
        self.assertIn('This server is on Stable; this Starter is on Beta.', app.status.set.call_args.args[0])

    def test_a_newer_beta_server_is_still_offered_to_a_beta_starter(self):
        app = self.offer('test', {'channel': 'test', 'version': '2026.12.03.001', 'client': NEWER_BETA})
        self.assertEqual(app.release_needed, NEWER_BETA)
        app.schedule_ui.assert_called_once()


class ReleaseChannelSetting(unittest.TestCase):
    """The Settings section (#154): shows the channel, and switching goes through the release switch."""

    def setUp(self):
        import tkinter as tk
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'No display: {exc}')
        self.root.withdraw()
        self.window = tk.Toplevel(self.root)

    def tearDown(self):
        import gc
        self.root.destroy()
        gc.collect()  # Tcl variables retain thread affinity after root.destroy().

    def widgets(self):
        found, stack = [], [self.window]
        while stack:
            widget = stack.pop()
            found.append(widget)
            stack.extend(widget.winfo_children())
        return found

    def texts(self):
        return [w.cget('text') for w in self.widgets() if 'text' in w.keys()]

    def desktop(self):
        from unittest.mock import Mock
        from desktop_launcher import Desktop
        app = Mock(room=None, controls_busy=False, game_status='idle', closing=False, embedded=False)
        app.native_releases = Desktop.native_releases.__get__(app)
        app.label = lambda *args, **kwargs: Desktop.label(app, *args, **kwargs)
        app.button = lambda *args, **kwargs: Desktop.button(app, *args, **kwargs)
        app.install_release_channel = Desktop.install_release_channel.__get__(app)
        app.installed_release_versions = Desktop.installed_release_versions.__get__(app)
        app.start_release_switch = Mock(return_value=True)
        return Desktop, app

    def test_only_linux_and_proton_offer_updates_and_recheck_the_lobby_after_confirmation(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder)
            (package / 'linux-support.json').touch()
            for platform, proton in (('win32', False), ('linux', False), ('win32', True)):
                with self.subTest(platform=platform, proton=proton):
                    for child in self.window.winfo_children():
                        child.destroy()
                    Desktop, app = self.desktop()
                    if proton:
                        app.embedded = SimpleNamespace(releases=SimpleNamespace(package=package))
                    app.installed_release_versions = Mock(return_value='Stable')
                    app.check_linux_release_update = Desktop.check_linux_release_update.__get__(app)
                    with (patch('desktop_launcher.ROOT', package), patch.object(sys, 'platform', platform),
                          patch('release_channel.current', return_value='stable')):
                        Desktop.add_release_channel_setting(app, self.window)
                    buttons = [w for w in self.widgets() if 'text' in w.keys() and w.cget('text') == 'Check for updates']
                    self.assertEqual(len(buttons), int(proton or platform == 'linux'))
                    if not buttons:
                        continue

                    def join_lobby(*args, **kwargs):
                        app.room = {'code': 'ABC234'}
                        return True

                    with (patch('linux_release.available_update', return_value=STABLE_TAG) as lookup,
                          patch('desktop_launcher.ask_yes_no', side_effect=join_lobby) as ask):
                        buttons[0].invoke()
                        check, checked = app.run_async.call_args.args
                        checked(check())
                    lookup.assert_called_once_with(package)
                    ask.assert_called_once()
                    app.start_release_switch.assert_not_called()
                    self.assertTrue(any('Leave your lobby' in text for text in self.texts()))

    def test_switch_to_beta_restarts_in_the_newest_test_release(self):
        import tkinter as tk
        from unittest.mock import patch
        Desktop, app = self.desktop()
        with patch('release_channel.current', return_value='stable'):
            Desktop.add_release_channel_setting(app, self.window)
        self.window.update_idletasks()
        self.assertTrue(any(text.startswith('Now: Stable') for text in self.texts()))
        self.assertFalse(any(text.startswith('Switch to') for text in self.texts() if text))
        beta = next(w for w in self.widgets() if isinstance(w, tk.Radiobutton) and w.cget('text') == 'Beta')
        beta.invoke()
        button = next(w for w in self.widgets() if isinstance(w, tk.Button) and w.cget('text').startswith('Switch to'))
        self.assertEqual(button.cget('text'), 'Switch to Beta and restart')
        with patch('desktop_launcher.ask_yes_no', return_value=True), \
                patch('release_channel.switch', return_value=Path('folder')) as switch:
            button.invoke()
            name, install = app.start_release_switch.call_args.args
            self.assertEqual(name, 'the newest Beta release')
            self.assertEqual(install('report'), Path('folder'))
            self.assertEqual(switch.call_args.args[1], 'test')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows Start menu shortcuts')
    def test_settings_create_start_menu_shortcuts_only_when_clicked(self):
        import tkinter as tk
        from unittest.mock import patch
        Desktop, app = self.desktop()
        shortcuts = [Path('Phoenix Rising.lnk'), Path('Phoenix Rising (Test).lnk')]
        with patch('release_installs.built_as_release', return_value=True), \
                patch('starter_shortcut.create_start_menu_shortcuts', return_value=shortcuts) as create:
            Desktop.add_start_menu_shortcut_setting(app, self.window)
            create.assert_not_called()
            button = next(w for w in self.widgets() if isinstance(w, tk.Button))
            self.assertEqual(button.cget('text'), 'Create Start menu shortcuts')
            button.invoke()
            create.assert_called_once()
        self.assertIn('Created Start menu shortcuts for Phoenix Rising, Phoenix Rising (Test).', self.texts())

    def stable_button(self, app):
        import tkinter as tk
        from unittest.mock import patch
        from desktop_launcher import Desktop
        with patch('release_channel.current', return_value='test'):
            Desktop.add_release_channel_setting(app, self.window)
        next(w for w in self.widgets() if isinstance(w, tk.Radiobutton) and w.cget('text') == 'Stable').invoke()
        return next(w for w in self.widgets() if isinstance(w, tk.Button) and w.cget('text').startswith('Switch to'))

    def assert_refused(self, app, reason):
        from unittest.mock import patch
        button = self.stable_button(app)
        with patch('desktop_launcher.ask_yes_no') as ask, patch('desktop_launcher.show_message') as message:
            button.invoke()
        ask.assert_not_called()
        app.start_release_switch.assert_not_called()
        message.assert_called_once_with('Release channel', reason, parent=self.window)
        self.assertIn(reason, self.texts())

    def test_switch_while_the_game_is_running(self):
        _, app = self.desktop()
        app.game_status = 'playing'
        self.assert_refused(app, 'Close TRIBES 3 before switching to Stable.')

    def test_switch_while_starter_is_busy(self):
        _, app = self.desktop()
        app.controls_busy = True
        self.assert_refused(app, 'Starter is busy. Wait for it to finish, then switch to Stable.')

    def test_joining_a_lobby_during_confirmation_stops_the_switch(self):
        from unittest.mock import patch
        _, app = self.desktop()
        button = self.stable_button(app)

        def confirm(*args, **kwargs):
            app.room = {}
            return True

        with (patch('desktop_launcher.ask_yes_no', side_effect=confirm),
              patch('desktop_launcher.show_message') as message):
            button.invoke()
        app.start_release_switch.assert_not_called()
        message.assert_called_once_with('Release channel', 'Leave your lobby before switching to Stable.',
                                        parent=self.window)

    def test_refused_worker_start_explains_that_starter_is_busy(self):
        from unittest.mock import patch
        _, app = self.desktop()
        app.start_release_switch.return_value = False
        button = self.stable_button(app)
        with (patch('desktop_launcher.ask_yes_no', return_value=True),
              patch('desktop_launcher.show_message') as message):
            button.invoke()
        app.start_release_switch.assert_called_once()
        reason = 'Starter is busy. Wait for it to finish, then switch to Stable.'
        message.assert_called_once_with('Release channel', reason, parent=self.window)

    def test_no_switch_from_a_lobby_or_without_a_release(self):
        import tkinter as tk
        from unittest.mock import patch
        Desktop, app = self.desktop()
        app.room = {'code': 'ABC234'}
        self.assert_refused(app, 'Leave your lobby before switching to Stable.')
        for child in self.window.winfo_children():
            child.destroy()
        with patch('release_channel.current', return_value=None):
            Desktop.add_release_channel_setting(app, self.window)
        self.assertTrue(any('unreleased build' in text for text in self.texts()))
        self.assertFalse(any(isinstance(w, tk.Radiobutton) for w in self.widgets()))


if __name__ == '__main__':
    unittest.main()
