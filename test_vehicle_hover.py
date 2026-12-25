"""#258 and #879. Test the shared hover controller and player inputs over synthetic terrain."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
FIXTURE = """
function FName(name) return name end
local keys={}
local read,step=controls({IsInputKeyDown=function(_,key) return keys[key.KeyName]==true end})
pawn,idle={},{thrust=0}
function vec(x,y,z) return {X=x,Y=y,Z=z} end
zero=vec(0,0,0)
dx,dy,scans=0,0,0
function plane(owner,x,y,top,bottom)
 assert(owner==pawn and top>bottom)
 scans=scans+1
 local z=dx*x+dy*y
 if not missing and z>=bottom and z<=top then return z end
end
tank=hover('assault_tank',plane)
cycle=hover('grav_cycle',plane)
function drive(vehicle,pressed,yaw,enabled)
 keys=pressed
 return step(read(),enabled~=false,.1,yaw or 0,vehicle.turn)
end
function near(a,b) assert(math.abs(a-b)<1e-6,tostring(a)..' differs from '..tostring(b)) end
"""


class VehicleHoverTests(unittest.TestCase):
    def setUp(self):
        self.vm = LuaRuntime()
        for name in ('hover', 'controls'):
            source = (RUNTIME / f'vehicle_{name}.lua').read_text(encoding='utf-8')
            self.vm.globals()[name] = self.vm.execute(source)
        self.vm.execute(FIXTURE)

    def test_plane_descent_settles_at_hull_clearance(self):
        self.vm.execute("""
            for _,case in ipairs({{tank,129,130},{cycle,88,95}}) do
             local v,target,gap=table.unpack(case)
             local at,speed=vec(0,0,target+60),vec(0,0,0)
             for i=1,200 do
              local a,r,d,hits=v.update(pawn,at,speed,0,idle,i*.01,.01)
              assert(hits==6 and d>0 and r.Yaw==-90)
              near(r.Pitch,0);near(r.Roll,0);near(a.X,0);near(a.Y,0)
              speed.Z=speed.Z+a.Z*.01
              at.Z=at.Z+speed.Z*.01
             end
             assert(math.abs(at.Z-target)<.01 and math.abs(speed.Z)<.01)
             local a,_,d=v.update(pawn,vec(0,0,target),zero,0,idle,3,.01)
             near(a.Z,0);near(d,gap)
            end
        """)

    def test_map_conversion_changes_contact_points_without_changing_physics(self):
        self.vm.execute("""
            local points={}
            local function ground(_,x,y)
             points[#points+1]={x,y}
             return 0
            end
            local first=hover('grav_cycle',ground,2.4)
            local nextMap=hover('grav_cycle',ground,1.92)
            local a,_,gap,n=first.update(pawn,vec(0,0,95-7*1.25),zero,0,idle,0,.01)
            near(points[1][1],-109*1.25);near(points[1][2],-18*1.25)
            assert(n==6 and first.maxSpeed==nextMap.maxSpeed)
            near(a.Z,0);near(gap,95)
            nextMap.update(pawn,vec(0,0,88),zero,0,idle,0,.01)
            near(points[7][1],-109);near(points[7][2],-18)
            assert(not pcall(hover,'grav_cycle',ground,0))
        """)

    def test_slope_tilt_follows_heading_and_climb_rate(self):
        self.vm.execute("""
            dx,dy=.2,.1
            local at=vec(0,0,129)
            local a,r,d,n=tank.update(pawn,at,vec(500,0,100),0,idle,0,.1)
            assert(n==6 and r.Roll<r.Pitch and r.Pitch<0)
            near(a.Z,0);near(d,130)
            local b,t=cycle.update(pawn,vec(0,0,88),vec(0,500,0),90,idle,0,.1)
            assert(t.Roll<0 and t.Pitch>0 and b.Z>0)
            local c=tank.update(pawn,at,vec(-500,0,0),0,idle,.1,.1)
            assert(c.Z<0)
        """)

    def test_guard_one_pair_on_a_steep_face_follows_the_face(self):
        # FIX(vehicle-one-pair-slope) T3BackEndServer#1037
        self.vm.execute("""
            -- A face of 49 degrees under the front pair only; behind it the probe finds nothing (steeper than it takes).
            local k=math.tan(math.rad(49))
            local function face(owner,x,y,top,bottom)
             if x<50 then return end
             local z=k*x
             if z<bottom or z>top then return end
             local l=math.sqrt(1+k*k)
             return z,1/l,{X=-k/l,Y=0,Z=1/l}
            end
            local v=hover('grav_cycle',face,1.92)
            local tilt,gap,hits
            for i=1,40 do
             local _,r,d,n=v.update(pawn,vec(0,0,88),zero,0,idle,i*.025,.025)
             tilt,gap,hits=-r.Roll,d,n
            end
            assert(hits==2,'one pair on the ground: '..hits)
            -- As with two pairs on it: up the face, held to the steepest slope the hover takes (.60).
            assert(math.abs(tilt-math.deg(math.atan(.6)))<.05,'the hull follows the face: '..tilt)
        """)

    def test_partial_ledge_support_and_aircraft_exclusion(self):
        self.vm.execute("""
            local function edge(owner,x,y,top,bottom)
             if x<=0 then return plane(owner,x,y,top,bottom) end
            end
            local v=hover('grav_cycle',edge)
            local a,r,gap,hits=v.update(pawn,vec(0,0,72),zero,0,idle,0,.01)
            assert(hits==2)
            near(gap,95);near(a.Z,0);near(r.Roll,0);near(r.Pitch,0)
            assert(not pcall(hover,'scout_flier',plane))
        """)

    def test_probe_cadence_loss_of_contact_and_recovery(self):
        self.vm.execute("""
            local at=vec(0,0,120)
            local a=tank.update(pawn,at,zero,0,idle,0,.01)
            assert(a.Z>0 and scans==6)
            missing=true
            tank.update(pawn,at,zero,0,idle,.01,.01)
            assert(scans==6)
            local b,_,gap,hits=tank.update(pawn,at,zero,0,idle,.03,.01)
            assert(scans==12 and hits==0 and gap==nil and b.Z==-980)
            missing=false
            local c,_,d,n=tank.update(pawn,at,zero,0,idle,.06,.01)
            assert(n==6 and d>0 and c.Z>0)
            local high,_,_,count=tank.update(pawn,vec(0,0,500),zero,0,idle,.09,.01)
            assert(count==6 and high.Z==-980)
        """)

    def test_boost_over_rolling_hills_then_coast_to_rest(self):
        # Integrate the controller in isolation. Measure actual clearance at
        # rotated hull samples after motion, independent of estimated gap.
        self.vm.execute("""
            local function course(role,hz)
             local function height(x,y)
              return 260*math.sin(x*.00075)+95*math.sin(x*.00034+y*.0014)
             end
             local function ground(_,x,y,top,bottom)
              local z=height(x,y)
              if z>=bottom and z<=top then return z end
             end
             local rails=role=='assault_tank' and {{-363,345,2},{-21,303,1},{349,150,18}} or {{-109,18,23},{15,24,25},{96,6,7}}
             local mode=hover(role,ground)
             local p,v=vec(0,0,mode.clearance+60),vec(0,0,0)
             local delta=1/hz
             local mn,mx,missing,settle=math.huge,-math.huge,0,0
             for frame=1,hz*15 do
              local t=frame*delta
              local a,r,gap,hits=mode.update(pawn,p,v,0,{thrust=t<=10 and 1 or 0,boost=t>=2 and t<=8},t,delta)
              if hits<6 then missing=missing+1 end
              for _,axis in ipairs({'X','Y','Z'}) do
               v[axis]=v[axis]+a[axis]*delta
               p[axis]=p[axis]+v[axis]*delta
              end
              local l,b=math.rad(r.Roll),math.rad(r.Pitch)
              for _,rail in ipairs(rails) do
               for _,side in ipairs({rail[2],-rail[2]}) do
                local x,y,z=-side,rail[1],rail[3]
                local f=y*math.cos(l)+z*math.sin(l)
                local u=z*math.cos(l)-y*math.sin(l)
                local lateral=-x*math.cos(b)+u*math.sin(b)
                local up=x*math.sin(b)+u*math.cos(b)
                local clearance=p.Z+up-height(p.X+f,p.Y+lateral)
                mn,mx=math.min(mn,clearance),math.max(mx,clearance)
               end
              end
              if t>=14 then settle=math.max(settle,math.abs(v.Z)) end
             end
             return mn,mx,missing,settle,p.X/100
            end
            for _,role in ipairs({'assault_tank','grav_cycle'}) do
             local distance=nil
             for _,hz in ipairs({30,60,120}) do
              local low,high,misses,settle,travel=course(role,hz)
              assert(low>30 and high<320 and misses==0,'lost ground clearance')
              assert(travel>250 and settle<.15,'movement or settling failed')
              assert(not distance or math.abs(travel-distance)<1,'frame-dependent range')
              distance=travel
             end
            end
        """)

    def test_controls_steering_reverse_boost_and_class_handling(self):
        self.vm.execute("""
            assert(drive(tank,{}).armed)
            local slow=drive(tank,{W=true,D=true,SpaceBar=true})
            local fast=drive(cycle,{W=true,D=true,LeftControl=true})
            near(slow.heading,5.8);near(fast.heading,10.6)
            assert(slow.direction.Z==0 and fast.direction.Z==0)
            local a=tank.update(pawn,vec(0,0,129),zero,slow.heading,slow,0,.1)
            local b=cycle.update(pawn,vec(0,0,88),zero,fast.heading,fast,0,.1)
            assert(a.X>0 and a.Y>0 and b.X>a.X and b.Y>a.Y and b.Z==0)
            assert(drive(cycle,{A=true}).heading<0)
            for _,pair in ipairs({{tank,2415},{cycle,3910}}) do
             local v,speed=table.unpack(pair)
             local at,vel=vec(0,0,120),vec(0,speed,0)
             local function push(k)
              local cmd=drive(v,k,90)
              return v.update(pawn,at,vel,cmd.heading,cmd,.1,.1)
             end
             near(push({W=true}).Y,0)
             assert(push({W=true,LeftShift=true}).Y>0)
             local reverse=drive(v,{S=true,LeftShift=true})
             assert(reverse.thrust==-1 and not reverse.boost)
             local back=v.update(pawn,at,vec(0,50,0),0,reverse,.2,.1)
             assert(back.X<0 and back.Y<0)
             assert(drive(v,{W=true},0,false).thrust==0)
             assert(drive(v,{}).armed)
            end
        """)
