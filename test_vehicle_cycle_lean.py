"""#1119. Real driver, seat checks, observer and cosmetic loop with a simulated mesh."""
import hidden_windows  # noqa: F401
import unittest
from unittest.mock import patch

from lupa.lua54 import LuaError

import test_vehicle_client as client
import test_vehicle_sight_probe as sight


SETUP = sight.SETUP.replace('function ride()', 'function drive()') + """
env.vehicle_rules.grav_cycle_turn_control='view'
env.vehicle_rules.grav_cycle_turn_key_rate=106
function pc:GetControlRotation() return self.rotation or {Pitch=0,Yaw=0,Roll=0} end
local cls,mesh,mat=object(),object(),object()
cls.name='Class /Script/Engine.SkeletalMeshComponent'
local path='/Game/Community/AssetPacks/TA/VEH/Fixture/Cycle'
mesh.name='SkeletalMesh '..path..'.Cycle'
env.rows.vehicles.choices={{spec={role='grav_cycle',mesh=path,paints={'Paint'}}}}
local find=StaticFindObject
function StaticFindObject(path)
 if path=='/Script/Engine.SkeletalMeshComponent' then return cls end
 return find(path)
end
local function draw(c)
 function c:SetVisibility(on,children) assert(not children);self.shown=on end
 function c:IsVisible()return self.shown end
 function c:GetMaterial(i)assert(i==0);return self.paint end
 function c:GetSkeletalMeshAsset()return self.mesh end
 function c:SetMorphTarget(name,n) self[name]=n end
 function c:GetMorphTarget(name)return self[name] end
end
function cycle(localModel)
 local row=visible[42]
 local a=row.actor
 if localModel then
  row.pilotPose=function()end
  a.authority,a.bReplicates=true,false
 end
 function a:GetActorEnableCollision()return false end
 root=a.RootComponent
 draw(root)
 function root:GetOwner()return a end
 root.mesh,root.paint,root.shown=mesh,mat,true
 function a:AddComponentByClass(klass,manual,transform,defer)
  assert(klass==cls and manual and not defer)
  copy=object()
  draw(copy)
  copy.bReplicates=foreign or false
  function copy:GetOwner()return a end
  function copy:SetCollisionEnabled(n)self.collision=n end
  function copy:GetCollisionEnabled()return self.collision end
  function copy:K2_AttachToComponent(c,name,l,r,s,w)
   assert(c==root and name=='None' and l==2 and r==2 and s==2 and not w)
   self.parent=c
   return not refuseAttach
  end
  function copy:GetAttachParent()return self.parent end
  function copy:SetSkeletalMeshAsset(m)
   assert(not self.shown and self.collision==0 and m==mesh)
   self.mesh=m
  end
  function copy:SetLeaderPoseComponent(c,update,own)
   assert(c==root and update and not own);self.leader=c
  end
  function copy:SetMaterial(i,m)assert(i==0 and m==mat);self.paint=m end
  function copy:K2_SetRelativeRotation(rot,sweep,hit,teleport)
   assert(not sweep and teleport)
   self.RelativeRotation=ignore and {Pitch=0,Yaw=0,Roll=0} or rot
  end
  function copy:K2_DestroyComponent(owner)assert(owner==a and not self.bReplicates);self.dead=true end
  return copy
 end
 return a
end
function lean(deg)
 if deg==0 then
  assert(root.shown and (not copy or not copy.shown),'neutral')
 else
  assert(not root.shown and copy and copy.shown and not copy.dead and copy.leader==root,'copy missing')
  local r=copy.RelativeRotation
  assert(r.Pitch==deg and r.Yaw==0 and r.Roll==0,'lean angle')
 end
end
function send(word,actor)service.stationReply(actor or pc,word)end
function pose(word,actor)service.spawned(actor or pc,word,'t3vehicleposev1')end
function negotiate()
 send('sight|42|ask');send('lean|42|ask|1')
 assert(frames(10)==string.rep('12.87/false ',9)..'12.87/false')
 frames(2);send('sight|42|on');send('lean|42|on|1')
end
"""


