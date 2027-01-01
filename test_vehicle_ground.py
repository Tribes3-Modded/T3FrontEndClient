"""Synthetic world queries for boarding, egress, hull sweeps and mounted shots."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaError, LuaRuntime


GROUND = (Path(__file__).resolve().parent / 'runtime-fixes/vehicle_ground.lua').read_text('utf-8')
FIXTURE = """
function vec(x,y,z) return {X=x,Y=y,Z=z} end
function rot(yaw,pitch,roll) return {Yaw=yaw or 0,Pitch=pitch or 0,Roll=roll or 0} end
function object(fields)
 local o=fields or {}
 function o:GetAddress() return self end
 function o:GetWorld() return self.world or world end
 function o:HasAuthority() return not self.client end
 function o:GetOwner() return self.owner end
 function o:GetCollisionEnabled() return self.mode or 1 end
 function o:GetActorEnableCollision() return not self.disabled end
 function o:GetCollisionObjectType() return self.channel or 2 end
 function o:GetCollisionResponseToChannel(c)
  assert(c==(self.camera and 4 or self.shot and 1 or 2))
  return self.response or 2
 end
 function o:GetFullName() return 'Test object' end
 function o:K2_GetActorLocation() return self.at end
 function o:K2_GetActorRotation() return rot(self.yaw) end
 function o:K2_GetComponentLocation() return self.at end
 function o:K2_GetComponentRotation() return self.rot end
 return o
end
world,sys=object(),object()
car=object{at=vec(0,0,200)}
car.CapsuleComponent=object{owner=car}
rider=object{at=vec(0,370,200),bInitialized=true,health=100}
function rider:GetHealth() return self.health end
cap=object{owner=rider,radius=55,half=110}
function cap:GetScaledCapsuleRadius() return self.radius end
function cap:GetScaledCapsuleHalfHeight() return self.half end
rider.RootComponent,rider.CapsuleComponent=cap,cap
function shape(at,extent,rotation,bone)
 return {component=object{owner=car,at=at,rot=rotation or rot()},extent=extent,bone=bone}
end
boxes={shape(vec(0,0,250),vec(465,280,120),nil,'Driver')}
wall,door,other,trigger=object{channel=0},object{channel=1},object(),object{response=1}
queries,logs,removed={}, {},0
local hooks={}
function RegisterHook(name,pre,post)
 hooks[name:match(':(.*)$')]=post
 return 1,2
end
function UnregisterHook(name,pre,post)
 assert(pre==1 and post==2);removed=removed+1
 hooks[name:match(':(.*)$')]=nil
