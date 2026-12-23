"""Reject commits whose message is not a short summary with a milestone.

Every commit needs a short subject line summarising the issue, milestone or
project update it makes (optionally followed by a blank line and 1-3 short
lines) and a "Milestone:" trailer naming the project milestone it advances (an
ID from project/milestones, or "none"). Explaining a change happens in the
coding tool's chat before editing, not in the commit message. The same rules
run in three places:

* locally, from .githooks/commit-msg (install with tools/install_git_hooks.py);
* for coding agents, guarded by tools/agent_commit_guard.py (Claude Code and Cursor);
* in CI, against every commit a push or pull request adds (--range).

Usage:
  python tools/check_commit_message.py MESSAGE_FILE
  python tools/check_commit_message.py --range BASE..HEAD
  python tools/check_commit_message.py --new-branch SHA BRANCH
  python tools/check_commit_message.py --tracker BASE HEAD
      Fail when commits in BASE..HEAD name a milestone whose file under
      project/milestones the branch never changed.

The milestone rules apply only to commits whose tree already contains
project/milestones, so history from before the rule is not rejected. A
repository without that folder still needs the trailer, but any ID will do. Its
older commits, from before tools/check_all.py, are not rejected either.

This file is the same in all five Tribes3-Modded repositories.
"""
import argparse
import io
import re
import subprocess
import sys
from pathlib import Path

MAX_SUBJECT = 72
SCISSORS = '# ------------------------ >8 ------------------------'
MILESTONE_TRAILER = re.compile(r'^milestones?\s*:(.*)$', re.IGNORECASE)
MILESTONE_TOKEN = re.compile(r'\b(M\d+|none)\b', re.IGNORECASE)
MILESTONE_FILE = re.compile(r'^(M\d+)-[^/]*\.md$')
TRACKER = 'project/milestones'
ANY = object()  # This repository has no milestone files, so the trailer may name any milestone.
SINCE = 'tools/check_all.py'  # Commits that hold this file came after the rule for such repositories.
ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER = re.compile(
    r'^(wip|fix(es|ed)?|update[sd]?|changes?|misc|stuff|temp|tmp|test(ing)?|'
    r'cleanup|tweaks?|minor|edits?|commit|save|\.+|-+)$', re.IGNORECASE)
TEMPLATE = """\
Expected format:

  <Short summary of the issue/milestone/project update, 72 characters or fewer>

  <Optional: 1-3 short lines>

  Milestone: M2   (the milestone in project/milestones this advances, or "none")
"""


def clean(message):
    """Drop git comments, the verbose-diff section and trailing whitespace."""
    message = message.split(SCISSORS, 1)[0]
    lines = [line.rstrip() for line in message.splitlines() if not line.startswith('#')]
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    return lines


def named_milestones(message):
    """Milestone IDs (upper case) and "none" from the message's Milestone trailers."""
    found = []
    for line in clean(message):
        trailer = MILESTONE_TRAILER.match(line.strip())
        if trailer:
            found += [t.upper() if t.lower() != 'none' else 'none'
                      for t in MILESTONE_TOKEN.findall(trailer.group(1))]
    return found


def milestone_problems(message, known):
    """Reasons the Milestone trailer is missing or wrong; known is the set of valid IDs, or ANY."""
    named = named_milestones(message)
    if not named:
        return ['Add a "Milestone: M<n>" trailer naming the milestone this change advances '
                '(python tools/project_milestones.py list), or "Milestone: none" when it is '
                'outside every milestone.']
    if known is ANY:
        return []
    unknown = sorted({n for n in named if n != 'none' and n not in known})
    if unknown:
        return [f'Unknown milestone {", ".join(unknown)}; valid IDs are '
                f'{", ".join(sorted(known, key=lambda i: int(i[1:]))) or "(none defined)"}.']
    return []


