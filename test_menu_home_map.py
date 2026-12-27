"""Guards for menu-home-map-local-copy (#929): the in-game menu starts on a server that lacks its home map.

Dev Starter 2026.12.26.004 opened the classic launcher with "The server map catalog does not contain
DMW_Airarena_TA." The home map plays only on this PC, so the Starter's own copy is enough."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import phoenix_retail_start as retail
from community_transport import CommunityError

HOME = 'DMW_Airarena_TA'
C1, M1, R1 = 'c' * 64, 'd' * 64, 'e' * 64
C2, M2, R2 = '1' * 64, '2' * 64, '3' * 64


class HomeMapTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name)
        (self.top / 'package-manifest.json').write_text('{"files": []}')
        self.sessions = {}
        self.lines = []

    def receipt(self, name, revision, manifest_hash, content_hash):
        path = self.top / name
        path.write_text(json.dumps({'revision': revision, 'manifestHash': manifest_hash}))
        self.sessions[revision] = {HOME: content_hash}
        return path

    def sync(self, *, listed=True, index=(), receipts=(), sync_map=None):
        sync = Mock(session_enabled=listed, store=listed, progress=None, package=self.top)
        sync.map_index.return_value = list(index)
        sync.revision_for.return_value = R1
        sync._receipt_paths.return_value = list(receipts)

        def cached(revision, _package):
            if revision not in self.sessions:
                raise OSError('no cached file list')
            return b'raw', ({}, {}, self.sessions[revision], None)
        sync._cached_session.side_effect = cached
        sync.sync_map.side_effect = sync_map or (lambda map_id, content, manifest: {M1: R1, M2: R2}[manifest])
        return sync

    def start(self, sync, content_hash):
        with (patch('builtins.print', lambda *line, **_: self.lines.append(line[0])),
              patch.object(retail, 'tell'), patch.object(retail, 'check_release'),
              patch.dict('sys.modules', {'direct_client': SimpleNamespace(
                  preferred_group_lobby=lambda _: (Mock(), None))}),
              patch('map_sync.MapSync', return_value=sync),
              patch('map_sync.load_overlay', return_value=([], {HOME: content_hash}, {HOME: {}}, False)),
              patch('verified_file_cache.verify_package', return_value={}),
              patch('community_maps.custom_definitions',
                    return_value={HOME: SimpleNamespace(package='/Game/Home')})):
            return retail._store_map(self.top, self.top / 'workspace', HOME, 'Air Arena')

    def test_a_server_that_lists_the_home_map_is_used_as_before(self):
        sync = self.sync(index=[{'id': HOME, 'contentHash': C1, 'manifestHash': M1}])
        self.assertEqual(self.start(sync, C1)[-1], '/Game/Home')
        sync.revision_for.assert_called_once_with(HOME, C1, M1)
        sync.sync_map.assert_not_called()

    def test_guard_a_server_without_the_home_map_uses_this_pcs_copy(self):
        sync = self.sync(receipts=[self.receipt(f'map-{HOME}.json', R1, M1, C1)])
        self.assertEqual(self.start(sync, C1)[-1], '/Game/Home')
        # The same check as a listed map: files against the recorded list, missing ones from the map store.
        sync.sync_map.assert_called_once_with(HOME, C1, M1)
        sync.revision_for.assert_not_called()

    def test_guard_a_server_without_map_sessions_uses_this_pcs_copy_too(self):
        sync = self.sync(listed=False, receipts=[self.receipt(f'map-{HOME}.json', R1, M1, C1)])
        self.assertEqual(self.start(sync, C1)[-1], '/Game/Home')
        sync.map_index.assert_not_called()
        sync.sync_map.assert_called_once_with(HOME, C1, M1)

    def test_a_copy_with_missing_files_is_completed_by_its_own_hashes(self):
        completed = []

        def sync_map(map_id, content, manifest):
            completed.append((map_id, content, manifest))  # sync_map fetches what is missing from the map store
            return R1
        sync = self.sync(receipts=[self.receipt(f'map-{HOME}.json', R1, M1, C1)], sync_map=sync_map)
        self.start(sync, C1)
        self.assertEqual(completed, [(HOME, C1, M1)])

    def test_guard_an_older_cached_version_is_tried_when_the_last_one_cannot_be_used(self):
        last = self.receipt(f'map-{HOME}.json', R1, M1, C1)
        older = self.receipt(f'map-{HOME}-{M2}.json', R2, M2, C2)

        def sync_map(map_id, content, manifest):
            if manifest == M1:  # its file list can't be read, so it asks the server, which lacks the map
                raise CommunityError('Map update failed. Not found.')
            return R2
        sync = self.sync(receipts=[last, older], sync_map=sync_map)
        self.assertEqual(self.start(sync, C2)[-1], '/Game/Home')
        self.assertIn(f'MENU_HOME_COPY_UNUSABLE|map={HOME}|reason=CommunityError', self.lines)

    def test_guard_no_usable_copy_says_what_to_do(self):
        missing = ("The in-game menu needs the map Air Arena. This server doesn't have it, and it isn't on this PC "
                   'yet. Connect once to a server that has it.')
        unusable = ("The in-game menu needs the map Air Arena. This server doesn't have it, and the copy on this PC "
                    "couldn't be checked or completed. Try again, or connect to a server that has it.")
        for receipts, sync_map, message in (
                ([], None, missing),  # never downloaded
                ([self.receipt(f'map-{HOME}.json', R1, M1, C1)],
                 Mock(side_effect=CommunityError('Map update failed. Not found.')), unusable),  # not completable
        ):
            with self.subTest(receipts=len(receipts)):
                sync = self.sync(receipts=receipts, sync_map=sync_map)
                with self.assertRaises(RuntimeError) as caught:
                    self.start(sync, C1)
                self.assertEqual(str(caught.exception), message)
                self.assertNotIn('classic launcher', message)

    def test_a_receipt_without_a_cached_file_list_is_skipped(self):
        path = self.top / f'map-{HOME}.json'
        path.write_text(json.dumps({'revision': R1, 'manifestHash': M1}))  # no cached session for R1
        sync = self.sync(receipts=[path])
        with self.assertRaisesRegex(RuntimeError, '^The in-game menu needs the map Air Arena'):
            self.start(sync, C1)
        sync.sync_map.assert_not_called()

    def test_the_home_label_comes_from_the_menu_scenes(self):
        with patch.object(retail, '_store_map') as store:
            retail._home_map(self.top, self.top, HOME, 'default')
        store.assert_called_once_with(self.top, self.top, HOME, 'Air Arena')


if __name__ == '__main__':
    unittest.main()
