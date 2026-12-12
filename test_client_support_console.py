import subprocess
import unittest
from unittest import mock

import client_support


class RunningImageTests(unittest.TestCase):
    def test_tasklist_opens_no_console_window(self):
        # The Starter has no console: without this flag every match join flashed a blank window.
        result = subprocess.CompletedProcess([], 0, stdout='"steam.exe","1","Console","1","10 K"\n')
        with mock.patch.object(client_support.subprocess, 'run', return_value=result) as run:
            self.assertTrue(client_support.running_image('steam.exe'))
        self.assertEqual(run.call_args.kwargs['creationflags'], getattr(subprocess, 'CREATE_NO_WINDOW', 0))


if __name__ == '__main__':
    unittest.main()
