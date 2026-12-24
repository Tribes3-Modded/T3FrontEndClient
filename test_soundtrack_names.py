"""Soundtrack names follow the source game's own (#794)."""
from pathlib import Path
import unittest

from map_soundtracks import REMOTE_TRACKS, TRACKS, local_tracks, playlists

# Tribes 2's own music files (GameData/base/music).
T2_MUSIC = ('badlands', 'desert', 'ice', 'lush', 'volcanic')


class SoundtrackNameTests(unittest.TestCase):
    def test_every_tribes_2_track_routes_by_its_own_name(self):
        routes = playlists()
        for name in T2_MUSIC:
            self.assertEqual(routes[f't2_{name}'], (f't2-{name}.mp3',))
        self.assertNotIn('t2_volcano', routes)

    def test_every_track_can_be_downloaded(self):
        self.assertEqual(set(TRACKS), set(REMOTE_TRACKS))

    def test_a_package_holding_the_former_name_still_plays_it(self):
        root = Path('install')
        found = local_tracks(root, {'music/t2-volcano.mp3', 'music/t2-lush.mp3'})
        self.assertEqual(found, {'t2-volcanic.mp3': root / 'music' / 't2-volcano.mp3',
                                 't2-lush.mp3': root / 'music' / 't2-lush.mp3'})
        self.assertEqual(local_tracks(root, {'music/t2-volcanic.mp3'}),
                         {'t2-volcanic.mp3': root / 'music' / 't2-volcanic.mp3'})
        # A package holding both names plays the track's own (review of ae7fe05).
        self.assertEqual(local_tracks(root, {'music/t2-volcano.mp3', 'music/t2-volcanic.mp3'}),
                         {'t2-volcanic.mp3': root / 'music' / 't2-volcanic.mp3'})


if __name__ == '__main__':
    unittest.main()
