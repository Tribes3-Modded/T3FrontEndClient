"""Tests for tools/affected_tests.py (Tribes3MapTool#593).

Each broken-case test builds a small temporary git repository with a copy of tools/affected_tests.py,
introduces a breaking change, runs the tool, and checks that it exits 1 and names the failing module.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TOOL = ROOT / 'tools' / 'affected_tests.py'


def _git(repo, *args):
    subprocess.run(['git', *args], cwd=repo, check=True, capture_output=True)


def _make_repo(tmpdir, files, config=None):
    repo = Path(tmpdir) / 'repo'
    repo.mkdir()
    _git(repo, 'init', '-q')
    _git(repo, 'config', 'user.name', 'Test')
    _git(repo, 'config', 'user.email', 'test@example.com')
    (repo / 'tools').mkdir(parents=True, exist_ok=True)
    shutil.copy2(TOOL, repo / 'tools' / 'affected_tests.py')
    if config is not None:
        (repo / 'tools' / 'affected_tests.json').write_text(json.dumps(config, indent=2) + '\n', encoding='utf-8')
    for rel, content in files.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    _git(repo, 'add', '-A')
    _git(repo, 'commit', '-q', '-m', 'base')
    return repo


def _run_tool(repo, *extra_args):
    return subprocess.run(
        [sys.executable, 'tools/affected_tests.py', '--base', 'HEAD', '--jobs', '2', '--minutes', '1', *extra_args],
        cwd=repo,
        capture_output=True,
        text=True,
    )


class FrontendSelectionTests(unittest.TestCase):
    def test_an_added_test_picks_the_hidden_windows_guard(self):
        with tempfile.TemporaryDirectory() as td:
            fixture = ('import unittest\n'
                       'class Test(unittest.TestCase):\n'
                       '    def test_hidden(self):\n'
                       '        self.fail("selected the hidden-window guard")\n')
            repo = _make_repo(td, {'test_hidden_windows.py': fixture},
                              config=json.loads(TOOL.with_suffix('.json').read_text(encoding='utf-8')))
            (repo / 'test_added.py').write_text(
                'import unittest\nclass Test(unittest.TestCase):\n    def test_ok(self): pass\n',
                encoding='utf-8')
            result = _run_tool(repo)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('test_hidden_windows.py [guard]', result.stdout)
            self.assertIn('selected the hidden-window guard', result.stdout)

    def test_client_lua_picks_direct_and_indirect_readers(self):
        with tempfile.TemporaryDirectory() as td:
            reader = ('from pathlib import Path\n'
                      'source = (Path(__file__).parent / "lua" / "client.lua").read_text()\n')
            assertion = ('import unittest\nclass Test(unittest.TestCase):\n'
                         '    def test_value(self): self.assertEqual(source.strip(), "return 2")\n')
            repo = _make_repo(td, {
                'lua/client.lua': 'return 1\n',
                'lua_fixture.py': reader,
                'read_helper.py': 'from lua_fixture import source\n',
                'test_direct.py': reader + assertion,
                'test_indirect.py': 'from read_helper import source\n' + assertion,
                'test_unrelated.py': 'raise RuntimeError("unrelated module ran")\n',
            })
            (repo / 'lua/client.lua').write_text('return 2\n', encoding='utf-8')
            result = _run_tool(repo)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('opens lua/client.lua', result.stdout)
            self.assertIn('imports read_helper -> lua_fixture', result.stdout)
            self.assertIn('test_direct.py', result.stdout)
            self.assertIn('test_indirect.py', result.stdout)
            self.assertNotIn('test_unrelated.py', result.stdout)

    def test_lua_changes_include_wildcard_readers_and_their_importers(self):
        from tools.affected_tests import select
        changes = ('lua/client.lua', 'runtime-fixes/vehicle_station.lua')
        direct = ('test_trace_component_arity.py', 'test_map_sound_player.py',
                  'test_check_source.py', 'test_vehicle_own_hull_sight.py')
        helpers = ('tools/check_source.py', 'tools/check_native_names.py', 'tools/match_runtime_files.py')
        indirect = ('test_vehicle_pawn_team.py', 'test_native_names.py', 'test_match_runtime_files.py')
        files = {name: (ROOT / name).read_text(encoding='utf-8')
                 for name in changes + direct + helpers + indirect}
        files['test_unrelated.py'] = 'pass\n'
        files['test_dynamic.py'] = "def script(name): return f'vehicle_{name}.lua'\n"
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, files, config=json.loads(TOOL.with_suffix('.json').read_text(encoding='utf-8')))
            for path in changes:
                (repo / path).write_text(files[path] + '\ncomponent:K2_LineTraceComponent(a,b,c,d,e,f,g,h)\n',
                                         encoding='utf-8')
            chosen = select(repo, 'HEAD')
            self.assertFalse(chosen['run_everything'])
            self.assertNotIn('test_unrelated.py', chosen['reasons'])
            for reader in direct + indirect:
                with self.subTest(reader=reader):
                    self.assertEqual(set(changes), chosen['sources'].get(reader))
            self.assertIn(changes[1], chosen['sources'].get('test_dynamic.py', set()))


class FailureSummaryTests(unittest.TestCase):
    def test_qualified_error_keeps_frames_without_paths_or_payload(self):
        from tools.affected_tests import failure_summary
        output = ('ERROR: test_case\nTraceback (most recent call last):\n'
                  '  File "C:\\private\\test_case.py", line 42, in test_case\n'
                  '  File "/private/client.py", line 17, in request\n'
                  'community_transport.CommunityError: sensitive content\n')
        self.assertEqual(list(failure_summary(output)), [
            'ERROR: test_case', 'community_transport.CommunityError at test_case.py:42 -> client.py:17'])
        self.assertEqual(list(failure_summary('AssertionError: mismatch')), ['AssertionError: mismatch'])


class AffectedTestsGateTests(unittest.TestCase):
    """Core regression guards for FIX(affected-tests-gate): importers must run, never be listed-only."""

    def test_private_helper_reached_through_public_function_runs_and_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, {
                'tools/pack_check.py': (
                    'def _check_asset(item):\n'
                    '    return item.startswith("ok_")\n'
                    '\n'
                    'def validate(items):\n'
                    '    return all(_check_asset(x) for x in items)\n'
                ),
                'test_pack_check.py': (
                    'import sys, unittest\n'
                    'from pathlib import Path\n'
                    'sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))\n'
                    'from pack_check import validate\n'
                    '\n'
                    'class PackTests(unittest.TestCase):\n'
                    '    def test_valid(self):\n'
                    '        self.assertTrue(validate(["ok_one"]))\n'
                ),
            })
            # Break only the private helper; the test never names _check_asset.
            (repo / 'tools' / 'pack_check.py').write_text(
                'def _check_asset(item):\n'
                '    return False\n'
                '\n'
                'def validate(items):\n'
                '    return all(_check_asset(x) for x in items)\n',
                encoding='utf-8',
            )
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('test_pack_check.py', res.stdout)
            self.assertNotIn('Listed only, not run', res.stdout)

    def test_constant_changed_in_test_helper_runs_importing_test_and_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, {
                'test_pack_helper.py': (
                    'import unittest\n'
                    'PASSED_PACK_CHECK = ["base_pack"]\n'
                    '\n'
                    'class HelperSelfTest(unittest.TestCase):\n'
                    '    def test_non_empty(self):\n'
                    '        self.assertTrue(PASSED_PACK_CHECK)\n'
                ),
                'test_release_consumer.py': (
                    'import unittest\n'
                    'from test_pack_helper import PASSED_PACK_CHECK\n'
                    '\n'
                    'class ConsumerTest(unittest.TestCase):\n'
                    '    def test_uses_expected_pack(self):\n'
                    '        self.assertEqual(PASSED_PACK_CHECK, ["base_pack"])\n'
                ),
            })
            (repo / 'test_pack_helper.py').write_text(
                'import unittest\n'
                'PASSED_PACK_CHECK = ["broken_pack"]\n'
                '\n'
                'class HelperSelfTest(unittest.TestCase):\n'
                '    def test_non_empty(self):\n'
                '        self.assertTrue(PASSED_PACK_CHECK)\n',
                encoding='utf-8',
            )
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('test_release_consumer.py', res.stdout)

    def test_transitive_import_through_second_module_runs_and_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, {
                'mod_a.py': 'def compute():\n    return 42\n',
                'mod_b.py': 'import mod_a\ndef answer():\n    return mod_a.compute()\n',
                'test_via_b.py': (
                    'import unittest\n'
                    'import mod_b\n'
                    '\n'
                    'class ViaBTest(unittest.TestCase):\n'
                    '    def test_answer(self):\n'
                    '        self.assertEqual(mod_b.answer(), 42)\n'
                ),
            })
            (repo / 'mod_a.py').write_text('def compute():\n    return 99\n', encoding='utf-8')
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('test_via_b.py', res.stdout)
            self.assertIn('mod_b -> mod_a', res.stdout)

    def test_module_level_table_change_runs_importer_and_fails(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, {
                'table_mod.py': (
                    'WEIGHTS = {\n'
                    '    "light": 1,\n'
                    '    "heavy": 3,\n'
                    '}\n'
                    'def weight(kind):\n'
                    '    return WEIGHTS[kind]\n'
                ),
                'test_table_mod.py': (
                    'import unittest\n'
                    'from table_mod import weight\n'
                    '\n'
                    'class TableTest(unittest.TestCase):\n'
                    '    def test_heavy(self):\n'
                    '        self.assertEqual(weight("heavy"), 3)\n'
                ),
            })
            # Edit inside the multi-line module-level table (outside any function).
            (repo / 'table_mod.py').write_text(
                'WEIGHTS = {\n'
                '    "light": 1,\n'
                '    "heavy": 999,\n'
                '}\n'
                'def weight(kind):\n'
                '    return WEIGHTS[kind]\n',
                encoding='utf-8',
            )
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('test_table_mod.py', res.stdout)


class RunEverythingTests(unittest.TestCase):
    """Must-fix 5: environment, workflow, tool, and deleted/renamed module changes run the full suite."""

    def _repo_with_unrelated_failure(self, td):
        return _make_repo(td, {
            'requirements-dev.txt': 'pytest==0.0.0\n',
            '.github/workflows/checks.yml': 'name: checks\n',
            'helper_mod.py': 'VALUE = 1\n',
            'test_unrelated.py': (
                'import unittest\n'
                'class Unrelated(unittest.TestCase):\n'
                '    def test_boom(self):\n'
                '        self.assertEqual(1, 2)\n'
            ),
        })

    def test_requirements_change_runs_full_suite(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo_with_unrelated_failure(td)
            (repo / 'requirements-dev.txt').write_text('pytest==1.0.0\n', encoding='utf-8')
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('Running full suite:', res.stdout)
            self.assertIn('test_unrelated.py', res.stdout)

    def test_workflow_change_runs_full_suite(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo_with_unrelated_failure(td)
            (repo / '.github' / 'workflows' / 'checks.yml').write_text('name: checks v2\n', encoding='utf-8')
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('Running full suite:', res.stdout)
            self.assertIn('test_unrelated.py', res.stdout)

    def test_tool_self_change_runs_full_suite(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo_with_unrelated_failure(td)
            p = repo / 'tools' / 'affected_tests.py'
            p.write_text(p.read_text(encoding='utf-8') + '# touch\n', encoding='utf-8')
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('Running full suite:', res.stdout)
            self.assertIn('test_unrelated.py', res.stdout)

    def test_deleted_non_test_module_runs_full_suite(self):
        with tempfile.TemporaryDirectory() as td:
            repo = self._repo_with_unrelated_failure(td)
            (repo / 'helper_mod.py').unlink()
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('Running full suite:', res.stdout)
            self.assertIn('deleted or renamed non-test file helper_mod.py', res.stdout)
            self.assertIn('test_unrelated.py', res.stdout)


class TestRootsAndConfigTests(unittest.TestCase):
    """Must-fix 6: test_roots discovery/execution and cannot_run_in_ci skips."""

    def test_hyphenated_folder_and_second_test_root_run_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = {
                'test_roots': ['.', 'tools/bot_training', 'experimental/direct-hosting'],
                'run_everything': [],
                'cannot_run_in_ci': {},
            }
            repo = _make_repo(td, {
                'experimental/direct-hosting/local_helper.py': 'VALUE = 7\n',
                'experimental/direct-hosting/test_direct_sub.py': (
                    'import unittest\n'
                    'from local_helper import VALUE\n'
                    'class DirectTest(unittest.TestCase):\n'
                    '    def test_val(self):\n'
                    '        self.assertEqual(VALUE, 7)\n'
                ),
                'tools/bot_training/bot_lib.py': 'SCORE = 10\n',
                'tools/bot_training/test_bot_sub.py': (
                    'import unittest\n'
                    'from bot_lib import SCORE\n'
                    'class BotTest(unittest.TestCase):\n'
                    '    def test_score(self):\n'
                    '        self.assertEqual(SCORE, 10)\n'
                ),
            }, config=cfg)
            # Touch both without breaking -> must exit 0 (not exit 2 from bad dotted import).
            (repo / 'experimental/direct-hosting/local_helper.py').write_text('VALUE = 7  # ok\n', encoding='utf-8')
            (repo / 'tools/bot_training/bot_lib.py').write_text('SCORE = 10  # ok\n', encoding='utf-8')
            ok = _run_tool(repo)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            self.assertIn('experimental/direct-hosting/test_direct_sub.py', ok.stdout)
            self.assertIn('tools/bot_training/test_bot_sub.py', ok.stdout)

            # Now break the hyphenated module -> must exit 1 with its name.
            (repo / 'experimental/direct-hosting/local_helper.py').write_text('VALUE = 0\n', encoding='utf-8')
            bad = _run_tool(repo)
            self.assertEqual(bad.returncode, 1, bad.stdout + bad.stderr)
            self.assertIn('experimental/direct-hosting/test_direct_sub.py', bad.stdout)

    def test_cannot_run_in_ci_module_is_skipped_and_never_reported_passed(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = {
                'test_roots': ['.'],
                'run_everything': [],
                'cannot_run_in_ci': {
                    'test_needs_install.py': {
                        'issue': 'Tribes3MapTool#593',
                        'reason': 'requires a local game install',
                    }
                },
            }
            repo = _make_repo(td, {
                'engine.py': 'X = 1\n',
                'test_needs_install.py': (
                    'import engine, unittest\n'
                    'class NeedsInstall(unittest.TestCase):\n'
                    '    def test_fail_without_install(self):\n'
                    '        raise FileNotFoundError("no install")\n'
                ),
            }, config=cfg)
            (repo / 'engine.py').write_text('X = 2\n', encoding='utf-8')
            res = _run_tool(repo)
            # The only picked module is skipped, so no module ran: not passed (exit 1).
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('Nothing ran', res.stdout)
            self.assertIn('test_needs_install.py', res.stdout)
            self.assertIn('Tribes3MapTool#593', res.stdout)
            self.assertIn('NOT passed', res.stdout)
            self.assertNotIn('passed  test_needs_install.py', res.stdout)

    def test_missing_guard_module_exits_2(self):
        with tempfile.TemporaryDirectory() as td:
            reg = {
                'fixes': [{
                    'id': 'demo-guard',
                    'must_stay_active': True,
                    'summary': 'demo',
                    'code': ['app.py'],
                    'depends_on': ['app.py'],
                    'guards': ['test_missing_guard.Demo.test_one'],
                    'in_game': 'ok',
                }]
            }
            repo = _make_repo(td, {
                'app.py': '#' + ' FIX(demo-guard)\n# Depends on: app.py\nX = 1\n',
                'regression_guards/fixes.json': json.dumps(reg),
            })
            (repo / 'app.py').write_text('#' + ' FIX(demo-guard)\n# Depends on: app.py\nX = 2\n', encoding='utf-8')
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
            self.assertIn('test_missing_guard.py', res.stdout)

    def test_verbose_flag_controls_full_traceback_output(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, {
                'mod.py': 'VAL = 1\n',
                'test_mod.py': (
                    'import unittest, mod\n'
                    'class T(unittest.TestCase):\n'
                    '    def test_v(self):\n'
                    '        marker_line_in_traceback = mod.VAL\n'
                    '        self.assertEqual(marker_line_in_traceback, 1)\n'
                ),
            })
            (repo / 'mod.py').write_text('VAL = 2\n', encoding='utf-8')
            quiet = _run_tool(repo)
            self.assertEqual(quiet.returncode, 1)
            self.assertNotIn('marker_line_in_traceback', quiet.stdout)
            loud = _run_tool(repo, '-v')
            self.assertEqual(loud.returncode, 1)
            self.assertIn('marker_line_in_traceback', loud.stdout)

    def test_per_module_timeout_reports_timeout_and_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, {
                'slow.py': 'DELAY = 0.01\n',
                'test_slow.py': (
                    'import time, unittest, slow\n'
                    'class SlowTest(unittest.TestCase):\n'
                    '    def test_hang(self):\n'
                    '        time.sleep(slow.DELAY)\n'
                ),
            })
            (repo / 'slow.py').write_text('DELAY = 10\n', encoding='utf-8')
            res = subprocess.run(
                [sys.executable, 'tools/affected_tests.py', '--base', 'HEAD', '--jobs', '1', '--minutes', '0.02'],
                cwd=repo,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('timeout', res.stdout)
            self.assertIn('test_slow.py', res.stdout)


class NothingRanAndUntestedFilesTests(unittest.TestCase):
    """A run where no module ran must not pass, and changed code no picked test reaches is named."""

    GUARD_REGISTRY = json.dumps({
        'fixes': [{
            'id': 'always-on',
            'must_stay_active': True,
            'code': ['tools/guarded.py'],
            'guards': ['test_guard.GuardTests.test_ok'],
        }]
    }, indent=2) + '\n'

    def test_changed_code_with_no_test_and_no_guards_exits_1(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, {
                'tools/lib.py': 'def helper():\n    return 1\n',
                'other.py': 'VALUE = 1\n',
                'test_other.py': (
                    'import unittest, other\n'
                    'class T(unittest.TestCase):\n'
                    '    def test_v(self):\n'
                    '        self.assertEqual(other.VALUE, 1)\n'
                ),
                'README.md': 'docs\n',
            })
            (repo / 'tools' / 'lib.py').write_text('def helper():\n    return 2\n', encoding='utf-8')
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn('Ran 0 of 0 picked modules', res.stdout)
            self.assertIn('Nothing ran: non-doc files changed (tools/lib.py)', res.stdout)
            self.assertIn('Not tested by this run (no picked test reaches it, NOT passed): tools/lib.py', res.stdout)
            listed = _run_tool(repo, '--list')
            self.assertEqual(listed.returncode, 1, listed.stdout + listed.stderr)
            # A docs-only change with nothing to run still passes.
            _git(repo, 'checkout', '-q', '--', 'tools/lib.py')
            (repo / 'README.md').write_text('docs changed\n', encoding='utf-8')
            docs = _run_tool(repo)
            self.assertEqual(docs.returncode, 0, docs.stdout + docs.stderr)

    def test_changed_code_no_picked_test_reaches_is_named_when_guards_pass(self):
        with tempfile.TemporaryDirectory() as td:
            repo = _make_repo(td, {
                'regression_guards/fixes.json': self.GUARD_REGISTRY,
                'tools/guarded.py': 'OK = True\n',
                'test_guard.py': (
                    'import unittest, sys\n'
                    'from pathlib import Path\n'
                    'sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))\n'
                    'import guarded\n'
                    'class GuardTests(unittest.TestCase):\n'
                    '    def test_ok(self):\n'
                    '        self.assertTrue(guarded.OK)\n'
                ),
                'tools/configure_server_access.py': 'def configure():\n    return True\n',
                'tools/used_helper.py': 'def used():\n    return 3\n',
                'test_used_helper.py': (
                    'import unittest, sys\n'
                    'from pathlib import Path\n'
                    'sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))\n'
                    'from used_helper import used\n'
                    'class UsedTests(unittest.TestCase):\n'
                    '    def test_used(self):\n'
                    '        self.assertEqual(used(), 3)\n'
                ),
            })
            (repo / 'tools' / 'configure_server_access.py').write_text(
                'def configure():\n    return False\n', encoding='utf-8')
            (repo / 'tools' / 'brand_new_helper.py').write_text('def brand_new():\n    return 1\n', encoding='utf-8')
            (repo / 'tools' / 'used_helper.py').write_text('def used():\n    return 3  # same result\n', encoding='utf-8')
            res = _run_tool(repo)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn('passed  test_guard.py', res.stdout)
            self.assertIn('passed  test_used_helper.py', res.stdout)
            line = [l for l in res.stdout.splitlines()
                    if l.startswith('Not tested by this run (no picked test reaches it, NOT passed):')]
            self.assertEqual(len(line), 1, res.stdout)
            self.assertEqual(line[0].split(': ', 1)[1],
                             'tools/brand_new_helper.py, tools/configure_server_access.py')
            self.assertNotIn('tools/used_helper.py', line[0])


def _tool_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location('affected_tests_under_test', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class LongestFirstOrderTests(unittest.TestCase):
    """FIX(affected-tests-order) #1280: the known slow modules start first, and the order is all the times change.
    Depends on: tools/test_times.json naming the slow modules; affected_tests keeping a timed-out module's time."""

    SLOW = ['test_slow_a.py', 'test_slow_b.py', 'test_slow_c.py']
    PICKED = ['test_a_unknown.py', 'test_slow_c.py', 'test_b_quick.py', 'test_slow_a.py',
              'test_slow_b.py', 'test_z_unknown.py']
    LAST = {'test_b_quick.py': 0.4, 'test_slow_c.py': 3.0}
    COMMITTED = {'test_slow_a.py': 15, 'test_slow_b.py': 8, 'test_slow_c.py': 11}

    def order(self, text=None):
        at = _tool_module()
        if text is None:
            text = json.dumps({'seconds': self.COMMITTED})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'test_times.json'
            if text is not False:
                path.write_text(text, encoding='utf-8')
            committed = at.load_order(path, 'seconds')
        return at.longest_first(self.PICKED, self.LAST, committed)

    def assertSlowFirst(self, got):
        self.assertEqual(sorted(got[:len(self.SLOW)]), sorted(self.SLOW), got)

    def test_guard_the_known_slow_modules_start_first(self):
        self.assertSlowFirst(self.order())
        # The tool reads the committed file itself: a module it names slow is listed before one it doesn't name.
        with tempfile.TemporaryDirectory() as tmpdir:
            quick = 'import unittest\nclass T(unittest.TestCase):\n    def test_q(self):\n        pass\n'
            repo = _make_repo(tmpdir, {'test_a_short.py': quick, 'test_b_slow.py': quick,
                                       'tools/test_times.json': '{"seconds": {"test_b_slow.py": 300}}'})
            for name in ('test_a_short.py', 'test_b_slow.py'):
                (repo / name).write_text(quick + '# touched\n', encoding='utf-8')
            listed = _run_tool(repo, '--list', '--times', str(Path(tmpdir) / 'none.json'))
            picked = listed.stdout.split('Picked to run:')[1]
            self.assertLess(picked.index('test_b_slow.py'), picked.index('test_a_short.py'), picked)

    def test_the_slow_first_guard_fails_when_a_slow_module_starts_late(self):
        # What the proof takes out: every time known for one slow module, so it starts after the quick one this machine
        # has seen.
        at = _tool_module()
        committed = self.COMMITTED
        for slow in self.SLOW:
            with self.subTest(slow=slow):
                times = {m: t for m, t in committed.items() if m != slow}
                last = {m: t for m, t in self.LAST.items() if m != slow}
                got = at.longest_first(self.PICKED, last, times)
                self.assertGreater(got.index(slow), got.index('test_b_quick.py'))
                with self.assertRaises(AssertionError):
                    self.assertSlowFirst(got)

    def test_guard_the_times_change_only_the_order(self):
        for text in (None, False, '', 'not json', '{"seconds": [1, 2]}',
                     '{"seconds": {"test_slow_a.py": "slow", "test_b_quick.py": -5, "test_z_unknown.py": NaN,'
                     ' "test_a_unknown.py": Infinity, "test_gone.py": 900, "7": null}}'):
            with self.subTest(text=text):
                got = self.order(text)
                self.assertEqual(sorted(got), sorted(self.PICKED))
                self.assertEqual(len(got), len(self.PICKED))

    def test_guard_an_unknown_module_sorts_after_the_known_slow_ones(self):
        got = self.order()
        for unknown in ('test_a_unknown.py', 'test_z_unknown.py'):
            self.assertGreater(got.index(unknown), max(got.index(m) for m in self.SLOW))

    def test_guard_a_module_that_timed_out_starts_first_next_time(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = _make_repo(tmpdir, {
                'test_a_quick.py': 'import unittest\nclass T(unittest.TestCase):\n    def test_q(self):\n        pass\n',
                'test_b_hang.py': 'import time, unittest\nclass T(unittest.TestCase):\n'
                                  '    def test_hang(self):\n        time.sleep(30)\n',
            })
            (repo / 'test_a_quick.py').write_text('import unittest\nclass T(unittest.TestCase):\n'
                                                  '    def test_q(self):\n        self.assertTrue(1)\n', encoding='utf-8')
            (repo / 'test_b_hang.py').write_text((repo / 'test_b_hang.py').read_text() + '# touched\n', encoding='utf-8')
            times = Path(tmpdir) / 'times.json'
            first = subprocess.run([sys.executable, 'tools/affected_tests.py', '--base', 'HEAD', '--jobs', '1',
                                    '--minutes', '0.1', '--times', str(times)], cwd=repo, capture_output=True, text=True)
            self.assertIn('timeout test_b_hang.py', first.stdout, first.stdout + first.stderr)
            listed = _run_tool(repo, '--list', '--times', str(times))
            picked = listed.stdout.split('Picked to run:')[1]
            self.assertLess(picked.index('test_b_hang.py'), picked.index('test_a_quick.py'), picked)


class DirectFirstOrderTests(unittest.TestCase):
    """FIX(affected-tests-direct-first) #1342: the tests that cover the change start before the slow ones reached only
    through a chain of imports, so a run cut short has still tested the change. Nothing is dropped.
    Depends on: select() writing ' -> ' only in a chain of imports; main() starting modules in the order it lists."""

    QUICK = 'import unittest\nimport {mod}\nclass T(unittest.TestCase):\n    def test_q(self):\n        pass\n'
    FILES = {'helper.py': 'VALUE = 1\n', 'middle.py': 'import helper\n',
             'test_a_chain.py': QUICK.format(mod='middle'), 'test_z_direct.py': QUICK.format(mod='helper'),
             'tools/test_times.json': '{"seconds": {"test_a_chain.py": 300}}'}

    def listed(self, tool=None):
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = _make_repo(tmpdir, self.FILES)
            if tool is not None:
                (repo / 'tools' / 'affected_tests.py').write_text(tool, encoding='utf-8')
            (repo / 'helper.py').write_text('VALUE = 2\n', encoding='utf-8')
            res = _run_tool(repo, '--list', '--times', str(Path(tmpdir) / 'none.json'))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            return res.stdout.split('Picked to run:')[1]

    def assertDirectFirst(self, picked):
        self.assertIn('imports middle -> helper', picked)  # the slow one really is reached through a chain
        self.assertLess(picked.index('test_z_direct.py'), picked.index('test_a_chain.py'), picked)

    def test_guard_a_test_of_the_change_starts_before_a_slow_one_reached_through_imports(self):
        self.assertDirectFirst(self.listed())

    def test_guard_the_order_drops_nothing_and_keeps_longest_first_within_each_part(self):
        at = _tool_module()
        reasons = {'a.py': ['imports x -> y'], 'b.py': ['changed by this change'], 'c.py': ['imports y'],
                   'd.py': ['guard of must-stay-active entry e'], 'e.py': ['could not parse Python AST; running to be safe'],
                   'f.py': ['guard of g, whose file tools/g.py is touched'], 'g.py': [],
                   'h.py': ['imports x -> y', 'opens runtime-fixes/x.lua']}
        modules = list(reasons)
        got = at.direct_first(modules, reasons)
        self.assertEqual(sorted(got), sorted(modules))
        self.assertEqual(got, ['b.py', 'c.py', 'f.py', 'h.py', 'a.py', 'd.py', 'e.py', 'g.py'])

    def test_the_direct_first_guard_fails_without_it(self):
        # What the proof takes out: the direct-first step, so the slow chained module starts first again.
        source = TOOL.read_text(encoding='utf-8')
        line = "    runnable = direct_first(runnable, sel['reasons'])\n"
        self.assertEqual(source.count(line), 1)
        with self.assertRaises(AssertionError):
            self.assertDirectFirst(self.listed(source.replace(line, '')))


class TimeLimitTests(unittest.TestCase):
    """FIX(affected-tests-budget) #1280: a touched run keeps --minutes; a run-everything change gets
    --everything-minutes; a module that does not finish fails either way, and no module is left out.
    Depends on: sel['run_everything'] naming the reasons; main() judging timeouts as before."""

    QUICK = 'import unittest\nclass T(unittest.TestCase):\n    def test_q(self):\n        self.assertTrue(1)\n'
    HANG = 'import time, unittest\nclass T(unittest.TestCase):\n    def test_hang(self):\n        time.sleep(60)\n'

    def run_in(self, tmpdir, everything, hang=False, *limits):
        files = {'test_a.py': self.QUICK, 'test_b.py': self.QUICK, 'test_c.py': self.HANG if hang else self.QUICK,
                 'requirements.txt': 'lupa\n'}
        repo = _make_repo(tmpdir, files)
        touched = 'requirements.txt' if everything else 'test_c.py'
        (repo / touched).write_text(files[touched] + '\n', encoding='utf-8')
        return subprocess.run([sys.executable, 'tools/affected_tests.py', '--base', 'HEAD', '--jobs', '3',
                               '--times', str(Path(tmpdir) / 'times.json'), *limits],
                              cwd=repo, capture_output=True, text=True)

    def test_guard_an_ordinary_change_gets_the_touched_limit(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = self.run_in(tmpdir, False, False, '--minutes', '8', '--everything-minutes', '14', '--list')
            self.assertIn('Time limit: 8 min for the touched tests', res.stdout, res.stdout + res.stderr)

    def test_guard_a_run_everything_change_gets_its_own_limit_and_runs_every_module(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            res = self.run_in(tmpdir, True, False, '--minutes', '0.01', '--everything-minutes', '1')
            self.assertIn('Time limit: 1 min for the full suite (--everything-minutes), because: ', res.stdout)
            self.assertIn('requirements.txt', res.stdout.split('Time limit:')[1].splitlines()[0])
            self.assertIn('Ran 3 of 3 picked modules', res.stdout, res.stdout + res.stderr)
            self.assertIn('Did not fit in the time: 0 modules', res.stdout)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)

    def test_guard_a_module_that_does_not_finish_fails_either_way(self):
        for everything in (False, True):
            with self.subTest(everything=everything), tempfile.TemporaryDirectory() as tmpdir:
                limits = ('--minutes', '0.05', '--everything-minutes', '0.1') if everything else \
                    ('--minutes', '0.05', '--everything-minutes', '5')
                res = self.run_in(tmpdir, everything, True, *limits)
                self.assertIn('timeout test_c.py', res.stdout, res.stdout + res.stderr)
                self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
                self.assertIn(f'limit {limits[3 if everything else 1]} min', res.stdout)


if __name__ == '__main__':
    unittest.main()
