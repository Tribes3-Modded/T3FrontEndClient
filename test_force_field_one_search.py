"""The field colours, styles and access share one force field search per tick (T3FrontEndClient#1074)."""

from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime

SOURCE = (Path(__file__).with_name('lua') / 'client.lua').read_text(encoding='utf-8')
FIND = SOURCE[SOURCE.index('-- FIX(force-field-one-search)'):SOURCE.index('mirrorFieldEnv={')]
OBSERVE = SOURCE[SOURCE.index('local function observe_markers(pc,ps,gs)'):]
OBSERVE = re.sub(r'@@[A-Z0-9_]+@@', '"fixture"', OBSERVE[:OBSERVE.index('\nend\n') + 5])

HARNESS = r'''
searches,seen={},{}
FindAllOf=function(name) searches[#searches+1]=name;return {{name='field '..#searches}} end
local function record(who,find) local found=find('BP_Deployed_ForceField_C');seen[#seen+1]=who..'='..found[1].name end
'''
PASSES = r'''
local colorError=nil
local function configure_force_field_colors(gs,find) record('colors',find);if colorError then error(colorError,0) end end
local function style_force_fields(gs,pc) record('styles',find_fields) end
local function mirror_field_access(gs,pc) record('access',find_fields) end
local function bind_blink_movement() end
local assetPacks={vehicles=function() return true end}
local function weaponInput() end
local inputService=function() end
local function update_flag_markers() end
function fail_colors(why) colorError=why end
function outside() return find_fields('BP_Deployed_ForceField_C') end
'''


class ForceFieldOneSearchTest(unittest.TestCase):
    def lua(self, find=FIND):
        lua = LuaRuntime()
        lua.execute(HARNESS + find + PASSES + OBSERVE + '\nobserve_global=observe_markers')
        return lua

    def run_ticks(self, lua, ticks):
        for _ in range(ticks):
            lua.execute('observe_global({},{},{})')
        return list(lua.eval('searches').values()), list(lua.eval('seen').values())

    # FIX(force-field-one-search) guards.
    def test_guard_one_tick_searches_once_for_all_three_passes(self):
        searches, seen = self.run_ticks(self.lua(), 1)
        self.assertEqual(searches, ['BP_Deployed_ForceField_C'])
        self.assertEqual(seen, ['colors=field 1', 'styles=field 1', 'access=field 1'])

    def test_guard_each_tick_and_every_search_outside_it_is_the_engines_own(self):
        lua = self.lua()
        searches, seen = self.run_ticks(lua, 2)
        self.assertEqual(len(searches), 2)
        self.assertEqual(seen[3:], ['colors=field 2', 'styles=field 2', 'access=field 2'])
        self.assertEqual(lua.eval('outside()[1].name'), 'field 3')

    def test_guard_an_error_in_the_colours_still_runs_the_others_and_ends_the_sharing(self):
        lua = self.lua()
        lua.execute("fail_colors('boom')")
        ok = lua.eval("(pcall(observe_global,{},{},{}))")
        self.assertFalse(ok)
        self.assertEqual(list(lua.eval('seen').values()), ['colors=field 1', 'styles=field 1', 'access=field 1'])
        self.assertEqual(lua.eval('outside()[1].name'), 'field 2')

    def test_guard_the_passes_use_the_shared_search_and_stage_three_no_longer_colours(self):
        self.assertEqual(SOURCE.count('find=find_fields,'), 2)
        stage3 = SOURCE[SOURCE.index('    -- Stage 3 (client-tick-spread).'):SOURCE.index('    -- Stage 4 (client-tick-spread).')]
        self.assertNotIn('configure_force_field_colors', stage3)
        self.assertNotIn('BP_Deployed_ForceField_C=', SOURCE[SOURCE.index('local SHARED_SEARCHES={'):
                                                            SOURCE.index('local sharedSearches,')])

    def test_undo_proof_three_searches_without_the_fix(self):
        undone = FIND.replace("if name~='BP_Deployed_ForceField_C' or not fieldSearch", 'if true', 1)
        self.assertNotEqual(undone, FIND)
        searches, _ = self.run_ticks(self.lua(undone), 1)
        self.assertEqual(len(searches), 3)


if __name__ == '__main__':
    unittest.main()
