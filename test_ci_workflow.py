"""Guards for the source-check workflow's run handling (T3BackEndServer#913)."""
import re
import unittest
from pathlib import Path

WORKFLOW = Path(__file__).with_name('.github') / 'workflows' / 'checks.yml'


class StableRecoveryWorkflow(unittest.TestCase):
    def test_windows_fetches_the_pinned_recovery_tag_before_discovery(self):
        job = WORKFLOW.read_text(encoding='utf-8').split('  checks:\n', 1)[1].split('  commit-messages:', 1)[0]
        before, discovery = job.split('python -m unittest discover', 1)
        ref = 'refs/tags/v2026.12.11.017'
        fetch = f'git fetch --depth=1 --no-tags origin {ref}:{ref}'
        self.assertLess(before.index('actions/checkout'), before.index(fetch))
        self.assertIn('REQUIRE_STABLE_RECOVERY:', before)
        self.assertIn('test_*.py', discovery)


class CancelSupersededRuns(unittest.TestCase):
    """FIX(ci-cancel-superseded) T3BackEndServer#913: two shared runners serve five repositories, so stale PR runs must not queue."""

    def setUp(self):
        self.text = WORKFLOW.read_text(encoding='utf-8')

    def block(self):
        match = re.search(r'^concurrency:\n((?:  .*\n)+)', self.text.replace('\r\n', '\n'), re.M)
        self.assertIsNotNone(match, 'checks.yml has no top-level concurrency block')
        return match.group(1)

    def test_dev_pushes_are_checked_by_the_pr_only(self):
        # Keep PR updates, shared-branch pushes, tags and manual checks.
        triggers = self.text.split('\non:\n', 1)[1].split('\npermissions:', 1)[0]
        lines = [line.rstrip() for line in triggers.splitlines()
                 if line.strip() and not line.lstrip().startswith('#')]
        self.assertEqual(lines, [
            '  push:',
            "    branches-ignore: ['dev/**']",
            "    tags: ['**']",
            '  pull_request:',
            '    types: [opened, synchronize, reopened, edited, labeled, unlabeled]',
            '  workflow_dispatch:',
        ])

    def test_a_pull_request_run_is_grouped_per_pull_request(self):
        self.assertIn('group: checks-${{ github.event.pull_request.number || github.ref }}', self.block())

    def test_only_pull_request_runs_are_cancelled(self):
        # Pushes to test, production and main must always be checked in full.
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", self.block())
        self.assertNotIn('cancel-in-progress: true', self.text)


class DedicatedChecks(unittest.TestCase):
    def test_numbered_workers_use_the_same_tools(self):
        workflow = WORKFLOW.read_text(encoding='utf-8')
        self.assertNotIn("runner.name == 't24085-experimental'", workflow)
        self.assertNotIn("runner.name != 't24085-experimental'", workflow)
        self.assertEqual(workflow.count("runner.environment == 'self-hosted'"), 3)
        self.assertEqual(workflow.count("runner.environment != 'self-hosted'"), 4)

    def test_trusted_changes_only(self):
        expected = '''${{ github.repository == 'Tribes3-Modded/T3FrontEndClient' &&
            github.actor == 'T24085' && github.triggering_actor == 'T24085' &&
            ((github.event_name == 'pull_request' && github.base_ref == 'test' &&
              github.event.pull_request.head.repo.full_name == github.repository &&
              github.event.pull_request.user.login == 'T24085' && github.head_ref == 'dev/t24085') ||
             (github.event_name == 'push' && github.ref == 'refs/heads/test' &&
              startsWith(github.event.head_commit.message, 'Merge pull request #') &&
              contains(github.event.head_commit.message, ' from Tribes3-Modded/dev/t24085'))) &&
            't24085-bench-win-1229' || 'windows-latest' }}'''
        workflow = WORKFLOW.read_text(encoding='utf-8')
        for name, fallback in (('checks', 'windows-latest'), ('commit-messages', 'ubuntu-latest')):
            with self.subTest(job=name):
                job = workflow.split(f'  {name}:\n', 1)[1].split('    timeout-minutes:', 1)[0]
                policy = ' '.join(job.split('runs-on: >-', 1)[1].split())
                self.assertEqual(policy, ' '.join(expected.replace('windows-latest', fallback).split()))

    def test_commit_checks_prepare_windows_tools_before_bash(self):
        job = WORKFLOW.read_text(encoding='utf-8').split('  commit-messages:\n', 1)[1]
        setup, checks = job.split('        shell: bash', 1)
        self.assertIn("actions/setup-python@v5\n        if: runner.environment != 'self-hosted'", setup)
        self.assertIn("if: runner.environment == 'self-hosted'\n        shell: pwsh", setup)
        self.assertIn("sys.version_info[:2] != (3, 13)", setup)
        self.assertIn(r'$gitBin\bash.exe', setup)
        self.assertIn('GITHUB_PATH -Value @($gitBin, (Split-Path $python))', setup)
        self.assertIn('fetch-depth: 0', setup)
        for tool in ('check_commit_message', 'check_registry_coverage', 'check_fix_removal',
                     'check_public_wording', 'project_milestones'):
            self.assertIn(f'python tools/{tool}.py', checks)


if __name__ == '__main__':
    unittest.main()
