"""The map ZIP import's line, bar, time left and result list (T3FrontEndClient#1106). Windowless."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import unittest

from desktop_launcher import MapImportProgress, time_left


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class MapImportProgressTest(unittest.TestCase):
    def test_the_line_names_the_map_which_of_how_many_the_step_and_files(self):
        progress = MapImportProgress()
        progress.plan([f'map{n}' for n in range(42)], {})
        for n in range(3):
            progress.begin_map(f'map{n}', f'Map {n}')
            progress.end_map(installed=True)
        progress.begin_map('map3', 'Bella Omega')
        self.assertEqual(progress.snapshot((1200, 3400))['text'],
                         'Bella Omega, map 4 of 42: checking files (1,200 of 3,400)')
        progress.set_step('unpacking files')
        self.assertEqual(progress.snapshot()['text'], 'Bella Omega, map 4 of 42: unpacking files')
        self.assertEqual(progress.snapshot()['map'], 'map3')
        self.assertEqual(progress.snapshot()['finished'], ('map0', 'map1', 'map2'))
        progress.cancel.set()
        self.assertTrue(progress.snapshot()['text'].startswith('Cancelling after the current file'))

    def test_one_bar_for_the_whole_import_weighted_by_map_size(self):
        progress = MapImportProgress()
        progress.plan(['small', 'large', 'unknown'], {'small': 100, 'large': 900})
        self.assertEqual(progress.snapshot()['fraction'], 0)
        progress.begin_map('small', 'Small')
        self.assertAlmostEqual(progress.snapshot((1, 2))['fraction'], 50 / 1500)
        progress.end_map()
        progress.begin_map('large', 'Large')
        self.assertAlmostEqual(progress.snapshot((1, 2))['fraction'], (100 + 450) / 1500)
        progress.end_map()
        progress.begin_map('unknown', 'Unknown')  # weighs the average of the known sizes
        progress.end_map()
        self.assertEqual(progress.snapshot()['fraction'], 1)

    def test_a_deferred_map_is_counted_once(self):
        progress = MapImportProgress()
        progress.plan(['store', 'server'], {})
        progress.begin_map('store', 'Store map')
        progress.defer()
        progress.begin_map('server', 'Server map')
        self.assertIn('map 1 of 2', progress.snapshot()['text'])
        progress.end_map()
        progress.begin_map('store', 'Store map')
        self.assertIn('map 2 of 2', progress.snapshot()['text'])
        progress.end_map()
        self.assertEqual((progress.ended, progress.snapshot()['fraction']), (2, 1))

    def test_time_left_shows_once_two_maps_had_work_and_skips_do_not_count(self):
        clock = Clock()
        progress = MapImportProgress(clock=clock)
        progress.plan(['a', 'b', 'c', 'd'], {'a': 100, 'b': 100, 'c': 100, 'd': 100})
        progress.begin_map('a', 'A')
        progress.end_map(worked=False)  # already there
        clock.now = 60
        progress.begin_map('b', 'B')
        progress.end_map()
        self.assertIsNone(progress.snapshot()['left'])
        clock.now = 120
        progress.begin_map('c', 'C')
        progress.end_map()
        self.assertAlmostEqual(progress.snapshot()['left'], 60)  # 200 bytes in 120 s, 100 to go
        self.assertEqual(time_left(progress.snapshot()['left']), 'about 1 min left')

    def test_time_left_words(self):
        self.assertEqual(time_left(None), '')
        self.assertEqual(time_left(20), 'less than a minute left')
        self.assertEqual(time_left(45 * 60), 'about 45 min left')
        self.assertEqual(time_left(3 * 3600), 'about 3.0 h left')


class ResultListTest(unittest.TestCase):
    def test_installed_already_there_and_not_installed_with_the_reason(self):
        from desktop_launcher import MAP_IMPORT_REASONS_SHOWN, map_import_summary

        rejected = [f'Map {n}: The ZIP is missing a file.' for n in range(MAP_IMPORT_REASONS_SHOWN + 2)]
        text = map_import_summary({'installed': ['Bella Omega'], 'skipped': ['Arx Novena', 'Air Arena'],
                                   'rejected': rejected})
        self.assertIn('Installed (1) — Bella Omega', text)
        self.assertIn('Already there (2) — Arx Novena, Air Arena', text)
        self.assertIn(f'Not installed ({len(rejected)}):', text)
        self.assertIn('  Map 0: The ZIP is missing a file.', text)
        self.assertNotIn(f'Map {MAP_IMPORT_REASONS_SHOWN}:', text)
        self.assertIn('and 2 more, listed in launcher.log', text)

    def test_another_version_has_its_own_line_apart_from_errors(self):
        from desktop_launcher import map_import_summary

        text = map_import_summary({'installed': [], 'skipped': [], 'rejected': ['Bad: The ZIP file is damaged.'],
                                   'notice': ['This ZIP has another version than this server of 17 of its maps.'],
                                   'other version': ['Canyon: 4,512 of 4,560 files from the ZIP, the rest downloads '
                                                     'when you join']})
        lines = text.split('\n')
        self.assertEqual(lines[0], 'This ZIP has another version than this server of 17 of its maps.')
        self.assertIn('Other version in the ZIP (1):', lines)
        self.assertIn('  Canyon: 4,512 of 4,560 files from the ZIP, the rest downloads when you join', lines)
        self.assertLess(lines.index('Other version in the ZIP (1):'), lines.index('Not installed (1):'))
        self.assertNotIn('Notice', text)

    def test_a_cancelled_import_says_what_was_left_and_that_finished_maps_stay(self):
        from desktop_launcher import map_import_summary

        text = map_import_summary({'installed': ['Bella Omega'], 'skipped': [], 'rejected': [],
                                   'cancelled': ['40 of 42 maps']})
        self.assertTrue(text.startswith('Import cancelled: 40 of 42 maps not imported. '
                                        'The maps already finished stay.'))
        self.assertNotIn('Cancelled (', text)


if __name__ == '__main__':
    unittest.main()
