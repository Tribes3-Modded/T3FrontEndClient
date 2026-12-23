"""#1037 (backend), #258. Steady speed and contact, driven through Unreal's flying movement rules.

The real Starter driver submits its input to a small copy of UE 5.3's CharacterMovement flying step (CalcVelocity,
ApplyVelocityBraking). A second copy plays the host: it gets only the submitted acceleration, as ServerMove does.
"""
from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime

RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
FIXTURE = r"""
function FName(s) return s end
local function dot(a,b) return a.X*b.X+a.Y*b.Y+a.Z*b.Z end
local function len(a) return math.sqrt(dot(a,a)) end
local function vec(x,y,z) return {X=x,Y=y,Z=z} end
local function mul(a,k) return vec(a.X*k,a.Y*k,a.Z*k) end
local function plus(a,b,k) return vec(a.X+b.X*k,a.Y+b.Y*k,a.Z+b.Z*k) end
local function round(n) return math.floor(n*10+.5)/10 end
-- UCharacterMovementComponent::PhysFlying with FluidFriction 0.3, no swept capsule (its collision is off on a craft).
function native(m,input,dt)
 local n=len(input);if n>1 then input=mul(input,1/n) end
 local a=mul(input,m.MaxAcceleration)
 a=vec(round(a.X),round(a.Y),round(a.Z))
 local F,v=.15,m.v
 local cap=m.MaxFlySpeed*math.min(1,len(a)/m.MaxAcceleration)
 local zero,over=len(a)==0,len(v)>cap*1.01
 if zero or over then
  local old,left=v,dt
  local f,b=F*(m.BrakingFrictionFactor or 2),m.BrakingDecelerationFlying
  if f>0 or b>0 then
   while left>=1e-6 do
    local s=(left>1/33 and f>0) and math.min(1/33,left*.5) or left
    left=left-s
    local z=len(v);local back=(b>0 and z>0) and mul(v,-b/z) or vec(0,0,0)
    v=plus(plus(v,v,-f*s),back,s)
    if dot(v,old)<=0 then v=vec(0,0,0);break end
   end
   if len(v)<=.01 or (b>0 and len(v)<=10) then v=vec(0,0,0) end
   if over and len(v)<cap and dot(a,old)>0 then v=mul(old,cap/len(old)) end
  end
 else
  v=plus(v,plus(v,a,-len(v)/len(a)),-math.min(dt*F,1))
 end
 v=mul(v,1-math.min(F*dt,1))
 if not zero then
  local most=len(v)>cap*1.01 and len(v) or cap
  v=plus(v,a,dt)
  if len(v)>most then v=mul(v,most/len(v)) end
 end
 m.v=v
 m.at=plus(m.at,v,dt)
end
-- Solid half spaces {n=outward normal,d=offset}. The hull is a point: boxes are the sweep's own tests.
planes={}
local function sweep(_,_,_,delta)
 local at=me.at
 local best
 for _,p in ipairs(planes) do
  local h,s=dot(at,p.n)-p.d,dot(delta,p.n)
  if h<0 then best={t=0,normal=p.n,inside=true}
  elseif s<0 and h+s<=0 and (not best or h/-s<best.t) then best={t=h/-s,normal=p.n} end
 end
 if best then return true,1,best end
 return false
end
function build(role,at)
 now,keys,yaw=0,{},0
 me={v=vec(0,0,0),at=at or vec(0,0,0)}
 limits(me,role)
 host={v=me.v,at=me.at};limits(host,role)
 me.MovementMode=5
 local world={};function world:GetAddress()return self end
 local function object(t) t=t or {};function t:GetAddress()return self end;function t:GetWorld()return world end
  function t:HasAuthority()return false end;return t end
 pc=object();pawn=object();ps=object({r_TeamId=2})
 pc.Pawn,pc.PlayerState,pawn.PlayerState,pawn.Controller,pawn.CharacterMovement=pawn,ps,ps,pc,me
 function pc:IsLocalPlayerController()return true end
 function pc:IsInputKeyDown(k)return keys[k.KeyName]==true end
 function pc:GetInputAnalogKeyState()return 0 end
 function pc:SetControlRotation(r)yaw=r.Yaw end
 function pawn:K2_GetActorRotation()return {Yaw=yaw} end
 function pawn:K2_GetActorLocation()return me.at end
 function pawn:GetVelocity()return me.v end
 function pawn:AddMovementInput(d)input=d end
 function me:StopMovementImmediately()self.v=vec(0,0,0) end
 local root=object();local actor=object({RootComponent=root})
 local body=object({RelativeRotation={Pitch=0,Yaw=-90,Roll=0}})
 function body:K2_SetRelativeRotation(r)self.RelativeRotation=r end
 local row={pawn=pawn,actor=actor,team=2,id=1,role=role,hull={body=body,boxes={{}}}}
 local ground=me.at.Z
 local env={valid=function(o)return type(o)=='table'end,scope=function()end,signature=function()end,report=function()end,
  host=false,rows={cm_per_unit=1.92},controlsFactory=controls,hoverFactory=hover,motion=motion}
 local floor=function(_,x,y) return groundHeight and groundHeight(x,y) or -0.0 end
 driver=driverFactory(env,world,{lookup=function()return row,root end},floor,sweep)
end
apart=0
function run(seconds,hz,pressed,jitter)
 keys=pressed or {}
 for i=1,math.floor(seconds*hz+.5) do
  local dt=1/hz
  if jitter then dt=dt*(1+jitter*((i%3)-1)) end
  now=now+1/hz
  input=vec(0,0,0)
  driver.tick(pc,now,true)
  native(me,input,dt)
  native(host,input,dt)
  apart=math.max(apart,len(plus(me.at,host.at,-1)))
  for _,p in ipairs(planes) do deepest=math.max(deepest or -math.huge,p.d-dot(me.at,p.n)) end
 end
end
function flat() return math.sqrt(me.v.X^2+me.v.Y^2) end
"""
# role, clearance the hull rides at, speed the controller asks for
ROLES = (('grav_cycle', 95, 3910, 5865), ('assault_tank', 130, 2415, 3450), ('scout_flier', 2000, 5980, 9430))