end
function sys:BoxTraceMultiForObjects(p,a,b,e,r,types,complex,ignore,debug,out,skip)
 assert(self==sys and (p==rider or p==car) and skip and complex and debug==0)
 if #ignore==1 and table.concat(types,',')=='2' then
  -- The crowd query: only bodies, from the hull's own boxes.
  assert(p==car and ignore[1]==car)
 elseif #ignore==1 then
  assert(p==car and ignore[1]==car and table.concat(types,',')=='0,1')
  assert(e.X==14 and e.Y==14 and e.Z==14 and r.Yaw==0 and r.Roll==0 and r.Pitch==0)
 else
  assert(#ignore==2 and ignore[1]==p and ignore[2]==car)
  assert(table.concat(types,',')=='0,1,2')
 end
 if p==rider then assert(r.Pitch==0 and r.Yaw==0 and r.Roll==0) end
 local q={start=a,finish=b,size=e,rotation=r,ignore={table.unpack(ignore)}}
 queries[#queries+1]=q
 local rows={}
 -- An object query returns only objects of the requested types.
 for _,c in ipairs(responses and responses(q,#queries) or {}) do
  for _,t in ipairs(types) do if (c.channel or 2)==t then rows[#rows+1]=c;break end end
 end
 local active=true
 local function ref(v) return {get=function()assert(active);return v end} end
 local hits={}
 function hits:GetArrayNum()return #rows end
 function hits:ForEach(fn)
  for i,c in ipairs(rows) do
   if not truncated then fn(i,ref({Component={Get=function()return c end},Time=c.time,Normal=c.normal,bStartPenetrating=c.inside})) end
  end
 end
 local found=#rows>0
 local function fire()
  hooks.BoxTraceMultiForObjects(ref(sys),ref(found),ref(p),nil,nil,nil,nil,nil,nil,nil,nil,ref(hits))
 end
 if not silent then fire() end
 if duplicate then fire() end
 active=false
 if mismatch then return not found end
 return found
end
-- vehicle-board-slope-path: the boarding path is the player's own capsule. size is its bounding box, for responses
-- written for box queries; q.capsule marks it.
function sys:CapsuleTraceMultiForObjects(p,a,b,radius,half,types,complex,ignore,debug,out,skip)
 assert(self==sys and p==rider and skip and complex and debug==0)
 assert(#ignore==2 and ignore[1]==p and ignore[2]==car and table.concat(types,',')=='0,1,2')
 local q={start=a,finish=b,radius=radius,half=half,capsule=true,size={X=radius,Y=radius,Z=half},rotation=rot(),
          ignore={table.unpack(ignore)}}
 queries[#queries+1]=q
 -- One call that throws, or whose result never reaches the hook (unconfirmed).
 if capsuleFails then capsuleFails=false;error('capsule call failed') end
 local quiet=capsuleSilent;capsuleSilent=false
 local rows={}
 for _,c in ipairs(responses and responses(q,#queries) or {}) do
  for _,t in ipairs(types) do if (c.channel or 2)==t then rows[#rows+1]=c;break end end
 end
 local active=true
 local function ref(v) return {get=function()assert(active);return v end} end
 local hits={}
 function hits:GetArrayNum()return #rows end
 function hits:ForEach(fn)
  for i,c in ipairs(rows) do
   if not truncated then fn(i,ref({Component={Get=function()return c end},Time=c.time,Normal=c.normal,bStartPenetrating=c.inside})) end
  end
 end
 local found=#rows>0
 local function fire()
  assert(hooks.CapsuleTraceMultiForObjects,'capsule trace not hooked')
  hooks.CapsuleTraceMultiForObjects(ref(sys),ref(found),ref(p),nil,nil,nil,nil,nil,nil,nil,nil,ref(hits))
 end
 if not silent and not quiet then fire() end
 if duplicate then fire() end
 active=false
 if mismatch then return not found end
 return found
end
function sys:LineTraceMultiForObjects(p,a,b,types,complex,ignore,debug,out,skip)
 -- vehicle-board-slope-path: the boarding line to the seat runs from the player (seat=true).
 local seat=p==rider
 assert(self==sys and (p==car or seat) and skip and complex and debug==0)
 local shooting=false
 if seat then
  assert(#ignore>=2 and ignore[1]==rider and ignore[2]==car and table.concat(types,',')=='0,1,2')
 else
  assert(#ignore==(expectedIgnores or 1) and ignore[1]==car)
  shooting=#types>1
  if shooting then assert(table.concat(types,',')=='0,1,2,3,4,5')
  else assert(#types==1 and types[1]==0) end
 end
 local q={start=a,finish=b,seat=seat,ignore={table.unpack(ignore)}}
 queries[#queries+1]=q
 local rows=responses and responses(q,#queries) or {}
 if seat then
  -- A response may be a component or a hit; only the requested types, never an ignored actor's.
  local kept={}
  for _,h in ipairs(rows) do
   if not h.component then h={component=h} end
   local skip=false
   for _,x in ipairs(ignore) do if h.component.owner==x then skip=true end end
   local typed=false
   for _,t in ipairs(types) do if (h.component.channel or 2)==t then typed=true end end
   if typed and not skip then kept[#kept+1]=h end
  end
  rows=kept
 end
 local active=true
 local function ref(v) return {get=function()assert(active);return v end} end
 local hits={}
 function hits:GetArrayNum()return #rows end
 function hits:ForEach(fn)
  for i,h in ipairs(rows) do
   if h.component then h.component.shot=shooting end
   local function borrowed(t)
    if t then return setmetatable({},{__index=function(_,k)assert(active);return t[k] end}) end
   end
   if not truncated then fn(i,ref(borrowed({
    Component={Get=function()assert(active);return h.component end},
    ImpactPoint=borrowed(h.point),ImpactNormal=borrowed(h.normal),
    bBlockingHit=not h.weak,bStartPenetrating=h.inside or false}))) end
  end
 end
 local found=#rows>0
 local function fire()
  hooks.LineTraceMultiForObjects(ref(sys),not noReturn and ref(found) or nil,
    ref(wrongCaller or p),nil,nil,nil,nil,nil,nil,ref(hits))
 end
 if not silent then fire() end
 if duplicate then fire() end
 active=false
 if afterHook then afterHook() end
 if mismatch then return not found end
 return found
end
ctx={world=world,sys=sys,valid=function(o)return o and not o.invalid end,
 scope=function()assert(not expired)end,signature=function()end,report=function(s)logs[#logs+1]=s end}
floor,close,sweep,access,cast,probe,crowd=factory(ctx)
-- vehicle-board-seat-line: boarding is to a seat (the driver's unless named; false: none named).
function board(seat)
 if seat==nil then seat='Driver' elseif seat==false then seat=nil end
 return access(car,rider,boxes,true,nil,seat)
end
function exit(destroyed) return access(car,rider,boxes,false,destroyed) end
function near(a,b)assert(math.abs(a-b)<.0001,tostring(a)..' differs from '..tostring(b))end
function arm()
 car.RootComponent=car.CapsuleComponent
 car.RootComponent.mode=0
end
function shot()return cast(car,car.at,vec(1000,0,200))end
function at(c,x)return {component=c,point=vec(x,0,200)}end
"""


class VehicleGroundTests(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime()
        self.lua.globals().factory = self.lua.execute(GROUND)
        self.lua.execute(FIXTURE)

    def test_guard_splash_ignores_only_supplied_field_actors(self):
        self.lua.execute("""
            arm()
            local field=object()
            local box=object{owner=field}
            responses=function(q)
             if q.ignore[2] then
              assert(q.ignore[2]==field)
              return {at(wall,200)}
             end
             return {at(box,100),at(wall,200)}
            end
            local hit,c=shot()
            assert(hit and c==box)
            expectedIgnores=2
            hit,c=cast(car,car.at,vec(1000,0,200),nil,{field})
            assert(hit and c==wall)
            expectedIgnores=1
            hit,c=shot()
            assert(hit and c==box)
        """)

    def test_guard_a_clear_blast_can_cross_two_fields_without_changing_shots(self):
        self.lua.execute("""
            arm()
            local first,second=object(),object()
            local box=object{owner=first}
            responses=function(q)
             if q.ignore[2]==first and q.ignore[3]==second then return {} end
             return {at(box,100)}
            end
            expectedIgnores=3
            assert(cast(car,car.at,vec(1000,0,200),nil,{first,second})==false)
            expectedIgnores=1
            assert(shot()==true)
        """)

    def test_splash_guards_require_the_exclusions(self):
        line = 'if splashFields then for _,field in ipairs(splashFields)'
        self.assertEqual(GROUND.count(line), 1)
        for guard in (self.test_guard_splash_ignores_only_supplied_field_actors,
                      self.test_guard_a_clear_blast_can_cross_two_fields_without_changing_shots):
            with self.subTest(guard=guard.__name__):
                self.lua = LuaRuntime()
                self.lua.globals().factory = self.lua.execute(GROUND.replace(line, 'if false then for _,field in ipairs(splashFields)'))
                self.lua.execute(FIXTURE)
                with self.assertRaises(LuaError):
                    guard()

    def test_guard_tied_shot_requires_one_hull_and_one_blocker(self):
        # FIX(vehicle-shot-hull-seam) T3BackEndServer#1380
        # Depends on: the host checking both components against one live hull ticket.
        self.lua.execute("""
            arm()
            local bike=object()
            local root,seat,other=object{owner=bike},object{owner=bike},object{owner=bike}
            local function pair(a,b)
             return (a==root and b==seat) or (a==seat and b==root)
            end
            local function run(rows,want,check)
             responses=function() return rows end
             local blocked,c,p=cast(car,car.at,vec(1000,0,200),check)
             assert(blocked and c==want,'wrong component at the first contact')
             near(p.X,100)
            end
            local function weak(c,x) local h=at(c,x);h.weak=true;return h end
            run({at(root,100),at(seat,100.05)},root,pair)
            run({at(seat,100),at(root,100.05)},seat,pair)
            run({weak(root,100),at(seat,100.05)},seat,pair)
            run({at(root,100),weak(seat,100.05)},root,pair)
            run({weak(root,100),weak(seat,100.05)},nil,pair)
            run({at(root,100),at(seat,100.05)},nil,nil)
            run({at(root,100),at(other,100.05)},nil,pair)
            run({at(root,100),at(seat,100.01),at(wall,100.02)},nil,pair)
            run({at(root,100),at(wall,100.01),at(seat,100.02)},nil,pair)
            run({at(wall,100),at(root,100.01),at(seat,100.02)},nil,pair)
            run({at(root,100),at(seat,100.01),at(wall,100.2)},root,pair)
            local inside=at(seat,100);inside.inside=true
            run({at(root,100),inside},nil,pair)
            run({inside,at(root,100)},nil,pair)
            run({at(root,100),at(nil,100.03),at(seat,100.04)},nil,pair)
            close()
        """)

    def test_local_camera_uses_closest_solid_and_leaves_hull_queries_alone(self):
        self.lua.execute("""
            assert(probe==nil);close()
            ctx.replica=true
            floor,close,sweep,access,cast,probe=factory(ctx)
            local function look()return probe(car,car.at,vec(-600,0,400))end
            assert(not pcall(look) and #queries==0)
            car.client=true
            assert(look()==1)
            local a=object{camera=true,channel=0,time=.72}
            local b=object{camera=true,channel=1,time=.4}
            local weak=object{camera=true,channel=1,time=.1,response=1}
            local solid=object{camera=true,channel=0,time=.15,mode=2}
            responses=function()return {a,weak,solid,b}end
            near(look(),.4)
            a.inside=true;near(look(),0)
            a.inside=false;a.time=0/0;assert(not pcall(look))
            responses=function()return {weak,solid}end
            assert(look()==1)
            silent=true;assert(not pcall(look));silent=false
            responses=function()return {wall}end
            local turn=vec(0,0,0);turn.yaw=1
            assert(sweep(car,car,boxes,turn)==true)
            responses=function()return {trigger}end
            assert(sweep(car,car,boxes,turn)==false and #logs==1 and logs[1]:find('GROUND|blocked'))
            close();assert(not pcall(look) and removed==4)
        """)

    def test_mount_cast_clear_overlap_and_ground_probe_stay_separate(self):
        self.lua.execute("""
            arm()
            assert(shot()==false)
            responses=function()return {at(trigger,10),at(object{mode=2},20),at(object{response=0},50)}end
            noReturn=true
            assert(shot()==false)
            responses=function()return {{component=wall,point=vec(0,0,100),normal=vec(0,0,.9)}}end
            local z,n,face=floor(car,0,0,200,10);assert(z==100 and n==.9 and face.X==0 and face.Y==0 and face.Z==.9)
            responses=nil;assert(shot()==false and #queries==4)
            close();assert(shot()==nil and #queries==4)
        """)

    def test_guard_the_ground_probe_takes_a_steeper_face_only_when_asked(self):
        # FIX(vehicle-steep-face) T3BackEndServer#1037
        self.lua.execute("""
            arm()
            -- A 60 degree face: under .65, the least a face takes without a minZ.
            responses=function()return {{component=wall,point=vec(0,0,100),normal=vec(-.866,0,.5)}}end
            assert(floor(car,0,0,200,10)==nil,'no minZ: .65')
            for _,bad in ipairs({0,-.3,1.5,0/0,1/0,'.3'}) do assert(floor(car,0,0,200,10,bad)==nil,tostring(bad)) end
            local z,n=floor(car,0,0,200,10,.45);assert(z==100 and n==.5)
            assert(floor(car,0,0,200,10,.55)==nil,'steeper than asked')
            -- The next look without one is .65 again.
            assert(floor(car,0,0,200,10)==nil)
        """)

    def test_mount_cast_stops_at_first_cover_player_or_physical_hull(self):
        self.lua.execute("""
            arm()
            local friend=object{owner=rider,channel=2}
            local hull=object{owner=object(),channel=2,mode=1}
            for _,first in ipairs({wall,door,friend,hull,object{channel=5},object{channel=6},object{channel=7}}) do
             local contact=at(first,40)
             responses=function()return {at(trigger,20),contact,at(other,90)}end
             local hit,c,p=shot()
             -- Read the copied point after the native callback has expired.
             contact.point.X=0
             assert(hit==true and c==first and p.X==40 and p.Y==0 and p.Z==200)
            end
            responses=function(q)return {{component=hull,point=vec(-40,60,120)}}end
            local hit,c,p=cast(car,car.at,vec(-80,120,40))
            assert(hit and c==hull and p.X==-40 and p.Y==60 and p.Z==120)
        """)

    def test_mount_cast_no_penetration_or_borrowed_target_on_uncertain_hit(self):
        self.lua.execute("""
            arm()
            for _,first in ipairs({at(nil,10),at(object{invalid=true},10),
                {component=wall,inside=true,point=vec(10,0,200)},
                {component=other,weak=true,point=vec(10,0,200)}}) do
             responses=function()return {first,at(other,80)}end
             local hit,c,p=shot()
             assert(hit==true and c==nil and p.X==10)
            end
            responses=function()return {at(other,25),at(wall,25)}end
            local hit,c,p=shot();assert(hit and not c and p.X==25)
            responses=function()return {{component=wall},at(other,200)}end
            hit,c,p=shot();assert(hit and not c and not p)
            responses=function()return {at(other,500)}end
            afterHook=function()other.invalid=true end
            hit,c,p=shot();assert(hit and not c and p.X==500)
        """)

    def test_mount_cast_rejects_bad_callback_or_invalid_world(self):
        self.lua.execute("""
            arm()
            responses=function()return {at(other,500)}end
            for _,key in ipairs({'mismatch','truncated','silent','duplicate','expired'}) do
             _G[key]=true;assert(shot()==nil,key);_G[key]=false
             assert(shot()==true)
            end
            wrongCaller=rider;assert(shot()==nil);wrongCaller=nil
            other.world=sys;assert(shot()==nil);other.world=nil
            responses=function()return {at(other,50),at(wall,40)}end
            assert(shot()==nil)
            responses=function()return {at(other,1001)}end
            assert(shot()==nil)
            responses=function()return {{component=other,point=vec(40,12,200)}}end
            assert(shot()==nil)
            responses=function()return {at(boxes[1].component,30)}end
            assert(shot()==nil)
            responses=function()assert(shot()==nil);return {}end
            assert(shot()==false)
            afterHook=function()car.disabled=true end
            assert(shot()==nil)
        """)

    def test_mount_cast_requires_authority_disabled_owned_capsule_and_valid_segment(self):
        self.lua.execute("""
            assert(shot()==nil)
            arm()
            car.client=true;assert(shot()==nil);car.client=false
            car.disabled=true;assert(shot()==nil);car.disabled=false
            car.RootComponent.mode=1;assert(shot()==nil);car.RootComponent.mode=0
            car.RootComponent.owner=rider;assert(shot()==nil);car.RootComponent.owner=car
            assert(cast(car,car.at,car.at)==nil)
            assert(cast(car,car.at,vec(0,0/0,0))==nil)
            assert(cast(car,vec(math.huge,0,0),car.at)==nil and #queries==0)
        """)

    def test_shrike_tilt_checks_the_wing_arc_even_when_stationary(self):
        self.lua.execute("""
            boxes={shape(vec(0,180,200),vec(20,10,5))}
            -- Level wing clears the ledge, banking 12 degrees drops it through the surface.
            responses=function(q)
             if q.start.Z-q.size.Z<175 then return {wall} end
             return {}
            end
            local d={X=0,Y=0,Z=.5}
            assert(sweep(car,car,boxes,d,true)==false)
            d.tilt={from=rot(-90),to=rot(-90,12,0)}
            assert(sweep(car,car,boxes,d,true)==true,'bank clipped the ledge')
            assert(boxes[1].extent.Z==5)
            boxes[1].component.at.Z=310
            assert(sweep(car,car,boxes,d,true)==false)
            d.tilt.to.Roll=0/0
            assert(sweep(car,car,boxes,d,true)==true)
        """)

    def test_rotating_nose_hits_wall_from_rest_and_can_steer_away(self):
        self.lua.execute("""
            boxes={shape(vec(240,0,200),vec(40,20,15))}
            responses=function(q)
             local a=math.rad(q.rotation.Yaw)
             local reach=math.abs(math.sin(a))*q.size.X+math.abs(math.cos(a))*q.size.Y
             if math.max(q.start.Y,q.finish.Y)+reach>25 then return {wall} end
            end
            local d=vec(0,0,0);d.yaw=4
            local hit,i=sweep(car,car,boxes,d)
            assert(hit and i==1 and #queries==1)
            d.yaw=-4;assert(sweep(car,car,boxes,d,true)==false and #queries==3)
            near(queries[3].finish.Y,240*math.sin(math.rad(-4)))
            near(queries[3].size.Z,15)
            near(boxes[1].extent.Y,20);near(boxes[1].component.at.Y,0)
        """)

    def test_translating_turn_covers_intermediate_arcs_and_rotated_corners(self):
        self.lua.execute("""
            boxes={shape(vec(100,0,220),vec(50,18,9),rot(20,10,15))}
            local d=vec(20,-10,2);d.yaw=8
            assert(sweep(car,car,boxes,d,true)==false and #queries==4)
            for i,q in ipairs(queries) do
             local a=math.rad(2*i)
             near(q.finish.X,100*math.cos(a)+5*i);near(q.finish.Y,100*math.sin(a)-2.5*i)
             near(q.finish.Z,220+.5*i)
             near(q.rotation.Yaw,20+2*i-1);near(q.rotation.Pitch,10);near(q.rotation.Roll,15)
             assert(q.size.X>50 and q.size.Y>18 and q.size.Z>9)
             if i>1 then assert(q.start==queries[i-1].finish) end
            end
            responses=function(q)if q.rotation.Yaw==23 then return {door} end end
            assert(sweep(car,car,boxes,d,true)==true and #queries==6)
            d.yaw=0/0;assert(sweep(car,car,boxes,d,true)==true and #queries==6)
            d.yaw=4;silent=true;assert(sweep(car,car,boxes,d,true)==true and #queries==7)
        """)

    def test_a_tilt_sweeps_each_box_through_its_whole_arc_from_the_pivot(self):
        # Guard for shrike-tilt-clearance (#258, #906): the backend copy of vehicle_ground.lua pads every box by its
        # distance from the vehicle pivot times the tilt angle, so a bank or pitch cannot swing a wing into cover.
        self.lua.execute("""
            boxes={shape(vec(100,0,220),vec(50,18,9))}
            local d=vec(0,0,0)
            assert(sweep(car,car,boxes,d,true)==false and #queries==1)
            assert(queries[1].size.X==50 and queries[1].size.Y==18 and queries[1].size.Z==9)
            d.tilt={from=rot(0,0,0),to=rot(0,10,5)}
            assert(sweep(car,car,boxes,d,true)==false and #queries==2)
            local q,o=queries[2],car:K2_GetActorLocation()
            local radius=math.sqrt((100-o.X)^2+o.Y^2+(220-o.Z)^2)+math.sqrt(50^2+18^2+9^2)
            near(q.size.X-50,radius*math.rad(15));near(q.size.Y-18,q.size.X-50);near(q.size.Z-9,q.size.X-50)
            responses=function()return {door} end
            assert(sweep(car,car,boxes,d,true)==true)
            responses=nil
            d.yaw=4;assert(sweep(car,car,boxes,d,true)==true)  -- a tilt is never checked with steering
        """)

    def test_board_from_a_large_rotated_hull_edge_with_3d_distance_limits(self):
        self.lua.execute("""
            boxes[1].component.rot=rot(90)
            rider.at=vec(0,705,610)
            assert(board()==true and #queries==2)
            assert(queries[1].seat and queries[1].start==rider.at and queries[1].finish.Z==250)
            local q=queries[2]
            -- vehicle-board-slope-path: the player's capsule, 2 cm inside it, from the player to where it meets the hull.
            assert(q.capsule and q.start==rider.at and q.radius==53 and q.half==108)
            assert(q.finish.Z<610 and q.finish.Z>250 and math.abs(q.finish.X)<1e-6)
            rider.at.Y=705.01;assert(board()==false and select(2,board())=='reach')
            rider.at.Y=705;rider.at.Z=610.01;assert(not board())
            rider.at=vec(520,705,250);assert(not board())
            rider.at=vec(0,1001,200);assert(not board() and #queries==2)
            boxes[2]=shape(vec(0,480,300),vec(75,75,70))
            rider.at=vec(0,630,300)
            -- The line goes to the driver's seat (boxes[1]), the body's path to the nearest box.
            assert(board() and queries[3].finish.Y==0 and math.abs(queries[4].finish.Y-(480+75+53))<.01)
        """)

    def test_boarding_requires_a_clear_path_to_the_hull(self):
        self.lua.execute("""
            rider.disabled=true;assert(not board() and #queries==0);rider.disabled=false
            for _,obstacle in ipairs({wall,door,other}) do
             responses=function()return {trigger,obstacle}end
             local open,why=board()
             assert(open==false and why=='path')
            end
            responses=function()return {trigger}end
            assert(board() and #queries==5)
        """)

    def test_exit_sweeps_upright_capsule_and_overhead_and_allows_midair(self):
        self.lua.execute("""
            rider.disabled=true
            car.at.Z=8200;boxes[1].component.at.Z=8250
            local pos=exit()
            assert(pos and #queries==2)
            near(pos.X,0);near(pos.Y,280+55+24);near(pos.Z,8200+110+8)
            local q,h=queries[1],queries[2]
            assert(q.start.X==0 and q.start.Y==0 and q.start.Z==pos.Z and q.finish==pos)
            assert(q.size.X>=55 and q.size.Y>=55 and q.size.Z>=110)
            assert(h.start==pos and h.finish.Z>pos.Z and h.finish.Y==pos.Y)
            assert(car:GetActorEnableCollision() and not rider:GetActorEnableCollision())
        """)

    def test_opposite_side_after_wall_or_ceiling_never_skips_a_barrier(self):
        self.lua.execute("""
            responses=function(q)if q.finish.Y>0 then return {wall}end end
            near(exit().Y,-359);assert(#queries==3)
            responses=function(q)if q.finish.Y>0 and q.finish.Z>q.start.Z then return {door}end end
            near(exit().Y,-359);assert(#queries==7)
            responses=function(q)return q.finish.Y>0 and {wall} or {other} end
            assert(not exit() and #queries==9)
        """)

    def test_wreck_only_tries_fore_and_aft_after_both_side_sweeps_fail(self):
        self.lua.execute("""
            rider.disabled=true
            car.yaw=90
            boxes[1].component.at.Y=25
            boxes[1].component.rot=rot(90)
            near(exit(true).X,-359);assert(#queries==2)
            responses=function(q)
             if math.abs(q.finish.X)>1 then return {wall} end
             if ceiling and q.finish.Y>0 and q.finish.Z>q.start.Z then return {door} end
            end
            assert(not exit(false) and not exit(1) and #queries==6)
            local pos=exit(true)
            near(pos.X,0);near(pos.Y,465+25+55+24);near(pos.Z,318)
            assert(#queries==10 and queries[9].finish==pos and queries[10].start==pos)
            ceiling=true
            pos=exit(true)
            near(pos.X,0);near(pos.Y,-465+25-55-24)
            assert(#queries==16 and queries[15].finish==pos and queries[16].start==pos)
            for i=11,16 do
             local q=queries[i]
             assert(q.size.X>=55 and q.size.Y>=55 and q.size.Z>=110)
             if i==14 or i==16 then assert(q.finish.Z>q.start.Z)
             else near(q.start.X,0);near(q.start.Y,0);near(q.start.Z,318) end
            end
        """)

    def test_no_wreck_egress_through_solid_or_unconfirmed_paths(self):
        self.lua.execute("""
            responses=function()return {other}end
            assert(not exit(true) and #queries==4)
            responses=function(q)
             if q.finish.X>1 then silent=true;return {} end
             return {wall}
            end
            assert(not exit(true) and #queries==7)
            assert(car:GetActorEnableCollision())
        """)

    def test_turn_bank_offset_and_capsule_size_change_the_clearance(self):
        self.lua.execute("""
            car.at=vec(700,1500,200);car.yaw=90
            cap.radius,cap.half=37,86
            boxes={shape(vec(700,1500,200),vec(66,25,20)),
                   shape(vec(580,1500,270),vec(70,60,130),rot(90,0,30))}
            local pos=exit()
            local support=120+60*math.cos(math.rad(30))+130*.5
            near(pos.X,700-support-37-24);near(pos.Y,1500);near(pos.Z,294)
            responses=function(q)if q.finish.X<700 then return {wall}end end
            near(exit().X,700+66+37+24)
            boxes={shape(car.at,vec(900,120,250))}
            assert(not exit())
        """)

    def test_invalid_actors_and_missing_box_data_refuse_both_operations(self):
        for change in ('rider.health=0', 'rider.health=math.huge', 'rider.bInitialized=false',
                       'rider.world=sys', 'rider.client=true',
                       'car.client=true', 'car.disabled=true', 'cap.owner=car', 'cap.half=20', 'cap.radius=0/0',
                       'boxes={}', 'boxes[1].component.owner=rider', 'boxes[1].component.mode=0',
                       'boxes[1].component.rot.Pitch=0/0', 'boxes[1].extent.Z=-12', 'car.yaw=0/0'):
            with self.subTest(change=change):
                self.lua.execute(FIXTURE)
                self.lua.execute(change + '\nassert(not board() and not exit() and #queries==0)')

    def test_ambiguous_query_or_death_during_trace_refuses_access(self):
        self.lua.execute("""
            responses=function()return {trigger}end
            for _,key in ipairs({'mismatch','truncated','silent','duplicate','expired'}) do
             _G[key]=true
             assert(board()==nil and exit()==nil,key)
             _G[key]=false
             assert(board()==true)
            end
            responses=function()rider.health=0;return {}end
            assert(not board());rider.health=100;assert(not exit())
            close();close();assert(not board() and not exit() and removed==3)
        """)


class VehicleCrowdSweepTests(unittest.TestCase):
    """FIX(vehicle-crowd-clear) #1036: players never stop a moving hull; the host clears them instead."""

    def setUp(self):
        self.lua = LuaRuntime()
        self.lua.globals().factory = self.lua.execute(GROUND)
        self.lua.execute(FIXTURE)

    def test_a_player_never_blocks_a_driving_sweep_but_still_blocks_clearance(self):
        self.lua.execute("""
            local body=object{CharacterMovement=object()}
            local player=object{owner=body,channel=2}
            body.CapsuleComponent,body.RootComponent=player,player
            responses=function() return {player} end
            assert(sweep(car,car,boxes,vec(300,0,0))==false,'straight')
            local turn=vec(0,0,0);turn.yaw=4
            assert(sweep(car,car,boxes,turn)==false,'a turn is stopped by a player')
            local tilt=vec(0,0,.5);tilt.tilt={from=rot(),to=rot(0,10,0)}
            assert(sweep(car,car,boxes,tilt)==false,'a tilt is stopped by a player')
            assert(sweep(car,car,boxes,vec(0,0,.5),true)==true,'clearance must still see players')
            responses=function() return {wall} end
            assert(sweep(car,car,boxes,vec(300,0,0))==true and sweep(car,car,boxes,turn)==true)
        """)

    def test_another_vehicles_hull_still_blocks_every_driving_sweep(self):
        self.lua.execute("""
            local tank=object{CharacterMovement=object()}
            tank.CapsuleComponent=object{owner=tank,mode=0}
            tank.RootComponent=tank.CapsuleComponent
            local hullBox=object{owner=tank,channel=2}
            responses=function() return {hullBox} end
            local turn=vec(0,0,0);turn.yaw=4
            assert(sweep(car,car,boxes,vec(300,0,0))==true,'straight into another hull')
            assert(sweep(car,car,boxes,turn)==true,'turning into another hull')
        """)

    def test_the_crowd_lists_each_walking_body_once_and_never_a_hull(self):
        self.lua.execute("""
            local function body()
             local b=object{CharacterMovement=object()}
             local c=object{owner=b,channel=2}
             b.CapsuleComponent,b.RootComponent=c,c
             return b,c
            end
            local one,c1=body()
            local two,c2=body()
            local tank=object{CharacterMovement=object()}
            local hullBox=object{owner=tank,channel=2}
            boxes={shape(vec(0,0,250),vec(465,280,120)),shape(vec(0,300,250),vec(100,100,100))}
            responses=function() return {c1,hullBox,c2,c1,wall} end
            local found=crowd(car,boxes)
            assert(#found==2 and found[1]==one and found[2]==two)
            local q=queries[#queries]
            assert(q.finish.Z-q.start.Z==.5 and q.finish.X==q.start.X and q.finish.Y==q.start.Y)
        """)


class VehicleCrowdPathTests(unittest.TestCase):
    """FIX(vehicle-crowd-clear) #1036: an accepted move is searched along its whole path, not only at its end."""

    def setUp(self):
        self.lua = LuaRuntime()
        self.lua.globals().factory = self.lua.execute(GROUND)
        self.lua.execute(FIXTURE)

    def test_a_path_query_runs_from_where_the_boxes_were_to_where_they_are(self):
        self.lua.execute("""
            local before=#queries
            assert(crowd(car,boxes,vec(300,0,0)))
            local q=queries[before+1]
            local at=boxes[1].component.at
            assert(q.start.X==at.X-300 and q.finish.X==at.X and q.start.Y==at.Y and q.finish.Z==at.Z)
            before=#queries
            assert(crowd(car,boxes))
            q=queries[before+1]
            assert(q.start.X==at.X and q.finish.X==at.X and q.finish.Z==at.Z+.5,'no path: inside the boxes')
        """)


class VehicleCrowdExitGuardTests(unittest.TestCase):
    """FIX(vehicle-crowd-exit-corridor) #1036 guard: a body the hull reached is put only where a path from the body
    itself is clear of walls, objects and force fields, with none of the vehicle's field exceptions, so it stays on
    its own side of a field wherever the hull is."""

    SOLIDS = """
        -- Axis-aligned solids against the swept trace box (every eviction trace is upright).
        solids={}
        function solid(at,half,c) solids[#solids+1]={at=at,half=half,c=c} end
        local function crosses(q,s)
         local t0,t1=0,1
         for _,k in ipairs({'X','Y','Z'}) do
          local a,d=q.start[k]-s.at[k],q.finish[k]-q.start[k]
          local r=s.half[k]+q.size[k]
          if math.abs(d)<1e-9 then if math.abs(a)>=r then return false end
          else
           local u,v=(-r-a)/d,(r-a)/d
           if u>v then u,v=v,u end
           t0,t1=math.max(t0,u),math.min(t1,v)
          end
         end
         return t0<t1
        end
        -- Upright walls at any angle: n is the wall's unit normal, d its offset, w half its thickness.
        planes={}
        function plane(nx,ny,d,w,c) planes[#planes+1]={nx=nx,ny=ny,d=d,w=w,c=c} end
        local function meets(q,w)
         local s=q.size.X*math.abs(w.nx)+q.size.Y*math.abs(w.ny)
         local a=q.start.X*w.nx+q.start.Y*w.ny
         local b=q.finish.X*w.nx+q.finish.Y*w.ny
         return math.min(a,b)-s<w.d+w.w and math.max(a,b)+s>w.d-w.w
        end
        responses=function(q)
         local out={}
         for _,s in ipairs(solids) do if crosses(q,s) then out[#out+1]=s.c end end
         for _,w in ipairs(planes) do if meets(q,w) then out[#out+1]=w.c end end
         return out
        end
        field=object{channel=1}
    """

    def setUp(self, ground=None):
        self.lua = LuaRuntime()
        self.lua.globals().factory = self.lua.execute(ground or GROUND)
        self.lua.execute(FIXTURE)
        self.lua.execute(self.SOLIDS)
        self.lua.execute("""
            local fctx={}
            for k,v in pairs(ctx) do fctx[k]=v end
            fieldAsked=0
            fctx.fieldIgnores=function() fieldAsked=fieldAsked+1;return {field} end
            evict=select(8,factory(fctx))
        """)

    def test_guard_a_body_beyond_a_field_the_hull_is_through_never_changes_side(self):
        # The hull (x -465..465) spans a field: its centre on one side, the body on the other.
        for sign in (1, -1):
            self.lua.execute(f"""
                solids={{}}
                solid(vec({sign}*330,0,200),vec(5,2000,2000),field)
                rider.at=vec({sign}*430,60,200)
                local spot=evict(car,rider,boxes)
                assert(fieldAsked==0,'the eviction took the vehicle field exceptions')
                assert(spot~=nil,'the check was confirmed')
                assert(spot==false or {sign}*spot.X>335,'the body must stay on its own side of the field')
                rider.at=vec({sign}*200,60,200)
                spot=evict(car,rider,boxes)
                assert(spot and {sign}*spot.X<325,'a body inside stays inside')
            """)

    def test_guard_every_eviction_path_starts_at_the_body_and_counts_walls_objects_and_fields(self):
        self.lua.execute("""
            rider.at=vec(100,60,200)
            local before=#queries
            assert(evict(car,rider,boxes))
            assert(#queries>before)
            for i=before+1,#queries do
             local q=queries[i]
             assert(#q.ignore==2 and q.ignore[1]==rider and q.ignore[2]==car,'an exception in the eviction path')
            end
            assert(queries[before+1].start.X==100 and queries[before+1].start.Y==60,'the path starts at the body')
            for _,c in ipairs({wall,door,other,field}) do
             -- Every way out closed, the body's own place free.
             responses=function(q) if q.start.X~=q.finish.X or q.start.Y~=q.finish.Y then return {c} end return {} end
             assert(evict(car,rider,boxes)==false,'no room must leave the body where it is')
            end
        """)

    # The fixture's body: radius 55, half height 110, inside the hull (x -465..465, y -280..280).
    def test_guard_a_body_with_its_back_to_a_wall_is_moved_aside(self):
        self.lua.execute("""
            rider.at=vec(350,100,200)
            plane(1,0,406,1,wall)  -- the wall's face 55 cm behind the body: touching
            local spot=evict(car,rider,boxes)
            assert(spot,'a body touching a wall, both sides free, had no room')
            assert(spot.X==350 and spot.Y>280)
        """)

    def test_guard_a_body_against_a_wall_at_45_degrees_is_moved_aside(self):
        self.lua.execute("""
            rider.at=vec(350,100,200)
            local n=1/math.sqrt(2)
            plane(n,n,(350+100)*n+56,1,wall)  -- face exactly one radius from the body, at 45 degrees
            local spot=evict(car,rider,boxes)
            assert(spot,'a body touching an angled wall had no room')
            assert((spot.X+spot.Y)*n<(350+100)*n,'moved away from the wall, never into it')
        """)

    def test_guard_a_body_standing_in_a_field_is_unknown_never_no_room(self):
        self.lua.execute("""
            rider.at=vec(350,100,200)
            plane(1,0,350,5,field)
            assert(evict(car,rider,boxes)==nil,'a body already in a field must hold the hull, never be crushed')
        """)

    def test_guard_fails_with_a_box_larger_than_the_body_or_no_start_check(self):
        # Proof: a box 2 cm larger than the capsule, or no check of the start, fails the three guards above.
        extent = "local extent={X=radius*.65,Y=radius*.65,Z=math.max(half-8,half*.5)}"
        start = "    if open(start,{X=start.X,Y=start.Y,Z=start.Z+.5}) then lifts[#lifts+1]=start end"
        cases = ((GROUND.replace(extent, "local extent={X=radius+2,Y=radius+2,Z=half+4}"),
                  ('test_guard_a_body_with_its_back_to_a_wall_is_moved_aside',
                   'test_guard_a_body_against_a_wall_at_45_degrees_is_moved_aside')),
                 (GROUND.replace(start, "    lifts[#lifts+1]=start"),
                  ('test_guard_a_body_standing_in_a_field_is_unknown_never_no_room',)))
        for broken, guards in cases:
            self.assertNotEqual(broken, GROUND)
            for guard in guards:
                self.setUp(broken)
                with self.assertRaises(LuaError):
                    getattr(self, guard)()

    def test_two_bodies_side_by_side_get_spots_apart(self):
        self.lua.execute("""
            rider.at=vec(100,100,200)
            local first=evict(car,rider,boxes,{})
            rider.at=vec(100,190,200)
            local second=evict(car,rider,boxes,{first})
            assert(first and second)
            local d=math.sqrt((first.X-second.X)^2+(first.Y-second.Y)^2)
            assert(d>=2*55+8,'two bodies put on the same spot')
            assert(second.Y>280,'still out on its own side')
        """)

    def test_guard_a_corner_keeps_the_far_side_clear_at_either_end(self):
        # The hull extends 465 cm forward and back, 280 cm to either side.
        self.lua.execute("""
            for _,endSign in ipairs({-1,1}) do
             for _,side in ipairs({-1,1}) do
              planes={}
              plane(0,side,340,1,field)
              plane(endSign,0,540,1,wall)
              rider.at=vec(endSign*200,side,200)
              local spot=evict(car,rider,boxes)
              assert(spot and -side*spot.Y>=280+55+24,'use the open side')
              plane(0,-side,340,1,wall)
              plane(-endSign,0,540,1,wall)
              assert(evict(car,rider,boxes)==false,'no room on any side')
             end
            end
        """)

    def test_guard_two_players_fit_beyond_a_tilted_nose(self):
        # Only the nose is open. The second body must fit beside the first, before the wall.
        self.lua.execute("""
            local function check(yaw,offset)
             planes={}
             local a=math.rad(yaw)
             local fx,fy=math.cos(a),math.sin(a)
             local function point(x,y,z) return vec(offset+fx*x-fy*y,offset+fy*x+fx*y,z) end
             car.yaw=yaw
             car.at=point(0,0,200)
             boxes={shape(point(0,0,250),vec(250,180,110),rot(yaw)),
                    shape(point(320,-20,200),vec(130,80,60),rot(yaw,30))}
             local nose=320+130*math.cos(math.rad(30))+60*math.sin(math.rad(30))
             plane(-fy,fx,offset*(fx-fy)+240,1,wall)
             plane(fy,-fx,offset*(fy-fx)+240,1,field)
             plane(fx,fy,offset*(fx+fy)+nose+145,1,door)
             rider.at=point(200,0,200)
             local first=evict(car,rider,boxes)
             rider.at=point(60,0,200)
             local second=evict(car,rider,boxes,{first})
             assert(first and second,'room for two beyond the nose')
             for _,spot in ipairs({first,second}) do
              local distance=(spot.X-offset)*fx+(spot.Y-offset)*fy
              assert(distance>=nose+55+24-.01 and distance+55<nose+144,'between the nose and the wall')
             end
             assert((first.X-second.X)^2+(first.Y-second.Y)^2>=(2*55+8)^2,'separate spots')
            end
            check(90,0)
            check(142,0)
            check(310,917285)
        """)

    def test_guard_corner_checks_need_the_selected_direction(self):
        # Using the vehicle's forward direction at the nose or tail loses the required clearance.
        old = GROUND.replace('local stepX,stepY=axis.Y*along,-axis.X*along',
                             'local stepX,stepY=right.Y*apart,-right.X*apart').replace(
                                 'outward>=reach-.01 and free(pos)', 'free(pos)')
        self.assertNotEqual(old, GROUND)
        for check in (self.test_guard_a_corner_keeps_the_far_side_clear_at_either_end,
                      self.test_guard_two_players_fit_beyond_a_tilted_nose):
            self.setUp(old)
            with self.assertRaises(LuaError):
                check()

    def test_a_body_is_put_out_on_its_own_side(self):
        self.lua.execute("""
            rider.at=vec(100,-150,200)
            local spot=evict(car,rider,boxes)
            assert(spot and spot.Y<-280,'left stays left')
            rider.at=vec(100,150,200)
            spot=evict(car,rider,boxes)
            assert(spot and spot.Y>280,'right stays right')
        """)

    def test_other_players_never_count_as_no_room(self):
        self.lua.execute("""
            local other=object{CharacterMovement=object()}
            local capsule=object{owner=other,channel=2}
            other.CapsuleComponent,other.RootComponent=capsule,capsule
            responses=function() return {capsule} end
            rider.at=vec(100,60,200)
            assert(evict(car,rider,boxes),'a player beside the hull left no room')
        """)

    def test_an_unconfirmed_check_is_unknown_not_no_room(self):
        self.lua.execute("""
            rider.at=vec(100,60,200)
            silent=true
            assert(evict(car,rider,boxes)==nil)
            silent=false
            assert(evict(car,rider,boxes))
        """)

    def test_guard_fails_when_the_eviction_starts_at_the_hull_or_takes_field_exceptions(self):
        # Proof: each change on its own lets the field guard above catch a body put through the field.
        start = "    local start={X=from.X,Y=from.Y,Z=from.Z+lift}"
        pos = "      local pos={X=from.X+axis.X*out,Y=from.Y+axis.Y*out,Z=start.Z}"
        ignores = "{0,1,2},true,{body,car},0,{},true,clear,clear,0).block"
        # The hull-centre corridor: the path and the spot worked out from the hull, not from the body.
        for broken in (GROUND.replace(start, "    local start={X=at.X,Y=at.Y,Z=from.Z+lift}").replace(
                           pos, "      local pos={X=at.X+axis.X*reach,Y=at.Y+axis.Y*reach,Z=start.Z}"),
                       GROUND.replace(ignores, "{0,1,2},true,(function() local ig={body,car};for _,x in ipairs("
                                               "env.fieldIgnores and env.fieldIgnores() or {}) do ig[#ig+1]=x end;"
                                               "return ig end)(),0,{},true,clear,clear,0).block")):
            self.assertNotEqual(broken, GROUND)
            self.setUp(broken)
            with self.assertRaises(LuaError):
                self.lua.execute("""
                    solid(vec(330,0,200),vec(5,2000,2000),field)
                    rider.at=vec(430,60,200)
                    local spot=evict(car,rider,boxes)
                    assert(fieldAsked==0,'the eviction took the vehicle field exceptions')
                    assert(spot==false or spot.X>335,'the body must stay on its own side of the field')
                """)


class VehicleContactSweepTests(unittest.TestCase):
    """FIX(vehicle-contact-slide) #1037: the sweep says where and how the hull touched."""

    def setUp(self):
        VehicleGroundTests.setUp(self)
        self.lua.execute("""
            arm()
            function solid(time,x,y,z,inside)
             return object{channel=0,time=time,normal=x and vec(x,y,z),inside=inside,GetFullName=function()return 'w' end}
            end
            boxes={boxes[1],boxes[1]}
        """)

    def test_the_nearest_contact_of_all_boxes_is_returned(self):
        self.lua.execute("""
            local far,close=solid(.8,-1,0,0),solid(.25,0,-1,0)
            responses=function(_,n)return {n==1 and far or close}end
            local hit,index,c=sweep(car,car,boxes,vec(100,100,0))
            assert(hit==true and index==2 and #queries==2)
            assert(c.t==.25 and c.normal.Y==-1 and c.inside==false)
        """)

    def test_a_clear_sweep_and_a_player_give_no_contact(self):
        self.lua.execute("""
            responses=function()return {}end
            local hit,index,c=sweep(car,car,boxes,vec(100,0,0))
            assert(hit==false and index==nil and c==nil)
        """)

    def test_starting_inside_a_surface_is_a_contact_at_once(self):
        self.lua.execute("""
            local at,within=solid(.1,-1,0,0),solid(0,0,0,1,true)
            responses=function(_,n)return {n==1 and at or within}end
            local hit,_,c=sweep(car,car,boxes,vec(100,0,0))
            assert(hit==true and c.t==0 and c.inside==true and c.normal.Z==1)
        """)

    def test_a_turning_sweep_counts_its_steps(self):
        self.lua.execute("""
            boxes={boxes[1]}
            local w=solid(.5,-1,0,0)
            responses=function(_,n)if n==3 then return {w} end return {} end
            local d=vec(100,0,0);d.yaw=8
            local hit,_,c=sweep(car,car,boxes,d)
            assert(hit==true and math.abs(c.t-2.5/4)<1e-9)
        """)

    def test_a_contact_that_cannot_be_read_still_blocks(self):
        for bad in ('solid(.5)', 'solid(0/0,1,0,0)', 'solid(.5,0,0,0)', 'solid(2,1,0,0)'):
            with self.subTest(bad=bad):
                self.setUp()
                self.lua.execute("local w=" + bad + """
                    responses=function()return {w}end
                    local hit,index,c=sweep(car,car,boxes,vec(100,0,0))
                    assert(hit==true and index==1 and c==nil)
                """)


class VehicleObjectBlocksHullTests(unittest.TestCase):
    """FIX(vehicle-object-blocks-hull) T3BackEndServer#1180 [MUST STAY ACTIVE]: with the shared armor answer from
    vehicle_hold.lua, a character that isn't a player's or bot's stops every driving sweep like a wall and is never in
    the crowd; players and bots still never stop it and are still listed."""
    HOLD = (Path(__file__).resolve().parent / 'runtime-fixes/vehicle_hold.lua').read_text('utf-8')
    CHARACTERS = """
    ctx.crowdBody=load(holdSource)()({valid=ctx.valid}).armored
    floor,close,sweep,access,cast,probe,crowd=factory(ctx)
    function character(name)
     local b=object{CharacterMovement=object()}
     local c=object{owner=b,channel=2}
     b.CapsuleComponent,b.RootComponent=c,c
     if name=='unreadable' then function b:GetClass() error('no class') end
     else function b:GetClass() return {GetFullName=function() return name end} end end
     return b,c
    end
    function player(armor) return character('BlueprintGeneratedClass /Game/X.BP_TopazCharacter_'..armor..'_C') end
    ARMORS={'Light','Medium','Heavy'}
    OBJECTS={'BlueprintGeneratedClass /Game/Topaz/Game/AI/BotPawns/BP_Topaz_BaseTurret.BP_Topaz_BaseTurret_C',
     'BlueprintGeneratedClass /Game/Topaz/Game/AI/BotPawns/BP_Topaz_ObservationTurret.BP_Topaz_ObservationTurret_C',
     'BlueprintGeneratedClass /Game/AI/BotPawns/BP_Turret_Deployable.BP_Turret_Deployable_C',
     'BlueprintGeneratedClass /Game/X.BP_TopazCharacter_C','unreadable'}
    function moves()
     local turn=vec(0,0,0);turn.yaw=4
     local tilt=vec(0,0,.5);tilt.tilt={from=rot(),to=rot(0,10,0)}
     return {straight=vec(300,0,0),turn=turn,tilt=tilt}
    end
    """

    def run_lua(self, body, ground=GROUND):
        lua = LuaRuntime()
        lua.globals().factory = lua.execute(ground)
        lua.globals().holdSource = self.HOLD
        lua.execute(FIXTURE)
        lua.execute(self.CHARACTERS + body)

    def test_guard_an_object_stops_every_driving_sweep_and_a_player_never_does(self):
        self.run_lua("""
            for _,name in ipairs(OBJECTS) do
             local _,c=character(name)
             responses=function() return {c} end
             for how,move in pairs(moves()) do
              assert(sweep(car,car,boxes,move)==true,'an object let a '..how..' through: '..name)
             end
            end
            for _,armor in ipairs(ARMORS) do
             local _,c=player(armor)
             responses=function() return {c} end
             for how,move in pairs(moves()) do
              assert(sweep(car,car,boxes,move)==false,'a '..armor..' body stopped a '..how)
             end
             assert(sweep(car,car,boxes,vec(0,0,.5),true)==true,'clearance must still see players')
            end
        """)

    def test_guard_the_crowd_lists_players_and_bots_only(self):
        self.run_lua("""
            local found,order={},{}
            local rows={}
            for i,armor in ipairs(ARMORS) do
             local b,c=player(armor)
             local _,o=character(OBJECTS[i])
             rows[#rows+1]=c;rows[#rows+1]=o
             order[#order+1]=b
            end
            for i=4,#OBJECTS do local _,o=character(OBJECTS[i]);rows[#rows+1]=o end
            responses=function() return rows end
            local got=crowd(car,boxes)
            assert(#got==#order,'listed '..#got)
            for i,b in ipairs(order) do assert(got[i]==b) end
        """)

    def test_guard_fails_without_the_armor_answer(self):
        # Proof: walker() counting every character again lets an object through and lists it.
        from lupa.lua54 import LuaError
        old = ' and (not crowdBody or select(2,pcall(crowdBody,owner))==true)'
        self.assertEqual(GROUND.count(old), 1)
        broken = GROUND.replace(old, '')
        for guard in ('test_guard_an_object_stops_every_driving_sweep_and_a_player_never_does',
                      'test_guard_the_crowd_lists_players_and_bots_only'):
            original = self.run_lua
            self.run_lua = lambda body, **kw: original(body, ground=broken)
            try:
                with self.subTest(guard=guard):
                    with self.assertRaises(LuaError):
                        getattr(self, guard)()
            finally:
                self.run_lua = original


class VehicleBoardSlopePathTests(unittest.TestCase):
    """FIX(vehicle-board-slope-path) T3BackEndServer#1231 guard: boarding checks the way from the player to the hull
    with the player's own body (its capsule, 2 cm inside), so a player standing on any slope up to 44 degrees, from
    any side and with any slope direction, can board a hull hovering beside them, while a wall between them, a wall
    they lean on or a hull out of reach still refuses. Exact geometry: the ground and walls are planes; a capsule or a
    box swept in a straight line meets a plane first at one of its ends."""

    SLOPE = """
        S,UX,UY=0,1,0
        function g(x,y) return S*(x*UX+y*UY) end
        function normal() local l=math.sqrt(S*S+1);return vec(-S*UX/l,-S*UY/l,1/l) end
        planes={}  -- solid where n.p<d
        local function dist(w,p) return w.n.X*p.X+w.n.Y*p.Y+w.n.Z*p.Z-w.d end
        function axes(r)
         local p,y,ro=math.rad(r.Pitch),math.rad(r.Yaw),math.rad(r.Roll)
         local cp,sp,cy,sy,cr,sr=math.cos(p),math.sin(p),math.cos(y),math.sin(y),math.cos(ro),math.sin(ro)
         return vec(cp*cy,cp*sy,sp),vec(sr*sp*cy-cr*sy,sr*sp*sy+cr*cy,-sr*cp),vec(-cr*sp*cy-sr*sy,-cr*sp*sy+sr*cy,cr*cp)
        end
        local function corners(c,e,r)
         local ax,ay,az=axes(r)
         local out={}
         for _,i in ipairs({-1,1}) do for _,j in ipairs({-1,1}) do for _,k in ipairs({-1,1}) do
          out[#out+1]=vec(c.X+i*e.X*ax.X+j*e.Y*ay.X+k*e.Z*az.X,c.Y+i*e.X*ax.Y+j*e.Y*ay.Y+k*e.Z*az.Y,
                          c.Z+i*e.X*ax.Z+j*e.Y*ay.Z+k*e.Z*az.Z)
         end end end
         return out
        end
        local function pointBox(x,y,z,c,e,ax,ay,az)
         local dx,dy,dz,s=x-c.X,y-c.Y,z-c.Z,0
         for _,a in ipairs({{ax,e.X},{ay,e.Y},{az,e.Z}}) do
          local o=math.max(0,math.abs(dx*a[1].X+dy*a[1].Y+dz*a[1].Z)-a[2])
          s=s+o*o
         end
         return math.sqrt(s)
        end
        -- The body's distance to the box: least over its axis (convex along it), less the radius.
        function capsuleBox(at,radius,half,b)
         local c,e=b.component.at,b.extent
         local ax,ay,az=axes(b.component.rot)
         local function f(z) return pointBox(at.X,at.Y,z,c,e,ax,ay,az) end
         local lo,hi=at.Z-(half-radius),at.Z+(half-radius)
         for _=1,60 do
          local m1,m2=lo+(hi-lo)/3,hi-(hi-lo)/3
          if f(m1)<=f(m2) then hi=m2 else lo=m1 end
         end
         return f((lo+hi)/2)-radius
        end
        solid=object{channel=0}
        responses=function(q)
         local out={}
         for _,w in ipairs(planes) do
          local c,m=w.c or solid,math.huge
          for _,x in ipairs(q.ignore or {}) do if c.owner and c.owner==x then c=nil end end
          if not c then
          elseif q.seat then
           m=math.min(dist(w,q.start),dist(w,q.finish))
          elseif q.capsule then
           local l=q.half-q.radius
           for _,c in ipairs({q.start,q.finish}) do for _,o in ipairs({-l,l}) do
            m=math.min(m,dist(w,vec(c.X,c.Y,c.Z+o))-q.radius)
           end end
          elseif q.size then
           for _,c in ipairs({q.start,q.finish}) do for _,p in ipairs(corners(c,q.size,q.rotation)) do
            m=math.min(m,dist(w,p))
           end end
          end
          if m<0 then out[#out+1]=q.seat and {component=c,normal=w.n} or c end
         end
         return out
        end
        -- The ground tilted `slope` degrees, falling toward `fall` degrees; the hull's box lies on it, heading `yaw`,
        -- its underside 100 cm over the ground (the hover keeps the lowest pack box 98.6 cm or more over it).
        function scene(slope,fall,yaw)
         S,UX,UY=math.tan(math.rad(slope)),-math.cos(math.rad(fall)),-math.sin(math.rad(fall))
         planes={{n=normal(),d=0}}
         local n=normal()
         local h=vec(math.cos(math.rad(yaw)),math.sin(math.rad(yaw)),0)
         local k=h.X*n.X+h.Y*n.Y+h.Z*n.Z
         local f=vec(h.X-k*n.X,h.Y-k*n.Y,h.Z-k*n.Z)
         local l=math.sqrt(f.X^2+f.Y^2+f.Z^2);f=vec(f.X/l,f.Y/l,f.Z/l)
         local y=vec(n.Y*f.Z-n.Z*f.Y,n.Z*f.X-n.X*f.Z,n.X*f.Y-n.Y*f.X)
         local r={Pitch=math.deg(math.asin(f.Z)),Yaw=math.deg(math.atan(f.Y,f.X)),Roll=math.deg(math.atan(-y.Z,n.Z))}
         local e=vec(110,45,45)
         car.at=vec(n.X*145,n.Y*145,n.Z*145);car.yaw=yaw
         boxes={shape(vec(car.at.X,car.at.Y,car.at.Z),e,r)}
        end
        -- The player stands on the ground (2.15 cm over it, as a character floats) at horizontal angle `side` from
        -- the hull, `gap` cm from its box.
        function stand(side,gap)
         local ux,uy=math.cos(math.rad(side)),math.sin(math.rad(side))
         local c=1/math.sqrt(S*S+1)
         local function place(d)
          local x,y=car.at.X+ux*d,car.at.Y+uy*d
          return vec(x,y,g(x,y)+(cap.half-cap.radius)+cap.radius/c+2.15)
         end
         local lo,hi=0,0
         while capsuleBox(place(hi),cap.radius,cap.half,boxes[1])<gap do lo,hi=hi,hi+10;assert(hi<1000) end
         for _=1,40 do
          local m=(lo+hi)/2
          if capsuleBox(place(m),cap.radius,cap.half,boxes[1])<gap then lo=m else hi=m end
         end
         rider.at=place(hi)
         return ux,uy
        end
        -- A wall across the way, `ahead` cm in front of the player's body; solid on the hull's side. c: its component
        -- (a force field's box, say), else plain scenery.
        function wall(ux,uy,ahead,c)
         local wx,wy=rider.at.X-ux*(cap.radius+ahead),rider.at.Y-uy*(cap.radius+ahead)
         planes[#planes+1]={n=vec(ux,uy,0),d=ux*wx+uy*wy,c=c}
        end
        -- Force fields: one the player may not pass, one of the player's own team (env.bodyFields).
        shut,own=object{},object{}
        shutBox,ownBox=object{channel=0,owner=shut},object{channel=0,owner=own}
        ctx.bodyFields=function(p) assert(p==rider);return {pass={own},all={shut,own}} end
    """

    def setUp(self, ground=None):
        self.lua = LuaRuntime()
        self.lua.globals().factory = self.lua.execute(ground or GROUND)
        self.lua.execute(FIXTURE)
        self.lua.execute(self.SLOPE)

    def test_guard_boarding_works_on_every_slope_up_to_44_degrees_from_every_side(self):
        self.lua.execute("""
            for _,size in ipairs({{42,96},{34,88}}) do
             cap.radius,cap.half=size[1],size[2]
             for _,slope in ipairs({0,15,25,30,35,40,44}) do
              for fall=0,345,15 do
               for _,side in ipairs({0,90,180,270}) do
                scene(slope,fall,0)
                stand(side,20)
                local open,why=board()
                assert(open==true,('capsule %d/%d, slope %d falling %d, side %d: %s %s'):format(
                       size[1],size[2],slope,fall,side,tostring(open),tostring(why)))
               end
              end
             end
            end
        """)

    def test_guard_a_wall_between_or_leaned_on_or_a_far_hull_still_refuses(self):
        self.lua.execute("""
            cap.radius,cap.half=42,96
            for _,c in ipairs({{0,0},{35,45},{40,30},{44,0}}) do
             for _,side in ipairs({90,270,180}) do
              for _,ahead in ipairs({30,0}) do
               scene(c[1],c[2],0)
               local ux,uy=stand(side,60)
               wall(ux,uy,ahead)
               local open,why=board()
               assert(open==false and why=='path',('wall %d cm ahead, slope %d falling %d, side %d: %s'):format(
                      ahead,c[1],c[2],side,tostring(open)))
              end
              scene(c[1],c[2],0)
              stand(side,260)
              local open,why=board()
              assert(open==false and why=='reach','out of reach boarded')
             end
            end
        """)

    def test_guard_the_probe_is_the_body_2_cm_inside_from_the_player_to_the_hull(self):
        self.lua.execute("""
            cap.radius,cap.half=42,96
            scene(40,45,0)
            stand(90,20)
            queries={}
            assert(board()==true and #queries==2)
            -- First the line to the seat (no seat box named here: the nearest box, which is the hull's own location),
            -- then the body.
            local l=queries[1]
            assert(l.seat and l.start==rider.at and l.finish.X==boxes[1].component.at.X and l.finish.Z==boxes[1].component.at.Z)
            assert(l.ignore[1]==rider and l.ignore[2]==car and l.ignore[3]==own and #l.ignore==3)
            local q=queries[2]
            assert(q.capsule and q.start==rider.at and q.radius==40 and q.half==94)
            assert(q.ignore[1]==rider and q.ignore[2]==car and #q.ignore==2)
            local touch=capsuleBox(q.finish,q.radius,q.half,boxes[1])
            assert(math.abs(touch)<.05,'the path ends where the body meets the hull: '..touch)
        """)

    def test_guard_no_capsule_trace_falls_back_to_the_box_check(self):
        # Without the capsule hook, the box check boarding had before decides: open ground boards, a wall still
        # refuses, and the ground says once that it fell back.
        self.lua.execute("""
            local register=RegisterHook
            RegisterHook=function(name,...) if name:find('CapsuleTrace') then return nil end return register(name,...) end
            cap.radius,cap.half=42,96
            for _=1,2 do
             scene(0,0,0)
             stand(90,20)
             queries={}
             assert(board()==true,'open ground refused')
             assert(#queries==2 and queries[1].seat and not queries[2].capsule and queries[2].size.X==42
                    and queries[2].size.Z==96*.75)
             local ux,uy=stand(90,60)
             wall(ux,uy,30)
             local open,why=board()
             assert(open==false and why=='path','a wall did not refuse')
            end
            local said=0
            for _,line in ipairs(logs) do
             assert(not line:find('^GROUND|capsule_trace_unavailable|'))
             if line:find('^GROUND|capsule_trace_fallback|') then said=said+1 end
            end
            assert(said==1,'said '..said..' times')
            planes={};assert(exit(),'leaving is unchanged')
        """)

    def test_guard_one_failed_capsule_call_takes_the_box_check(self):
        # The hook is there; one capsule call throws or can't be read: that request alone takes the box check.
        self.lua.execute("""
            cap.radius,cap.half=42,96
            for _,fail in ipairs({'capsuleFails','capsuleSilent'}) do
             scene(0,0,0)
             stand(90,20)
             queries={};_G[fail]=true
             assert(board()==true,fail..': open ground refused')
             assert(#queries==3 and queries[1].seat and queries[2].capsule and not queries[3].capsule,fail..': no box check')
             local ux,uy=stand(90,60)
             wall(ux,uy,30)
             queries={};_G[fail]=true
             local open,why=board()
             assert(open==false and why=='path',fail..': a wall did not refuse')
             _G[fail]=false  -- the line to the seat refused before the body's path ran
             planes={planes[1]};stand(90,20)
             queries={}
             assert(board()==true and #queries==2 and queries[2].capsule,fail..': the next request kept the box')
            end
            for _,line in ipairs(logs) do assert(not line:find('^GROUND|'),line) end
        """)

    def test_guard_a_body_already_touching_the_hull_boards_after_the_line_to_the_seat(self):
        # Touching the hull box (on flat ground and on a 30 degree slope, from every side), the body needs no capsule
        # path; only the line to the seat runs, and the ground it crosses doesn't count.
        self.lua.execute("""
            cap.radius,cap.half=42,96
            for _,c in ipairs({{0,0},{30,0},{30,45},{30,180}}) do
             for _,side in ipairs({0,90,180,270}) do
              scene(c[1],c[2],0)
              stand(side,-3)  -- the body 3 cm into the hull box: 1 cm with the probe's 2 cm skin
              queries={}
              assert(board()==true and #queries==1 and queries[1].seat,('slope %d falling %d side %d'):format(c[1],c[2],side))
             end
            end
            -- A rise of the ground across the line (a walkable face) is still ground.
            scene(0,0,0);stand(90,-3)
            local mid=vec((rider.at.X+car.at.X)/2,(rider.at.Y+car.at.Y)/2,(rider.at.Z+car.at.Z)/2)
            local n=vec(0,-.6,.8)
            planes[2]={n=n,d=n.X*mid.X+n.Y*mid.Y+n.Z*mid.Z}
            assert(board()==true,'a walkable rise refused')
        """)

    def test_guard_a_hull_straddling_a_field_or_wall_refuses_the_blocked_side(self):
        # The hull box spans y -45..45; the barrier's face at y=40 or 20 runs through it, the player on its far side:
        # right at the body (touching the hull), 50 cm and 150 cm in front of it. A field of the player's own team
        # (they may pass it) doesn't block; with nothing there the player boards.
        self.lua.execute("""
            cap.radius,cap.half=42,96
            for i,case in ipairs({{40,0},{20,50},{20,150}}) do
             if only and only~=i then goto next end
             local face,ahead=case[1],case[2]
             for _,what in ipairs({'field','wall','own','none'}) do
              scene(0,0,0)
              rider.at=vec(0,face+42+ahead,0);rider.at.Z=(cap.half-cap.radius)+cap.radius+2.15
              if what~='none' then
               wall(0,1,ahead,what=='field' and shutBox or what=='own' and ownBox or nil)
              end
              local open,why=board()
              local blocked=what=='field' or what=='wall'
              assert((blocked and open==false and why=='path') or (not blocked and open==true),
                     ('%s %d cm in front of the body: %s %s'):format(what,ahead,tostring(open),tostring(why)))
             end
             ::next::
            end
        """)

    def test_guard_unreadable_fields_never_count_a_field_face_as_ground(self):
        # FIX(vehicle-board-seat-line) T3BackEndServer#1266: fields that can't be read (none given, a throw, no table,
        # no pass or no all list) leave a walkable face on the line to the seat unconfirmed: a field's flat face is
        # never taken for ground. Readable fields: a field's face blocks, the ground's is ground, as before.
        self.lua.execute("""
            cap.radius,cap.half=42,96
            local function rise(c)
             scene(0,0,0);stand(90,-3)
             local mid=vec((rider.at.X+car.at.X)/2,(rider.at.Y+car.at.Y)/2,(rider.at.Z+car.at.Z)/2)
             local n=vec(0,-.6,.8)
             planes[2]={n=n,d=n.X*mid.X+n.Y*mid.Y+n.Z*mid.Z,c=c}
            end
            local readable=ctx.bodyFields
            rise(shutBox);local open,why=board();assert(open==false and why=='path','a field face counted as ground')
            rise(nil);assert(board()==true,'a walkable rise refused')
            local unreadable={false,function()error('fields unavailable')end,function()end,function()return 'x' end,
                              function()return {pass={}} end,function()return {all={shut}} end}
            for i,f in ipairs(unreadable) do
             ctx.bodyFields=f or nil
             rise(shutBox);queries={}
             open,why=board()
             assert(open==nil and why==nil and #queries==1,
                    ('unreadable fields %d: %s %s'):format(i,tostring(open),tostring(why)))
             rise(nil);assert(board()==nil,'unreadable fields '..i..': a walkable face confirmed')
             scene(0,0,0);stand(90,-3);assert(board()==true,'unreadable fields '..i..': nothing on the line refused')
            end
            ctx.bodyFields=function()return {pass={},all={}} end
            rise(nil);assert(board()==true,'no field standing: the ground is ground')
            ctx.bodyFields=readable
        """)

    def test_guard_the_line_goes_to_the_seat_not_the_nearest_box(self):
        # FIX(vehicle-board-seat-line) T3BackEndServer#1266: a hull straddles a field at y=80. The player touches its
        # nearest box (y 90..150) on the near side; the seat's own box lies beyond the field. The line goes to the seat
        # and refuses; with no seat box named, to the nearest box and the hull's own location, both clear or refused.
        self.lua.execute("""
            cap.radius,cap.half=42,96
            local function setup(bone,field,carY)
             scene(0,0,0)
             boxes[1].bone=bone
             boxes[2]=shape(vec(0,120,145),vec(30,30,30))
             car.at=vec(0,carY,145)
             rider.at=vec(0,150+42-3,(cap.half-cap.radius)+cap.radius+2.15)
             if field then planes[2]={n=vec(0,1,0),d=80,c=field} end
             queries={}
            end
            -- The driver's box beyond the field; the nearest box and the hull's location on the player's side.
            setup('Driver',shutBox,100)
            local open,why=board()
            assert(open==false and why=='path','boarded across the field to the driver seat')
            assert(queries[1].seat and queries[1].finish.Y==0)
            for _,f in ipairs({false,ownBox}) do
             setup('Driver',f,100)
             assert(board()==true and #queries==1 and queries[1].seat and queries[1].finish.Y==0,'the driver seat refused')
            end
            -- No seat box named: the nearest box and the hull's own location.
            for _,seat in ipairs({'Driver',false}) do
             setup(nil,shutBox,0)
             open,why=board(seat)
             assert(open==false and why=='path','boarded across the field to the hull')
             setup(nil,false,0)
             assert(board(seat)==true and #queries==2 and queries[1].finish.Y==120 and queries[2].finish.Y==0)
            end
            -- The passenger's seat: its own box, beyond a field the driver's seat is clear of.
            setup('Driver',false,100)
            boxes[3]=shape(vec(0,-30,160),vec(20,20,20),nil,'Passenger')
            planes[2]={n=vec(0,1,0),d=-10,c=shutBox}
            open,why=board('Passenger')
            assert(open==false and why=='path' and queries[1].finish.Y==-30,'boarded across the field to the passenger seat')
            queries={};assert(board()==true and queries[1].finish.Y==0,'the driver seat refused')
            planes[2]=nil
            queries={};assert(board('Passenger')==true and queries[1].finish.Y==-30,'the passenger seat refused')
        """)

    def test_guard_fails_with_the_old_box_no_path_check_or_no_refusal(self):
        # Proof: the old upright box from the capsule centre, no path trace, a full-size probe, refusing or skipping
        # the check without the capsule hook, no box check for one failed call, refusing a body already touching the
        # hull, the ground counted on the line to the seat, own-team fields not left out, or no line to the seat
        # (each barrier distance on its own) each fail a guard above; so do (#1266) unreadable fields read as none, a
        # field's walkable face taken for ground when fields can't be read, the nearest box in place of the seat's own,
        # or no line to the hull's own location when no seat box is named.
        start = "    if q.block then return false,'path' end\n"
        trace = ("    local read,q=pcall(trace,capsuleTrace,original,nil,from,stop,r,h,{0,1,2},true,{original,car},0,{},"
                 "true,clear,clear,0)\n")
        ready = "    if not (r>0 and capsuleReady()) then return boxCheck() end\n"
        read = "    if not read then return boxCheck() end\n"
        skin = " local SKIN=2\n"
        touch = "    if gap(0)<=0 then return alive() or nil end\n"
        walkable = "       and n.Z>=.65 and n.Z<=1.001 then\n"
        passed = "    for _,a in ipairs(fields.pass) do ignore[#ignore+1]=a end\n"
        seat = ("     if trace(line,original,{seat=d},from,to,{0,1,2},true,ignore,0,{},true,clear,clear,0)"
                ".block then\n")
        unsure = "     if q.seat.unknown then q.seat.unsure=true end\n"
        unknown = "    local fields,unknown={pass={},all={}},true\n"
        named = "      if b.bone==seat then\n"
        hull_too = ("     if (at.X-target.X)^2+(at.Y-target.Y)^2+(at.Z-target.Z)^2>1 then ends[2]={X=at.X,Y=at.Y,Z=at.Z} "
                    "end\n")
        for text in (start, trace, ready, read, skin, touch, walkable, passed, seat, unsure, unknown, named, hull_too):
            self.assertEqual(GROUND.count(text), 1, text)
        # The old skip (no line to the seat) lets each barrier case through: right at the body, 50 cm and 150 cm.
        for only in (1, 2, 3):
            self.setUp(GROUND.replace(seat, "     if false then\n"))
            self.lua.globals().only = only
            with self.subTest(only=only), self.assertRaises(LuaError):
                self.test_guard_a_hull_straddling_a_field_or_wall_refuses_the_blocked_side()
        old_box = ("    local read,q=true,{block=not clearPath(from,target,{X=radius,Y=radius,Z=half*.75})}\n")
        cases = ((GROUND.replace(trace, old_box),
                  ('test_guard_boarding_works_on_every_slope_up_to_44_degrees_from_every_side',)),
                 (GROUND.replace(start, "").replace(seat, "     if false then\n"),
                  ('test_guard_a_wall_between_or_leaned_on_or_a_far_hull_still_refuses',)),
                 (GROUND.replace(skin, " local SKIN=0\n"),
                  ('test_guard_the_probe_is_the_body_2_cm_inside_from_the_player_to_the_hull',)),
                 (GROUND.replace(ready, "    if not (r>0 and capsuleReady()) then return end\n"),
                  ('test_guard_no_capsule_trace_falls_back_to_the_box_check',)),
                 (GROUND.replace(ready, "    if not (r>0 and capsuleReady()) then return true end\n"),
                  ('test_guard_no_capsule_trace_falls_back_to_the_box_check',)),
                 (GROUND.replace(read, "    if not read then return end\n"),
                  ('test_guard_one_failed_capsule_call_takes_the_box_check',)),
                 (GROUND.replace(touch, "    if gap(0)<=0 then return end\n"),
                  ('test_guard_a_body_already_touching_the_hull_boards_after_the_line_to_the_seat',)),
                 (GROUND.replace(walkable, "       and n.Z>=2 and n.Z<=1.001 then\n"),
                  ('test_guard_a_body_already_touching_the_hull_boards_after_the_line_to_the_seat',)),
                 (GROUND.replace(passed, ""),
                  ('test_guard_a_hull_straddling_a_field_or_wall_refuses_the_blocked_side',)),
                 # vehicle-board-seat-line #1266: unreadable fields taken as none, a field face as ground, the
                 # nearest box for the seat, or no line to the hull's own location.
                 (GROUND.replace(unknown, "    local fields,unknown={pass={},all={}},false\n"),
                  ('test_guard_unreadable_fields_never_count_a_field_face_as_ground',)),
                 (GROUND.replace(unsure, ""),
                  ('test_guard_unreadable_fields_never_count_a_field_face_as_ground',)),
                 (GROUND.replace(named, "      if false then\n"),
                  ('test_guard_the_line_goes_to_the_seat_not_the_nearest_box',)),
                 (GROUND.replace(hull_too, ""),
                  ('test_guard_the_line_goes_to_the_seat_not_the_nearest_box',)))
        for broken, guards in cases:
            self.assertNotEqual(broken, GROUND)
            for guard in guards:
                self.setUp(broken)
                with self.subTest(guard=guard), self.assertRaises(LuaError):
                    getattr(self, guard)()
