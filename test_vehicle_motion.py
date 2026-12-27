"""#1037 (backend), #258. Steady speed and contact, driven through Unreal's flying movement rules.

The real Starter driver submits its input to a small copy of UE 5.3's CharacterMovement flying step (CalcVelocity,
ApplyVelocityBraking). A second copy plays the host: it gets only the submitted acceleration, as ServerMove does.
"""
import math
from pathlib import Path
import re
import unittest

from lupa.lua54 import LuaRuntime

RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
FIXTURE = r"""
function FName(s) return s end
local function dot(a,b) return a.X*b.X+a.Y*b.Y+a.Z*b.Z end
local function len(a) return math.sqrt(dot(a,a)) end
function vec(x,y,z) return {X=x,Y=y,Z=z} end
function mul(a,k) return vec(a.X*k,a.Y*k,a.Z*k) end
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
 -- A test's own boxes (vehicle-ground-tilt-room): boxIn(delta) true puts one inside something.
 if boxIn and boxIn(delta) then return true,1,{t=0,normal=vec(0,0,1),inside=true} end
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
 now,keys,yaw,roll,pitch,mouse=0,{},0,0,0,vec(0,0,0)
 me={v=vec(0,0,0),at=at or vec(0,0,0)}
 limits(me,role)
 host={v=me.v,at=me.at};limits(host,role)
 me.MovementMode=5
 world={};function world:GetAddress()return self end
 local function object(t) t=t or {};function t:GetAddress()return self end;function t:GetWorld()return world end
  function t:HasAuthority()return false end;return t end
 pc=object();pawn=object();ps=object({r_TeamId=2})
 pc.Pawn,pc.PlayerState,pawn.PlayerState,pawn.Controller,pawn.CharacterMovement=pawn,ps,ps,pc,me
 function pc:IsLocalPlayerController()return true end
 function pc:IsInputKeyDown(k)return keys[k.KeyName]==true end
 function pc:GetInputAnalogKeyState()return 0 end
 function pc:SetControlRotation(r)yaw,roll,pitch=r.Yaw,r.Roll,r.Pitch end
 function pc:GetControlRotation()return {Pitch=0,Yaw=yaw,Roll=roll} end
 function pawn:K2_GetActorRotation()return {Yaw=yaw} end
 -- The rotation the host last replicated (vehicle-seat-heading-replicated): the hull's own, as nothing turns it here.
 pawn.ReplicatedMovement=setmetatable({},{__index=function(_,k) if k=='Rotation' then return {Pitch=0,Yaw=yaw,Roll=0} elseif k=='Location' then return me.at end end})
 function pawn:K2_GetActorLocation()return me.at end
 function pawn:GetVelocity()return me.v end
 function pawn:AddMovementInput(d)input=d end
 function me:StopMovementImmediately()self.v=vec(0,0,0) end
 local root=object();local actor=object({RootComponent=root})
 local body=object({RelativeRotation={Pitch=0,Yaw=-90,Roll=0}})
 function body:K2_SetRelativeRotation(r)self.RelativeRotation=r end
 local row={pawn=pawn,actor=actor,team=2,id=1,role=role,hull={body=body,boxes={{}}}}
 drivenRow=row  -- the held-player tests give its hull a box
 local ground=me.at.Z
 local env={valid=function(o)return type(o)=='table'end,scope=function()end,signature=function()end,
  report=function(s) if reports then reports[#reports+1]=s end end,
  host=false,rows={cm_per_unit=1.92},controlsFactory=controls,hoverFactory=hover,motion=motion,vehicle_key=vehicleKey,
  directory=directory,vehicle_rules=vehicleRules,
  flight=flight,flightFactory=rules and function(r) return flight.of(r,rules) end}
 -- The height of the ground, and its normal, as the real line gives them: nothing on a face with a normal Z below .65.
 local floor=function(_,x,y)
  if not groundHeight then return -0.0,1,vec(0,0,1) end
  local gx,gy=(groundHeight(x+1,y)-groundHeight(x-1,y))/2,(groundHeight(x,y+1)-groundHeight(x,y-1))/2
  local n=mul(vec(-gx,-gy,1),1/math.sqrt(1+gx*gx+gy*gy))
  if n.Z>=.65 then return groundHeight(x,y),n.Z,n end
 end
 -- driverView: the exit tests mark the hull a wreck through it (vehicle-exit-first).
 driverView={lookup=function()return row,root end}
 driver=driverFactory(env,world,driverView,floor,sweep,crowd,evict)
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
    def start(self, role, height, planes='', rules=None, before=''):
        vm = LuaRuntime(unpack_returned_tuples=True)
        names = {'controls': 'controls', 'hover': 'hover', 'driver': 'driverFactory', 'motion': 'motion', 'flight': 'flight'}
        for name, key in names.items():
            path = RUNTIME / f'vehicle_{name}.lua'
            if path.exists():
                vm.globals()[key] = vm.execute(path.read_text(encoding='utf-8'))
        station = (RUNTIME / 'vehicle_station.lua').read_text(encoding='utf-8')
        body = re.search(r'local m=pawn\.CharacterMovement\n(.*?)\n  end\n', station, re.S).group(1)
        body = body.replace('pawn.bUseControllerRotationYaw=true', '')
        vm.execute(FIXTURE)
        if before:
            vm.execute(before)
        vm.execute("function limits(m,role) local pawn,env={},{hoverFactory=hover,motion=motion,rows={cm_per_unit=1.92}}\n"
                   + body + "\nend")
        if rules:
            # As vehicle_runtime.lua hands the lobby's values to every hover.
            vm.execute(f"rules={rules};local real=hover;hover=function(a,b,c,d,e) return real(a,b,c,d,e,rules,flight) end")
        vm.execute(f"build('{role}',{{X=0,Y=0,Z={height}}});{planes}")
        if rules and "'full'" in rules:
            vm.execute(f"driver.told(1,(flight.of('{role}',rules) or hover('{role}',nil,1.92).drive).numbers.energy_pool)")
        vm.execute("run(.1,60)")
        return vm

    def test_guard_every_exit_key_leaves_every_vehicle_whatever_the_drive_and_ground(self):
        """FIX(vehicle-exit-first) T3FrontEndClient#856: the vehicle key hands back the exit on the frame it is pressed,
        for each vehicle, with the full drive off and on, over ground, over none and as a wreck. FIX(vehicle-key) #859:
        the player's own key (G by default, here also F); E, Home and BackSpace leave no more."""
        grounds = {'ground': '', 'none': 'groundHeight=function(x,y) return x*10 end',
                   'wreck': 'driverView.destroyed=function() return true end'}
        for role, height, _, _ in ROLES:
            for rules in (None, "{handling='full'}"):
                if rules and role == 'assault_tank':
                    continue  # the Beowulf has no full drive: with it on, it drives as with it off
                for ground, setup in grounds.items():
                    for chosen, key, leaves in ((None, 'G', True), ('F', 'F', True), ('F', 'G', False),
                                                (None, 'E', False), (None, 'Home', False), (None, 'BackSpace', False)):
                        with self.subTest(role=role, rules=rules, ground=ground, chosen=chosen, key=key):
                            vm = self.start(role, height, rules=rules,
                                            before=f"vehicleKey={chosen and repr(chosen) or 'nil'}")
                            vm.execute(f'{setup};run(1,60,{{W=true}});run(.1,60)')
                            got = vm.eval(f"(function() keys={{{key}=true}};now=now+1/60\n"
                                          "local ok,a,b=pcall(driver.tick,pc,now,true)\n"
                                          "return tostring(ok)..'|'..tostring(a)..'|'..tostring(b==pawn) end)()")
                            if leaves:
                                self.assertEqual(got, 'true|exit|true')
                            else:
                                self.assertNotIn('exit', got)

    def test_guard_the_vehicle_key_is_a_plain_key_the_drive_doesnt_use(self):
        """FIX(vehicle-key) #859: a name the drive reads, a mouse axis or button, or no key name at all is G."""
        vm = LuaRuntime()
        vm.execute('function FName(n) return n end')
        key = vm.execute((RUNTIME / 'vehicle_controls.lua').read_text('utf-8')).key
        for name, got in (('F', 'F'), ('Home', 'Home'), ('F9', 'F9'), ('ThumbMouseButton', 'ThumbMouseButton'),
                          ('W', 'G'), ('SpaceBar', 'G'), ('LeftShift', 'G'), ('LeftMouseButton', 'G'), ('MouseX', 'G'),
                          ('Escape', 'G'), ('', 'G'), ('F 9', 'G'), (None, 'G'), (7, 'G'), ('x' * 30, 'G')):
            with self.subTest(name=name):
                self.assertEqual(key(name), got)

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


