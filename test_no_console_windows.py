import ast
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import client_support
import starter_update_signing

ROOT = Path(__file__).resolve().parent
LAUNCHERS = ('run', 'Popen', 'call', 'check_call', 'check_output')
# Never on Windows: the Linux Starter and its bootstrap.
LINUX_ONLY = {'linux_launcher.py', 'linux_bootstrap.pyw'}
# Developer build scripts, run from a terminal that already has a console.
DEVELOPER = {'build_desktop_client.py', 'build_dynamic_client.py'}
# Windowed programs, or ones that only exist on Linux: they open no console.
NO_CONSOLE = {'explorer', 'xdg-open', 'zenity'}


def starter_sources():
    """The Python the Windows Starter can run: the top level, lib/, branding/ and the direct-hosting client."""
    for pattern in ('*.py', '*.pyw', 'lib/*.py', 'branding/*.pyw', 'experimental/direct-hosting/src/*.py'):
        for path in sorted(ROOT.glob(pattern)):
            if not path.name.startswith('test_') and not path.name.startswith('ubuntu_') \
                    and path.name not in LINUX_ONLY | DEVELOPER:
                yield path


def console_launches(path):
    """Each subprocess launch in ``path`` that sets no creationflags (so it may open a console window)."""
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        func = getattr(node, 'func', None)
        if not (isinstance(node, ast.Call) and isinstance(func, ast.Attribute) and func.attr in LAUNCHERS
                and isinstance(func.value, ast.Name) and func.value.id == 'subprocess'):
            continue
        if any(keyword.arg in ('creationflags', None) for keyword in node.keywords):
            continue
        program = node.args[0].elts[0] if node.args and isinstance(node.args[0], ast.List) and node.args[0].elts else None
        if isinstance(program, ast.Constant) and program.value in NO_CONSOLE:
            continue
        yield f'{path.relative_to(ROOT).as_posix()}:{node.lineno}'


class NoConsoleWindowTests(unittest.TestCase):
    """The Windows Starter runs as pythonw, with no console: a console program it starts without
    CREATE_NO_WINDOW opens a blank window of its own (DMW saw one at every match handover)."""

    def test_tasklist_opens_no_console_window(self):
        result = subprocess.CompletedProcess([], 0, stdout='"steam.exe","1","Console","1","10 K"\n')
        with mock.patch.object(client_support.subprocess, 'run', return_value=result) as run:
            self.assertTrue(client_support.running_image('steam.exe'))
        self.assertEqual(run.call_args.kwargs['creationflags'], getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_openssl_opens_no_console_window(self):
        result = subprocess.CompletedProcess([], 0)
        with mock.patch.object(starter_update_signing.subprocess, 'run', return_value=result) as run:
            self.assertTrue(starter_update_signing.verify_openssl(b'payload', b'signature'))
        self.assertEqual(run.call_args.kwargs['creationflags'], getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_every_starter_launch_hides_its_console(self):
        sources = list(starter_sources())
        self.assertIn(ROOT / 'client_support.py', sources)
        missing = [launch for path in sources for launch in console_launches(path)]
        self.assertEqual(missing, [], 'Pass creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0).')


if __name__ == '__main__':
    unittest.main()
