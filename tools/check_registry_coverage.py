"""Fail a pull request into test that changes code but registers no fix for it (DeadManWalking, Dec 19).

Confirmed fixes kept being undone by later changes (#800), so each repository records its fixes in
regression_guards/fixes.json and tools/check_fix_registry.py keeps that record true. This check makes sure the
record grows with the code: every pull request into ``test`` that changes code either adds or changes a registry
entry whose ``code`` (or ``files``) list covers at least one changed code file, or says why it needs none with a
line in its description:

    Guards: none needed - <reason>

Exempt: promotions (head branch ``test`` or ``production``) and release or refresh pull requests labelled
``no-guards-needed``. The same file runs in T3BackEndServer, T3FrontEndClient, Tribes3MapTool and T3ServerGroup.

    python tools/check_registry_coverage.py --base <sha> --head <sha> --pr <number>

With --pr it reads the pull request's description, labels and head branch from the GitHub API (in CI with the
run's read-only token in REGISTRY_READ_TOKEN, locally with gh), so the description never passes through the
workflow file or a command line. Without --pr, give --head-ref, --labels and --body-file by hand.
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = 'regression_guards/fixes.json'
PROMOTION_HEADS = {'test', 'production'}
EXEMPT_LABEL = 'no-guards-needed'
CODE_SUFFIXES = {
    '.py', '.pyw', '.lua', '.ps1', '.sh', '.bat', '.cmd', '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx',
    '.c', '.cpp', '.h', '.hpp', '.cs',
}
# Folders that never hold shipped code: docs, plans, CI and harness config, test data.
NOT_CODE_DIRS = {
    'docs', 'project', '.github', '.claude', '.cursor', '.gemini', '.githooks', 'regression_guards',
    'examples', 'testdata', 'test-fixtures', 'fixtures', 'tests', 'third-party-notices',
}
# Lists and contracts that change by release or review, not by a code fix.
NOT_CODE_FILES = {
    'store-maps.json', 'shared-contracts.json', 'source-revisions.json', 'starting_quips.json',
    'servers/server-group.json', 'servers/server-group-test.json',
}
# Registry fields that only record status; editing them alone does not register a change.
STATUS_FIELDS = {'in_game', 'issues'}
GUARD_PATH = re.compile(r'(?:[\w-]+/)*[\w-]+\.[^\W\d]\w*\.[^\W\d]\w*')
GUARDS_LINE = re.compile(r'^\s*Guards:\s*none needed\s*[-\u2013\u2014:]\s*(\S.*?)\s*$', re.IGNORECASE | re.MULTILINE)


def is_code(name):
    """True when a changed path is code or runtime JSON the game, host or tool reads."""
    path = PurePosixPath(name.replace('\\', '/'))
    text = path.as_posix()
    if text in NOT_CODE_FILES or path.name in NOT_CODE_FILES:
        return False
    if any(part in NOT_CODE_DIRS for part in path.parts[:-1]):
        return False
    stem = path.stem.lower()
    if stem.startswith('test_') or stem.endswith('_test') or stem.endswith('_fixture') or '.fixture' in path.name:
        return False
    suffix = path.suffix.lower()
    return suffix in CODE_SUFFIXES or suffix == '.json'


def entry_files(entry):
    return {str(name).replace('\\', '/') for name in (entry.get('code') or entry.get('files') or [])}


def only_guard_moves(previous, entry, replacements):
    """Recognize ordered moves of the same guard methods during a module split."""
    before, after = previous.get('guards'), entry.get('guards')
    for paths in (before, after):
        if not isinstance(paths, list) or not all(isinstance(p, str) and GUARD_PATH.fullmatch(p) for p in paths):
            return False
        if len(set(paths)) != len(paths):
            return False
    if len(before) != len(after):
        return False

    names = [path.split('.', 1)[1] for path in before]
    moves = {}
    for old, new in zip(before, after):
        if old == new:
            continue
        module, cls, method = old.split('.')
        new_module, new_cls, new_method = new.split('.')
        if module == new_module or method != new_method or new in before:
            return False
        # A renamed class or ambiguous Class.method needs an explicit one-to-one replacement.
        if (cls != new_cls or names.count(f'{cls}.{method}') > 1) and not any(
                isinstance(r, dict) and r.get('fix') == entry.get('id')
                and r.get('dropped') == [old] and r.get('by') == [new] for r in replacements):
            return False
        moves[old] = new

    # A change note can name the same guard. Only its matching test path may follow the move.
    if previous.get('changed') == entry.get('changed'):
        return True
    history = deepcopy(previous.get('changed'))
    if not isinstance(history, list):
        return False
    for change in history:
        if not isinstance(change, dict) or not isinstance(change.get('guards', []), list):
            return False
        for guard in change.get('guards', []):
            if isinstance(guard, dict) and isinstance(guard.get('test'), str) and guard['test'] in moves:
                guard['test'] = moves[guard['test']]
    return history == entry.get('changed')


def touched_entries(old, new):
    """New entries and edits beyond status updates and guard module moves."""
    before = {entry.get('id'): entry for entry in (old or {}).get('fixes', []) if isinstance(entry, dict)}
    prior = (old or {}).get('replaced', [])
    records = (new or {}).get('replaced', [])
    replacements = []
    if isinstance(prior, list) and isinstance(records, list) and prior != records:
        replacements = [r for r in records if r not in prior]
    rows = []
    for entry in (new or {}).get('fixes', []):
        if not isinstance(entry, dict):
            continue
        previous = before.get(entry.get('id'))
        if previous is None:
            rows.append(entry)
            continue
        keys = (set(entry) | set(previous)) - STATUS_FIELDS
        edits = {key for key in keys if entry.get(key) != previous.get(key)}
        if not edits:
            continue
        if edits in ({'guards'}, {'guards', 'changed'}) and only_guard_moves(previous, entry, replacements):
            continue
        rows.append(entry)
    return rows


def guards_reason(body):
    match = GUARDS_LINE.search(body or '')
    return match.group(1) if match else ''


@dataclass
class Result:
    ok: bool
    reason: str
    unguarded: list = field(default_factory=list)
    stale: list = field(default_factory=list)
    covered: list = field(default_factory=list)


# FIX(registry-coverage-ci) T3BackEndServer#869: pull requests into test that change code must register guards.
# Depends on: CI passing the PR base and head commits and number on the pull_request event with full history, the
# pulls API giving the description, labels and head repository, and the registry's "code" lists naming paths.
def evaluate(changed, old_registry, new_registry, body='', head_ref='', labels=()):
    """Decide the check from the changed paths, the registry before and after, and the PR's details."""
    if head_ref in PROMOTION_HEADS:
        return Result(True, f'Promotion from {head_ref}: exempt.')
    if EXEMPT_LABEL in {label.strip() for label in labels}:
        return Result(True, f'Labelled {EXEMPT_LABEL}: exempt.')
    code = sorted({name.replace('\\', '/') for name in changed if is_code(name)})
    if not code:
        return Result(True, 'No code changed.')
    reason = guards_reason(body)
    if reason:
        return Result(True, f'The description says no guard is needed: {reason}', unguarded=code)
    touched = touched_entries(old_registry, new_registry)
    covered = sorted({name for entry in touched for name in entry_files(entry)} & set(code))
    unguarded = [name for name in code if name not in covered]
    stale = [entry.get('id', '?') for entry in touched if not entry_files(entry) & set(code)]
    if not touched:
        return Result(False, f'Code changed but {REGISTRY} has no new or changed entry.', unguarded=unguarded)
    if stale:
        return Result(False, 'These new or changed entries cover none of the changed code files: '
                      + ', '.join(stale) + '.', unguarded=unguarded, stale=stale, covered=covered)
    return Result(True, 'Registered: ' + ', '.join(entry.get('id', '?') for entry in touched) + '.',
                  unguarded=unguarded, covered=covered)


