"""Pick and run the tests a change actually touches (Tribes3MapTool#593).

The same file works in Tribes3MapTool, T3BackEndServer and T3FrontEndClient, paired with each repository's
tools/affected_tests.json (test roots, run-everything paths, and modules CI cannot run).
Adapted from T3BackEndServer f88b09ef's selector for the Starter's local test runs.

    python tools/affected_tests.py --base origin/test
    python tools/affected_tests.py --base origin/test --jobs 2 --minutes 5
    python tools/affected_tests.py --base origin/test --jobs 4 --minutes 8 --everything-minutes 14
    python tools/affected_tests.py --base origin/test --list

The change is everything between the merge base of --base and HEAD, plus uncommitted and untracked files.

If the change touches a run-everything path (requirements*.txt, .github/workflows/*, tools/affected_tests.py,
tools/affected_tests.json, Python version files, or any path configured in tools/affected_tests.json) or deletes or
renames a non-test module, the full runnable suite runs.

Otherwise tests are picked in this order:
  1. test modules the change adds or edits;
  2. guard tests of every regression_guards/fixes.json entry whose files or "Depends on:" conditions the change
     touches, of every entry the change adds or edits in the registry, and of every must-stay-active entry;
  3. tests that name or call a touched function, method or class, or reference a touched Python file;
  4. every test module that directly or transitively imports a touched Python module (including changed test helpers
     and module-level changes);
  5. for Lua and data files, tests that open them (by path or file name; Lua loaded indirectly through another Lua
     runtime is caught by the weekly full run on test).

When in doubt, the tool runs too much rather than too little: unparseable test files run, and every importer runs
rather than being left in a non-run "listed only" bucket. Modules configured under cannot_run_in_ci in
tools/affected_tests.json are skipped with their issue and reason and are never reported as passed.

Picked modules run in parallel from the test root CI discovers them in, one process per module, longest first by the
largest of: the last known time (--times, default .git/affected_tests_times.json, updated after each run), the time a
module ran before it timed out (kept beside it in affected_tests_timeouts.json until it finishes), and the rough seconds
committed in tools/test_times.json. The last two only order; they never decide what runs or fits. When a
run-everything path changed, --everything-minutes (if given) replaces --minutes as the total time; the output says
which limit is used and why. --jobs (default 2) limits
the processes, --minutes (default 5) the total time, and each module gets a timeout of the time remaining. A test that
did not run is never reported as passed. A guard module that does not fit, cannot start, times out, or has no module
any more is an error (exit 2). Exit 1 means a test failed, timed out, no time was left, or a non-doc file changed
and no module ran (whether or not the repository has always-run guards). Each pick records the changed files it came
from; a changed .py or .lua file that no picked runnable module came from is named in the summary as not tested.
"""
from __future__ import annotations

import argparse
import ast
import difflib
import fnmatch
import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REGISTRY = 'regression_guards/fixes.json'
CONFIG_PATH = 'tools/affected_tests.json'
TIMES_NAME = 'affected_tests_times.json'
TIMEOUTS_NAME = 'affected_tests_timeouts.json'
ORDER_PATH = 'tools/test_times.json'
TEST_FILE = re.compile(r'(^|/)test_[^/]*\.py$')
LUA_SUFFIXES = {'.lua'}
DATA_SUFFIXES = {'.json', '.yml', '.yaml', '.ini', '.txt', '.csv', '.toml', '.cfg'}
DOC_SUFFIXES = {'.md', '.mdc'}
DEFAULT_RUN_EVERYTHING = [
    'requirements*.txt',
    '.github/workflows/*',
    'tools/affected_tests.py',
    'tools/affected_tests.json',
    '.python-version',
    'pyproject.toml',
    'runtime.txt',
]
IDENT = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
LUA_FUNC = re.compile(
    r'\b(?:local\s+)?function\s+([A-Za-z_][\w.:]*)|\b([A-Za-z_][\w.]*)\s*=\s*function\b')
LUA_LOCAL = re.compile(r'\blocal\s+([A-Za-z_]\w*)\s*=')
PY_TOP_ASSIGN = re.compile(r'^([A-Za-z_]\w*)\s*(?::[^=]+)?=[^=]')
PY_CLASS = re.compile(r'^class\s+([A-Za-z_]\w*)')
COMMON = {
    'main', 'run', 'load', 'loads', 'save', 'read', 'write', 'get', 'set', 'name', 'names', 'path', 'paths', 'data',
    'value', 'values', 'text', 'check', 'test', 'open', 'close', 'start', 'stop', 'update', 'build', 'parse', 'find',
    'make', 'init', 'setup', 'reset', 'clear', 'add', 'remove', 'show', 'hide', 'draw', 'render', 'apply', 'call',
    'copy', 'keys', 'items', 'size', 'count', 'index', 'line', 'lines', 'file', 'files', 'root', 'self', 'args',
}


def git(root, *args, check=True):
    done = subprocess.run(['git', *args], cwd=root, capture_output=True)
    if check and done.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout


def repo_root():
    here = Path(__file__).resolve().parents[1]
    try:
        top = git(here, 'rev-parse', '--show-toplevel').decode().strip()
        return Path(top)
    except Exception:
        return here