class CycleLeanTests(unittest.TestCase):
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    INPUT = """
    drive();cycle(true);negotiate()
    for _,side in ipairs({1,-1,0}) do
     for stick=-1,1 do
      tick({D=side==1,A=side==-1,W=stick==-1,S=stick==1},.2)
      local code,on,yaw=env.flight.unpack2(pc.rotation.Roll)
      local throttle,direction=env.flight.splitLean(code)
      assert(throttle==stick and direction==side and yaw==0 and not on,'key or throttle')
      assert(pc.rotation.Yaw==0 and root.RelativeRotation.Pitch==0)
      assert(visible[42].hull.body.RelativeRotation.Pitch==0)
      lean(side*10)
     end
    end
    tick({D=true,A=true});lean(0)
    tick({Right=true});lean(0);assert(pc.rotation.Yaw>0)
    tick({D=true,W=true,LeftShift=true});lean(10)
    local code,on=env.flight.unpack2(pc.rotation.Roll)
    assert(on and code==-.5)
    tick({G=true});lean(0)
    """

    def test_guard_armed_keys_keep_throttle_heading_boost_and_query(self):
        self.start(SETUP)(self.INPUT)

    def test_guard_key_and_mouse_modes_keep_the_same_turns_and_look(self):
        for mode in ('view', 'keys', 'both'):
            with self.subTest(mode=mode):
                def sample(enabled):
                    run = self.start(SETUP + f"env.vehicle_rules.grav_cycle_turn_control='{mode}'")
                    run("drive();cycle(false)")
                    if enabled:
                        run("negotiate()")
                    else:
                        run("send('sight|42|ask');frames(12);send('sight|42|on')")
                    cells = []
                    for keys, side in (('D=true', 1), ('D=true,Left=true', 1), ('Right=true', 0),
                                       ('A=true', -1), ('A=true,D=true', 0), ('', 0)):
                        cells.append(run("""
                        tick({W=true,%s},.05);lean(%d)
                        local stick,boost,look=env.flight.unpack2(pc.rotation.Roll)
                        local throttle=env.flight.splitLean(stick)
                        return pc.rotation.Yaw,pc.rotation.Pitch,throttle,boost,look
                        """ % (keys, side * 10 if enabled else 0)))
                    return cells
                self.assertEqual(sample(False), sample(True))

    def test_guard_old_host_or_incomplete_reply_keeps_ordinary_input(self):
        for offer, reply in (('', ''), ('lean|42|ask|2', ''), ('lean|42|ask|2', 'lean|42|on|1'),
                             ('lean|43|ask|2', 'lean|42|on|2'), ('lean|42|ask|0', 'lean|42|on|0')):
            with self.subTest(offer=offer, reply=reply):
                self.start(SETUP)(f"""
                drive();cycle(false)
                send('sight|42|ask');send('{offer}')
                local sent=frames(12)
                assert(sent:sub(1,5)=='{'12.87' if offer=='lean|42|ask|2' else '13.37'}')
                send('sight|42|on');send('{reply}')
                tick({{W=true,D=true}})
                assert(env.flight.unpack2(pc.rotation.Roll)==-1,'ordinary throttle')
                lean(0)
                """)

    def test_guard_limits_focus_ride_and_both_answers_are_required(self):
        self.start(SETUP)("""
        drive();cycle(false)
        pc.PlayerCameraManager.ViewRollMax=45
        send('sight|42|ask');send('lean|42|ask|1');frames(12)
        send('sight|42|on');send('lean|42|on|1')
        tick({W=true,D=true});assert(pc.rotation.Roll==-1);lean(0)
        pc.PlayerCameraManager.ViewRollMax=89.9
        send('sight|42|ask');send('lean|42|ask|1');frames(12);send('lean|42|on|1')
        tick({W=true,D=true});assert(pc.rotation.Roll==-1);lean(0)
        send('sight|42|on');send('lean|42|on|1',object())
        tick({W=true,D=true});assert(env.flight.unpack2(pc.rotation.Roll)==-1);lean(0)
        send('lean|42|on|1');tick({A=true});lean(-10)
        pc.ignoreLook=true;tick({A=true});lean(0)
        pc.ignoreLook=false;tick({A=true});lean(0);tick()
        tick({A=true});lean(-10)
        tick({},.016);lean(0);tick({A=true},.016);lean(-10)
        send('end|42|exit');tick({A=true});lean(0)
        possess(p);tick();possess(visible[42].pawn);tick()
        send('lean|42|on|1');tick({D=true,W=true});lean(0);assert(pc.rotation.Roll==-1)
        send('sight|42|ask');frames(12);send('sight|42|on')
        tick({W=true,D=true});assert(env.flight.unpack2(pc.rotation.Roll)==-1);lean(0)
        """)

    def test_guard_lean_copy_follows_paint_and_panels_and_retires_on_wreck(self):
        self.start(SETUP)("""
        drive();cycle(false);negotiate()
        tick({A=true});lean(-10)
        service.shape(pc,'42|3|21|0|0|40')
        tick({D=true});lean(10)
        assert(copy.SKL_VEH_GravCycle_Front==.21 and copy.SKL_VEH_GravCycle_Right==.4)
        service.wreck(pc,'42');tick({D=true});lean(0);assert(copy.dead)
        """)

    def test_guard_passenger_sees_the_host_bank_and_release_only(self):
        self.start(SETUP)("""
        mount(42,'grav_cycle',true);cycle(true);tick()
        send('sight|42|ask');send('lean|42|ask|1');send('sight|42|on');send('lean|42|on|1')
        tick({D=true});lean(0)
        pose('lean|42|-1');tick({D=true});lean(-10)
        pose('lean|42|0');tick({D=true});lean(0)
        pose('lean|42|1');tick();lean(10)
        service.stop();lean(0);assert(copy.dead)
        """)

    def test_guard_late_observer_keeps_the_pose_and_expires_lost_releases(self):
        self.start(SETUP+"env.player=false;ps.bOnlySpectator=true")("""
        vehicle(42,'grav_cycle')
        local a=cycle(true);visible[42]=nil
        env.fleet.observer=function(role,id)
         assert(role=='grav_cycle' and id==42)
         return {observer=function(w,at,r)
          assert(w==world and at.X==200 and r.Pitch==27 and r.Roll==-12 and r.Yaw==-90)
          return a
         end,release=function() retired=true end}
        end
        pose('lean|42|-1')
        pose('42|grav_cycle|1|200|50|30|27|-90|-12')
        pose('lean|42|1',object());pose('lean|42|-0');pose('lean|42|2');pose('lean|042|1')
        tick();lean(0)
        pose('lean|42|1');tick();lean(10)
        pose('lean|42|-1');tick();lean(-10)
        tick({},.81);lean(0)
        assert(copy.dead and not retired and not camera and #actions==0)
        tick({},.4);assert(retired)
        """)

    def test_guard_visual_setup_failure_keeps_original_and_driver(self):
        for fault in ('ignore=true', 'refuseAttach=true', 'foreign=true'):
            with self.subTest(fault=fault):
                self.start(SETUP)(f"""
                drive();cycle(true);negotiate();{fault}
                tick({{D=true}});lean(0)
                assert(copy and (foreign and not copy.dead or not foreign and copy.dead))
                tick({{W=true,D=true}});assert(env.flight.unpack2(pc.rotation.Roll)==-.5)
                """)

    def test_guard_refuse_wrong_mesh_or_unreadable_leader_before_hiding(self):
        for fault in ("root.mesh=object()", """env.signature=function(path)
                      if path:find('SetLeaderPoseComponent',1,true) then error('not available') end end"""):
            with self.subTest(fault=fault):
                self.start(SETUP)(f"""
                drive();cycle(false);negotiate();{fault}
                tick({{D=true}});lean(0);assert(not copy)
                tick({{W=true,D=true}});assert(env.flight.unpack2(pc.rotation.Roll)==-.5)
                """)

    def test_guard_replaced_or_detached_model_keeps_its_source(self):
        for change in ('copy.parent=object()', 'copy.collision=1', 'copy.mesh=object()'):
            with self.subTest(change=change):
                self.start(SETUP)(f"""
                drive();cycle(true);negotiate()
                tick({{D=true}});lean(10);{change}
                tick({{D=true}});lean(0);assert(copy.dead)
                tick({{D=true}});lean(0)
                """)

    def test_guard_leave_expires_only_local_direction_on_the_next_frame(self):
        for end in ("", "send('end|42|exit')"):
            for incoming in ("", "pose('lean|42|-1')"):
                with self.subTest(end=end, incoming=incoming):
                    self.start(SETUP)(f"""
                    drive();cycle(false);negotiate();tick({{D=true}},.05);lean(10)
                    {incoming}
                    tick({{D=true}},.016);lean(10)
                    {end}
                    possess(p);tick({{}},.05);lean({-10 if incoming else 0})
                    pose('lean|42|0');tick({{}},.016);lean(0)
                    """)

    def test_guard_pilot_forgets_the_previous_driver_even_before_an_offer(self):
        for start in ("mount(42,'grav_cycle',true);cycle(true)", "vehicle(42,'grav_cycle');cycle(false)"):
            with self.subTest(start=start):
                self.start(SETUP)(f"""
                {start};tick();pose('lean|42|-1');tick();lean(-10)
                local car=visible[42].pawn;car.Controller,car.PlayerState=pc,ps
                possess(car);tick({{}},.05);lean(0);tick({{}},.05);lean(0)
                send('sight|42|ask');send('lean|42|ask|2')
                tick({{}},.05);assert(pc.rotation.Roll==12.87);lean(0)
                possess(p);for i=1,5 do tick({{}},.05);lean(0) end
                pose('lean|42|1');tick();lean(10)
                """)

    def test_guard_late_observer_words_never_drive_the_pilots_picture(self):
        for action in ('', 'pc.ignoreLook=true', "send('sight|42|ask');send('lean|42|ask|1')",
                       "negotiate();send('end|42|exit')"):
            with self.subTest(action=action):
                self.start(SETUP)(f"""
                drive();cycle(false);{action}
                pose('lean|42|-1');for i=1,4 do tick({{}},.05);lean(0) end
                """)

    def test_guard_copy_cleanup_retries_a_transient_failure_independently(self):
        for retire in ('tick({},.05)', 'service.stop()'):
            for method, fault in (('GetOwner', "error('read')"), ('SetVisibility', "error('hide')"),
                                  ('SetVisibility', "self.shown=false;error('late')"),
                                  ('K2_DestroyComponent', "error('destroy')")):
                with self.subTest(retire=retire, method=method, fault=fault):
                    self.start(SETUP)(f"""
                    drive();cycle(false);negotiate();tick({{D=true}},.05);lean(10)
                    local stale=copy
                    local original=copy.{method}
                    function copy:{method}(...)
                     self.{method}=original;{fault}
                    end
                    {retire}
                    assert(root.shown and not stale.shown and stale.dead)
                    """)

    def test_guard_copy_cleanup_cannot_follow_a_replacement(self):
        for change in ("self.bReplicates=true", "self.world=object()", "self.name='replacement'",
                       "function self:GetOwner()return object()end"):
            with self.subTest(change=change):
                self.start(SETUP)(f"""
                drive();cycle(false);negotiate();tick({{D=true}},.05);lean(10)
                local n=0
                function copy:SetVisibility(v)
                 n=n+1;{change};error('changed')
                end
                tick({{}},.05);service.stop()
                assert(root.shown and n==1 and not copy.dead)
                """)

    def test_guard_confirm_the_same_root_is_visible_on_release_and_shutdown(self):
        for retire in ('tick({},.05)', 'service.stop()'):
            for fault in ('return', "error('transient')", "self.shown=v;error('late')"):
                with self.subTest(retire=retire, fault=fault):
                    self.start(SETUP)(f"""
                    drive();cycle(false);negotiate();tick({{D=true}},.05);lean(10)
                    local writes=0
                    function root:SetVisibility(v,all)
                     assert(v and not all);writes=writes+1
                     if writes==1 then {fault} end
                     self.shown=v
                    end
                    {retire};lean(0)
                    assert(copy.dead and writes=={1 if 'late' in fault else 2})
                    """)

    def test_guard_a_delayed_retry_is_bounded_and_checks_the_root_owner(self):
        for change, count in (('', 3), ('a.RootComponent=object()', 2),
                              ('function root:GetOwner()return object()end', 2),
                              ('root.world=object()', 2), ("root.name='new root'", 2)):
            with self.subTest(change=change):
                self.start(SETUP)(f"""
                drive();local a=cycle(false);negotiate();tick({{D=true}},.05);lean(10)
                local writes=0
                function root:SetVisibility(v,all)
                 assert(v and not all);writes=writes+1
                end
                tick({{}},.05);assert(writes==2)
                {change}
                for i=1,26 do tick({{}},.05) end
                assert(writes=={count} and copy.dead)
                """)

    def test_guard_shutdown_inside_hide_does_not_revive_the_copy(self):
        self.start(SETUP)("""
        drive();cycle(false);negotiate()
        function root:SetVisibility(v,all)
         if not v then service.stop() end
         self.shown=v
        end
        tick({D=true},.05);lean(0);assert(copy.dead)
        """)

    def test_guard_last_restore_attempt_runs_next_frame_or_before_close(self):
        for retire in ('tick({},.05);tick({},.016)', 'tick({},.05);service.stop()', 'service.stop()'):
            with self.subTest(retire=retire):
                self.start(SETUP)(f"""
                drive();cycle(false);negotiate();tick({{D=true}},.05);lean(10)
                local writes=0
                function root:SetVisibility(v,all)
                 writes=writes+1
                 if writes==3 then self.shown=v end
                end
                {retire}
                lean(0);assert(copy.dead and writes==3)
                """)

    def test_undo_either_key_or_throttle_change_is_detected(self):
        for name, old, new in (('controls', "lean=axis('D','A')", 'lean=0'),
                               ('driver', 'env.flight.leanStick(s.stick,side)', 's.stick')):
            with self.subTest(name=name):
                path = client.RUNTIME / f'vehicle_{name}.lua'
                source = path.read_text('utf8')
                self.assertEqual(source.count(old), 1)
                with patch.dict(client.RUNTIME_SOURCE_OVERRIDE, {path.name: source.replace(old, new)}):
                    with self.assertRaisesRegex(LuaError, 'key or throttle'):
                        self.start(SETUP)(self.INPUT)


