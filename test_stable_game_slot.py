"""One game slot per install and channel, not per release folder (#228, a regression of #6)."""
from hashlib import sha256
import json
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
        legacy = sorted(cp._legacy_installations(current))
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

    def test_deleted_release_slots_need_local_ownership_evidence(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        stable = code_set(self.base, 'stable', '2026.12.02.011')
        other = Path(self.temp.name) / 'Different install' / 'releases' / 'test-v2026.12.01.002'
        keep = self.workspace / ('game-install-' + cp._installation_key(current))
        cases = (
            ('prepared', self.base / 'releases' / 'test-v2026.12.01.001', True),
            ('game only', self.base / 'releases' / 'v2026.12.01.002', True),
            ('unrelated marker path', self.base / 'releases' / 'v2026.12.01.005', False),
            ('lobby only', self.base / 'releases' / 'test-v2026.12.01.003', True),
            ('unknown', self.base / 'releases' / 'test-v2026.12.01.004', False),
            ('other install', other, False),
            ('current Stable', stable, False),
        )
        fixtures = []
        for kind, package, removed in cases:
            key = cp._installation_key(package) if kind == 'current Stable' else cp._legacy_key(package)
            slot = self.workspace / ('game-install-' + key)
            game = slot / 'game'
            lobby = self.workspace / ('lobby-install-' + key)
            if kind != 'lobby only':
                game.mkdir(parents=True)
                (game / 'test.exe').write_bytes(b'exe')
            if kind in ('game only', 'unrelated marker path'):
                adapter = game / cp.REL / 'ue4ss/Mods/CommunityLauncher/Scripts/main.lua'
                adapter.parent.mkdir(parents=True)
                # The per-release slot format predates the inline HUD policy.
                # Only the legacy loader is proof, never a path used by radar.
                output = json.dumps((lobby / 'events.txt').as_posix())
                marker = json.dumps((package / 'lua/flag_markers.lua').as_posix())
                source = f'local OUTPUT={output}\n'
                if kind == 'game only':
                    source += f'  local factory=false and enabled_flag_markers or assert(loadfile({marker}))()\n'
                else:
                    source += f'local filename=tostring({marker})\n'
                adapter.write_text(source, encoding='utf-8')
            elif kind != 'unknown':
                lobby.mkdir()
                prepared = dict(contract=cp.CONTRACT, root=str(package), run=str(lobby),
                                workspace=str(self.workspace), stable_game=str(game))
                (lobby / 'prepared.json').write_text(json.dumps(prepared), encoding='utf-8')
            fixtures.append((kind, slot, lobby, removed))

        removed_slots = cp.retire_legacy_slots(current, self.workspace, keep=keep)
        for kind, slot, lobby, removed in fixtures:
            with self.subTest(kind=kind):
                self.assertEqual(slot.name in removed_slots, removed)
                if removed:
                    self.assertEqual(list(slot.iterdir()), [slot / 'game.lock'])
                    self.assertFalse(lobby.exists())
                else:
                    self.assertTrue((slot / 'game' / 'test.exe').is_file())

    def test_cleanup_retries_after_removing_the_only_legacy_ownership_evidence(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        previous = self.base / 'releases' / 'test-v2026.12.01.001'
        key = cp._legacy_key(previous)
        slot = self.workspace / ('game-install-' + key)
        game = slot / 'game'
        lobby = self.workspace / ('lobby-install-' + key)
        adapter = game / cp.REL / 'ue4ss/Mods/CommunityLauncher/Scripts/main.lua'
        adapter.parent.mkdir(parents=True)
        output = json.dumps((lobby / 'events.txt').as_posix())
        flag_markers = json.dumps((previous / 'lua/flag_markers.lua').as_posix())
        adapter.write_text(f'local OUTPUT={output}\nassert(loadfile({flag_markers}))()\n', encoding='utf-8')
        executable = game / cp.EXECUTABLE
        executable.write_bytes(b'fixture exe')
        keep = self.workspace / ('game-install-' + cp._installation_key(current))

        def interrupted_removal(tree):
            self.assertEqual(tree, game)
            adapter.unlink()
            raise PermissionError('A scanner still has the game executable open')

        with patch.object(cp.shutil, 'rmtree', side_effect=interrupted_removal):
            self.assertEqual(cp.retire_legacy_slots(current, self.workspace, keep=keep), [])
        self.assertTrue(executable.is_file())
        self.assertFalse(adapter.exists())

        self.assertEqual(cp.retire_legacy_slots(current, self.workspace, keep=keep), [slot.name])
        self.assertEqual(list(slot.iterdir()), [slot / 'game.lock'])

    def test_deleted_release_never_follows_a_lobby_directory_link(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        previous = self.base / 'releases' / 'test-v2026.12.01.001'
        key = cp._legacy_key(previous)
        slot = self.workspace / ('game-install-' + key)
        game = slot / 'game'
        game.mkdir(parents=True)
        lobby = self.workspace / ('lobby-install-' + key)
        external = Path(self.temp.name) / 'other files'
        external.mkdir()
        prepared = dict(contract=cp.CONTRACT, root=str(previous), run=str(lobby),
                        workspace=str(self.workspace), stable_game=str(game))
        external_receipt = external / 'prepared.json'
        external_receipt.write_text(json.dumps(prepared), encoding='utf-8')
        try:
            lobby.symlink_to(external, target_is_directory=True)
        except OSError:
            if os.name != 'nt':
                raise
            import _winapi
            _winapi.CreateJunction(str(external), str(lobby))

        removed = cp.retire_legacy_slots(current, self.workspace, keep=self.workspace / 'other')
        self.assertEqual(removed, [])
        self.assertTrue(game.is_dir())
        self.assertTrue(external_receipt.is_file())

    def test_cleanup_holds_the_legacy_lock_until_all_payload_is_removed(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        key = sorted(cp._legacy_installations(current))[0]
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

    def test_legacy_marker_requires_matching_terminal_empty_job(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        keep = self.workspace / ('game-install-' + cp._installation_key(current))
        cases = {
            'confirmed': {},
            'still running': {'status': 'running'},
            'owned child remains': {'job_active_processes_after_cleanup': 1},
            'different launch': {'argv': ['different-launch']},
            'different working directory': {'cwd': str(self.workspace)},
            'missing receipt': None,
        }
        for number, (case, overrides) in enumerate(cases.items(), 20):
            with self.subTest(case=case):
                previous = code_set(self.base, 'test', f'2026.12.02.{number:03}')
                key = sha256(os.path.normcase(str(previous)).encode('utf-8')).hexdigest()[:24]
                slot = self.workspace / ('game-install-' + key)
                game = slot / 'game'
                executable = game / cp.EXECUTABLE
                executable.parent.mkdir(parents=True)
                executable.write_bytes(b'fixture exe')
                lobby = self.workspace / ('lobby-install-' + key)
                execution = lobby / 'execution' / 'execution.json'
                execution.parent.mkdir(parents=True)
                argv = [str(executable), '-REAResearchScope=legacy-test']
                marker = slot / 'native.json'
                marker.write_text(json.dumps({'run': str(lobby), 'argv': argv}), encoding='utf-8')
                if overrides is not None:
                    receipt = {
                        'argv': argv, 'cwd': str(game), 'status': 'terminal',
                        'assigned_suspended': True, 'job_active_processes_after_cleanup': 0,
                    }
                    execution.write_text(json.dumps({**receipt, **overrides}), encoding='utf-8')

                removed = cp.retire_legacy_slots(current, self.workspace, keep=keep)
                if case == 'confirmed':
                    self.assertIn(slot.name, removed)
                    self.assertEqual(list(slot.iterdir()), [slot / 'game.lock'])
                    self.assertFalse(lobby.exists())
                else:
                    self.assertNotIn(slot.name, removed)
                    self.assertTrue(executable.is_file())
                    self.assertTrue(marker.is_file())

    def test_orphaned_marker_accepts_only_the_matching_desktop_job(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        for number, wrong_package in enumerate((False, True), 1):
            with self.subTest(wrong_package=wrong_package):
                old = self.base / 'releases' / f'test-v2026.12.01.{number:03}'
                key = cp._legacy_key(old)
                slot = self.workspace / ('game-install-' + key)
                lobby = self.workspace / ('lobby-install-' + key)
                game = slot / 'game'
                game.mkdir(parents=True)
                lobby.mkdir()
                prepared = dict(contract=cp.CONTRACT, root=str(old), run=str(lobby),
                                workspace=str(self.workspace), stable_game=str(game))
                (lobby / 'prepared.json').write_text(json.dumps(prepared), encoding='utf-8')
                owner = current if wrong_package else old
                argv = [str(owner/'python/python.exe'), '-I', '-B', str(owner/'client.py'),
                        '--workspace', str(self.workspace)]
                control = self.workspace / 'desktop-control' / f'{number:032x}' / 'owner' / 'execution.json'
                control.parent.mkdir(parents=True)
                receipt = dict(argv=argv, cwd=str(owner), status='terminal', pid=1234,
                               assigned_suspended=True, job_active_processes_after_cleanup=0)
                control.write_text(json.dumps(receipt), encoding='utf-8')
                desktop = dict(argv=argv, pid=receipt['pid'], path=str(control))
                reservation = dict(argv=[str(game / cp.EXECUTABLE)], run=str(lobby), desktop=desktop)
                (slot / 'native.json').write_text(json.dumps(reservation), encoding='utf-8')

                removed = cp.retire_legacy_slots(current, self.workspace, keep=self.workspace / 'current')
                self.assertEqual(slot.name in removed, not wrong_package)
                self.assertEqual(game.exists(), wrong_package)

    def test_a_locked_old_slot_is_left_alone(self):
        current = code_set(self.base, 'test', '2026.12.02.011')
        key = sorted(cp._legacy_installations(current))[0]
        slot = self.workspace / ('game-install-' + key)
        (slot / 'game').mkdir(parents=True)
        handle = cp._try_lock(slot / 'game.lock')
        self.assertIsNotNone(handle)
        try:
            removed = cp.retire_legacy_slots(current, self.workspace, keep=self.workspace / 'game-install-other')
            self.assertEqual(removed, [])
            self.assertTrue((slot / 'game').is_dir())
        finally:
            handle.close()


if __name__ == '__main__':
    unittest.main()
