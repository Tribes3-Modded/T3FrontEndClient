"""The menu's game takes a changed match's community files once its last match is over (#663)."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import os
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

import phoenix_retail_start as retail
from client_preparation import OpenAssetLocked, _replace_open
from community_transport import CommunityError

TANK = 'Topaz/Content/Community/AssetPacks/TA/VEH/Beowulf/SK_VEH_Beowulf.uexp'


class MenuStaleFiles(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.top = Path(temp.name).resolve()
        self.game, self.prepared = self.top / 'kept/game', self.top / 'client-0123456789ab/game'
        for game, data in ((self.game, b'tank as published'), (self.prepared, b'tank render copy')):
            (game / TANK).parent.mkdir(parents=True)
            (game / TANK).write_bytes(data)
        self.session = retail.RetailSession(self.game, self.top / 'profile', self.top / 'exchange', 'args')
        self.session.stable = 'the kept game'
        (self.top / 'artifacts').mkdir()

    def join(self, during):
        client = SimpleNamespace(main=lambda argv, retail_join: during(retail_join))
        with patch.dict(sys.modules, client=client):
            return self.session.join([], self.top / 'artifacts')

    def test_only_the_menus_own_join_with_no_match_running_counts_as_between_matches(self):
        self.assertFalse(self.session.between_matches())  # not joining
        self.assertTrue(self.join(lambda session: session.between_matches()))
        self.session.travelling = True  # a match is loading or running
        self.assertFalse(self.join(lambda session: session.between_matches()))
        self.session.travelling = False
        self.session.stable = None  # a menu game in a folder of its own is never relaunched
        self.assertFalse(self.join(lambda session: session.between_matches()))
        self.session.stable = 'the kept game'
        self.session.stopped.set()
        self.assertFalse(self.join(lambda session: session.between_matches()))
        self.assertFalse(self.session.between_matches())

    def test_a_vehicles_off_then_vehicles_on_match_replaces_the_tank_after_the_first_match(self):
        self.join(lambda session: session.mount_match(self.prepared, [TANK]))
        self.assertTrue(os.path.samefile(self.game / TANK, self.prepared / TANK))
        self.assertEqual((self.game / TANK).read_bytes(), b'tank render copy')
        self.assertFalse(list((self.game / TANK).parent.glob('.staging-*')))

    def test_a_running_match_still_refuses_a_changed_file(self):
        self.session.travelling = True
        with self.assertRaisesRegex(ValueError, 'different revision of an open map asset'):
            self.join(lambda session: session.mount_match(self.prepared, [TANK]))
        with self.assertRaisesRegex(ValueError, 'different revision of an open map asset'):
            self.session.mount_match(self.prepared, [TANK])  # outside a join
        self.assertEqual((self.game / TANK).read_bytes(), b'tank as published')

    def test_a_file_the_game_holds_open_restarts_the_game_and_the_player_joins_again(self):
        def locked(_session):
            _replace_open(self.game / TANK, lambda path, created: (_ for _ in ()).throw(PermissionError(13, 'in use')))

        with self.assertRaisesRegex(CommunityError, 'restarting'):
            self.join(locked)
        self.assertTrue(self.session.relaunch.is_set())
        self.assertFalse(self.session.between_matches())
        self.assertEqual((self.game / TANK).read_bytes(), b'tank as published')
        self.assertTrue(issubclass(OpenAssetLocked, OSError))

    def test_a_replaced_temporary_link_is_neither_mounted_nor_deleted(self):
        original = os.link
        changed = []

        def swap(source, temporary):
            original(source, temporary)
            temporary.unlink()
            temporary.write_bytes(b'another file')
            changed.append(temporary)

        with patch('os.link', swap), self.assertRaisesRegex(ValueError, 'changed before replacement'):
            self.join(lambda session: session.mount_match(self.prepared, [TANK]))
        self.assertEqual([path.read_bytes() for path in changed], [b'another file'])
        self.assertEqual((self.game / TANK).read_bytes(), b'tank as published')
        self.assertEqual((self.prepared / TANK).read_bytes(), b'tank render copy')

    def test_failed_mount_rolls_back_only_its_own_links_and_keeps_the_original_error(self):
        link, lstat, unlink = os.link, Path.lstat, Path.unlink
        for case in ('unchanged', 'file', 'directory', 'missing', 'unreadable', 'locked', 'early', 'device', 'symlink'):
            with self.subTest(case=case):
                names = [f'Topaz/Content/Community/{case}/{n}.uexp' for n in (1, 2, 3)]
                first, second, third = [self.game / name for name in names]
                for name in names:
                    source = self.prepared / name
                    source.parent.mkdir(parents=True, exist_ok=True)
                    source.write_bytes(b'prepared')
                failure = FileExistsError('another writer won the third link')

                def mount(source, target):
                    if target == third:
                        if case in ('file', 'directory', 'missing'):
                            second.unlink()
                        if case == 'file':
                            second.write_bytes(b'unrelated')
                        if case == 'directory':
                            second.mkdir()
                        third.write_bytes(b'existing')
                        raise failure
                    link(source, target)
                    if target == second and case == 'early':
                        second.unlink()
                        second.write_bytes(b'unrelated')

                def inspect(path, *args, **kwargs):
                    info = lstat(path, *args, **kwargs)
                    if path == second and third.exists():
                        if case == 'unreadable':
                            raise PermissionError('cannot inspect second link')
                        if case in ('device', 'symlink'):
                            return SimpleNamespace(st_mode=stat.S_IFLNK if case == 'symlink' else info.st_mode,
                                                   st_dev=info.st_dev + (case == 'device'), st_ino=info.st_ino)
                    return info

                def remove(path, *args, **kwargs):
                    if path == second and case == 'locked':
                        raise PermissionError('cannot remove second link')
                    return unlink(path, *args, **kwargs)

                with patch('os.link', mount), patch.object(Path, 'lstat', inspect), patch.object(Path, 'unlink', remove):
                    with self.assertRaises(FileExistsError) as caught:
                        self.join(lambda session: session.mount_match(self.prepared, names))
                self.assertIs(caught.exception, failure)
                self.assertFalse(first.exists())
                self.assertEqual(third.read_bytes(), b'existing')
                if case in ('file', 'early'):
                    self.assertEqual(second.read_bytes(), b'unrelated')
                elif case == 'directory':
                    self.assertTrue(second.is_dir())
                elif case in ('unreadable', 'locked', 'device', 'symlink'):
                    self.assertTrue(second.samefile(self.prepared / names[1]))
                else:
                    self.assertFalse(second.exists())

    # Guards FIX(menu-retire-old-pack-files) T3BackEndServer#919.
    def upgraded_pack(self):
        """The menu's game holds TA-VEH 2026.12.19.001's names; this match stages 2026.12.20.001's."""
        beowulf = 'Topaz/Content/Community/AssetPacks/TA/VEH/Beowulf/'
        old = [beowulf + 'M_AssaultTank.uasset', beowulf + 'Textures/Old/T_Old.uexp']
        new = beowulf + 'M_Beowulf.uasset'
        kept = ['Topaz/Content/Community/AssetPacks/TA/BASE/Generator/SK_Generator.uasset',  # a pack not staged now
                'Topaz/Content/Maps/Community/Other/Other.umap']  # another map's files
        for name in old + kept:
            (self.game / name).parent.mkdir(parents=True, exist_ok=True)
            (self.game / name).write_bytes(b'old')
        (self.prepared / new).write_bytes(b'new')
        (self.prepared / TANK).write_bytes(b'tank as published')  # unchanged bytes, linked or not
        return old, new, kept

    def test_an_upgraded_pack_leaves_none_of_its_old_files_after_the_first_match(self):
        old, new, kept = self.upgraded_pack()
        self.join(lambda session: session.mount_match(self.prepared, [TANK, new]))
        for name in old:
            self.assertFalse((self.game / name).exists(), name)
        self.assertFalse((self.game / 'Topaz/Content/Community/AssetPacks/TA/VEH/Beowulf/Textures').exists())
        self.assertEqual((self.game / new).read_bytes(), b'new')
        self.assertEqual((self.game / TANK).read_bytes(), b'tank as published')
        for name in kept:
            self.assertEqual((self.game / name).read_bytes(), b'old', name)
        folder = self.game / 'Topaz/Content/Community/AssetPacks/TA/VEH/Beowulf'
        self.assertEqual({p.name for p in folder.iterdir()}, {'M_Beowulf.uasset', 'SK_VEH_Beowulf.uexp'})

    def test_a_running_match_keeps_an_old_pack_file_and_refuses(self):
        old, new, _kept = self.upgraded_pack()
        self.session.travelling = True
        with self.assertRaisesRegex(ValueError, 'different revision of an open map asset'):
            self.join(lambda session: session.mount_match(self.prepared, [TANK, new]))
        for name in old:
            self.assertEqual((self.game / name).read_bytes(), b'old', name)
        self.assertFalse((self.game / new).exists())  # what this join linked is taken back

    def test_an_old_pack_file_the_game_holds_open_restarts_the_game(self):
        old, new, _kept = self.upgraded_pack()
        unlink = Path.unlink

        def held(path, *args, **kwargs):
            if path.name == 'M_AssaultTank.uasset':
                raise PermissionError(13, 'in use')
            return unlink(path, *args, **kwargs)

        with patch.object(Path, 'unlink', held), self.assertRaisesRegex(CommunityError, 'restarting'):
            self.join(lambda session: session.mount_match(self.prepared, [TANK, new]))
        self.assertTrue(self.session.relaunch.is_set())
        self.assertTrue((self.game / old[0]).exists())

    def test_the_monitor_closes_the_game_and_marks_the_run_for_a_relaunch(self):
        artifact = self.top / 'run'
        artifact.mkdir()

        def host(run, command, root, env, artifact_path, *, menu_workdir, retail_session):
            retail_session.relaunch.set()
            deadline = time.monotonic() + 5
            while not (artifact_path / retail.CANCEL).exists() and time.monotonic() < deadline:
                time.sleep(.05)
            return {'status': 'cancelled_by_owner_request', 'exit_code': 1}

        with patch.object(retail, 'window_commands', return_value=''):
            result, quit_requested = retail._start_game(self.top, self.game, '/Game/Menu', self.top / 'profile',
                                                        artifact, self.top / 'exchange', host)
        self.assertEqual(result['status'], 'cancelled_by_owner_request')
        self.assertFalse(quit_requested)
        self.assertTrue(retail.relaunched(artifact))
        self.assertTrue((artifact / retail.CANCEL).is_file())


if __name__ == '__main__':
    unittest.main()
