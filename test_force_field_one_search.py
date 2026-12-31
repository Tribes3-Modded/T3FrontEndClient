"""The field colours, styles and access share one force field search per tick (T3FrontEndClient#1074)."""

from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime

SOURCE = (Path(__file__).with_name('lua') / 'client.lua').read_text(encoding='utf-8')
FIND = SOURCE[SOURCE.index('-- FIX(force-field-one-search)'):SOURCE.index('mirrorFieldEnv={')]
OBSERVE = SOURCE[SOURCE.index('local function observe_markers(pc,ps,gs)'):]
STAGE3 = SOURCE[SOURCE.index('    -- Stage 3 (client-tick-spread).'):SOURCE.index('    -- Stage 4 (client-tick-spread).')]
NO_PAWN = next(line for line in STAGE3.splitlines() if 'configure_force_field_colors' in line).strip()
OBSERVE = re.sub(r'@@[A-Z0-9_]+@@', '"fixture"', OBSERVE[:OBSERVE.index('\nend\n') + 5])

HARNESS = r'''
searches,seen={},{}
FindAllOf=function(name) searches[#searches+1]=name;return {{name='field '..#searches}} end
local function record(who,find) local found=find('BP_Deployed_ForceField_C');seen[#seen+1]=who..'='..found[1].name end
'''
PASSES = r'''
local colorError=nil
local function configure_force_field_colors(gs,find) record('colors',find);if colorError then error(colorError,0) end end
local styleError=nil
local function style_force_fields(gs,pc) record('styles',find_fields);if styleError then error(styleError,0) end end
local function mirror_field_access(gs,pc) record('access',find_fields) end
local function bind_blink_movement() end
local assetPacks={vehicles=function() return true end}
local function weaponInput() end
local inputService=function() end
local function update_flag_markers() end
function fail_colors(why) colorError=why end
function fail_styles(why) styleError=why end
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

    def test_guard_an_error_in_the_styles_is_raised_and_still_ends_the_sharing(self):
        lua = self.lua()
        lua.execute("fail_styles('boom')")
        ok, why = lua.eval("(function() return pcall(observe_global,{},{},{}) end)()")
        self.assertFalse(ok)
        self.assertEqual(why, 'boom', 'the error is reported as before')
        self.assertEqual(lua.eval('fieldSearch'), None)
        self.assertEqual(lua.eval('outside()[1].name'), 'field 2', 'a later search is the engine\'s own')

    def colours_without_a_pawn(self, line, pawn_ready):
        lua = self.lua()
        lua.execute('local pawnReady,gs=...\nlocal configure_force_field_colors=function(gs,find) colored=(find or FindAllOf)("BP_Deployed_ForceField_C") end\n'
                    + line, pawn_ready, {})
        return lua.eval('colored'), list(lua.eval('searches').values())

    def test_guard_without_a_ready_pawn_stage_three_still_colours_with_its_own_search(self):
        colored, searches = self.colours_without_a_pawn(NO_PAWN, False)
        self.assertEqual(colored[1].name, 'field 1')
        self.assertEqual(searches, ['BP_Deployed_ForceField_C'])
        colored, searches = self.colours_without_a_pawn(NO_PAWN, True)
        self.assertIsNone(colored, 'with a pawn observe_markers colours, with the shared search')
        self.assertEqual(searches, [])

    def test_guard_the_passes_use_the_shared_search_and_stage_three_colours_only_without_a_pawn(self):
        self.assertEqual(SOURCE.count('find=find_fields,'), 2)
        self.assertEqual(STAGE3.count('configure_force_field_colors'), 1)
        self.assertEqual(NO_PAWN, 'if not pawnReady then configure_force_field_colors(gs) end')
        self.assertNotIn('BP_Deployed_ForceField_C=', SOURCE[SOURCE.index('local SHARED_SEARCHES={'):
                                                            SOURCE.index('local sharedSearches,')])

    def test_undo_proof_three_searches_without_the_fix(self):
        undone = FIND.replace("if name~='BP_Deployed_ForceField_C' or not fieldSearch", 'if true', 1)
        self.assertNotEqual(undone, FIND)
        searches, _ = self.run_ticks(self.lua(undone), 1)
        self.assertEqual(len(searches), 3)

    def test_undo_proof_no_colours_without_a_pawn_and_a_kept_list_after_a_style_error(self):
        colored, _ = self.colours_without_a_pawn('', False)
        self.assertIsNone(colored, 'without the stage 3 line no colours run before a pawn')
        old = OBSERVE.replace(' local passed,failed=pcall(function()\n  style_force_fields(gs,pc)\n  mirror_field_access(gs,pc)\n end)\n',
                              ' style_force_fields(gs,pc)\n mirror_field_access(gs,pc)\n', 1).replace(' if not passed then error(failed,0) end\n', '', 1)
        self.assertNotEqual(old, OBSERVE)
        lua = LuaRuntime()
        lua.execute(HARNESS + FIND + PASSES + old + '\nobserve_global=observe_markers')
        lua.execute("fail_styles('boom')")
        self.assertFalse(lua.eval("(pcall(observe_global,{},{},{}))"))
        self.assertEqual(lua.eval('outside()[1].name'), 'field 1', 'the old code keeps the stale list')


if __name__ == '__main__':
    unittest.main()