class VehicleMotionTests(unittest.TestCase):
    def start(self, role, height, planes=''):
        vm = LuaRuntime(unpack_returned_tuples=True)
        names = {'controls': 'controls', 'hover': 'hover', 'driver': 'driverFactory', 'motion': 'motion'}
        for name, key in names.items():
            path = RUNTIME / f'vehicle_{name}.lua'
            if path.exists():
                vm.globals()[key] = vm.execute(path.read_text(encoding='utf-8'))
        station = (RUNTIME / 'vehicle_station.lua').read_text(encoding='utf-8')
        body = re.search(r'local m=pawn\.CharacterMovement\n(.*?)\n  end\n', station, re.S).group(1)
        body = body.replace('pawn.bUseControllerRotationYaw=true', '')
        vm.execute(FIXTURE)
        vm.execute("function limits(m,role) local pawn,env={},{hoverFactory=hover,motion=motion,rows={cm_per_unit=1.92}}\n"
                   + body + "\nend")
        vm.execute(f"build('{role}',{{X=0,Y=0,Z={height}}});{planes};run(.1,60)")
        return vm

    def test_top_speed_is_the_speed_asked_for_at_every_frame_rate(self):
        for role, height, speed, boost in ROLES:
            for hz in (30, 60, 144):
                for keys, target in (('{W=true}', speed), ('{W=true,LeftShift=true}', boost)):
                    with self.subTest(role=role, hz=hz, target=target):
                        vm = self.start(role, height)
                        vm.execute(f'run(12,{hz},{keys})')
                        self.assertAlmostEqual(vm.eval('flat()'), target, delta=target * .02)

    def test_releasing_thrust_in_the_shrike_coasts(self):
        vm = self.start('scout_flier', 2000)
        vm.execute('run(12,60,{W=true})')
        before = vm.eval('flat()')
        vm.execute('run(1,60)')
        self.assertAlmostEqual(vm.eval('flat()') / before, .878, delta=.02)  # exp(-0.13), the coast the controller asks for

    def test_a_glancing_wall_keeps_the_speed_along_it(self):
        # 20 degrees off the direction of travel
        wall = 'planes={{n={X=-.342,Y=.9397,Z=0},d=-2500}}'
        for role, height, speed, _ in ROLES:
            for jitter in ('nil', '.4'):
                with self.subTest(role=role, jitter=jitter):
                    vm = self.start(role, height)
                    vm.execute('run(8,60,{W=true})')
                    vm.execute(wall.replace('-2500', '-.342*(me.at.X+flat()*.25)+.9397*me.at.Y'))
                    before = vm.eval('flat()')
                    vm.execute(f'low=math.huge;for i=1,30 do run(1/60,60,{{W=true}},{jitter});low=math.min(low,flat()) end')
                    self.assertGreater(vm.eval('low'), before * .85)
                    self.assertLessEqual(vm.eval('deepest'), 0)

    def test_a_wall_ahead_stops_the_vehicle_without_entering_it(self):
        for role, height, _, _ in ROLES:
            with self.subTest(role=role):
                vm = self.start(role, height)
                vm.execute('run(8,60,{W=true});planes={{n={X=-1,Y=0,Z=0},d=-me.at.X-flat()*.25}};run(2,60,{W=true},.4)')
                self.assertLess(vm.eval('flat()'), 60)
                self.assertLessEqual(vm.eval('deepest'), 0)
                vm.execute('run(1,60,{});run(1,60,{S=true})')
                self.assertGreater(vm.eval('-me.v.X'), 100)

    def test_scraping_a_slope_keeps_moving(self):
        vm = self.start('scout_flier', 2000)
        # 15 degree slope rising ahead
        vm.execute('run(8,60,{W=true});planes={{n={X=-.2588,Y=0,Z=.9659},d=-.2588*(me.at.X+flat()*.25)+.9659*me.at.Z}}')
        before = vm.eval('flat()')
        vm.execute('run(.5,60,{W=true})')
        self.assertGreater(vm.eval('flat()'), before * .8)
        self.assertGreater(vm.eval('me.v.Z'), 0)
        self.assertLessEqual(vm.eval('deepest'), 0)

    def test_a_corner_of_two_walls_holds(self):
        vm = self.start('scout_flier', 2000)
        vm.execute('''run(8,60,{W=true})
            planes={{n={X=-.6,Y=.8,Z=0},d=-.6*(me.at.X+flat()*.25)+.8*me.at.Y},{n={X=-.6,Y=-.8,Z=0},d=-.6*(me.at.X+flat()*.25)-.8*me.at.Y}}
            run(2,60,{W=true},.4)''')
        self.assertLess(vm.eval('flat()'), 60)
        self.assertLessEqual(vm.eval('deepest'), 0)

    def test_the_host_replays_a_contact_without_a_correction(self):
        # UE corrects a client that is more than sqrt(3) cm from the host's own replay (BaseGame.ini).
        for role, height, _, _ in ROLES:
            with self.subTest(role=role):
                vm = self.start(role, height)
                vm.execute('run(8,60,{W=true});apart=0;planes={{n={X=-1,Y=0,Z=0},d=-me.at.X-flat()*.25}};run(1,60,{W=true})')
                self.assertLess(vm.eval('apart'), 3 ** .5)


    def test_a_crest_and_a_dip_keep_the_speed(self):
        # A 6 m rise and fall every 120 m, which the hover follows without touching the ground.
        for role, height, speed, _ in ROLES[:2]:
            with self.subTest(role=role):
                vm = self.start(role, height)
                vm.execute('run(6,60,{W=true});local x0=me.at.X;'
                           'function groundHeight(x) return x<x0 and 0 or 300*(1-math.cos((x-x0)*math.pi/6000)) end;'
                           'low,apart=math.huge,0;for i=1,480 do run(1/60,60,{W=true});low=math.min(low,flat()) end')
                self.assertGreater(vm.eval('low'), speed * .85)
                self.assertLess(vm.eval('flat()'), speed * 1.05)
                self.assertLess(vm.eval('apart'), 3 ** .5)

    def test_no_control_takes_a_vehicle_past_its_top_speed(self):
        for keys in ('{LeftControl=true}', '{W=true,LeftShift=true,LeftControl=true}', '{SpaceBar=true}'):
            for mouse in (3, -3):
                with self.subTest(keys=keys, mouse=mouse):
                    vm = self.start('scout_flier', 200000)
                    vm.execute("function pc:GetInputAnalogKeyState(k) return k.KeyName=='MouseY' and my or 0 end;most=0;"
                               f"my={mouse};for i=1,20 do run(1,60,{keys});"
                               "most=math.max(most,math.sqrt(me.v.X^2+me.v.Y^2+me.v.Z^2)) end")
                    self.assertLess(vm.eval('most'), 9430 * 1.01)
        for role, height, _, boost in ROLES[:2]:
            with self.subTest(role=role):
                vm = self.start(role, 100000)
                vm.execute('run(12,60,{W=true,LeftShift=true})')
                self.assertLess(vm.eval('math.sqrt(me.v.X^2+me.v.Z^2)'), (boost + 1800) * 1.01)


if __name__ == '__main__':
    unittest.main()
