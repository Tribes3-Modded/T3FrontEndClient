"""#491: the flag marker size is saved as the real percent, and every reader takes that one value."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from lupa.lua54 import LuaRuntime

import player_profile
from player_profile import (ProfileError, load_flag_marker_percent, save_flag_marker_percent,
                            snap_flag_marker_percent)

SOURCE = Path(__file__).with_name('lua') / 'client.lua'


def live_scale(path):
    """The scale the game's live reread takes from ``path``: the shipped reader, run on its own."""
    source = SOURCE.read_text(encoding='utf-8')
    start = source.index('    local markerScale=1.0\n')
    end = source.index('        report(\'FLAG_MARKER_SIZE_CHANGED|size=\'..markerScale)', start)
    reader = source[start:end].replace('local markerSizeFile=nil', f'local markerSizeFile={json.dumps(path)}', 1)
    return LuaRuntime().execute('local os={time=function() return 1 end}\n' + reader
                                + '\n        end\n    follow_saved_size()\n    return markerScale')


class FlagMarkerPercent(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        patcher = patch('player_profile.user_profile_root', return_value=self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.file = self.root / player_profile.FLAG_MARKER_SIZE_FILE

    def test_every_slider_position_saves_the_percent_the_join_and_the_live_reread_both_use(self):
        for percent in (25, 37, 50, 61, 75, 100):  # the notches and values between them
            with self.subTest(percent=percent):
                save_flag_marker_percent(percent)
                self.assertEqual(json.loads(self.file.read_text()), {'sizePercent': percent})
                cold = load_flag_marker_percent() / 100  # client_entry: the scale written at join
                self.assertEqual(cold, percent / 100)
                self.assertEqual(live_scale(self.file.as_posix()), cold)

    def test_only_the_four_sizes_can_be_saved(self):
        for value in (0, 1, 4, 24, 101, True, 50.0, '50'):
            with self.subTest(value=value), self.assertRaises(ProfileError):
                save_flag_marker_percent(value)

    def test_the_slider_snaps_to_a_notch_when_near_one(self):
        self.assertEqual([snap_flag_marker_percent(value) for value in (47, 48, 53, 54, 46, 72.6, 26, 29, 99, 96)],
                         [50, 50, 50, 54, 46, 75, 25, 29, 100, 96])
        self.assertEqual([snap_flag_marker_percent(value) for value in (5, 140, 36.6)], [25, 100, 37])

    def test_an_old_step_file_is_converted_once_and_written_back(self):
        for step, percent in ((1, 25), (2, 50), (3, 75), (4, 100)):
            with self.subTest(step=step):
                self.file.write_text(str(step), encoding='ascii')
                self.assertEqual(live_scale(self.file.as_posix()), 1.0)  # the game never reads a step as a size
                self.assertEqual(load_flag_marker_percent(), percent)
                self.assertEqual(json.loads(self.file.read_text()), {'sizePercent': percent})
                self.assertEqual(live_scale(self.file.as_posix()), percent / 100)

    def test_a_missing_or_unreadable_file_is_full_size_and_left_alone(self):
        self.assertEqual(load_flag_marker_percent(), 100)
        for raw in ('junk', '{"sizePercent": 20}', '{"sizePercent": 101}', '{"sizePercent": 50.5}', '9', 'true'):
            with self.subTest(raw=raw):
                self.file.write_text(raw, encoding='ascii')
                self.assertEqual(load_flag_marker_percent(), 100)
                self.assertEqual(self.file.read_text(), raw)


if __name__ == '__main__':
    unittest.main()