# FIX(milestone-line-everywhere) T3BackEndServer#1002: a commit needs its Milestone line without milestone files too.
# Depends on: the hook reading ANY from here, and check_range giving ANY to commits that hold SINCE.
def working_tree_milestones():
    """Milestone IDs defined in this checkout, or ANY when it has no milestone files."""
    folder = ROOT / TRACKER
    if not folder.is_dir():
        return ANY
    return {m.group(1) for p in folder.iterdir() if (m := MILESTONE_FILE.match(p.name))}


def problems(message, milestones=None):
    """Return a list of reasons the message is not acceptable (empty when fine).

    milestones is the set of valid milestone IDs; None skips the milestone rule.
    """
    lines = clean(message)
    if not lines:
        return ['The commit message is empty.']
    subject = lines[0].strip()
    if subject.startswith('Merge '):
        return []  # Git-generated merge messages; the merged commits are checked themselves.
    found = []
    if len(subject) > MAX_SUBJECT:
        found.append(f'The subject line is {len(subject)} characters; keep it to {MAX_SUBJECT}.')
    if PLACEHOLDER.match(subject.rstrip('.!')):
        found.append(f'The subject "{subject}" does not describe the change.')
    if len(lines) > 1 and lines[1].strip():
        found.append('Leave a blank line between the subject and the rest of the message.')
    if milestones is not None:
        found += milestone_problems(message, milestones)
    return found


def report(label, found):
    print(f'{label}:', file=sys.stderr)
    for item in found:
        print(f'  - {item}', file=sys.stderr)


def other_remote_branches(branch, remote='origin'):
    """Remote-tracking refs except the pushed branch itself (and the remote HEAD alias)."""
    out = subprocess.run(['git', 'for-each-ref', '--format=%(refname)', f'refs/remotes/{remote}'],
                         check=True, capture_output=True, text=True, encoding='utf-8').stdout
    skip = {f'refs/remotes/{remote}/{branch}', f'refs/remotes/{remote}/HEAD'}
    return [ref for ref in out.split() if ref not in skip]


def new_branch_revisions(sha, branch, remote='origin'):
    """git log arguments for the commits a newly pushed branch adds.

    Commits that are already on another branch of the remote were checked (or
    predate this rule) when they arrived there, so only the rest are checked.
    """
    others = other_remote_branches(branch, remote)
    return [sha, '--not', *others] if others else [sha]


def git(*args):
    return subprocess.run(['git', *args], check=True, capture_output=True, text=True,
                          encoding='utf-8').stdout


def commits(revisions):
    """(sha, message) for each non-merge commit in the revisions."""
    out = git('log', '--no-merges', '--format=%H%x00%B%x01', *revisions)
    for record in out.split('\x01'):
        record = record.strip('\n')
        if record:
            yield tuple(record.split('\x00', 1))


def tree_milestones(data, oid_bytes):
    """Read direct children only. A Git tree stores mode, space, name, NUL, raw object ID."""
    ids = set()
    offset = 0
    while offset < len(data):
        start = data.index(b' ', offset) + 1
        end = data.index(b'\0', start)
        match = MILESTONE_FILE.match(data[start:end].decode('utf-8', errors='replace'))
        if match:
            ids.add(match.group(1))
        # Binary IDs can contain NULs and newlines. Skip by width, not delimiter.
        offset = end + 1 + oid_bytes
        if offset > len(data):
            raise ValueError('Truncated milestone tree entry')
    return ids