class VehicleUphillTests(unittest.TestCase):
    """FIX(vehicle-uphill-drive) #1037: what each vehicle drives up, from its own game's numbers."""

    def climb(self, role, degrees, keys='{W=true,LeftShift=true}', start=150, rule='nil', seconds=10):
        """From level ground onto a face `start` cm ahead: metres up after that time, the most on the way, and m/s."""
        height = 95 if role == 'grav_cycle' else 130
        vm = VehicleMotionTests().start(role, height)
        vm.execute(f'''
            local plain=hover;hover=function(a,b,c) return plain(a,b,c,{rule}) end
            local t,foot=math.tan(math.rad({degrees})),{start}
            build('{role}',vec(0,0,{height}));run(.1,60)
            function groundHeight(x) return math.max(0,(x-foot)*t) end
            planes={{{{n=mul(vec(-t,0,1),1/math.sqrt(1+t*t)),d=(45-foot*t)/math.sqrt(1+t*t)}}}}
            for i=1,1500 do if me.at.X>=foot-5 then break end;run(1/50,50,{keys}) end
            entry,fall=math.sqrt(me.v.X^2+me.v.Y^2+me.v.Z^2),hover('{role}',nil,1.92).fall
            most=0;for i=1,{seconds}*50 do run(1/50,50,{keys});most=math.max(most,me.at.Z-{height}) end''')
        self.entry, self.fall = vm.eval('entry'), vm.eval('fall')
        return vm.eval(f'(me.at.Z-{height})/100'), vm.eval('most/100'), vm.eval('me.v.Z/100')

    def test_the_grav_cycle_climbs_until_its_level_push_no_longer_beats_its_weight(self):
        # atan(58.1/20.0) is 71 degrees. Its top speed up a face is where push, weight and speed limiter balance.
        ratio = (1040 * .0192) / (1100 / 18.17 * .96)
        for degrees in (30, 60, 66):
            for keys, top in (('{W=true}', 39.10), ('{W=true,LeftShift=true}', 58.65)):
                with self.subTest(degrees=degrees, top=top):
                    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
                    self.assertAlmostEqual(self.climb('grav_cycle', degrees, keys, seconds=15)[2],
                                           top * math.sqrt(c - ratio * s) * s, delta=.7)
        self.assertGreater(self.climb('grav_cycle', 66)[0], 100)
        self.assertLess(self.climb('grav_cycle', 66)[0], 160)
        for degrees in (73, 78):
            self.assertLess(self.climb('grav_cycle', degrees)[1], 5)

    def test_speed_carried_into_a_face_still_counts(self):
        end, most, _ = self.climb('grav_cycle', 73, start=9000)
        # FIX(vehicle-crease-slide) #855: up a face too steep to climb only the speed it carries turns upward, never the
        # drive, so it goes about 13 m up and comes back down: no higher than its speed where the face begins takes it
        # (v^2/2g, about 18 m; with the drive turned up the face as well it went 51 m, and stayed).
        self.assertGreater(most, 10)
        self.assertLess(most, self.entry ** 2 / (2 * self.fall) / 100)
        self.assertLess(end, most)  # and then it comes back down
        end, most, _ = self.climb('assault_tank', 60, start=9000)
        self.assertGreater(most, 5)
        self.assertLess(end, 2)

    def test_the_beowulf_gets_no_push_beyond_its_limit(self):
        self.assertGreater(self.climb('assault_tank', 44)[0], 80)
        for degrees in (47, 52, 66, 73, 78):
            with self.subTest(degrees=degrees):
                end, _, speed = self.climb('assault_tank', degrees)
                self.assertLess(end, 30)
                self.assertLess(speed, .1)

    def test_a_push_along_the_face_has_no_limit(self):
        # The numbers of T2's Wildcat and Beowulf: the push goes along the hull and beats the weight on any face.
        for role, rule in (('grav_cycle', '{push=30,gravity=20}'), ('assault_tank', '{push=50,gravity=20}')):
            for degrees in (66, 73, 78):
                with self.subTest(role=role, degrees=degrees):
                    self.assertGreater(self.climb(role, degrees, rule=rule)[0], 100)

    def test_driving_off_or_along_a_face_is_left_alone(self):
        vm = VehicleMotionTests().start('grav_cycle', 95)
        self.assertTrue(vm.execute('''
            local face=hover('grav_cycle').face
            local n,want=vec(-.9,0,math.sqrt(.19)),vec(500,300,-200)
            local v=vec(1000,0,0)
            return face({thrust=1,heading=180})(n,want,v)==want and face({thrust=-1,heading=0})(n,want,v)==want
               and face({thrust=1,heading=90})(n,want,v)==want and face({thrust=1,heading=0})(vec(-1,0,0),want,v)==want'''))


