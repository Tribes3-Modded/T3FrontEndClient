"""Visual publication and the seat-confirmed local pilot model (#258, backend #890)."""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime


FLEET_SOURCE = Path(__file__).resolve().parent / 'runtime-fixes' / 'vehicle_fleet.lua'
MODEL = Path(__file__).resolve().parent / 'runtime-fixes/vehicle_model.lua'
FIXTURE = """
function object(name)
 local o={name=name}
 function o:GetAddress() return self end
 function o:GetFullName() return self.name end
 function o:GetWorld() return self.world or world end
 function o:HasAuthority() return self.authority==true end
 return o
end
function FName(name) return {ToString=function() return name end} end
local cls=object('Class /Script/Engine.SkeletalMeshActor')
local base='/Game/Community/AssetPacks/TA/VEH/Test/'
local assets={}
function StaticFindObject(path)
 if path=='/Script/Engine.SkeletalMeshActor' then return cls end
 local kind=path==base..'Ship.Ship' and 'SkeletalMesh ' or 'MaterialInstanceConstant '
 assets[path]=assets[path] or object(kind..path)
 return assets[path]
end
world,pc,ps,p,sys=object(),object(),object(),object(),object()
function sys:IsStandalone() return self.solo==true end
function sys:IsServer() return self.server==true end
function pc:IsLocalPlayerController() return not self.remote end
pc.PlayerState,pc.Pawn,pc.AcknowledgedPawn=ps,p,p
ps.PawnPrivate,ps.r_TeamId,ps.r_bDead=p,2,false
p.PlayerState,p.Controller,p.bReplicates=ps,pc,true
p.RootComponent=object()
p.CapsuleComponent=p.RootComponent
function p.RootComponent:GetOwner() return p end
function p.RootComponent:GetAttachParent() return self.parent end
function p:GetClass() return object('Class /Script/Engine.Character') end
function p:GetLocalRole() return self.role or 2 end
function p:K2_GetActorLocation() return {X=10,Y=20,Z=30} end
function world:SpawnActor(class,at,r)
 assert(class==cls and at.X==10 and at.Y==20 and at.Z==30)
 local a,c=object('SkeletalMeshActor /Engine/Transient.Ship'),object()
 last=a
 a.authority,a.bReplicates,a.bReplicateMovement,a.bOnlyRelevantToOwner=true,false,false,false
 a.SkeletalMeshComponent,a.RootComponent=c,c
 function a:GetClass() return cls end
 function a:SetOwner(o) self.owner=o end
 function a:GetOwner() return self.owner end
 function a:GetAttachParentActor() return c.parent and c.parent:GetOwner() end
 function a:GetActorEnableCollision() return self.collision end
 function a:SetActorEnableCollision(value) self.collision=value end
 function a:K2_DestroyActor() assert(not self.dead);self.dead=true end
 function a:SetReplicates(value)
  assert(self.bAlwaysRelevant and self.bOnlyRelevantToOwner==false)
  self.bReplicates=value
 end
 function a:SetReplicateMovement(value) self.bReplicateMovement=value end
 function a:ForceNetUpdate() self.forced=true end
 function c:K2_AttachToComponent(anchor,socket)
  if fault=='attach' then return false end
  self.parent,self.socket=anchor,socket
  return true
 end
 function c:GetAttachParent() return self.parent end
 function c:GetAttachSocketName() return self.socket end
 function c:K2_SetRelativeLocation(v) self.RelativeLocation=v end
 function c:K2_SetRelativeRotation(v) self.RelativeRotation=v end
 function c:SetRelativeScale3D(v) self.RelativeScale3D=v end
 function c:GetCollisionEnabled() return self.collision end
 function c:SetCollisionEnabled(value) self.collision=value end
 function c:GetSkeletalMeshAsset() return self.mesh end
 function c:SetSkeletalMeshAsset(v) self.mesh=v end
 function c:GetMaterial(i) return self.paint end
 function c:SetMaterial(i,v) if fault~='paint' then self.paint=v end end
 function c:SetVisibility(shown,children) assert(shown and not children);self.shown=shown end
 return a
end
env={id=3,host=false,player=true,pc=pc,prefix='TA_VEH_046ff924_',
     scope=function() return sys end,valid=function(o) return o and not o.dead end,report=function() end,
     choice={spec={role='scout_flier',mesh=base..'Ship',paints={base..'Paint'},scale=1.92},
             seats={Seat_Driver={name='Seat_Driver'}}}}
"""


