"""Keep Tk interpreter cleanup on the thread that ran the UI test (#624)."""
import gc
from threading import get_ident
import unittest
import weakref


def cleanup_tk_root(case, root):
    # FIX(tk-test-root-cleanup) #624
    # Depends on: unittest runs cleanups last-in first-out after tearDown. Drop the
    # bound destroy method before collecting cycles that still own Tcl objects.
    case.addCleanup(gc.collect)
    case.addCleanup(root.destroy)


class TkCleanupTests(unittest.TestCase):
    def test_cyclic_callbacks_are_reclaimed_after_destroy_on_owner_thread(self):
        events = []
        owner = get_ident()

        class Root:
            def destroy(self):
                events.append(('destroy', get_ident()))
                self.callback = self.destroy

        case = unittest.TestCase()
        root = Root()
        ref = weakref.ref(root, lambda _: events.append(('released', get_ident())))
        cleanup_tk_root(case, root)
        del root
        self.assertTrue(case.doCleanups())
        self.assertIsNone(ref())
        self.assertEqual(events, [('destroy', owner), ('released', owner)])
