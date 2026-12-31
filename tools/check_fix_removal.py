"""Fail a pull request that takes a confirmed fix out of the registry (T3BackEndServer#1002).

tools/check_fix_registry.py checks that the registry and the code agree. This check compares the registry with the
pull request's base, so a fix can't leave without a trace when its comment, entry and guard tests go together.
The file is the same in every repository that has a registry. It fails when, compared with the base:

- an entry is gone from regression_guards/fixes.json (or a backend fix from the dev kit's backend_fixes.json);
- an entry lost its ``"must_stay_active": true`` mark (``"exploit": true`` is the older spelling and counts the same);
- a fix marked that way lost a guard test or a file from its ``code`` list;
- any other fix has fewer guard tests than before (a renamed or swapped guard is fine, and is listed);
- a record of an earlier replacement is gone or changed;
- a guard test that asserted something at the base is now always skipped, stops at once or asserts nothing.

The only way out is a replacement record, never a deletion. Add it to "replaced" in regression_guards/fixes.json:

    "replaced": [
      {"fix": "old-fix", "by": ["new-fix"], "issue": "T3BackEndServer#123", "reason": "What replaced it and why."},
      {"fix": "kept-fix", "dropped": ["test_a.A.test_old"], "by": ["test_a.A.test_new"], "issue": "...", "reason": "..."}
    ]

``by`` names entries of this registry; for ``dropped`` guard tests or files it names what the entry lists now. A
marked fix may only be replaced by another marked fix. The pull request's base branch decides who approves a new record:

- into ``test``, nobody extra: a replacement record needs no second admin there; the pull request still follows the review rule for ``test``;
- a promotion between shared branches needs the approval GitHub's rules ask for, and this check lists the new records;
- any other branch straight at ``production`` or ``main`` needs an admin other than the author, on the newest commit.

    python tools/check_fix_removal.py                                      before you push
    python tools/check_fix_removal.py --base <sha> --head <sha> --pr <n>   in CI
"""
from __future__ import annotations

import argparse
import ast
import http.client
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = 'regression_guards/fixes.json'
MIRROR = 'regression_guards/backend_fixes.json'
SHARED = {'test', 'production', 'main'}
ADMIN_ROLES = {'admin', 'maintain'}  # T3-Mod-Admins has one of these in every repository; T3-Mod-Devs has neither.
ISSUE = re.compile(r'^[A-Za-z0-9._-]*#\d+$')
MIN_REASON = 20
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
LUA_ASSERT = re.compile(r'\b(?:assert|error)\s*\(')  # many guards run Lua, which asserts for itself


class CheckError(Exception):
    """The check can't tell, so it fails."""


# FIX(fix-removal-ci) T3BackEndServer#1002: a registered fix leaves the registry only through a replacement record.
# Depends on: guard tests being Python classes in this repository; CI running this on every pull request with full history and the pull request's base, head and number;
# entries keeping their id; and pull-requests: read for the reviews of a new record.
def evaluate(base, head, mirror_base=None, mirror_head=None):
    """(problems, notes, new records) for the registries at the base and the head."""
    problems, notes = [], []
    before, after = entries(base), entries(head)
    old_records, records = base.get('replaced') or [], head.get('replaced') or []
    problems += [f'The record of an earlier replacement of "{r.get("fix")}" is gone or changed. Put it back.'
                 for r in old_records if r not in records]
    new = [r for r in records if r not in old_records]
    good = []
    for record in new:
        found = record_problems(record, before, after)
        problems += found
        if not found:
            good.append(record)
    usable = [r for r in old_records if r in records] + good
    whole = {r['fix'] for r in usable if not r.get('dropped')}

    for name, entry in before.items():
        now = after.get(name)
        marked = stays_active(entry)
        kind = 'must-stay-active fix' if marked else 'fix'
        if now is None:
            if name not in whole:
                problems.append(f'The {kind} "{name}" is gone from {REGISTRY}.')
            continue
        if marked and not stays_active(now):
            problems.append(f'"{name}" is no longer marked "must_stay_active": true. A marked fix always stays marked.')
        allowed = {item for r in usable if r['fix'] == name for item in r.get('dropped') or []}
        guards, guards_now = entry.get('guards') or [], now.get('guards') or []
        lost = [g for g in guards if g not in guards_now and g not in allowed]
        lost_code = [c for c in entry.get('code') or [] if c not in (now.get('code') or []) and c not in allowed]
        if marked:
            problems += [f'The must-stay-active fix "{name}" lost {item}.' for item in lost + lost_code]
        elif lost and len(set(guards_now)) < len(set(guards) - allowed):
            problems.append(f'"{name}" has fewer guard tests than before. Gone: {", ".join(lost)}.')
        elif lost or lost_code:
            notes.append(f'"{name}" no longer lists {", ".join(lost + lost_code)}. Check what took its place.')

    kept = mirrored(mirror_head or {})
    for name in sorted(mirrored(mirror_base or {}) - kept):
        if name not in whole:
            problems.append(f'The backend fix "{name}" is gone from every kit copy ({MIRROR}).')
    return problems, notes, new