def show(root, rev, path):
    done = subprocess.run(['git', 'show', f'{rev}:{path}'], cwd=root, capture_output=True)
    return done.stdout.decode('utf-8', 'replace') if done.returncode == 0 else None


def read_worktree(root, path):
    p = root / path
    if not p.is_file():
        return None
    return p.read_bytes().decode('utf-8', 'replace')


def normalize_root(entry):
    s = str(entry).replace('\\', '/').strip().strip('/')
    return '.' if not s or s == '.' else s


def load_config(root):
    cfg = {
        'test_roots': ['.'],
        'run_everything': list(DEFAULT_RUN_EVERYTHING),
        'cannot_run_in_ci': {},
    }
    raw = read_worktree(root, CONFIG_PATH)
    if not raw:
        return cfg
    try:
        data = json.loads(raw)
    except ValueError as err:
        raise RuntimeError(f'{CONFIG_PATH}: invalid JSON: {err}') from err
    if not isinstance(data, dict):
        raise RuntimeError(f'{CONFIG_PATH}: expected a JSON object')
    if isinstance(data.get('test_roots'), list) and data['test_roots']:
        roots = []
        for r in data['test_roots']:
            nr = normalize_root(r)
            if nr not in roots:
                roots.append(nr)
        cfg['test_roots'] = roots
    if isinstance(data.get('run_everything'), list):
        for pat in data['run_everything']:
            if isinstance(pat, str) and pat not in cfg['run_everything']:
                cfg['run_everything'].append(pat)
    new_test_guard = data.get('new_test_guard')
    if new_test_guard is not None:
        if (not isinstance(new_test_guard, str) or not is_test(new_test_guard)
                or Path(new_test_guard).is_absolute() or '..' in Path(new_test_guard).parts):
            raise RuntimeError(f'{CONFIG_PATH}: new_test_guard must name a repository test module')
        cfg['new_test_guard'] = new_test_guard
    if isinstance(data.get('cannot_run_in_ci'), dict):
        skipped = {}
        for mod, info in data['cannot_run_in_ci'].items():
            key = str(mod).replace('\\', '/')
            if isinstance(info, dict):
                skipped[key] = {
                    'issue': str(info.get('issue', '')),
                    'reason': str(info.get('reason', '')),
                }
            else:
                skipped[key] = {'issue': '', 'reason': str(info)}
        cfg['cannot_run_in_ci'] = skipped
    return cfg


def changed_files(root, base):
    merge_base = git(root, 'merge-base', base, 'HEAD').decode().strip()
    rows = git(root, 'diff', '--name-status', '--no-renames', merge_base).decode('utf-8', 'replace')
    changed = {}
    for line in rows.splitlines():
        if not line.strip():
            continue
        status, path = line.split('\t', 1)
        changed[path] = status[0]
    for path in git(root, 'ls-files', '--others', '--exclude-standard', '-z').decode('utf-8', 'replace').split('\0'):
        if path:
            changed[path] = 'A'
    return merge_base, changed


def changed_lines(root, merge_base, path, status):
    """Line numbers (1-based) of the new side that the change adds or edits, and of the old side it removes."""
    old = '' if status == 'A' else (show(root, merge_base, path) or '')
    new = '' if status == 'D' else (read_worktree(root, path) or '')
    old_lines, new_lines = old.splitlines(), new.splitlines()
    new_hit, old_hit = set(), set()
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == 'equal':
            continue
        old_hit.update(range(i1 + 1, i2 + 1))
        new_hit.update(range(j1 + 1, j2 + 1))
        if tag == 'insert':
            new_hit.add(max(j1, 1))
        if tag == 'delete':
            old_hit.add(max(i1, 1))
    return old_lines, new_lines, old_hit, new_hit


class Symbols:
    def __init__(self):
        self.names = {}        # name -> set of files
        self.whole = set()     # names of touched files whose change is not inside a named function
        self.module_level = set()

    def add(self, name, path):
        name = name.split('.')[-1].split(':')[-1]
        if not name or name.startswith('__') or len(name) < 3 or name in COMMON:
            return
        self.names.setdefault(name, set()).add(path)


