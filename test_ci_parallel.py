"""The parallel launcher covers exactly the discovered suite in private worker directories."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / 'tools'))
import ci_parallel as ci  # noqa: E402


class ParallelTests(unittest.TestCase):
    def test_new_modules_are_scheduled_once_and_map_cache_runs_in_its_own_batch(self):
        modules = {'slow', 'fast', 'new', 'test_map_sync'}
        groups = ci.partition(modules, 2, {'slow': 10, 'fast': 3, 'unused': 100})
        self.assertEqual(groups, [['slow'], ['fast', 'new'], ['test_map_sync']])
        self.assertEqual(ci.partition({'new'}, 5, {}), [['new']])

    def test_missing_or_invalid_timing_hints_do_not_select_tests(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'times.json'
            self.assertEqual(ci.timings(path), {})
            path.write_text('{', encoding='utf-8')
            self.assertEqual(ci.timings(path), {})
            path.write_text('{"negative": -1, "bad": "2", "valid": 4}', encoding='utf-8')
            self.assertEqual(ci.timings(path), {'valid': 4})

    def test_every_id_must_start_once_and_report_one_outcome(self):
        ids = ['a', 'b']
        results = [('a', 'ok'), ('b', 'skipped')]
        ci.validate(ids, ['b', 'a'], results)
        for starts, outcomes in [(['a'], results), (['a', 'a'], results), (ids, results[:1]),
                                 (ids, [results[0]] * 2), (ids, [results[0], ('b', 'error')])]:
            with self.subTest(starts=starts, outcomes=outcomes), self.assertRaises(RuntimeError):
                ci.validate(ids, starts, outcomes)

    def test_loader_error_empty_run_and_duplicate_ids_stop_discovery(self):
        for items, errors in [([self], ['bad import']), ([], []), ([self, self], [])]:
            with self.subTest(errors=errors, size=len(items)), patch.object(ci.unittest, 'TestLoader') as loader:
                loader.return_value.discover.return_value = unittest.TestSuite(items)
                loader.return_value.errors = errors
                with self.assertRaises(RuntimeError):
                    ci.discover()

    def test_workers_have_separate_temp_and_profile_paths(self):
        with tempfile.TemporaryDirectory() as root:
            children = [Path(root) / name for name in ('one', 'two')]
            for path in children:
                path.mkdir()
            a, b = map(ci.environment, children)
            for key in ('TEMP', 'TMP', 'TMPDIR', 'HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA'):
                self.assertNotEqual(a[key], b[key])
                self.assertTrue(Path(a[key]).is_relative_to(children[0]))
                self.assertTrue(Path(b[key]).is_dir())
            self.assertEqual(a['PATH'], os.environ['PATH'])
            self.assertEqual(a['HOME'], a['USERPROFILE'])

    def test_cache_batch_requires_real_space_on_its_temp_volume(self):
        with patch.object(ci.shutil, 'disk_usage') as usage:
            folder = Path('scratch')
            usage.return_value.free = 4 * 1024**3
            with self.assertRaises(RuntimeError):
                ci.check_space(folder)
            usage.assert_called_once_with(folder)
            usage.return_value.free += 1
            ci.check_space(folder)


if __name__ == '__main__':
    unittest.main()
