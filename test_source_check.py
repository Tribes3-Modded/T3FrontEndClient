"""The SOURCE_CHECK line: why the base game was checked again, or that the earlier check was reused (#1052).

The line only reports verify_game's reuse rule; these tests also prove a changed game file is still noticed."""
import hashlib
import importlib.util
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent


def load(relative):
    spec = importlib.util.spec_from_file_location('source_check_' + relative.replace('/', '_')[:-3], HERE / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha(data):
    return hashlib.sha256(data).hexdigest()


class SourceCheckTest(unittest.TestCase):
    COPY = 'client_support.py'

    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.support = load(self.COPY)
        self.package, self.source, self.workspace = (self.base / name for name in ('package', 'game', 'work'))
        for folder in (self.package, self.workspace):
            folder.mkdir()
        files = {'Topaz/Binaries/Win64/TribesRivals.exe': b'game exe', 'Topaz/Content/Base.upk': b'base content',
                 'Topaz/Content/Other.upk': b'other content'}
        for name, data in files.items():
            (self.source / name).parent.mkdir(parents=True, exist_ok=True)
            (self.source / name).write_bytes(data)
        manifest = {'files': [{'path': name, 'bytes': len(data), 'sha256': sha(data)} for name, data in files.items()],
                    'executable_sha256': sha(files['Topaz/Binaries/Win64/TribesRivals.exe'])}
        (self.package / 'base-game-manifest.json').write_text(json.dumps(manifest))
        self.support.ROOT = self.package
        self.digest = patch.object(self.support, 'digest', lambda path: sha(Path(path).read_bytes()))
        self.digest.start()
        self.addCleanup(self.digest.stop)

    def check(self, force=False):
        output = io.StringIO()
        with redirect_stdout(output):
            self.support.verify_game(self.source, self.workspace, force)
        lines = [line for line in output.getvalue().splitlines() if line.startswith('SOURCE_CHECK|')]
        self.assertEqual(len(lines), 1, output.getvalue())
        return lines[0], 'Verifying original game files' in output.getvalue()

    def cache(self):
        return self.workspace / 'verified-source.json'

    def edit_cache(self, change):
        record = json.loads(self.cache().read_text())
        change(record)
        self.cache().write_text(json.dumps(record))

    def test_first_start_says_no_cache(self):
        line, hashed = self.check()
        self.assertTrue(line.startswith('SOURCE_CHECK|full|reason=no-cache|age_hours=none|'), line)
        self.assertTrue(hashed)

    def test_second_start_says_reused(self):
        self.check()
        line, hashed = self.check()
        self.assertRegex(line, r'^SOURCE_CHECK\|reused\|age_hours=0\.0$')
        self.assertFalse(hashed)

    def test_forced_check(self):
        self.check()
        line, hashed = self.check(force=True)
        self.assertIn('reason=forced', line)
        self.assertTrue(hashed)

    def test_unreadable_record(self):
        self.cache().write_text('{broken')
        line, hashed = self.check()
        self.assertIn('reason=unreadable|', line)
        self.assertTrue(hashed)

    def test_other_game_folder(self):
        self.check()
        self.edit_cache(lambda record: record.update(source='elsewhere'))
        line, hashed = self.check()
        self.assertIn('reason=source|', line)
        self.assertNotIn('elsewhere', line)  # no user path in the line
        self.assertNotIn(str(self.source), line)
        self.assertTrue(hashed)

    def test_other_file_list(self):
        self.check()
        self.edit_cache(lambda record: record.update(manifest='0' * 64))
        line, _ = self.check()
        self.assertIn('reason=manifest|', line)

    def test_older_than_a_day(self):
        self.check()
        self.edit_cache(lambda record: record.update(verified_at=time.time() - 25 * 3600))
        line, hashed = self.check()
        self.assertRegex(line, r'reason=age\|age_hours=25\.0\|changed_files=0\|')
        self.assertTrue(hashed)

    def test_counts_each_value_that_differs(self):
        """Every file with only ctime changed reads differently from one file rewritten."""
        self.check()

        def shift(record):
            for path, values in record['identities'].items():
                values[4] += 1  # ctime on every file
            record['identities']['Topaz/Content/Base.upk'][0] += 1  # dev on one
        self.edit_cache(shift)
        line, hashed = self.check()
        self.assertIn('reason=identity|', line)
        self.assertIn('|changed_files=3|dev=1|ino=0|size=0|mtime=0|ctime=3|first=Topaz/Binaries/Win64/TribesRivals.exe', line)
        self.assertTrue(hashed)

    def test_several_reasons_are_all_named(self):
        self.check()
        self.edit_cache(lambda record: record.update(manifest='0' * 64, verified_at=time.time() - 30 * 3600))
        line, _ = self.check()
        self.assertIn('reason=manifest,age|', line)

    def test_a_changed_game_file_is_still_noticed(self):
        """The line changes no rule: a rewritten file is hashed again and a different one stops the start."""
        self.check()
        target = self.source / 'Topaz/Content/Other.upk'
        target.write_bytes(b'changed bytes')
        later = time.time() + 5
        os.utime(target, (later, later))
        with self.assertRaisesRegex(RuntimeError, 'Unsupported or changed game file: Topaz/Content/Other.upk'):
            self.check()

    def test_the_line_says_reused_exactly_when_the_check_is_skipped(self):
        for change in (None, lambda record: record.update(source='x'), lambda record: record.update(verified_at=0)):
            with self.subTest(change=change is not None):
                self.cache().unlink(missing_ok=True)
                self.check()
                if change:
                    self.edit_cache(change)
                line, hashed = self.check()
                self.assertEqual(line.startswith('SOURCE_CHECK|reused'), not hashed)


class PackagedCopyTest(SourceCheckTest):
    """lib/client_support.py ships in the client package: it must say the same."""
    COPY = 'lib/client_support.py'


if __name__ == '__main__':
    unittest.main()