class Guards:
    """Tells whether a guard test still checks something. ``read`` gives a file's text by its path, or None."""

    def __init__(self, read):
        self.read, self.modules = read, {}

    def module(self, name):
        if name not in self.modules:
            text = self.read(name.replace('.', '/') + '.py')
            try:
                self.modules[name] = ast.parse(text) if text is not None else None
            except SyntaxError as error:
                raise CheckError(f'{name}.py is not valid Python: {error}') from error
        return self.modules[name]

    def named(self, module, name, kind):
        """(module, node) of a top-level class or function, also through "from x import y"."""
        tree = self.module(module)
        for node in ast.walk(tree) if tree else ():
            if isinstance(node, kind) and node.name == name:
                return module, node
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    if (alias.asname or alias.name) == name:
                        for source in (node.module, 'tools.' + node.module):
                            if source != module and self.module(source):
                                return self.named(source, alias.name, kind)
        return None

    def method(self, module, cls, name):
        """(module of the method, its node, class) for a method of a class or of its bases."""
        found = self.named(module, cls, ast.ClassDef)
        if not found:
            return None
        module, node = found
        for item in node.body:
            if isinstance(item, FUNCTION) and item.name == name:
                return module, item, None if any(is_skip(d) for d in node.decorator_list) else node.name
        for base in node.bases:
            base = base.id if isinstance(base, ast.Name) else base.attr if isinstance(base, ast.Attribute) else ''
            inherited = self.method(module, base, name) if base != cls else None
            if inherited:
                return inherited
        return None

    def problem(self, guard):
        """Why this guard checks nothing, or None. A guard that isn't found is check_fix_registry.py's to report."""
        parts = guard.split('.')
        found = self.method(*parts) if len(parts) == 3 else None
        if not found:
            return None
        module, node, owner = found
        if owner is None or any(is_skip(d) for d in node.decorator_list):
            return 'is always skipped'
        body = [s for s in node.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
        if body and (isinstance(body[0], ast.Return) or isinstance(body[0], ast.Expr) and is_skip(body[0].value)):
            return 'stops before it checks anything'
        return None if self.asserts(module, parts[1], node, set()) else 'has no assertion'

    def asserts(self, module, cls, node, seen):
        if (module, id(node)) in seen:
            return False
        seen.add((module, id(node)))
        helpers = []
        for item in ast.walk(node):
            if isinstance(item, ast.Assert) and not isinstance(item.test, ast.Constant):
                return True
            if isinstance(item, ast.Raise):
                return True
            if isinstance(item, ast.Constant) and isinstance(item.value, str) and LUA_ASSERT.search(item.value):
                return True
            if not isinstance(item, ast.Call):
                continue
            target = item.func
            name = target.attr if isinstance(target, ast.Attribute) else getattr(target, 'id', '')
            values = item.args + [k.value for k in item.keywords]
            if re.match(r'assert|fail(If|Unless)?$', name) and (
                    not name.startswith('assert') or name.startswith('assert_') or
                    any(not isinstance(value, ast.Constant) for value in values)):
                return True
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id in ('self', 'cls'):
                helpers.append(self.method(module, cls, name))
            elif isinstance(target, ast.Name):
                helpers.append(self.named(module, name, FUNCTION))
        return any(helper and self.asserts(helper[0], cls, helper[1], seen) for helper in helpers)


def is_skip(node):
    node = node.func if isinstance(node, ast.Call) else node
    return (node.attr if isinstance(node, ast.Attribute) else getattr(node, 'id', '')) in ('skip', 'skipTest')


def emptied(base, head, read_base, read_head):
    """Guards, listed at both commits, that checked something at the base and don't any more."""
    names = {g for e in base.get('fixes') or [] for g in e.get('guards') or []}
    names &= {g for e in head.get('fixes') or [] for g in e.get('guards') or []}
    before, after, found = Guards(read_base), Guards(read_head), []
    for name in sorted(names):
        problem = after.problem(name)
        if problem and not before.problem(name):
            found.append(f'The guard test {name} {problem}. Make it check the fix again.')
    return found


def stays_active(entry):
    """The fix must always stay active. "exploit" is the older spelling of the same mark."""
    return entry.get('must_stay_active') is True or entry.get('exploit') is True


def entries(registry):
    return {e['id']: e for e in registry.get('fixes') or []}


def mirrored(record):
    return {name for ids in (record.get('files') or {}).values() for name in ids}


def record_problems(record, before, after):
    """Why a new replacement record isn't acceptable (empty when it is)."""
    if not isinstance(record, dict) or not isinstance(record.get('fix'), str):
        return ['A record under "replaced" doesn\'t name its "fix".']
    name, found = record['fix'], []
    by, dropped = record.get('by') or [], record.get('dropped') or []
    if not isinstance(by, list) or not isinstance(dropped, list):
        return [f'The replacement record for "{name}" needs lists in "by" and "dropped".']
    if not by:
        found.append(f'The replacement record for "{name}" names nothing under "by".')
    if len(str(record.get('reason') or '').strip()) < MIN_REASON:
        found.append(f'The replacement record for "{name}" needs a "reason" of at least {MIN_REASON} characters.')
    if not ISSUE.match(str(record.get('issue') or '')):
        found.append(f'The replacement record for "{name}" needs an "issue", such as T3BackEndServer#123.')
    if dropped:
        now = after.get(name) or {}
        listed = (now.get('guards') or []) + (now.get('code') or [])
        found += [f'The replacement record for "{name}" says {item} replaces something, but the entry doesn\'t '
                  'list it.' for item in by if item not in listed]
        old = before.get(name) or {}
        found += [f'The replacement record for "{name}" uses {item}, which the entry already had.'
                  for item in by if item in (old.get('guards') or []) + (old.get('code') or [])]
        return found
    if name in after:
        found.append(f'"{name}" has a replacement record but is still registered. Remove the record.')
    found += [f'The replacement record for "{name}" names "{item}", which isn\'t registered.'
              for item in by if item not in after]
    if stays_active(before.get(name) or {}) and not any(stays_active(after.get(item) or {}) for item in by):
        found.append(f'"{name}" must stay active, so an entry marked "must_stay_active": true has to replace it.')
    return found


def approved(author, head_sha, reviews, role_of):
    """The admin, other than the author, whose newest review approves the head commit. None without one."""
    newest = {}
    for review in reviews:  # GitHub lists them oldest first.
        login = ((review.get('user') or {}).get('login') or '').lower()
        if login and review.get('state') in ('APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'):
            newest[login] = review
    for login, review in newest.items():
        if (login != author.lower() and review['state'] == 'APPROVED' and review.get('commit_id') == head_sha
                and role_of(login) in ADMIN_ROLES):
            return login
    return None


def is_promotion(pr, repo):
    head, base = pr.get('head') or {}, pr.get('base') or {}
    same = ((head.get('repo') or {}).get('full_name') or '').lower() == repo.lower()
    return same and head.get('ref') in SHARED and base.get('ref') in SHARED


def needs_approval(pr, repo):
    """A new record needs another admin, except into test and on a promotion."""
    return (pr.get('base') or {}).get('ref') != 'test' and not is_promotion(pr, repo)


def record_note(record):
    """One line for the reviewer: what was replaced, by what and why."""
    dropped = f' ({", ".join(record["dropped"])})' if record.get('dropped') else ''
    return (f'Replaced: "{record["fix"]}"{dropped} by {", ".join(record["by"])}, {record["issue"]}. '
            f'Reason: {record["reason"]}')


def git(*args):
    done = subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True)
    if done.returncode:
        raise CheckError(f'git {" ".join(args)} failed: {done.stderr.decode("utf-8", "replace").strip()}')
    return done.stdout.decode('utf-8')


