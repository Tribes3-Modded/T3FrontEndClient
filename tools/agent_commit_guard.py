"""Coding-agent shell hook: keep agents off the shared branches and on the commit-msg hook.

Blocks a shell command that runs `git commit` while main, test or production is checked
out, or a `git push` that would update one of them (an explicit refspec, or a push with
no refspec while one is checked out). Changes reach them only through pull requests:
dev/<login> -> test, test -> production, production -> main. GitHub's rulesets refuse the
same things; this hook stops an agent before it gets there and says why. The file is the
same in all five Tribes3-Modded repositories.

Also blocks a shell command that runs `git commit` when it would skip the
commit-msg hook (--no-verify, -n, or a core.hooksPath override) or when this
checkout has not installed the versioned hooks yet. The commit-msg hook itself
then rejects messages without a short subject and Milestone trailer
(tools/check_commit_message.py).

Also blocks deleting a branch on GitHub: `git push --delete` or `-d`, a push whose refspec
starts with ":" (`git push origin :branch`), `gh pr merge --delete-branch` or `-d`, and a
GitHub API DELETE of a git ref. No branch is ever deleted; an unexpected branch is reported
and accounted for instead (see "Branches are never deleted" in AGENTS.md).

Two passes look at each command, and either one can block it. The first searches the text. The
second (``target_reason``) reads the words, so it also sees quoted names, nested shells and the
checkout a command really works in (``git -C``, ``cd``). It adds a push of HEAD, --all or
--mirror that reaches a shared branch, any force push, a squash, rebase or --admin merge, a file
or branch written through the GitHub API, and a changed core.hooksPath. It can't see a branch
name that a script works out while it runs; the rulesets are the backstop for that.

The first pass also blocks a harmless command that only mentions a forbidden one. To write such
text into a file, use your tool's file editor instead of a shell command.

One script serves every agent tool that supports shell hooks:

* Claude Code (.claude/settings.json, PreToolUse): reads {"tool_input": {"command": ...}};
  blocks with exit code 2 and a reason on stderr.
* Cursor (.cursor/hooks.json, beforeShellExecution) with --format cursor: reads
  {"command": ...}; always answers with JSON {"permission": "allow" | "deny", ...} and
  exit code 0, because Windows PowerShell turns a 2 into a 1, which Cursor lets through.
* Gemini CLI (.gemini/settings.json, BeforeTool on run_shell_command) with --format gemini:
  same input and exit code as Claude Code.

A guard that can't do its work refuses the command. The script refuses on any error of its own.
The three hook settings refuse when Python or this file is missing or broken: each tool would
otherwise let the command through.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIT_COMMIT = re.compile(r'\bgit\b[^;&|\n]*?\bcommit\b[^;&|\n]*')
GIT_PUSH = re.compile(r'\bgit\b[^;&|\n]*?\bpush\b[^;&|\n]*')
NO_VERIFY = re.compile(r'--no-verify\b|(?:^|\s)-[a-zA-Z]*n[a-zA-Z]*(?=\s|$)')
HOOKS_OVERRIDE = re.compile(r'core\.hooksPath\s*=', re.IGNORECASE)
QUOTED = re.compile(r'"[^"]*"|\'[^\']*\'')
PROTECTED = ('main', 'test', 'production')
# A refspec whose destination is a shared branch: test, HEAD:main, +x:production, refs/heads/main.
PUSH_TO_MAIN = re.compile(r'(?:^|[\s:+])(?:refs/heads/)?(?:main|test|production)(?=\s|$)')
FLOW = ('Changes move by pull request only: dev/<github-login> -> test (you may merge your own), '
        'test -> production and production -> main (a T3-Mod-Admins member approves and merges; '
        'see "Shared branches are protected" in AGENTS.md for who may approve).')
ON_MAIN = ('Do not commit directly to main, test or production. Switch to your '
           'dev/<github-login> branch. ' + FLOW)
PUSH_MAIN = 'Do not push to main, test or production. Push your dev/<github-login> branch. ' + FLOW
PUSH_DELETE = re.compile(r'(?:^|\s)(?:--delete|-[a-zA-Z]*d[a-zA-Z]*)(?=\s|$)|(?:^|\s)\+?:[^\s:]+(?=\s|$)')
GH_PR_MERGE = re.compile(r'\bgh\b[^;&|\n]*?\bpr\s+merge\b[^;&|\n]*')
MERGE_DELETES = re.compile(r'(?:^|\s)(?:--delete-branch|-[a-zA-Z]*d[a-zA-Z]*)(?=\s|=|$)')
GH_API = re.compile(r'\bgh\b[^;&|\n]*?\bapi\b[^;&|\n]*')
API_DELETE = re.compile(r'(?:-X|--method)[\s=]*["\']?DELETE\b', re.IGNORECASE)
API_REF = re.compile(r'git/refs?/', re.IGNORECASE)
DELETE_BRANCH = ('Do not delete branches. Every branch is kept: main, test, production and one '
                 'dev/<github-login> per developer are the expected ones, and any other branch is '
                 'reported and accounted for instead (see "Branches are never deleted" in AGENTS.md).')
BYPASS = ('Commits in this repository must pass the commit-msg hook. Do not use --no-verify, '
          '-n or a core.hooksPath override; write a short summary with a Milestone: trailer '
          '(see "Explain changes in chat; keep commits short" in AGENTS.md).')
FORCE = ('Never force-push. It overwrites work that others may have. Fetch, merge the remote branch and push '
         'again; to undo a change, revert it with a new commit.')
MERGE_KIND = ('Merge with a merge commit, and never past a missing check or approval: no --squash, --rebase or '
              '--admin (see "Shared branches are protected" in AGENTS.md).')
API_WRITE = ('Do not write files or move branches through the GitHub API. Commit in a checkout and push your '
             'dev/<github-login> branch. ' + FLOW)
BROKEN = ('The agent guard failed, so this command was refused: {}. Fix tools/agent_commit_guard.py with your file '
          'editor, or report it on an issue. Do not turn the hook off.')
NOT_INSTALLED = ('The commit-msg hook is not installed in this checkout. Run '
                 '"python tools/install_git_hooks.py" first, then commit with a short summary '
                 'and a Milestone: trailer (see AGENTS.md).')


def hooks_installed():
    configured = subprocess.run(['git', '-C', str(ROOT), 'config', '--get', 'core.hooksPath'],
                                capture_output=True, text=True).stdout.strip()
    return configured == '.githooks'


def current_branch():
    return subprocess.run(['git', '-C', str(ROOT), 'branch', '--show-current'],
                          capture_output=True, text=True).stdout.strip()


def push_targets_main(segment, branch):
    """True when this `git push ...` segment would update main, test or production."""
    args = QUOTED.sub('', re.split(r'\bpush\b', segment, maxsplit=1)[1])
    if PUSH_TO_MAIN.search(args):
        return True
    words = [w for w in args.split() if not w.startswith('-')]
    # `git push` or `git push origin` pushes the checked-out branch.
    return len(words) <= 1 and branch in PROTECTED


def deletes_branch(command):
    """True when the command would delete a branch on GitHub."""
    for segment in GIT_PUSH.findall(command):
        if PUSH_DELETE.search(QUOTED.sub('', re.split(r'\bpush\b', segment, maxsplit=1)[1])):
            return True
    for segment in GH_PR_MERGE.findall(command):
        if MERGE_DELETES.search(QUOTED.sub('', re.split(r'\bmerge\b', segment, maxsplit=1)[1])):
            return True
    return any(API_DELETE.search(segment) and API_REF.search(segment) for segment in GH_API.findall(command))


def reason_to_block(command, installed=hooks_installed, branch=current_branch):
    """Return why the command must not run, or None when it may."""
    command = command or ''
    if deletes_branch(command):
        return DELETE_BRANCH
    pushes = GIT_PUSH.findall(command)
    if pushes:
        checked_out = branch()
        if any(push_targets_main(segment, checked_out) for segment in pushes):
            return PUSH_MAIN
    commits = GIT_COMMIT.findall(command)
    if not commits:
        return None
    for segment in commits:
        # Ignore flag-like text inside the quoted message itself.
        flags = QUOTED.sub('', segment)
        if NO_VERIFY.search(flags) or HOOKS_OVERRIDE.search(flags):
            return BYPASS
    if branch() in PROTECTED:
        return ON_MAIN
    if not installed():
        return NOT_INSTALLED
    return None


# FIX(agent-guard-target) T3BackEndServer#1002: the guard judges the checkout and branch a command really acts on.
# Depends on: each tool's hook passing the command and its cwd, and main() running both passes.
SHELLS = {'bash', 'sh', 'zsh', 'dash', 'pwsh', 'powershell', 'cmd', 'eval'}
PREFIXES = {'sudo', 'env', 'command', 'exec', 'time', 'nohup', 'xargs', 'then', 'do', 'else', 'elif', 'if',
            'while', 'until', '!', '&', 'export'}
ASSIGNMENT = re.compile(r'^([A-Za-z_]\w*)=(.*)$', re.S)
HEREDOC = re.compile(r'(?<!<)<<-?[ \t]*(["\']?)([A-Za-z_]\w*)\1')
HERE_STRING = re.compile(r'@\'\n.*?\n\'@|@"\n.*?\n"@', re.S)
VARIABLE = re.compile(r'\$(?:\{(\w+)\}|(\w+))')
OURS = re.compile(r'github\.com[:/]Tribes3-Modded/', re.IGNORECASE)
GIT_VALUES = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--super-prefix'}
PUSH_VALUES = {'-o', '--push-option', '--receive-pack', '--exec', '--repo'}
COMMIT_VALUES = {'-m', '-F', '--message', '--file'}
MERGE_VALUES = {'-R', '--repo', '-b', '--body', '-F', '--body-file', '-t', '--subject', '-A', '--author-email',
                '--match-head-commit'}
API_BRANCH_WRITE = re.compile(r'createCommitOnBranch|updateRefs?\b|deleteRef\b|mergeBranch\b')


def program(word):
    name = re.split(r'[\\/]', word)[-1].lower()
    return name[:-4] if name.endswith('.exe') else name


def without_heredocs(command):
    """(command without heredoc bodies and PowerShell here-strings, the bodies that a shell would run)."""
    kept, run, lines = [], [], HERE_STRING.sub("''", command).split('\n')
    while lines:
        line = lines.pop(0)
        for match in HEREDOC.finditer(line):
            ends = [i for i, body in enumerate(lines) if body.strip() == match.group(2)]
            if not ends:
                continue
            body, lines = lines[:ends[0]], lines[ends[0] + 1:]
            feeder = re.split(r'[;&|(]', line[:match.start()])[-1].split()
            if feeder and program(feeder[0]) in SHELLS:
                run.append('\n'.join(body))
        kept.append(HEREDOC.sub(' ', line))
    return '\n'.join(kept), run


def pieces(command):
    """Yield each simple command as a list of words, ('(',) and (')',) for a subshell, and the text of "$(...)"."""
    words, word, quoted, i, size = [], None, None, 0, len(command)
    while i < size:
        char, after = command[i], command[i + 1:i + 2]
        if char in '\\`' and after == '\n' and quoted != "'":  # the line continues
            i += 2
            continue
        if quoted:
            if char == quoted:
                quoted = None
            elif quoted == '"' and char == '\\' and after in ('"', '\\', '$', '`'):
                word += after
                i += 1
            elif quoted == '"' and command.startswith('$(', i):
                depth, end = 1, i + 2
                while end < size and depth:
                    depth += {'(': 1, ')': -1}.get(command[end], 0)
                    end += 1
                yield command[i + 2:end - 1]
                i = end - 1
            else:
                word += char
        elif char in '"\'':
            quoted, word = char, word or ''
        elif char == '\\' and after and not after.isalnum() and after not in '._-':
            word = (word or '') + after
            i += 1
        elif char == '#' and word is None:
            while i < size and command[i] != '\n':
                i += 1
            continue
        elif char.isspace() or char in ';&|()`' or (char in '{}' and word is None):
            if word is not None:
                words.append(word)
                word = None
            if char in ';&|()`{}\n' and words:
                yield words
                words = []
            if char in '()':
                yield (char,)
        else:
            word = (word or '') + char
        i += 1
    if word is not None:
        words.append(word)
    if words:
        yield words


def flag(word, name, shortest):
    """True for a long option, also shortened as git allows, with or without a value."""
    word = word.split('=', 1)[0]
    return len(word) >= shortest and name.startswith(word)


def short(word, letter):
    return bool(re.fullmatch(r'-[a-zA-Z]+', word)) and letter in word[1:]


def split_options(words, takes_value):
    """(options, plain words), leaving out the value of each option that takes one."""
    options, plain, words = [], [], list(words)
    while words:
        word = words.pop(0)
        if word == '--':
            return options, plain + words
        if word.startswith('-') and len(word) > 1:
            options.append(word)
            if word in takes_value and words:
                words.pop(0)
        else:
            plain.append(word)
    return options, plain


class Checkout:
    """What the guard asks about one checkout. Empty answers when it can't tell."""

    def __init__(self, folder, extra=()):
        self.folder, self.extra = str(folder), list(extra)

    def ask(self, *args):
        if '$' in self.folder:
            return ''
        done = subprocess.run(['git', '-C', self.folder, *self.extra, *args], capture_output=True, text=True,
                              timeout=10)
        return done.stdout.strip() if done.returncode == 0 else ''

    def ours(self):
        return '$' in self.folder or bool(OURS.search(self.ask('remote', '-v')))  # unknown counts as ours

    def branch(self):
        return self.ask('branch', '--show-current')

    def push_branch(self):
        """The branch on GitHub that a plain `git push` updates."""
        target = self.ask('rev-parse', '--symbolic-full-name', '@{push}').split('/', 3)
        return target[3] if target[:2] == ['refs', 'remotes'] and len(target) == 4 else ''

    def needs_hook(self):
        top = self.ask('rev-parse', '--show-toplevel')
        return bool(top and (Path(top) / 'tools' / 'install_git_hooks.py').is_file()
                    and self.ask('config', '--get', 'core.hooksPath') != '.githooks')


