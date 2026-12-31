"""Guards for the second pass of tools/agent_commit_guard.py (agent-guard-target, T3BackEndServer#1002)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'tools'))
import agent_commit_guard as guard  # noqa: E402

WORK = 'D:/work' if sys.platform == 'win32' else '/work'
DEV, SHARED, OTHER = f'{WORK}/dev', f'{WORK}/shared', f'{WORK}/other'


class FakeCheckout:
    """dev has a developer branch, shared has test checked out, other isn't one of our repositories."""

    def __init__(self, folder, extra=()):
        self.folder = Path(folder).as_posix()

    def ours(self):
        return self.folder != OTHER

    def branch(self):
        return {SHARED: 'test', OTHER: 'main'}.get(self.folder, 'dev/someone')

    def push_branch(self):
        return 'test' if self.folder == f'{WORK}/upstream' else self.branch()

    def needs_hook(self):
        return self.folder == f'{WORK}/nohook'


class AgentGuardTarget(unittest.TestCase):
    def expect(self, reason, *commands, cwd=DEV):
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(guard.target_reason(command, cwd, FakeCheckout), reason)

    def test_a_shared_branch_is_refused_in_any_checkout_and_spelling(self):
        self.expect(guard.PUSH_MAIN, 'git push origin "test"', "git push origin 'HEAD:production'",
                    f'git -C {SHARED} push', 'git -C $SOMEWHERE push origin "test"', f'cd {SHARED} && git push origin HEAD', f'git -C {SHARED} push origin @',
                    'git push origin dev/someone:refs/heads/main', 'git push --all origin', 'git push --mirror',
                    'git push origin :', "git push origin 'refs/heads/*:refs/heads/*'", 'b=test; git push origin $b',
                    "$b = 'test'; git push origin $b", 'bash -c "git push origin main"', 'git switch test && git push',
                    "bash <<'EOF'\ngit push origin main\nEOF", 'x="$(git push origin main)"', 'eval git push origin main',
                    'powershell -Command "git push origin test"', 'git push \\\n  origin test',
                    'git.exe push origin test', f'(cd {SHARED} && git push)')
        self.expect(guard.PUSH_MAIN, 'git push', cwd=f'{WORK}/upstream')

    def test_commits_are_judged_by_the_checkout_they_land_in(self):
        self.expect(guard.ON_MAIN, f'git -C {SHARED} commit -m "x"', f'cd {SHARED}; git commit -F m',
                    'git checkout production && git commit -m x', f'git -C {SHARED} merge dev/someone',
                    f'git -C {SHARED} cherry-pick abc', f'git -C {SHARED} revert abc')
        self.expect(guard.NOT_INSTALLED, f'git -C {WORK}/nohook commit -m x')
        self.expect(None, f'git -C {SHARED} merge --ff-only origin/test', f'git -C {SHARED} merge --abort',
                    f'(cd {SHARED} && git status) && git commit -m x', f'git -C {SHARED} fetch', 'git commit -m "x"',
                    f'git -C {SHARED} checkout dev/someone && git -C {SHARED} commit -m x')

    def test_force_pushes_are_refused(self):
        self.expect(guard.FORCE, 'git push --force origin dev/someone', 'git push -f',
                    'git push -uf origin dev/someone', 'git push --force-with-lease origin dev/someone',
                    'git push origin +dev/someone')

    def test_branches_are_never_deleted(self):
        self.expect(guard.DELETE_BRANCH, 'git push origin ":dev/someone"', 'git push --del origin x',
                    'git push --prune origin', 'gh pr merge 5 -md', 'gh api -X "DELETE" repos/o/r/git/refs/heads/x')

    def test_hooks_are_never_skipped(self):
        self.expect(guard.BYPASS, 'git commit --no-verif -m x', 'git push --no-verify origin dev/someone',
                    'git merge --no-verify x', 'git config core.hooksPath /dev/null',
                    'git config --unset core.hooksPath', 'git -c "core.hooksPath=/x" commit -m x',
                    'GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath GIT_CONFIG_VALUE_0=/x git commit -m x')
        self.expect(None, 'git config core.hooksPath .githooks', 'git config --get core.hooksPath',
                    'git config core.hooksPath')

    def test_only_merge_commits_with_their_checks(self):
        self.expect(guard.MERGE_KIND, 'gh pr merge 5 --squash', 'gh pr merge 5 -r', 'gh pr merge 5 --merge --admin')
        self.expect(None, 'gh pr merge 5 --merge', 'gh pr merge 5 -m --subject "a -s b"')

    def test_the_api_is_not_a_way_around(self):
        self.expect(guard.API_WRITE, 'gh api -X PUT repos/o/r/contents/a.txt -f message=x',
                    'gh api --method=PATCH repos/o/r/git/refs/heads/test -f sha=x',
                    'gh api repos/o/r/merges -f base=test',
                    "gh api graphql -f query='mutation { createCommitOnBranch(input: {}) { clientMutationId } }'")
        self.expect(None, 'gh api repos/o/r/contents/a.txt', 'gh api repos/o/r/git/refs/heads/test',
                    'gh api -X POST repos/o/r/issues/5/comments -f body=x',
                    "gh api graphql -f query='{ viewer { login } }'")

    def test_ordinary_work_and_other_repositories_pass(self):
        self.expect(None, 'git push origin dev/someone', 'git push -u origin HEAD', 'git push',
                    'git push origin HEAD:dev/x', 'git push origin v2026.12.22.001', 'git push origin dev/test',
                    'git status # git push origin test', 'echo "git push origin test"',
                    "cat > a.md <<'EOF'\ngit push origin test\nEOF", 'git log --oneline test',
                    f'git -C {OTHER} push origin main', f'git -C {OTHER} commit -m x', f'git -C {OTHER} push -f',
                    'git push origin $UNKNOWN', '', 'git', 'git -C', "echo 'unclosed")

    def test_a_real_checkout_is_read(self):
        with tempfile.TemporaryDirectory() as folder:
            def run(*args):
                subprocess.run(['git', '-C', folder, *args], check=True, capture_output=True)
            run('init', '-q', '-b', 'test')
            self.assertIsNone(guard.target_reason('git push origin HEAD', folder))
            run('remote', 'add', 'origin', 'https://github.com/Tribes3-Modded/T3DevKit.git')
            self.assertEqual(guard.target_reason('git push origin HEAD', folder), guard.PUSH_MAIN)
            self.assertEqual(guard.target_reason(f'git -C "{folder}" commit -m x', ROOT), guard.ON_MAIN)

    def test_every_tool_gets_both_passes(self):
        for tool in ('claude', 'cursor', 'gemini'):
            for command, code in (('git push origin "test"', 2), ('git push origin test', 2), ('git status', 0)):
                with self.subTest(tool=tool, command=command):
                    # A push is only judged against a checkout of one of our repositories, so name its address.
                    command = command.replace('origin "', 'https://github.com/Tribes3-Modded/T3DevKit "')
                    payload = {'command': command, 'tool_input': {'command': command}, 'cwd': str(ROOT)}
                    done = subprocess.run(
                        [sys.executable, str(ROOT / 'tools' / 'agent_commit_guard.py'), '--format', tool],
                        input=json.dumps(payload), capture_output=True, text=True)
                    if tool == 'cursor':
                        self.assertEqual(json.loads(done.stdout)['permission'], 'deny' if code else 'allow')
                        code = 0
                    self.assertEqual(done.returncode, code)