def git(root, *args):
    # Windows can drop empty Git config values from a patched environment; pass a full copy.
    return subprocess.run(['git', *args], cwd=root, env=os.environ.copy(), capture_output=True, check=True,
                          text=True, encoding='utf-8').stdout


def changed_files(root, base, head):
    """Paths the pull request adds or changes (git diff base...head); deleted files carry no fix."""
    return [line for line in git(root, 'diff', '--name-only', '--diff-filter=ACMRT', f'{base}...{head}').splitlines()
            if line]


def registry_at(root, rev):
    try:
        text = git(root, 'show', f'{rev}:{REGISTRY}')
    except subprocess.CalledProcessError:
        return {}
    return json.loads(text)


def explain(result):
    lines = [result.reason]
    if result.covered:
        lines.append('Covered by the registry: ' + ', '.join(result.covered))
    if not result.ok:
        lines.append('')
        lines.append('This pull request into test changes code without a regression guard entry.')
        if result.unguarded:
            lines.append('Unguarded code files:')
            lines.extend(f'  - {name}' for name in result.unguarded)
        lines += [
            '',
            'To fix it, do one of these:',
            f'  1. Add or update an entry in {REGISTRY} whose "code" list names the file(s) the fix is in, with',
            '     its FIX(<id>) comment, Depends on: line and guard test (AGENTS.md, "Protect confirmed fixes").',
            '  2. If the change needs no guard, add this line to the pull request description, then save it:',
            '     Guards: none needed - <reason>',
            f'Release and refresh pull requests may carry the {EXEMPT_LABEL} label instead.',
        ]
    elif result.unguarded and not result.reason.startswith('The description'):
        lines.append('Not covered by an entry (allowed): ' + ', '.join(result.unguarded))
    return '\n'.join(lines)


