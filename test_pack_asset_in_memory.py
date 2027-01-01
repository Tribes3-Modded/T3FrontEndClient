"""FIX(pack-asset-in-memory) T3FrontEndClient#1188: the community loader uses an asset already in memory, and on the
test channel names a load of ours that really runs after play has begun."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaError, LuaRuntime

import client_entry
from release_contract import release_file

ROOT = Path(__file__).resolve().parent
BLOCK = '-- FIX(pack-asset-in-memory)'
ROUND = '    if sessionReady and testLogging then lateLoadMatch=gs end\n'
IN_MEMORY = "    local found=StaticFindObject(path)\n    if valid(found) then return found end\n"
TEST_ONLY_LINE = "    if lateLoadMatch and valid(lateLoadMatch) then\n"
CAP = '        if lateLoads<60 then\n'

PRELUDE = r'''
lines={}
loads=0
memory={}
disk={}
function report(text) lines[#lines+1]=text end
function valid(o) return type(o)=='table' and not o.gone end
function keep(o) return valid(o) and o or nil end
function StaticFindObject(path) return memory[path] end
function LoadAsset(path)
 loads=loads+1
 local asset=disk[path]
 if asset then memory[path]=asset end
 return asset,asset~=nil
end
function state(address)
 return {GetAddress=function() return address end,GetFullName=function() return 'GameState Match'..address end}
end
'''


def client():
    return (ROOT / 'lua/client.lua').read_text(encoding='utf-8')


def loader_source(source=None, test_channel=True):
    source = source or client()
    part = source[source.index(BLOCK):source.index('-- FIX(client-scope-once)')]
    # The round sets lateLoadMatch on the test channel only (ROUND, later in the file): run that line as the round does.
    switch = 'local testLogging=%s\n' % ('true' if test_channel else 'false')
    return PRELUDE + part + switch + round_hook(source) + 'return load_community_asset,begun\n'


def round_hook(source):
    line = source.index('\n', source.index('    -- pack-asset-in-memory: from here on')) + 1
    return 'function begun(gs)\n    local sessionReady=true\n' + source[line:source.index('\n', line) + 1] + 'end\n'


class PackAssetInMemoryTests(unittest.TestCase):
    def runtime(self, source=None, test_channel=True):
        lua = LuaRuntime()
        load, begun = lua.execute(loader_source(source, test_channel))
        # A module of ours asks through its own file, as vehicle_anim's load() does (runtime path not logged).
        ask = lua.execute('''local load=...
            return load("return function(path) local o=LOAD(path) return o end","@C:/kit/runtime-fixes/vehicle_anim.lua")()''',
                          lua.eval('load'))
        lua.globals().LOAD = load
        return lua, lua.globals(), load, begun, ask

    def put(self, lua, where, path):
        lua.globals()[where][path] = lua.execute('return {id=...}', path)
        return path

    def test_guard_an_asset_in_memory_is_used_without_a_load(self):
        lua, g, load, begun, ask = self.runtime()
        begun(lua.eval('state(1)'))
        asset = self.put(lua, 'memory', '/Game/Community/FX/M.M')
        self.assertEqual(load('/Game/Community/FX/M.M').id, asset)
        self.assertEqual(ask('/Game/Community/FX/M.M').id, asset)
        self.assertEqual(g.loads, 0)
        self.assertEqual(len(g.lines), 0)

    def test_guard_an_asset_not_in_memory_loads_once_then_comes_from_memory(self):
        lua, g, load, begun, ask = self.runtime(test_channel=False)
        asset = self.put(lua, 'disk', '/Game/Community/FX/M.M')
        for _ in range(3):
            self.assertEqual(load('/Game/Community/FX/M.M').id, asset)
        self.assertEqual(g.loads, 1)

    def test_guard_a_load_after_play_has_begun_names_the_path_and_our_part(self):
        lua, g, load, begun, ask = self.runtime()
        self.put(lua, 'disk', '/Game/Community/FX/Before.Before')
        self.put(lua, 'disk', '/Game/Community/FX/Late.Late')
        ask('/Game/Community/FX/Before.Before')  # loading screen: not a late load
        self.assertEqual(len(g.lines), 0)
        begun(lua.eval('state(1)'))
        ask('/Game/Community/FX/Late.Late')
        ask('/Game/Community/FX/Late.Late')  # now in memory: no load, no line
        self.assertEqual(list(g.lines.values()), ['LOADED_DURING_PLAY|/Game/Community/FX/Late.Late|vehicle_anim:1'])
        self.assertNotIn('kit', g.lines[1])

    def test_guard_the_lines_are_capped_per_match_and_start_again_in_the_next(self):
        lua, g, load, begun, ask = self.runtime()
        for i in range(70):
            self.put(lua, 'disk', f'/Game/Community/FX/A{i}.A{i}')
            self.put(lua, 'disk', f'/Game/Community/FX/B{i}.B{i}')
        first = lua.eval('state(1)')
        begun(first)
        for i in range(70):
            load(f'/Game/Community/FX/A{i}.A{i}')
        self.assertEqual(len(g.lines), 60)
        self.assertEqual(g.loads, 70)  # the cap stops the line, never the load
        begun(first)  # the same match again: the count stays
        load('/Game/Community/FX/B0.B0')
        self.assertEqual(len(g.lines), 60)
        first.gone = True
        begun(lua.eval('state(2)'))
        load('/Game/Community/FX/B1.B1')
        self.assertEqual(len(g.lines), 61)

    def test_guard_a_match_that_has_ended_names_nothing(self):
        lua, g, load, begun, ask = self.runtime()
        self.put(lua, 'disk', '/Game/Community/FX/Next.Next')
        match = lua.eval('state(1)')
        begun(match)
        match.gone = True  # travel: the next map's loading screen loads before its own play begins
        load('/Game/Community/FX/Next.Next')
        self.assertEqual(len(g.lines), 0)

    def test_guard_a_stable_starter_writes_no_line(self):
        lua, g, load, begun, ask = self.runtime(test_channel=False)
        self.put(lua, 'disk', '/Game/Community/FX/Late.Late')
        begun(lua.eval('state(1)'))
        ask('/Game/Community/FX/Late.Late')
        self.assertEqual(g.loads, 1)
        self.assertEqual(len(g.lines), 0)

    def test_guard_the_round_marks_play_begun_once_the_session_is_ready(self):
        source = client()
        tick = source[source.index('    local sessionReady=pawnReady or (SPECTATOR_ROLE=="spectator"'):]
        self.assertTrue(tick.startswith(
            '    local sessionReady=pawnReady or (SPECTATOR_ROLE=="spectator" and valid(pc.PlayerState))\n'
            '    -- pack-asset-in-memory: from here on, a load of ours in this match is a late one.\n' + ROUND))
        self.assertEqual(source.count('lateLoadMatch=gs'), 1)
        # The round and the loader share one global: the fix adds no main-function local (the launcher script has none
        # to spare); the count and the caller lookup stay in the block.
        self.assertEqual(source.count('\nlocal load_community_asset\ndo\nlocal countedMatch,lateLoads=nil,0\n'), 1)
        self.assertNotIn('local lateLoadMatch', source)
        self.assertEqual(source.count('\nend -- pack-asset-in-memory\n-- FIX(client-scope-once)'), 1)
        # Every pack, vehicle and music asset of ours goes through the one loader.
        self.assertIn(' load_asset=load_community_asset,load_class=', source)
        self.assertEqual(source.count('local asset,registered=LoadAsset(path)'), 1)

    def test_guard_only_a_test_channel_starter_can_write_the_line(self):
        source = client()
        rendered = {}
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for channel in ('test', 'stable'):
                (root / 'RELEASE.json').write_bytes(release_file(channel, '2027.01.01.007'))
                rendered[channel] = client_entry.render_test_logging(source, root)
        for channel, on in (('test', True), ('stable', False)):
            lua = LuaRuntime()
            text = rendered[channel]
            part = text[text.index(BLOCK):text.index('-- FIX(client-scope-once)')]
            at = text.index('\nlocal testLogging=')
            switch = text[at:text.index('\n', at + 1) + 1]
            load, begun = lua.execute(PRELUDE + part + switch + round_hook(text) + 'return load_community_asset,begun\n')
            lua.globals().disk['/Game/Community/FX/Late.Late'] = lua.eval('{}')
            begun(lua.eval('state(1)'))
            load('/Game/Community/FX/Late.Late')
            self.assertEqual(len(lua.globals().lines), 1 if on else 0, channel)

    def test_undo_proof_the_guards_fail_without_the_fix(self):
        source = client()
        for name, old, new, guard in (
            ('in memory', IN_MEMORY, '', self.test_guard_an_asset_in_memory_is_used_without_a_load),
            ('load once', IN_MEMORY, '', self.test_guard_an_asset_not_in_memory_loads_once_then_comes_from_memory),
            ('cap', CAP, '        if true then\n',
             self.test_guard_the_lines_are_capped_per_match_and_start_again_in_the_next),
            ('test channel', ROUND, ROUND.replace(' and testLogging', ''),
             self.test_guard_only_a_test_channel_starter_can_write_the_line),
            ('ended match', TEST_ONLY_LINE, TEST_ONLY_LINE.replace(' and valid(lateLoadMatch)', ''),
             self.test_guard_a_match_that_has_ended_names_nothing),
            ('caller', '    for level=4,9 do', '    for level=3,9 do',
             self.test_guard_a_load_after_play_has_begun_names_the_path_and_our_part),
            ('round', ROUND, '',
             self.test_guard_the_round_marks_play_begun_once_the_session_is_ready),
        ):
            self.assertEqual(source.count(old), 1, name)
            undone = source.replace(old, new)
            original = client
            try:
                globals()['client'] = lambda: undone
                with self.subTest(name), self.assertRaises((AssertionError, LuaError)):
                    guard()
            finally:
                globals()['client'] = original


if __name__ == '__main__':
    unittest.main()