def wired(tool):
    """The hook definition of one tool, as its settings file holds it."""
    folder, path = {'claude': ('.claude/settings.json', 'PreToolUse'), 'cursor': ('.cursor/hooks.json', 'beforeShellExecution'),
                    'gemini': ('.gemini/settings.json', 'BeforeTool')}[tool]
    hook = json.loads((ROOT / folder).read_text(encoding='utf-8'))['hooks'][path][0]
    return hook if tool == 'cursor' else hook['hooks'][0]


class GuardFailsClosed(unittest.TestCase):
    """A guard that can't do its work refuses the command, in every tool."""

    def run_wired(self, tool, project, command='git status', shell=None, **env):
        text, payload = wired(tool)['command'], {'command': command, 'tool_input': {'command': command}}
        line = [*shell, text] if shell else ['git', '-c', 'alias.outer=!' + text, 'outer']  # Git's own sh
        done = subprocess.run(line, cwd=project, input=json.dumps(payload), capture_output=True, text=True,
                              env={**os.environ, 'CLAUDE_PROJECT_DIR': str(project), **env})
        allowed = done.returncode == 0 and (tool != 'cursor' or json.loads(done.stdout)['permission'] == 'allow')
        return allowed, done

    def project(self, source):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        subprocess.run(['git', 'init', '-q', '-b', 'work', str(folder)], check=True)
        (folder / 'tools').mkdir()
        if source is not None:
            (folder / 'tools' / 'agent_commit_guard.py').write_text(source, encoding='utf-8')
        return folder

    def test_a_broken_or_missing_script_or_python_refuses(self):
        good = (ROOT / 'tools' / 'agent_commit_guard.py').read_text(encoding='utf-8')
        fake = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ('python', 'python3'):
            (fake / name).write_text('#!/bin/sh\nexit 127\n', encoding='utf-8', newline='\n')
            (fake / name).chmod(0o755)
        no_python = {'PATH': str(fake) + os.pathsep + os.environ['PATH']}
        for tool in ('claude', 'cursor', 'gemini'):
            for case, source, env in (('works', good, {}), ('syntax error', 'def (', {}), ('missing', None, {}),
                                      ('crash', 'raise SystemExit(1)', {}), ('no python', good, no_python)):
                with self.subTest(tool=tool, case=case):
                    allowed, done = self.run_wired(tool, self.project(source), **env)
                    self.assertEqual(allowed, case == 'works', done.stderr)
                    if case != 'works':
                        self.assertEqual(done.returncode, 2)
                        self.assertIn('agent guard could not run', done.stderr)

    def test_the_wiring_passes_on_a_refusal_and_its_reason(self):
        for tool in ('claude', 'cursor', 'gemini'):
            with self.subTest(tool=tool):
                allowed, done = self.run_wired(tool, ROOT, 'git push origin test')
                self.assertFalse(allowed)
                self.assertIn('Do not push to main', done.stdout + done.stderr)
                self.assertNotIn('could not run', done.stderr)

    @unittest.skipUnless(shutil.which('powershell'), 'Windows only: Cursor and Gemini CLI start hooks with PowerShell there.')
    def test_the_wiring_works_from_powershell(self):
        # Gemini CLI adds the second statement itself; Cursor reads the JSON.
        for tool, tail in (('gemini', '; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }'), ('cursor', '')):
            hook = wired(tool)
            with mock.patch.dict(hook, command=hook['command'] + tail), mock.patch(f'{__name__}.wired', return_value=hook):
                shell = ['powershell', '-NoProfile', '-NonInteractive', '-Command']
                self.assertTrue(self.run_wired(tool, ROOT, shell=shell)[0])
                self.assertFalse(self.run_wired(tool, ROOT, 'git push origin test', shell=shell)[0])
                allowed, done = self.run_wired(tool, self.project('def ('), shell=shell)
                self.assertFalse(allowed)
                self.assertIn('agent guard could not run', done.stderr)

    def test_the_tools_are_told_to_block_on_a_failure(self):
        self.assertEqual(wired('claude')['onFailure'], 'block')
        self.assertIs(wired('cursor')['failClosed'], True)

    def test_an_error_inside_the_script_refuses(self):
        for text in ('', 'not json', '[]', '{}', '{"tool_input": {}}', '{"tool_input": "x"}'):
            with self.subTest(text=text):
                self.assertIn('was refused', guard.answer_for(text, 'claude'))
        with mock.patch.object(guard, 'reason_to_block', side_effect=OSError('no git')):
            self.assertIn('OSError: no git', guard.answer_for('{"tool_input": {"command": "git status"}}', 'claude'))
        self.assertIsNone(guard.answer_for('{"tool_input": {"command": "ls"}}', 'claude'))


if __name__ == '__main__':
    unittest.main()
