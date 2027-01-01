"""TA's generator and sensor loop on the pack model (#641, Tribes3MapTool#455): the real objective_anim.lua."""
import copy
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_packs

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / 'runtime-fixes/objective_anim.lua'
ASSET_ROOT = '/Game/Community/AssetPacks/TA/BASE'
ACTIVE = ASSET_ROOT + '/Generator/A_STN_BaseGenerator_Active'

# The generator's model.animation as the Map Tool writes it (Tribes3MapTool 64a8ea6, staged TA-BASE).
GENERATOR = {
    'mesh': ASSET_ROOT + '/Generator/SK_STN_BaseGenerator', 'mesh_kind': 'skeletal',
    'animation': {
        'sequences': [{'name': 'Active', 'asset': ACTIVE, 'length': 1.6667, 'frames': 50, 'rate': 1.0}],
        'states': {'node': 'AnimScale', 'children': ['Active'], 'rest': 'Active', 'blend': 0.0, 'loop': True},
        'triggers': [],
        'rate': {'node': 'AnimScale', 'full_when': ['alive'], 'full': 1.0, 'otherwise': 0.0, 'interp_speed': 2.0,
                 'source': 'TrPowerGenerator.Tick'},
        'unused_sequences': ['Inactive']}}

COMPONENT = r"""
function component()
 -- client.lua forces the reference pose on every skeletal pack model for its pose check (#633).
 local c={calls={},bForceRefpose=true,asset={}}
 local function call(name) return function(self,...) c.calls[#c.calls+1]={name,...} end end
 c.SetAnimationMode=call('SetAnimationMode');c.SetAnimation=call('SetAnimation');c.SetPosition=call('SetPosition')
 c.Play=call('Play');c.Stop=call('Stop')
 function c:GetSkeletalMeshAsset() return self.asset end
 function c:SetSkinnedAssetAndUpdate(mesh,reinit) self.calls[#self.calls+1]={'SetSkinnedAssetAndUpdate',mesh==self.asset,reinit} end
 function c:SetPlayRate(rate) self.rate=rate;self.calls[#self.calls+1]={'SetPlayRate',rate} end
 return c
end
"""


def document(**rate):
    model = copy.deepcopy(GENERATOR)
    model['animation']['rate'].update(rate)
    return {'roles': {'generator': {'model': model}}}


class LoopRowTest(unittest.TestCase):
    """FIX(objective-loop-rate) guard: the Lua model row carries the generator's loop."""

    def test_the_generator_row_carries_its_loop(self):
        row = asset_packs._model(document(), 'generator', ASSET_ROOT)
        self.assertEqual(row['loop'], {'asset': ACTIVE + '.A_STN_BaseGenerator_Active', 'rate': 1.0,
                                       'full_when': ['alive'], 'full': 1.0, 'otherwise': 0.0, 'interp_speed': 2.0})

    def test_a_broken_loop_leaves_the_model_still_not_retail(self):
        for bad in ({'full_when': ['r_bIsPowered']}, {'interp_speed': 0}, {'full': 2.0}, {'node': 'Other'}):
            with self.subTest(bad=bad):
                row = asset_packs._model(document(**bad), 'generator', ASSET_ROOT)
                self.assertEqual(row['mesh'], ASSET_ROOT + '/Generator/SK_STN_BaseGenerator.SK_STN_BaseGenerator')
                self.assertNotIn('loop', row)
        unlooped = document()
        unlooped['roles']['generator']['model']['animation']['states']['loop'] = False
        self.assertNotIn('loop', asset_packs._model(unlooped, 'generator', ASSET_ROOT))
        foreign = document()
        foreign['roles']['generator']['model']['animation']['sequences'][0]['asset'] = (
            '/Game/Community/AssetPacks/TA/VEH/Other/A_Active')
        self.assertNotIn('loop', asset_packs._model(foreign, 'generator', ASSET_ROOT))


class LoopPlayerTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self.lua.execute(COMPONENT)
        self.log = []
        sequence = self.lua.eval('''function(path)
          return {GetFullName=function() return 'AnimSequence '..path end} end''')
        env = self.lua.table_from({'valid': self.lua.eval('function(x) return x~=nil end'),
                                   'report': self.log.append, 'load': sequence})
        self.module = self.lua.execute(MODULE.read_text(encoding='utf-8'))(env)
        self.loop = self.lua.table_from({'asset': ACTIVE + '.A_STN_BaseGenerator_Active', 'rate': 1.0,
                                         'full_when': self.lua.table_from(['alive', 'powered']), 'full': 1.0,
                                         'otherwise': 0.0, 'interp_speed': 2.0})

    def test_ease_is_ue3_finterpto_clamped(self):
        ease = self.module.ease
        self.assertAlmostEqual(ease(1.0, 0.0, 0.1, 2.0), 0.8)        # 1 + (0 - 1) * clamp(0.1 * 2)
        self.assertAlmostEqual(ease(0.0, 1.0, 1.0, 2.0), 1.0)        # the step is clamped to the whole distance
        self.assertEqual(ease(0.99995, 1.0, 0.001, 2.0), 1.0)        # inside SMALL_NUMBER it snaps
        self.assertEqual(ease(0.5, 3.0, 1.0, 2.0), 1.0)              # FClamp(..., 0, 1)

    def test_the_rate_follows_every_condition(self):
        state = {'alive': True, 'powered': True}
        holds = lambda name: state[name]  # noqa: E731
        component = self.lua.globals().component()
        self.assertTrue(self.module.bind('gen1', component, self.loop, holds))
        calls = [row[1] for row in component.calls.values()]
        self.assertEqual(calls, ['SetAnimationMode', 'SetAnimation', 'SetPlayRate', 'SetPosition', 'Play'])
        self.assertEqual(component.calls[5][2], True)  # Play(true): Active loops
        self.assertEqual(component.rate, 1.0)          # AnimNodeScalePlayRate starts at 1
        self.module.tick(0.1)
        self.assertEqual(component.rate, 1.0)
        state['powered'] = False
        self.module.tick(0.1)
        self.assertAlmostEqual(component.rate, 0.8)
        for _ in range(200):
            self.module.tick(0.1)
        self.assertEqual(component.rate, 0.0)          # destroyed or unpowered: the loop stands still
        state['powered'] = True
        self.module.tick(0.25)
        self.assertAlmostEqual(component.rate, 0.5)    # and spins back up at m_fAnimInterpSpeed

    def test_the_loop_draws_only_once_the_forced_pose_is_cleared(self):
        """FIX(objective-loop-rate) guard: a forced reference pose draws no animation (test .002, Dec 21)."""
        component = self.lua.globals().component()
        self.assertTrue(self.module.bind('gen1', component, self.loop, lambda name: False))
        self.assertIs(component.bForceRefpose, False)
        component.SetPlayRate = None  # the next tick fails: back to the checked, forced reference pose
        self.module.tick(0.1)
        self.assertTrue(self.log[-1].startswith('ASSET_PACK_LOOP_STATIC|id=gen1|reason='), self.log)
        self.assertIs(component.bForceRefpose, True)
        last = component.calls[len(component.calls)]
        self.assertEqual((last[1], last[2], last[3]), ('SetSkinnedAssetAndUpdate', True, True))

    def test_a_missing_sequence_leaves_the_model_still(self):
        self.loop.asset = '/Game/Missing.Missing'
        self.lua.execute("function missing() return nil end")
        env = self.lua.table_from({'valid': self.lua.eval('function(x) return x~=nil end'),
                                   'report': self.log.append, 'load': self.lua.globals().missing})
        module = self.lua.execute(MODULE.read_text(encoding='utf-8'))(env)
        component = self.lua.globals().component()
        self.assertFalse(module.bind('gen1', component, self.loop, lambda name: True))
        self.assertTrue(self.log[-1].startswith('ASSET_PACK_LOOP_STATIC|id=gen1|reason='), self.log)
        module.tick(0.1)
        self.assertIsNone(component.rate)


class LoopWiringTest(unittest.TestCase):
    """FIX(objective-loop-rate) guard: client.lua starts the loop on the checked model and ships the file."""

    def test_client_binds_the_checked_model_and_ticks_it(self):
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        self.assertIn("objective_loop().bind(item.id,item.component,item.model.loop,"
                      "objective_holds(item.owner),displayed,item)", text)
        self.assertIn("bind_loop(item,item.meshAddress,item.meshName)", text)
        self.assertIn("bind_loop(item,expectedAddress,expectedName)", text)
        self.assertIn("loadfile(directory()..'objective_anim.lua')", text)
        self.assertIn("objectives.tick(objectiveClock and math.min(now-objectiveClock,0.25) or 0)", text)
        self.assertIn("if name=='alive' then return actor:IsOnline()~=false end", text)

    def test_the_release_carries_it_without_the_update_index(self):
        from tools.match_runtime_files import RELEASE_ONLY, required
        self.assertIn('runtime-fixes/objective_anim.lua', required())
        self.assertIn('runtime-fixes/objective_anim.lua', RELEASE_ONLY)

    def test_a_missing_file_leaves_the_model_still_and_logs_once(self):
        text = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
        start = text.index(' local STILL_OBJECTIVES=')
        chunk = text[start:text.index(' local function team_powered', start)]
        lua = LuaRuntime(unpack_returned_tuples=True)
        log = lua.execute("""
local log={}
local function report(line) log[#log+1]=line end
local function valid(x) return x~=nil end
local env={load_asset=function() end}
local objectives
local function directory() return 'Z:/no/such/folder/' end
""" + chunk + """
local first=objective_loop()
first.bind('gen1',{},{},function() return true end);first.tick(0.1)
assert(objective_loop()==first)
return log
""")
        lines = list(log.values())
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith('ASSET_PACK_LOOP_ANIM|ok=0|reason='), lines)
        self.assertIn('objective_anim.lua', lines[0])


if __name__ == '__main__':
    unittest.main()
