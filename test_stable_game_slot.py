"""One game slot per install and channel, not per release folder (#228, a regression of #6)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import client_preparation as cp
from release_contract import release_file


def code_set(base, channel, version, *, release=True):
    root = base / ('Client Files' if not release else f'releases/{channel}-{version}')
    root.mkdir(parents=True)
    (root / 'RELEASE.json').write_bytes(release_file(channel, version))
    return root


class StableGameSlotTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name) / 'Phoenix Rising'
        self.workspace = Path(self.temp.name).resolve() / 'sessions'
        self.workspace.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def test_releases_of_one_channel_share_a_slot(self):
        first = code_set(self.base, 'test', '2026.12.02.008')
        later = code_set(self.base, 'test', '2026.12.02.011')
        self.assertEqual(cp._installation_key(first), cp._installation_key(later))

    def test_the_base_code_set_and_its_releases_share_a_slot(self):
        base = code_set(self.base, 'stable', '2026.12.02.010', release=False)
        release = code_set(self.base, 'stable', '2026.12.02.011')
        self.assertEqual(cp._installation_key(base), cp._installation_key(release))

    def test_channels_and_installs_keep_their_own_slots(self):
        stable = code_set(self.base, 'stable', '2026.12.02.010')
        beta = code_set(self.base, 'test', '2026.12.02.011')
        other = code_set(Path(self.temp.name) / 'Second install', 'stable', '2026.12.02.010')
        keys = {cp._installation_key(path) for path in (stable, beta, other)}
        self.assertEqual(len(keys), 3)

    def test_old_per_release_slots_are_retired_when_idle(self):
        old = code_set(self.base, 'test', '2026.12.02.008')
        current = code_set(self.base, 'test', '2026.12.02.011')
        legacy = sorted(cp._legacy_installation_keys(current))
        slots = []
        for key in legacy:
            slot = self.workspace / ('game-install-' + key)
            (slot / 'game').mkdir(parents=True)
            (slot / 'game' / 'TribesRivals.exe').write_bytes(b'exe')
            (self.workspace / ('lobby-install-' + key)).mkdir()
            slots.append(slot)
        busy = slots[0]
        (busy / 'native.json').write_text('{}', encoding='utf-8')  # a game Job without confirmed cleanup
        keep = self.workspace / ('game-install-' + cp._installation_key(current))
        removed = cp.retire_legacy_slots(current, self.workspace, keep=keep)
        self.assertTrue(busy.is_dir())
        for slot in slots[1:]:
            self.assertEqual(list(slot.iterdir()), [slot / 'game.lock'])
            self.assertFalse((self.workspace / slot.name.replace('game-install-', 'lobby-install-')).exists())
        self.assertEqual(sorted(removed), sorted(slot.name for slot in slots[1:]))
        self.assertNotIn(cp._installation_key(old), {slot.name[len('game-install-'):] for slot in slots})

    def test_cleanup_holds_the_legacy_lock_until_all_payload_is_removed(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        key = sorted(cp._legacy_installation_keys(current))[0]
        slot = self.workspace / ('game-install-' + key)
        executable = slot / 'game' / 'test.exe'
        executable.parent.mkdir(parents=True)
        executable.write_bytes(b'fixture exe')
        lock = slot / 'game.lock'
        lock.write_bytes(b'\0')
        lobby = self.workspace / ('lobby-install-' + key)
        lobby.mkdir()
        real_remove = cp.shutil.rmtree
        seen = []

        def remove_while_owned(path, *args, **kwargs):
            competing = cp._try_lock(lock)
            if competing is not None:
                competing.close()
            self.assertIsNone(competing, f'Legacy launcher could take the lock during cleanup of {path.name}')
            seen.append(path)
            return real_remove(path, *args, **kwargs)

        with patch.object(cp.shutil, 'rmtree', side_effect=remove_while_owned):
            removed = cp.retire_legacy_slots(current, self.workspace, keep=self.workspace / 'current')
        self.assertEqual(seen, [executable.parent, lobby])
        self.assertEqual(removed, [slot.name])
        self.assertEqual(list(slot.iterdir()), [lock])
        self.assertFalse(lobby.exists())
        self.assertEqual(cp.retire_legacy_slots(current, self.workspace, keep=self.workspace / 'current'), [])

    def test_a_locked_old_slot_is_left_alone(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        key = sorted(cp._legacy_installation_keys(current))[0]
        slot = self.workspace / ('game-install-' + key)
        slot.mkdir()
        handle = cp._try_lock(slot / 'game.lock')
        self.assertIsNotNone(handle)
        try:
            removed = cp.retire_legacy_slots(current, self.workspace, keep=self.workspace / 'game-install-other')
            if os.name == 'nt':  # Windows byte-range locks are per handle, so a second handle is refused
                self.assertEqual(removed, [])
                self.assertTrue(slot.is_dir())
        finally:
            handle.close()


if __name__ == '__main__':
    unittest.main()