def read_pull_request(repo, number):
    """The pull request from the GitHub API: in CI with the run's token, locally with gh."""
    endpoint = f'repos/{repo}/pulls/{int(number)}'
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        return json.loads(subprocess.run(['gh', 'api', endpoint], capture_output=True, timeout=30, check=True).stdout)
    headers = {'User-Agent': 'Tribes3-Modded-registry-coverage', 'Accept': 'application/vnd.github+json'}
    token = os.environ.get('REGISTRY_READ_TOKEN')
    if token:
        headers['Authorization'] = f'Bearer {token}'
    connection = http.client.HTTPSConnection('api.github.com', timeout=20)
    try:
        connection.request('GET', '/' + endpoint, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f'Cannot read {endpoint} (HTTP {response.status}).')
        return json.loads(response.read())
    finally:
        connection.close()


def pull_request_details(pr, repo):
    """(description, head branch, labels). Only a head in this repository can be a promotion."""
    head = pr.get('head') or {}
    same_repo = ((head.get('repo') or {}).get('full_name') or '').lower() == repo.lower()
    labels = [label.get('name', '') for label in pr.get('labels') or [] if isinstance(label, dict)]
    return pr.get('body') or '', head.get('ref', '') if same_repo else '', labels


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--base', required=True, help='The pull request base commit.')
    parser.add_argument('--head', required=True, help='The pull request head commit.')
    parser.add_argument('--pr', type=int, help='Read the description, labels and head branch from this pull request.')
    parser.add_argument('--repo', default=os.environ.get('GITHUB_REPOSITORY', ''), help='owner/name for --pr.')
    parser.add_argument('--head-ref', default='', help='The head branch name (without --pr).')
    parser.add_argument('--labels', default='', help='Comma-separated pull request labels (without --pr).')
    parser.add_argument('--body-file', help='A file holding the pull request description (without --pr).')
    args = parser.parse_args(argv)
    if args.pr:
        if not args.repo:
            parser.error('--pr needs --repo or GITHUB_REPOSITORY.')
        body, head_ref, labels = pull_request_details(read_pull_request(args.repo, args.pr), args.repo)
    else:
        body = Path(args.body_file).read_text(encoding='utf-8') if args.body_file else ''
        head_ref, labels = args.head_ref, [x for x in args.labels.split(',') if x]
    base = git(ROOT, 'merge-base', args.base, args.head).strip()
    try:
        result = evaluate(changed_files(ROOT, base, args.head), registry_at(ROOT, base), registry_at(ROOT, args.head),
                          body=body, head_ref=head_ref, labels=labels)
    except json.JSONDecodeError as error:
        print(f'error: {REGISTRY} is not valid JSON at the head commit: {error}', file=sys.stderr)
        return 1
    print(explain(result), file=sys.stdout if result.ok else sys.stderr)
    return 0 if result.ok else 1

if __name__ == '__main__':
    sys.exit(main())