class Commands:
    """Reads a command line from left to right and keeps track of the folder, variables and checked-out branch."""

    def __init__(self, cwd, checkout=Checkout):
        self.cwd, self.checkout = str(cwd), checkout
        self.names, self.switched = {}, {}

    def reason(self, command, depth=0):
        if depth > 5:
            return None
        text, nested = without_heredocs(command)
        for body in nested:
            found = self.reason(body, depth + 1)
            if found:
                return found
        folders = []
        for piece in pieces(text):
            if piece == ('(',):
                folders.append(self.cwd)
                continue
            if piece == (')',):
                self.cwd = folders.pop() if folders else self.cwd
                continue
            if isinstance(piece, str):
                found = self.reason(piece, depth + 1)
            else:
                found = self.simple([self.expand(word) for word in piece], depth)
            if found:
                return found
        return None

    def expand(self, word):
        return VARIABLE.sub(lambda m: self.names.get(m.group(1) or m.group(2), m.group(0)), word)

    @staticmethod
    def path(base, folder):
        if sys.platform == 'win32':  # Git Bash writes C:/ as /c/
            folder = re.sub(r'^/([a-zA-Z])(?=/|$)', r'\1:/', folder)
        return str(Path(base) / Path(folder).expanduser())

    def simple(self, words, depth):
        if len(words) > 2 and words[1] == '=' and re.fullmatch(r'\$?\w+', words[0]):  # PowerShell: $name = value
            self.names[words[0].lstrip('$')] = words[2]
            return None
        while words:
            assigned = ASSIGNMENT.match(words[0])
            if assigned:
                self.names[assigned.group(1)] = assigned.group(2)
                if 'hookspath' in assigned.group(2).lower():
                    return BYPASS
            elif program(words[0]) not in PREFIXES:
                break
            words = words[1:]
        if not words:
            return None
        name, rest = program(words[0]), words[1:]
        if name in ('cd', 'pushd', 'set-location', 'sl', 'push-location'):
            folder = [w for w in rest if w.lower() not in ('/d', '-path', '-literalpath', '--')]
            if folder:
                self.cwd = self.path(self.cwd, folder[0])
        elif name in SHELLS:
            for word in rest:
                found = self.reason(word, depth + 1) if ' ' in word else None
                if found:
                    return found
            if name in ('eval', 'cmd'):
                return self.simple([w for w in rest if w.lower() not in ('/c', '/k')], depth + 1)
        elif name == 'git':
            return self.git(rest)
        elif name == 'gh':
            return self.gh(rest)
        return None

    def git(self, words):
        folder, extra, bypass = self.cwd, [], False
        while words and words[0].startswith('-'):
            option = words[0]
            separate = option in GIT_VALUES and len(words) > 1
            value = words[1] if separate else option.partition('=')[2]
            if option == '-C':
                folder = self.path(folder, value)
            elif option.startswith(('--git-dir', '--work-tree')) and value:
                extra.append(option.partition('=')[0] + '=' + value)
            elif 'hookspath' in value.lower():
                bypass = True
            words = words[2:] if separate else words[1:]
        if not words:
            return None
        if bypass:
            return BYPASS
        verb, rest = words[0].lower(), words[1:]
        checkout = self.checkout(folder, extra)
        if verb == 'config':
            return self.config(rest)
        if verb == 'push':
            return self.push(rest, checkout, folder)
        if verb in ('switch', 'checkout'):
            options, plain = split_options(rest, ())
            creates = any(short(o, 'b') or short(o, 'B') or short(o, 'c') or short(o, 'C') for o in options)
            if plain and (creates or len(plain) == 1 and '--' not in rest):
                self.switched[folder] = plain[0]
            return None
        if verb not in ('commit', 'merge', 'cherry-pick', 'revert', 'am'):
            return None
        options = split_options(rest, COMMIT_VALUES)[0]
        if any(flag(o, '--no-verify', 6) for o in options):
            return BYPASS
        if any(o in ('--abort', '--quit') or flag(o, '--ff-only', 6) for o in options) or not checkout.ours():
            return None
        if (self.switched.get(folder) or checkout.branch()) in PROTECTED:
            return ON_MAIN
        return NOT_INSTALLED if verb == 'commit' and checkout.needs_hook() else None

    @staticmethod
    def config(words):
        at = [i for i, word in enumerate(words) if word.lower() == 'core.hookspath']
        if not at or any(word in ('get', 'list') or word.startswith(('--get', '--list')) for word in words):
            return None
        value = words[at[0] + 1:at[0] + 2]
        removes = any(word == 'unset' or word.startswith('--unset') for word in words)
        return BYPASS if removes or (value and value[0] != '.githooks') else None

    def push(self, words, checkout, folder):
        options, plain = split_options(words, PUSH_VALUES)
        if any(flag(o, '--delete', 5) or short(o, 'd') or flag(o, '--prune', 5) for o in options):
            return DELETE_BRANCH
        if any(flag(o, '--no-verify', 6) for o in options):
            return BYPASS
        refs = plain[1:]
        pairs = [ref.lstrip('+').partition(':') for ref in refs]
        if any(colon and not source and target for source, colon, target in pairs):
            return DELETE_BRANCH
        ours = checkout.ours() or bool(OURS.search(' '.join(words)))
        if not ours:
            return None
        if (any(o.startswith('--force') or flag(o, '--force', 4) or short(o, 'f') for o in options)
                or any(ref.startswith('+') for ref in refs)):
            return FORCE
        if (any(flag(o, '--all', 4) or flag(o, '--branches', 4) or flag(o, '--mirror', 3) for o in options)
                or any(ref == ':' or ref.endswith('*') and 'tags/' not in ref for ref in refs)):
            return PUSH_MAIN
        targets = [target or source for source, _, target in pairs]
        if not refs:
            targets = ['HEAD', '' if folder in self.switched else checkout.push_branch()]
        for target in targets:
            if target in ('HEAD', '@'):
                target = self.switched.get(folder) or checkout.branch()
            if re.sub(r'^(refs/)?heads/', '', target) in PROTECTED:
                return PUSH_MAIN
        return None

    def gh(self, words):
        if words[:2] == ['pr', 'merge']:
            options, _ = split_options(words[2:], MERGE_VALUES)
            options = [o for o in options if not o.endswith('=false')]
            if any(o.startswith('--delete-branch') or short(o, 'd') for o in options):
                return DELETE_BRANCH
            if any(o.split('=')[0] in ('--squash', '--rebase', '--admin') or short(o, 's') or short(o, 'r')
                   for o in options):
                return MERGE_KIND
        if words[:1] == ['api']:
            return self.api(words[1:])
        return None

    @staticmethod
    def api(words):
        text = ' '.join(words)
        if 'graphql' in words:
            return API_WRITE if API_BRANCH_WRITE.search(text) else None
        method = re.search(r'(?:^|\s)(?:-X|--method)[\s=]*(\w+)', text)
        sends = any(re.match(r'-f|-F|--field|--raw-field|--input', word) for word in words)
        method = method.group(1).upper() if method else 'POST' if sends else 'GET'
        path = next((word for word in words if re.search(r'(^|/)repos/', word)), '')
        if method == 'GET' or not path:
            return None
        if re.search(r'/git/refs?/', path):
            return DELETE_BRANCH if method == 'DELETE' else API_WRITE
        return API_WRITE if re.search(r'/contents/|/merges$', path) else None


