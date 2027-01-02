"""FIX(pack-asset-whole) T3FrontEndClient#1188: the community loader uses an asset found in memory only when its load
has finished; one still loading, or one whose flags cannot be read, goes through LoadAsset as before."""
import unittest

from lupa.lua54 import LuaRuntime

from test_pack_asset_in_memory import client, loader_source

PATH = '/Game/Community/FX/M.M'
CHECK = '        if ok then return found end  -- pack-asset-whole\n'
NEED_LOAD, NEED_POST_LOAD, NEED_POST_LOAD_SUBOBJECTS, ASYNC_LOADING = 0x400, 0x1000, 0x2000, 0x100000


class PackAssetWholeTests(unittest.TestCase):
    source = None  # the undo proof runs the guards on a changed client.lua

    def load_found(self, flags=0, internal=0, tables=True, unreadable=False):
        """An asset of ours found in memory with these flags; returns (loads, which asset the loader gave back)."""
        lua = LuaRuntime()
        text = loader_source(self.source or client(), test_channel=False)
        if not tables:  # an older UE4SS without the flag tables
            text = text.replace('EObjectFlags={', 'NoObjectFlags={', 1)
        load, _ = lua.execute(text)
        g = lua.globals()
        found = g.asset('found', flags, internal)
        if unreadable:
            lua.execute('local o=... function o:HasAnyFlags() error("unreadable") end', found)
        g.memory[PATH] = found
        g.disk[PATH] = g.asset('loaded')
        got = load(PATH)
        return g.loads, got.id

    def test_guard_a_whole_asset_is_used_without_a_load(self):
        self.assertEqual(self.load_found(), (0, 'found'))

    def test_guard_an_asset_still_loading_goes_through_load_asset(self):
        for name, flags, internal in (
            ('need load', NEED_LOAD, 0),
            ('need post load', NEED_POST_LOAD, 0),
            ('need post load subobjects', NEED_POST_LOAD_SUBOBJECTS, 0),
            ('async loading', 0, ASYNC_LOADING),
        ):
            self.assertEqual(self.load_found(flags, internal), (1, 'loaded'), name)

    def test_guard_unreadable_flags_go_through_load_asset_as_before(self):
        self.assertEqual(self.load_found(tables=False), (1, 'loaded'))
        self.assertEqual(self.load_found(unreadable=True), (1, 'loaded'))

    def test_guard_unreadable_flags_are_said_once_and_not_named_as_late(self):
        lua = LuaRuntime()
        text = loader_source(self.source or client(), test_channel=True).replace('EObjectFlags={', 'NoObjectFlags={', 1)
        load, begun = lua.execute(text)
        g = lua.globals()
        begun(lua.eval('state(1)'))
        for i in range(5):  # our assets, all in memory, during play
            path = f'/Game/Community/FX/M{i}.M{i}'
            g.memory[path] = g.asset(path)
            g.disk[path] = g.asset(path)
            load(path)
        self.assertEqual(list(g.lines.values()), ['PACK_ASSET_FLAGS_UNREADABLE|no_flag_tables'])
        self.assertEqual(g.loads, 5)  # each still goes through LoadAsset, as before

    def test_undo_proof_the_guards_fail_without_the_fix(self):
        original = client()
        self.assertEqual(original.count(CHECK), 1)
        for name, old, new in (
            ('not late', "    if why~='unreadable' and lateLoadMatch", '    if lateLoadMatch'),
            ('once', '            flagsNoted=true', '            flagsNoted=false'),
        ):
            self.assertEqual(original.count(old), 1, name)
            self.source = original.replace(old, new)
            try:
                with self.subTest(name), self.assertRaises(AssertionError):
                    self.test_guard_unreadable_flags_are_said_once_and_not_named_as_late()
            finally:
                self.source = None
        self.source = original.replace(CHECK, '        do return found end\n')
        try:
            for guard in (self.test_guard_an_asset_still_loading_goes_through_load_asset,
                          self.test_guard_unreadable_flags_go_through_load_asset_as_before):
                with self.subTest(guard.__name__), self.assertRaises(AssertionError):
                    guard()
        finally:
            self.source = None


if __name__ == '__main__':
    unittest.main()