# vehicle-rider-lean: the station's view, as vehicle_client.lua and vehicle_nozzles.lua share it.
CAPTURE = """
local made=modules.station
modules.station=function(e)
 local make=made(e)
 return function(...) stationView=make(...);return stationView end
end
"""


# vehicle-rider-lean: tilt_of()'s body in asset_pack_shapes.lua, and the earlier reading for the undo proofs: the part's
# own Euler yaw taken out and its Euler pitch and roll handed on.
TILT_OF_SOURCE = (client.RUNTIME / 'asset_pack_shapes.lua').read_text('utf-8')
TILT_OF_BODY = TILT_OF_SOURCE[TILT_OF_SOURCE.index(' local function inverse(q) return {X=-q.X'):
                              TILT_OF_SOURCE.index('\nend\n', TILT_OF_SOURCE.index('local function tilt_of('))]
EULER_BODY = """ local heading=rotator_quat({0,part.Yaw,0})
 return quat_mul(rotator_quat({part.Pitch,part.Yaw,part.Roll}),{X=-heading.X,Y=-heading.Y,Z=-heading.Z,W=heading.W}),
        {pitch=part.Pitch,yaw=0,roll=part.Roll}"""

class RiderLeanReadTests(unittest.TestCase):
    """FIX(vehicle-rider-lean) T3BackEndServer#1654 #1452 #1119: what the riders read from the part drawn for a hull:
    the model, or the lean copy while it is shown; its pitch and roll about its own heading, never the heading."""
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy

    READS = """
    drive();cycle(false);negotiate()
    local sh=env.shapes
    local function inv(q) return {X=-q.X,Y=-q.Y,Z=-q.Z,W=q.W} end
    local function mul(...) local q={X=0,Y=0,Z=0,W=1};for _,r in ipairs({...}) do q=sh.quat_mul(q,r) end;return q end
    local function Q(p,y,r) return sh.rotator_quat({p,y,r}) end
    local function same(t,want)
     return math.abs(math.abs(t.X*want.X+t.Y*want.Y+t.Z*want.Z+t.W*want.W)-1)<1e-9
    end
    -- Unreal's FQuat to FRotator: what the engine hands back as a component's world rotation.
    local function rot(q)
     local x,y,z,w=q.X,q.Y,q.Z,q.W
     return {Pitch=math.deg(math.asin(math.max(-1,math.min(1,2*(z*x-w*y))))),Yaw=math.deg(math.atan(2*(w*z+x*y),1-2*(y*y+z*z))),
             Roll=math.deg(math.atan(-2*(w*x+y*z),1-2*(x*x+y*y)))}
    end
    -- Hull 42: its capsule H turned Yaw 30; a Y-forward model hung on it at O = Yaw -90 (vehicle_model.lua offset()).
    local row=visible[42]
    local cap=object()
    function cap:K2_GetComponentRotation() return {Pitch=0,Yaw=30,Roll=0} end
    row.pawn.RootComponent=cap
    row.model=row.model or {}
    function row.model.offset() return {Pitch=0,Yaw=-90,Roll=0} end
    local H,O=Q(0,30,0),Q(0,-90,0)
    -- The model, tilted T = 25 nose and 10 bank on the capsule, is the part while no lean is held: P = H*T*O.
    local T=mul(Q(25,0,0),Q(0,0,10))
    local P=rot(mul(H,T,O))
    function root:K2_GetComponentRotation() return P end
    function root:K2_GetComponentLocation() return {X=1,Y=2,Z=3} end
    tick({});lean(0)
    local h=stationView.riderLean(42)
    assert(h and h.part==root:GetAddress() and h.shown(),'no part for the model')
    local f=h.read()
    assert(same(f.turn,mul(H,T,inv(H))),'the model turn is not H*T*H^-1')
    assert(math.abs(f.pitch-25)<1e-6 and math.abs(f.roll-10)<1e-6 and math.abs(f.yaw)<1e-6,
           'the model tilt is not its own: '..f.pitch..' '..f.yaw..' '..f.roll)
    assert(f.pivot[1]==1 and f.pivot[2]==2 and f.pivot[3]==3,'the model pivot')
    -- The copy, once shown, is the part: its bank L (Pitch -10 on the Y-forward mesh) on top of the model's tilt.
    tick({A=true});lean(-10)
    assert(not h.shown(),'the hidden model still counts as shown')
    local L=Q(-10,0,0)
    local PC=rot(mul(H,T,O,L))
    function copy:K2_GetComponentRotation() return PC end
    function copy:K2_GetComponentLocation() return {X=5,Y=6,Z=7} end
    h=stationView.riderLean(42)
    assert(h and h.part==copy:GetAddress() and h.shown(),'no part for the shown copy')
    f=h.read()
    local own=mul(T,O,L,inv(O))
    assert(same(f.turn,mul(H,own,inv(H))),'the copy turn is not H*T*O*L*O^-1*H^-1')
    local want=rot(own)
    assert(math.abs(f.pitch-want.Pitch)<1e-6 and math.abs(f.roll-want.Roll)<1e-6,'the copy tilt')
    assert(f.pivot[1]==5 and f.pivot[2]==6 and f.pivot[3]==7,'the copy pivot')
    assert(stationView.riderLean(41)==nil,'another row')
    tick({});lean(0);assert(not h.shown(),'the retired copy still counts as shown')
    assert(stationView.riderLean(42).part==root:GetAddress(),'not the model again')
    service.wreck(pc,'42');tick({D=true});lean(0)
    local w=stationView.riderLean(42);assert(w==nil or w.part==root:GetAddress(),'the copy after a wreck')
    """

    def run_reads(self, shapes_source=None):
        run = self.start(SETUP + CAPTURE)
        text = shapes_source or (client.RUNTIME / 'asset_pack_shapes.lua').read_text('utf-8')
        real = self.lua.execute(text)
        shapes = self.lua.globals().env.shapes
        for name in ('rotator_quat', 'quat_mul', 'rotate', 'tilt_of'):
            shapes[name] = real[name]
        run(self.READS)

    def test_guard_the_riders_read_the_shown_copys_lean_only(self):
        """The model's tilt, or the copy's while it is shown, from level on the hull: the world turn P*O^-1*H^-1 and the
        tilt's own pitch and roll, from the hull capsule's heading and the model's offset, never the part's Euler yaw; a
        switch is seen through shown(); nil for another row; never the copy after a wreck."""
        self.run_reads()

    def test_undo_proof_the_read_guard_fails_without_the_copy_check(self):
        """Without the shown part (view.shotMesh), only the model would be read and the copy's lean lost."""
        path = client.RUNTIME / 'vehicle_nozzles.lua'
        source = path.read_text('utf-8')
        old = "  local c=row and view.shotMesh(row)\n"
        self.assertEqual(source.count(old), 1)
        undone = source.replace(old, "  local c=row and here(row.actor) and row.actor.RootComponent\n", 1)
        with patch.dict(client.RUNTIME_SOURCE_OVERRIDE, {path.name: undone}):
            with self.assertRaises(LuaError):
                self.run_reads()

    def test_undo_proof_the_read_guard_fails_without_the_models_offset(self):
        """The model's offset O read as if it were hung straight (no turn on the capsule)."""
        path = client.RUNTIME / 'vehicle_nozzles.lua'
        source = path.read_text('utf-8')
        old = "c:K2_GetComponentRotation(),row.model.offset(),cap:K2_GetComponentRotation())"
        self.assertEqual(source.count(old), 1)
        undone = source.replace(old, "c:K2_GetComponentRotation(),{Pitch=0,Yaw=0,Roll=0},cap:K2_GetComponentRotation())", 1)
        with patch.dict(client.RUNTIME_SOURCE_OVERRIDE, {path.name: undone}):
            with self.assertRaises(LuaError):
                self.run_reads()

    def test_undo_proof_the_read_guard_fails_when_the_heading_is_taken(self):
        """The earlier reading: the part's own Euler heading (yaw) taken out and its Euler pitch and roll handed on."""
        self.assertEqual(TILT_OF_SOURCE.count(TILT_OF_BODY), 1)
        with self.assertRaises(LuaError):
            self.run_reads(TILT_OF_SOURCE.replace(TILT_OF_BODY, EULER_BODY, 1))


