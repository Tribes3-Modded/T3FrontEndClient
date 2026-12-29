"""T3BackEndServer#947: a TA vehicle station's hidden retail radar (its health owner) on the client.

Contract (#947 issuecomment-7933931687): the host spawns it exactly at the vehicle_station pack actor's
source_transform.position_cm, on its team. The client takes a same-team radar within 100 cm of that position as the
station's, before the radar layout match: hidden, collision off, never a radar (layout match, minimap count, marker)
and drawn by the objective bars as "Vehicle Station". With no station radar nothing changes.
"""
import json
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
import test_asset_packs as tap

ROOT = Path(__file__).resolve().parent
CLIENT = ROOT / 'lua/client.lua'
# Only the generator placement: a radar layout entry would need its own source transform.
LAYOUT = tap.ClientLuaTest.LAYOUT.split(',{id="r1"')[0] + '}'


def sensor_station_rows():
    """TA-BASE rows carrying the sensor role (so the radar layout pass runs) and the station and pad."""
    document = json.loads(tap.DATA)
    station = json.loads(json.dumps(document['roles']['generator']))
    station['gameplay']['collision'] = station['gameplay']['collision'][:2]
    document['roles'].update(vehicle_station=station, vehicle_pad=json.loads(json.dumps(station)),
                             sensor=json.loads(json.dumps(station)))
    return apc.lua_value(apc.runtime_rows([('TA-BASE', tap.VERSION, tap.SHA, document)], tap.UNITS))


class StationRadarPassTest(unittest.TestCase):
    """FIX(client-station-radar) guard: the pack pass takes the station's radar before the radar layout match."""
    run_lua = tap.ClientLuaTest.run_lua

    def run_station(self, radars):
        log, _ = self.run_lua(sensor_station_rows(), LAYOUT, actors=tap.PlainActorClientTest.ACTORS, radars=radars)
        return list(log.values()), self.lua.globals().RADARS

    def test_a_station_radar_is_hidden_and_never_a_radar(self):
        # The station s1 sits at (1000,2000,300); its radar 50 cm away on team 1.
        lines, radars = self.run_station('{radar(1,1050,2000,300)}')
        self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
        self.assertEqual([line for line in lines if line.startswith('ASSET_PACK_STATION_RADAR')],
                         ['ASSET_PACK_STATION_RADAR|id=s1|team=1|hidden=1'])  # once over four ticks
        self.assertEqual((radars[1].collision, radars[1].hidden), (False, True))
        # FIX(station-radar-overlay-off) guard (#780): its overlay is off too; its other parts are left to the actor.
        self.assertFalse(radars[1].overlay.visible)
        self.assertTrue(radars[1].mesh.visible)

    def test_station_radar_does_not_keep_a_second_bar_after_a_failed_class_read(self):
        for failure in ("self.GetClass=original;error('busy')", "return nil"):
            with self.subTest(failure=failure):
                lines, radars = self.run_station('''{(function()
                    local r=radar(1,1050,2000,300)
                    local original=r.overlay.GetClass
                    function r.overlay:GetClass() ''' + failure + ''' end
                    return r
                end)()}''')
                self.assertFalse([line for line in lines if line.startswith('RUNTIME_ERROR')], lines)
                self.assertTrue(radars[1].hidden and radars[1].mesh.visible)
                self.assertFalse(radars[1].overlay.visible)

    def test_the_station_radar_is_optional(self):
        lines, _ = self.run_station('{}')
        self.assertFalse([line for line in lines if line.startswith(('RUNTIME_ERROR', 'ASSET_PACK_STATION_RADAR'))],
                         lines)

    def test_only_a_same_team_radar_within_100_cm(self):
        # Outside the contract a radar stays a radar, so a stray one still stops the game as before (radar_unmatched).
        for radars in ('{radar(1,1101,2000,300)}', '{radar(1,1000,2000,401)}', '{radar(2,1000,2000,300)}'):
            with self.subTest(radars=radars):
                lines, found = self.run_station(radars)
                self.assertTrue(any(line.startswith('RUNTIME_ERROR|asset_pack_') and 'radar_unmatched' in line
                                    for line in lines), lines)
                self.assertFalse(found[1].hidden)

    def test_the_station_pass_runs_before_the_radar_layout_match(self):
        text = CLIENT.read_text(encoding='utf-8')
        station = text.index("objective_bars().bind(station.id,'vehicle_station',radar,stationShapes[station.id] or {},")
        layout = text.index("local slot=entry_for(row,radar,'radar',team)")
        self.assertLess(station, layout)
        self.assertIn("if packActor.role=='vehicle_station' then stationShapes[packActor.id]=problem end", text)
        self.assertIn(' local STATION_RADAR_CM=100\n', text)


