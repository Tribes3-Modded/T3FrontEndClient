"""Run the full unittest inventory in isolated processes.

Use Python 3.13 with requirements-dev.txt installed and the Stable recovery
tag fetched as in checks.yml. Set REQUIRE_STABLE_RECOVERY=1, then run
python tools/ci_parallel.py --workers 5 from the checkout. On Windows a
short writable directory on C: can be selected with --temp-root. Keep it
outside the source tree. Scheduling hints never select or exclude tests.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
COSTS = Path(__file__).with_name('ci_module_seconds.json')
CACHE_MODULE = 'test_map_sync'


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def timings(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if type(v) in (float, int) and 0 < v < 86400 and math.isfinite(v)}


def partition(modules, count, hints):
    """Keep module fixtures together. Delay the disk-space-sensitive batch until a slot frees up."""
    require(1 <= count <= 8, 'Choose 1 to 8 workers')
    batches = [[] for _ in range(count)]
    loads = [0.] * count
    for name in sorted(set(modules) - {CACHE_MODULE}, key=lambda m: (-hints.get(m, .05), m)):
        i = loads.index(min(loads))
        batches[i].append(name)
        loads[i] += hints.get(name, .05)
    groups = [batch for batch in batches if batch]
    if CACHE_MODULE in modules:
        groups.append([CACHE_MODULE])
    require(sorted(m for batch in groups for m in batch) == sorted(modules), 'Module distribution changed')
    return groups


def check_space(folder):
    # map_sync.MAP_CACHE_FREE_TARGET is twice the 2 GiB reserve in bulk_asset_cache.
    free = shutil.disk_usage(folder).free
    require(free > 4 * 1024**3, f'Cache tests need over 4 GiB free on the temp volume, found {free / 1024**3:.2f}')


def environment(folder):
    paths = {key: folder / key for key in ('LOCALAPPDATA', 'APPDATA', 'USERPROFILE')}
    for path in paths.values():
        path.mkdir()
    return dict(os.environ, **{k: str(v) for k, v in paths.items()}, HOME=str(paths['USERPROFILE']),
                TEMP=str(folder), TMP=str(folder), TMPDIR=str(folder), PYTHONDONTWRITEBYTECODE='1',
                PYTHONIOENCODING='utf-8', PYTHONNOUSERSITE='1')


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def discover():
    loader = unittest.TestLoader()
    tests = list(cases(loader.discover('.', pattern='test_*.py')))
    require(not loader.errors, '\n'.join(loader.errors))
    ids = [test.id() for test in tests]
    require(ids and len(set(ids)) == len(ids), 'Empty discovery or duplicate test IDs')
    return tests


class Observed(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.started = []
        self.passed = []

    def startTest(self, test):
        self.started.append(test.id())
        super().startTest(test)

    def addSuccess(self, test):
        self.passed.append(test.id())
        super().addSuccess(test)


# FIX(dedicated-source-checks) #1024
# Depends on: matching all test IDs and outcomes against full discovery before reporting success.
def validate(ids, starts, outcomes):
    require(sorted(starts) == sorted(ids), 'A scheduled test was missing or started more than once')
    require(sorted(name for name, _ in outcomes) == sorted(ids), 'Missing or duplicate test outcomes')
    require(all(state in ('ok', 'skipped', 'expected failure') for _, state in outcomes), 'Unsuccessful test')


def child(folder):
    # Every interpreter imports exactly what serial discovery imports, including load_tests hooks.
    sys.path.insert(0, str(Path.cwd()))
    tests = discover()
    inventory = {test.id(): type(test).__module__ for test in tests}
    assignment = folder / 'assignment.json'
    if not assignment.exists():
        return inventory
    modules = json.loads(assignment.read_text(encoding='utf-8'))
    plan = json.loads((folder.parent / 'inventory.json').read_text(encoding='utf-8'))
    require(inventory == plan, 'Worker discovery differs from the coordinator inventory')
    # Preserve discovery order within a worker so setUpModule and setUpClass run as usual.
    selected = [test for test in tests if inventory[test.id()] in modules]
    require(selected, 'Empty assignment')
    if CACHE_MODULE in modules:
        check_space(tempfile.gettempdir())
    result = unittest.TextTestRunner(verbosity=2, resultclass=Observed).run(unittest.TestSuite(selected))
    require(result.wasSuccessful(), 'Test or fixture failure')
    outcomes = ([(name, 'ok') for name in result.passed]
                + [(test.id(), 'skipped') for test, _ in result.skipped]
                + [(test.id(), 'expected failure') for test, _ in result.expectedFailures])
    validate([test.id() for test in selected], result.started, outcomes)
    return dict(started=result.started, outcomes=outcomes)


def launch(folder, modules=None):
    folder.mkdir()
    if modules is not None:
        (folder / 'assignment.json').write_text(json.dumps(modules), encoding='utf-8')
    start = time.perf_counter()
    log = folder / 'output.log'
    with log.open('wb') as stream:
        rc = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--child', str(folder)],
                            cwd=ROOT, env=environment(folder), stdout=stream, stderr=subprocess.STDOUT).returncode
    data = log.read_text(encoding='utf-8', errors='replace')
    print(f'{folder.name}: {time.perf_counter() - start:.2f}s\n{data}', flush=True)
    require(rc == 0, f'{folder.name} exited with code {rc}')
    return json.loads((folder / 'result.json').read_text(encoding='utf-8'))


def run(count, temp_root):
    start = time.perf_counter()
    require(os.environ.get('REQUIRE_STABLE_RECOVERY') == '1', 'Set REQUIRE_STABLE_RECOVERY=1 before running')
    with tempfile.TemporaryDirectory(prefix='fc-', dir=temp_root) as scratch:
        base = Path(scratch).resolve()
        inventory = launch(base / 'discovery')
        modules = set(inventory.values())
        if CACHE_MODULE in modules:
            check_space(base)
        groups = partition(modules, count, timings(COSTS))
        (base / 'inventory.json').write_text(json.dumps(inventory), encoding='utf-8')
        print(f'Parallel suite: {len(modules)} modules, {count} workers, {len(inventory)} tests', flush=True)
        with ThreadPoolExecutor(max_workers=count) as pool:
            jobs = [pool.submit(launch, base / f'w{i}', group) for i, group in enumerate(groups, 1)]
            reports = [job.result() for job in jobs]
        outcomes = sorted(pair for report in reports for pair in report['outcomes'])
        validate(inventory, [name for report in reports for name in report['started']], outcomes)
    print('Inventory', hashlib.sha256(json.dumps(outcomes).encode()).hexdigest())
    skipped = sum(state == 'skipped' for _, state in outcomes)
    passed = sum(state == 'ok' for _, state in outcomes)
    print(f'Suite verified: {len(outcomes)} starts, {passed} passed, {skipped} skipped, '
          f'{len(outcomes) - passed - skipped} expected failures in {time.perf_counter() - start:.2f}s')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, default=5, choices=range(1, 9))
    parser.add_argument('--temp-root', type=Path)
    parser.add_argument('--child', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.child is None:
        run(args.workers, args.temp_root)
    else:
        (args.child / 'result.json').write_text(json.dumps(child(args.child)), encoding='utf-8')