def python_files(commit):
    """A reader for the commit's Python files, fetched in one go."""
    listed = [line.split('\t', 1) for line in git('ls-tree', '-r', '-z', commit).split('\0') if line.endswith('.py')]
    blobs = {path: meta.split()[2] for meta, path in listed}
    done = subprocess.run(['git', '-C', str(ROOT), 'cat-file', '--batch'], capture_output=True,
                          input='\n'.join(blobs.values()).encode() + b'\n')
    if done.returncode:
        raise CheckError('git cat-file failed.')
    texts, at = {}, 0
    for path in blobs:
        end = done.stdout.index(b'\n', at)
        size = int(done.stdout[at:end].split()[2])
        texts[path] = done.stdout[end + 1:end + 1 + size].decode('utf-8', 'replace').lstrip('\ufeff')
        at = end + size + 2
    return texts.get


def read_json(commit, path, required=False):
    if not git('ls-tree', '--name-only', commit, '--', path).strip():
        if required:
            raise CheckError(f'{path} is gone.')
        return {}
    try:
        return json.loads(git('show', f'{commit}:{path}'))
    except json.JSONDecodeError as error:
        raise CheckError(f'{path} at {commit[:12]} is not valid JSON: {error}') from error


def api(path):
    """One GitHub API read: with the run's read-only token in CI, with gh on a person's computer."""
    if os.environ.get('GITHUB_ACTIONS') != 'true':
        done = subprocess.run(['gh', 'api', path], capture_output=True, timeout=30)
        if done.returncode:
            raise CheckError(f'Cannot read {path} with gh.')
        return json.loads(done.stdout)
    headers = {'User-Agent': 'Tribes3-Modded-fix-removal', 'Accept': 'application/vnd.github+json'}
    if os.environ.get('REGISTRY_READ_TOKEN'):
        headers['Authorization'] = 'Bearer ' + os.environ['REGISTRY_READ_TOKEN']
    connection = http.client.HTTPSConnection('api.github.com', timeout=20)
    try:
        connection.request('GET', '/' + path, headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise CheckError(f'Cannot read {path} (HTTP {response.status}).')
        return json.loads(response.read())
    except OSError as error:
        raise CheckError(f'Cannot read {path}: {error}') from error
    finally:
        connection.close()


def all_reviews(repo, number):
    found, page = [], 1
    while True:
        part = api(f'repos/{repo}/pulls/{number}/reviews?per_page=100&page={page}')
        found += part
        if len(part) < 100:
            return found
        page += 1


def role_of(repo, login):
    return api(f'repos/{repo}/collaborators/{login}/permission').get('role_name')


def lookup_note(repo, number):
    """Try the review and role lookups on a pull request that doesn't need them, so a fault shows up early."""
    try:
        login = api(f'repos/{repo}/pulls/{number}')['user']['login']
        reviews, role = len(all_reviews(repo, number)), role_of(repo, login)
        if role:
            return f'Approval lookup works: read {reviews} review(s), and the role of the author ({role}).'
        reason = 'GitHub gave no role.'
    except (CheckError, KeyError, TypeError, ValueError) as error:
        reason = str(error)
    return f'Approval lookup does NOT work, so a new replacement record would be refused: {reason}'


def review_problem(repo, number, head_sha):
    """Why a new replacement record isn't approved yet, or None."""
    pr = api(f'repos/{repo}/pulls/{number}')
    if not needs_approval(pr, repo):
        return None
    if approved(pr['user']['login'], head_sha, all_reviews(repo, number), lambda login: role_of(repo, login)):
        return None
    return ('Straight at production or main, a replacement record needs the approval of a T3-Mod-Admins member other '
            'than the author, on the newest commit. After the approval, run this check again. Into test the record '
            'alone is enough.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--base', default='origin/test', help='The base commit (default: origin/test).')
    parser.add_argument('--head', default='HEAD', help='The head commit (default: HEAD).')
    parser.add_argument('--pr', type=int, help='The pull request, to read who approved a new record.')
    parser.add_argument('--repo', default=os.environ.get('GITHUB_REPOSITORY', ''), help='owner/name for --pr.')
    args = parser.parse_args(argv)
    if args.pr and not args.repo:
        parser.error('--pr needs --repo or GITHUB_REPOSITORY.')
    if not args.pr and os.environ.get('GITHUB_ACTIONS') == 'true':
        parser.error('CI must pass --pr.')
    try:
        head_sha = git('rev-parse', args.head + '^{commit}').strip()
        problems, notes, new = [], [], []
        # Every merge base: with a crossed history there can be more than one, and a fix may be in only one of them.
        for base in git('merge-base', '--all', args.base, head_sha).split():
            old = read_json(base, REGISTRY)
            now = read_json(head_sha, REGISTRY, required=bool(old))
            result = evaluate(old, now, read_json(base, MIRROR), read_json(head_sha, MIRROR))
            result[0].extend(emptied(old, now, python_files(base), python_files(head_sha)))
            for kept, more in zip((problems, notes, new), result):
                kept += [item for item in more if item not in kept]
        if new and not problems:
            notes += [record_note(record) for record in new]
            if args.pr:
                problem = review_problem(args.repo, args.pr, head_sha)
                problems += [problem] if problem else []
            else:
                notes.append('A new replacement record needs no admin approval into test. Straight at production or '
                             'main it does.')
        elif args.pr:
            notes.append(lookup_note(args.repo, args.pr))
    except CheckError as error:
        print(f'error: {error}', file=sys.stderr)
        return 1
    for note in notes:
        print(f'note: {note}')
    if problems:
        print('This change takes away a confirmed fix or its protection:', file=sys.stderr)
        for problem in problems:
            print(f'  - {problem}', file=sys.stderr)
        print(f'Put it back. If something really replaced it, add a record under "replaced" in {REGISTRY}\n'
              '(the top of tools/check_fix_removal.py shows the form). Deleting it is never the way.', file=sys.stderr)
        return 1
    print('Every fix registered at the base is still registered and guarded, or has a replacement record.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
