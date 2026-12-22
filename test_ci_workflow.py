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

    def test_a_pull_request_run_is_grouped_per_pull_request(self):
        self.assertIn('group: checks-${{ github.event.pull_request.number || github.ref }}', self.block())

    def test_only_pull_request_runs_are_cancelled(self):
        # Pushes to test, production and main must always be checked in full.
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", self.block())
        self.assertNotIn('cancel-in-progress: true', self.text)


if __name__ == '__main__':
    unittest.main()
