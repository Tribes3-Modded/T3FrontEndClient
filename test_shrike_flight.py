"""Shrike flight dynamics shared by Direct and the offline Katabatic check."""
from pathlib import Path
import unittest
from lupa.lua54 import LuaRuntime


class ShrikeFlight(unittest.TestCase):
    def setUp(self):
        vm = self.vm = LuaRuntime(unpack_returned_tuples=True)
        vm.globals().controls = vm.execute((Path(__file__).parent / 'runtime-fixes/vehicle_controls.lua').read_text())
        vm.execute("""
            function FName(s) return s end
            pc={GetInputAnalogKeyState=function(_,k) return k.KeyName=='MouseX' and 4 or -2 end}
            read,step,mouse,accel=controls(pc)
            yaw=0
            function fly(dx,dy,dt,keys,enabled)
             local c=step(keys or {},enabled~=false,dt or .02,yaw,nil,dx,dy)
             yaw=c.heading
             return c
            end
            fly(0,0)
        """)

    def test_mouse_and_release(self):
        self.vm.execute("""
            local x,y=mouse()
            assert(x==4 and y==-2)
            local c=fly(x,y)
            assert(c.bank>0 and c.pitch<0 and c.heading>0)
            for i=1,80 do c=fly(0,0) end
            assert(math.abs(c.bank)<.01 and math.abs(c.pitch+.29)<.001)
            local before=yaw
            fly(90,90,.02,{},false)
            assert(yaw==before and not fly(50,50,.02,{W=true}).armed)
            assert(fly(0,0).armed and yaw==before)
        """)

    def test_dive_recovery_and_coast(self):
        self.vm.execute("""
            local v={X=5000,Y=0,Z=0}
            local c=fly(0,0)
            assert(accel(c,v).X==-650)
            for i=1,50 do c=fly(0,-7,.02,{W=true}) end
            assert(c.pitch < -40 and c.pitch>=-72 and accel(c,v).Z<0)
            local f=c.forward
            local dive=accel(c,{X=f.X*5200,Y=0,Z=f.Z*5200})
            assert(dive.X>0 and dive.Z<0)
            for i=1,80 do c=fly(0,8,.02,{W=true}) end
            assert(c.pitch>30 and c.pitch<=72 and accel(c,{X=5000,Y=0,Z=-2800}).Z>0)
            for i=1,50 do c=fly(90,100,.02,{W=true}) end
            assert(math.abs(c.bank)<=52 and math.abs(c.pitch)<=72)
        """)

    def test_frame_rate_and_hover_isolation(self):
        self.vm.execute("""
            for _,hz in ipairs({30,60,120}) do
             local _,drive=controls(pc)
             local h=0
             for i=1,hz*2 do
              local c=drive({},true,1/hz,h,nil,i<=hz and 400/hz or 0,0)
              h=c.heading
             end
             assert(math.abs(h-64)<.01)
             local hover=drive({},true,.02,32,60,50,50)
             assert(hover.heading==32 and hover.direction.Z==0)
            end
        """)