class VehicleModelTests(unittest.TestCase):
    def setUp(self):
        lua = LuaRuntime()
        lua.execute(FIXTURE)
        lua.globals().model = lua.execute(MODEL.read_text(encoding='utf-8'))(lua.globals().env)
        self.run_lua = lua.execute

    def fleet(self):
        self.run_lua(self.FLEET)

    FLEET = """
            env.rows={packs={{id='TA-VEH',sha256='046ff924'..string.rep('e',56)}}}
            actors={}
            function FindAllOf() return actors end
            fleet=dofile('runtime-fixes/vehicle_fleet.lua')(env,{env.choice},dofile('runtime-fixes/vehicle_model.lua'))
            fleet.prepare(world)
            function receive() return fleet.pilot(pc,p,3,2,'scout_flier') end
            function addReplica(id)
             local a=world:SpawnActor(StaticFindObject('/Script/Engine.SkeletalMeshActor'),p:K2_GetActorLocation())
             local c=a.RootComponent
             a.authority,a.bReplicates,a.owner=false,true,p
             c.parent,c.socket=p.RootComponent,FName(env.prefix..'scout_flier_T2_I'..id)
             c.RelativeLocation,c.RelativeRotation,c.RelativeScale3D={X=0,Y=0,Z=0},{Pitch=0,Yaw=-90,Roll=0},{X=1.92,Y=1.92,Z=1.92}
             table.insert(actors,a)
             return a
            end
        """

    # FIX(vehicle-tilt-readback) T3BackEndServer#1204: the Starter's own Grav Cycle mesh, tilted to the hover's most (32)
    # at every bank, reads back a hair over it (as test_vehicle_tilt_readback.py's scene, in single precision); the
    # fleet keeps the ride's row, so the Starter goes on driving and confirming its seat.
    LIMIT = """
        local function f(x) return (string.unpack('f',string.pack('f',x))) end
        function readback(r)
         local h=f(math.pi/360)
         local sp,cp=f(math.sin(f(r.Pitch*h))),f(math.cos(f(r.Pitch*h)))
         local sy,cy=f(math.sin(f(r.Yaw*h))),f(math.cos(f(r.Yaw*h)))
         local sr,cr=f(math.sin(f(r.Roll*h))),f(math.cos(f(r.Roll*h)))
         local X,Y,Z,W=f(f(cr*sp*sy)-f(sr*cp*cy)),f(f(-cr*sp*cy)-f(sr*cp*sy)),f(f(cr*cp*sy)-f(sr*sp*cy)),f(f(cr*cp*cy)+f(sr*sp*sy))
         local s=f(f(Z*X)-f(W*Y))
         local d=f(180/math.pi)
         return {Pitch=f(f(math.asin(f(2*s)))*d),Yaw=f(f(math.atan(f(2*f(W*Z+X*Y)),f(1-f(2*f(Y*Y+Z*Z)))))*d),
                 Roll=f(f(math.atan(f(-2*f(W*X+Y*Z)),f(1-f(2*f(X*X+Y*Y)))))*d)}
        end
        fleet.refresh()
        assert(not fleet.pilot(pc,p,3,1,'grav_cycle') and receive())
        fleet.refresh()
        c=last.RootComponent
        function c:K2_SetRelativeRotation(v) self.RelativeRotation=readback(v) end
        over=0
        for i=-200,200 do
         for _,nose in ipairs({32,-32}) do
          local r={Pitch=i/10,Yaw=-90,Roll=nose}
          local back=readback(r).Roll
          if math.abs((back+180)%360-180)>32 then over=over+1 end
          assert(fleet.lookup(p),'no row before the tilt')
          fleet.lookup(p).pilotPose(p,r)
          assert(fleet.lookup(p),'the ride lost its row after a tilt to the limit')
         end
        end
        assert(over>20,'the read-back never went over: '..over)
    """

    # What is set gets no slack: a pose past the limit is not drawn.
    PAST = LIMIT + """
        for _,r in ipairs({{Pitch=0,Yaw=-90,Roll=32.0005},{Pitch=0,Yaw=-90,Roll=-32.0005},{Pitch=32.0005,Yaw=-90,Roll=0}}) do
         local was=c.RelativeRotation
         fleet.lookup(p).pilotPose(p,r)
         assert(c.RelativeRotation==was,'a pose past the limit was drawn')
        end
    """

    # FIX(vehicle-row-lost-said) T3BackEndServer#1204: a ride's row that drops out of the fleet says so once, with its
    # reason (here: the read-back slack taken out, so the tilt at the limit loses the row as on DMW's ride 1).
    ROW_LOST = '''
        reports={}
        env.report=function(s) reports[#reports+1]=s end
    ''' + LIMIT.split('        over=0')[0] + '''
        local dropped=false
        for i=-200,200 do
         for _,nose in ipairs({32,-32}) do
          local row=fleet.lookup(p)
          if row then row.pilotPose(p,{Pitch=i/10,Yaw=-90,Roll=nose}) else dropped=true;fleet.refresh() end
         end
        end
        for _=1,5 do fleet.lookup(p);fleet.refresh();fleet.lookup(p) end
        assert(dropped,'the scene proves nothing: the row never dropped')
        local said={}
        for _,s in ipairs(reports) do if s:find('^VEHICLE_ROW_LOST|') then said[#said+1]=s end end
        assert(#said==1,'a dropped row was not reported once: '..#said)
        assert(said[1]:match('^VEHICLE_ROW_LOST|%d+|local|.+'),said[1])
    '''

    def grav_cycle_scene(self, model=None, fleet=None):
        lua = LuaRuntime()
        lua.execute(FIXTURE.replace("role='scout_flier'", "role='grav_cycle'"))
        source = model or MODEL.read_text(encoding='utf-8')
        lua.globals().modelFactory = lua.execute(source)
        lua.globals().model = lua.globals().modelFactory(lua.globals().env)
        lua.globals().fleetFactory = lua.execute(fleet or FLEET_SOURCE.read_text(encoding='utf-8'))
        lua.execute(self.FLEET.replace('scout_flier', 'grav_cycle')
                    .replace("dofile('runtime-fixes/vehicle_model.lua')", 'modelFactory')
                    .replace("dofile('runtime-fixes/vehicle_fleet.lua')", 'fleetFactory'))
        return lua

    def no_slack(self):
        source = MODEL.read_text(encoding='utf-8')
        self.assertEqual(source.count('local SLACK=.001'), 1)
        return source.replace('local SLACK=.001', 'local SLACK=0')

    def test_guard_a_ride_row_that_drops_says_why_once(self):
        self.grav_cycle_scene(self.no_slack()).execute(self.ROW_LOST)

    def test_undo_proof_a_silent_drop_fails_the_row_lost_guard(self):
        from lupa.lua54 import LuaError
        source = FLEET_SOURCE.read_text(encoding='utf-8')
        old = "   env.report('VEHICLE_ROW_LOST|'"
        self.assertEqual(source.count(old), 1)
        with self.assertRaisesRegex(LuaError, 'not reported once: 0'):
            self.grav_cycle_scene(self.no_slack(), source.replace(old, "   _=('VEHICLE_ROW_LOST|'")).execute(self.ROW_LOST)
        with self.assertRaisesRegex(LuaError, 'not reported once: [2-9]'):
            self.grav_cycle_scene(self.no_slack(), source.replace('  if not lost[r] then', '  if true then')).execute(self.ROW_LOST)

    def test_guard_a_local_pilot_tilted_to_the_limit_keeps_its_row(self):
        # FIX(vehicle-tilt-readback) T3BackEndServer#1204
        self.grav_cycle_scene().execute(self.LIMIT)

    def test_guard_a_local_pilot_pose_past_the_limit_is_not_drawn(self):
        # FIX(vehicle-tilt-readback) T3BackEndServer#1204
        self.grav_cycle_scene().execute(self.PAST)

    def test_undo_proof_without_the_readback_slack_the_ride_loses_its_row(self):
        from lupa.lua54 import LuaError
        source = MODEL.read_text(encoding='utf-8')
        for old, new in (('local SLACK=.001', 'local SLACK=0'),
                         ('Roll=(r.Roll+180)%360-180},SLACK)', 'Roll=(r.Roll+180)%360-180})'),
                         ('  local limit=32+(slack or 0)', '  local limit=32+SLACK')):
            with self.subTest(undo=old):
                self.assertEqual(source.count(old), 1)
                with self.assertRaisesRegex(LuaError, 'lost its row|past the limit was drawn'):
                    self.grav_cycle_scene(source.replace(old, new)).execute(self.PAST)

    # FIX(vehicle-nozzles-local-visual) T3BackEndServer#944: (d) what vehicle_nozzles.lua allowed() admits this
    # player's own model by: spawned here, not replicated, no collision, and a row that carries pilotPose.
    OWN_MODEL = """
            fleet.refresh()
            assert(receive(),'no seat receipt')
            fleet.refresh()
            local row=fleet.lookup(p)
            assert(row and row.actor==last,'the own ride has no local model row')
            assert(last:HasAuthority() and last.bReplicates==false,'the own model is not a local, unreplicated actor')
            assert(last:GetActorEnableCollision()==false,'the own model collides')
            assert(type(row.pilotPose)=='function','the own model row has no pilotPose')
    """

    def own_model_scene(self, fleet=None):
        lua = LuaRuntime()
        lua.execute(FIXTURE)
        lua.globals().modelFactory = lua.execute(MODEL.read_text(encoding='utf-8'))
        lua.globals().model = lua.globals().modelFactory(lua.globals().env)
        lua.globals().fleetFactory = lua.execute(fleet or FLEET_SOURCE.read_text(encoding='utf-8'))
        lua.execute(self.FLEET.replace("dofile('runtime-fixes/vehicle_model.lua')", 'modelFactory')
                    .replace("dofile('runtime-fixes/vehicle_fleet.lua')", 'fleetFactory'))
        return lua

    def test_guard_the_own_model_is_what_the_moving_parts_admit(self):
        self.own_model_scene().execute(self.OWN_MODEL)

    def test_undo_proof_a_row_without_pilot_pose_fails_the_own_model_guard(self):
        from lupa.lua54 import LuaError
        source = FLEET_SOURCE.read_text(encoding='utf-8')
        old = '     r.actor,r.pilotPose,localRow=actor,r.model.pilotPose,r'
        self.assertEqual(source.count(old), 1)
        with self.assertRaisesRegex(LuaError, 'has no pilotPose'):
            self.own_model_scene(source.replace(old, '     r.actor,localRow=actor,r')).execute(self.OWN_MODEL)

    def test_confirmed_pilot_yields_to_late_replica(self):
        self.fleet()
        self.run_lua("""
            fleet.refresh()
            assert(not last and not fleet.lookup(p))
            p.RootComponent.parent=object()
            assert(not receive())
            p.RootComponent.parent=nil
            pc.AcknowledgedPawn=object()
            assert(not receive())
            pc.AcknowledgedPawn=p
            assert(not fleet.pilot(pc,p,3,1,'scout_flier') and receive())
            fleet.refresh()
            local visual=last
            assert(fleet.lookup(p).actor==visual and not visual.bReplicates)
            local bank={Pitch=20,Yaw=-90,Roll=0}
            fleet.lookup(p).pilotPose(p,bank)
            assert(visual.RootComponent.RelativeRotation==bank)
            function visual.RootComponent:GetOwner() return visual end
            p.RootComponent.AttachChildren={visual.RootComponent,GetArrayNum=function() return 1 end}
            actors={visual}
            fleet.refresh()
            assert(fleet.lookup(p).actor==visual and not visual.dead)
            local real=addReplica(3)
            fleet.refresh()
            assert(visual.dead and fleet.lookup(p).actor==real and not receive())
            assert(not fleet.lookup(p).pilotPose)
            fleet.close()
            assert(not real.dead and not fleet.lookup(p))
        """)

    def test_pilot_retries_transient_fit_within_original_deadline(self):
        self.fleet()
        self.run_lua("""
            assert(fleet.pilot(pc,p,3,2,'scout_flier',14))
            pc.AcknowledgedPawn=nil
            fleet.refresh(1)
            assert(not last)
            pc.AcknowledgedPawn=p
            fault='paint'
            fleet.refresh(2)
            local failed=last
            assert(failed.dead and not fleet.lookup(p))
            fault=nil
            fleet.refresh(2.25)
            assert(last==failed)
            fleet.refresh(2.5)
            assert(last~=failed and fleet.lookup(p).id==3)
            fleet.refresh(15)
            assert(fleet.lookup(p).id==3)
            fleet.close()
            assert(last.dead)
        """)
        self.fleet()
        self.run_lua("""
            assert(fleet.pilot(pc,p,4,2,'scout_flier',6))
            fault='attach'
            fleet.refresh(5.6)
            local failed=last
            fault=nil
            fleet.refresh(6.2)
            assert(failed.dead and last==failed and not fleet.lookup(p))
        """)

    # FIX(vehicle-board-receipt) T3BackEndServer#1231: a receipt for a vehicle id seen before is taken only for the
    # vehicle this player asked to board, and never lowers the newest id seen.
    SAME_AGAIN = """
            assert(fleet.pilot(pc,p,5,2,'scout_flier'))
            assert(not fleet.pilot(pc,p,5,2,'scout_flier'),'an old receipt replayed')
            assert(not fleet.pilot(pc,p,3,2,'scout_flier',nil,4),'a receipt for another vehicle than the one asked for')
            assert(fleet.pilot(pc,p,3,2,'scout_flier',nil,3),'getting back on vehicle 3 was refused')
            assert(not fleet.pilot(pc,p,4,2,'scout_flier'),'the newest id seen went down')
            assert(fleet.pilot(pc,p,6,2,'scout_flier'))
    """

    def test_guard_a_vehicle_seen_before_takes_a_receipt_only_when_asked(self):
        self.fleet()
        self.run_lua(self.SAME_AGAIN)

    def test_undo_proof_the_same_vehicle_guard_fails_without_its_fix(self):
        from lupa.lua54 import LuaError
        source = FLEET_SOURCE.read_text(encoding='utf-8')
        for old, new, says in (('(id<=highWater and id~=asked)', 'id<=highWater', 'getting back on'),
                               ('(id<=highWater and id~=asked)', 'false', 'replayed'),
                               ('receipt,highWater=r,math.max(highWater,id)', 'receipt,highWater=r,id', 'went down')):
            with self.subTest(undo=old, new=new):
                self.assertEqual(source.count(old), 1)
                changed = source.replace(old, new)
                self.assertNotIn(']==]', changed)
                self.run_lua(self.FLEET.replace("dofile('runtime-fixes/vehicle_fleet.lua')",
                                                'load([==[' + changed + ']==])()'))
                with self.assertRaisesRegex(LuaError, says):
                    self.run_lua(self.SAME_AGAIN)

    def test_no_reuse_after_pawn_loss_or_ambiguous_replication(self):
        self.fleet()
        self.run_lua("""
            assert(receive())
            fleet.refresh()
            local visual=last
            pc.Pawn=object()
            assert(not fleet.lookup(p))
            fleet.refresh()
            pc.Pawn=p
            assert(visual.dead and not receive())
            fleet.refresh()
            assert(not fleet.lookup(p) and last==visual)
            local x,y=addReplica(4),addReplica(4)
            assert(fleet.pilot(pc,p,4,2,'scout_flier'))
            fleet.refresh()
            assert(not fleet.lookup(p) and not x.dead and not y.dead and last==y)
            actors={}
            fleet.refresh()
            assert(not fleet.lookup(p) and last==y)
        """)

    # FIX(vehicle-passenger-receipt) T3BackEndServer#1231: p becomes another player's hull, a simulated proxy here; the
    # player sits in a stand-in the host attached to that hull's capsule at 'Passenger'.
    RIDER = """
            p.PlayerState,p.Controller,p.role=object(),object(),1
            seat=object();seat.bReplicates,seat.PlayerState,seat.Controller,seat.on=true,ps,pc,p
            seat.RootComponent=object();seat.CapsuleComponent=seat.RootComponent
            function seat:GetClass() return object('Class /Script/Engine.Character') end
            function seat:GetAttachParentActor() return self.on end
            function seat.RootComponent:GetAttachParent() return seat.on and seat.on.RootComponent end
            function seat.RootComponent:GetAttachSocketName() return FName(seat.socket or 'Passenger') end
            pc.Pawn,pc.AcknowledgedPawn,ps.PawnPrivate=seat,seat,seat
            assert(not model.localPilot(p,2),'drawn for a driver who is not driving')
            local function reject(obj,key,value,why)
             local prior=obj[key];obj[key]=value
             assert(not model.localPilot(p,2,'passenger'),'drawn for '..why)
             obj[key]=prior
            end
            reject(seat,'on',object(),'a seat on another hull')
            reject(seat,'socket','Seat_Driver','a seat not named Passenger')
            reject(p,'role',2,'a hull this player owns')
            reject(pc,'AcknowledgedPawn',object(),'an unacknowledged seat')
            reject(ps,'PawnPrivate',object(),'a seat that is not the player state pawn')
            reject(ps,'r_bDead',true,'a dead player')
            reject(seat,'Controller',object(),'a seat another controller holds')
            assert(last==nil,'a model was spawned for a refused seat')
            local a=model.localPilot(p,2,'passenger')
            assert(a,'the passenger seat drew nothing')
            assert(a.RootComponent.parent==p.RootComponent and model.find(p,a)==a.RootComponent)
            seat.on=object()
            assert(not model.find(p,a),'the model stayed bound after the seat left the hull')
    """

    def test_guard_a_passenger_draws_the_hull_its_seat_is_attached_to(self):
        self.run_lua(self.RIDER)

    def test_undo_proof_the_passenger_draw_guard_fails_without_its_fix(self):
        from lupa.lua54 import LuaError, LuaRuntime as Runtime
        source = MODEL.read_text(encoding='utf-8')
        for old, new, says in (
                ("   if seat=='passenger' then assert(rider(sys,pawn,t),'invalid_vehicle_rider')\n",
                 "   if seat=='passenger' then\n", 'drawn for a seat on another hull|spawned for a refused seat'),
                ("  if localVisual and localVisual.seat=='passenger' then return rider(sys,pawn,t) end\n", "",
                 'drew nothing')):
            with self.subTest(undo=old):
                self.assertEqual(source.count(old), 1)
                lua = Runtime()
                lua.execute(FIXTURE)
                lua.globals().model = lua.execute(source.replace(old, new))(lua.globals().env)
                with self.assertRaisesRegex(LuaError, says):
                    lua.execute(self.RIDER)

    def test_local_pilot_requires_live_possession(self):
        self.run_lua("""
            assert(not model.localPilot(p,1))
            local function reject(obj,key,value)
                local prior=obj[key]
                obj[key]=value
                assert(not model.localPilot(p,2),key)
                obj[key]=prior
            end
            reject(env,'id',0)
            reject(env,'player',false)
            reject(sys,'solo',true)
            reject(sys,'server',true)
            reject(pc,'authority',true)
            reject(pc,'remote',true)
            reject(pc,'Pawn',object())
            reject(pc,'AcknowledgedPawn',object())
            reject(ps,'PawnPrivate',object())
            reject(ps,'r_bDead',true)
            reject(ps,'bOnlySpectator',true)
            reject(p,'PlayerState',object())
            reject(p,'Controller',object())
            reject(p,'world',object())
            reject(p,'bReplicates',false)
            reject(p,'role',1)
            assert(last==nil)
        """)

    def test_local_pilot_fits_and_releases_after_pawn_loss(self):
        self.run_lua("""
            local a=assert(model.localPilot(p,2))
            assert(a==last and a.owner==p and not a.bReplicates and not a.bReplicateMovement)
            local c=a.RootComponent
            assert(c.parent==p.RootComponent and c.socket:ToString()=='TA_VEH_046ff924_scout_flier_T2_I3')
            assert(c.RelativeScale3D.X==1.92 and c.RelativeRotation.Yaw==-90)
            assert(c.mesh and c.paint and c.shown and a.collision==false and c.collision==0)
            assert(model.find(p,a)==c and model.team()==2 and not model.accepts(world,a,p))
            assert(not model.localPilot(p,2) and last==a)
            pc.Pawn=object()
            assert(not model.find(p,a))
            p.dead=true
            a.owner,c.parent=nil,nil
            assert(model.release() and a.dead and not model.team())
        """)

    def test_failed_fit_and_foreign_cleanup(self):
        self.run_lua("""
            for _,failure in ipairs({'attach','paint'}) do
                fault=failure
                assert(not model.localPilot(p,2) and last.dead and not model.team())
            end
            fault=nil
            local a=assert(model.localPilot(p,2))
            a.bReplicates=true
            assert(not model.release() and not a.dead)
            a.bReplicates=false
            a.owner=object()
            assert(not model.release() and not a.dead)
            a.owner=p
            assert(model.release() and a.dead)
        """)

    def test_host_relevance_before_replication(self):
        self.run_lua("""
            env.host,sys.server,p.authority=true,true,true
            model.prepare(world)
            assert(not model.localPilot(p,2))
            model.publish(p,2)
            assert(last.bReplicates and last.bReplicateMovement and last.forced and not last.RootComponent.mesh)
            assert(model.release() and last.dead)
        """)