def target_reason(command, cwd=None, checkout=Checkout):
    """The second pass."""
    return Commands(cwd or ROOT, checkout).reason(command or '')


def command_from(payload, fmt):
    if not isinstance(payload, dict):
        return ''
    if fmt == 'cursor':
        return payload.get('command') or ''
    return (payload.get('tool_input') or {}).get('command') or ''


def answer_for(text, fmt):
    """Why the command in this hook input must not run, or None. Any failure is a reason."""
    try:
        for name in [name for name in os.environ if name.startswith('GIT_')]:
            del os.environ[name]  # Git sets these for a hook or alias; they would point every question at one checkout
        payload = json.loads(text)
        command = command_from(payload, fmt)
        if not command:
            return BROKEN.format('the hook input holds no command')
        return reason_to_block(command) or target_reason(command, payload.get('cwd'))
    except Exception as error:  # noqa: BLE001 - whatever went wrong, the command was not checked
        return BROKEN.format(f'{type(error).__name__}: {error}'[:200])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    # Gemini CLI BeforeTool hooks send the same {"tool_input": {"command": ...}} shape as
    # Claude Code and also block on exit code 2 with the reason on stderr.
    parser.add_argument('--format', choices=('claude', 'cursor', 'gemini'), default='claude')
    args = parser.parse_args(argv)
    reason = answer_for(sys.stdin.buffer.read().decode('utf-8-sig', 'replace'), args.format)
    if args.format == 'cursor':
        answer = {'permission': 'allow'}
        if reason:
            answer = {'permission': 'deny', 'user_message': reason, 'agent_message': reason}
        print(json.dumps(answer))
        return 0
    if reason:
        print(reason, file=sys.stderr)
    return 2 if reason else 0


if __name__ == '__main__':
    sys.exit(main())
