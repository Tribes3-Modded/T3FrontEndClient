"""TA's radar sensor on each retail radar (T3BackEndServer#877): client role, radar pass and its loop's conditions."""
import copy
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
import asset_packs
from test_objective_anim import ASSET_ROOT, GENERATOR

ROOT = Path(__file__).resolve().parent
CLIENT = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
SENSOR_ACTIVE = ASSET_ROOT + '/Sensor/A_DEV_MotionSensor_3p_Active'


def sensor_document():
    model = copy.deepcopy(GENERATOR)
    model['mesh'] = ASSET_ROOT + '/Sensor/SK_DEP_MotionSensor_3p'
    animation = model['animation']
    animation['sequences'][0].update(asset=SENSOR_ACTIVE, length=1.5, frames=45)
    animation['rate'].update(full_when=['alive', 'powered'], source='TrDeployable.Tick')
    animation.pop('unused_sequences')
    return {'roles': {'sensor': {'model': model}}}


class SensorRoleTest(unittest.TestCase):
    """FIX(asset-pack-sensor-client) guard: the client builds and draws the sensor on the retail radar."""

    def test_the_client_builds_the_sensor(self):
        self.assertIn('sensor', asset_packs.CLIENT_ROLES)
        self.assertIn('sensor', apc.CYLINDER_ROLES)
        self.assertIn('sensor', apc.OWN_RECEIVER_ROLES)
        self.assertIn('CLIENT_LAYOUT_ROLES={generator=true,turret=true,radar=true}', CLIENT)
        self.assertIn("if type(packRoles)=='table' and packRoles.sensor then", CLIENT)
        self.assertIn("local slot=entry_for(row,radar,'radar',team)", CLIENT)
        self.assertIn("local made=pack_made(row,entry,'radar',radar)", CLIENT)
        self.assertIn("show_model(row,radar,entry.id,'sensor',entry.source_transform,true,entry.team,nil,"
                      "entry.variant)", CLIENT)
        self.assertIn("if team~=1 and team~=2 then pcall(function() team=radar.r_TeamId end) end", CLIENT)

    def test_the_sensor_row_carries_its_loop_on_alive_and_powered(self):
        row = asset_packs._model(sensor_document(), 'sensor', ASSET_ROOT)
        self.assertEqual(row['loop']['full_when'], ['alive', 'powered'])
        self.assertEqual(row['loop']['asset'], SENSOR_ACTIVE + '.A_DEV_MotionSensor_3p_Active')


def holds_chunk():
    start = CLIENT.index(' local function team_powered(team)')
    return CLIENT[start:CLIENT.index(' -- Every pack placement of every map with packs', start)]


class SensorConditionsTest(unittest.TestCase):
    """FIX(objective-loop-rate) guard: a radar answers from its own powered component, a generator from IsOnline."""

    def holds(self, actor_lua):
        lua = LuaRuntime(unpack_returned_tuples=True)
        return lua.execute('''
local function valid(x) return x~=nil and (type(x)~='table' or x.gone~=true) end
local objectiveState=nil
''' + holds_chunk() + '''
local actor=''' + actor_lua + '''
local holds=objective_holds(actor)
return {alive=holds('alive'),powered=holds('powered')},actor
''')

    def test_a_radar_reads_its_own_powered_component(self):
        cases = {(False, True): (True, True), (False, False): (True, False), (True, True): (False, True)}
        for (downed, powered), want in cases.items():
            with self.subTest(downed=downed, powered=powered):
                result, _ = self.holds('{PoweredComp={r_bOwnerDowned=%s,r_bGeneratorPowered=%s},'
                                       'IsOnline=function() error("not a generator") end}'
                                       % (str(downed).lower(), str(powered).lower()))
                self.assertEqual((result['alive'], result['powered']), want)

    def test_the_state_is_read_each_time(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        holds, actor = lua.execute("""
local function valid(x) return x~=nil end
local objectiveState=nil
""" + holds_chunk() + """
local actor={PoweredComp={r_bOwnerDowned=false,r_bGeneratorPowered=true}}
return objective_holds(actor),actor
""")
        self.assertTrue(holds('alive'))
        actor.PoweredComp.r_bOwnerDowned = True   # the radar is destroyed: TA's BlownUp
        self.assertFalse(holds('alive'))
        actor.PoweredComp.r_bGeneratorPowered = False
        self.assertFalse(holds('powered'))

    def test_a_generator_still_reads_is_online(self):
        result, _ = self.holds('{r_TeamId=1,IsOnline=function() return false end}')
        self.assertFalse(result['alive'])
        result, _ = self.holds('{r_TeamId=1,IsOnline=function() return true end}')
        self.assertTrue(result['alive'])


if __name__ == '__main__':
    unittest.main()
