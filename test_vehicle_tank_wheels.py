"""Full Beowulf support, Starter #774 and backend #1302. Run the paired hover on synthetic ground."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


class TankWheelTests(unittest.TestCase):
    def setUp(self):
        self.vm = LuaRuntime()
        source = Path(__file__).parent / 'runtime-fixes' / 'vehicle_hover.lua'
        self.vm.globals().hover = self.vm.execute(source.read_text('utf-8'))
        self.vm.execute("""
        function near(a,b) assert(math.abs(a-b)<1e-6, tostring(a)..' differs from '..tostring(b)) end
        function probe(floor, height, yaw, empty, scale, rules)
         local tank=hover('assault_tank',floor,scale,nil,nil,rules)
         near(tank.steepest,.65)
         tank.update({}, {X=0,Y=0,Z=height}, {X=0,Y=0,Z=0}, yaw, {thrust=0,empty=empty}, 1,.025)
         return tank.below()
        end
        full={handling='full'}
        """)

    def test_guard_six_wheels_follow_heading_and_model_scale(self):
        self.vm.execute("""
        for _,k in ipairs({1,.5}) do
         local points={{-208.8,-141.3},{-248.8,141.3},{-34.8,-141.3},{-34.8,141.3},{146.2,-141.3},{146.2,141.3}}
         local i=0
         local g=probe(function(_,x,y,top,bottom)
          i=i+1
          near(x,-points[i][2]*k); near(y,points[i][1]*k)
          near(bottom,0)
          return 0
         end,192,90,false,1.92*k,full)
         assert(i==6 and g.hits==6)
         near(g.z,130)
         local rest=probe(function() return 0 end,g.z,90,false,1.92*k,full)
         assert(rest and rest.hits==6)
        end
        """)

    def test_guard_skewed_axle_does_not_turn_pitch_into_bank(self):
        self.vm.execute("""
        for _,ground in ipairs({'all','rear','right back','left back'}) do
         local g=probe(function(_,x,y)
          if ground~='all' and x>-200 then return end
          if ground=='right back' and y<0 or ground=='left back' and y>0 then return end
          return x*.15+y*.1,1,{X=-.15,Y=-.1,Z=1}
         end,130,0,false,nil,full)
         near(g.slope,.15); near(g.cross,.1); near(g.z,130)
        end
        -- A pure downhill grade steeper than the pitch cap must still read zero bank.
        local g=probe(function(_,x,y,top,bottom)
         if -x>=bottom and -x<=top then return -x,.707,{X=.707,Y=0,Z=.707} end
        end,130,0,false,nil,full)
        near(g.slope,-.60); near(g.cross,0)
        """)

    def test_guard_short_reach_and_gap_apply_driven_and_empty(self):
        self.vm.execute("""
        local function gap(_,x,y) if math.abs(x)>260 or math.abs(y)>150 then return 0 end end
        local function flat() return 0 end
        for _,empty in ipairs({false,true}) do
         assert(not probe(gap,130,0,empty,nil,full))
         assert(not probe(flat,192.1,0,empty,nil,full))
         assert(probe(flat,192,0,empty,nil,full).hits==6)
        end
        assert(probe(gap,130,0,false,nil,nil))
        assert(probe(gap,130,0,false,nil,{handling='simple'}))
        assert(probe(flat,193,0,false,nil,{handling='simple'}))
        """)
