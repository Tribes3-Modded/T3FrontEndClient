import unittest

from map_sync_contract import SESSION_VERSION, session_index


def index(tag):
    row = {'id': 'DMW_ArxNovena_TA', 'label': 'ArxNovena TA v010', 'gameTag': tag, 'bytes': 1, 'fileCount': 1,
           'contentHash': 'a' * 64, 'manifestHash': 'b' * 64, 'hasObjectives': True}
    return {'format': SESSION_VERSION, 'maps': [row], 'coreHash': 'c' * 64}


class MapGameTagTest(unittest.TestCase):
    def test_any_short_game_tag_is_accepted(self):
        # A host may name a game this Starter has never seen; the map list must still load (Dec 4).
        for tag in ('T1', 'T2', 'T3', 'TA', 'TV', 'Community', 'T4'):
            self.assertEqual(session_index(index(tag))[0]['gameTag'], tag)

    def test_malformed_game_tags_are_rejected(self):
        for tag in ('', 'T A', 'T/A', 'x' * 13, None, 3):
            with self.assertRaises(ValueError):
                session_index(index(tag))


if __name__ == '__main__':
    unittest.main()