# The players a hull meets. The hull's one box is 200 x 100 x 80 cm round the hull's place, facing +X; a body is an upright
# capsule. crowd() and evict() stand in for vehicle_ground.lua's: a body is found where the box passes it along the path,
# and its room is the test's (false: none; a spot; nil: the check could not be confirmed).
PLAYERS = r"""
vehicleRules={crush_speed=20,crush_damage=10000,victim_health_raider=1200,victim_health_technician=1200}
players,reports={},{}
local function object(t) function t:GetAddress()return self end;function t:GetWorld()return world end;return t end
function player(x,y,team,room,extra)
 local b=object({at=vec(x,y,me.at.Z),team=team,room=room,bInitialized=true,health=900,most=900,
  PlayerState=object({}),BasedMovement={},RootComponent=object({})})
 b.CapsuleComponent=object({})
 function b.CapsuleComponent:GetScaledCapsuleRadius()return 40 end
 function b.CapsuleComponent:GetScaledCapsuleHalfHeight()return 90 end
 function b.RootComponent:GetAttachParent()return b.parent end
 function b:K2_GetActorLocation()return self.at end
 function b:GetActorEnableCollision()return true end
 function b:GetHealth()return self.health end
 function b:GetHealthMax()return self.most end
 function b:GetTeamId()return self.team end
 function b:GetClass()return {GetFullName=function()return 'X /Game/P.BP_TopazCharacter_Medium_C' end} end
 for k,v in pairs(extra or {}) do b[k]=v end
 players[#players+1]=b
 return b
end
function crowd(car,boxes,path)
 local x,y,dx=me.at.X,me.at.Y,-path.X
 local found={}
 for _,b in ipairs(players) do
  if b.at.X-40<=x+math.max(dx,0)+100 and b.at.X+40>=x+math.min(dx,0)-100 and math.abs(b.at.Y-y)<=90 then
   found[#found+1]=b
  end
 end
 return found
end
function evict(car,body,boxes,taken) return body.room end
function reach() return me.at.X+100 end
"""
BOX = ("local c={};function c:GetAddress()return self end;function c:GetWorld()return world end;"
       "function c:K2_GetComponentLocation()return me.at end;"
       "function c:K2_GetComponentRotation()return {Pitch=0,Yaw=0,Roll=0} end;"
       "drivenRow.hull.boxes={{component=c,extent=vec(100,50,40)}}")


