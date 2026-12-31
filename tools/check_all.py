"""Run the quick checks before you push (T3BackEndServer#1002).

    python tools/check_all.py                    this checkout, and the commits that test doesn't have yet
    python tools/check_all.py --pr-text <file>   and the text of your pull request

It runs the checks of this repository that need no game, no build and no GitHub login. It doesn't run the tests: run the
test files for what you changed yourself. Commit first, because it reads your commits. Run `git fetch` first too, so it
compares with the current test.

This file is the same in all five Tribes3-Modded repositories.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# (script, arguments, the file that must exist for the check to apply here).
CHECKOUT = (
    ('check_shared_sections.py', (), 'shared-sections.json'),
    ('check_line_endings.py', (), 'test_check_line_endings.py'),
    ('check_fix_registry.py', (), 'regression_guards/fixes.json'),
    ('check_mirror_fixes.py', (), 'regression_guards/backend_fixes.json'),
    ('check_source.py', (), 'shared-contracts.json'),
    ('check_lua_syntax.py', (), 'tools/check_lua_syntax.py'),
    ('check_ci_workflows.py', (), 'tools/check_ci_workflows.py'),
    ('project_milestones.py', ('check',), 'project/milestones'),
)
COMMITS = (
    ('check_commit_message.py', ('--range', '{base}..HEAD'), 'tools/check_commit_message.py'),
    ('check_commit_message.py', ('--tracker', '{base}', 'HEAD'), 'project/milestones'),
    ('check_fix_removal.py', ('--base', '{base}', '--head', 'HEAD'), 'regression_guards/fixes.json'),
    ('check_registry_coverage.py', ('--base', '{base}', '--head', 'HEAD', '{body}'), 'regression_guards/fixes.json'),
)
TEXT = (('check_public_wording.py', ('--text', '{text}'), 'tools/check_public_wording.py'),)


def git(root, *args):
    result = subprocess.run(['git', *args], cwd=root, capture_output=True, text=True, encoding='utf-8')
    return result.stdout.strip() if result.returncode == 0 else ''


def base_of(root):
    """(where your commits start, the branch that says so). A fork's own test may be old, so upstream comes first."""
    for name in ('upstream/test', 'origin/test'):
        start = git(root, 'merge-base', name, 'HEAD')
        if start:
            return start, name
    return '', ''


def commands(root, base='', text=None):
    """The checks that apply to this checkout, as (script, arguments)."""
    chosen = CHECKOUT + (COMMITS if base else ()) + (TEXT if text else ())
    values = {'{base}': base, '{text}': str(text), '{body}': f'--body-file={text}' if text else ''}
    for script, arguments, needs in chosen:
        if not (root / needs).exists():
            continue
        filled = []
        for argument in arguments:
            for name, value in values.items():
                argument = argument.replace(name, value)
            if argument:
                filled.append(argument)
        yield script, filled


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--pr-text', type=Path, help='A file with the text of your pull request.')
    args = parser.parse_args(argv)
    text = args.pr_text.resolve() if args.pr_text else None
    if text and not text.is_file():
        parser.error(f'{args.pr_text} is not a file.')
    base, name = base_of(root)
    ahead = bool(base) and base != git(root, 'rev-parse', 'HEAD')
    if not base:
        print('No upstream/test or origin/test here, so your commits are not checked. Run git fetch.', file=sys.stderr)
    failed, count = [], 0
    for script, arguments in commands(root, base if ahead else '', text):
        count += 1
        result = subprocess.run([sys.executable, str(root / 'tools' / script), *arguments], cwd=root,
                                capture_output=True, text=True, encoding='utf-8', errors='replace')
        label = ' '.join([script] + [a for a in arguments[:1] if a.startswith('--') or script == 'project_milestones.py'])
        print(f'{"ok    " if result.returncode == 0 else "FAILED"} {label}', flush=True)
        if result.returncode:
            failed.append(label)
            print('\n'.join('       ' + line for line in (result.stdout + result.stderr).strip().splitlines()))
    if git(root, 'status', '--porcelain'):
        print('You have changes that are not committed. The commit checks did not see them.')
    if failed or not base:
        print(f'{len(failed)} of {count} checks failed.' if failed else 'Your commits were not checked.', file=sys.stderr)
        return 1
    print(f'{count} checks passed' + (f' (your commits since {name}).' if ahead else f' (no commits after {name}).')
          + ' Now run the tests for what you changed.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
