"""Offline migration with disposable keys, never a player profile."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from test_tk_cleanup import cleanup_tk_root
from unittest.mock import patch

import player_identity as identity
import player_key_backup as backup


class Migration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a, self.b, self.copy = self.root/'old', self.root/'new', self.root/'private.json'
        self.b.mkdir()
        self.original = identity.load_or_create(self.a)
        self.expected = backup.fingerprint(self.original)

    def test_move_and_sign_in(self):
        backup.export_key(self.a, self.copy)
        with self.assertRaises(FileExistsError):
            backup.export_key(self.a, self.copy)
        self.assertTrue(backup.restore_key(self.b, self.copy, lambda old, new: new == self.expected))
        seed = identity.load_or_create(self.b)
        challenge = identity.new_challenge()
        authority = 'test.invalid:443'
        login = identity.login_request(seed, authority, challenge)
        self.assertEqual(identity.check_login(login, authority, challenge), self.expected)
        self.assertTrue(backup.restore_key(self.b, self.copy, self.fail))
        self.assertTrue(backup.before_login(self.b, close_splash=self.fail))

    def test_cancel_or_failed_replace_keeps_old_profile(self):
        backup.export_key(self.a, self.copy)
        other = backup.fingerprint(identity.load_or_create(self.b))
        calls = []
        self.assertFalse(backup.restore_key(self.b, self.copy, lambda *pair: calls.append(pair)))
        self.assertEqual(calls, [(other, self.expected)])
        with patch('player_key_backup.os.replace', side_effect=OSError), self.assertRaises(OSError):
            backup.restore_key(self.b, self.copy, lambda *_: True)
        self.assertEqual(backup.fingerprint(identity.load_or_create(self.b)), other)
        self.assertEqual([p.name for p in self.b.iterdir()], [identity.IDENTITY_FILE])

    def test_bad_import_and_failed_export(self):
        for invalid in (b'{}', b'{"format":1,"seed":"bb"}', b'X'*4097, b'\0'*24):
            self.copy.write_bytes(invalid)
            with self.assertRaises(ValueError):
                backup.restore_key(self.b, self.copy, self.fail)
        self.assertFalse(list(self.b.iterdir()))
        self.copy.unlink()
        with patch('player_key_backup.os.fsync', side_effect=OSError), self.assertRaises(OSError):
            backup.export_key(self.a, self.copy)
        self.assertFalse(self.copy.exists())

    def test_damaged_key_can_be_recovered(self):
        (self.b / identity.IDENTITY_FILE).write_bytes(b'\0')
        backup.export_key(self.a, self.copy)
        self.assertTrue(backup.restore_key(self.b, self.copy, lambda *_: True))
        self.assertEqual(backup.fingerprint(identity.load_or_create(self.b)), self.expected)

    def test_first_run_and_shared_request(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        cleanup_tk_root(self, root)
        shared = self.root/'shared'
        shared.mkdir()
        backup.export_key(self.a, self.copy)

        def choose(window):
            window.withdraw()
            children = window.winfo_children()[0].winfo_children()
            self.assertIn('Never send', children[1]['text'])
            children[2].invoke()

        with patch.object(tk.Tk, 'mainloop', choose), \
             patch('tkinter.filedialog.askopenfilename', return_value=str(self.copy)), \
             patch('tkinter.messagebox.askyesno', return_value=True) as confirm:
            self.assertTrue(backup.before_login(self.b))
            confirm.assert_called_once()
            (shared / backup.REQUEST).touch()
            self.assertTrue(backup.before_login(self.b, shared=shared))
            self.assertFalse((shared / backup.REQUEST).exists())
        self.assertEqual(backup.fingerprint(identity.load_or_create(self.b)), self.expected)
