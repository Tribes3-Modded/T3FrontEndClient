"""The Stable/Beta switch (#154): channel choice, server filtering and content index selection."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import release_channel as rc
import release_installs as ri
import server_group
from release_contract import RELEASE_FILE, release_file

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
        self.root = Path(self.temp.name) / 'Client Files'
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

    def test_stable_uses_githubs_latest_release_without_a_listing(self):
        def no_listing():
            raise AssertionError('Stable must not need the release listing.')
        self.assertEqual(rc.needed_release('stable', listing=no_listing), ri.STABLE)
        self.assertEqual(rc.needed_release('test', listing=lambda: self.RELEASES), 'test-v2026.12.02.001')
        with self.assertRaises(ValueError):
            rc.needed_release('test', listing=lambda: listing())


class Switching(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / 'Client Files'
        self.base.mkdir()
        (self.base / 'clan_wars_windows.pyw').write_text('', encoding='utf-8')
        self.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def switch_release(self, root, needed, *, progress=None):
        self.calls.append(needed)
        return Path(self.temp.name) / 'releases' / str(needed)

    def test_beta_installs_the_newest_test_release(self):
        (self.base / RELEASE_FILE).write_bytes(release_file('stable', '2026.12.02.002'))
        folder = rc.switch(self.base, 'test', listing=lambda: NewestRelease.RELEASES,
                           switch_release=self.switch_release)
        self.assertEqual(self.calls, ['test-v2026.12.02.001'])
        self.assertEqual(folder.name, 'test-v2026.12.02.001')

    def test_stable_asks_for_the_newest_stable(self):
        (self.base / RELEASE_FILE).write_bytes(release_file('test', '2026.12.02.001'))
        rc.switch(self.base, 'stable', listing=None, switch_release=self.switch_release)
        self.assertEqual(self.calls, [ri.STABLE])

    def test_back_to_a_base_install_that_already_is_that_release(self):
        (self.base / RELEASE_FILE).write_bytes(release_file('test', '2026.12.02.001'))
        ri.select(self.base, 'v2026.12.02.002')
        folder = rc.switch(self.base, 'test', listing=lambda: NewestRelease.RELEASES,
                           switch_release=self.switch_release)
        self.assertEqual(folder, self.base.resolve())
        self.assertEqual(self.calls, [])
        self.assertIsNone(ri.selected(self.base))

    def test_no_beta_release_changes_nothing(self):
        ri.select(self.base, 'v2026.12.02.002')
        with self.assertRaises(ValueError):
            rc.switch(self.base, 'test', listing=lambda: listing(), switch_release=self.switch_release)
        self.assertEqual(self.calls, [])
        self.assertEqual(ri.selected(self.base), 'v2026.12.02.002')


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
        app = Mock(room=None, controls_busy=False, game_status='idle', closing=False)
        app.label = lambda *args, **kwargs: Desktop.label(app, *args, **kwargs)
        app.button = lambda *args, **kwargs: Desktop.button(app, *args, **kwargs)
        app.start_release_switch = Mock(return_value=True)
        return Desktop, app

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
        with patch('desktop_launcher.messagebox.askyesno', return_value=True), \
                patch('release_channel.switch', return_value=Path('folder')) as switch:
            button.invoke()
            name, install = app.start_release_switch.call_args.args
            self.assertEqual(name, 'the newest Beta release')
            self.assertEqual(install('report'), Path('folder'))
            self.assertEqual(switch.call_args.args[1], 'test')

    def test_no_switch_from_a_lobby_or_without_a_release(self):
        import tkinter as tk
        from unittest.mock import patch
        Desktop, app = self.desktop()
        app.room = {'code': 'ABC234'}
        with patch('release_channel.current', return_value='test'):
            Desktop.add_release_channel_setting(app, self.window)
        next(w for w in self.widgets() if isinstance(w, tk.Radiobutton) and w.cget('text') == 'Stable').invoke()
        button = next(w for w in self.widgets() if isinstance(w, tk.Button) and w.cget('text').startswith('Switch to'))
        with patch('desktop_launcher.messagebox.askyesno') as ask:
            button.invoke()
            ask.assert_not_called()
        app.start_release_switch.assert_not_called()
        self.assertTrue(any('Leave your lobby' in text for text in self.texts()))
        for child in self.window.winfo_children():
            child.destroy()
        with patch('release_channel.current', return_value=None):
            Desktop.add_release_channel_setting(app, self.window)
        self.assertTrue(any('unreleased build' in text for text in self.texts()))
        self.assertFalse(any(isinstance(w, tk.Radiobutton) for w in self.widgets()))


if __name__ == '__main__':
    unittest.main()