class HeldPlayerTests(unittest.TestCase):
    """FIX(vehicle-held-prediction) #1044: the Starter stops where the host holds the hull at a player."""

    def drive(self, body, seconds=3, rules=None, hz=60, setup='', hover=None, keys='{W=true}', jitter='nil', warm=2):
        vm = VehicleMotionTests.start(self, 'grav_cycle', 95, BOX + ';' + setup, rules=hover,
                                      before=f"directory=[[{RUNTIME.as_posix()}/]];" + PLAYERS
                                      + (f';vehicleRules={rules}' if rules else ''))
        vm.execute(f'run({warm},{hz},{keys});' + body + f';far=-math.huge;for i=1,{int(seconds * hz)} do '
                   f'run(1/{hz},{hz},{keys},{jitter});far=math.max(far,reach()-(target.at.X-40)) end')
        return vm

    def ahead(self, team, room, extra='nil', **kw):
        return self.drive(f'target=player(me.at.X+100+40+flat()*.5,0,{team},{room},{extra})', **kw)

    def test_guard_a_teammate_with_no_room_stops_the_hull_before_it(self):
        for hz in (30, 60, 144):
            with self.subTest(hz=hz):
                vm = self.ahead(2, 'false', hz=hz)
                self.assertLessEqual(vm.eval('far'), 0)  # never inside the player, also as the host replays it
                self.assertLessEqual(vm.eval('host.at.X+100-(target.at.X-40)'), 0)
                self.assertLess(vm.eval('flat()'), 60)

    def test_guard_an_enemy_the_crush_kills_is_driven_through(self):
        vm = self.ahead(1, 'false')
        self.assertGreater(vm.eval('me.at.X-target.at.X'), 1000)

    def test_guard_a_crush_near_the_edge_is_guessed_to_hold(self):
        # 900 of 900 health, Medium: the least TA health of its armor is 1200, so a crush of 1260 is 1.05 times it.
        for damage, holds in ((1260, True), (1500, False)):
            with self.subTest(damage=damage):
                vm = self.ahead(1, 'false', rules=f'{{crush_speed=20,crush_damage={damage},victim_health_raider=1200,'
                                                   'victim_health_technician=1200}')
                self.assertEqual(vm.eval('far') <= 0, holds)

    def test_a_player_with_room_or_slow_enough_to_hold_follows_the_host(self):
        vm = self.ahead(2, '{X=0,Y=500,Z=0}')
        self.assertGreater(vm.eval('me.at.X-target.at.X'), 1000)  # the host puts them aside
        vm = self.ahead(1, 'false', rules='{crush_speed=100000,crush_damage=10000,victim_health_raider=1200}')
        self.assertLessEqual(vm.eval('far'), 0)  # below crush speed: held

    def test_guard_an_unconfirmed_check_holds_and_is_reported_once(self):
        vm = self.ahead(1, 'nil')
        self.assertLessEqual(vm.eval('far'), 0)
        sent = [vm.eval(f'reports[{i}]') for i in range(1, vm.eval('#reports') + 1)]
        self.assertEqual(sent.count('VEHICLE_HOLD_UNKNOWN|1'), 1)
        self.assertEqual(sent.count('VEHICLE_DRIVER|held|1'), 1)

    def test_guard_the_pilots_own_body_and_the_crew_never_hold(self):
        seat = ('{parent={GetAddress=function(c)return c end,GetAttachParent=function()return nil end,'
                'GetOwner=function()return drivenRow.actor end}}')
        for extra in ('{PlayerState=ps}', seat):
            with self.subTest(extra=extra):
                vm = self.ahead(2, 'false', extra=extra)
                self.assertGreater(vm.eval('me.at.X-target.at.X'), 1000)

    def test_guard_a_held_player_alongside_takes_no_speed(self):
        vm = self.drive('target=player(me.at.X+300,88,2,false)')
        self.assertAlmostEqual(vm.eval('flat()'), 3910, delta=3910 * .03)
        self.assertGreater(vm.eval('me.at.X-target.at.X'), 1000)

    def test_guard_the_turn_waits_while_a_player_holds_the_hull(self):
        vm = self.ahead(2, 'false')
        vm.execute('before=yaw;run(.5,60,{W=true,A=true})')
        self.assertEqual(vm.eval('yaw'), vm.eval('before'))
        vm.execute('players={};run(.5,60,{W=true,A=true})')
        self.assertNotEqual(vm.eval('yaw'), vm.eval('before'))

    def test_guard_a_slide_off_a_held_player_never_enters_a_wall(self):
        # A player at the front corner turns the move into a slide to the right, where a wall stands 5 cm away.
        vm = self.drive('target=player(me.at.X+100+20+flat()*.5,80,2,false);planes={{n={X=0,Y=1,Z=0},d=me.at.Y-5}}')
        self.assertLessEqual(vm.eval('deepest'), 0)
        self.assertLessEqual(vm.eval('far'), 0)

    def test_guard_nothing_owed_drives_into_a_held_player(self):
        for hz, jitter in ((30, '.4'), (60, '.4'), (144, '.4')):
            with self.subTest(hz=hz):
                vm = self.ahead(2, 'false', hz=hz, jitter=jitter)
                self.assertLessEqual(vm.eval('far'), 0)

    def test_guard_a_hold_neither_ends_nor_keeps_a_boost(self):
        # The boost lasts about 1.5 s in this world, so the player stands close and the hold is short.
        vm = self.drive('target=player(me.at.X+100+40+flat()*.15,0,2,false)', seconds=.5, warm=.4,
                        hover="{handling='full'}", keys='{W=true,LeftShift=true}')
        self.assertLessEqual(vm.eval('far'), 0)
        self.assertLess(vm.eval('flat()'), 60)
        self.assertGreater(vm.eval('roll'), 1)  # still boosting while the key is down
        vm.execute('run(.25,60,{W=true})')
        self.assertLessEqual(vm.eval('roll'), 1)  # released: the stop at the player does not keep it going

    def test_without_the_hold_rules_the_driver_drives_as_before(self):
        vm = VehicleMotionTests.start(self, 'grav_cycle', 95, BOX,
                                      before="directory=[[/nowhere/]];" + PLAYERS)
        vm.execute('run(2,60,{W=true});target=player(me.at.X+600,0,2,false);run(2,60,{W=true})')
        self.assertGreater(vm.eval('me.at.X-target.at.X'), 1000)


if __name__ == '__main__':
    unittest.main()