def python_units(text):
    """Map each line to the qualified name of the function/class that holds it, and list definitions."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return None, None
    spans = []

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qual = f'{prefix}.{child.name}' if prefix else child.name
                start = min([child.lineno] + [d.lineno for d in child.decorator_list])
                spans.append((start, child.end_lineno or child.lineno, qual, child.name,
                              isinstance(child, ast.ClassDef)))
                walk(child, qual)
    walk(tree, '')
    return tree, spans


def python_touched(path, old_lines, new_lines, old_hit, new_hit, syms):
    found = False
    for lines, hits in ((old_lines, old_hit), (new_lines, new_hit)):
        if not hits:
            continue
        text = '\n'.join(lines)
        tree, spans = python_units(text)
        if spans is None:
            continue
        found = True
        tops = {}   # line -> (qual, name, is_class, depth)
        for start, end, qual, name, is_class in spans:
            for n in range(start, end + 1):
                prev = tops.get(n)
                depth = qual.count('.')
                if prev is None or depth > prev[3]:
                    tops[n] = (qual, name, is_class, depth)
        for n in hits:
            unit = tops.get(n)
            if unit is None:
                syms.module_level.add(path)
                if 1 <= n <= len(lines):
                    m = PY_TOP_ASSIGN.match(lines[n - 1])
                    if m:
                        syms.add(m.group(1), path)
                continue
            qual, name, is_class, depth = unit
            syms.add(name, path)
            if is_class and 1 <= n <= len(lines) and (PY_CLASS.match(lines[n - 1].strip()) or
                                                       not lines[n - 1].startswith((' ', '\t'))):
                syms.add(name, path)
    return found


LUA_LONG_OPEN = re.compile(r'(--)?\[(=*)\[')


def lua_clean(lines):
    """Lua lines with comments and string contents blanked, long brackets included."""
    out = []
    long_close = None
    for raw in lines:
        line = raw
        if long_close is not None:
            m = long_close.search(line)
            if not m:
                out.append('')
                continue
            line = line[m.end():]
            long_close = None
        res = []
        i = 0
        while i < len(line):
            if line.startswith('--', i):
                m = LUA_LONG_OPEN.match(line, i + 2)
                if m:
                    close = re.compile(r'\]' + '=' * len(m.group(2)) + r'\]')
                    e = close.search(line, m.end())
                    if e:
                        i = e.end()
                        continue
                    long_close = close
                break
            m = LUA_LONG_OPEN.match(line, i)
            if m and not m.group(1):
                close = re.compile(r'\]' + '=' * len(m.group(2)) + r'\]')
                e = close.search(line, m.end())
                res.append('""')
                if e:
                    i = e.end()
                    continue
                long_close = close
                break
            ch = line[i]
            if ch in '"\'':
                j = i + 1
                while j < len(line) and line[j] != ch:
                    j += 2 if line[j] == '\\' else 1
                res.append('""')
                i = j + 1
                continue
            res.append(ch)
            i += 1
        out.append(''.join(res))
    return out


def lua_units(lines):
    """For each line, the innermost named Lua function that holds it."""
    owner = {}
    stack = []
    word = re.compile(r'\b(function|if|for|while|do|repeat|end|until)\b')

    def current():
        return next((n for kind, n in reversed(stack) if kind == 'fn' and n), None)

    for idx, line in enumerate(lua_clean(lines), 1):
        owner[idx] = current()
        for m in word.finditer(line):
            tok = m.group(1)
            if tok == 'function':
                fm = LUA_FUNC.search(line)
                name = None
                if fm and fm.start() <= m.start() < fm.end():
                    name = fm.group(1) or fm.group(2)
                stack.append(('fn', name))
                if name and owner[idx] is None:
                    owner[idx] = name
            elif tok in ('if', 'repeat', 'do'):
                stack.append(('blk', None))
            elif tok in ('end', 'until'):
                if stack:
                    stack.pop()
    return owner


def lua_touched(path, old_lines, new_lines, old_hit, new_hit, syms):
    for lines, hits in ((old_lines, old_hit), (new_lines, new_hit)):
        if not hits:
            continue
        owner = lua_units(lines)
        for n in hits:
            name = owner.get(n)
            if 1 <= n <= len(lines):
                m = LUA_FUNC.search(lines[n - 1])
                if m:
                    name = m.group(1) or m.group(2)
            if name:
                syms.add(name, path)
            else:
                syms.module_level.add(path)


def is_test(path):
    return bool(TEST_FILE.search(path))


def repo_python_files(root):
    files = git(root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard').decode('utf-8', 'replace')
    return sorted({p for p in files.split('\0') if p and p.endswith('.py') and (root / p).is_file()})


def test_modules(root):
    return [p for p in repo_python_files(root) if is_test(p)]


def dotted(path):
    return path[:-3].replace('/', '.')


def file_stem(path):
    p = Path(path)
    if p.name == '__init__.py':
        return p.parent.name if p.parent != Path('.') else ''
    return p.stem


def load_registry(text):
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    fixes = data.get('fixes') if isinstance(data, dict) else data
    return fixes if isinstance(fixes, list) else []


def stays_active(entry):
    return entry.get('must_stay_active') is True


def identifiers(text):
    return set(IDENT.findall(text))


def distinctive(name):
    """A name unlikely to be an ordinary word in a Depends on sentence."""
    return '_' in name or (name[:1].isupper() and not name.isupper()) or len(name) >= 12


def depends_touched(entry, touched_names, changed_paths):
    hits = []
    bases = {Path(p).name for p in changed_paths} | {Path(p).stem for p in changed_paths}
    for cond in entry.get('depends_on', []) or []:
        ids = identifiers(cond)
        named = sorted(n for n in ids & touched_names if distinctive(n))
        files = sorted(b for b in bases if '.' in b and b in cond)
        if named or files:
            hits.append((cond, named + files))
    return hits


def imports_module_regex(text, stems):
    for stem in stems:
        if re.search(rf'^\s*(?:from\s+[\w.]*\b{re.escape(stem)}\s+import\b|import\s+[\w.]*\b{re.escape(stem)}\b)',
                     text, re.M):
            return True
        if re.search(rf'import_module\(\s*[\'\"][\w.]*{re.escape(stem)}[\'\"]', text):
            return True
    return False


def extract_imported_stems(path, text, repo_stems):
    """Return (set_of_imported_repo_stems, parse_ok) for a Python file."""
    found = set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        for stem in repo_stems:
            if imports_module_regex(text, [stem]):
                found.add(stem)
        return found, False

    def add_dotted(name):
        if not name:
            return
        for part in name.split('.'):
            if part in repo_stems:
                found.add(part)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add_dotted(alias.name)
        elif isinstance(node, ast.ImportFrom):
            add_dotted(node.module)
            for alias in node.names:
                if alias.name != '*' and alias.name in repo_stems:
                    found.add(alias.name)
        elif isinstance(node, ast.Call):
            fn = node.func
            fn_name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else '')
            if fn_name in ('import_module', '__import__') and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                    add_dotted(arg0.value)
            elif fn_name in ('spec_from_file_location', 'load_source') and len(node.args) >= 2:
                arg1 = node.args[1]
                if isinstance(arg1, ast.Constant) and isinstance(arg1.value, str):
                    st = Path(arg1.value).stem
                    if st in repo_stems:
                        found.add(st)
    return found, True


def build_import_graph(root, py_files, file_texts):
    """Build reverse import graph: stem -> set of file paths that import that stem."""
    repo_stems = set()
    for p in py_files:
        st = file_stem(p)
        if st:
            repo_stems.add(st)
    importers = {}     # stem -> set of paths
    unparseable = set()
    for p in py_files:
        text = file_texts[p]
        imported, ok = extract_imported_stems(p, text, repo_stems)
        if not ok:
            unparseable.add(p)
        own = file_stem(p)
        for st in imported:
            if st == own and sum(1 for q in py_files if file_stem(q) == st) == 1:
                continue
            importers.setdefault(st, set()).add(p)
    return importers, unparseable


# Include glob/rglob patterns, computed filenames and suffix checks. The search
# root or filename prefix can be a variable, so overselect across Lua folders.
LUA_FAMILY = re.compile(r"""(?:['"]|[*?}\]][^'"\s]*)\.lua\b""", re.IGNORECASE)


def opens_file(text, path):
    file = Path(path)
    if file.name in text or path in text:
        return True
    return file.suffix.lower() in LUA_SUFFIXES and bool(LUA_FAMILY.search(text))


def guard_to_module_path(root, guard):
    parts = guard.split('.')
    if len(parts) >= 3:
        cand1 = parts[0] + '.py'
        if (root / cand1).is_file():
            return cand1
        cand2 = '/'.join(parts[:-2]) + '.py'
        if (root / cand2).is_file():
            return cand2
        return cand1
    return parts[0].replace('.', '/') + '.py'


def match_run_everything(changed, patterns):
    hits = []
    for path, status in sorted(changed.items()):
        p = path.replace('\\', '/')
        matched = False
        for pat in patterns:
            if fnmatch.fnmatch(p, pat):
                hits.append(f'changed {p} (matches {pat})')
                matched = True
                break
        if matched:
            continue
        suffix = Path(p).suffix.lower()
        if status in ('D', 'R') and not is_test(p) and path != REGISTRY and suffix not in DOC_SUFFIXES:
            hits.append(f'deleted or renamed non-test file {p}')
    return hits


def module_run_root(module, test_roots):
    """Pick the deepest configured test root containing module, or module's parent if a folder name isn't importable."""
    mod_path = Path(module)
    best = '.'
    best_depth = -1
    for r in test_roots:
        nr = normalize_root(r)
        if nr == '.':
            if best_depth < 0:
                best = '.'
                best_depth = 0
            continue
        try:
            mod_path.relative_to(nr)
        except ValueError:
            continue
        depth = len(Path(nr).parts)
        if depth > best_depth:
            best = nr
            best_depth = depth
    rel = mod_path if best == '.' else mod_path.relative_to(best)
    if any(not part.isidentifier() for part in rel.parent.parts):
        return mod_path.parent.as_posix()
    return best


def select(root, base, config=None):
    if config is None:
        config = load_config(root)
    merge_base, changed = changed_files(root, base)
    py_files = repo_python_files(root)
    tests = [p for p in py_files if is_test(p)]
    file_texts = {p: (read_worktree(root, p) or '') for p in py_files}
    test_text = {t: file_texts[t] for t in tests}
    reasons = {}      # module -> list of reasons
    guard_modules = set()
    sources = {}      # module -> set of changed files the pick came from

    def pick(module, why=None, guard=False, source=None):
        reasons.setdefault(module, [])
        if why is not None and why not in reasons[module]:
            reasons[module].append(why)
        if guard:
            guard_modules.add(module)
        if source:
            sources.setdefault(module, set()).update([source] if isinstance(source, str) else source)

    def files_of(names):
        out = set()
        for n in names:
            out |= syms.names.get(n, set())
        return out

    syms = Symbols()
    lua_data = []
    touched_py = []
    for path, status in sorted(changed.items()):
        suffix = Path(path).suffix.lower()
        if path == REGISTRY or suffix in DOC_SUFFIXES:
            continue
        if is_test(path) and status != 'D':
            pick(path, 'changed by this change' if status != 'A' else 'added by this change', source=path)
        old_lines, new_lines, old_hit, new_hit = changed_lines(root, merge_base, path, status)
        if suffix == '.py':
            touched_py.append(path)
            if not python_touched(path, old_lines, new_lines, old_hit, new_hit, syms):
                syms.module_level.add(path)
        elif suffix in LUA_SUFFIXES:
            lua_touched(path, old_lines, new_lines, old_hit, new_hit, syms)
            lua_data.append(path)
        else:
            if suffix in DATA_SUFFIXES:
                lua_data.append(path)
            syms.module_level.add(path)

    # FIX(frontend-affected-test-selection) #867
    # Depends on: config naming test_hidden_windows.py as the guard for added tests.
    added_tests = [path for path, status in changed.items() if status == 'A' and is_test(path)]
    if added_tests and (guard := config.get('new_test_guard')):
        pick(guard, 'checks that added tests keep windows hidden', guard=True, source=added_tests)

    # Registry entries (always evaluated so guard modules are tracked even on run-everything).
    reg_new = load_registry(read_worktree(root, REGISTRY))
    reg_old = load_registry(show(root, merge_base, REGISTRY))
    old_by_id = {e.get('id'): e for e in reg_old}
    changed_paths = set(changed)
    touched_names = set(syms.names)
    entries_hit = []
    for entry in reg_new:
        fid = entry.get('id', '?')
        why = None
        if stays_active(entry):
            why = f'guard of must-stay-active entry {fid}'
        elif fid not in old_by_id or old_by_id[fid] != entry:
            why = f'guard of registry entry {fid}, added or edited by this change'
        else:
            files = [f for f in entry.get('code', []) or [] if f in changed_paths]
            dep = depends_touched(entry, touched_names, changed_paths - {REGISTRY})
            if files:
                why = f'guard of {fid}, whose file {files[0]} is touched'
            elif dep:
                why = f'guard of {fid}, whose Depends on names {", ".join(dep[0][1])}'
        if why:
            entries_hit.append((fid, why))
            # A must-stay-active guard runs on every change, so it does not by itself test a changed file;
            # it counts for the files of its entry only when the change touches them.
            guard_sources = {f for f in entry.get('code', []) or [] if f in changed_paths}
            if fid not in old_by_id or old_by_id[fid] != entry:
                guard_sources.add(REGISTRY)
            for guard in entry.get('guards', []) or []:
                module_path = guard_to_module_path(root, guard)
                guard_modules.add(module_path)
                pick(module_path, why, guard=True, source=guard_sources)

    # Run-everything check (Must-fix 5).
    run_all_reasons = match_run_everything(changed, config['run_everything'])
    if run_all_reasons:
        summary = '; '.join(run_all_reasons[:3]) + (' ...' if len(run_all_reasons) > 3 else '')
        for t in tests:
            # The reason is printed once, in the "Running full suite" header.
            pick(t, source=set(changed))
        return {
            'merge_base': merge_base, 'changed': changed, 'reasons': reasons, 'guards': guard_modules,
            'symbols': syms, 'lua_data': lua_data, 'entries': entries_hit, 'tests': tests,
            'run_everything': run_all_reasons, 'sources': sources,
        }

    # Build transitive import graph over all Python modules (non-test and test helpers).
    importers, unparseable = build_import_graph(root, py_files, file_texts)
    for t in sorted(unparseable):
        if is_test(t):
            pick(t, 'could not parse Python AST; running to be safe', source=set(changed))

    # Tests that name or call touched functions, methods, classes or top-level constants.
    for t in tests:
        text = test_text[t]
        ids = identifiers(text)
        hit = []
        for n in sorted(touched_names):
            if n not in ids:
                continue
            files = syms.names[n]
            ok = False
            for f in files:
                stem = file_stem(f)
                base_name = Path(f).name
                if Path(f).suffix.lower() == '.lua':
                    if opens_file(text, f):
                        ok = True
                elif (imports_module_regex(text, [stem]) or base_name in text
                      or re.search(rf'\b{re.escape(stem)}\s*\.\s*{re.escape(n)}\b', text)):
                    ok = True
            if ok:
                hit.append(n)
        if hit:
            pick(t, 'names ' + ', '.join(hit[:6]) + (' ...' if len(hit) > 6 else ''), source=files_of(hit))

    # Lua and data files: tests that open them.
    for t in tests:
        hit = [p for p in lua_data if opens_file(test_text[t], p)]
        if hit:
            pick(t, 'opens ' + ', '.join(hit[:4]) + (' ...' if len(hit) > 4 else ''), source=hit)

    # Touched Python files referenced by path/filename (e.g. CLI tools run via subprocess).
    for t in tests:
        hit = [p for p in touched_py if p != t and opens_file(test_text[t], p)]
        if hit:
            pick(t, 'references ' + ', '.join(hit[:4]) + (' ...' if len(hit) > 4 else ''), source=hit)

    # FIX(affected-tests-gate) Every test module that directly or transitively imports a touched Python module
    # (including changed test helpers and module-level changes) is picked and run, never left in a non-run
    # "listed only" bucket (Tribes3MapTool#593).
    # Depends on: select() adding every direct and transitive importer to reasons, and main() running every picked
    # runnable module.
    import_sources = {path: {path} for path in touched_py}
    # A test can read client.lua through a Python helper or another test's fixture.
    # Attribute those picks to the edited Lua file so coverage reporting stays accurate.
    for path in lua_data:
        if Path(path).suffix.lower() in LUA_SUFFIXES:
            for reader in py_files:
                if opens_file(file_texts[reader], path):
                    import_sources.setdefault(reader, set()).add(path)
    for src, sources_of_import in import_sources.items():
        src_stem = file_stem(src)
        if not src_stem:
            continue
        queue = deque([(src_stem, [src_stem])])
        visited = {src}
        while queue:
            cur_stem, chain = queue.popleft()
            for imp_path in sorted(importers.get(cur_stem, ())):
                if imp_path in visited:
                    continue
                visited.add(imp_path)
                imp_stem = file_stem(imp_path)
                if is_test(imp_path):
                    if len(chain) == 1:
                        if is_test(src):
                            why = f'imports changed test helper {chain[0]}'
                        elif src in syms.module_level:
                            why = f'imports {chain[0]} (module-level change)'
                        else:
                            why = f'imports {chain[0]}'
                    else:
                        why = f'imports {" -> ".join(reversed(chain))}'
                    pick(imp_path, why, source=sources_of_import)
                if imp_stem:
                    queue.append((imp_stem, chain + [imp_stem]))

    return {
        'merge_base': merge_base, 'changed': changed, 'reasons': reasons, 'guards': guard_modules,
        'symbols': syms, 'lua_data': lua_data, 'entries': entries_hit, 'tests': tests,
        'run_everything': [], 'sources': sources,
    }


def is_doc(path):
    return Path(path).suffix.lower() in DOC_SUFFIXES


def untested_code_files(root, sel, reached_by):
    """Changed .py/.lua files (still present) that none of the modules in reached_by was picked from."""
    reached = set()
    for m in reached_by:
        reached |= sel['sources'].get(m, set())
    out = []
    for path, status in sorted(sel['changed'].items()):
        if status == 'D' or Path(path).suffix.lower() not in ({'.py'} | LUA_SUFFIXES):
            continue
        if path not in reached and (root / path).is_file():
            out.append(path)
    return out


def git_dir(root):
    try:
        d = git(root, 'rev-parse', '--git-common-dir').decode().strip()
        p = Path(d)
        return p if p.is_absolute() else root / p
    except Exception:
        return root / '.git'


def load_times(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return {k: float(v) for k, v in data.items()}
    except Exception:
        return {}


def load_order(path, key=None):
    """Seconds per module, for the order only, from a JSON object (or its ``key``). Anything unreadable is unknown."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        data = data.get(key) if key else data
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if isinstance(k, str) and v == v and 0 <= v < float('inf'):
            out[k] = v
    return out


# FIX(affected-tests-order) #1280: the known slow modules start first. A module that timed out never got a last known
# time, so it sorted after every known module, started late and was cut at the limit on every run
# (test_vehicle_drive_heading). Its time before the cut now orders it, and so do the rough times in tools/test_times.json.
# Depends on: runnable modules being chosen before this sort; the fit check reading only the last known times.
def longest_first(modules, times, *hints):
    """The same modules, longest first by the largest known or hinted time; modules with neither go last, by name."""
    def known(m):
        return max([times.get(m, -1.0)] + [h.get(m, -1.0) for h in hints])

    return sorted(modules, key=lambda m: (-known(m), m))


# FIX(affected-tests-direct-first) #1342: the tests that cover the change itself start before the ones reached only
# through a chain of imports or a must-stay-active guard, so a run cut short has still tested the change.
# Depends on: select() writing its reasons as below (' -> ' only in a chain of imports, the must-stay-active and the
# could-not-parse wordings); main() starting the picked modules in the order it is given.
def covers_change(reasons):
    """True when a module was picked for the change itself, not only through a chain of imports or as a guard that
    runs on every change."""
    return any(not (why.startswith('guard of must-stay-active entry') or ' -> ' in why
                    or why.startswith('could not parse')) for why in reasons)


def direct_first(modules, reasons):
    """The same modules: those that cover the change first, each part keeping its own order."""
    direct = [m for m in modules if covers_change(reasons.get(m) or [])]
    return direct + [m for m in modules if m not in direct]


def save_times(path, times):
    try:
        Path(path).write_text(json.dumps(dict(sorted(times.items())), indent=1) + '\n', encoding='utf-8')
    except OSError:
        pass


def run_module(root, module, test_root='.', timeout=None):
    start = time.monotonic()
    mod_path = Path(module)
    rel = mod_path if test_root == '.' else mod_path.relative_to(test_root)
    env = os.environ.copy()
    if test_root == '.':
        cmd = [sys.executable, '-m', 'unittest', dotted(module)]
        cwd = root
    elif rel.parent == Path('.'):
        cmd = [sys.executable, '-m', 'unittest', 'discover', '-s', test_root, '-p', rel.name]
        cwd = root
    else:
        cmd = [sys.executable, '-m', 'unittest', dotted(rel.as_posix())]
        cwd = root / test_root
        prev = env.get('PYTHONPATH', '')
        env['PYTHONPATH'] = str(root) + (os.pathsep + prev if prev else '')
    try:
        done = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        seconds = time.monotonic() - start
        raw_out = (exc.stdout or b'') + (exc.stderr or b'')
        out = raw_out.decode('utf-8', 'replace') if isinstance(raw_out, bytes) else str(raw_out)
        out = (out.rstrip() + f'\nTimeoutError: timed out after {seconds:.1f} s\n').lstrip('\n')
        return {'module': module, 'status': 'timeout', 'seconds': seconds, 'code': None,
                'tests': 0, 'skipped': 0, 'output': out}
    seconds = time.monotonic() - start
    out = (done.stdout + done.stderr).decode('utf-8', 'replace')
    ran = re.search(r'^Ran (\d+) tests?', out, re.M)
    skipped = re.search(r'skipped=(\d+)', out)
    if done.returncode == 0:
        status = 'passed'
    elif ran:
        status = 'failed'
    else:
        status = 'error'
    return {'module': module, 'status': status, 'seconds': seconds, 'code': done.returncode,
            'tests': int(ran.group(1)) if ran else 0, 'skipped': int(skipped.group(1)) if skipped else 0,
            'output': out}


def failure_summary(output):
    """Keep the short summary, including module-qualified exceptions without payloads."""
    frames = []
    for line in output.splitlines():
        if line.startswith('Traceback (most recent call last):'):
            frames.clear()
        match = re.match(r'^  File "([^"]+)", line (\d+)', line)
        if match:
            frames.append(re.split(r'[/\\]', match[1])[-1] + ':' + match[2])
        elif re.match(r'^(FAIL|ERROR):|^\w*(Error|Exception)\b', line):
            yield line
        elif qualified := re.match(r'^((?:\w+\.)+\w+):', line):
            location = ' -> '.join(frames[-4:])
            yield qualified[1] + (' at ' + location if location else '')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Pick and run the tests a change actually touches.')
    parser.add_argument('--base', default='origin/test', help='branch or commit the change is compared with')
    parser.add_argument('--jobs', type=int, default=2, help='test processes at once (default 2)')
    parser.add_argument('--minutes', type=float, default=5, help='total time limit in minutes (default 5)')
    parser.add_argument('--everything-minutes', type=float,
                        help='total time limit when a run-everything path changed (default: --minutes)')
    parser.add_argument('--times', help='file of last known module times (default .git/affected_tests_times.json)')
    parser.add_argument('--list', action='store_true', help='show the picked tests without running them')
    parser.add_argument('--include-ci-skipped', action='store_true',
                        help='also run modules marked cannot_run_in_ci in tools/affected_tests.json')
    parser.add_argument('-v', '--verbose', action='store_true', help='print the full output of failed modules')
    args = parser.parse_args(argv)
    root = repo_root()
    os.chdir(root)
    try:
        config = load_config(root)
        sel = select(root, args.base, config=config)
    except RuntimeError as error:
        print(f'affected_tests: {error}', file=sys.stderr)
        return 2
    times_path = Path(args.times) if args.times else git_dir(root) / TIMES_NAME
    times = load_times(times_path)

    print(f'Change against {args.base} (merge base {sel["merge_base"][:7]}): {len(sel["changed"])} files')
    for path, status in sorted(sel['changed'].items()):
        print(f'  {status} {path}')
    if sel['run_everything']:
        print('Running full suite:')
        for reason in sel['run_everything']:
            print(f'  {reason}')
    syms = sel['symbols']
    if syms.names:
        print('Touched functions, methods and classes: ' + ', '.join(sorted(syms.names)))
    if syms.module_level:
        print('Touched outside a named function: ' + ', '.join(sorted(syms.module_level)))
    if sel['entries']:
        print(f'Registry entries whose guards are picked: {len(sel["entries"])}')
        for fid, why in sel['entries']:
            print(f'  {why}')

    existing = set(sel['tests'])
    picked = list(sel['reasons'])
    ci_skip_cfg = {} if args.include_ci_skipped else config['cannot_run_in_ci']
    ci_skipped = sorted(m for m in picked if m in ci_skip_cfg)
    missing_guards = sorted(m for m in sel['guards'] if m not in existing and m not in ci_skip_cfg)
    runnable = [m for m in picked if m in existing and m not in ci_skip_cfg]
    timeouts_path = times_path.with_name(TIMEOUTS_NAME)
    timed_out = load_order(timeouts_path)
    # longest first by the last known, timed-out or committed time; modules with none go after the known ones, by name
    runnable = longest_first(runnable, times, timed_out, load_order(root / ORDER_PATH, 'seconds'))
    runnable = direct_first(runnable, sel['reasons'])

    print(f'\nPicked to run: {len(runnable)} modules ({len(sel["guards"])} hold guard tests)')
    for m in runnable + sorted(missing_guards):
        tag = ' [guard]' if m in sel['guards'] else ''
        known = f' (last {times[m]:.1f} s)' if m in times else ''
        gone = ' (module not found)' if m not in existing else ''
        print(f'  {m}{tag}{known}{gone}')
        for why in sel['reasons'][m]:
            print(f'      {why}')
    if ci_skipped:
        print(f'\nSkipped (cannot run in CI per {CONFIG_PATH}, NOT passed): {len(ci_skipped)} modules')
        for m in ci_skipped:
            info = ci_skip_cfg[m]
            issue = f' [{info["issue"]}]' if info.get('issue') else ''
            reason = info.get('reason') or 'cannot run in CI'
            print(f'  {m}{issue}: {reason}')
    # FIX(affected-tests-budget) #1280: a run-everything change runs the full suite in its own, longer limit; a
    # touched run keeps --minutes. Either way a module that does not finish in it fails the run.
    # Depends on: sel['run_everything'] naming the reasons; main() judging timeouts and unfit modules as before.
    if sel['run_everything'] and args.everything_minutes is not None:
        minutes = args.everything_minutes
        print(f'\nTime limit: {minutes:g} min for the full suite (--everything-minutes), because: '
              + '; '.join(sel['run_everything']))
    else:
        minutes = args.minutes
        why = 'the full suite (no --everything-minutes)' if sel['run_everything'] else 'the touched tests'
        print(f'\nTime limit: {minutes:g} min for {why} (--minutes)')
    non_doc_changed = sorted(pth for pth in sel['changed'] if not is_doc(pth))
    untested = untested_code_files(root, sel, runnable)

    def print_untested():
        if untested:
            print('Not tested by this run (no picked test reaches it, NOT passed): ' + ', '.join(untested))

    if args.list:
        print_untested()
        if missing_guards:
            print('\nERROR: guard modules not found: ' + ', '.join(missing_guards))
            return 2
        if non_doc_changed and not runnable:
            print('\nNothing would run: non-doc files changed (' + ', '.join(non_doc_changed) +
                  ') and no test module was picked. NOT passed.')
            return 1
        return 0

    deadline = time.monotonic() + minutes * 60
    results, not_fit = {}, []
    jobs = max(1, args.jobs)
    queue = list(runnable)
    start = time.monotonic()
    running = {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        while queue or running:
            while queue and len(running) < jobs:
                m = queue[0]
                left = deadline - time.monotonic()
                need = times.get(m)
                if left <= 0 or (need is not None and need > left):
                    break
                queue.pop(0)
                troot = module_run_root(m, config['test_roots'])
                running[pool.submit(run_module, root, m, troot, max(1.0, left))] = m
            if not running:
                not_fit.extend(queue)
                break
            done_now = [f for f in running if f.done()]
            if not done_now:
                time.sleep(0.05)
                continue
            for f in done_now:
                r = f.result()
                results[r['module']] = r
                if r['status'] != 'timeout':
                    times[r['module']] = round(r['seconds'], 2)
                    timed_out.pop(r['module'], None)
                else:
                    # FIX(affected-tests-order) #1280: at least this long; orders the next run, never fits it.
                    # Depends on: longest_first reading timed_out.
                    timed_out[r['module']] = max(timed_out.get(r['module'], 0.0), round(r['seconds'], 2))
                del running[f]
    total = time.monotonic() - start
    save_times(times_path, times)
    save_times(timeouts_path, timed_out)

    ran = [results[m] for m in runnable if m in results]
    failed = [r for r in ran if r['status'] != 'passed']
    print(f'\nRan {len(ran)} of {len(runnable)} picked modules in {total:.1f} s '
          f'(jobs {jobs}, limit {minutes:g} min, {os.cpu_count()} cores on this machine)')
    for r in ran:
        skip = f', {r["skipped"]} skipped' if r['skipped'] else ''
        print(f'  {r["status"]:7} {r["module"]}: {r["tests"]} tests{skip}, {r["seconds"]:.1f} s')
    print(f'\nFailed: {len(failed)} modules')
    for r in failed:
        print(f'  {r["module"]} ({r["status"]})')
        if args.verbose:
            for l in r['output'].splitlines():
                print(f'      {l}')
        else:
            tail = list(failure_summary(r['output']))
            for l in tail[:4]:
                print(f'      {l}')
    if ci_skipped:
        print(f'Skipped (cannot run in CI, NOT passed): {len(ci_skipped)} modules: ' + ', '.join(ci_skipped))
    # A module only counts as testing a file when it ran to a result.
    untested = untested_code_files(root, sel, [r['module'] for r in ran])
    print_untested()
    print(f'Did not fit in the time: {len(not_fit)} modules' + (': ' + ', '.join(not_fit) if not_fit else ''))
    nothing_ran = bool(non_doc_changed) and not ran
    if nothing_ran:
        print('\nNothing ran: non-doc files changed (' + ', '.join(non_doc_changed) +
              ') and no test module ran. NOT passed.')
    guard_problems = [m for m in not_fit if m in sel['guards']] + missing_guards + \
        [r['module'] for r in ran if r['status'] in ('error', 'timeout') and r['module'] in sel['guards']]
    if guard_problems:
        print('\nERROR: guard modules did not run to a result: ' + ', '.join(sorted(set(guard_problems))))
        return 2
    if failed:
        return 1
    if not_fit:
        print('\nNot every picked module ran; the unrun ones are not passed.')
        return 1
    if nothing_ran:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