def milestone_history(shas):
    # FIX(milestone-history-batch) #956
    # Depends on: git cat-file --batch returning each commit's own tracker in request order.
    requests = [f'{sha}:{TRACKER}'.encode('ascii') for sha in shas]
    if not requests:
        return
    result = subprocess.run(['git', 'cat-file', '--batch'], check=True, capture_output=True,
                            input=b'\n'.join(requests) + b'\n')
    stream = io.BytesIO(result.stdout)
    for request in requests:
        header = stream.readline()
        if header == request + b' missing\n':
            yield None  # Before the tracker existed.
            continue
        oid, kind, size = header.split()
        if kind != b'tree' or len(oid) not in (40, 64):
            raise ValueError(f'Expected a milestone tree for {request!r}')
        data = stream.read(int(size))
        if stream.read(1) != b'\n':
            raise ValueError(f'Incomplete milestone tree for {request!r}')
        yield tree_milestones(data, len(oid) // 2) if data else None


def commit_milestones(sha):
    """Milestone IDs defined in a commit's own tree, or None if it predates the tracker."""
    return next(milestone_history([sha]))


def holding(shas, path):
    """The commits whose own tree holds path."""
    if not shas:
        return set()
    result = subprocess.run(['git', 'cat-file', '--batch-check'], check=True, capture_output=True, text=True,
                            encoding='utf-8', input=''.join(f'{sha}:{path}\n' for sha in shas)).stdout
    return {sha for sha, line in zip(shas, result.splitlines(), strict=True) if not line.endswith(' missing')}


def tracked_commits(revisions):
    history = list(commits(revisions))
    trees = milestone_history(sha for sha, _ in history)
    for (sha, message), milestones in zip(history, trees, strict=True):
        yield sha, message, milestones


def check_range(spec):
    revisions = spec if isinstance(spec, list) else [spec]
    failed = 0
    checked = 0
    history = list(tracked_commits(revisions))
    ruled = holding([sha for sha, _, _ in history], SINCE) if working_tree_milestones() is ANY else set()
    for sha, message, milestones in history:
        checked += 1
        if milestones is None and sha in ruled:
            milestones = ANY
        found = problems(message, milestones)
        if found:
            failed += 1
            subject = (clean(message) or [''])[0]
            report(f'{sha[:12]} {subject}', found)
    if failed:
        print(f'\n{failed} of {checked} commit(s) do not follow the commit message rules.\n', file=sys.stderr)
        print(TEMPLATE, file=sys.stderr)
        return 1
    print(f'{checked} commit message(s) follow the rules.')
    return 0


def tracker_problems(base, head):
    """Milestones named by commits in base..head whose file the branch never changed."""
    named = set()
    for _, message, milestones in tracked_commits([f'{base}..{head}']):
        if milestones is not None:
            named |= {n for n in named_milestones(message) if n != 'none'}
    if not named:
        return []
    changed = git('diff', '--name-only', f'{base}...{head}', '--', TRACKER).split()
    touched = {m.group(1) for path in changed
               if (m := MILESTONE_FILE.match(path.rsplit('/', 1)[-1]))}
    return [f'Commits name {m} but {TRACKER}/{m}-*.md was not updated on this branch; add a '
            f'progress-log line (python tools/project_milestones.py log {m} "...") and update '
            'its issues and status, then run python tools/project_milestones.py sync-github.'
            for m in sorted(named - touched, key=lambda i: int(i[1:]))]


def check_tracker(base, head):
    found = tracker_problems(base, head)
    if found:
        report('The project milestones were not kept current', found)
        return 1
    print('Every milestone named by these commits was updated on the branch.')
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('message_file', nargs='?', type=Path)
    group.add_argument('--range', dest='range_spec')
    group.add_argument('--new-branch', nargs=2, metavar=('SHA', 'BRANCH'),
                       help='check commits of a newly pushed branch that no other remote branch has')
    group.add_argument('--tracker', nargs=2, metavar=('BASE', 'HEAD'),
                       help='require the milestone files named in BASE..HEAD to be updated')
    args = parser.parse_args(argv)
    if args.tracker:
        return check_tracker(*args.tracker)
    if args.new_branch:
        return check_range(new_branch_revisions(*args.new_branch))
    if args.range_spec:
        return check_range(args.range_spec)
    found = problems(args.message_file.read_text(encoding='utf-8', errors='replace'),
                     working_tree_milestones())
    if found:
        report('Commit rejected: the message does not follow the rules', found)
        print('\n' + TEMPLATE, file=sys.stderr)
        # FIX(kept-message-path) The hint names the file Git gave the hook. In a second worktree .git is a file.
        # Depends on: .githooks/commit-msg passing Git's own path to the message.
        kept = args.message_file.as_posix()
        print(f'Your message was kept in {kept}; reuse it with \'git commit -e -F "{kept}"\'.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