MARKERS = r"""
local function valid(o) return o~=nil end
local function same(a,b) return valid(a) and valid(b) and a.id==b.id end
local log={}
local function report(line) log[#log+1]=line end
local state={}
function property(kind,name)
 return {GetFullName=function() return kind..' /Game/UI/X.X_C:'..name end,
         GetFName=function() return {ToString=function() return name end} end}
end
function marker(field,value)
 local m={removed=false}
 m[field]=value
 m.GetClass=function() return {ForEachProperty=function(_,fn)
  fn(property('BoolProperty','bIsFriendly'));fn(property('ObjectProperty',field))
 end} end
 return m
end
function canvas(list)
 local c={list=list}
 function c:GetChildrenCount() return #self.list end
 function c:GetChildAt(i) return self.list[i+1] end
 for _,m in ipairs(list) do
  m.RemoveFromParent=function(self)
   self.removed=true
   for i,x in ipairs(c.list) do if x==self then table.remove(c.list,i) break end end
  end
 end
 return c
end
"""


class StationMarkerTest(unittest.TestCase):
    """FIX(client-station-radar) guard: the station radar's native minimap marker leaves the radar canvas."""

    def drop(self):
        text = CLIENT.read_text(encoding='utf-8')
        start = text.index(' local function drop_station_markers(canvas,stations)')
        chunk = text[start:text.index(' local function bind_native_radars(widget,record)', start)]
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(MARKERS + chunk + '\nDROP=drop_station_markers;LOG=log')
        return lua

    def test_the_station_marker_is_removed_by_its_radar(self):
        lua = self.drop()
        result = lua.execute("""
local station,real={id=9},{id=1}
local c=canvas({marker('Radar',real),marker('SensorRef',station),marker('Radar',{id=2})})
return DROP(c,{station}),c:GetChildrenCount(),#LOG
""")
        self.assertEqual(tuple(result), (1, 2, 0))

    def test_no_station_changes_nothing_and_an_unfound_one_is_logged_once(self):
        lua = self.drop()
        self.assertEqual(tuple(lua.execute("local c=canvas({marker('Radar',{id=1})});return DROP(c,{}),c:GetChildrenCount()")),
                         (0, 1))
        result = lua.execute("""
local c=canvas({marker('Radar',{id=1})})
local a=DROP(c,{{id=9}});local b=DROP(c,{{id=9}})
return a,b,c:GetChildrenCount(),#LOG,LOG[1]
""")
        self.assertEqual(tuple(result), (0, 0, 1, 1, 'BASE_RADAR_CLIENT_STATION_MARKER|stations=1|removed=0'))

    def test_the_radar_client_counts_and_binds_without_it(self):
        text = CLIENT.read_text(encoding='utf-8')
        bind = text[text.index(' local function bind_native_radars(widget,record)'):text.index(' local service={}')]
        self.assertIn('if env.station_radar and env.station_radar(env.descriptor,actor) then\n     stations[#stations+1]=actor', bind)
        self.assertIn('   widget:BindRadarSensors()\n   extra=#stations-drop_station_markers(canvas,stations)', bind)
        self.assertIn('if after~=expected+extra then return false end', bind)
        self.assertIn('if before~=expected+extra then return false end', bind)
        self.assertIn("and not (env.station_radar and env.station_radar(env.descriptor,sensor)) then", text)
        self.assertIn(' station_radar=assetPacks.station_radar,\n', text)
        exports = text[text.index(' return {check=check,tick=tick,reset=reset,vehicles=optIn,'):text.index('local assetPacks=asset_pack_runtime(')]
        self.assertRegex(exports, r'[,{}]\s*station_radar\s*=\s*station_radar\s*[,}]')


if __name__ == '__main__':
    unittest.main()