class RiderLeanNullReadTests(unittest.TestCase):
    """FIX(test-lines-null-reads) T3BackEndServer#1656: a rider-lean handle is kept across frames; its read looks at
    the part again first and reads nothing from a part that is gone."""
    start = client.VehicleClientTests.start
    assert_healthy = client.VehicleClientTests.assert_healthy
    GUARD = "   assert(here(c),'rider lean part')\n"

    GONE = """
    drive();cycle(false);negotiate()
    local row=visible[42]
    local cap=object()
    function cap:K2_GetComponentRotation() return {Pitch=0,Yaw=0,Roll=0} end
    row.pawn.RootComponent=cap
    row.model=row.model or {}
    function row.model.offset() return {Pitch=0,Yaw=-90,Roll=0} end
    rotationReads=0
    function root:K2_GetComponentRotation() rotationReads=rotationReads+1;return {Pitch=0,Yaw=-90,Roll=0} end
    function root:K2_GetComponentLocation() return {X=0,Y=0,Z=0} end
    tick({});lean(0)
    local h=stationView.riderLean(42)
    assert(h and h.read(),'no read of the shown model')
    local n=rotationReads
    root.dead=true
    local ok,why=pcall(h.read)
    assert(rotationReads==n,'read the rotation of a part that is gone')
    assert(not ok and tostring(why):find('rider lean part',1,true),'no refusal: '..tostring(why))
    """

    def run_gone(self):
        run = self.start(SETUP + CAPTURE)
        real = self.lua.execute((client.RUNTIME / 'asset_pack_shapes.lua').read_text('utf-8'))
        shapes = self.lua.globals().env.shapes
        for name in ('rotator_quat', 'quat_mul', 'rotate', 'tilt_of'):
            shapes[name] = real[name]
        run(self.GONE)

    def test_guard_a_kept_handle_reads_nothing_from_a_part_that_is_gone(self):
        self.run_gone()

    def test_undo_proof_the_gone_guard_fails_without_the_check(self):
        path = client.RUNTIME / 'vehicle_nozzles.lua'
        source = path.read_text('utf-8')
        self.assertEqual(source.count(self.GUARD), 1)
        with patch.dict(client.RUNTIME_SOURCE_OVERRIDE, {path.name: source.replace(self.GUARD, '', 1)}):
            with self.assertRaises(LuaError):
                self.run_gone()
