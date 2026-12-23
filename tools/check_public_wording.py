"""Fail when text for a public repository uses a word that points at a weakness (T3BackEndServer#1002).

    python tools/check_public_wording.py --pr-event FILE --base SHA --head SHA   CI: the pull request and its commits
    python tools/check_public_wording.py --commit MESSAGE_FILE                   the commit-msg hook: message, staged lines
    python tools/check_public_wording.py --text FILE                             before you post a pull request or issue

Commits and pull requests are checked in a public repository only. A text you are about to post is always checked,
because it may be going to another repository. GitHub says which those are: the run's event file in CI, `gh` elsewhere, and only
when a word was found. If GitHub can't be asked, the repository counts as public. The output says where the word is and
never repeats the text. This file is the same in all five repositories.

A promotion (test to production, production to main) has only its title, description and branch name checked: its commits
and lines were checked on their way into test, and a public commit message can't be changed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDS = re.compile(r'exploit|cheat|vulnerab|loophole|invincib|abus(?:e|ing)|security (?:hole|bug|flaw|issue)', re.I)
# These files hold the rules and checks themselves. They name no weakness.
RULES = {'AGENTS.md', 'CONTRIBUTING.md', 'tools/check_public_wording.py', 'test_check_public_wording.py',
         'tools/check_fix_removal.py', 'test_check_fix_removal.py', 'tools/check_fix_registry.py', 'test_fix_registry.py'}


def git(*args):
    return subprocess.run(['git', '-c', 'core.quotepath=off', *args], cwd=ROOT, capture_output=True,
                          check=True).stdout.decode('utf-8', 'replace')


def added(diff):
    """(file, line number, text) of each added line, and (file, 0, name) for each new file."""
    name, number, header = None, 0, False
    for line in diff.split('\n'):
        if line.startswith('diff --git '):
            pair = line[len('diff --git '):]
            name, header = pair[len(pair) // 2 + 1:].strip('"')[2:], True  # a/NAME b/NAME: renames are off
        elif header and line.startswith('new file'):
            yield name, 0, name
        elif line.startswith('@@'):
            header, number = False, int(re.match(r'@@ -\S+ \+(\d+)', line).group(1)) - 1
        elif not header and line.startswith('+'):
            number += 1
            yield name, number, line[1:]


# FIX(public-wording) T3BackEndServer#1002: a word that points at a weakness is stopped before it is public.
# Depends on: the pull request event's title, body, base and head, and git diffs made without renames.
def findings(texts, diff=''):
    """Where the words are. texts is [(where, text)]."""
    found = [where for where, text in texts if WORDS.search(text or '')]
    return found + [f'{name}:{n}' if n else f'the name of {name if not WORDS.search(name) else "a new file"}'
                    for name, n, text in added(diff) if name not in RULES and WORDS.search(text)]


def is_promotion(pull):
    """A shared branch of this repository going to the next one. Any other pull request has text nobody checked yet."""
    ends = [(pull[side].get('repo') or {}).get('full_name') for side in ('head', 'base')]
    return (pull['head']['ref'], pull['base']['ref']) in (('test', 'production'), ('production', 'main')) \
        and ends[0] is not None and ends[0] == ends[1]


def is_public(event=None, repo=None):
    """(public?, who said so). Unknown counts as public."""
    try:
        if event is not None:
            private = event['repository']['private']
        else:
            repo = repo or re.search(r'github\.com[:/]([^/]+/[^/]+?)(?:\.git)?/?\s*$', git('remote', 'get-url', 'origin')).group(1)
            done = subprocess.run(['gh', 'api', f'repos/{repo}', '-q', '.private'], capture_output=True, timeout=20)
            private = json.loads(done.stdout) if done.returncode == 0 else None
        if isinstance(private, bool):
            return not private, 'GitHub'
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return True, 'GitHub could not say, so it counts as public'


def report(found, event=None, posting=False):
    if not found:
        print('No word that points at a weakness.')
        return 0
    public, source = (True, '') if posting else is_public(event)
    if not public:
        print('This repository is private, so its wording is free.')
        return 0
    where = 'This text may become public' if posting else f'This repository is public ({source})'
    print(f'{where}. A word that points at a weakness is in:', file=sys.stderr)
    print('\n'.join(f'  - {where}' for where in found), file=sys.stderr)
    print('Say what the change does, not what was weak, and keep the details in the private repository. See "Keep public\n'
          'text neutral" in AGENTS.md. A weakness that is still open goes to a T3-Mod-Admins member first.', file=sys.stderr)
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    kind = parser.add_mutually_exclusive_group(required=True)
    kind.add_argument('--pr-event', type=Path, help="The run's event file (GITHUB_EVENT_PATH).")
    kind.add_argument('--commit', type=Path, help='The commit message file.')
    kind.add_argument('--text', type=Path, help='A text you are about to post.')
    parser.add_argument('--base')
    parser.add_argument('--head')
    args = parser.parse_args(argv)
    diff = ('diff', '--no-ext-diff', '--no-color', '--no-renames', '-U0')
    if args.text:
        found = [f'line {n}' for n, line in enumerate(args.text.read_text(encoding='utf-8').split('\n'), 1) if WORDS.search(line)]
        return report(found, posting=True)
    if args.commit:
        message = '\n'.join(line for line in args.commit.read_text(encoding='utf-8', errors='replace').split('\n')
                            if not line.startswith('#'))
        # A merge brings in lines that were checked in their own commits; CI reads the whole pull request.
        merging = subprocess.run(['git', 'rev-parse', '-q', '--verify', 'MERGE_HEAD'], cwd=ROOT, capture_output=True).returncode == 0
        return report(findings([('the commit message', message)], '' if merging else git(*diff, '--cached')))
    if not (args.base and args.head):
        parser.error('--pr-event needs --base and --head.')
    event = json.loads(args.pr_event.read_text(encoding='utf-8'))
    pull = event['pull_request']
    texts = [('the title', pull['title']), ('the description', pull['body']), ('the branch name', pull['head']['ref'])]
    if is_promotion(pull):
        return report(findings(texts), event)
    for commit in git('rev-list', f'{args.base}..{args.head}').split():
        texts.append((f'the message of commit {commit[:8]}', git('log', '-1', '--format=%B', commit)))
    return report(findings(texts, git(*diff, f'{args.base}...{args.head}')), event)


if __name__ == '__main__':
    sys.exit(main())
