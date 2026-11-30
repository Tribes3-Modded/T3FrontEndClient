"""The desktop shortcut offer: once per release-built install, a Windows .lnk with the v3 icon (#166)."""
import os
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


if __name__ == '__main__':
    unittest.main()
