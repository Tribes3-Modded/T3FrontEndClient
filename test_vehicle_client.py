"""Offline TA-VEH player runtime. Fake native actors, replication and clock, real station tick."""
from pathlib import Path
import re
import unittest
import unittest.mock

from lupa.lua54 import LuaRuntime

from asset_pack_contract import TA_VEHICLE_PACK


RUNTIME = Path(__file__).resolve().parent / 'runtime-fixes'
MODULES = ('runtime', 'station', 'ground', 'client', 'driver', 'controls', 'hover', 'flight', 'motion', 'view', 'hud', 'lights', 'nozzles', 'audio', 'debris', 'blast', 'shot', 'mounts',
           'shot_log')
FIXTURE = r"""
function object()
 local o={}
 function o:GetAddress() return self end
 function o:GetWorld() return self.world or world end
 function o:HasAuthority() return self.authority==true end
 function o:GetFullName() return self.name or '/Engine/Transient.fixture' end
 function o:GetParent() return self.parent end
 return o
end
world,gs,sys,clock,pc,ps,p=object(),object(),object(),object(),object(),object(),object()
function sys:IsServer() return false end
function sys:IsStandalone() return false end
now,live,keys,events,actions=0,true,{},{},{}
phase,ended='GamePhase.GameplayStartPhase',false
function gs:HasMatchEnded() return ended end
gs.r_GameplayPhaseInfo={Phase={TagName={ToString=function() return phase end}}}
function clock:GetTimeSeconds(w) assert(w==world);return now end
function clock:IsGamePaused() return false end
-- One runtime timer, plus one more for the exit view that outlives a stopped runtime (#1107).
function ExecuteInGameThreadWithDelay(ms,fn)
 assert(ms==16 or ms==1)
 if scheduled==nil then delay=ms;scheduled=fn else assert(side==nil,'two extra timers');side=fn end
 return 1
end
function tick(down,dt)
 keys=down or {};now=now+(dt or .2)
 local run,extra=scheduled,side;scheduled,side=nil,nil
 assert(run or extra,'scheduled tick missing')
 if run then run() end
 if extra then extra() end
end
function report(message)
 events[#events+1]=message
 if message:match('^VEHICLE_ACTION|') then actions[#actions+1]=message end
end
function FName(key) return key end
function FText(text) return text end
ps.r_TeamId,ps.r_bDead=2,false
pc.Pawn,pc.PlayerState,pc.target=p,ps,p
p.bInitialized,p.PlayerState,p.Controller=true,ps,pc
p.pos={X=-1210,Y=9000,Z=210}
-- The infantry body as it is once settled after a ride (#1107): detached, walking, collision on.
p.RootComponent=object();function p.RootComponent:GetAttachParent() return self.parent end
p.CharacterMovement={MovementMode=1,Velocity={X=0,Y=0,Z=0}};p.collision=true
function p.CharacterMovement:StopMovementImmediately() self.stops=(self.stops or 0)+1;self.Velocity={X=0,Y=0,Z=0} end
-- The body's capsule, as a TA medium's: the station's touch cylinder (vehicle_runtime env.touching) reaches it.
p.CapsuleComponent=object()
function p.CapsuleComponent:GetScaledCapsuleRadius() return 42 end
function p.CapsuleComponent:GetScaledCapsuleHalfHeight() return 96 end
-- Teammates on the server's list (vehicle_client taken()); this player alone unless a test adds more.
teammates={ps}
function ps:GetPawn() return pc.Pawn end
gs.PlayerArray={ForEach=function(_,fn) for i,s in ipairs(teammates) do fn(i,{get=function() return s end}) end end}
function p:GetActorEnableCollision() return self.collision end
function p:K2_GetActorLocation() return self.pos end
function pc:IsLocalPlayerController() return not self.remote end
-- UE counts move-input holds: each true adds one, each false takes one away.
function pc:IsMoveInputIgnored() return self.ignoreMove or (self.moveHolds or 0)>0 end
function pc:SetIgnoreMoveInput(on) self.moveHolds=math.max((self.moveHolds or 0)+(on and 1 or -1),0) end
function pc:IsLookInputIgnored() return self.ignoreLook end
function pc:IsInputKeyDown(key) return keys[key.KeyName]==true end
function pc:WasInputKeyJustPressed(key) return false end
function pc:SetControlRotation(rot) self.rotation=rot end
function pc:GetViewTarget() return self.target end
function pc:SetViewTargetWithBlend(a) self.target=a end
-- The engine calls a UFunction with exactly its parameters and refuses any other count (UE4SS: "UFunction expected 1
-- parameters, received 2"); these fakes of engine calls do the same, so an extra value fails here as in the game (#1642).
function engine(o,counts)
 for name,n in pairs(counts) do
  local f=assert(rawget(o,name),name)
  o[name]=function(self,...)
   local got=select('#',...)
   if got~=n then error('UFunction expected '..n..' parameters, received '..got,2) end
   return f(self,...)
  end
 end
 return o
end
engine(pc,{SetViewTargetWithBlend=5})

-- A foreign overlay is discovered before the local player's. Only the latter can be used.
local overlay,foreign,panel,canvas,textClass,cameraClass=object(),object(),object(),object(),object(),object()
cameraClass.name='Class /Script/Engine.CameraActor'
-- The screen (UMG WidgetLayoutLibrary) and the axis the game keeps the field of view on (LocalPlayer, 1: the width).
layout,viewport=object(),{1920,1080}
function layout:GetViewportSize(controller) assert(controller==pc);return {X=viewport[1],Y=viewport[2]} end
engine(layout,{GetViewportSize=1})
pc.Player={AspectRatioAxisConstraint=1}
local types={['/Script/Engine.Default__KismetSystemLibrary']=sys,['/Script/Engine.Default__GameplayStatics']=clock,
 ['/Script/UMG.CanvasPanel']=canvas,['/Script/UMG.TextBlock']=textClass,['/Script/Engine.CameraActor']=cameraClass,
 ['/Script/UMG.Default__WidgetLayoutLibrary']=layout}
function StaticFindObject(path) return assert(types[path],path) end
function FindAllOf(name) assert(name=='UI_Game_Overlays_C');return noHud and {} or {foreign,overlay} end
function overlay:GetOwningPlayer() return pc end
function foreign:GetOwningPlayer() return object() end
overlay.Flags=object();overlay.Flags.parent=panel;foreign.Flags=overlay.Flags
function panel:IsA(cls) return cls==canvas end
function panel:AddChildToCanvas(widget)
 assert(widget==label);widget.parent=self
 local slot=object()
 for _,k in ipairs({'SetAnchors','SetAlignment','SetAutoSize','SetPosition','SetZOrder'}) do
  slot[k]=function()end
 end
 return slot
end
function StaticConstructObject(cls,owner)
 assert(cls==textClass and owner==overlay and (not label or not label.parent))
 label=object();label.Font={}
 for _,k in ipairs({'SetJustification','SetFont','SetColorAndOpacity','SetShadowColorAndOpacity','SetShadowOffset'}) do
  label[k]=function()end
 end
 function label:SetVisibility(v) assert(v==4) end
 function label:SetText(text) self.text=text end
 function label:RemoveFromParent() self.parent=nil end
 return label
end
function world:SpawnActor(cls)
 assert(cls==cameraClass)
 local c=object();camera=c;c.RootComponent=object();c.CameraComponent=object()
-- UE 5.3 CameraActor.cpp: every CameraActor starts with its picture held to 16:9.
c.CameraComponent.bConstrainAspectRatio=true
-- vehicle-camera-framing: the camera's own AspectRatio (UE 5.3 CameraComponent.h default 16:9), or a test's.
c.CameraComponent.AspectRatio=cameraAspect or 16/9
 function c:SetActorEnableCollision(value) assert(not value) end
 function c.RootComponent:K2_AttachToComponent(parent) self.parent=parent;return true end
 function c.RootComponent:GetAttachParent() return self.parent end
 function c.RootComponent:K2_SetRelativeLocation(loc) self.loc=loc end
 function c.RootComponent:K2_SetRelativeRotation(rot) self.rot=rot end
 function c.CameraComponent:SetFieldOfView(fov) self.fov=fov end
 function c:K2_DestroyActor() assert(not self.dead);self.dead=true end
 engine(c,{SetActorEnableCollision=1,K2_DestroyActor=0})
 engine(c.RootComponent,{K2_AttachToComponent=6,K2_SetRelativeLocation=4,K2_SetRelativeRotation=4})
 engine(c.CameraComponent,{SetFieldOfView=1})
 return c
end

-- Simulate two replicated vehicles without a game, asset loader, physics scene or network.
visible,drops,groundReleased={},0,0
function vehicle(id,role)
 local a,v=object(),object()
 a.RootComponent=object();a.RootComponent.RelativeRotation={Pitch=0,Yaw=-90,Roll=0}
 function a:GetOwner() return v end
 v.PlayerState,v.Controller,v.CharacterMovement,v.RootComponent=ps,pc,object(),object()
 v.CharacterMovement.MovementMode=5
 function v:K2_GetActorRotation() return {Yaw=self.yaw or 0} end
 -- The rotation the host last replicated (vehicle-seat-heading-replicated): the hull's own, as nothing turns it here.
 v.ReplicatedMovement=setmetatable({},{__index=function(_,k) if k=='Rotation' then return {Pitch=0,Yaw=v.yaw or 0,Roll=0} elseif k=='Location' then return v:K2_GetActorLocation() end end})
 function v.CharacterMovement:StopMovementImmediately() self.stopped=true end
 function v:K2_GetActorLocation() return {X=100,Y=200,Z=130} end
 function v:GetVelocity() return {X=0,Y=0,Z=0} end
 function v:AddMovementInput(d,scale,force) assert(scale==1 and not force);self.input=d end
 visible[id]={id=id,team=2,pawn=v,actor=a,role=role}
 return v
end
function possess(v) pc.Pawn,pc.target=v,v end
function crewVehicle(id,role)
 local hull=vehicle(id,role)
 hull.PlayerState,hull.Controller=object(),object()
 hull.PlayerState.r_TeamId=2
 hull.pos={X=p.pos.X,Y=p.pos.Y,Z=p.pos.Z}
 function hull:K2_GetActorLocation() return self.pos end
 function hull:GetVelocity() return {X=0,Y=self.speed or 0,Z=0} end
 local row=visible[id]
 row.actor.RootComponent.AttachChildren={GetArrayNum=function(self)return #self end}
 row.model={passengerAnchor=function(v) assert(v==hull);return row.actor.RootComponent end}
 return hull
end
function ride(id)
 local row=visible[id]
 local seat,root=object(),object()
 seat.PlayerState,seat.Controller,seat.bReplicates=ps,pc,true
 seat.RootComponent,seat.CapsuleComponent,seat.CharacterMovement=root,root,object()
 seat.CharacterMovement.MovementMode=0
 function seat:GetClass() return {GetFullName=function()return 'Class /Script/Engine.Character' end} end
 function seat:GetAttachParentActor() return row.actor end
 root.parent,root.socket=row.actor.RootComponent,'Passenger'
 function root:GetAttachParent() return self.parent end
 function root:GetAttachSocketName() return {ToString=function()return self.socket end} end
 root.parent.AttachChildren[1]=root
 possess(seat)
 return seat
end
modules.model=function()end
modules.fleet=function()
 return {prepare=function(w) assert(w==world) end,refresh=function() return visible end,
   lookup=function(v)
    for _,row in pairs(visible) do if row.pawn==v then return row,row.actor.RootComponent end end
   end}
end
modules.spawn=function(ctx)
 assert(ctx.replica)
 return {bind_replica=function(v)
  local body=object()
  function body:K2_SetRelativeRotation(rot) self.rot,self.RelativeRotation=rot,rot end
  local hull={body=body,boxes={}}
  for i,b in ipairs(v.parts or {{extent={X=60,Y=50,Z=40}}}) do
   local box=object()
   function box:GetOwner()return b.owner or v end
   function box:GetCollisionEnabled()return 1 end
   function box:K2_GetComponentLocation()
    local pos=v:K2_GetActorLocation()
    return {X=pos.X+(b.x or 0),Y=pos.Y+(b.y or 0),Z=pos.Z+(b.z or 0)}
   end
   function box:K2_GetComponentRotation()return {Pitch=b.pitch or 0,Yaw=b.yaw or 0,Roll=b.roll or 0} end
   hull.boxes[i]={component=box,extent=b.extent}
  end
  return hull
 end,unbind_replica=function() drops=drops+1;return true end}
end
local groundFactory=modules.ground
modules.ground=function(ctx,rangeOnly)
 if rangeOnly then return groundFactory(ctx,true) end
 return function()return 0 end,function()groundReleased=groundReleased+1 end,
        function(a,b,boxes,delta)
         assert(a==pc.Pawn and b==pc.Pawn)
         if delta.tilt then
          assert(delta.tilt.from.Yaw and delta.tilt.to.Roll)
          if loseSeat then pc.Pawn=p end
          return blockTilt==true
         end
         checkedDelta=delta
         if (delta.yaw or 0)~=0 then turnDelta=delta end
         return wall==true
        end
end
-- UE4SS's hooks, for a module that hooks when it loads (the shot log on the test channel): recorded here, never
-- called. A test that drives hooks defines its own RegisterHook after this.
fixtureHooks={}
function RegisterHook(path,before,after) fixtureHooks[#fixtureHooks+1]={path=path};return #fixtureHooks,#fixtureHooks end
function UnregisterHook(path,pre,post) if fixtureHooks[pre] then fixtureHooks[pre].gone=true end end
function loadfile(path)
 local key=assert(path:match('^fixture/vehicle_([a-z_]+)%.lua$'))
 return function()return assert(modules[key],key)end
end
-- client.lua gives shot_stops (test-hit-counts) whenever test_logging is on: the one shared stop registration.
env={test_logging=true,shot_stops=function(fn) return function() end end,infantry=function(pawn)return pawn==p end,valid=function(o)return type(o)=='table' and not o.dead end,host=false,world=world,gs=gs,pc=pc,
 player=true,live=function()return live end,scope=function()return sys end,report=report,signature=function()end,
 directory='fixture/',rows={cm_per_unit=1.92,vehicles={choices={},touch={}}},
 shapes={pack_actors=function()return 4,nil,2 end,source_transform=function(frame)return frame end,
  -- Each station's touch cylinder: 60 cm round and 10 cm each way about the station's own point.
  world_shapes=function(role,placement)
   local at=placement.position_cm
   return {{kind='cylinder',location={X=at[1],Y=at[2],Z=at[3]},radius=60,half_height=10}}
  end},
 actors={{id='west',team=1,linked='a',role='vehicle_station',source_transform={position_cm={0,0,0}}},
         {id='b',team=2,linked='east',role='vehicle_pad',source_transform={}},
         {id='east',team=2,linked='b',role='vehicle_station',source_transform={position_cm={-1210,9000,210}}},
         {id='a',team=1,linked='west',role='vehicle_pad',source_transform={}}}}
"""


NOZZLE_FIXTURE = r"""
-- Roll 180 on the mirrored side. A world rotation on the wrong axis or
-- reusing the previously animated transforms would break the readback.
srv=vehicle(4,tank and 'assault_tank' or 'scout_flier')
vehicle(5,'assault_tank');vehicle(6,'grav_cycle')
local a=visible[4].actor
source=a.RootComponent
source.visible=true
local cls,mesh,mat=object(),object(),object()
cls.name='Class /Script/Engine.PoseableMeshComponent'
mesh.name='SkeletalMesh /Game/Community/AssetPacks/TA/VEH/Shrike/SK_VEH_Shrike.SK_VEH_Shrike'
if tank then mesh.name='SkeletalMesh /Game/Community/AssetPacks/TA/VEH/Beowulf/SK_VEH_Beowulf.SK_VEH_Beowulf' end
local find=StaticFindObject
function StaticFindObject(path)
 if path=='/Script/Engine.PoseableMeshComponent' then if not noClass then return cls end;return end
 return find(path)
end
changes,created,vertical=0,0,0
function srv:GetVelocity()return {X=0,Y=0,Z=vertical} end
function source:IsVisible() return self.visible end
function source:SetVisibility(v,kids) assert(not kids);self.visible=v end
function source:GetMaterial(i) assert(i==0 or tank and i==1);return mat end
function source:GetSkeletalMeshAsset() if wrongMesh then return object() end;return mesh end
function source:GetNumBones() return tank and 104 or 24 end
function source:GetBoneName(i)
 if tank then return ({'turretRotate','turretAim','turretTopPivot','turretTopRotate'})[i+1] or 'part'..i end
 return i==7 and 'L_rearEngine' or i==9 and 'R_rearEngine' or 'part'..i
end
local function rest(name)
 local mirror=name=='R_rearEngine'
 local upper=name=='turretTopPivot' or name=='turretTopRotate'
 return {Translation={X=upper and 40 or mirror and -30 or 30,Y=-123,Z=70},
         Rotation={X=mirror and 1 or 0,Y=0,Z=0,W=mirror and 0 or 1},Scale3D={X=1,Y=1,Z=1}}
end
function source:GetRefPoseTransform(i) return rest(self:GetBoneName(i)) end
function ready()
 local count=0
 for _,msg in ipairs(events) do if msg=='VEHICLE_NOZZLES_READY|id=4' then count=count+1 end end
 return count
end
function near(a,b) assert(math.abs(a-b)<.001,tostring(a)..' vs '..tostring(b)) end
function angle(name)
 local rotation=pose.values[name].Rotation
 local q=rest(name).Rotation
 return math.deg(2*math.atan(q.W*rotation.X-q.X*rotation.W,q.W*rotation.W+q.X*rotation.X))
end
function a:AddComponentByClass(klass,manual,transform,defer)
 assert(klass==cls and manual and not defer)
 created=created+1
 pose=object()
 pose.bReplicates=false
 pose.values={}
 function pose:GetOwner() return a end
 function pose:SetVisibility(v,kids) assert(not kids);self.visible=v end
 function pose:IsVisible() return self.visible end
 function pose:SetCollisionEnabled(n) self.collision=n end
 function pose:GetCollisionEnabled() return self.collision end
 function pose:K2_AttachToComponent(parent,name,l,r,s,w)
  assert(parent==source and name=='None' and l==2 and r==2 and s==2 and not w)
  self.parent=parent;return true
 end
 function pose:GetAttachParent() return self.parent end
 function pose:SetSkinnedAssetAndUpdate(o,reset)
  assert(not self.visible and self.collision==0 and reset and o==mesh)
  self.mesh=o
 end
 function pose:GetSkinnedAsset() return self.mesh end
 function pose:GetNumBones() return source:GetNumBones() end
 function pose:SetMaterial(i,m) assert(source:GetMaterial(i)==m);self.paint=m end
 function pose:GetMaterial(i) assert(source:GetMaterial(i));return self.paint end
 function pose:GetBoneIndex(name)
  if missingBone and name=='L_rearEngine' then return -1 end
  for i=0,source:GetNumBones()-1 do if source:GetBoneName(i)==name then return i end end
  return -1
 end
 function pose:GetSocketTransform(name,space)
  if space==3 then
   local r=rest(name)
   if badRef and name=='part23' then r.Translation.Y=-700 end
   return r
  end
  if space==1 then
   local t=rest(name)
   t.Translation.X=72;t.Translation.Y=400
   return t
  end
  assert(space==2)
  return self.values[name] or rest(name)
 end
 if not noSetter then
  function pose:SetBoneTransformByName(name,t,space)
   if tank then
    assert(not self.dead and space==1 and self:GetBoneIndex(name)>=0)
    self.values[name]=t
    return
   end
   assert(not self.dead and space==1 and (name=='L_rearEngine' or name=='R_rearEngine'))
   near(t.Translation.X,rest(name).Translation.X);near(t.Translation.Y,-123);near(t.Translation.Z,70)
   changes=changes+1
   if not ignored and (not stuck or changes<=2) then self.values[name]=t end
  end
 end
 function pose:K2_DestroyComponent(owner) assert(owner==a and not self.dead);self.dead=true end
 return pose
end
"""


def presses(role, ride, count):
    """The actions for count presses of fire, each released: the Grav Cycle's driver, the Shrike's pilot and the
    Beowulf's gunner ('gunner') also let go (backend #926, #927, #1450)."""
    fire, stop = f'VEHICLE_ACTION|fire|{ride}', f'VEHICLE_ACTION|stop|{ride}'
    if role not in ('grav_cycle', 'scout_flier', 'gunner'):
        return [fire] * count
    return [fire, stop] * (count - 1) + [fire]


WEAPON_FIXTURE = """
env.rows.packs={{id='TA-BASE'},{id='TA-VEH',sha256='@digest@'}}
held={LeftMouseButton=true}
function clock:IsGamePaused(w) assert(w==world);return self.paused==true end
modules.shot=function(e,view)
 assert(e==env and view.replica)
 return {shot=function(text,at) shots=(shots or 0)+1;lastShot=text;shotTime=at end,
         tick=function(at) lastFrame=at end,close=function() shotClosed=true end}
end
function mount(id,role,passenger)
 if passenger then crewVehicle(id,role);ride(id) else possess(vehicle(id,role)) end
 tick(held)
 service.health(pc,id..'|0|900|900')
end
""".replace('@digest@', TA_VEHICLE_PACK[1])


PILOT_HANDOFF = WEAPON_FIXTURE + """
function pilot(role)
 local car=vehicle(12,role)
 local row=visible[12]
 row.actor.bReplicates=false
 row.pilotPose=function()end
 car.bReplicates=true
 possess(car)
 pc.AcknowledgedPawn,ps.PawnPrivate=car,car
 tick()
 service.health(pc,'12|0|900|900')
 tick()
 assert(camera and pc.target==camera)
 first=camera
 -- The fleet releases its temporary visual before publishing the verified row.
 row.actor.dead=true
 visible[12]=nil
 local actor=object()
 actor.bReplicates=true
 actor.RootComponent=object()
 actor.RootComponent.RelativeRotation={Pitch=0,Yaw=-90,Roll=0}
 function actor:GetOwner()return car end
 replica={id=12,team=2,pawn=car,actor=actor,role=role}
end
"""


# UE 5.3 restarts a locally possessed Character at its own default movement
# mode. The normal replicated movement-mode field is simulated-proxy only.
RESTART_FIXTURE = r"""
writes=0
function restart(role,passenger,mode)
 if passenger then car=crewVehicle(53,role);seat=ride(53);goal=0
 else car=vehicle(53,role);seat=car;possess(car);goal=5 end
 local root,move=seat.RootComponent,seat.CharacterMovement
 seat.bReplicates,seat.role,seat.CapsuleComponent=true,2,root
 pc.AcknowledgedPawn,ps.PawnPrivate=seat,seat
 move.owner=seat
 function move:GetOwner() return self.owner end
 function root:GetOwner() return seat end
 function seat:GetClass()
  return {GetFullName=function() return self.foreign and 'Class /Script/Valhalla.ValCharacter'
                                   or 'Class /Script/Engine.Character' end}
 end
 function seat:GetLocalRole() return self.role end
 move.MovementMode,move.DefaultLandMovementMode=mode,1
 function move:SetMovementMode(value,custom)
  writes=writes+1
  assert(value==goal and custom==0)
  if explode then error('native rejected') end
  if not refuse then self.MovementMode=value end
 end
end
"""


CAMERA_FIXTURE = """
local ground=modules.ground
probes={}
external=object()
modules.ground=function(ctx)
 local floor,remove,sweep=ground(ctx)
 local function probe(car,from,to)
  assert(car==visible[13].pawn)
  -- vehicle-camera-ta: the probe starts at the seat's pivot on the hull, vehicle-camera-pivot: turned with the hull
  -- as drawn (the actor's root).
  local p=car:K2_GetActorLocation()
  local pv=env.boomPivot(env.boomFor[visible[13].role],visible[13].actor.RootComponent.RelativeRotation)
  local w=math.rad(car:K2_GetActorRotation().Yaw)
  p={X=p.X+pv.X*math.cos(w)-pv.Y*math.sin(w),Y=p.Y+pv.X*math.sin(w)+pv.Y*math.cos(w),Z=p.Z+pv.Z}
  assert(math.abs(from.X-p.X)<1e-6 and math.abs(from.Y-p.Y)<1e-6 and math.abs(from.Z-p.Z)<1e-6)
  local x,y,z=to.X-from.X,to.Y-from.Y,to.Z-from.Z
  heading=math.deg(math.atan(y,x))
  lastHull=car
  probes[#probes+1]=to
  if fault=='missing' then error('no probe') end
  if fault=='reentrant' then pc.target=external end
  local d=math.sqrt(x*x+y*y)
  local t=1
  if wallAt and d>wallAt then t=math.min(t,wallAt/d) end
  if roofAt and z>roofAt then t=math.min(t,roofAt/z) end
  return t
 end
 return floor,remove,sweep,nil,nil,probe
end
"""

# vehicle-camera-framing #1624: a clear wall check for any hull (the framed arm needs one).
FRAME_PROBE = """
local frameGround=modules.ground
modules.ground=function(ctx,rangeOnly)
 if rangeOnly then return frameGround(ctx,true) end
 local floor,remove,sweep=frameGround(ctx)
 return floor,remove,sweep,nil,nil,function() return 1 end
end
"""


# An undo proof's changed copy of a runtime file, read by start() in its place.
RUNTIME_SOURCE_OVERRIDE = {}



# #1642: a call that can give several values (assert gives its message too) as the last argument of an engine call.
SEVERAL_VALUES = re.compile(r'^(assert|pcall|xpcall|select|table\.unpack|unpack|string\.(gsub|find|match))\s*\('
                            r'|^[\w.\[\]]+:(gsub|find|match)\s*\(')


def engine_calls_with_several_values(text, name):
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        code = re.sub(r'--.*$', '', re.sub(r"'(\\.|[^'\\])*'|\"(\\.|[^\"\\])*\"", "''", line))
        for call in re.finditer(r':([A-Z]\w*)\s*\(', code):
            depth, start, last = 0, call.end(), None
            for i in range(call.end(), len(code)):
                c = code[i]
                if c in '([{':
                    depth += 1
                elif c in ')]}':
                    if depth == 0:
                        last = code[start:i].strip()
                        break
                    depth -= 1
                elif c == ',' and depth == 0:
                    start = i + 1
            if last and last.endswith(')') and SEVERAL_VALUES.match(last):
                found.append(f'{name}:{number}: {call.group(1)}')
    return found

class VehicleClientTests(unittest.TestCase):
    def start(self, setup=''):
        lua = LuaRuntime()
        lua.globals().modules = lua.table()
        for name in MODULES:
            source = RUNTIME_SOURCE_OVERRIDE.get(f'vehicle_{name}.lua')
            if source is None:
                source = (RUNTIME / f'vehicle_{name}.lua').read_text(encoding='utf-8')
            lua.globals().modules[name] = lua.execute(source)
        lua.execute(FIXTURE)
        lua.execute(setup)
        lua.execute('service=modules.runtime(env)')
        self.lua = lua
        self.addCleanup(self.assert_healthy, lua)
        return lua.execute

    def assert_healthy(self, lua):
        failures = [line for line in lua.globals().events.values()
                    if line.startswith(('VEHICLE_UNAVAILABLE|', 'VEHICLE_VIEW_ERROR|', 'VEHICLE_NOZZLES_UNAVAILABLE|',
                                        'VEHICLE_LIGHTS_UNAVAILABLE|', 'VEHICLE_DEBRIS_UNAVAILABLE|',
                                        'VEHICLE_SHOT_LOG_UNAVAILABLE|'))]
        self.assertEqual(failures, [])

    def actions(self):
        return list(self.lua.globals().actions.values())

    def test_guard_the_station_hands_the_driver_the_grounds_crowd_and_evict(self):
        """FIX(vehicle-held-prediction) #1044: the driver asks the same ground for players and their room."""
        run = self.start("""
            local ground,driver=modules.ground,modules.driver
            function myCrowd()return {} end
            function myEvict()return false end
            modules.ground=function(ctx,rangeOnly)
             if rangeOnly then return ground(ctx,true) end
             local a,b,c=ground(ctx)
             return a,b,c,nil,nil,nil,myCrowd,myEvict
            end
            modules.driver=function(...)
             local t={...}
             crowdSeen,evictSeen=t[6],t[7]
             return driver(...)
            end
        """)
        self.lua.globals().modules.hold = self.lua.execute((RUNTIME / 'vehicle_hold.lua').read_text('utf-8'))
        run("car=vehicle(13,'grav_cycle');possess(car);tick();tick({W=true},.04)")
        self.assertTrue(self.lua.eval('crowdSeen==myCrowd and evictSeen==myEvict'))
        self.assertFalse([e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_HOLD_UNAVAILABLE')])

    RIDE = """car=vehicle(13,'grav_cycle');possess(car);tick()
        local steer,steered=pc.SetControlRotation,0
        function pc:SetControlRotation(r,...) steered=steered+1;return steer(self,r,...) end
        for i=1,10 do tick({W=true},.04) end
        local r=pc.rotation or {}
        assert(steered>=10,'the driver did not run each frame: '..steered)
        ride=('%s|%s|%s|%d|%d'):format(tostring(r.Pitch),tostring(r.Yaw),tostring(r.Roll),#actions,steered)"""

    def ride(self, setup=''):
        run = self.start(setup)
        self.lua.globals().modules.hold = self.lua.execute((RUNTIME / 'vehicle_hold.lua').read_text('utf-8'))
        run(self.RIDE)
        return self.lua.eval('ride')

    def test_guard_a_starter_without_the_shot_log_rides_on(self):
        """FIX(vehicle-shot-log) T3BackEndServer#1535: the shot log ships in full kits only (RELEASE_ONLY), so a Starter
        updated through the index may not have it. Without it the ride is the same; only the one unavailable line says
        so."""
        full = self.ride()
        self.assertFalse([e for e in self.lua.globals().events.values() if 'SHOT_LOG' in e])
        without = self.ride('modules.shot_log=nil')
        events = list(self.lua.globals().events.values())
        self.assertEqual(len([e for e in events if e.startswith('VEHICLE_SHOT_LOG_UNAVAILABLE|')]), 1)
        self.assertEqual(without, full)
        # Everything else stays healthy (assert_healthy, at cleanup); the expected line is taken out first.
        self.lua.execute("local kept={};for _,e in ipairs(events) do "
                         "if not e:find('^VEHICLE_SHOT_LOG_UNAVAILABLE|') then kept[#kept+1]=e end end;events=kept")

    DRIVEN_BOXES = """car=vehicle(13,'grav_cycle');other=vehicle(14,'grav_cycle');possess(car);tick()
        -- Both drawn 25 degrees nose down (a driver's look): the host's model, as replicated here.
        visible[13].actor.RootComponent.RelativeRotation={Pitch=0,Yaw=-90,Roll=-25}
        visible[14].actor.RootComponent.RelativeRotation={Pitch=0,Yaw=-90,Roll=-25}
        -- Every write to the driven boxes: on a tick where the driver keeps its tilt, a mirrored look would stay.
        local body,worst=visible[13].hull.body,0
        local set=body.K2_SetRelativeRotation
        function body:K2_SetRelativeRotation(r,...) worst=math.max(worst,math.abs(r.Roll));return set(self,r,...) end
        for i=1,10 do tick({W=true},.04) end
        assert(worst<1,'the drawn look reached the boxes this player drives: '..worst)
        assert(visible[14].hull.body.RelativeRotation.Roll==-25,'another hull is not mirrored')"""

    def test_guard_the_station_leaves_the_driven_hulls_boxes_to_its_driver(self):
        """FIX(vehicle-nose-drawn) T3BackEndServer#1204: the station's refresh mirrors every other hull's drawn attitude
        onto its query boxes, never the boxes of the ride this player drives."""
        run = self.start()
        self.lua.globals().modules.hold = self.lua.execute((RUNTIME / 'vehicle_hold.lua').read_text('utf-8'))
        run(self.DRIVEN_BOXES)

    def test_undo_proof_mirroring_the_driven_hull_fails_the_guard(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_station.lua').read_text('utf-8')
        old = '    if not same(r.hull.body,driven) then'
        self.assertEqual(source.count(old), 1)
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_station.lua')
        RUNTIME_SOURCE_OVERRIDE['vehicle_station.lua'] = source.replace(old, '    if true then')
        try:
            run = self.start()
            self.lua.globals().modules.hold = self.lua.execute((RUNTIME / 'vehicle_hold.lua').read_text('utf-8'))
            with self.assertRaisesRegex(LuaError, 'reached the boxes this player drives'):
                run(self.DRIVEN_BOXES)
        finally:
            if saved is None:
                RUNTIME_SOURCE_OVERRIDE.pop('vehicle_station.lua', None)
            else:
                RUNTIME_SOURCE_OVERRIDE['vehicle_station.lua'] = saved

    def test_e_enters_parked_craft_then_release_required_for_exit(self):
        for role in ('scout_flier', 'grav_cycle', 'assault_tank'):
            with self.subTest(role=role):
                run = self.start('p.pos={X=15000,Y=0,Z=0}')
                run(f"car=crewVehicle(42,'{role}');car.PlayerState=nil;car.Controller=nil")
                run("""
                    tick();tick({G=true});assert(actions[1]=='VEHICLE_ACTION|board|42')
                    car.PlayerState=ps;car.Controller=pc;possess(car)
                    tick({G=true});tick({G=true});assert(#actions==1)
                    assert(not label.text:find('W/S') and not label.text:find('Home'))
                    tick();tick({G=true});tick({G=true})
                """)
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|42','VEHICLE_ACTION|exit|42'])

    # FIX(vehicle-board-observed) T3BackEndServer#1231: DMW's GS01 .003 and .004 Starter logs: after leaving the Grav
    # Cycle the Starter knew it only from the host's poses (VEHICLE_OBSERVER|draw|1, no VEHICLE_MODEL|client|...|bound
    # all match) and sent no board request. One hull box 200 x 100 x 50 cm, 100 cm ahead of the body's origin.
    OBSERVED = """
        p.pos={X=0,Y=0,Z=0}
        function pose(id,x,yaw,team)
         service.spawned(pc,id..'|grav_cycle|'..(team or ps.r_TeamId)..'|'..x..'|0|0|0|'..(yaw or 0)..'|0','t3vehicleposev1')
        end
    """

    def observed(self):
        geometry = (RUNTIME / 'asset_pack_shapes.lua').read_text(encoding='utf8')
        run = self.start("local shape=(function()\n" + geometry + """
            end)()
            env.shapes.rotate,env.shapes.rotator_quat,env.shapes.quat_mul=shape.rotate,shape.rotator_quat,shape.quat_mul
        """ + self.OBSERVED)
        run("""
            env.rows.roles=env.rows.roles or {}
            local row=env.rows.roles.grav_cycle or {}
            env.rows.roles.grav_cycle=row
            local stub=env.shapes.world_shapes
            env.shapes.world_shapes=function(r,frame,unit)
             if r~=row then return stub(r,frame,unit) end
             assert(frame.position_cm[1]==0 and unit==1.92)
             return {{kind='box',location={X=100,Y=0,Z=0},rotation={X=0,Y=0,Z=0,W=1},extent={X=100,Y=50,Z=25}}}
            end
            draws,whyAsked=0,0
            env.fleet.observer=function(role,id) return {observer=function() draws=draws+1 end,release=function() end} end
            env.fleet.why=function(pos) whyAsked=whyAsked+1;return whyReason or 'none_near',0 end
        """)
        return run

    def test_guard_a_vehicle_known_only_from_poses_can_be_boarded(self):
        """FIX(vehicle-board-observed) #1231: within the host's 240 cm of the hull box, at the drawn pose, the prompt
        shows and G sends board|<id>; beyond it, or for the other team, neither."""
        own, other = 'ps.r_TeamId', '3-ps.r_TeamId'
        for case, x, yaw, team, boards in (('in_reach', 200, 0, own, True), ('turned_into_reach', 300, 180, own, True),
                                           ('out_of_reach', 300, 0, own, False), ('other_team', 200, 0, other, False)):
            with self.subTest(case=case):
                run = self.observed()
                run(f"pose(7,{x},{yaw},{team});tick();assert(draws>0,'not drawn')")
                run("tick()")
                label = self.lua.globals().label
                prompt = label is not None and 'Press G to get in: Grav Cycle' in str(label.text)
                self.assertEqual(prompt, boards)
                run("tick({G=true})")
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|7'] if boards else [])

    def test_guard_a_stable_starter_never_says_why_a_model_did_not_bind(self):
        # test-logging-channel (T3BackEndServer#1512): a Starter on the test channel only.
        run = self.observed()
        run("env.test_logging=nil;pose(7,200,0);tick();for _=1,10 do pose(7,200,0);tick({},.2) end")
        run("whyReason='not_on_owner';for _=1,30 do pose(7,200,0);tick({},.2) end")
        self.assertEqual([e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_BIND_WHY|')], [])
        self.assertEqual(self.lua.globals().whyAsked, 0)

    def test_guard_a_vehicle_known_only_from_poses_says_why_its_model_did_not_bind(self):
        """FIX(vehicle-bind-said) #1231: once per vehicle and reason, at most every 5 s."""
        run = self.observed()
        run("pose(7,200,0);tick();for _=1,10 do pose(7,200,0);tick({},.2) end")
        run("whyReason='not_on_owner';for _=1,30 do pose(7,200,0);tick({},.2) end")
        lines = [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_BIND_WHY|')]
        self.assertEqual(lines, ['VEHICLE_BIND_WHY|7|grav_cycle|near=0|reason=none_near',
                                 'VEHICLE_BIND_WHY|7|grav_cycle|near=0|reason=not_on_owner'])
        self.assertLessEqual(self.lua.globals().whyAsked, 3)

    # FIX(vehicle-board-receipt) T3BackEndServer#1231, FIX(vehicle-ride-wait-view): DMW's GS01 .005 ride, Katabatic, Grav
    # Cycle 1, in its order: the first ride from the pad bound after VEHICLE_BIND_WAIT|no_visual; after the exit the
    # Starter drew the parked vehicle from the host's poses; G sent board|1 and the host seated the driver again
    # (VEHICLE_REENTERED|1), but the Starter took no receipt and bound nothing, the view in the body for 15 s until the
    # host's binding_timeout. The receipts go to the real vehicle_fleet.lua; its local model is a stand-in.
    GS01_005 = """
        local find=FindAllOf
        function FindAllOf(name) if name=='SkeletalMeshActor' then return {} end;return find(name) end
        -- The exit view's game: first person, the camera at the eyes.
        changes,third=0,false
        function pc:IsThirdPerson() return third end
        function pc:ToggleThirdPerson() changes=changes+1;third=not third end
        p.BaseEyeHeight,p.Mesh=62,{bOwnerNoSee=true}
        function p:GetPawnViewLocation() error('loaded_identity_required') end
        pc.PlayerCameraManager={GetCameraLocation=function() return {X=p.pos.X,Y=p.pos.Y,Z=p.pos.Z+62} end}
        made=0
        local function factory(ctx)
         local m={}
         function m.localPilot(pawn,t)
          made=made+1
          local a=object();a.bReplicates=false;a.RootComponent=object()
          m.actor,m.t=a,t
          return a
         end
         function m.pilotPose() end
         function m.find(pawn,a) return a and a.RootComponent end
         function m.team() return m.t end
         function m.release() if m.actor then m.actor.dead=true end;return true end
         return m
        end
        real=fleetSource({rows={packs={{id='TA-VEH',sha256=string.rep('a',64)}}},valid=env.valid,scope=env.scope,
                          host=false,player=true,pc=pc,report=report},{{spec={role='grav_cycle'}}},factory)
        real.prepare(world)
        accepted=0
        env.fleet.pilot=function(...) local ok=real.pilot(...);if ok then accepted=accepted+1 end;return ok end
        car=vehicle(1,'grav_cycle');local row=visible[1];visible[1]=nil
        car.bReplicates,car.CapsuleComponent=true,car.RootComponent
        function car:GetClass() return {GetFullName=function() return 'Class /Script/Engine.Character' end} end
        function car:GetLocalRole() return 2 end
        function car.RootComponent:GetAttachParent() return nil end
        local function seat(v) possess(v);pc.AcknowledgedPawn,ps.PawnPrivate=v,v end
        -- 1. The first ride, ordered at the station; the host's receipt; the model binds.
        p.pos={X=-1210,Y=9000,Z=210}
        tick();tick({F5=true})
        assert(actions[#actions]=='VEHICLE_ACTION|grav_cycle|0','no order')
        service.stationReply(pc,'grav_cycle|ready')
        seat(car);service.stationReply(pc,'grav_cycle|driver|1|2')
        assert(accepted==1,'the first receipt was refused')
        tick();tick()
        assert(pc.target~=car and camera and pc.target==camera,'the first ride waited inside the body')
        visible[1]=row;for _=1,5 do tick() end
        assert(pc.target==camera and not camera.dead,'the first ride has no chase view')
        -- 2. The exit.
        p.pos={X=0,Y=0,Z=0}
        seat(p);visible[1]=nil;for _=1,20 do tick() end
        -- 3. The parked vehicle, drawn from the host's poses.
        for _=1,3 do pose(1,200,0);tick() end
        assert(draws>0,'not drawn')
        -- 4. Getting back on.
        pose(1,200,0);tick({G=true})
        assert(actions[#actions]=='VEHICLE_ACTION|board|1','no board request')
        seat(car)
        service.stationReply(pc,'grav_cycle|driver|2|2')
        assert(accepted==1,'a receipt for a vehicle this player did not board was taken')
        service.stationReply(pc,'grav_cycle|driver|1|2')
        assert(accepted==2,'the receipt for getting back on was refused')
        real.refresh(now)
        local bound=real.lookup(car)
        assert(bound and bound.id==1 and made==1,'nothing to bind the ride to')
        tick();tick()
        assert(pc.target~=car and pc.target==camera and not camera.dead,'the view went inside the body while the ride waits')
        local waiting=camera
        visible[1]=row;for _=1,3 do tick() end
        assert(pc.target==waiting and not waiting.dead,'the ride did not take over the waiting view')
    """

    def gs01_005(self):
        run = self.observed()
        source = RUNTIME_SOURCE_OVERRIDE.get('vehicle_fleet.lua') or (RUNTIME / 'vehicle_fleet.lua').read_text('utf-8')
        self.lua.globals().fleetSource = self.lua.execute(source)
        run(self.GS01_005)
        return [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_VIEW|')]

    def test_guard_getting_back_on_replays_the_gs01_005_ride(self):
        """FIX(vehicle-board-receipt), FIX(vehicle-ride-wait-view) #1231: the receipt for getting back on is taken and
        the ride binds; while each ride waits for its model the view is behind the hull, never in the body."""
        self.assertEqual(self.gs01_005(), ['VEHICLE_VIEW|waiting|1', 'VEHICLE_VIEW|bound|1',
                                           'VEHICLE_VIEW|waiting|1', 'VEHICLE_VIEW|bound|1'])

    # FIX(vehicle-passenger-receipt), FIX(vehicle-passenger-hull-seat) T3BackEndServer#1231: a passenger in GS01 .005's
    # world: another player drives Grav Cycle 1, which this Starter knows only from the host's poses (the host's model
    # never arrives). G boards it; the host seats the player's stand-in on the hull's own capsule and sends the
    # passenger receipt. The receipt goes to the real vehicle_fleet.lua; its local model is a stand-in.
    GS01_005_PASSENGER = """
        local find=FindAllOf
        function FindAllOf(name) if name=='SkeletalMeshActor' then return {} end;return find(name) end
        made,madeSeat=0,nil
        local function factory(ctx)
         local m={}
         function m.localPilot(pawn,t,seat)
          made,madeSeat=made+1,seat
          local a=object();a.bReplicates=false;a.RootComponent=object()
          m.actor,m.t=a,t
          return a
         end
         function m.pilotPose() end
         function m.find(pawn,a) return a and a.RootComponent end
         function m.team() return m.t end
         function m.release() if m.actor then m.actor.dead=true end;return true end
         return m
        end
        real=fleetSource({rows={packs={{id='TA-VEH',sha256=string.rep('a',64)}}},valid=env.valid,scope=env.scope,
                          host=false,player=true,pc=pc,report=report},{{spec={role='grav_cycle'}}},factory)
        real.prepare(world)
        accepted=0
        env.fleet.passenger=function(...) local ok=real.passenger(...);if ok then accepted=accepted+1 end;return ok end
        -- Another player's hull: a simulated proxy here, its model never arrived.
        p.pos={X=0,Y=0,Z=0}
        car=crewVehicle(1,'grav_cycle');local row=visible[1];visible[1]=nil
        car.bReplicates,car.CapsuleComponent=true,car.RootComponent
        function car:GetClass() return {GetFullName=function() return 'Class /Script/Engine.Character' end} end
        function car:GetLocalRole() return 1 end
        function car.RootComponent:GetAttachParent() return nil end
        car.RootComponent.AttachChildren={GetArrayNum=function(self)return #self end}
        -- 1. Drawn from the host's poses, then boarded with G.
        for _=1,3 do pose(1,200,0);tick() end
        assert(draws>0,'not drawn')
        pose(1,200,0);tick({G=true})
        assert(actions[#actions]=='VEHICLE_ACTION|board|1','no board request')
        -- 2. The host seats the stand-in on the hull's own capsule; poses stop for the crew.
        local seat,root=object(),object()
        seat.PlayerState,seat.Controller,seat.bReplicates=ps,pc,true
        seat.RootComponent,seat.CapsuleComponent,seat.CharacterMovement=root,root,object()
        seat.CharacterMovement.MovementMode=0
        function seat:GetClass() return {GetFullName=function()return 'Class /Script/Engine.Character' end} end
        function seat:GetAttachParentActor() return car end
        function seat:K2_GetActorLocation() return car:K2_GetActorLocation() end
        function seat:K2_GetActorRotation() return car:K2_GetActorRotation() end
        root.parent,root.socket=car.RootComponent,'Passenger'
        function root:GetAttachParent() return self.parent end
        function root:GetAttachSocketName() return {ToString=function()return self.socket end} end
        function root:GetOwner() return seat end
        car.RootComponent.AttachChildren[1]=root
        possess(seat);pc.AcknowledgedPawn,ps.PawnPrivate=seat,seat
        -- 3. The receipts: another vehicle's is refused, this one's taken; the model is drawn on this hull.
        service.stationReply(pc,'grav_cycle|passenger|2|2')
        assert(accepted==0,'a receipt for a vehicle this player did not board was taken')
        service.stationReply(pc,'grav_cycle|passenger|1|2')
        assert(accepted==1,'the passenger receipt was refused')
        real.refresh(now)
        local bound=real.lookup(car)
        assert(bound and bound.id==1 and made==1 and madeSeat=='passenger','nothing to bind the seat to')
        -- 4. The view waits behind the hull, then the seat takes it over.
        tick();tick()
        assert(pc.target==camera and camera.RootComponent.parent==car.RootComponent,
               'the passenger view is not behind the hull while the seat waits')
        local waiting=camera
        visible[1]=row;for _=1,3 do tick() end
        assert(pc.target==waiting and not waiting.dead,'the seat did not take over the waiting view')
    """

    def gs01_005_passenger(self):
        run = self.observed()
        source = RUNTIME_SOURCE_OVERRIDE.get('vehicle_fleet.lua') or (RUNTIME / 'vehicle_fleet.lua').read_text('utf-8')
        self.lua.globals().fleetSource = self.lua.execute(source)
        run(self.GS01_005_PASSENGER)
        return [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_VIEW|')]

    def test_guard_a_passenger_binds_a_vehicle_known_only_from_poses(self):
        """FIX(vehicle-passenger-receipt), FIX(vehicle-passenger-hull-seat) #1231: the receipt for the asked vehicle is
        taken, the fleet draws the model on the exact hull the seat is attached to, and the view waits behind it."""
        self.assertEqual(self.gs01_005_passenger(), ['VEHICLE_VIEW|waiting|1', 'VEHICLE_VIEW|bound|1'])

    def test_undo_proof_the_passenger_guard_fails_without_its_fixes(self):
        undo = (
            # Today's Starter: no passenger receipt.
            ('vehicle_client.lua', "  local prole,pid,pteam=text:match('^([a-z_]+)|passenger|([1-9]%d*)|([12])$')\n",
             "  local prole\n"),
            # The fleet drawing nothing for a passenger.
            ('vehicle_fleet.lua', "  if r and (free or (not r.seat and same(pilot,r.pawn) and reason=='no_visual')) then\n",
             "  if r and (not r.seat and same(pilot,r.pawn) and reason=='no_visual') then\n"),
            # The station knowing only the model as the seat's parent.
            ('vehicle_station.lua', "    if secondSeat(r,team) and same(parent,r.pawn.RootComponent) and same(p:GetAttachParentActor(),r.pawn)\n",
             "    if false and same(parent,r.pawn.RootComponent) and same(p:GetAttachParentActor(),r.pawn)\n"),
            # The wait behind the seat, not the hull.
            ('vehicle_view.lua', "  local car=r and r.pawn or (wait.hull and same(p:GetAttachParentActor(),wait.hull) and wait.hull) or p\n",
             "  local car=r and r.pawn or p\n"),
        )
        for name, old, new in undo:
            with self.subTest(old=old):
                source = (RUNTIME / name).read_text('utf-8')
                self.assertEqual(source.count(old), 1, old)
                RUNTIME_SOURCE_OVERRIDE[name] = source.replace(old, new)
                try:
                    result = unittest.TestResult()
                    VehicleClientTests('test_guard_a_passenger_binds_a_vehicle_known_only_from_poses').run(result)
                finally:
                    RUNTIME_SOURCE_OVERRIDE.pop(name, None)
                self.assertTrue(result.failures or result.errors, 'the passenger guard passed without: ' + old)

    # FIX(vehicle-view-switch) T3BackEndServer#1626: the engine as it is. ClientRestart makes a newly possessed pawn the
    # view target only while bAutoManageActiveCameraTarget is on (UE 5.3 PlayerController.cpp), and a destroyed view
    # target gives way to the pawn (FTViewTarget.CheckViewTarget). frames: what each drawn frame shows, one right after
    # each change of pawn (drawn before any Lua of ours runs) and one after each tick: 'eyes' (the infantry body),
    # 'seat' (a possessed seat pawn's own eye point, inside the seated body), 'chase' (a live chase camera) or
    # 'other'; with the third-person toggles so far, whether the engine's own switch is on, and whether the change was
    # to the body.
    ENGINE = """
        pc.bAutoManageActiveCameraTarget=true
        frames={}
        function drawn(why)
         local t=pc:GetViewTarget()
         local name=t==p and 'eyes' or t and t==pc.Pawn and 'seat' or t and t.CameraComponent and not t.dead and 'chase'
                    or 'other'
         frames[#frames+1]={name=name,changes=changes or 0,auto=pc.bAutoManageActiveCameraTarget,why=why,
                            body=pc.Pawn==p}
        end
        function possess(v)
         pc.Pawn=v
         if pc.bAutoManageActiveCameraTarget~=false then pc.target=v end
         drawn('possess')
        end
        function pc:GetViewTarget() if self.target and self.target.dead then return self.Pawn end;return self.target end
        local step=tick
        function tick(...) step(...);drawn('tick') end
    """
    # The exit view's game (as in GS01_005): first person, the camera at the eyes.
    EXIT_GAME = """
        changes,third=0,false
        function pc:IsThirdPerson() return third end
        function pc:ToggleThirdPerson() changes=changes+1;third=not third end
        p.BaseEyeHeight,p.Mesh=62,{bOwnerNoSee=true}
        function p:GetPawnViewLocation() error('loaded_identity_required') end
        pc.PlayerCameraManager={GetCameraLocation=function() return {X=p.pos.X,Y=p.pos.Y,Z=p.pos.Z+62} end}
    """
    EXIT = "possess(p);pc.AcknowledgedPawn,ps.PawnPrivate=p,p;visible[1]=nil;for _=1,20 do tick() end"

    def switched(self, *scripts):
        run = self.observed()
        source = RUNTIME_SOURCE_OVERRIDE.get('vehicle_fleet.lua') or (RUNTIME / 'vehicle_fleet.lua').read_text('utf-8')
        self.lua.globals().fleetSource = self.lua.execute(source)
        run(self.ENGINE)
        for script in scripts:
            run(script)
        frames = self.lua.globals().frames
        count = self.lua.eval('#frames')
        return [(f.name, f.changes, f.auto, f.why, f.body) for f in (frames[i] for i in range(1, count + 1))]

    def assert_straight(self, frames, exits):
        """No frame shows a seat pawn or anything else in between; each exit keeps the chase view until its cycle is
        done and shows the eyes on the frame it ends, with the engine's own switch back on."""
        names = [f[0] for f in frames]
        self.assertNotIn('seat', names, frames)
        self.assertNotIn('other', names, frames)
        starts = [i for i, f in enumerate(frames) if f[3] == 'possess' and f[4]]
        self.assertEqual(len(starts), exits, frames)
        for i in starts:
            changes = frames[i][1]
            eyes = next((j for j in range(i, len(frames)) if frames[j][0] == 'eyes'), None)
            self.assertIsNotNone(eyes, frames[i:])
            self.assertTrue(all(f[0] == 'chase' for f in frames[i:eyes]), frames[i:eyes + 1])
            self.assertEqual(frames[eyes][1], changes + 2, frames[i:eyes + 1])
            self.assertTrue(frames[eyes][2], frames[i:eyes + 1])
            self.assertEqual(frames[eyes - 1][1], changes + 1, frames[i:eyes + 1])

    def test_guard_the_driver_goes_straight_between_eyes_and_chase_view(self):
        """FIX(vehicle-view-switch) #1626: GS01 .005's driver: ordered, out, back on with G. Getting in goes from the
        eyes to the chase view, getting out from the chase view to the eyes once the body is ready; nothing between."""
        frames = self.switched(self.GS01_005)
        self.assert_straight(frames, 1)
        self.assertEqual(frames[-1][0], 'chase')
        self.assertFalse(frames[-1][2], 'a ride holds the engine switch off')
        self.assertIn('VEHICLE_EXIT_VIEW|restored|cycles=1|settle_ticks=3|third=0|camera_cm=0|body_hidden=1|on_foot=?',
                      list(self.lua.globals().events.values()))

    def test_guard_the_passenger_goes_straight_between_eyes_and_chase_view(self):
        """FIX(vehicle-view-switch) #1626: GS01 .005's passenger: on with G, the host's receipt, then out."""
        frames = self.switched(self.EXIT_GAME, self.GS01_005_PASSENGER, self.EXIT)
        self.assert_straight(frames, 1)
        self.assertEqual(frames[-1][0], 'eyes')
        self.assertTrue(frames[-1][2])

    def test_guard_a_wreck_goes_straight_to_the_eyes_too(self):
        """FIX(vehicle-view-switch) #1626: the hull destroyed under the driver, who lands on foot."""
        first = self.GS01_005.split('        -- 2. The exit.')[0]
        frames = self.switched(first, "p.pos={X=0,Y=0,Z=0};car.dead=true;" + self.EXIT)
        self.assert_straight(frames, 1)
        self.assertEqual(frames[-1][0], 'eyes')

    def test_guard_a_death_or_a_seat_nothing_takes_over_gives_the_switch_back(self):
        """FIX(vehicle-view-switch) #1626: a death on the seat gives the engine its switch at once, so the next body is
        shown as ever; a new seat whose camera never opens gets the view after SEAT_S s; no chase camera is left."""
        first = self.GS01_005.split('        -- 2. The exit.')[0]
        self.switched(first, """
            ps.r_bDead=true;pc.Pawn=nil;tick();tick()
            assert(pc.bAutoManageActiveCameraTarget==true and camera.dead,'the death kept the hold')
            ps.r_bDead=false;possess(p);pc.AcknowledgedPawn,ps.PawnPrivate=p,p
            assert(frames[#frames].name=='eyes','the next body was not shown')
        """)
        frames = self.switched(first, """
            other=object();other.PlayerState,other.Controller=ps,pc
            possess(other);pc.AcknowledgedPawn,ps.PawnPrivate=other,other
            for _=1,4 do tick() end
            assert(frames[#frames].name=='chase','the chase view did not stay for the new seat')
            for _=1,3 do tick() end
            assert(pc:GetViewTarget()==other and pc.bAutoManageActiveCameraTarget==true and camera.dead,
                   'a kept camera outlived its wait')
        """)
        self.assertEqual(frames[-1][0], 'seat')

    def test_guard_an_unwritable_switch_changes_nothing_else_and_says_so_once(self):
        """FIX(vehicle-view-switch) #1626: a controller whose flag can't be written: every switch as before (the seat
        pawn's frame included), one VEHICLE_VIEW_HOLD line, and the rides still get their views."""
        frames = self.switched("""
            pc.bAutoManageActiveCameraTarget=nil
            setmetatable(pc,{__index=function(_,k) if k=='bAutoManageActiveCameraTarget' then return true end end,
             __newindex=function(t,k,v) if k~='bAutoManageActiveCameraTarget' then rawset(t,k,v) end end})
        """, self.GS01_005)
        self.assertIn('seat', [f[0] for f in frames])
        self.assertEqual(frames[-1][0], 'chase')
        lines = [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_VIEW_HOLD|')]
        self.assertEqual(lines, ['VEHICLE_VIEW_HOLD|unwritable'])

    # FIX(vehicle-view-switch) T3BackEndServer#1626: every way a ride and its exit can end, with the engine's own
    # switch held (ENGINE's rules on the exit-view fixture). Each ends with the switch back on, our camera gone and a
    # live view.
    HOLD_SETUP = """
        pc.bAutoManageActiveCameraTarget=true
        function possess(v) pc.Pawn=v;if pc.bAutoManageActiveCameraTarget~=false then pc.target=v end end
        function pc:GetViewTarget() if self.target and self.target.dead then return self.Pawn end;return self.target end
    """
    SHUTDOWN = "for _=1,300 do if scheduled or side then tick() end end"
    WAYS_OUT = {
        'exit': "exitRide(true);for _=1,6 do tick() end;settle();for _=1,25 do tick() end",
        'death_while_settling': "exitRide(true);tick();tick();ps.r_bDead=true;pc.Pawn=nil;for _=1,10 do tick() end",
        'spectator_while_settling': ("exitRide(true);tick();tick();ps.bOnlySpectator=true;possess(object());"
                                     "for _=1,10 do tick() end"),
        'wreck_while_settling': ("exitRide(true);tick();car.dead=true;for _=1,6 do tick() end;settle();"
                                 "for _=1,25 do tick() end"),
        'body_never_settles': "exitRide(true);for _=1,300 do tick() end",
        'view_never_right': "exitRide(false,true);function settledNow() return false end;for _=1,300 do tick() end",
        'view_unknown': "exitRide(false);third=nil;for _=1,25 do tick() end",
        'another_seat_while_settling': ("exitRide(true);tick();possess(vehicle(14,'grav_cycle'));"
                                        "for _=1,25 do tick() end"),
        'match_ends_while_settling': "exitRide(true);tick();service.stop();settle();" + SHUTDOWN,
        'match_ends_before_the_pawn_changes': "service.stop();" + SHUTDOWN,
        'match_ends_and_body_never_settles': "exitRide(true);tick();service.stop();" + SHUTDOWN,
        'match_ends_then_the_world_goes': "exitRide(true);tick();service.stop();live=false;" + SHUTDOWN,
        'match_ends_then_view_unknown': "exitRide(false);service.stop();third=nil;" + SHUTDOWN,
        'match_ends_then_another_seat': ("exitRide(true);tick();service.stop();possess(vehicle(14,'grav_cycle'));"
                                         + SHUTDOWN),
        'match_ends_then_death': "exitRide(true);tick();service.stop();ps.r_bDead=true;pc.Pawn=nil;" + SHUTDOWN,
    }

    def way_out(self, script):
        run = self.start(self.HOLD_SETUP)
        run(self.SETTLE)
        run("""
            assert(camera and not camera.dead and pc:GetViewTarget()==camera,'no ride')
            assert(pc.bAutoManageActiveCameraTarget==false,'the ride does not hold the switch')
        """)
        run(script)
        return self.lua.eval("""(function()
            -- No pawn (a death): nothing shown is the engine's own fallback.
            local t=pc:GetViewTarget()
            return {auto=pc.bAutoManageActiveCameraTarget,camera=camera.dead==true,
                    target=(t~=nil and not t.dead) or (t==nil and pc.Pawn==nil),timers=scheduled==nil and side==nil}
        end)()""")

    def test_guard_the_engine_gets_its_switch_back_on_every_way_out(self):
        """FIX(vehicle-view-switch) #1626: death, a spectator view, a wreck, a body or view that never comes right, an
        unknown view, another seat, and the match ending at each of those points: the view never stays held."""
        for name, script in self.WAYS_OUT.items():
            with self.subTest(way=name):
                end = self.way_out(script)
                self.assertEqual((end.auto, end.camera, end.target), (True, True, True), name)
                if name.startswith('match_ends'):
                    self.assertTrue(end.timers, name)

    # FIX(vehicle-view-switch) #1626: the give-backs no other way out reaches, each with the one case that needs it.
    SAFETY_WAYS = {
        # close(): a kept camera no restore will end (Grok on PR 1178, line 975).
        'another_seat_then_the_match_ends': ("possess(vehicle(14,'grav_cycle'));tick();service.stop();" + SHUTDOWN,
                                             "  if h and h.why~='board' and not returning and not checking then "
                                             "give(h.pc,possessed(h.pc)) end\n"),
        # step()'s error path: an error in a restore still running after close (line 941).
        'an_error_in_a_restore_after_the_match_ends': (
            "exitRide(true);tick();service.stop();function pc:IsThirdPerson() error('boom') end;" + SHUTDOWN,
            "    if s then pcall(leave,s.pc) end -- vehicle-view-switch\n"),
        # tick(): a ride's hold without its ride (line 874), set directly: no way out leaves one.
        'a_ride_hold_without_its_ride': (WAYS_OUT['exit'] + ";testView.viewHold.take(pc,'ride',nil,false,0);"
                                         "for _=1,10 do tick() end",
                                         "   if h.why=='ride' then return give(pc) end\n"),
    }

    def with_view(self, script, view_source=None, errors=0):
        """way_out() with the station view reachable as testView (a handle for this test only) and, optionally,
        vehicle_view.lua replaced. The errors the script makes on purpose are counted and cleared."""
        client = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        exposed = client.replace(" local view=env.station(world)\n", " local view=env.station(world)\n testView=view\n", 1)
        self.assertNotEqual(client, exposed)
        RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = exposed
        if view_source is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = view_source
        try:
            end = self.way_out(script)
        finally:
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_client.lua', None)
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
        made = [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_VIEW_ERROR|')]
        self.assertEqual(len(made), errors, made)
        if errors:
            self.lua.execute("events={}")
        return end

    def test_guard_the_give_backs_no_other_way_out_reaches(self):
        """FIX(vehicle-view-switch) #1626: close() ends a kept camera no restore will end, an error in a restore after
        close gives the switch back, and tick() ends a ride's hold without its ride."""
        for name, (script, _) in self.SAFETY_WAYS.items():
            with self.subTest(way=name):
                end = self.with_view(script, errors=int(name.startswith('an_error')))
                self.assertEqual((end.auto, end.camera, end.target), (True, True, True), name)

    def test_undo_proof_each_give_back_no_other_way_out_reaches_is_needed(self):
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf-8')
        for name, (script, line) in self.SAFETY_WAYS.items():
            with self.subTest(way=name):
                self.assertEqual(source.count(line), 1, line)
                end = self.with_view(script, source.replace(line, ''), errors=int(name.startswith('an_error')))
                self.assertFalse(end.auto, name + ' gave the switch back without: ' + line)

    def test_guard_the_hold_line_is_said_once_per_reason(self):
        """FIX(vehicle-view-switch) #1626: VEHICLE_VIEW_HOLD is said once for each reason (unreadable, unwritable,
        error), not once a session, and never twice for one reason."""
        self.with_view("""
            for _=1,2 do
             testView.viewHold.line('unwritable');testView.viewHold.line('unreadable')
             testView.viewHold.line('error|first');testView.viewHold.line('error|second')
            end
        """)
        lines = sorted(e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_VIEW_HOLD|'))
        self.assertEqual(lines, ['VEHICLE_VIEW_HOLD|error|first', 'VEHICLE_VIEW_HOLD|unreadable',
                                 'VEHICLE_VIEW_HOLD|unwritable'])

    def test_guard_an_exit_holds_the_switch_only_until_its_view_is_put_right(self):
        """FIX(vehicle-view-switch) #1626: on the exit fixture too, the chase camera stays on screen while the body
        settles and its cycle runs, and the eyes come with the switch back on."""
        run = self.start(self.HOLD_SETUP)
        run(self.SETTLE)
        run("""
            exitRide(true)
            for _=1,6 do
             tick();assert(pc:GetViewTarget()==camera and not camera.dead,'the body was shown unsettled')
            end
            assert(pc.bAutoManageActiveCameraTarget==false)
            settle()
            for _=1,25 do tick() end
            assert(pc:GetViewTarget()==p and pc.bAutoManageActiveCameraTarget==true and camera.dead and changes==2)
        """)
        self.assertEqual(self.exit_view_lines(), [self.RESTORED])

    def test_undo_proof_every_way_out_needs_its_give_back(self):
        undo = (
            # A short gap with no pawn ending the hold: the body drawn before it settles.
            ("      and not ps.bIsSpectator and not ps.bOnlySpectator and same(s.pc:GetViewTarget(),s.camera) then keep=true end\n",
             "      and false then keep=true end\n", 'exit'),
            # A restore that ends on the shutdown timer without a give-back.
            ("    if h and h.why=='between' and not pcall(function() give(h.pc,possessed(h.pc)) end) then give(h.pc) end\n",
             "", 'match_ends_then_view_unknown'),
        )
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf-8')
        for old, new, way in undo:
            with self.subTest(way=way):
                self.assertEqual(source.count(old), 1, old)
                RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = source.replace(old, new)
                try:
                    if way == 'exit':
                        # The body shown before it settles.
                        with self.assertRaisesRegex(Exception, 'unsettled'):
                            self.way_out("exitRide(true);unsettle();for _=1,6 do tick();"
                                         "assert(pc:GetViewTarget()==camera,'unsettled') end")
                        continue
                    end = self.way_out(self.WAYS_OUT[way])
                finally:
                    RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
                self.assertFalse(end.auto and end.camera, way + ' gave the switch back without: ' + old)

    BOARD_WAYS_OUT = {
        'no_answer': "for _=1,200 do tick() end",
        'death_while_waiting': "ps.r_bDead=true;pc.Pawn=nil;for _=1,5 do tick() end",
        'match_ends_while_waiting': "service.stop()",
        # The host's seat given, its camera not yet open, a death on the next tick: back on that tick.
        'death_after_the_seat': ("service.stationReply(pc,'grav_cycle|ready');possess(car);"
                                 "pc.AcknowledgedPawn,ps.PawnPrivate=car,car;"
                                 "service.stationReply(pc,'grav_cycle|driver|1|2');"
                                 "ps.r_bDead=true;pc.Pawn=nil;tick()"),
        # The same, with the dead seat pawn still possessed until the respawn.
        'death_on_the_seat': ("service.stationReply(pc,'grav_cycle|ready');possess(car);"
                              "pc.AcknowledgedPawn,ps.PawnPrivate=car,car;"
                              "service.stationReply(pc,'grav_cycle|driver|1|2');"
                              "ps.r_bDead=true;tick()"),
        'seat_without_a_receipt': "possess(car);pc.AcknowledgedPawn,ps.PawnPrivate=car,car;for _=1,200 do tick() end",
    }

    def test_guard_a_boarding_gives_the_switch_back_on_every_way_out(self):
        """FIX(vehicle-view-switch) #1626: an order at the station holds the switch (the body stays on screen) only
        while it waits: no answer, a death, the match ending, or a seat the host gives with no receipt; then it is
        back on."""
        order = self.GS01_005.split("        service.stationReply(pc,'grav_cycle|ready')\n")[0]
        for name, script in self.BOARD_WAYS_OUT.items():
            with self.subTest(way=name):
                self.switched(order + """
                    assert(pc.bAutoManageActiveCameraTarget==false and pc:GetViewTarget()==p,'no boarding hold')
                """, script + """
                    assert(pc.bAutoManageActiveCameraTarget==true,'the boarding hold stayed')
                    local t=pc:GetViewTarget()
                    assert(t==pc.Pawn or pc.Pawn==nil,'the view is not the pawn') -- no pawn: the engine keeps its view
                """)

    def test_undo_proof_a_boarding_needs_its_give_backs(self):
        undo = (
            # The watcher never ending a boarding hold.
            ("   view.viewHold.give(pc,valid(pc.Pawn) and pc.Pawn or nil)\n", "", ('no_answer', 'death_while_waiting')),
            # The vehicles stopping with a boarding hold.
            ("   if h and h.why=='board' then view.viewHold.give(h.pc,valid(h.pc.Pawn) and h.pc.Pawn or nil) end\n", "",
             ('match_ends_while_waiting',)),
            # The seat's wait read without its pawn and player state: the hold outlives a death.
            ("  if boarding and boarding.why=='board' and not request\n"
             "     and not (view.awaiting(pc,pc.Pawn,now) and pc.PlayerState.r_bDead==false) then\n",
             "  if boarding and boarding.why=='board' and not request and not (seatWait and now<seatWait.untilTime) then\n",
             ('death_after_the_seat', 'death_on_the_seat')),
            # A death that keeps its seat pawn possessed.
            ("     and not (view.awaiting(pc,pc.Pawn,now) and pc.PlayerState.r_bDead==false) then\n",
             "     and not view.awaiting(pc,pc.Pawn,now) then\n", ('death_on_the_seat',)),
        )
        source = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        for old, new, ways in undo:
            self.assertEqual(source.count(old), 1, old)
            for way in ways:
                with self.subTest(way=way):
                    RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = source.replace(old, new)
                    try:
                        result = unittest.TestResult()
                        test = VehicleClientTests('test_guard_a_boarding_gives_the_switch_back_on_every_way_out')
                        ways_out = self.BOARD_WAYS_OUT
                        with unittest.mock.patch.object(VehicleClientTests, 'BOARD_WAYS_OUT', {way: ways_out[way]}):
                            test.run(result)
                    finally:
                        RUNTIME_SOURCE_OVERRIDE.pop('vehicle_client.lua', None)
                    self.assertTrue(result.failures or result.errors, way + ' passed without: ' + old)

    def test_undo_proof_the_view_switch_guards_fail_without_their_parts(self):
        undo = (
            # The engine's switch never held off.
            ('vehicle_client.lua', "    local wrote=pcall(function() controller.bAutoManageActiveCameraTarget=false end)\n",
             "    local wrote=true\n"),
            # No hold for a boarding.
            ('vehicle_client.lua', "  if not (h and h.why~='board') then view.viewHold.take(pc,'board',body,false,now) end\n",
             ""),
            # A new ride's camera waiting for the pawn to be shown.
            ('vehicle_view.lua', "  if not (same(target,p) or keptFor(pc)) then return end -- vehicle-view-switch\n",
             "  if not same(target,p) then return end\n"),
            # The ride's camera not kept through the change of pawn.
            ('vehicle_view.lua', "    keep=not stopping and h and h.why=='ride'\n", "    keep=false\n"),
            # The eyes not given at the end of the cycle.
            ('vehicle_view.lua', "   leave(pc) -- vehicle-view-switch: the body is ready; straight to its eyes\n", ""),
        )
        guards = ('test_guard_the_driver_goes_straight_between_eyes_and_chase_view',
                  'test_guard_the_passenger_goes_straight_between_eyes_and_chase_view')
        for name, old, new in undo:
            source = (RUNTIME / name).read_text('utf-8')
            self.assertEqual(source.count(old), 1, old)
            for guard in guards:
                with self.subTest(old=old, guard=guard):
                    RUNTIME_SOURCE_OVERRIDE[name] = source.replace(old, new)
                    try:
                        result = unittest.TestResult()
                        VehicleClientTests(guard).run(result)
                    finally:
                        RUNTIME_SOURCE_OVERRIDE.pop(name, None)
                    self.assertTrue(result.failures or result.errors, guard + ' passed without: ' + old)

    def test_undo_proof_the_gs01_005_guard_fails_without_its_fixes(self):
        undo = (
            # GS01 .005's code: a board waits for no receipt.
            ('vehicle_client.lua', "     request={pawn=p,state=pc.PlayerState,team=pc.PlayerState.r_TeamId,role=car.role,"
             "id=car.id,untilTime=now+15}\n", "     request=nil\n"),
            # Any of the host's receipts taken for a board, whatever vehicle it names.
            ('vehicle_client.lua', "      and (not request.id or tonumber(id)==request.id)\n", ""),
            # The fleet refusing the same vehicle again.
            ('vehicle_fleet.lua', "(id<=highWater and id~=asked)", "id<=highWater"),
            # No view while the ride waits.
            ('vehicle_view.lua', "  local wait=not r and not same(waitTried,p) and view.awaiting and view.awaiting(pc,p,now)\n",
             "  local wait=false\n"),
            # The ride opening a camera of its own over the waiting one.
            ('vehicle_view.lua', "     if w and w.id==s.id and w.role==s.role and same(p,s.pawn) and same(pc:GetViewTarget(),s.camera)"
             " then return end\n", ""),
        )
        for name, old, new in undo:
            with self.subTest(old=old):
                source = (RUNTIME / name).read_text('utf-8')
                self.assertEqual(source.count(old), 1, old)
                RUNTIME_SOURCE_OVERRIDE[name] = source.replace(old, new)
                try:
                    result = unittest.TestResult()
                    VehicleClientTests('test_guard_getting_back_on_replays_the_gs01_005_ride').run(result)
                finally:
                    RUNTIME_SOURCE_OVERRIDE.pop(name, None)
                self.assertTrue(result.failures or result.errors, 'the GS01 .005 guard passed without: ' + old)

    def test_undo_proof_the_observed_board_guards_fail_without_their_fixes(self):
        undo = (
            # GS01 .004's code: only a bound vehicle is offered.
            ('vehicle_client.lua', "  if not car and nearObserved then\n", "  if false then\n",
             'test_guard_a_vehicle_known_only_from_poses_can_be_boarded'),
            # The reach measured from the pose's place, not the hull box (the turned case leaves reach).
            ('vehicle_client.lua', "    local c={v[1]+o[1],v[2]+o[2],v[3]+o[3]}\n", "    local c={v[1],v[2],v[3]}\n",
             'test_guard_a_vehicle_known_only_from_poses_can_be_boarded'),
            # The bind left unexplained, as before.
            ('vehicle_client.lua', "     sayWhy(id,r,now)\n", "",
             'test_guard_a_vehicle_known_only_from_poses_says_why_its_model_did_not_bind'),
            # No word of the screen centre as a shot arrives.
            ('vehicle_client.lua', "   pcall(sayAim,text)\n", "",
             'test_guard_shot_records_say_what_the_screen_centre_is'),
            # Every shot instead of the host's numbers.
            ('vehicle_client.lua', " or n%10~=1 then return end\n", " then return end\n",
             'test_guard_shot_records_say_what_the_screen_centre_is'),
            # The fleet's refusal silent again.
            ('vehicle_fleet.lua', "  if not same(a:GetAttachParentActor(),p) then return nil,'not_on_owner' end\n",
             "  if not same(a:GetAttachParentActor(),p) then return end\n",
             'test_guard_the_fleet_says_why_a_vehicle_model_does_not_bind'),
        )
        for name, old, new, guard in undo:
            with self.subTest(guard=guard, old=old):
                source = (RUNTIME / name).read_text('utf-8')
                self.assertEqual(source.count(old), 1, old)
                RUNTIME_SOURCE_OVERRIDE[name] = source.replace(old, new)
                try:
                    result = unittest.TestResult()
                    VehicleClientTests(guard).run(result)
                finally:
                    RUNTIME_SOURCE_OVERRIDE.pop(name, None)
                self.assertTrue(result.failures or result.errors, guard + ' passed without its fix')

    def test_guard_vehicle_exit_does_not_require_releasing_movement(self):
        for held in ('W', 'LeftShift', 'RightControl'):
            with self.subTest(held=held):
                run = self.start("p.pos={X=15000,Y=0,Z=0};env.vehicle_key='H'")
                run("""
                    car=crewVehicle(42,'grav_cycle');car.PlayerState=nil;car.Controller=nil;tick();tick({H=true})
                    car.PlayerState=ps;car.Controller=pc;possess(car)
                """)
                run("held='" + held + "'")
                run("""
                    for i=1,4 do tick({[held]=true,H=true}) end
                    pc.bShowMouseCursor=true;tick({[held]=true})
                    pc.bShowMouseCursor=false;tick({[held]=true,H=true})
                    assert(#actions==1)
                    tick({[held]=true});tick({[held]=true,H=true});tick({[held]=true,H=true})
                """)
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|42', 'VEHICLE_ACTION|exit|42'])

    def test_guard_vehicle_hint_checks_engine_defaults_and_custom_remaps(self):
        setup = """
            env.vehicle_key='H'
            p.pos={X=15000,Y=0,Z=0}
            car=crewVehicle(42,'grav_cycle');car.PlayerState=nil;car.Controller=nil
            local find=StaticFindObject
            settings=object()
            function StaticFindObject(path)
             if path=='/Script/Engine.Default__InputSettings' then return settings end
             return find(path)
            end
            function name(s) return {ToString=function() return s end} end
            function binding(k) return {ActionName=name('Grenade'),Key={KeyName=name(k)}} end
            reads=0
            function array(key)
             return {binding(key),GetArrayNum=function(self)reads=reads+1;return #self end}
            end
            settings.ActionMappings=array('h')
            settings.AxisMappings=array('J')
            function warned()return not not label.text:find('H also has a game binding',1,true) end
        """
        for config, expected in (('', True),
                                 ("env.vehicle_bindings={remapped={grenade=true}}", False),
                                 ("env.vehicle_bindings={remapped={ski=true}}", True),
                                 ("settings.ActionMappings=nil;settings.AxisMappings=array('H')", True),
                                 ("settings=nil;env.vehicle_bindings={shared=true}", True),
                                 ("settings.ActionMappings[2]=binding('h');"
                                  "settings.ActionMappings[1].Key.KeyName.ToString=function()error('lost')end", True),
                                 ("settings.ActionMappings.GetArrayNum=function()error('bad array')end", False)):
            with self.subTest(config=config):
                run = self.start(setup + config)
                run("tick();assert(warned()==" + str(expected).lower() + ",label.text)")
                run("""
                    local n=reads;tick();tick();assert(reads==n)
                    tick({H=true});car.PlayerState=ps;car.Controller=pc;possess(car);tick();tick()
                    assert(label.text:find('Press H to get out',1,true))
                """)
                run("assert(warned()==" + str(expected).lower() + ",label.text)")
                run("tick({H=true});tick({H=true})")
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|42', 'VEHICLE_ACTION|exit|42'])

    def test_guard_the_players_own_key_boards_and_leaves_and_no_other(self):
        """FIX(vehicle-key) #859: one key gets in and out, the player's own from the Starter (G without one); E, F8,
        Home and BackSpace do nothing in or near a vehicle."""
        for chosen, key in (('nil', 'G'), ("'F'", 'F'), ("'W'", 'G')):
            with self.subTest(chosen=chosen):
                run = self.start(f'p.pos={{X=15000,Y=0,Z=0}};env.vehicle_key={chosen}')
                run("car=crewVehicle(42,'grav_cycle');car.PlayerState=nil;car.Controller=nil")
                run("for _,k in ipairs({'E','F8','Home','BackSpace'}) do tick();tick({[k]=true}) end;assert(#actions==0)")
                run(f"tick();tick({{{key}=true}});assert(actions[1]=='VEHICLE_ACTION|board|42')")
                run("car.PlayerState=ps;car.Controller=pc;possess(car)")
                run("for _,k in ipairs({'E','F8','Home','BackSpace'}) do tick();tick({[k]=true}) end;assert(#actions==1)")
                run(f"tick();tick({{{key}=true}});tick({{{key}=true}})")
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|42', 'VEHICLE_ACTION|exit|42'])

    def test_guard_the_screen_names_the_players_key_to_get_in_and_out(self):
        """FIX(vehicle-key) #859: next to a vehicle 'Press G to get in', in the seat 'Press G to get out', with the
        player's own key; never a key that doesn't work."""
        for chosen, key in self.SCREEN_KEYS:
            with self.subTest(chosen=chosen):
                self.screen(chosen, key)

    SCREEN_KEYS = (('nil', 'G'), ("'F'", 'F'), ("'W'", 'G'))

    def screen(self, chosen, key):
                run = self.start(f'p.pos={{X=15000,Y=0,Z=0}};env.vehicle_key={chosen}')
                run("car=crewVehicle(42,'grav_cycle');car.PlayerState=nil;car.Controller=nil;tick()")
                run(f"assert(label.text:find('Press {key} to get in: Grav Cycle',1,true),label.text)")
                run(f"tick();tick({{{key}=true}});car.PlayerState=ps;car.Controller=pc;possess(car);tick();tick()")
                run(f"assert(label.text:find('Press {key} to get out',1,true),label.text)")
                run("assert(not label.text:find('to get in',1,true) and not label.text:find('Press E',1,true))")

    def test_undo_proof_the_screen_must_name_the_key(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        for old, new in (("  local boardHint=car and (getIn..': '..titles[car.role])\n", "  local boardHint=car and titles[car.role]\n"),
                         ("    status=status..'    •    '..getOut\n", ""),
                         (" local getIn,getOut=('Press %s to get in'):format(useName),('Press %s to get out'):format(useName)\n",
                          " local getIn,getOut='Press G to get in','Press G to get out'\n")):
            self.assertEqual(source.count(old), 1, old)
            with self.subTest(undo=old.strip()[:40]):
                saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_client.lua')
                RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = source.replace(old, new)
                try:
                    failed = 0
                    for chosen, key in self.SCREEN_KEYS:
                        try:
                            self.screen(chosen, key)
                        except LuaError:
                            failed += 1
                    self.assertGreater(failed, 0)
                finally:
                    if saved is None:
                        RUNTIME_SOURCE_OVERRIDE.pop('vehicle_client.lua', None)
                    else:
                        RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = saved

    def board_reason(self):
        run = self.start('p.pos={X=15000,Y=0,Z=0}')
        run("car=crewVehicle(42,'grav_cycle');car.PlayerState=nil;car.Controller=nil;tick()")
        run("tick();tick({G=true});assert(actions[1]=='VEHICLE_ACTION|board|42')")
        run("assert(label.text:find('Boarding Grav Cycle',1,true),label.text)")
        # Another vehicle's answer, a word this Starter doesn't know and a text that isn't one: nothing changes.
        run("for _,t in ipairs({'board|43|path','board|42|later','board|42|path|x'}) do service.stationReply(pc,t) end")
        run("tick({},.05);assert(label.text:find('Boarding Grav Cycle',1,true),label.text)")
        run("service.stationReply(pc,'board|42|path');tick({},.05)")
        run("assert(label.text:find('Way to the vehicle is blocked',1,true),label.text)")
        run("assert(not label.text:find('Boarding',1,true),label.text)")

    def test_guard_the_screen_says_why_the_host_did_not_board(self):
        """FIX(vehicle-board-reason) T3BackEndServer#1231: the host's board|<id>|<word> for the vehicle the player
        just asked to board replaces 'Boarding ...' with its reason; any other vehicle's is ignored."""
        self.board_reason()

    def board_log(self):
        run = self.start('p.pos={X=15000,Y=0,Z=0}')
        run("""
            function park(id)
             if car then car.pos.X=0 end
             car=crewVehicle(id,'grav_cycle')
             car.PlayerState,car.Controller=nil,nil
            end
            function ask(id,after)
             local n=#actions
             tick({},after-.25);tick({G=true},.25)
             assert(actions[n+1]=='VEHICLE_ACTION|board|'..id,'missing board request')
            end
            park(42);tick({},.25);ask(42,.5)
        """)
        return run

    def board_lines(self):
        return [line for line in self.lua.globals().events.values() if line.startswith('VEHICLE_BOARD_REASON|')]

    def test_guard_only_the_displayed_board_reason_is_logged(self):
        """FIX(vehicle-board-reason-log) #1004: rejected notices and replies after the request are silent."""
        run = self.board_log()
        run("""
            service.stationReply(object(),'board|42|path')
            for _,t in ipairs({'board|43|path','board|42|later','board|42|path|x'}) do service.stationReply(pc,t) end
        """)
        self.assertEqual(self.board_lines(), [])
        run("""
            service.stationReply(pc,'board|42|path')
            service.stationReply(pc,'board|42|team')
            tick({},.25)
            assert(label.text:find('Way to the vehicle is blocked',1,true),label.text)
            ask(42,2);tick({},15);service.stationReply(pc,'board|42|taken')
        """)
        self.assertEqual(self.board_lines(), ['VEHICLE_BOARD_REASON|42|path'])

    def test_guard_board_log_retries_do_not_extend_the_five_second_limit(self):
        run = self.board_log()
        run("""
            service.stationReply(pc,'board|42|path')
            ask(42,2.5);service.stationReply(pc,'board|42|path');tick({},.25)
            assert(label.text:find('Way to the vehicle is blocked',1,true),label.text)
        """)
        self.assertEqual(self.board_lines(), ['VEHICLE_BOARD_REASON|42|path'])
        run("ask(42,2.25);service.stationReply(pc,'board|42|path')")
        self.assertEqual(self.board_lines(), ['VEHICLE_BOARD_REASON|42|path'] * 2)

    def test_guard_board_log_separates_reasons_and_vehicles(self):
        run = self.board_log()
        run("""
            service.stationReply(pc,'board|42|path')
            ask(42,2);service.stationReply(pc,'board|42|team')
            park(43);ask(43,2);service.stationReply(pc,'board|43|team')
        """)
        self.assertEqual(self.board_lines(), ['VEHICLE_BOARD_REASON|42|path', 'VEHICLE_BOARD_REASON|42|team',
                                              'VEHICLE_BOARD_REASON|43|team'])

    def test_guard_board_log_forgets_a_previous_clock(self):
        run = self.board_log()
        run("""
            service.stationReply(pc,'board|42|path')
            tick({},-.25);ask(42,3);service.stationReply(pc,'board|42|path')
        """)
        self.assertEqual(self.board_lines(), ['VEHICLE_BOARD_REASON|42|path'] * 2)

    def test_guard_board_log_ignores_a_seat_change_in_the_same_vehicle(self):
        run = self.start("env.vehicle_rules={seat_switch='on'}")
        run("""
            crewVehicle(42,'assault_tank')
            local seat=ride(42);pc.AcknowledgedPawn,ps.PawnPrivate=seat,seat
            tick();tick();tick({F1=true})
            assert(actions[1]=='VEHICLE_ACTION|seat_driver|42')
            service.stationReply(pc,'board|42|path')
        """)
        self.assertEqual(self.board_lines(), [])

    def test_undo_proof_the_board_reason_guard_fails_without_its_fix(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        for old, new in (("  local refusedId,refusedWord=text:match('^board|([1-9]%d*)|([a-z]+)$')\n",
                          "  local refusedId,refusedWord\n"),
                         (" and tonumber(refusedId)==request.id and boardReplies[refusedWord]\n",
                          " and boardReplies[refusedWord]\n")):
            self.assertEqual(source.count(old), 1, old)
            with self.subTest(undo=old.strip()[:40]):
                RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = source.replace(old, new)
                try:
                    with self.assertRaises(LuaError):
                        self.board_reason()
                finally:
                    RUNTIME_SOURCE_OVERRIDE.pop('vehicle_client.lua', None)

    # FIX(vehicle-exit-first) T3FrontEndClient#856: drive, shoot, press E, with the simple drive and the full one.
    LEAVE = "mount(42,'ROLE',false);tick();for i=1,20 do tick({W=true},.05) end;for i=1,10 do tick(held,.05) end;" \
            "tick({},.2);tick({G=true},.05)"

    def test_guard_shot_records_say_what_the_screen_centre_is(self):
        """FIX(vehicle-aim-said) T3BackEndServer#1205: as the launch record of shot 1, 11, 21 ... of the driven vehicle
        arrives: the host's number, the record's age, the trail's angles, the camera's world yaw and pitch, the pawn's
        yaw, the heading sent and the look. Not for another vehicle's shots, nor for other numbers."""
        run = self.start(WEAPON_FIXTURE)
        run("mount(42,'grav_cycle',false);tick();for i=1,20 do tick({},.05) end")
        run("""
            local cam=pc:GetViewTarget()
            function cam:K2_GetActorRotation() return {Pitch=-5,Yaw=30,Roll=0} end
            function pc:GetControlRotation() return {Pitch=0,Yaw=25,Roll=0} end
            local function record(id,n) return 'L|'..id..'|'..n..'|0|1|0|0|100|0|9000|0|1000|40' end
            for n=1,21 do service.shot(pc,record(42,n)) end
            service.shot(pc,record(43,1))
        """)
        lines = [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_AIM_SEEN|')]
        self.assertEqual([l.split('|')[2] for l in lines], ['n=1', 'n=11', 'n=21'], lines)
        self.assertRegex(lines[0], r'^VEHICLE_AIM_SEEN\|42\|n=1\|t=-?\d+\.\d\d\|age_ms=40\|trail=90\.0/0\.0'
                                   r'\|camera=30\.0/-5\.0\|pawn=-?\d+\.\d\|heading=25\.0\|look=-?\d+\.\d$')

    def test_guard_e_leaves_the_vehicle_whatever_the_drive(self):
        for rules in ('nil', "{handling='full'}"):
            for role in ('grav_cycle', 'assault_tank', 'scout_flier'):
                with self.subTest(rules=rules, role=role):
                    run = self.start(WEAPON_FIXTURE + f'env.vehicle_rules={rules}')
                    run(self.LEAVE.replace('ROLE', role))
                    self.assertEqual([a for a in self.actions() if 'exit' in a], ['VEHICLE_ACTION|exit|42'])
                    events = list(self.lua.globals().events.values())
                    self.assertFalse([e for e in events if e.startswith(('VEHICLE_UNAVAILABLE|', 'VEHICLE_RIDE_END|'))])

    def test_guard_the_driver_hands_back_the_exit_before_its_drive(self):
        """FIX(vehicle-exit-first): the exit returns before the full drive's energy step, which E gives no thrust."""
        source = (RUNTIME / 'vehicle_driver.lua').read_text('utf-8')
        self.assertLess(source.index("return 'exit',s.pawn"), source.index('local may=command.thrust>0'))

    def test_guard_an_exit_that_cannot_be_sent_says_why(self):
        """FIX(vehicle-exit-said) #856: the driver's exit for another body is not sent; the line names the reason."""
        run = self.start(WEAPON_FIXTURE + """
            local driver=modules.driver
            modules.driver=function(...)
             local d=driver(...)
             local tick=d.tick
             d.tick=function(pc,now,ok)
              if other then local o=other;other=nil;return 'exit',o end
              return tick(pc,now,ok)
             end
             return d
            end
        """)
        run("mount(42,'grav_cycle',false);tick();local car2=vehicle(43,'grav_cycle');tick({},.05);other=car2;tick({},.05)")
        self.assertEqual([a for a in self.actions() if 'exit' in a], [])
        self.assertIn('VEHICLE_EXIT_NOT_SENT|other_body', list(self.lua.globals().events.values()))

    def test_native_first_person_refresh_only_after_acknowledged_infantry_return(self):
        # vehicle-exit-view-no-flash: every exit gets one third/first refresh ('wrong': the camera 60 cm below the eyes,
        # in the chest, is put right by it), and only after the acknowledged infantry return.
        for mode in ('normal', 'wrong', 'third', 'death', 'external'):
            with self.subTest(mode=mode):
                run = self.start()
                run(f"mode='{mode}'")
                run("""
                    changes=0;third=mode=='third';p.BaseEyeHeight=62
                    local function lensAt(z) return {GetCameraLocation=function() return {X=p.pos.X,Y=p.pos.Y,Z=p.pos.Z+z} end} end
                    pc.PlayerCameraManager=lensAt(mode=='wrong' and 2 or 62)
                    function pc:IsThirdPerson()return third end
                    function pc:ToggleThirdPerson()changes=changes+1;third=not third
                     if not third then pc.PlayerCameraManager=lensAt(62)
                     -- vehicle-exit-view-third: the third-person camera on its boom, 300 cm behind the body.
                     else pc.PlayerCameraManager={GetCameraLocation=function() return {X=p.pos.X-300,Y=p.pos.Y,Z=p.pos.Z+62} end} end
                    end
                    local car=vehicle(13,'scout_flier');possess(car);tick();tick()
                    pc.Pawn=nil;tick();assert(camera.dead)
                    possess(p);pc.AcknowledgedPawn=car;tick();assert(changes==0)
                    pc.AcknowledgedPawn=p;ps.PawnPrivate=p
                    if mode=='death' then ps.r_bDead=true end
                    if mode=='external' then pc.target=object() end
                    for _=1,25 do tick() end
                    -- vehicle-exit-view-third: a player in third person gets the same one refresh and keeps third person.
                    assert(changes==((mode=='normal' or mode=='wrong' or mode=='third') and 2 or 0) and third==(mode=='third'),'switches: '..changes)
                """)

    # FIX(vehicle-exit-view-settle) #1107, FIX(vehicle-exit-view-no-flash) #749, T3FrontEndClient#813: the body settled
    # at once in first person, one cycle, every check good for 3 s.
    RESTORED = 'VEHICLE_EXIT_VIEW|restored|cycles=1|settle_ticks=3|third=0|camera_cm=0|body_hidden=1|on_foot=1'

    # The eyes where the engine puts them by default (the body's place and its eye height), the camera on them, and the
    # body as the game shows it on foot in first person, read on foot before the ride (vehicle-exit-view-own-body).
    # chest: the camera 60 cm below the eyes, as DMW saw it before #1107.
    EXIT_VIEW = """
        changes,third=0,false
        function pc:IsThirdPerson()return third end
        function pc:ToggleThirdPerson()changes=changes+1;if not stuck then third=not third end end
        p.BaseEyeHeight=62;eyes={X=p.pos.X,Y=p.pos.Y,Z=p.pos.Z+62};lens=eyes;p.Mesh={bOwnerNoSee=true}
        chest={X=eyes.X,Y=eyes.Y,Z=eyes.Z-60}
        function p:GetPawnViewLocation() error('loaded_identity_required') end
        pc.PlayerCameraManager={GetCameraLocation=function()return lens end}
        possess(p);for _=1,4 do tick() end
        function exits()
         local out={}
         for _,e in ipairs(events) do if e:match('^VEHICLE_EXIT_VIEW|') then out[#out+1]=e end end
         return out
        end
        car=vehicle(13,'scout_flier');possess(car);tick();tick()
    """

    def exit_view_lines(self):
        return list(self.lua.globals().exits().values())

    def test_exit_view_restores_when_the_ride_ends_before_the_pawn_changes(self):
        # FIX(vehicle-exit-view) #749: the host may end the ride (here the hull parks) a tick before
        # the client sees the infantry pawn. The camera is released first; the restore must still run.
        run = self.start()
        run(self.EXIT_VIEW)
        run("""
            assert(camera and not camera.dead)
            car.CharacterMovement.MovementMode=1;tick()
            assert(camera.dead and pc.target==car and pc.Pawn==car)
            possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p
            for _=1,25 do tick() end
            assert(changes==2 and third==false)
        """)
        self.assertEqual(self.exit_view_lines(), [self.RESTORED])

    def test_exit_view_reports_each_skip_once(self):
        # FIX(vehicle-exit-view) #749: a skipped or failed restore says why, once per exit.
        cases = {
            # vehicle-exit-view-third: third person is no reason to skip; a view the game can't say is.
            'unknown': ('third=nil', 'skipped|view_unknown'),
            'death': ('ps.r_bDead=true', 'skipped|dead'),
            'external': ('pc.target=object()', 'skipped|other_view'),
            'cursor': ('pc.bShowMouseCursor=true', 'skipped|timeout|cursor'),
            'look': ('pc.ignoreLook=true', 'skipped|timeout|look_ignored'),
            'unacknowledged': ('pc.AcknowledgedPawn=car', 'skipped|timeout|acknowledged'),
            'toggle': ('stuck=true;lens=chest', 'skipped|toggle_no_effect'),
        }
        for mode, (setup, line) in cases.items():
            with self.subTest(mode=mode):
                run = self.start()
                run(self.EXIT_VIEW)
                run("""
                    pc.Pawn=nil;tick();assert(camera.dead)
                    possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p
                """)
                run(setup)
                run("for _=1,25 do tick() end")
                self.assertEqual(self.exit_view_lines(), ['VEHICLE_EXIT_VIEW|' + line])

    def test_exit_view_reports_a_toggle_that_leaves_the_camera_in_the_body(self):
        # FIX(vehicle-exit-view) #749: the toggles ran but the camera stayed in the chest and the body
        # stayed visible to its owner. The check line one tick later shows it.
        run = self.start()
        run(self.EXIT_VIEW)
        run("""
            pc.Pawn=nil;tick();assert(camera.dead)
            possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p
            lens=chest;p.Mesh.bOwnerNoSee=false
            for _=1,40 do tick() end
            assert(changes==8 and third==false)
        """)
        # FIX(vehicle-exit-view-settle) #1107: it tries four cycles, then says what it saw.
        self.assertEqual(self.exit_view_lines(), ['VEHICLE_EXIT_VIEW|unrestored|cycles=4|settle_ticks=3|third=0'
                                                  '|camera_cm=60|body_hidden=0|on_foot=1'])

    # FIX(vehicle-exit-view-after-stop) #1107 [MUST STAY ACTIVE]: the vehicles stop as the ride ends (an error, the
    # match, leaving). The exit view still comes back.
    STOPS = {
        'after_the_pawn_changed': "possess(p);tick();service.stop()",
        'while_still_seated': "service.stop();possess(p)",
    }

    def stopped_exit(self, stop):
        run = self.start()
        run(self.EXIT_VIEW)
        run("assert(camera and not camera.dead)")
        run(stop)
        run("""
            assert(camera.dead)
            pc.AcknowledgedPawn=p;ps.PawnPrivate=p
            for _=1,40 do if scheduled or side then tick() end end
            assert(scheduled==nil and side==nil,'the restore never ended')
        """)
        return self.lua.globals().changes, self.exit_view_lines()

    def test_guard_exit_view_comes_back_when_the_vehicles_stop_after_the_pawn_changed(self):
        changes, lines = self.stopped_exit(self.STOPS['after_the_pawn_changed'])
        self.assertEqual((changes, lines), (2, [self.RESTORED]))

    def test_guard_exit_view_comes_back_when_the_vehicles_stop_while_still_seated(self):
        changes, lines = self.stopped_exit(self.STOPS['while_still_seated'])
        self.assertEqual((changes, lines), (2, [self.RESTORED]))

    def test_guard_exit_view_restores_when_vehicles_stop_before_the_first_infantry_tick(self):
        # T3BackEndServer#1377: possession changed but the view update has not seen the new pawn yet.
        for target in ('p', 'camera'):
            with self.subTest(target=target):
                lines = self.settle_run(f"""
                    assert(camera and pc.target==camera)
                    possess(p);pc.target={target};pc.AcknowledgedPawn=p;ps.PawnPrivate=p
                    settle();lens=chest;service.stop()
                    for _=1,40 do if scheduled or side then tick() end end
                    assert(camera.dead and not scheduled and not side)
                """)
                self.assertEqual((self.lua.eval('eyes.Z-lens.Z'), self.lua.globals().changes, lines),
                                 (0, 2, [self.RESTORED]))
                self.assertTrue(self.lua.eval('pc.target==p and third==false'))

    def test_guard_exit_view_preserves_other_views_when_vehicles_stop_before_the_first_infantry_tick(self):
        # vehicle-exit-view-third (#1377): third person is the player's own view, repaired, not another view left alone.
        for state in ('ps.r_bDead=true', 'pc.target=object()'):
            with self.subTest(state=state):
                changes, lines = self.stopped_exit(f"""
                    possess(p);{state}
                    priorTarget,priorThird=pc.target,third
                    service.stop()
                """)
                self.assertEqual(changes, 0)
                self.assertTrue(self.lua.eval('pc.target==priorTarget and third==priorThird'))
                self.assertFalse(any(line.startswith('VEHICLE_EXIT_VIEW|restored|') for line in lines))

    def test_guard_exit_view_waits_for_the_infantry_target_during_shutdown(self):
        # #749 and #813: the target and the pawn can arrive in either order around a wreck.
        for pending in ('pc.target=nil', 'pc.target=car', 'camera.dead=true',
                        'camera.dead=true;car.dead=true;pc.target=camera', 'pc.Pawn=nil;pc.target=nil'):
            with self.subTest(pending=pending):
                lines = self.settle_run(f"""
                    service.wreck(pc,'13')
                    possess(p);settle();lens=chest
                    {pending}
                    service.stop()
                    assert(changes==0)
                    possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p
                    for _=1,40 do if scheduled or side then tick() end end
                    assert(not scheduled and not side and not third)
                """)
                self.assertEqual((self.lua.eval('eyes.Z-lens.Z'), self.lua.globals().changes, lines),
                                 (0, 2, [self.RESTORED]))

    def test_guard_exit_view_abandons_a_pending_target_on_loss_of_control(self):
        # vehicle-exit-view-third (#1377): third person is the player's own view, repaired, not another view left alone.
        for loss in ('pc.target=object()', 'ps.r_bDead=true', 'ps.bOnlySpectator=true',
                     'ps.r_TeamId=1', 'pc.PlayerState=object()'):
            with self.subTest(loss=loss):
                lines = self.settle_run(f"""
                    possess(p);pc.target=nil;settle();lens=chest;service.stop()
                    assert(scheduled or side)
                    pc.target=p;pc.AcknowledgedPawn=p;ps.PawnPrivate=p
                    {loss}
                    local target=pc.target
                    for _=1,40 do if scheduled or side then tick() end end
                    assert(not scheduled and not side and changes==0 and pc.target==target)
                """)
                self.assertEqual(len(lines), 1)
                self.assertIn('|skipped|', lines[0])

    def test_exit_view_after_a_stop_ends_when_the_world_is_gone(self):
        run = self.start()
        run(self.EXIT_VIEW)
        run("possess(p);tick();service.stop();live=false;for _=1,3 do if scheduled or side then tick() end end")
        self.assertEqual(self.lua.globals().changes, 0)
        self.assertEqual(self.exit_view_lines(), ['VEHICLE_EXIT_VIEW|skipped|world'])
        self.assertIsNone(self.lua.globals().scheduled)
        self.assertIsNone(self.lua.globals().side)

    def test_exit_view_guards_fail_when_a_stop_drops_the_restore(self):
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf-8')
        call = "  closed,resume=true,nil\n  finish()"
        self.assertEqual(source.count(call), 1)
        real = Path.read_text

        def without(path, *args, **kwargs):
            text = real(path, *args, **kwargs)
            return text.replace(call, "  closed,resume,returning,checking=true,nil,nil,nil") if path.name == 'vehicle_view.lua' else text
        with unittest.mock.patch.object(Path, 'read_text', without):
            for stop in self.STOPS.values():
                changes, lines = self.stopped_exit(stop)
                self.assertEqual((changes, lines), (0, []))

    def test_guard_an_error_stop_says_whether_vehicles_may_start_again(self):
        # FIX(vehicle-runtime-restart) T3BackEndServer#1107: only a stop that cleaned up fully may be restarted.
        for cleaned in (True, False):
            with self.subTest(cleaned=cleaned):
                run = self.start()
                run("possess(vehicle(13,'scout_flier'));tick();tick()")
                if not cleaned:
                    run("service.close=function() return false,'held' end")
                run("""
                    function clock:GetTimeSeconds() error('clock broke') end
                    tick()
                    assert(scheduled==nil or side==nil)
                """)
                lua = self.lua.globals()
                self.assertEqual(lua.service.failed, True if cleaned else None)
                self.assertTrue(any(e.startswith('VEHICLE_UNAVAILABLE|') for e in lua.events.values()))
                self.lua.execute("events={}")

    # FIX(vehicle-close-each-step) T3BackEndServer#1107 [MUST STAY ACTIVE]: one clean-up step that fails while the
    # vehicles stop leaves the others done: the exit view and the first-person gun still come back.
    # BROKEN names the step that throws, CLOSING turns it on as the vehicles stop.
    BREAKS = {
        'vehicle_client.lua': (
            ("local poses={}\n",
             "local poses=setmetatable({},{__pairs=function(t) if BROKEN=='poses' and CLOSING then error('pose broke') end;return next,t,nil end})\n"),
            ("local anim=cosmetic(env.pads and env.sceneryMeshes,'anim')\n",
             "local anim=cosmetic(env.pads and env.sceneryMeshes,'anim')\n do local real=anim;anim=function(...) if BROKEN=='anim' and CLOSING then error('anim broke') end;return real(...) end end\n"),
            (" local function restoreGun()\n",
             " local function restoreGun()\n  if BROKEN=='gun' and CLOSING then error('gun broke') end\n"),
        ),
        'vehicle_view.lua': (
            (" local function close()\n",
             " local function close()\n  if BROKEN=='view' and CLOSING then error('view broke') end\n"),
        ),
    }
    BROKEN_HUD = """
        local factory=modules.hud
        modules.hud=function(e)
         local hud,remove,guide=factory(e)
         return hud,function(...) if BROKEN=='hud' and CLOSING then error('hud broke') end;return remove(...) end,guide
        end
    """

    def broken_start(self, setup=''):
        real = Path.read_text

        def broken(path, *args, **kwargs):
            text = real(path, *args, **kwargs)
            for old, new in self.BREAKS.get(path.name, ()):
                self.assertEqual(text.count(old), 1, old)
                text = text.replace(old, new)
            return text
        with unittest.mock.patch.object(Path, 'read_text', broken):
            return self.start(WEAPON_FIXTURE + self.BROKEN_HUD + setup)

    def stop_with_a_broken_step(self, step):
        run = self.broken_start()
        run(self.EXIT_VIEW)
        run(f"""
            BROKEN={'nil' if step is None else repr(step)}
            gun=object();gun.visible=true;gun.kids={{}}
            function gun:GetNumChildrenComponents()return #self.kids end
            function gun:GetChildComponent(n)return self.kids[n+1] end
            function gun:IsVisible()return self.visible end
            heavy=object();heavy.visible=true;heavy.kids={{}};heavy.parent=gun;gun.kids[1]=heavy
            function heavy:GetAttachParent()return self.parent end
            function heavy:GetNumChildrenComponents()return 0 end
            function heavy:IsVisible()return self.visible end
            function heavy:SetVisibility(v)self.visible=v end
            function p:GetGunMesh1P()return gun end
            tick();tick()
            assert(not heavy.visible,'the gun effect was never hidden')
            CLOSING=true;service.stop();possess(p)
            pc.AcknowledgedPawn=p;ps.PawnPrivate=p
            for _=1,40 do if scheduled or side then tick() end end
        """)
        lua = self.lua.globals()
        events = list(lua.events.values())
        return lua.changes, self.exit_view_lines(), lua.heavy.visible, events

    def test_guard_one_failed_close_step_leaves_the_exit_view_and_the_gun_done(self):
        for step in ('poses', 'anim', 'hud', 'gun', 'view'):
            with self.subTest(step=step):
                changes, lines, gun, events = self.stop_with_a_broken_step(step)
                if step != 'view':
                    self.assertEqual((changes, lines), (2, [self.RESTORED]))
                if step != 'gun':
                    self.assertTrue(gun, 'the gun effect stayed hidden')
                errors = [e for e in events if e.startswith('VEHICLE_CLOSE_ERROR|')]
                self.assertEqual([e.split('|')[1] for e in errors], [step])

    def test_guard_a_partial_close_refuses_the_restart(self):
        for step in (None, 'hud'):
            with self.subTest(step=step):
                run = self.broken_start()
                run(f"""
                    BROKEN={'nil' if step is None else repr(step)}
                    possess(vehicle(13,'scout_flier'));tick();tick()
                    CLOSING=true
                    function clock:GetTimeSeconds() error('clock broke') end
                    tick()
                """)
                lua = self.lua.globals()
                self.assertEqual(lua.service.failed, True if step is None else None)
                self.assertTrue(any(e.startswith('VEHICLE_UNAVAILABLE|') for e in lua.events.values()))
                self.lua.execute("events={}")

    def test_close_step_guards_fail_when_one_step_stops_the_rest(self):
        source = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        call = "         close=close}\n"
        self.assertEqual(source.count(call), 1)
        old = ("         close=function()\n          for id,r in pairs(poses) do clearPose(id,r) end\n"
               "          restoreGun();closed=true;order=nil;request=nil;pending={};sound('close');lights('close');"
               "anim('close');debris('close');nozzles('close');fx('close');expire();remove();view.close() end}\n")
        partial = "  if #failed>0 then return false,table.concat(failed,',') end\n"
        self.assertEqual(source.count(partial), 1)
        real = Path.read_text
        # The one-line close stops at its first failure; a close that hides its failure claims a full clean-up.
        for undo, guard in (((call, old), 'test_guard_one_failed_close_step_leaves_the_exit_view_and_the_gun_done'),
                            ((partial, ''), 'test_guard_a_partial_close_refuses_the_restart')):
            def without(path, *args, undo=undo, **kwargs):
                text = real(path, *args, **kwargs)
                return text.replace(*undo) if path.name == 'vehicle_client.lua' else text
            with unittest.mock.patch.object(Path, 'read_text', without):
                result = unittest.TestResult()
                VehicleClientTests(guard).run(result)
            self.assertTrue(result.failures or result.errors, guard + ' passed without its fix')

    def test_exit_view_stays_quiet_while_still_seated(self):
        # FIX(vehicle-exit-view) #749: a ride that ends without an exit (still seated) is not reported.
        run = self.start()
        run(self.EXIT_VIEW)
        run("car.CharacterMovement.MovementMode=1;for _=1,60 do tick() end;assert(changes==0)")
        self.assertEqual(self.exit_view_lines(), [])

    # FIX(vehicle-exit-view-settle) #1107: the engine as DMW saw it after a ride on GS01. A switch to first person over a
    # body that hasn't settled (still on the hull, flying, no collision), or a switch back in the same tick, leaves the
    # body visible to its owner and the camera in the chest. exitRide(unsettled, wrong): wrong, the view the possession
    # left is the chest (the case a cycle repairs).
    SETTLE = EXIT_VIEW + """
        function settledNow()
         local m=p.CharacterMovement.MovementMode
         return p.RootComponent.parent==nil and (m==1 or m==3) and p.collision==true
        end
        FOOT=p.Mesh.bOwnerNoSee
        function pc:ToggleThirdPerson()
         changes=changes+1
         local sameTick=lastToggle==now
         lastToggle=now
         third=not third
         if not third then
          local good=settledNow() and not sameTick
          if good then p.Mesh.bOwnerNoSee=FOOT else p.Mesh.bOwnerNoSee=not FOOT end
          lens=good and eyes or chest
          if good then inBody=false end
          if not settledNow() then firstUnsettled=true end
          if sameTick then sameTickSwitch=true end
         end
        end
        function unsettle() p.RootComponent.parent=car;p.CharacterMovement.MovementMode=5;p.collision=false end
        function exitRide(unsettled,wrong)
         pc.Pawn=nil;tick();possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p
         if unsettled then unsettle() end
         if wrong then lens=chest;p.Mesh.bOwnerNoSee=false end
        end
        function settle() p.RootComponent.parent=nil;p.CharacterMovement.MovementMode=3;p.collision=true end
        -- Ticks until the cycle has gone to third person (or n ticks).
        function untilThird(n) for _=1,n or 20 do if third then return end;tick() end end
    """

    # One cycle that put the view right, then every check good for 3 s.
    CYCLED = RESTORED

    def settle_run(self, script):
        run = self.start()
        run(self.SETTLE)
        run(script)
        return self.exit_view_lines()

    def test_guard_exit_view_settles_in_first_person_without_a_switch(self):
        """FIX(vehicle-exit-view-no-flash) #749, T3FrontEndClient#813: the body still on the hull after the ride: no
        switch while it settles; then exactly one cycle, and the check finds the view right and ends it."""
        lines = self.settle_run("""
            exitRide(true)
            for _=1,6 do tick() end
            assert(third==false and changes==0,'switched while the body settles')
            settle()
            for _=1,25 do tick() end
            assert(third==false and changes==2,'not one cycle: '..changes)
        """)
        self.assertEqual(lines, [self.RESTORED])

    def test_guard_exit_view_holds_third_person_until_the_body_settles(self):
        # A wrong view gets a cycle; the body leaves its settled state as the cycle goes to third person.
        lines = self.settle_run("""
            exitRide(false,true)
            untilThird()
            assert(third==true and changes==1,'no cycle for a wrong view')
            unsettle()
            for _=1,6 do tick() end
            assert(third==true and changes==1,'not held in third person while the body settles')
            p.RootComponent.parent=nil;tick()
            p.CharacterMovement.MovementMode=3;tick()
            p.collision=true;tick();tick()
            assert(third==true and changes==1,'first person before three settled ticks')
            tick()
            assert(third==false and changes==2 and not firstUnsettled)
            for _=1,20 do tick() end
            assert(changes==2)
        """)
        self.assertEqual(lines, [self.CYCLED])

    def test_guard_exit_view_never_switches_twice_in_one_tick(self):
        lines = self.settle_run("exitRide(false,true);for _=1,25 do tick() end;assert(changes==2 and not sameTickSwitch)")
        self.assertEqual(lines, [self.CYCLED])

    def test_guard_exit_view_starts_again_when_a_check_sees_the_body(self):
        # vehicle-exit-view-own-body: the body unlike this player's own on foot (hidden from its owner there).
        lines = self.settle_run("""
            exitRide()
            for _=1,15 do tick() end
            assert(changes==2 and third==false)
            p.Mesh.bOwnerNoSee=false
            for _=1,30 do tick() end
            assert(changes==4 and third==false)
        """)
        self.assertEqual(lines, [self.RESTORED.replace('cycles=1', 'cycles=2')])

    def test_exit_view_gives_up_after_four_cycles_and_says_what_it_saw(self):
        lines = self.settle_run("""
            exitRide(false,true)
            function pc:ToggleThirdPerson() changes=changes+1;third=not third;p.Mesh.bOwnerNoSee=false;lens=chest end
            for _=1,60 do tick() end
            assert(changes==8 and third==false)
        """)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|unrestored|cycles=4|settle_ticks=3|third=0|camera_cm=60|body_hidden=0'
                                 '|on_foot=1'])

    def test_guard_exit_view_leaves_a_player_who_chose_third_person(self):
        lines = self.settle_run("""
            exitRide()
            for _=1,15 do tick() end
            assert(changes==2)
            third=true
            for _=1,20 do tick() end
            assert(changes==2 and third==true,'acted while the game was in third person')
        """)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|stopped|player_third|cycles=1|settle_ticks=3|third=1|camera_cm=0'
                                 '|body_hidden=1|on_foot=1'])

    def test_guard_exit_view_stops_when_the_game_is_in_third_person_before_another_cycle(self):
        # The check sees the body and starts a cycle; by the next tick the game is in third person on its own.
        lines = self.settle_run("""
            exitRide()
            for _=1,15 do tick() end
            assert(changes==2)
            p.Mesh=setmetatable({},{__index=function(_,k) if k=='bOwnerNoSee' then third=true;return false end end})
            for _=1,20 do tick() end
            assert(changes==2 and third==true,'acted while the game was in third person')
        """)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|stopped|third_person|cycles=1|settle_ticks=0'])

    def test_guard_exit_view_gives_first_person_back_after_a_death_in_third_person(self):
        lines = self.settle_run("""
            exitRide(false,true)
            untilThird()
            unsettle()
            for _=1,6 do tick() end
            assert(third==true and changes==1)
            ps.r_bDead=true
            for _=1,5 do tick() end
            assert(third==true and changes==1,'acted on a dead player')
            ps.r_bDead=false;settle();tick()
            assert(third==false and changes==2)
            for _=1,10 do tick() end
            assert(changes==2)
        """)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|stopped|dead|cycles=1|settle_ticks=0'])
        self.assertIn('VEHICLE_EXIT_VIEW_OWED|first_person|third=0', list(self.lua.globals().events.values()))

    # FIX(vehicle-exit-view-third) T3BackEndServer#1377: the native third-person camera as the GS01
    # test-v2026.12.30.003 log left it. The possession puts it in the chest; a switch over a settled body puts it back
    # on the boom, 300 cm behind and 40 cm above the eyes (303 cm). The player turned third person on with the game's
    # own key during the first ride, which our chase camera hides, and got off three times in it.
    THIRD = SETTLE + """
        boom={X=eyes.X-300,Y=eyes.Y,Z=eyes.Z+40}
        function pc:ToggleThirdPerson()
         changes=changes+1
         local sameTick=lastToggle==now
         lastToggle=now
         third=not third
         local good=settledNow() and not sameTick
         if third then lens=good and boom or chest else lens=good and eyes or chest end
        end
        function rideInThird() third=true end
        function exitInThird(unsettled) exitRide(unsettled);lens=chest end
        function untilFirst(n) for _=1,n or 20 do if not third then return end;tick() end end
    """
    THIRD_RESTORED = ('VEHICLE_EXIT_VIEW|restored|cycles=1|settle_ticks=3|third=1|camera_cm=303|body_hidden=1'
                      '|on_foot=1|drop_cm=-40')

    def third_run(self, script):
        run = self.start()
        run(self.THIRD)
        run(script)
        return self.exit_view_lines()

    def test_guard_exit_view_gives_a_third_person_player_a_working_third_person_view(self):
        """FIX(vehicle-exit-view-third) T3BackEndServer#1377: three exits in third person, as in the log. Each one ends
        in third person with the camera on the boom, after one cycle, and says so; none is a skip."""
        lines = self.third_run("""
            rideInThird()
            for ride=1,3 do
             if ride>1 then possess(car);tick();tick() end
             exitInThird()
             for _=1,40 do tick() end
             assert(third==true and changes==2*ride,'ride '..ride..': switches '..changes)
             assert(lens==boom,'ride '..ride..': camera not on the boom')
            end
        """)
        self.assertEqual(lines, [self.THIRD_RESTORED] * 3)

    def test_guard_exit_view_third_person_key_during_a_bike_and_a_tank_ride(self):
        """FIX(vehicle-exit-view-before) T3BackEndServer#1377: the same log's Grav Cycle and Beowulf exits. The game's
        own third-person key pressed during the ride changes nothing on screen (the chase camera is the view), and the
        exit gives back the first person the player boarded in: one switch, once the body has settled."""
        for n, role in ((21, 'grav_cycle'), (22, 'assault_tank')):
            with self.subTest(role=role):
                lines = self.third_run(f"""
                    exitRide();for _=1,40 do tick() end
                    assert(third==false and changes==2);changes=0
                    car=vehicle({n},'{role}');possess(car);tick();tick()
                    local view=pc.target
                    for _=1,3 do tick() end
                    third=true
                    for _=1,5 do tick() end
                    assert(changes==0 and pc.target==view,'acted on the key during the ride')
                    exitInThird(true)
                    for _=1,6 do tick() end
                    assert(third==true and changes==0,'switched while the body settles')
                    settle()
                    for _=1,40 do tick() end
                    assert(third==false and changes==1 and lens==eyes,'not first person: '..changes)
                """)
                # The harness's first ride (a Shrike) ends on foot in first person, then the ride under test.
                self.assertEqual(lines, [self.RESTORED, self.RESTORED])

    def test_guard_exit_view_gives_back_the_view_from_before_the_ride_in_the_logs_sequence(self):
        """FIX(vehicle-exit-view-before) T3BackEndServer#1377: GS01 test-v2026.12.30.003, Katabatic, in order: on foot
        in first person, three Grav Cycle rides (the key pressed during the first), then a Beowulf. Every exit ends in
        first person, the view from before the ride; only the first exit needs a switch."""
        lines = self.third_run("""
            exitRide();for _=1,40 do tick() end
            assert(third==false);changes=0
            local function ride(n,role,press)
             car=vehicle(n,role);possess(car);for _=1,5 do tick() end
             if press then third=true;for _=1,5 do tick() end end
             if third then exitInThird() else exitRide() end
             for _=1,40 do tick() end
             assert(third==false and lens==eyes,role..' exit not in first person')
            end
            ride(21,'grav_cycle',true)
            assert(changes==1,'first exit: '..changes)
            ride(21,'grav_cycle');ride(21,'grav_cycle');ride(22,'assault_tank')
            assert(changes==7,'later exits: '..changes)
        """)
        self.assertEqual(lines, [self.RESTORED] * 5)

    def test_guard_exit_view_gives_third_person_back_to_a_player_who_boarded_in_it(self):
        """FIX(vehicle-exit-view-before) T3BackEndServer#1377: on foot in third person, the key to first person during
        the ride: the exit gives third person back, on the boom."""
        lines = self.third_run("""
            rideInThird();exitInThird();for _=1,40 do tick() end
            assert(third==true and lens==boom);changes=0
            for _=1,5 do tick() end
            car=vehicle(21,'grav_cycle');possess(car);for _=1,5 do tick() end
            third=false;for _=1,5 do tick() end
            exitRide();for _=1,40 do tick() end
            assert(third==true and changes==1 and lens==boom,'not third person: '..changes)
        """)
        self.assertEqual(lines, [self.THIRD_RESTORED] * 2)

    def test_guard_exit_view_from_before_survives_a_seat_change_and_a_wreck(self):
        """FIX(vehicle-exit-view-before) T3BackEndServer#1377: boarded in first person, the key pressed, then another
        vehicle without getting off, and that one wrecked: the exit still gives first person back."""
        lines = self.third_run("""
            exitRide();for _=1,40 do tick() end
            changes=0
            car=vehicle(21,'grav_cycle');possess(car);for _=1,5 do tick() end
            third=true;for _=1,5 do tick() end
            car=vehicle(22,'assault_tank');possess(car);for _=1,10 do tick() end
            car.dead=true
            exitInThird();for _=1,40 do tick() end
            assert(third==false and changes==1 and lens==eyes,'not first person: '..changes)
        """)
        # The change of vehicle is no exit (the next pawn is no body), as before.
        self.assertEqual(lines, [self.RESTORED, 'VEHICLE_EXIT_VIEW|skipped|not_infantry', self.RESTORED])

    def test_guard_exit_view_from_before_after_a_death_during_the_ride(self):
        """FIX(vehicle-exit-view-before) T3BackEndServer#1377: boarded in first person, the key pressed, killed on the
        seat: the next body gets first person back (the owed view), once."""
        self.third_run("""
            exitRide();for _=1,40 do tick() end
            changes=0
            car=vehicle(21,'grav_cycle');possess(car);for _=1,5 do tick() end
            third=true;for _=1,5 do tick() end
            ps.r_bDead=true;for _=1,5 do tick() end
            assert(changes==0,'acted on a dead player')
            ps.r_bDead=false;possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p;settle();tick()
            assert(third==false and changes==1,'first person not given back: '..changes)
            for _=1,20 do tick() end
            assert(changes==1)
        """)
        self.assertIn('VEHICLE_EXIT_VIEW_OWED|first_person|third=0', list(self.lua.globals().events.values()))

    def test_guard_a_broken_view_read_on_foot_is_said_once_and_ends_nothing(self):
        """FIX(vehicle-exit-view-before) T3BackEndServer#1377: a read on foot that errors forgets the earlier view and
        says so once; the exit keeps the view it has (vehicle-exit-view-third), and nothing of ours is ended."""
        lines = self.third_run("""
            exitRide();for _=1,40 do tick() end
            local plain=pc.IsThirdPerson
            pc.IsThirdPerson=function() error('read failed') end
            for _=1,20 do tick() end
            pc.IsThirdPerson=plain
            changes=0
            car=vehicle(21,'grav_cycle');possess(car);for _=1,5 do tick() end
            third=true;for _=1,5 do tick() end
            exitInThird();for _=1,40 do tick() end
            assert(third==true and changes==2 and lens==boom,'not the view at the exit: '..changes)
        """)
        self.assertEqual(lines, [self.RESTORED, self.THIRD_RESTORED])
        events = self.lua.globals().events
        errors = [k for k, e in events.items() if str(e).startswith('VEHICLE_VIEW_ERROR')]
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(events[errors[0]].startswith('VEHICLE_VIEW_ERROR|on_foot|'), events[errors[0]])
        # The one expected error, taken out so the harness's health check looks only for others.
        events[errors[0]] = 'expected on_foot error'

    def test_exit_view_before_guards_fail_without_the_fix(self):
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf-8')
        decide = "  if type(before)=='boolean' and before~=home then\n"
        dead = "      and same(footView.pc,pc) and same(footView.ps,seat.ps) then owed={pc=pc,at=now,want=footView.third} end\n"
        own = "  local read,err=pcall(onFoot,pc)\n  if not read then\n"
        for text in (decide, dead, own):
            self.assertEqual(source.count(text), 1)
        real = Path.read_text
        # The view at the exit, as in 444c253; no owed view for a death on the seat.
        for undo, guards in (((decide, "  if false then\n"),
                              ('test_guard_exit_view_third_person_key_during_a_bike_and_a_tank_ride',
                               'test_guard_exit_view_gives_back_the_view_from_before_the_ride_in_the_logs_sequence',
                               'test_guard_exit_view_gives_third_person_back_to_a_player_who_boarded_in_it',
                               'test_guard_exit_view_from_before_survives_a_seat_change_and_a_wreck')),
                             ((dead, "      and false then end\n"),
                              ('test_guard_exit_view_from_before_after_a_death_during_the_ride',)),
                             # The read under tick()'s own ok, as in the first version of 66a9760.
                             ((own, "  if ok then ok,why=pcall(onFoot,pc) end\n  local read=true\n  if not read then\n"),
                              ('test_guard_a_broken_view_read_on_foot_is_said_once_and_ends_nothing',))):
            self.assertNotEqual(source.replace(*undo), source)
            def without(path, *args, undo=undo, **kwargs):
                text = real(path, *args, **kwargs)
                return text.replace(*undo) if path.name == 'vehicle_view.lua' else text
            for guard in guards:
                with unittest.mock.patch.object(Path, 'read_text', without):
                    result = unittest.TestResult()
                    VehicleClientTests(guard).run(result)
                self.assertTrue(result.failures or result.errors, guard + ' passed without its fix')

    def test_guard_exit_view_settles_in_third_person_without_a_switch(self):
        # vehicle-exit-view-no-flash, mirrored: no switch while the body is still on the hull.
        lines = self.third_run("""
            rideInThird();exitInThird(true)
            for _=1,6 do tick() end
            assert(third==true and changes==0,'switched while the body settles')
            settle()
            for _=1,25 do tick() end
            assert(third==true and changes==2 and lens==boom)
        """)
        self.assertEqual(lines, [self.THIRD_RESTORED])

    def test_guard_exit_view_repeats_while_the_third_person_camera_stays_in_the_chest(self):
        lines = self.third_run("""
            rideInThird();exitInThird()
            function pc:ToggleThirdPerson() changes=changes+1;third=not third;lens=chest end
            for _=1,80 do tick() end
            assert(changes==8 and third==true)
        """)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|unrestored|cycles=4|settle_ticks=3|third=1|camera_cm=60'
                                 '|body_hidden=1|on_foot=1|drop_cm=60'])

    def test_guard_exit_view_leaves_a_third_person_player_who_chose_first_person(self):
        lines = self.third_run("""
            rideInThird();exitInThird()
            for _=1,15 do tick() end
            assert(changes==2 and third==true)
            third=false;lens=eyes
            for _=1,20 do tick() end
            assert(changes==2 and third==false,'acted after the player chose first person')
        """)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|stopped|player_first|cycles=1|settle_ticks=3|third=0'
                                 '|camera_cm=0|body_hidden=1|on_foot=1|drop_cm=0'])

    def test_guard_exit_view_gives_third_person_back_after_a_death_in_first_person(self):
        lines = self.third_run("""
            rideInThird();exitInThird()
            untilFirst()
            unsettle()
            for _=1,6 do tick() end
            assert(third==false and changes==1)
            ps.r_bDead=true
            for _=1,5 do tick() end
            assert(third==false and changes==1,'acted on a dead player')
            ps.r_bDead=false;settle();tick()
            assert(third==true and changes==2)
            for _=1,10 do tick() end
            assert(changes==2)
        """)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|stopped|dead|cycles=1|settle_ticks=0'])
        self.assertIn('VEHICLE_EXIT_VIEW_OWED|third_person|third=1', list(self.lua.globals().events.values()))

    def test_guard_exit_view_leaves_a_pulled_in_third_person_camera(self):
        """FIX(vehicle-exit-view-third-chest) T3BackEndServer#1377: a wall or the hull pulls the boom in to 50 cm behind
        the eyes, level with them. That is a working view, not the chest: one cycle, no more."""
        lines = self.third_run("""
            boom={X=eyes.X-50,Y=eyes.Y,Z=eyes.Z}
            rideInThird();exitInThird()
            for _=1,40 do tick() end
            assert(third==true and changes==2,'extra cycles for a pulled-in boom: '..changes)
        """)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|restored|cycles=1|settle_ticks=3|third=1|camera_cm=50'
                                 '|body_hidden=1|on_foot=1|drop_cm=0'])

    def test_guard_exit_view_never_pays_an_owed_view_onto_a_ride_pawn(self):
        """FIX(vehicle-exit-view-owed-infantry) T3BackEndServer#1377: third person owed after a death is not paid onto a
        ride's pawn, whose missing bInitialized reads as a truthy TrivialObject; it waits for the infantry body."""
        self.third_run("""
            rideInThird();exitInThird()
            untilFirst()
            unsettle()
            for _=1,6 do tick() end
            ps.r_bDead=true
            for _=1,5 do tick() end
            ps.r_bDead=false
            local ride=object()
            ride.bInitialized=setmetatable({},{})
            ride.Controller,ride.PlayerState=pc,ps
            function ride:HasAuthority() return false end
            pc.Pawn=ride;pc.target=ride;pc.AcknowledgedPawn=ride
            for _=1,5 do tick() end
            assert(third==false and changes==1,'owed view paid onto a ride pawn')
            possess(p);pc.target=p;pc.AcknowledgedPawn=p;ps.PawnPrivate=p;settle();tick()
            assert(third==true and changes==2,'owed view not paid onto the body')
        """)
        self.assertIn('VEHICLE_EXIT_VIEW_OWED|third_person|third=1', list(self.lua.globals().events.values()))

    def test_exit_view_follow_up_guards_fail_without_their_fixes(self):
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf-8')
        chest = " local function chest(cm,drop) return type(cm)=='number' and cm<THIRD_CM and type(drop)=='number' and drop>CHEST_CM end\n"
        infantry = "  if not (p and p.bInitialized==true and env.infantry(p) and same(pc:GetViewTarget(),p)\n"
        for text in (chest, infantry):
            self.assertEqual(source.count(text), 1)
        real = Path.read_text
        # Distance alone, as in 9ec7097; the owed view on any initialized-looking pawn, as before.
        for undo, guard in (((chest, " local function chest(cm,drop) return type(cm)=='number' and cm<THIRD_CM end\n"),
                             'test_guard_exit_view_leaves_a_pulled_in_third_person_camera'),
                            ((infantry, "  if not (p and p.bInitialized and same(pc:GetViewTarget(),p)\n"),
                             'test_guard_exit_view_never_pays_an_owed_view_onto_a_ride_pawn')):
            self.assertNotEqual(source.replace(*undo), source)
            def without(path, *args, undo=undo, **kwargs):
                text = real(path, *args, **kwargs)
                return text.replace(*undo) if path.name == 'vehicle_view.lua' else text
            with unittest.mock.patch.object(Path, 'read_text', without):
                result = unittest.TestResult()
                VehicleClientTests(guard).run(result)
            self.assertTrue(result.failures or result.errors, guard + ' passed without its fix')

    def test_exit_view_third_guards_fail_without_the_fix(self):
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf-8')
        start = "  s.home,s.phase,s.since,s.ticks=home,'first',now,0\n"
        check = "   wrong=chest(cm,drop)\n"
        for text in (start, check):
            self.assertEqual(source.count(text), 1)
        real = Path.read_text
        # The skip as it was; a third-person check that never finds the chest.
        for undo, guard in (((start, "  if home then returning=nil;return note(s,'skipped|third_person') end\n" + start),
                             'test_guard_exit_view_gives_a_third_person_player_a_working_third_person_view'),
                            ((check, "   wrong=false\n"),
                             'test_guard_exit_view_repeats_while_the_third_person_camera_stays_in_the_chest')):
            self.assertNotEqual(source.replace(*undo), source)
            def without(path, *args, undo=undo, **kwargs):
                text = real(path, *args, **kwargs)
                return text.replace(*undo) if path.name == 'vehicle_view.lua' else text
            with unittest.mock.patch.object(Path, 'read_text', without):
                result = unittest.TestResult()
                VehicleClientTests(guard).run(result)
            self.assertTrue(result.failures or result.errors, guard + ' passed without its fix')

    def test_exit_view_goes_back_to_first_person_when_the_body_never_settles(self):
        # The body never settles and the view is wrong: the wait in first person ends after SETTLE_S, the cycle goes to
        # third person, and third person is held until HOLD_S, then back in first person. The line comes when the late
        # watch ends (vehicle-exit-view-late-log).
        lines = self.settle_run("exitRide(true,true);for _=1,160 do tick() end;assert(third==false and changes==2)")
        self.assertEqual(lines, [self.TIMED_OUT + '|late=late_timeout'])

    def test_guard_exit_view_holds_third_person_past_the_old_settle_wait(self):
        """FIX(vehicle-exit-view-late-settle) T3BackEndServer#1377: the body still unsettled after the old 3 s wait
        stays in third person until it settles, then one return to first person puts the view right."""
        lines = self.settle_run("""
            exitRide(true,true)
            inBody=true
            untilThird()
            for _=1,30 do tick() end
            assert(third==true and changes==1,'returned to first person while the body was unsettled')
            settle()
            for _=1,40 do tick() end
            assert(third==false and changes==2 and inBody==false,'not put right after the late settle')
        """)
        self.assertEqual(lines, [self.RESTORED])

    def test_guard_exit_view_cycles_once_the_body_settles_after_the_hold(self):
        """FIX(vehicle-exit-view-late-settle) T3BackEndServer#1377: a body that settles only after the hold has ended
        and first person is back still gets one cycle, and that cycle returns to first person after the settle."""
        lines = self.settle_run("""
            exitRide(true,true)
            inBody=true
            for _=1,80 do tick() end
            assert(third==false and changes==2 and inBody==true,'hold did not end back in first person')
            settle()
            for _=1,40 do tick() end
            assert(third==false and changes==4 and inBody==false,'no cycle after the body settled late')
        """)
        self.assertEqual(lines, [self.LATE_RESTORED])

    def test_guard_exit_view_does_not_cycle_late_while_the_body_stays_unsettled(self):
        # vehicle-exit-view-late-settle: no extra switch while the body is still attached, flying or without collision.
        lines = self.settle_run("""
            exitRide(true,true)
            for _=1,200 do tick() end
            assert(third==false and changes==2,'switched again while the body stayed unsettled')
        """)
        self.assertEqual(lines, [self.TIMED_OUT + '|late=late_timeout'])

    # FIX(vehicle-exit-view-late-log) T3BackEndServer#1377: the hold's end, the one line both outcomes wrote before.
    TIMED_OUT = ('VEHICLE_EXIT_VIEW|stopped|settle_timeout|cycles=1|settle_ticks=0'
                 '|attached=1|mode=5|collision=0|third=0')
    # The late cycle put the view right; after_s counts from the exit (0.2 s ticks).
    LATE_RESTORED = ('VEHICLE_EXIT_VIEW|late_restored|after_s=20.6|cycles=2|settle_ticks=3|third=0|camera_cm=0'
                     '|body_hidden=1|on_foot=1')

    def test_guard_exit_view_logs_a_late_recovery_once_with_its_time(self):
        """FIX(vehicle-exit-view-late-log) T3BackEndServer#1377: a view that comes right only after the hold has ended
        writes its own line, once, with the seconds since the exit. Nothing is written at the hold's end."""
        for proof, line in (('', self.LATE_RESTORED),
                            # Right on its own after the late settle: no cycle, the same line.
                            ('lens=eyes;inBody=false;p.Mesh.bOwnerNoSee=FOOT',
                             'VEHICLE_EXIT_VIEW|late_restored|after_s=16.8|cycles=1|settle_ticks=0')):
            with self.subTest(proof=proof):
                lines = self.settle_run(self.LATE_READY + """
                    assert(#exits()==0,'reported at the end of the hold')
                    """ + proof + """
                    for _=1,140 do tick() end
                    assert(not third and not inBody and lens==eyes)
                """)
                self.assertEqual(lines, [line])

    def test_guard_exit_view_logs_a_body_that_never_settles_once(self):
        """FIX(vehicle-exit-view-late-log) T3BackEndServer#1377: a body that never settles writes the hold's line once,
        when the late watch ends, with how the watch ended; never a late_restored line."""
        lines = self.settle_run("""
            exitRide(true,true)
            for _=1,80 do tick() end
            assert(#exits()==0,'reported at the end of the hold')
            for _=1,300 do tick() end
        """)
        self.assertEqual(lines, [self.TIMED_OUT + '|late=late_timeout'])
        # A new ride during the late watch ends it: the hold's line, once.
        lines = self.settle_run("""
            exitRide(true,true)
            for _=1,80 do tick() end
            possess(car)
            for _=1,100 do tick() end
        """)
        self.assertEqual(lines, [self.TIMED_OUT + '|late=changed'])

    def test_guard_exit_view_logs_a_late_watch_a_new_ride_ends_once(self):
        """FIX(vehicle-exit-view-late-log) T3BackEndServer#1377: a new ride's camera opening during the late watch
        (update() before the restore sees the changed pawn) still writes the hold's line, once."""
        lines = self.settle_run("""
            exitRide(true,true)
            for _=1,80 do tick() end
            assert(#exits()==0)
            local old=camera
            possess(car);pc.AcknowledgedPawn=car;ps.PawnPrivate=car
            tick()
            assert(camera~=old and pc.target==camera,'no new ride')
            for _=1,100 do tick() end
        """)
        self.assertEqual(lines, [self.TIMED_OUT + '|late=new_ride'])

    def test_guard_exit_view_logs_a_late_watch_an_error_ends_once(self):
        """FIX(vehicle-exit-view-late-log) T3BackEndServer#1377: an error in tick() during the late watch, or during the
        check after its cycle, still writes the hold's line, once."""
        # The error comes from inside the view's own update(), which tick() runs under pcall: FAIL_VIEW fails it once.
        name, anchor = 'vehicle_view.lua', " local function update(pc,now)\n"
        prior = RUNTIME_SOURCE_OVERRIDE.get(name)
        source = prior if prior is not None else (RUNTIME / name).read_text('utf-8')
        self.assertEqual(source.count(anchor), 1)
        RUNTIME_SOURCE_OVERRIDE[name] = source.replace(
            anchor, anchor + "  if FAIL_VIEW then FAIL_VIEW=nil;error('broken') end\n")
        try:
            for stage, ready in (('watch', 'exitRide(true,true);for _=1,80 do tick() end'),
                                 ('check', self.LATE_READY + """
                                     for _=1,20 do if changes==4 then break end;tick() end
                                     assert(changes==4 and not third,'no late cycle')
                                 """)):
                with self.subTest(stage=stage):
                    lines = self.settle_run(ready + """
                        assert(#exits()==0)
                        FAIL_VIEW=true
                        for _=1,40 do tick() end
                        assert(FAIL_VIEW==nil)
                    """)
                    self.assertEqual(lines, [self.TIMED_OUT + '|late=error'])
                    # The one error this test makes, said as before.
                    errors = [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_VIEW_ERROR|')]
                    self.assertEqual(len(errors), 1, errors)
                    self.lua.execute("events={}")
        finally:
            if prior is None:
                RUNTIME_SOURCE_OVERRIDE.pop(name, None)
            else:
                RUNTIME_SOURCE_OVERRIDE[name] = prior

    def test_guard_exit_view_keeps_the_late_reason_within_the_line_cap(self):
        """FIX(vehicle-exit-view-late-log) T3BackEndServer#1377: a held line at the 400-character cap gives way to
        |late=<reason>; the line stays within 400 characters after VEHICLE_EXIT_VIEW|."""
        lines = self.settle_run("""
            exitRide(true,true)
            p.CharacterMovement.MovementMode=string.rep('x',500)
            for _=1,300 do tick() end
        """)
        self.assertEqual(len(lines), 1, lines)
        line = lines[0]
        self.assertTrue(line.startswith('VEHICLE_EXIT_VIEW|stopped|settle_timeout|cycles=1|settle_ticks=0|attached=1'
                                        '|mode=xxx'), line)
        self.assertTrue(line.endswith('|late=late_timeout'), line)
        self.assertEqual(len(line) - len('VEHICLE_EXIT_VIEW|'), 400)

    def test_undo_proof_the_late_log_guards_fail_without_the_fix(self):
        guards = ('test_guard_exit_view_logs_a_late_recovery_once_with_its_time',
                  'test_guard_exit_view_logs_a_body_that_never_settles_once',
                  'test_guard_exit_view_cancels_late_recovery_on_a_changed_body_or_view',
                  'test_guard_exit_view_logs_a_late_watch_a_new_ride_ends_once',
                  'test_guard_exit_view_logs_a_late_watch_an_error_ends_once')
        undo = (
            # The hold's end reports at once, as before: a late recovery and a failure both read settle_timeout.
            ("    s.timedOut=cycleLine(s,'stopped|settle_timeout',values,errs)\n",
             "    sayCycle(s,'stopped|settle_timeout',values,errs)\n", guards),
            # The watch's end written as it is, without the hold's line.
            ("  local held=s.timedOut\n", "  local held=nil\n", guards),
            # A new ride clears the watch without its line.
            ("  if s and s.timedOut then note(s,'stopped|new_ride') end\n", "",
             ('test_guard_exit_view_logs_a_late_watch_a_new_ride_ends_once',)),
            # An error during the late check clears it without its line.
            ("   if returning or (s and s.timedOut) then note(s,'skipped|error') end\n",
             "   if returning then note(returning,'skipped|error') end\n",
             ('test_guard_exit_view_logs_a_late_watch_an_error_ends_once',)),
            # The held line cut to 400 before the reason is added.
            ("    outcome=held:sub(1,400-#tail)..tail\n", "    outcome=held..tail\n",
             ('test_guard_exit_view_keeps_the_late_reason_within_the_line_cap',)),
        )
        for old, new, guards in undo:
            source = (RUNTIME / 'vehicle_view.lua').read_text('utf-8')
            self.assertEqual(source.count(old), 1, old)
            for guard in guards:
                with self.subTest(undo=new.strip(), guard=guard):
                    RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = source.replace(old, new)
                    try:
                        result = unittest.TestResult()
                        VehicleClientTests(guard).run(result)
                    finally:
                        RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
                    self.assertTrue(result.failures or result.errors, guard + ' passed without its fix')

    def test_guard_exit_view_requires_consecutive_ticks_during_the_long_hold(self):
        lines = self.settle_run("""
            exitRide(true,true);untilThird()
            for _=1,16 do tick() end
            settle();tick();tick()
            unsettle();tick()
            settle();tick();tick()
            assert(third and changes==1,'counted settled ticks across a new attachment')
            tick();assert(not third and changes==2 and lens==eyes)
            for _=1,20 do tick() end
        """)
        self.assertEqual(lines, [self.RESTORED])

    def test_guard_exit_view_cancels_late_recovery_on_a_changed_body_or_view(self):
        for change in ('third=true', 'ps.r_bDead=true', 'pc.target=object()', 'pc.Pawn=object()',
                       'pc.AcknowledgedPawn=object()', 'ps.PawnPrivate=object()',
                       'pc.bShowMouseCursor=true', 'pc.ignoreLook=true'):
            with self.subTest(change=change):
                lines = self.settle_run(f"""
                    exitRide(true,true)
                    for _=1,80 do tick() end
                    assert(not third and changes==2)
                    {change}
                    local target,mode=pc.target,third
                    settle();for _=1,25 do tick() end
                    assert(changes==2 and pc.target==target and third==mode)
                """)
                # vehicle-exit-view-late-log: a watch cut short is not a recovery: the hold's line, once, and why.
                self.assertEqual(len(lines), 1, lines)
                self.assertTrue(lines[0].startswith(self.TIMED_OUT + '|late='), lines)

    # T3BackEndServer#1377: the last observation and the actual switch are separate ticks.
    LATE_READY = """
        exitRide(true,true);inBody=true
        for _=1,80 do tick() end
        assert(not third and changes==2)
        settle();tick();tick();tick()
        assert(not third and changes==2)
    """

    def test_guard_exit_view_restarts_the_late_count_if_the_body_reattaches(self):
        self.settle_run(self.LATE_READY + """
            unsettle();tick()
            assert(not third and changes==2,'late switch after reattachment')
            settle();tick();tick();tick()
            assert(not third and changes==2,'stale settled ticks survived reattachment')
            tick();assert(third and changes==3)
            for _=1,30 do tick() end
            assert(not third and not inBody and changes==4 and lens==eyes)
        """)

    def test_guard_exit_view_checks_the_late_deadline_on_the_switch_tick(self):
        for jump in ('now=now+20', 'now=now-6'):
            with self.subTest(jump=jump):
                self.settle_run(self.LATE_READY + jump + """
                    for _=1,40 do tick() end
                    assert(not third and changes==2,'late switch outside the recovery window')
                """)

    def test_guard_exit_view_skips_the_late_switch_after_natural_recovery(self):
        self.settle_run(self.LATE_READY + """
            lens=eyes;inBody=false;p.Mesh.bOwnerNoSee=FOOT
            for _=1,40 do tick() end
            assert(not third and changes==2 and lens==eyes,'cycled an already restored view')
        """)

    def test_guard_exit_view_needs_both_readings_to_skip_a_late_switch(self):
        for evidence in ('lens=eyes', 'p.Mesh.bOwnerNoSee=FOOT',
                         'lens={X=eyes.X,Y=eyes.Y,Z=eyes.Z+2};p.Mesh.bOwnerNoSee=FOOT'):
            with self.subTest(evidence=evidence):
                self.settle_run(self.LATE_READY + evidence + """
                    for _=1,40 do tick() end
                    assert(not third and changes==4 and not inBody,'incomplete proof suppressed recovery')
                """)

    def test_guard_exit_view_rechecks_control_on_every_switch_to_third(self):
        for stage in ('stop', 'late', 'repeat'):
            for change in ('pc.AcknowledgedPawn=object()', 'ps.PawnPrivate=object()',
                           'pc.ignoreLook=true', 'pc.bShowMouseCursor=true', 'third=true',
                           'ps.r_bDead=true', 'pc.target=object()'):
                with self.subTest(stage=stage, change=change):
                    ready = {
                        'stop': """
                            possess(p);pc.target=p;pc.AcknowledgedPawn=p;ps.PawnPrivate=p
                            settle();lens=chest;service.stop();tick();tick();tick()
                            assert(changes==0)
                        """,
                        'late': self.LATE_READY,
                        'repeat': """
                            exitRide(false,true);untilThird()
                            for _=1,8 do if not third then break end;tick() end
                            lens=chest;tick();tick()
                            assert(changes==2)
                        """,
                    }[stage]
                    self.settle_run(ready + f"""
                        {change}
                        local count,mode,target=changes,third,pc.target
                        for _=1,40 do if scheduled or side then tick() end end
                        assert(changes==count and third==mode and pc.target==target,'lost control before the switch')
                    """)

    def test_guard_exit_view_cancels_a_late_retry_on_manual_third_during_reattachment(self):
        self.settle_run(self.LATE_READY + """
            third=true;unsettle();tick()
            assert(third and changes==2)
            third=false;settle()
            for _=1,40 do tick() end
            assert(not third and changes==2,'resumed a cancelled retry after manual third person')
        """)

    # T3BackEndServer#1377: exercise the service's real close path with a registered seat but no camera.
    def stop_without_chase(self, sequence):
        run = self.start()
        run(self.SETTLE.replace("car=vehicle(13,'scout_flier')", "pc.bShowMouseCursor=true;car=vehicle(13,'grav_cycle')"))
        run("""
            assert(not camera)
            function walk()
                possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p;pc.bShowMouseCursor=false
                settle();lens=chest
            end
        """)
        run(sequence)
        run("""
            for _=1,40 do if scheduled or side then tick() end end
            assert(not scheduled and not side)
        """)
        return self.lua.globals().changes, self.exit_view_lines()

    def test_guard_exit_view_stops_without_a_chase_camera_in_any_order(self):
        for order in ('walk();service.stop()', 'service.stop();walk()', 'walk();tick();service.stop()'):
            with self.subTest(order=order):
                self.assertEqual(self.stop_without_chase(order), (2, [self.RESTORED]))
                self.assertTrue(self.lua.eval('not third and lens==eyes and pc.target==p'))

    def test_guard_exit_view_drops_a_stale_or_interrupted_seat_before_stop(self):
        for lost in ('ps.r_bDead=true;tick();ps.r_bDead=false', 'ps.bIsSpectator=true;tick();ps.bIsSpectator=false',
                     'ps.bOnlySpectator=true;tick();ps.bOnlySpectator=false', 'ps.r_TeamId=1;tick();ps.r_TeamId=2',
                     'now=now+1.1', 'now=now-.1'):
            with self.subTest(lost=lost):
                self.assertEqual(self.stop_without_chase(lost + ';walk();service.stop()'), (0, []))
        # vehicle-exit-view-third (#1377): third person is the player's own view, repaired, not another view left alone.
        for state in ('pc.target=object()', 'ps.r_bDead=true', 'ps.r_TeamId=1', 'pc.ignoreLook=true'):
            with self.subTest(state=state):
                count, lines = self.stop_without_chase('walk();' + state + ';mode,target=third,pc.target;service.stop()')
                self.assertEqual(count, 0)
                self.assertTrue(self.lua.eval('third==mode and pc.target==target'))
                self.assertFalse(any('|restored|' in line for line in lines))

    def test_guard_exit_view_dates_a_new_restore_from_close(self):
        for target in ('p', 'camera'):
            with self.subTest(target=target):
                lines = self.settle_run(f"""
                    possess(p);pc.target={target};pc.AcknowledgedPawn=p;ps.PawnPrivate=p
                    settle();lens=chest;now=now+4;service.stop()
                    for _=1,40 do if scheduled or side then tick() end end
                    assert(changes==2 and not third and lens==eyes and not scheduled and not side)
                """)
                self.assertEqual(lines, [self.RESTORED])

    def test_guard_exit_view_rechecks_ownership_after_late_camera_reads(self):
        for change in ('pc.Pawn=object()', 'pc.target=object()', 'pc.bShowMouseCursor=true', 'pc.ignoreLook=true',
                       'pc.AcknowledgedPawn=object()', 'ps.PawnPrivate=object()', 'ps.r_bDead=true', 'ps.r_TeamId=1',
                       'third=true', 'now=now+20', 'now=now-6', 'function clock:IsGamePaused() return true end'):
            with self.subTest(change=change):
                self.settle_run(self.LATE_READY + f"""
                    function pc.PlayerCameraManager:GetCameraLocation()
                        {change}
                        observed,mode,target=true,third,pc.target
                        return lens
                    end
                    tick()
                    assert(observed and changes==2 and third==mode and pc.target==target)
                """)

    def test_guard_exit_view_restarts_the_count_if_the_camera_read_reattaches(self):
        self.settle_run(self.LATE_READY + """
            function pc.PlayerCameraManager:GetCameraLocation()
                if not sampled then sampled=true;unsettle() end
                return lens
            end
            tick();assert(sampled and not third and changes==2)
            settle();tick();tick();tick();assert(not third and changes==2)
            tick();assert(third and changes==3)
            for _=1,25 do tick() end
            assert(not third and changes==4 and lens==eyes)
        """)

    def test_guard_exit_view_never_starts_a_late_switch_in_a_paused_frame(self):
        for pause in ('function clock:IsGamePaused() return true end;tick()', 'tick(nil,0)'):
            with self.subTest(pause=pause):
                self.settle_run(self.LATE_READY + pause + ';assert(not third and changes==2)')

    def test_guard_exit_view_bounds_shutdown_callbacks_when_time_stalls(self):
        for start, count, mode in (
                ('service.stop()', 0, 'false'),
                ('exitRide(true,true);untilThird();service.stop()', 2, 'false'),
                ('exitRide(true,true);untilThird();pc.target=object();service.stop()', 1, 'true'),
                ('exitRide(false,true);untilThird();tick();tick();tick();service.stop()', 2, 'false'),
                (self.LATE_READY + 'service.stop()', 2, 'false')):
            with self.subTest(start=start):
                self.settle_run(start + f"""
                    for _=1,200 do if scheduled or side then tick(nil,0) end end
                    assert(not scheduled and not side,'shutdown timer still pending')
                    assert(changes=={count} and third=={mode},'stalled timer changed an unowned view')
                    assert(#exits()==1)
                """)

    def test_guard_exit_view_keeps_an_owned_hold_through_a_bounded_pause(self):
        # #749, #813: shutdown can overlap a pause while the body is still attached.
        for count in (119, 120, 130, 201):
            with self.subTest(count=count):
                lines = self.settle_run(f"""
                    exitRide(true,true);untilThird();service.stop()
                    function clock:IsGamePaused() return true end
                    for _=1,{count} do if scheduled or side then tick(nil,0) end end
                    assert(third and changes==1 and (scheduled or side))
                    function clock:IsGamePaused() return false end
                    settle()
                """ + self.DRAIN_EXIT)
                self.assertTrue(self.lua.eval('not third and changes==2 and lens==eyes'))
                self.assertEqual(lines, [self.RESTORED])

    def test_guard_exit_view_ends_a_long_pause_without_reclaiming_another_view(self):
        for change, expected in (('', 2), ('pc.target=object()', 1), ('pc.AcknowledgedPawn=object()', 1),
                                 ('third=false', 1), ('pc.ignoreLook=true', 1)):
            with self.subTest(change=change):
                lines = self.settle_run(f"""
                    exitRide(true,true);untilThird();service.stop()
                    function clock:IsGamePaused() return true end
                    for _=1,201 do if scheduled or side then tick(nil,0) end end
                    assert(third and changes==1 and (scheduled or side))
                    {change}
                    local target=pc.target
                    for _=1,400 do if scheduled or side then tick(nil,0) end end
                    assert(not scheduled and not side and changes=={expected} and pc.target==target)
                """)
                self.assertEqual(len(lines), 1)
                if not change:
                    self.assertFalse(self.lua.globals().third)
                    self.assertIn('clock_stalled', lines[0])

    def test_guard_exit_view_allows_a_brief_clock_stall_during_shutdown(self):
        lines = self.settle_run("""
            possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p;settle();lens=chest;service.stop()
            for _=1,10 do tick(nil,0) end
            assert(changes==0)
            for _=1,40 do if scheduled or side then tick() end end
            assert(not scheduled and not side and changes==2 and not third and lens==eyes)
        """)
        self.assertEqual(lines, [self.RESTORED])

    # T3BackEndServer#1377: callbacks still see a manual change while the game clock stands still.
    STALLS = ('tick(nil,0)', 'function clock:IsGamePaused() return true end;tick();'
              'function clock:IsGamePaused() return false end')
    STOP_ON_FOOT = """
        possess(p);pc.target=p;pc.AcknowledgedPawn=p;ps.PawnPrivate=p
        settle();lens=chest;service.stop()
    """
    DRAIN_EXIT = """
        for _=1,200 do if scheduled or side then tick() end end
        assert(not scheduled and not side)
    """

    def test_guard_exit_view_respects_leaving_a_hold_on_a_stalled_callback(self):
        for stall in self.STALLS:
            with self.subTest(stall=stall):
                lines = self.settle_run(f"""
                    exitRide(true,true);untilThird();service.stop()
                    third=false;{stall};assert(not third and changes==1)
                    third=true;settle()
                """ + self.DRAIN_EXIT)
                self.assertTrue(self.lua.eval('third and changes==1'))
                self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|stopped|left_third|cycles=1|settle_ticks=0'])

    def test_guard_exit_view_cancels_a_pending_switch_if_control_is_lost_during_a_stall(self):
        for stall in self.STALLS:
            for changed, restored in (
                    ('pc.target=object()', 'pc.target=p'), ('pc.Pawn=object()', 'pc.Pawn=p'),
                    ('ps.r_bDead=true', 'ps.r_bDead=false'), ('ps.bIsSpectator=true', 'ps.bIsSpectator=false'),
                    ('ps.bOnlySpectator=true', 'ps.bOnlySpectator=false'), ('ps.r_TeamId=1', 'ps.r_TeamId=2'),
                    ('pc.AcknowledgedPawn=object()', 'pc.AcknowledgedPawn=p'), ('ps.PawnPrivate=object()', 'ps.PawnPrivate=p'),
                    ('pc.ignoreLook=true', 'pc.ignoreLook=false'), ('pc.bShowMouseCursor=true', 'pc.bShowMouseCursor=false'),
                    ('third=true', 'third=false')):
                with self.subTest(stall=stall, changed=changed):
                    lines = self.settle_run(self.STOP_ON_FOOT + f"""
                        tick();tick();tick();assert(changes==0)
                        {changed};{stall};assert(changes==0);{restored}
                    """ + self.DRAIN_EXIT)
                    self.assertTrue(self.lua.eval('not third and changes==0'))
                    self.assertEqual(len(lines), 1)
                    self.assertIn('|skipped|', lines[0])

    def test_guard_exit_view_observes_a_stall_before_and_during_the_first_wait(self):
        for stage in ('', 'tick()'):
            with self.subTest(stage=stage):
                self.settle_run(self.STOP_ON_FOOT + stage + """
                    pc.target=object();tick(nil,0);pc.target=p
                """ + self.DRAIN_EXIT)
                self.assertEqual(self.lua.globals().changes, 0)
        # vehicle-exit-view-third (#1377): third person is the player's own view, repaired, not another view left alone.
        for changed in ('pc.target=object()',):
            with self.subTest(waiting=changed):
                self.settle_run(f"""
                    possess(p);ps.PawnPrivate=p;pc.AcknowledgedPawn=car;settle();lens=chest;service.stop()
                    {changed};tick(nil,0);third=false;pc.target=p;pc.AcknowledgedPawn=p
                """ + self.DRAIN_EXIT)
                self.assertEqual(self.lua.globals().changes, 0)

    def test_guard_exit_view_does_not_retry_after_a_stalled_check_or_late_switch_loses_control(self):
        for start in (self.LATE_READY, 'exitRide(false,true);untilThird();tick();tick();tick()'):
            for changed in ('pc.target=object()', 'third=true', 'pc.ignoreLook=true'):
                with self.subTest(start=start, changed=changed):
                    lines = self.settle_run(start + f"""
                        service.stop();assert(changes==2 and not third)
                        {changed};tick(nil,0);pc.target=p;third=false;pc.ignoreLook=false;lens=chest
                    """ + self.DRAIN_EXIT)
                    self.assertTrue(self.lua.eval('not third and changes==2'))
                    self.assertEqual(len(lines), 1)

    def test_guard_exit_view_never_reclaims_a_stalled_hold_after_another_view_took_over(self):
        for changed, restored in (('pc.target=object()', 'pc.target=p'), ('ps.r_TeamId=1', 'ps.r_TeamId=2')):
            with self.subTest(changed=changed):
                self.settle_run(f"""
                    exitRide(true,true);untilThird();service.stop()
                    {changed};tick(nil,0);{restored};settle()
                """ + self.DRAIN_EXIT)
                self.assertTrue(self.lua.eval('third and changes==1'))

    def test_guard_exit_view_gives_back_a_stalled_death_hold_unless_first_person_was_already_seen(self):
        for manual in (True, False):
            with self.subTest(manual=manual):
                self.settle_run("""
                    exitRide(true,true);untilThird();service.stop()
                    ps.r_bDead=true;tick(nil,0);assert(third and changes==1)
                """ + ('third=false;tick(nil,0);third=true' if manual else '') + """
                    ps.r_bDead=false;settle()
                """ + self.DRAIN_EXIT)
                self.assertEqual((self.lua.globals().third, self.lua.globals().changes),
                                 (True, 1) if manual else (False, 2))

    def test_guard_exit_view_resumes_after_a_short_stall_without_counting_samples(self):
        for stall in self.STALLS:
            with self.subTest(stall=stall):
                lines = self.settle_run(self.STOP_ON_FOOT + f"""
                    tick();for _=1,5 do {stall} end
                    tick();tick();assert(not third and changes==0)
                    tick();assert(third and changes==1)
                """ + self.DRAIN_EXIT)
                self.assertEqual(lines, [self.RESTORED])
                self.assertTrue(self.lua.eval('not third and changes==2 and lens==eyes'))
        lines = self.settle_run("""
            possess(p);ps.PawnPrivate=p;pc.AcknowledgedPawn=car;settle();lens=chest;service.stop()
            tick(nil,0);pc.AcknowledgedPawn=p
        """ + self.DRAIN_EXIT)
        self.assertEqual(lines, [self.RESTORED])

    def test_guard_exit_view_reads_each_probe_on_its_own(self):
        # The GS01 .002 line was restored|check_unavailable: one probe failing hid all of them.
        lines = self.settle_run("exitRide();p.BaseEyeHeight=nil;for _=1,25 do tick() end")
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('VEHICLE_EXIT_VIEW|restored|cycles=1|settle_ticks=3|third=0|camera_cm=?'
                                            '|body_hidden=1|on_foot=1|errors=eyes:'), lines[0])
        self.assertIn('no eye height', lines[0])

    def test_guard_exit_view_replays_the_gs01_ride_end(self):
        """FIX(vehicle-exit-view-settle) #1107: DMW's GS01 .002 Starter log, Katabatic, Grav Cycle. The host ended a
        healthy ride (no hull destroyed line) and put the driver back on foot; the Starter saw the pawn change with the
        body still on the hull, flying and without collision, then the hull model removed. The old code switched to third
        and back in that one tick and its check failed whole (restored|check_unavailable), leaving the body in view."""
        source = self.SETTLE.replace("car=vehicle(13,'scout_flier')", "car=vehicle(13,'grav_cycle')")
        self.assertNotEqual(source, self.SETTLE)
        run = self.start()
        run(source)
        run("""
            assert(camera and not camera.dead,'no chase view on the Grav Cycle')
            for _=1,3 do tick() end
            -- The host's restore: the infantry body comes back while it still rides the hull.
            exitRide(true)
            assert(camera.dead)
            -- VEHICLE_PEER|1|VEHICLE_MODEL|client|grav_cycle|removed: the hull goes the tick after.
            car.dead=true;tick()
            p.RootComponent.parent=nil;tick()
            p.CharacterMovement.MovementMode=3;p.collision=true
            for _=1,25 do tick() end
            assert(third==false and p.Mesh.bOwnerNoSee==true and lens==eyes,'not a clean first person')
            assert(not firstUnsettled and not sameTickSwitch and changes==2)
        """)
        self.assertEqual(self.exit_view_lines(), [self.RESTORED])
        self.assertIn('VEHICLE_RIDE_END|13|seen=pawn_changed', list(self.lua.globals().events.values()))

    def test_guard_exit_view_reads_the_eyes_from_the_body_when_the_view_location_fails(self):
        """FIX(vehicle-exit-view-own-body) #749: the eyes are the body's place and its eye height; the view location,
        which no exit on GS01 could read (loaded_identity_required), isn't asked for, so the line has no error."""
        lines = self.settle_run("""
            local asked=0
            function p:GetPawnViewLocation() asked=asked+1;error('loaded_identity_required') end
            exitRide();p.pos={X=0,Y=0,Z=88};eyes={X=0,Y=0,Z=150};lens=eyes
            for _=1,25 do tick() end
            assert(asked==0,'the view location was asked for')
        """)
        self.assertEqual(lines, [self.RESTORED])

    # FIX(vehicle-exit-view-own-body) #749: DMW's GS01 .003 Starter log, Katabatic, Grav Cycle, both exits:
    # VEHICLE_EXIT_VIEW|unrestored|cycles=4|settle_ticks=3|third=0|camera_cm=2|body_hidden=0|eyes=base. The view was
    # right (DMW: it settled on normal first person), the body's flag false as on foot, the camera 2 cm from the eyes;
    # the old check took the flag for a fault and switched four times, each a flash.
    GS01_003 = """
        for _=1,4 do tick() end
        exitRide(true)
        lens={X=eyes.X,Y=eyes.Y,Z=eyes.Z+2}
        car.dead=true;tick()
        settle()
        for _=1,40 do tick() end
        assert(changes==2,'switched '..changes..' times over a right view')
    """

    def test_guard_exit_view_replays_the_gs01_003_exit(self):
        # On foot, the game shows this player's own body with the flag false.
        source = self.SETTLE.replace('p.Mesh={bOwnerNoSee=true}', 'p.Mesh={bOwnerNoSee=false}')
        self.assertNotEqual(source, self.SETTLE)
        run = self.start()
        run(source)
        run(self.GS01_003)
        lines = self.exit_view_lines()
        self.assertEqual(self.lua.globals().changes, 2)
        self.assertEqual(lines, ['VEHICLE_EXIT_VIEW|restored|cycles=1|settle_ticks=3|third=0|camera_cm=0|body_hidden=0'
                                 '|on_foot=0'])

    # FIX(vehicle-exit-view-no-flash) T3FrontEndClient#813: DMW's GS01 .004 Starter log, Katabatic, Grav Cycle, exit with
    # G: VEHICLE_EXIT_VIEW|restored|cycles=0|settle_ticks=3|third=0|camera_cm=2|body_hidden=0|on_foot=0, and the view
    # inside the body. Every reading is the same as in a right view (.003's); only a switch puts the view right.
    def test_guard_exit_view_replays_the_gs01_004_exit(self):
        source = self.SETTLE.replace('p.Mesh={bOwnerNoSee=true}', 'p.Mesh={bOwnerNoSee=false}')
        self.assertNotEqual(source, self.SETTLE)
        run = self.start()
        run(source)
        run("""
            for _=1,4 do tick() end
            exitRide(true)
            inBody=true
            lens={X=eyes.X,Y=eyes.Y,Z=eyes.Z+2}
            car.dead=true;tick()
            settle()
            for _=1,40 do tick() end
            assert(not inBody,'the view stayed inside the body')
            assert(changes==2,'switched '..changes..' times')
        """)
        self.assertEqual(self.exit_view_lines(), ['VEHICLE_EXIT_VIEW|restored|cycles=1|settle_ticks=3|third=0|camera_cm=0'
                                                  '|body_hidden=0|on_foot=0'])

    def test_undo_proof_the_exit_view_guards_fail_without_their_fixes(self):
        undo = (
            # The body taken as wrong whenever its owner can see it (before #749's own-body check).
            ('vehicle_view.lua', "  local body=foot~=nil and type(noSee)=='boolean' and noSee~=foot\n",
             "  local body=noSee==false\n", 'test_guard_exit_view_replays_the_gs01_003_exit'),
            # The cycle straight away at the exit (before #749's no-flash).
            ('vehicle_view.lua', "  s.home,s.phase,s.since,s.ticks=home,'first',now,0\n", "  s.home,s.phase=home,'third'\n",
             'test_guard_exit_view_settles_in_first_person_without_a_switch'),
            # The first cycle left to the check (GS01 .004, #813).
            ('vehicle_view.lua', "    s.phase,s.ticks='third',0\n    return\n   end\n   if s.phase=='third' then\n",
             "    returning=nil\n    checking={s=s,pc=pc,p=body,at=now,next=now}\n    return\n   end\n"
             "   if s.phase=='third' then\n", 'test_guard_exit_view_replays_the_gs01_004_exit'),
            # The view location asked for first.
            ('vehicle_view.lua', "  local eyes=probe(errs,'eyes',function()\n",
             "  local eyes=probe(errs,'eyes',function() c.p:GetPawnViewLocation()\n",
             'test_guard_exit_view_reads_the_eyes_from_the_body_when_the_view_location_fails'),
            # Nothing read on foot: a body unlike the player's own goes unseen.
            ('vehicle_client.lua', "  pcall(footFlag,now)\n", "",
             'test_guard_exit_view_starts_again_when_a_check_sees_the_body'),
        )
        for name, old, new, guard in undo:
            with self.subTest(guard=guard):
                source = (RUNTIME / name).read_text('utf-8')
                self.assertEqual(source.count(old), 1, old)
                RUNTIME_SOURCE_OVERRIDE[name] = source.replace(old, new)
                try:
                    result = unittest.TestResult()
                    VehicleClientTests(guard).run(result)
                finally:
                    RUNTIME_SOURCE_OVERRIDE.pop(name, None)
                self.assertTrue(result.failures or result.errors, guard + ' passed without its fix')

    # FIX(vehicle-ride-end) T3BackEndServer#1107: the host's end|<vehicle>|<reason>, for the log only.
    ENDS = ['end|13|exit', 'end|13|destroyed', 'end|13|error', 'end|13|left', 'end|13|gone', 'end|13|binding_timeout',
            'end|13|unseated', 'end|13|cancelled']

    def test_guard_the_starter_logs_the_hosts_ride_end_reason(self):
        run = self.start()
        run(self.EXIT_VIEW)
        run("service.stationReply(object(),'end|13|error');service.stationReply(pc,'end|13|boom')"
            ";service.stationReply(pc,'end|013|error');service.stationReply(pc,'end|123456789|error')")
        self.assertFalse([e for e in self.lua.globals().events.values() if 'RIDE_END' in e])
        for text in self.ENDS:
            run(f"service.stationReply(pc,'{text}')")
        lines = [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_RIDE_END|')]
        self.assertEqual(lines, ['VEHICLE_RIDE_END|13|' + t.split('|')[2] + '|seen=host' for t in self.ENDS])
        run("assert(camera and not camera.dead and pc.Pawn==car)")

    def test_guard_the_starter_knows_exactly_the_hosts_reasons(self):
        # The host's list (T3BackEndServer vehicle_host.lua, VehicleRideEndReasonsTests). A new reason changes both.
        import re
        source = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        table = source[source.index(' local endReasons={'):source.index(' local boostWords=')]
        self.assertEqual(set(re.findall(r"([a-z_]+)=true", table)), {t.split('|')[2] for t in self.ENDS})
        self.assertEqual(len(self.ENDS), 8)

    def test_guard_an_older_starter_ignores_the_ride_end_message(self):
        # The Starter before this message (client 53a0eea): its stationReply and orderReply are today's without the
        # end branch. Every reason, during a ride and at a station order, changes nothing and reports nothing.
        source = (RUNTIME / 'vehicle_client.lua').read_text('utf-8')
        start = source.index("  -- FIX(vehicle-ride-end)")
        end = source.index("  local id,code=text:match('^fire|")
        old = source[:start] + source[end:]
        self.assertNotIn("'^end|", old)
        real = Path.read_text

        def older(path, *args, **kwargs):
            return old if path.name == 'vehicle_client.lua' else real(path, *args, **kwargs)
        with unittest.mock.patch.object(Path, 'read_text', older):
            run = self.start()
        run(self.EXIT_VIEW)
        before = list(self.lua.globals().events.values())
        label = self.lua.eval('label.text')
        for text in self.ENDS:
            run(f"service.stationReply(pc,'{text}');tick()")
        run("assert(camera and not camera.dead and pc.Pawn==car)")
        self.assertEqual(list(self.lua.globals().events.values())[:len(before)], before)
        self.assertFalse([e for e in list(self.lua.globals().events.values())[len(before):]
                          if 'RIDE_END' in e or 'ERROR' in e or 'UNAVAILABLE' in e])
        self.assertEqual(self.lua.eval('label.text'), label)
        self.assertEqual(self.actions(), [])

    def test_starter_logs_the_ride_end_and_the_wreck(self):
        run = self.start()
        run(self.SETTLE)
        run("exitRide();service.wreck(pc,'13')")
        events = list(self.lua.globals().events.values())
        self.assertIn('VEHICLE_RIDE_END|13|seen=pawn_changed', events)
        self.assertIn('VEHICLE_WRECK|13', events)
        run = self.start()
        run(self.EXIT_VIEW)
        run("car.CharacterMovement.MovementMode=1;tick()")
        self.assertIn('VEHICLE_RIDE_END|13|seen=ride_ended', list(self.lua.globals().events.values()))

    # FIX(vehicle-exit-confirm-wait) T3BackEndServer#1107: GS01 test .005, a Grav Cycle ride the host ended by
    # binding_timeout after the player pressed E. These cases time the Starter's confirmations and exits.
    TIMED = """
        boundAt,exitAt={},{}
        local base=env.report
        env.report=function(m)
         if m:match('^VEHICLE_BOUND|') then boundAt[#boundAt+1]=now end
         if m:match('^VEHICLE_ACTION|exit|') then exitAt[#exitAt+1]=now end
         return base(m)
        end
    """

    def timed(self, script, setup=''):
        run = self.start(self.TIMED + setup)
        run(script)
        g = self.lua.globals()
        return list(g.boundAt.values()), list(g.exitAt.values()), g.now

    def assert_kept_confirmed(self, bound, exits, end, step):
        # A confirmation at least every 5 s plus the 1 s hold, to the end of the ride: the host's 15 s never runs out.
        times = bound + [end]
        self.assertLessEqual(max(b - a for a, b in zip(times, times[1:])), 6 + step + 1e-6, (bound, exits))
        # Within 1 s after an exit only once the confirmation has waited its full second past due.
        for previous, b in zip(bound, bound[1:]):
            if any(b - 1 + 1e-6 < e < b for e in exits):
                self.assertGreaterEqual(b - previous, 6 - 1e-6, (b, exits))

    PRESSES = {
        # The host never answers: the exit is lost, or refused, and the ride goes on.
        'once': "for _=1,22 do tick() end;tick({G=true});for _=1,60 do tick() end",
        'every_half_second': "for _=1,60 do tick({G=true},.25);tick(nil,.25) end",
        'every_second': "for _=1,30 do tick({G=true},.5);tick(nil,.5) end",
        'every_three_seconds': "for _=1,10 do tick({G=true},.5);for _=1,5 do tick(nil,.5) end end",
    }

    def test_guard_exit_presses_the_host_never_answers_never_stop_the_confirmations(self):
        for case, presses in self.PRESSES.items():
            with self.subTest(case=case):
                bound, exits, end = self.timed("car=vehicle(13,'grav_cycle');possess(car);tick();tick()\n" + presses)
                # Every press still asks to leave.
                self.assertEqual(len(exits), {'once': 1, 'every_half_second': 60, 'every_second': 30,
                                              'every_three_seconds': 10}[case])
                self.assert_kept_confirmed(bound, exits, end, .5)
                self.assertTrue(self.lua.eval('pc.target==camera and pc.Pawn==car'))

    def test_guard_an_exit_the_host_never_answers_holds_the_confirmation_one_second(self):
        bound, exits, end = self.timed("car=vehicle(13,'grav_cycle');possess(car);tick();tick()\n"
                                       + self.PRESSES['once'])
        self.assertEqual(len(exits), 1)
        first, exit = bound[0], exits[0]
        self.assertAlmostEqual(exit - first, 4.8)
        # Due at 5 s, held until 1 s after the exit, then every 5 s again.
        self.assertAlmostEqual(bound[1], exit + 1, delta=.2 + 1e-6)
        self.assertAlmostEqual(bound[2], bound[1] + 5, delta=.2 + 1e-6)

    # FIX(vehicle-seat-confirm) #856: the seat is confirmed while the player sits in it, whatever the cursor, the
    # input flags or a moment without the seat's row.
    # Depends on: timed() and assert_kept_confirmed() above; vehicle() rows in movement mode 5 (flying).
    BOARD = "car=vehicle(13,'grav_cycle');possess(car);tick();tick()\n"
    SEATED = {
        'cursor_shown_throughout': "pc.bShowMouseCursor=true;" + BOARD + "for _=1,330 do tick() end",
        'move_input_ignored_from_the_start': "pc.ignoreMove=true;" + BOARD + "for _=1,330 do tick() end",
        'one_movement_mode_flip_while_ok_is_false': BOARD + "for _=1,50 do tick() end;pc.bShowMouseCursor=true;"
            "car.CharacterMovement.MovementMode=1;tick();car.CharacterMovement.MovementMode=5;for _=1,280 do tick() end",
        'row_missing_one_scan_in_a_menu': BOARD + "for _=1,50 do tick() end;pc.bShowMouseCursor=true;"
            "local r=visible[13];visible[13]=nil;tick();visible[13]=r;for _=1,280 do tick() end",
    }

    def test_guard_the_seat_is_confirmed_while_the_player_sits_in_it(self):
        for case, ride in self.SEATED.items():
            with self.subTest(case=case):
                bound, exits, end = self.timed(ride)
                self.assertGreater(end, 60)
                self.assertLess(bound[0], 1)
                self.assert_kept_confirmed(bound, exits, end, .2)
                self.assertLessEqual(len(bound), end / 5 + 2, bound)

    def test_guard_a_bad_local_read_keeps_the_due_seat_confirmation(self):
        """T3FrontEndClient#869: the real fleet, station and drive, with a model returning one bad scan."""
        run = self.start(self.TIMED)
        self.lua.globals().fleetSource = self.lua.execute((RUNTIME / 'vehicle_fleet.lua').read_text('utf-8'))
        run("""
            local car=vehicle(13,'grav_cycle')
            local a=visible[13].actor
            a.bReplicates=false
            car.bReplicates,car.CapsuleComponent=true,car.RootComponent
            function car:GetClass() return {GetFullName=function() return 'Class /Script/Engine.Character' end} end
            function car:GetLocalRole() return 2 end
            function car.RootComponent:GetAttachParent() end
            function FindAllOf() return {} end
            local bad=false
            local function factory()
             return {localPilot=function() return a end,team=function() return 2 end,
                     pilotPose=function() end,release=function() return true end,
                     find=function() if bad then return nil,'rotation_readback' end;return a.RootComponent end}
            end
            local fleet=fleetSource({rows={packs={{id='TA-VEH',sha256=string.rep('a',64)}}},valid=env.valid,
                scope=env.scope,host=false,player=true,pc=pc,report=report},{{spec={role='grav_cycle'}}},factory)
            fleet.prepare(world)
            env.fleet.refresh,env.fleet.lookup=fleet.refresh,fleet.lookup
            possess(car);pc.AcknowledgedPawn,ps.PawnPrivate=car,car
            assert(fleet.pilot(pc,car,13,2,'grav_cycle'))
            tick()
            local original,view=fleet.lookup(car),camera
            assert(original and view and #boundAt==1,'missing initial binding')
            for _=1,24 do tick() end
            bad=true;tick({W=true},.25)
            assert(fleet.lookup(car)==original and original.rotationMiss,'first scan lost the ride')
            assert(#boundAt==2 and boundAt[2]==now,'missed the due confirmation')
            bad=false;tick()
            assert(fleet.lookup(car)==original and not original.rotationMiss,'did not recover')
            assert(pc.target==view and not view.dead and drops==0,'camera or hull restarted')
        """)

    def test_guard_rejected_passenger_pose_never_reaches_the_query_body(self):
        run = self.start()
        run("""
            crewVehicle(13,'grav_cycle');ride(13);tick()
            local row=visible[13]
            local body=row.hull.body
            local first=body.RelativeRotation
            row.rotationMiss=1
            row.actor.RootComponent.RelativeRotation={Pitch=40,Yaw=-90,Roll=0}
            tick()
            assert(body.RelativeRotation==first,'rejected pose reached the query body')
            row.rotationMiss=nil
            row.actor.RootComponent.RelativeRotation.Pitch=15
            tick()
            assert(body.RelativeRotation.Pitch==15,'recovered pose was not mirrored')
        """)

    def test_guard_a_short_gap_keeps_the_binding_and_a_long_one_ends_it(self):
        """FIX(vehicle-seat-confirm): up to 1 s without the seat's row is the same binding (no extra confirmation when
        it is back); longer is a new one, confirmed at once."""
        gaps = {}
        for ticks in (4, 6):
            bound, _, _ = self.timed(self.BOARD + "for _=1,5 do tick() end;local r=visible[13];visible[13]=nil;"
                                     f"for _=1,{ticks} do tick() end;visible[13]=r;for _=1,20 do tick() end")
            gaps[ticks] = bound
        self.assertEqual(len(gaps[4]), 2, gaps)
        self.assertAlmostEqual(gaps[4][1] - gaps[4][0], 5, delta=.2 + 1e-6)
        self.assertEqual(len(gaps[6]), 2, gaps)
        self.assertAlmostEqual(gaps[6][1], .2 + 13 * .2, delta=1e-6)

    def test_guard_one_e_press_orders_or_exits_never_both(self):
        """E at the station, while the order runs and as the seat arrives, never asks to leave the seat. The seat is
        confirmed at once; a fresh E in the ride's first second exits and the next confirmation keeps its 5 s."""
        bound, exits, end = self.timed("""
            tick();tick({F5=true});assert(actions[1]=='VEHICLE_ACTION|grav_cycle|0')
            service.stationReply(pc,'grav_cycle|deploy');tick({G=true});tick();tick({G=true})
            car=crewVehicle(13,'grav_cycle');car.PlayerState,car.Controller=nil,nil
            service.stationReply(pc,'grav_cycle|ready');tick({G=true});tick();tick({G=true})
            assert(#actions==1 and #boundAt==0)
            car.PlayerState,car.Controller=ps,pc;possess(car)
            tick({G=true});tick({G=true})
            assert(#actions==1 and #boundAt==1 and boundAt[1]==now-.2)
            tick();tick({G=true});assert(#actions==2)
            for _=1,60 do tick() end
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|grav_cycle|0', 'VEHICLE_ACTION|exit|13'])
        self.assertAlmostEqual(exits[0] - bound[0], .6)
        self.assertLessEqual(bound[1] - bound[0], 5.2 + 1e-6)
        self.assert_kept_confirmed(bound, exits, end, .2)

    # FIX(vehicle-exit-view-any-ride) T3BackEndServer#1107: every way a ride ends gets the exit view, with or without the
    # chase camera. The host's binding_timeout restore puts the body back and removes the hull model a tick later.
    HOST_ENDS = "possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p;tick();visible[13]=nil"
    RIDES = {
        'host_ends_a_ride_with_the_chase_view': "assert(camera and pc.target==camera)\n" + HOST_ENDS,
        'exit_before_the_view_switched': """
            car=vehicle(13,'grav_cycle');possess(car);pc.target=p;tick();tick();assert(not camera)
            tick({G=true});assert(actions[1]=='VEHICLE_ACTION|exit|13')
        """ + HOST_ENDS,
        'host_ends_a_ride_with_a_menu_open_throughout': """
            pc.bShowMouseCursor=true;car=vehicle(13,'grav_cycle');possess(car)
            for _=1,75 do tick() end;assert(not camera)
        """ + HOST_ENDS + ";pc.bShowMouseCursor=false",
        'host_ends_a_ride_after_the_view_was_lost': """
            assert(camera and pc.target==camera)
            car.CharacterMovement.MovementMode=1;tick();car.CharacterMovement.MovementMode=5
            assert(camera.dead and pc.target==car)
            for _=1,60 do tick() end
        """ + HOST_ENDS,
    }

    def ride_end_view(self, ride, chase=True):
        run = self.start()
        source = self.EXIT_VIEW.replace("car=vehicle(13,'scout_flier')", "car=vehicle(13,'grav_cycle')")
        if not chase:
            source = source[:source.index('        car=vehicle(13')]
        run(source)
        run(ride)
        run("for _=1,25 do tick() end")
        return self.lua.globals().changes, self.exit_view_lines()

    def test_exit_view_comes_back_when_the_host_ends_a_ride_with_the_chase_view(self):
        self.assertEqual(self.ride_end_view(self.RIDES['host_ends_a_ride_with_the_chase_view']), (2, [self.RESTORED]))

    def test_guard_exit_view_comes_back_after_an_exit_before_the_view_switched(self):
        self.assertEqual(self.ride_end_view(self.RIDES['exit_before_the_view_switched'], chase=False),
                         (2, [self.RESTORED]))
        self.assertIn('VEHICLE_RIDE_END|13|seen=pawn_changed_no_view', list(self.lua.globals().events.values()))

    def test_guard_exit_view_comes_back_when_the_host_ends_a_ride_that_never_had_the_view(self):
        self.assertEqual(self.ride_end_view(self.RIDES['host_ends_a_ride_with_a_menu_open_throughout'], chase=False),
                         (2, [self.RESTORED]))

    def test_guard_exit_view_comes_back_when_the_host_ends_a_ride_long_after_the_view_was_lost(self):
        self.assertEqual(self.ride_end_view(self.RIDES['host_ends_a_ride_after_the_view_was_lost']),
                         (2, [self.RESTORED]))

    def test_guard_exit_view_comes_back_when_the_vehicles_stop_while_seated_without_the_view(self):
        run = self.start()
        run(self.EXIT_VIEW[:self.EXIT_VIEW.index('        car=vehicle(13')])
        run("""
            pc.bShowMouseCursor=true;car=vehicle(13,'grav_cycle');possess(car);tick();tick();assert(not camera)
            service.stop();possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p;pc.bShowMouseCursor=false
            for _=1,40 do if scheduled or side then tick() end end
            assert(scheduled==nil and side==nil,'the restore never ended')
        """)
        self.assertEqual((self.lua.globals().changes, self.exit_view_lines()), (2, [self.RESTORED]))

    def test_exit_view_never_follows_a_seat_into_a_later_life(self):
        # Died on the seat: the respawn is a new life, not the end of a ride.
        run = self.start()
        run(self.EXIT_VIEW[:self.EXIT_VIEW.index('        car=vehicle(13')])
        run("""
            car=vehicle(13,'grav_cycle');possess(car);pc.target=p;tick();tick()
            ps.r_bDead=true;tick();tick();tick();tick();tick();tick()
            ps.r_bDead=false;possess(p);pc.AcknowledgedPawn=p;ps.PawnPrivate=p
            for _=1,25 do tick() end
        """)
        self.assertEqual((self.lua.globals().changes, self.exit_view_lines()), (0, []))

    def test_mounted_fire_explains_missing_hull_and_input_without_authorizing_shots(self):
        run = self.start(WEAPON_FIXTURE)
        run("""
            possess(vehicle(27,'grav_cycle'));tick();tick(held);tick(held)
            assert(label.text:find('Waiting for hull confirmation') and #actions==0)
            service.health(pc,'27|0|900|900');tick(held)
            assert(label.text:find('Release') and #actions==0)
            tick();tick(held)
            assert(not label.text:find('Waiting for hull') and #actions==1)
            local check=clock.IsGamePaused
            function clock:IsGamePaused() error('private input error') end
            tick(held,2);assert(label.text:find('Weapon input unavailable') and #actions==2)
            assert(actions[2]=='VEHICLE_ACTION|stop|27','an input error kept the trigger held')
            clock.IsGamePaused=check
            tick(held);assert(#actions==2)
            tick();tick(held);assert(#actions==3)
        """)
        states = [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_FIRE_STATE|')]
        self.assertEqual(states, ['VEHICLE_FIRE_STATE|' + code for code in
                                  ('no_hull', 'release', 'armed', 'sent', 'input_error')])

    def test_fire_interval_is_visible_without_queuing_a_second_click(self):
        # The Grav Cycle's driver and the Shrike's pilot hold fire instead (test_held_fire_presses_renews_and_releases_the_
        # grav_cycle_trigger, test_guard_the_shrike_pilot_holds_fire_too), and so does the Beowulf's gunner since its
        # chaingun (beowulf-gunner-gun, test_vehicle_gunner_hold.py): only the Beowulf's driver clicks.
        for role, passenger in (('assault_tank', False),):
            with self.subTest(role=role, passenger=passenger):
                run = self.start(WEAPON_FIXTURE)
                run(f"mount(42,'{role}',{str(passenger).lower()});tick()")
                run("""
                    tick(held,.02)
                    assert(label.text:find('Next trigger in 1.4 s',1,true))
                    tick({},.21);tick(held,.21)
                    assert(label.text:find('Next trigger in 1.0 s',1,true))
                    tick({},1.10)
                    assert(not label.text:find('Next trigger') and #actions==1)
                    tick(held)
                    service.stationReply(pc,'fire|42|muzzle_blocked')
                    tick({},.02)
                    assert(label.text:find('Muzzle blocked') and not label.text:find('Next trigger'))
                """)
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|fire|42'] * 2)

    def test_held_fire_presses_renews_and_releases_the_grav_cycle_trigger(self):
        """FIX(grav-cycle-gun) backend #926: 'fire' on the press and every 0.5 s while held, 'stop' on the release."""
        self.held_fire('grav_cycle')

    def test_shrike_boost_energy_and_gun_reload_are_separate(self):
        for handling in ('simple', 'full'):
            with self.subTest(handling=handling):
                run = self.start(WEAPON_FIXTURE + f";env.vehicle_rules={{handling='{handling}',scout_flier_cap_reset=0}}")
                run("""
                    mount(42,'scout_flier');tick()
                    assert(not label.text:find('Ammo'),label.text)
                    if env.vehicle_rules.handling=='full' then
                     assert(label.text:find('Boost energy --',1,true),label.text)
                     service.stationReply(pc,'boost|42|500')
                    else
                     assert(label.text:find('Boost energy unlimited',1,true),label.text)
                    end
                    service.stationReply(pc,'ammo|42|3|9|0');tick()
                    if env.vehicle_rules.handling=='full' then assert(label.text:find('Boost energy 5',1,true),label.text) end
                    assert(label.text:find('Ammo 3/9',1,true) and not label.text:find('Reloading'),label.text)
                    service.stationReply(pc,'fire|42|reloading')
                    service.stationReply(pc,'ammo|42|0|9|40');tick({},.2)
                    assert(label.text:find('Ammo 0/9',1,true) and label.text:find('Reloading 3.8 s',1,true),label.text)
                    service.stationReply(pc,'ammo|42|9|9|4');tick({},.2)
                    assert(label.text:find('Ammo 9/9',1,true) and label.text:find('Reloading'),label.text)
                    service.stationReply(pc,'ammo|42|9|9|0');tick()
                    assert(not label.text:find('Reloading'),label.text)
                    service.stationReply(pc,'fire|42|muzzle_blocked')
                    service.stationReply(pc,'ammo|42|6|9|0');tick()
                    assert(label.text:find('Muzzle blocked') and label.text:find('Ammo 6/9'),label.text)
                """)
                self.assertEqual(self.actions(), [])

    def test_shrike_ammo_rejects_invalid_or_stale_reports(self):
        run = self.start(WEAPON_FIXTURE)
        run("""
            mount(42,'scout_flier');tick()
            local function absent() tick();assert(not label.text:find('Ammo'),label.text) end
            service.stationReply(object(),'ammo|42|3|9|0')
            for _,text in ipairs({'ammo|41|3|9|0','ammo|42|7|6|0','ammo|42|03|9|0','ammo|42|0|0|1',
                    'ammo|42|0|9|0','ammo|42|0|1001|9','ammo|42|0|9|601','ammo|42|1|9|1x'}) do
             service.stationReply(pc,text)
            end
            absent()
            service.stationReply(pc,'ammo|42|0|6|25');tick()
            assert(label.text:find('Ammo 0/6') and label.text:find('Reloading'),label.text)
            tick({},1.6);absent()
            service.stationReply(pc,'ammo|42|0|6|25')
            mount(43,'scout_flier');absent()
            mount(44,'grav_cycle');tick();service.stationReply(pc,'ammo|44|2|9|0');absent()
        """)
        run = self.start(WEAPON_FIXTURE + ";env.vehicle_rules={guns='off'}")
        run("mount(42,'scout_flier');tick();service.stationReply(pc,'ammo|42|2|9|0');tick();"
            "assert(not label.text:find('Ammo'),label.text)")

    def test_guard_the_shrike_pilot_holds_fire_too(self):
        """FIX(scout-flier-gun) backend #927: the Shrike's pilot holds fire as the Grav Cycle's driver does
        (vehicle_mounts.lua holds()), so the host fires its bursts on its own clock."""
        self.held_fire('scout_flier')

    def held_fire(self, role):
        run = self.start(WEAPON_FIXTURE)
        run(f"mount(26,'{role}')")
        run("""
            tick(held);assert(#actions==0)
            tick();assert(#actions==0,'arming sent something')
            tick(held);assert(#actions==1)
            tick(held,.2);assert(#actions==1 and not label.text:find('Next trigger'))
            tick(held,.2);assert(#actions==1)
            tick(held,.15);assert(#actions==2,'no renewal after half a second')
            tick({},.05);assert(#actions==3,'no release')
            -- A new press goes no sooner than .15 s after the last fire.
            tick(held,.02);assert(#actions==3,'pressed again too soon')
            tick({},.02);assert(#actions==3,'a second release')
            tick(held,.1);assert(#actions==4)
            tick({},.05);assert(#actions==5)
            service.stationReply(pc,'fire|26|reloading')
            tick({},.02);assert(label.text:find('Reloading'))
            -- Starting to get out while holding fire lets go too.
            tick(held,.3);assert(#actions==6)
            tick({LeftMouseButton=true,G=true},.05)
            assert(actions[7]=='VEHICLE_ACTION|stop|26','getting out kept the trigger')
        """)
        fire, stop = 'VEHICLE_ACTION|fire|26', 'VEHICLE_ACTION|stop|26'
        self.assertEqual(self.actions()[:7], [fire, fire, stop, fire, stop, fire, stop])

    def test_guard_vehicle_guns_off_sends_no_fire_and_draws_no_guide(self):
        """FIX(vehicle-guns-setting) backend #926: off, no seat fires, draws the aim guide or shows a fire hint."""
        guided = """
            local factory=modules.hud
            modules.hud=function(e)
             local hud,remove,guide=factory(e)
             return hud,remove,function(row,...) if row then guides=(guides or 0)+1 end;return guide(row,...) end
            end
        """
        for guns, expected in (('off', 0), ('on', 1), (None, 1)):
            for role, passenger in (('grav_cycle', False), ('scout_flier', False), ('assault_tank', True)):
                with self.subTest(guns=guns, role=role, passenger=passenger):
                    rules = 'nil' if guns is None else f"{{guns='{guns}'}}"
                    run = self.start(WEAPON_FIXTURE + guided + f'env.vehicle_rules={rules}')
                    run(f"mount(42,'{role}',{str(passenger).lower()});tick()")
                    run("""
                        guides=0
                        tick(held,.02);tick({},.2);tick(held,.02)
                        assert(not label.text:find('Next trigger') or EXPECTED==1)
                        assert(not label.text:find('unavailable'))
                    """.replace('EXPECTED', str(expected)))
                    actions = [a for a in self.actions() if a.startswith('VEHICLE_ACTION|fire|')]
                    self.assertEqual(len(actions) > 0, expected == 1)
                    # The Grav Cycle's driver and the Shrike's pilot never get the mark: their guns aim at the screen's
                    # centre (vehicle-sight, scout-flier-gun).
                    self.assertEqual(self.lua.globals().guides > 0, expected == 1 and role == 'assault_tank')

    def test_fire_arms_on_release_and_rate_limits_a_seat_that_does_not_hold(self):
        # The Beowulf's driver: one request at a time (the Grav Cycle and the Shrike hold fire, above).
        for role in ('assault_tank',):
            with self.subTest(role=role):
                run = self.start(WEAPON_FIXTURE)
                run(f"mount(26,'{role}')")
                run("""
                    tick(held);assert(not label.text:find('LMB fire') and #actions==0)
                    tick();tick(held);assert(#actions==1)
                    tick(held,.6);tick();tick(held,.59);assert(#actions==1)
                    tick(held,.02);assert(#actions==2)
                    tick(held,2);assert(#actions==3)
                    tick({LeftMouseButton=true,G=true},1.5)
                    tick();tick(held,1.5)
                """)
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|fire|26'] * 3 + ['VEHICLE_ACTION|exit|26'])

    def test_a_vehicle_with_only_a_passenger_offers_the_drivers_seat(self):
        """FIX(vehicle-passengers-stay) T3BackEndServer#1035."""
        for driver, boards in (('car.PlayerState=nil;car.Controller=nil', True),
                               ('car.PlayerState=object();car.PlayerState.r_TeamId=pc.PlayerState.r_TeamId', False)):
            with self.subTest(driver=driver):
                self.setUp()
                run = self.start()
                run("""
                    car=crewVehicle(42,'grav_cycle');""" + driver + """
                    env.infantry=function(v) return v==p end
                    local root,c=visible[42].actor.RootComponent,object()
                    function c:GetAttachSocketName() return {ToString=function() return 'Passenger' end} end
                    function c:GetAttachParent() return root end
                    root.AttachChildren[1]=c
                    tick();tick({G=true})
                """)
                self.assertEqual('board|42' in str(self.actions()), boards, self.actions())

    def test_only_tank_passenger_can_fire_and_cannot_steer(self):
        for role in ('assault_tank', 'grav_cycle'):
            with self.subTest(role=role):
                run = self.start(WEAPON_FIXTURE)
                run(f"mount(4,'{role}',true)")
                run("""
                    tick(held);assert(#actions==0)
                    assert(not label.text:find('LMB fire'))
                    tick();tick({W=true,D=true,LeftMouseButton=true})
                    assert(not visible[4].pawn.input and not pc.rotation)
                    tick({G=true,LeftMouseButton=true},2)
                """)
                # The Beowulf gunner's chaingun is held: the press, then its release (beowulf-gunner-gun).
                shots = ['VEHICLE_ACTION|fire|4', 'VEHICLE_ACTION|stop|4'] if role == 'assault_tank' else []
                self.assertEqual(self.actions(), shots + ['VEHICLE_ACTION|exit|4'])

    def test_fire_needs_fresh_hull_confirmation_and_does_not_follow_replacement(self):
        run = self.start(WEAPON_FIXTURE)
        run("""
            possess(vehicle(1,'assault_tank'));tick()
            service.health(pc,'2|0|900|900');tick();tick(held)
            assert(#actions==0 and not label.text:find('LMB fire'))
            service.health(pc,'1|0|900|900');tick()
            tick(held,12);assert(#actions==0 and not label.text:find('LMB fire'))
            service.health(pc,'1|0|900|900');tick(held);assert(#actions==0)
            tick();tick(held)
            service.health(pc,'1|1|0|900');tick();tick(held,1.5)
            assert(#actions==1 and not label.text:find('LMB fire'))
            mount(2,'grav_cycle');tick(held);assert(#actions==1)
            tick();tick(held);assert(#actions==2)
            visible[2]=nil;tick(held,2)
        """)
        # The Grav Cycle's trigger is let go when its ride goes (backend #926).
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|fire|1', 'VEHICLE_ACTION|fire|2', 'VEHICLE_ACTION|stop|2'])

    def test_pilot_replica_handoff_keeps_chase_and_rearms_only_after_new_hull(self):
        for role in ('grav_cycle', 'scout_flier', 'assault_tank'):
            for delayed in (False, True):
                with self.subTest(role=role, delayed=delayed):
                    run = self.start(PILOT_HANDOFF)
                    run(f"pilot('{role}')")
                    if delayed:
                        run("tick(held);tick(held);assert(#actions==0)")
                    run("""
                        visible[12]=replica
                        tick(held)
                        assert(pc.target==first and not first.dead,'lost chase on pilot handoff')
                        tick();tick(held);assert(#actions==0)
                        service.health(pc,'12|0|900|900')
                        tick(held);assert(#actions==0)
                        for i=1,5 do tick(nil,1);tick(held,1) end
                        service.stop()
                        assert(first.dead and pc.target==pc.Pawn)
                    """)
                    self.assertEqual(self.actions(), presses(role, 12, 5))

    def test_pilot_handoff_cannot_claim_a_different_ride_or_view(self):
        for change in ('replica.id=13', 'replica.role="scout_flier"', 'replica.team=1',
                       'replica.actor.bReplicates=false', 'pc.AcknowledgedPawn=p',
                       'ps.PawnPrivate=p', 'pc.Pawn.RootComponent=object()',
                       'pc.target=object()', 'tick(held);tick(held,1.2)',
                       'tick(held);pc.target=object()', 'ps.r_bDead=true',
                       'ps.bOnlySpectator=true', 'pc.Pawn.Controller=object()',
                       'first.RootComponent.parent=object()', 'pc.remote=true'):
            with self.subTest(change=change):
                run = self.start(PILOT_HANDOFF)
                run("pilot('grav_cycle')")
                run(change)
                run("""
                    local target=pc.target
                    visible[replica.id]=replica
                    tick(held)
                    assert(first.dead and first==camera)
                    if target~=first then assert(target==pc.target) end
                    tick();service.health(pc,'12|0|900|900');tick();tick(held)
                    assert(#actions==0)
                    service.stop()
                """)

    def test_chase_and_fire_recover_only_after_same_seat_and_fresh_health(self):
        for role, gunner in (('grav_cycle', False), ('scout_flier', False),
                             ('assault_tank', False), ('assault_tank', True)):
            for missing in ('pc', 'pc.Pawn'):
                with self.subTest(role=role, gunner=gunner, missing=missing):
                    run = self.start(WEAPON_FIXTURE)
                    run(f"mount(77,'{role}',{str(gunner).lower()}); tick()")
                    run(f"missing={missing};missing.PlayerState=nil")
                    run("""
                        local first=camera
                        tick(held);assert(first.dead and not label.parent and #actions==0)
                        -- Native fallback returns to the possessed pawn after camera destruction.
                        pc.target=pc.Pawn;missing.PlayerState=ps
                        tick(held)
                        assert(camera~=first and not camera.dead and pc.target==camera)
                        tick();tick(held);assert(#actions==0 and not label.text:find('LMB fire'))
                        service.health(pc,'77|1|900|900');tick(held)
                        assert(#actions==0 and not label.text:find('LMB fire'))
                        tick();tick(held);service.stop();assert(camera.dead)
                    """)
                    self.assertEqual(self.actions(), ['VEHICLE_ACTION|fire|77'])

    def test_chase_waits_for_the_same_seat_target_after_player_state_recovers(self):
        for role, gunner in (('grav_cycle', False), ('scout_flier', False),
                             ('assault_tank', False), ('assault_tank', True)):
            for missing in ('pc', 'pc.Pawn'):
                with self.subTest(role=role, gunner=gunner, missing=missing):
                    run = self.start(WEAPON_FIXTURE)
                    run(f"mount(42,'{role}',{str(gunner).lower()});tick();missing={missing}")
                    run("""
                        local first=camera
                        missing.PlayerState=nil;tick(held,.02)
                        assert(first.dead)
                        missing.PlayerState=ps
                        -- The destroyed camera can still be the target until the engine clears it.
                        tick(held,.02);pc.target=nil;tick(held,.03)
                        assert(camera==first and #actions==0)
                        pc.target=pc.Pawn;tick(held,.02)
                        assert(camera~=first and pc.target==camera,'chase never recovered')
                        tick();tick(held);assert(#actions==0)
                        service.health(pc,'42|1|900|900');tick(held)
                        assert(#actions==0)
                        for i=1,5 do tick(nil,1);tick(held,1) end
                        service.stop()
                        assert(camera.dead and pc.target==pc.Pawn)
                    """)
                    self.assertEqual(self.actions(), presses(role if not gunner else 'gunner', 42, 5))

    def test_delayed_chase_never_reclaims_a_foreign_view_or_extends_its_deadline(self):
        for change in ('pc.target=object()', 'pc.bShowMouseCursor=true', 'clock.paused=true',
                       'pc.AcknowledgedPawn=p', 'tick(held,.65)', 'tick(held,-.5)'):
            with self.subTest(change=change):
                run = self.start(WEAPON_FIXTURE)
                run("""
                    mount(42,'assault_tank',true);tick()
                    first=camera;pc.PlayerState=nil;tick(held,.02)
                    pc.PlayerState=ps;pc.target=nil;tick(held,.4)
                """)
                run(change)
                run("""
                    local before=pc.target
                    tick(held,.02)
                    assert(pc.target==before and first.dead)
                    pc.target=pc.Pawn;pc.bShowMouseCursor=false;clock.paused=false
                    pc.AcknowledgedPawn=pc.Pawn
                    tick();service.health(pc,'42|1|900|900');tick();tick(held)
                    assert(first==camera and pc.target==pc.Pawn and #actions==0)
                    service.stop()
                """)

    def test_lost_state_never_reclaims_foreign_view_or_changed_seat(self):
        for event in ('pc.target=object()', 'pc.remote=true', 'ps.r_bDead=true',
                      'ps.bOnlySpectator=true', 'ps.r_TeamId=1', 'pc.Pawn.Controller=object()',
                      'pc.Pawn.RootComponent.socket="Other"', 'pc.AcknowledgedPawn=p',
                      'pc.PlayerState=object()', 'tick(held,2)', 'pc.bShowMouseCursor=true'):
            with self.subTest(event=event):
                run = self.start(WEAPON_FIXTURE)
                run("""
                    mount(77,'assault_tank',true);tick()
                    first=camera;pc.PlayerState=nil;tick(held)
                    pc.target=pc.Pawn;pc.PlayerState=ps
                """)
                run(event)
                run("""
                    tick(held);assert(first.dead and camera==first)
                    pc.target=pc.Pawn;pc.remote=false;ps.r_bDead=false;ps.bOnlySpectator=false
                    ps.r_TeamId=2;pc.PlayerState=ps;pc.Pawn.Controller=pc;pc.bShowMouseCursor=false
                    pc.Pawn.RootComponent.socket='Passenger';pc.AcknowledgedPawn=pc.Pawn
                    tick();service.health(pc,'77|1|900|900');tick();tick(held)
                    assert(camera==first and pc.target==pc.Pawn and #actions==0)
                """)

    def sighted(self, rules=''):
        geometry = (RUNTIME / 'asset_pack_shapes.lua').read_text(encoding='utf8')
        return self.start(WEAPON_FIXTURE + "local shape=(function()\n" + geometry + """
            end)()
            env.shapes.rotate,env.shapes.rotator_quat,env.shapes.quat_mul=shape.rotate,shape.rotator_quat,shape.quat_mul
            mx,my=0,0
            function pc:GetInputAnalogKeyState(key) return key.KeyName=='MouseX' and mx or key.KeyName=='MouseY' and my or 0 end
        """ + rules)

    def test_guard_the_hosts_aim_is_the_cameras_centre(self):
        """FIX(vehicle-sight) T3BackEndServer#1205: vehicle_mounts.lua's sight(), by which the host aims the Grav Cycle
        gun, is where this camera is and the way it looks: level, up, down and beside the hull."""
        run = self.sighted("env.vehicle_rules={handling='full',grav_cycle_turn_control='view'}")
        run("""
            mount(42,'grav_cycle',false)
            car=pc.Pawn
            local _,_,s=modules.mounts(env)
            sight=s
            looked={}
            function check()
             local root,at,y=camera.RootComponent,car:K2_GetActorLocation(),math.rad(car:K2_GetActorRotation().Yaw)
             local l,r=root.loc,root.rot
             local eye={X=at.X+l.X*math.cos(y)-l.Y*math.sin(y),Y=at.Y+l.X*math.sin(y)+l.Y*math.cos(y),Z=at.Z+l.Z}
             local p,w=math.rad(r.Pitch),y+math.rad(r.Yaw)
             local centre={X=math.cos(p)*math.cos(w),Y=math.cos(p)*math.sin(w),Z=math.sin(p)}
             -- vehicle-camera-pivot: the host passes the attitude it draws the hull with; here the one this player sees.
             local e,c=sight('grav_cycle',car,r.Yaw,r.Pitch,visible[42].actor.RootComponent.RelativeRotation)
             -- vehicle-camera-framing #1624: this camera sits on the host's aim line, at or behind the host's point, so
             -- the centre of the screen is the line the host aims along.
             local d={X=eye.X-e.X,Y=eye.Y-e.Y,Z=eye.Z-e.Z}
             local cross={d.Y*c.Z-d.Z*c.Y,d.Z*c.X-d.X*c.Z,d.X*c.Y-d.Y*c.X}
             for _,v in ipairs(cross) do assert(math.abs(v)<1e-6,'camera off the host line '..v) end
             assert(d.X*c.X+d.Y*c.Y+d.Z*c.Z<=1e-6,'camera ahead of the host point')
             for _,k in ipairs({'X','Y','Z'}) do
              assert(math.abs(c[k]-centre[k])<1e-9,'centre '..k)
             end
             looked[#looked+1]=('%.0f,%.0f'):format(r.Yaw,r.Pitch)
            end
        """)
        for mx, my in ((0, 0), (0, -30), (0, 40), (25, 0), (-40, 25)):
            run(f'mx,my={mx},{my};for i=1,8 do tick({{}},.02) end;mx,my=0,0;tick({{}},.02);check()')
        looked = list(self.lua.globals().looked.values())
        self.assertEqual(len(set(looked)), 5, looked)  # five different looks, beside and up and down
        # FIX(vehicle-camera-pivot) T3BackEndServer#1289: the hull drawn nose up, nose down and banked (the host's
        # model on the actor's root): the camera's pivot goes with it, on the host and here alike.
        for pitch, roll in ((0, -20), (0, 20), (15, -8), (-12, 6)):
            run(f"""visible[42].actor.RootComponent.RelativeRotation={{Pitch={pitch},Yaw=-90,Roll={roll}}}
                    mx,my=10,-5;for i=1,4 do tick({{}},.02) end;mx,my=0,0;tick({{}},.02);check()
                    local l,pv=camera.RootComponent.loc,env.boomFor.grav_cycle.pivot
                    local moved=env.boomPivot(env.boomFor.grav_cycle,{{Pitch={pitch},Yaw=-90,Roll={roll}}})
                    assert(math.abs(moved.X-pv.X)+math.abs(moved.Z-pv.Z)>1,'the attitude moves the pivot')""")

    def shrike_sight(self, view=None, mounts=None):
        """A Shrike pilot dives, turns and climbs; at each check the host's sight() with the attitude the hull is drawn
        with is this camera's place and centre (the camera's roll moves neither)."""
        saved = {k: RUNTIME_SOURCE_OVERRIDE.get(k) for k in ('vehicle_view.lua', 'vehicle_mounts.lua')}
        for name, source in (('vehicle_view.lua', view), ('vehicle_mounts.lua', mounts)):
            if source is not None:
                RUNTIME_SOURCE_OVERRIDE[name] = source
        try:
            run = self.sighted()
            run("""
                local v=vehicle(84,'scout_flier');possess(v);car=v
                local row=visible[84]
                -- A local pilot's drawn hull: pilotPose turns the actor's root (vehicle_model.lua).
                row.pilotPose=function(pawn,rot) assert(pawn==v);row.actor.RootComponent.RelativeRotation=rot end
                local _,_,s=modules.mounts(env)
                sight=s
                seen={down=false,up=false,banked=false}
                function check()
                 local root,at,y=camera.RootComponent,car:K2_GetActorLocation(),math.rad(car:K2_GetActorRotation().Yaw)
                 local l,r,d=root.loc,root.rot,row.actor.RootComponent.RelativeRotation
                 local eye={X=at.X+l.X*math.cos(y)-l.Y*math.sin(y),Y=at.Y+l.X*math.sin(y)+l.Y*math.cos(y),Z=at.Z+l.Z}
                 local p,w=math.rad(r.Pitch),y+math.rad(r.Yaw)
                 local centre={X=math.cos(p)*math.cos(w),Y=math.cos(p)*math.sin(w),Z=math.sin(p)}
                 local e,c=sight('scout_flier',car,r.Yaw,r.Pitch,d)
                 for _,k in ipairs({'X','Y','Z'}) do
                  assert(math.abs(e[k]-eye[k])<1e-6,'camera '..k..' '..e[k]..' '..eye[k])
                  assert(math.abs(c[k]-centre[k])<1e-9,'centre '..k)
                 end
                 -- The drawn rotator's Roll is the nose (positive: down), its Pitch the bank (vehicle_driver.lua).
                 if d.Roll>2 then seen.down=true end
                 if d.Roll<-2 then seen.up=true end
                 if math.abs(d.Pitch)>2 then seen.banked=true end
                end
                tick();tick()
            """)
            for mx, my, frames in ((10, -18, 10), (0, 0, 2), (0, 22, 40), (-12, 0, 10)):
                run(f'mx,my={mx},{my};for i=1,{frames} do tick({{W=true}},.02);check() end')
            seen = self.lua.globals().seen
            self.assertTrue(seen.down and seen.up and seen.banked, dict(seen.items()))
        finally:
            for name, source in saved.items():
                RUNTIME_SOURCE_OVERRIDE.pop(name, None)
                if source is not None:
                    RUNTIME_SOURCE_OVERRIDE[name] = source

    def test_guard_the_shrikes_camera_pivot_turns_with_the_hull_as_the_host_aims(self):
        """FIX(vehicle-camera-pivot) T3BackEndServer#1289: nose down, nose up and banked, the Shrike's camera turns its
        pivot with the hull it shows (TA's GetCameraFocus), and the host's sight() with the same attitude is this camera,
        so the shots still go to the screen's centre."""
        self.shrike_sight()

    def test_undo_proof_the_pivot_guards_fail_without_the_turn(self):
        from lupa.lua54 import LuaError
        view = (RUNTIME / 'vehicle_view.lua').read_text('utf8')
        mounts = (RUNTIME / 'vehicle_mounts.lua').read_text('utf8')
        old_view = '  local pv=env.boomPivot(env.boomFor[s.role],s.drawn)\n'
        old_mounts = '  local pv=env.boomPivot(boom,drawn)\n'
        self.assertEqual(view.count(old_view), 1)
        self.assertEqual(mounts.count(old_mounts), 1)
        for changed in ({'view': view.replace(old_view, '  local pv=env.boomFor[s.role].pivot\n')},
                        {'mounts': mounts.replace(old_mounts, '  local pv=boom.pivot\n')}):
            with self.subTest(undo=list(changed)):
                with self.assertRaises(LuaError):
                    self.shrike_sight(**changed)

    def held_seats(self, mounts=None):
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_mounts.lua')
        if mounts is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_mounts.lua'] = mounts
        try:
            run = self.start(WEAPON_FIXTURE)
            run("""
                local _,_,_,_,holds=modules.mounts(env)
                held={}
                for _,seat in ipairs({{'grav_cycle',false},{'scout_flier',false},{'scout_flier',true},
                                      {'assault_tank',false},{'assault_tank',true},{'nothing',false}}) do
                 if holds(seat[1],seat[2]) then held[#held+1]=seat[1]..(seat[2] and '+' or '') end
                end
            """)
            return list(self.lua.globals().held.values())
        finally:
            if saved is None:
                RUNTIME_SOURCE_OVERRIDE.pop('vehicle_mounts.lua', None)
            else:
                RUNTIME_SOURCE_OVERRIDE['vehicle_mounts.lua'] = saved

    def test_guard_the_grav_cycle_driver_and_the_shrike_pilot_hold_fire(self):
        """FIX(scout-flier-gun) T3BackEndServer#927: vehicle_mounts.lua holds() names the drivers' seats whose gun
        fires on the host's clock while held: the Grav Cycle's and the Shrike's, never the Beowulf driver's or a Grav
        Cycle passenger's. The Beowulf's gunner seat holds too since its chaingun (beowulf-gunner-gun: 'assault_tank+')."""
        self.assertEqual(self.held_seats(), ['grav_cycle', 'scout_flier', 'assault_tank+'])

    def test_undo_proof_the_held_seat_guard_fails_without_the_shrikes_mark(self):
        source = (RUNTIME / 'vehicle_mounts.lua').read_text('utf-8')
        old = '{-75,-.1188,10.0463},sight=true,held=true}'
        self.assertEqual(source.count(old), 1)
        self.assertEqual(self.held_seats(source.replace(old, '{-75,-.1188,10.0463},sight=true}')),
                         ['grav_cycle', 'assault_tank+'])

    def test_guard_only_a_seat_aiming_elsewhere_gets_the_mark(self):
        """FIX(vehicle-sight) T3BackEndServer#1205: the Grav Cycle's driver sees only the game's crosshair (its shots go
        there), and the Shrike's pilot too (scout-flier-gun, #927); the Beowulf's gunner keeps the mark on its bore."""
        guided = """
            local factory=modules.hud
            modules.hud=function(e)
             local hud,remove,guide=factory(e)
             return hud,remove,function(row,...) if row then guides=(guides or 0)+1 end;return guide(row,...) end
            end
        """
        for role, passenger, marked in (('grav_cycle', False, False), ('scout_flier', False, False),
                                        ('assault_tank', True, True)):
            with self.subTest(role=role):
                run = self.start(WEAPON_FIXTURE + guided)
                run(f"mount(42,'{role}',{str(passenger).lower()});guides=0;tick();tick(held,.02);tick({{}},.2)")
                self.assertEqual((self.lua.globals().guides or 0) > 0, marked)

    def test_beowulf_guide_accepts_only_current_host_seat_pose(self):
        run = self.start(WEAPON_FIXTURE + """
            local factory=modules.hud
            modules.hud=function(e)
             local hud,remove,guide=factory(e)
             return hud,remove,function(row,passenger,ray,seq,now,aim)
              received=aim
              return guide(row,passenger,ray,seq,now,aim)
             end
            end
        """)
        run("""
            mount(13,'assault_tank',true);tick()
            local function send(actor,text)
             service.spawned(actor,text,'t3vehicleposev1');tick()
            end
            send(pc,'aim|14|4500|2747|-9000|-4120');assert(not received)
            send(object(),'aim|13|4500|2747|-9000|-4120');assert(not received)
            send(pc,'aim|13|4500|2748|-9000|-4120');assert(not received)
            send(pc,'aim|13|4500|2747|-9000|-4120')
            assert(received and received.driver.yaw==45 and received.gunner.yaw==-90)
            tick(nil,1.1);assert(not received)
        """)

    def test_another_camera_on_the_same_hull_cannot_arm_the_gun(self):
        for passenger in (True, False):
            with self.subTest(passenger=passenger):
                run = self.start(WEAPON_FIXTURE)
                run("mount(13,'assault_tank'," + str(passenger).lower() + ")")
                run("""
                    tick();assert(not label.text:find('LMB fire'))
                    local original=camera
                    local other=object()
                    other.RootComponent=object()
                    function other.RootComponent:GetAttachParent()return visible[13].pawn.RootComponent end
                    pc.target=other
                    tick(held);tick();tick(held,2)
                    assert(original.dead and pc.target==other and not label.text:find('LMB fire'))
                    assert(#actions==0)
                    service.stop();assert(pc.target==other)
                """)

    def test_camera_clears_walls_and_ceilings_and_returns_to_the_same_view(self):
        for role in ('grav_cycle', 'assault_tank', 'scout_flier'):
            for passenger in (True, False):
                if passenger and role == 'scout_flier':
                    continue
                with self.subTest(role=role, passenger=passenger):
                    run = self.start(WEAPON_FIXTURE + CAMERA_FIXTURE)
                    # vehicle-camera-ta: TA's arm and eye height, measured from the seat's pivot.
                    # vehicle-camera-framing: the Grav Cycle's ride arm is its framing's (16:9 here).
                    run(f"local b=env.boomFor['{role}'];rear,height,pv=math.floor((b.framing or -b.position.X)*1e6+.5)/1e6,math.floor(b.position.Z*1e6+.5)/1e6,b.pivot;"
                        f"mount(13,'{role}',{str(passenger).lower()})")
                    run("""
                        local lens={loc=setmetatable({},{__index=function(_,k)
                         local l=camera.RootComponent.loc;local v=l[k]-(pv[k] or 0)
                         return math.floor(v*1e6+.5)/1e6 end})}
                        assert(lens.loc.X==-rear and lens.loc.Z==height)
                        local car=visible[13].pawn
                        -- Yaw 90 aims down world Y. View clearance uses the
                        -- driven hull even while the viewer owns a passenger proxy.
                        car.yaw=90
                        wallAt=rear*.55
                        tick();assert(lastHull==car and math.abs(heading+90)<.001)
                        assert(-lens.loc.X<=wallAt and -lens.loc.X>wallAt-8 and lens.loc.Z==height)
                        local close=lens.loc.X
                        wallAt=nil;tick({},.016)
                        assert(lens.loc.X<close and lens.loc.X>-rear)
                        for i=1,24 do tick({},.016) end
                        assert(lens.loc.X==-rear and lens.loc.Z==height)
                        roofAt=height*.6
                        tick();assert(lens.loc.Z<=roofAt and lens.loc.Z>roofAt-8)
                        assert(lens.loc.X>-rear and lens.loc.X<0 and pc.target==camera)
                        tick(held);assert(#actions==1 and actions[1]=='VEHICLE_ACTION|fire|13'
                             or car~=pc.Pawn and visible[13].role=='grav_cycle' and #actions==0)
                        assert(#probes>0)
                        service.stop();assert(camera.dead)
                    """)

    # FIX(vehicle-camera-ta) T3FrontEndClient#873: TA's camera per seat, read from TribesGame.u: the pivot on the hull
    # (ViewSocket plus CameraBaseOffset, TA units, hull frame), EyeHeight and CameraOffset; at 1.92 cm a unit.
    TA_SEATS = {'grav_cycle': (-9.7601, .6235, 46.6719, 110, 250), 'scout_flier': (-155.6188, 0, 51.0463, 110, 300),
                'assault_tank': (-148.6044, .6621, 170.4399, 110, 500)}
    # vehicle-camera-framing #1624: the Grav Cycle's arm on a 16:9 screen, TA units (250 x 42 / 31.5).
    FRAMED_16_9 = {'grav_cycle': 250 * 42 / 31.5}

    def seat_view(self, role, runtime=None):
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_runtime.lua')
        if runtime is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_runtime.lua'] = runtime
        try:
            px, py, pz, eye, dist = self.TA_SEATS[role]
            dist = self.FRAMED_16_9.get(role, dist)
            run = self.start(WEAPON_FIXTURE + FRAME_PROBE)
            run(f"""
                mount(13,'{role}',false)
                local l,r=camera.RootComponent.loc,camera.RootComponent.rot
                local want={{X=({px}-{dist})*1.92,Y={py}*1.92,Z=({pz}+{eye})*1.92}}
                for _,k in ipairs({{'X','Y','Z'}}) do
                 assert(math.abs(l[k]-want[k])<1e-6,'{role} '..k..' '..l[k]..' '..want[k])
                end
                assert(r.Pitch==0,'{role} tilted '..r.Pitch)
                service.stop()
            """)
        finally:
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_runtime.lua', None)
            if saved is not None:
                RUNTIME_SOURCE_OVERRIDE['vehicle_runtime.lua'] = saved

    # FIX(vehicle-camera-framing) T3BackEndServer#1624: (axis, viewport[, camera aspect]) -> the Grav Cycle's arm in cm
    # and the line said. 16:9 with the width kept is the framing's own 640 cm (333.3 TA units); DeadManWalking's
    # 3440x1440 with the width kept has a flatter picture, so the camera goes back to 860. With the height kept UE5
    # takes the height angle from the camera's AspectRatio (16:9), never the screen's: 640 on any screen (.002 had 360).
    FRAME_CASES = {
        'width_16_9': ('1', '{1920,1080}', 640, 'axis=1|viewport=1920x1080|aspect=1.78|arm=640'),
        'width_3440x1440': ('1', '{3440,1440}', 860, 'axis=1|viewport=3440x1440|aspect=1.78|arm=860'),
        'longer_side_3440x1440': ('2', '{3440,1440}', 860, 'axis=2|viewport=3440x1440|aspect=1.78|arm=860'),
        'longer_side_portrait': ('2', '{1080,1920}', 640, 'axis=2|viewport=1080x1920|aspect=1.78|arm=640'),
        'height_3440x1440': ('0', '{3440,1440}', 640, 'axis=0|viewport=3440x1440|aspect=1.78|arm=640'),
        'height_camera_aspect_2': ('0', '{3440,1440}', 720, 'axis=0|viewport=3440x1440|aspect=2.00|arm=720', 2),
        'axis_unread': ('nil', '{3440,1440}', 640, 'axis=unread|viewport=3440x1440|aspect=1.78|arm=640'),
        'viewport_unread': ('1', '{0,0}', 640, 'axis=1|viewport=unread|aspect=1.78|arm=640'),
    }

    def framed_arm(self, axis, viewport, view=None, probe=True, aspect=None):
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_view.lua')
        if view is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = view
        try:
            run = self.start(WEAPON_FIXTURE + (FRAME_PROBE if probe else ''))
            run(f"cameraAspect={aspect or 'nil'};pc.Player.AspectRatioAxisConstraint={axis};viewport={viewport}"
                ";mount(13,'grav_cycle',false)")
            return self.lua.eval("""(function()
                local l,b=camera.RootComponent.loc,env.boomFor.grav_cycle
                assert(math.abs(l.Z-b.pivot.Z-b.position.Z)<1e-6 and math.abs(l.Y-b.pivot.Y)<1e-6,'off the view line')
                local lines={}
                for _,e in pairs(events) do if e:find('^VEHICLE_VIEW_FRAME|') then lines[#lines+1]=e end end
                return {arm=b.pivot.X-l.X,lines=table.concat(lines,';')}
            end)()""")
        finally:
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
            if saved is not None:
                RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = saved

    def test_guard_the_grav_cycle_frames_the_bike_for_the_screen(self):
        """FIX(vehicle-camera-framing) #1624: the Grav Cycle's camera goes straight back along the view line so the
        bike fills the TA stills' share of the picture on the player's own screen, from the axis the game keeps and the
        viewport read at the opening; unreadable is 16:9. One line says what was read and chosen."""
        for name, (axis, viewport, arm, line, *aspect) in self.FRAME_CASES.items():
            with self.subTest(case=name):
                got = self.framed_arm(axis, viewport, aspect=aspect[0] if aspect else None)
                self.assertAlmostEqual(got.arm, arm, delta=1, msg=name)
                self.assertEqual(got.lines, 'VEHICLE_VIEW_FRAME|grav_cycle|' + line, name)

    def test_guard_no_framing_without_a_wall_check(self):
        """FIX(vehicle-camera-framing) #1624: a player who is the host has no wall check (no probe); the longer arm
        would go into walls and terrain there, so the camera stays at TA's 250, and the line says so."""
        got = self.framed_arm('1', '{3440,1440}', probe=False)
        self.assertAlmostEqual(got.arm, 250 * 1.92, delta=1e-6)
        self.assertEqual(got.lines, 'VEHICLE_VIEW_FRAME|grav_cycle|axis=1|viewport=3440x1440|aspect=1.78|arm=480|wall_check=0')

    def test_guard_only_a_boom_with_a_framing_is_framed(self):
        """FIX(vehicle-camera-framing) #1624: the Shrike and the Beowulf keep TA's place on a 3440x1440 screen."""
        for role in ('scout_flier', 'assault_tank'):
            with self.subTest(role=role):
                run = self.start(WEAPON_FIXTURE)
                run(f"viewport={{3440,1440}}")
                px, py, pz, eye, dist = self.TA_SEATS[role]
                run(f"""mount(13,'{role}',false)
                        local l=camera.RootComponent.loc
                        assert(math.abs(l.X-({px}-{dist})*1.92)<1e-6,'{role} moved')
                        for _,e in pairs(events) do assert(not e:find('^VEHICLE_VIEW_FRAME|'),e) end
                        service.stop()""")

    def test_guard_a_resized_window_is_taken_at_the_next_opening(self):
        """FIX(vehicle-camera-framing) #1624: the screen is read when a camera opens, never during the ride; the next
        boarding takes the new shape, and the same shape again is said once."""
        run = self.start(WEAPON_FIXTURE + FRAME_PROBE)
        run("""
            local b=env.boomFor.grav_cycle
            mount(13,'grav_cycle',false)
            local first=camera;local at=first.RootComponent.loc.X
            viewport={3440,1440};for _=1,5 do tick() end
            assert(camera==first and camera.RootComponent.loc.X==at,'followed during the ride')
            local function reboard(id) possess(p);for _=1,10 do tick() end;mount(id,'grav_cycle',false) end
            reboard(14)
            assert(camera~=first and math.abs(b.pivot.X-camera.RootComponent.loc.X-860)<1,'not taken at the next opening')
            viewport={1920,1080};reboard(15);assert(math.abs(b.pivot.X-camera.RootComponent.loc.X-640)<1,'not back')
            reboard(16)
            local n=0
            for _,e in pairs(events) do if e:find('^VEHICLE_VIEW_FRAME|') then n=n+1 end end
            assert(n==2,'lines '..n)
            service.stop()
        """)

    def test_undo_proof_the_framing_guards_fail_without_their_parts(self):
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf8')
        undo = (
            ("  if not boom.framing then return boom end\n", "  do return boom end\n", 'width_3440x1440'),
            ("  elseif axis and w then tangent=FOV_TAN*h/w end\n", "  end\n", 'width_3440x1440'),
            ("  local tall=axis==0 or axis==2 and w and w<h\n", "  local tall=false\n", 'height_3440x1440'),
            ("  local tall=axis==0 or axis==2 and w and w<h\n", "  local tall=axis==0\n", 'longer_side_portrait'),
            # .002's reading: the whole 84 degrees as the height angle.
            ("  if tall then tangent=FOV_TAN/(aspect or 16/9)\n", "  if tall then tangent=FOV_TAN\n", 'height_3440x1440'),
            ("   if a and a>=.5 and a<=4 then aspect=a end\n", "", 'height_camera_aspect_2'),
        )
        for old, new, case in undo:
            self.assertEqual(source.count(old), 1, old)
            with self.subTest(undo=new.strip() or old.strip()):
                axis, viewport, arm, _, *aspect = self.FRAME_CASES[case]
                got = self.framed_arm(axis, viewport, source.replace(old, new), aspect=aspect[0] if aspect else None)
                self.assertGreater(abs(got.arm - arm), 1, case)
        walls = "  local arm=probe and -boom.framing*(FOV_TAN*9/16)/tangent or boom.arm\n"
        self.assertEqual(source.count(walls), 1)
        got = self.framed_arm('1', '{3440,1440}', source.replace(walls, walls.replace('probe and ', 'true and ')), probe=False)
        self.assertGreater(abs(got.arm - 250 * 1.92), 1)

    def test_guard_each_seats_view_starts_where_tas_camera_is(self):
        """FIX(vehicle-camera-ta) T3FrontEndClient#873: a ride's camera starts at TA's place on the hull, level; the
        Grav Cycle's arm is its framing's (vehicle-camera-framing, #1624), on a 16:9 screen."""
        for role in self.TA_SEATS:
            with self.subTest(role=role):
                self.seat_view(role)

    def test_undo_proof_the_seat_view_guard_fails_without_its_fix(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_runtime.lua').read_text('utf8')
        undo = (
            ('grav_cycle', "boom(-9.7601,.6235,46.6719,110,-250,false)", "boom(0,0,0,110,-250,false)"),
            ('assault_tank', "boom(-148.6044,.6621,170.4399,110,-500,false)",
             "boom(-148.6044,.6621,170.4399,110,-260,false)"),
            ('scout_flier', "position={X=arm*unit,Y=0,Z=eye*unit},pitch=0}",
             "position={X=arm*unit,Y=0,Z=eye*unit},pitch=-12}"),
        )
        for role, old, new in undo:
            with self.subTest(undo=new):
                self.assertEqual(source.count(old), 1, old)
                with self.assertRaises(LuaError):
                    self.seat_view(role, source.replace(old, new))

    # vehicle-camera-fov-84: every seat as in .003 (DeadManWalking withdrew TA's per-vehicle values, #1624).
    SEAT_FOV = {'grav_cycle': 84, 'assault_tank': 84, 'scout_flier': 84}

    def seat_fov(self, runtime=None, view=None):
        """Each seat's wrong field of view, as '<role> <driver|passenger>: <error>'; none when all are 84."""
        from lupa.lua54 import LuaError
        saved = {name: RUNTIME_SOURCE_OVERRIDE.get(name) for name in ('vehicle_runtime.lua', 'vehicle_view.lua')}
        for name, text in (('vehicle_runtime.lua', runtime), ('vehicle_view.lua', view)):
            if text is not None:
                RUNTIME_SOURCE_OVERRIDE[name] = text
        wrong = []
        try:
            for role, want in self.SEAT_FOV.items():
                for passenger in ((False, True) if role != 'scout_flier' else (False,)):
                    run = self.start(WEAPON_FIXTURE)
                    try:
                        run(f"""
                            mount(13,'{role}',{str(passenger).lower()})
                            assert(camera and not camera.dead,'no ride camera')
                            local fov=camera.CameraComponent.fov
                            assert(fov=={want},'field of view '..tostring(fov))
                            service.stop()
                        """)
                    except LuaError as error:
                        wrong.append(f"{role} {'passenger' if passenger else 'driver'}: {error}")
        finally:
            for name, text in saved.items():
                RUNTIME_SOURCE_OVERRIDE.pop(name, None)
                if text is not None:
                    RUNTIME_SOURCE_OVERRIDE[name] = text
        return wrong

    def test_guard_every_seat_has_the_84_degree_view(self):
        """FIX(vehicle-camera-fov-84) #1642: every seat of the Grav Cycle, Beowulf and Shrike, driver and passenger,
        opens its chase camera at 84 degrees, as in .003."""
        self.assertEqual(self.seat_fov(), [])

    def test_undo_proof_the_84_degree_guard_fails_without_it(self):
        view = (RUNTIME / 'vehicle_view.lua').read_text('utf8')
        line = "SetFieldOfView(84) -- vehicle-camera-fov-84"
        self.assertEqual(view.count(line), 1)
        wrong = self.seat_fov(view=view.replace(line, 'SetFieldOfView(90)'))
        self.assertEqual(len(wrong), 5, wrong)
        self.assertTrue(all('field of view 90' in w for w in wrong), wrong)

    # FIX(vehicle-view-open-fails) T3BackEndServer#1642: a boarding whose chase camera the engine refuses (the attach,
    # the view target).
    OPEN_REFUSED = {
        'attach_refused': "function c.RootComponent:K2_AttachToComponent() return false end",
        'view_refused': ("local set=pc.SetViewTargetWithBlend;"
                         "function pc:SetViewTargetWithBlend(a,...) if a==c then return end;return set(self,a,...) end"),
    }

    def open_refused(self, way, before=''):
        order = self.GS01_005.split("        service.stationReply(pc,'grav_cycle|ready')\n")[0]
        order = order.replace("        made=0\n", before + "        made=0\n", 1)
        self.switched(order + """
            local spawn=world.SpawnActor
            function world:SpawnActor(...) local c=spawn(self,...);@BREAK@;return c end
            service.stationReply(pc,'grav_cycle|ready');possess(car);pc.AcknowledgedPawn,ps.PawnPrivate=car,car
            service.stationReply(pc,'grav_cycle|driver|1|2');for _=1,5 do tick() end
            said={}
            for _,e in pairs(events) do local k=e:match('^(VEHICLE_VIEW_[A-Z]+)|');if k then said[k]=(said[k] or 0)+1 end end
            events={}
        """.replace('@BREAK@', self.OPEN_REFUSED[way]))
        return self.lua.eval("""{camera=camera~=nil and not camera.dead and pc:GetViewTarget()==camera,
            dead=camera==nil or camera.dead==true,target=pc:GetViewTarget()==car,auto=pc.bAutoManageActiveCameraTarget,
            errors=said.VEHICLE_VIEW_ERROR or 0}""")

    # FIX(vehicle-view-default-shape) #1642: the camera manager holds a view target without a camera of its own to 16:9
    # (DeadManWalking's 3440x1440 screen had bars in .004). SHAPE gives the fixture's camera manager that default and
    # records it at every tick: T on / f off, then what is on screen (b the body, c our camera, s the seat pawn).
    SHAPE = """
        pcm=pc.PlayerCameraManager
        pcm.bDefaultConstrainAspectRatio=@ON@
        function pcm:GetWorld() return world end
        function pcm:GetAddress() return self end
        local t0=tick
        shapes={}
        function tick(...)
         local r=t0(...)
         local on=pc:GetViewTarget()
         shapes[#shapes+1]=(pcm.bDefaultConstrainAspectRatio and 'T' or 'f')..(on==p and 'b' or camera and on==camera and 'c'
                           or on==car and 's' or '?')
         return r
        end
        function shapeLines()
         local n=0
         for _,e in pairs(events) do if e=='VEHICLE_VIEW_SHAPE|default_16_9' then n=n+1 end end
         return n
        end
    """

    def shaped_ride(self, tail='', on='true', view=None, client=None):
        """GS01's .005 ride (board, ride, exit, board again) with the 16:9 default, then tail."""
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_view.lua')
        savedClient = RUNTIME_SOURCE_OVERRIDE.get('vehicle_client.lua')
        if view is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = view
        if client is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = client
        try:
            ride = self.GS01_005.replace("        made=0\n", self.SHAPE.replace('@ON@', on) + "        made=0\n", 1)
            self.switched(ride + tail)
            g = self.lua.globals()
            return ' '.join(g.shapes[i] for i in range(1, self.lua.eval('#shapes') + 1)), self.lua.eval('shapeLines()')
        finally:
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_client.lua', None)
            if saved is not None:
                RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = saved
            if savedClient is not None:
                RUNTIME_SOURCE_OVERRIDE['vehicle_client.lua'] = savedClient

    # The ride ends: the vehicles stop (the match, leaving, an error) while seated or after leaving the seat, the restore
    # after a stop fails, a death on the seat, a spectator view; after a stop while seated, a hold taken again.
    SHAPE_SETTLE = "\n        for _=1,200 do if scheduled or side then tick() end end\n"
    SHAPE_ENDS = {
        'stop_then_leave': "service.stop();possess(p);pc.AcknowledgedPawn,ps.PawnPrivate=p,p",
        'leave_then_stop': "possess(p);pc.AcknowledgedPawn,ps.PawnPrivate=p,p;tick();service.stop()",
        'restore_error_after_stop': "possess(p);pc.AcknowledgedPawn,ps.PawnPrivate=p,p;tick()"
                                    ";function clock:IsGamePaused() error('paused_unreadable') end;service.stop()",
        'death_on_the_seat': "ps.r_bDead=true;spectator=object();possess(spectator);pc.AcknowledgedPawn=spectator",
        'spectator': "ps.bIsSpectator=true;spectator=object();possess(spectator);pc.AcknowledgedPawn=spectator",
        'stop_seated_then_a_hold': "service.stop()" + SHAPE_SETTLE + "testView.viewHold.take(pc,'ride',nil,false,0)",
    }
    # The Starter's hold, reachable from the test (as with_view does).
    SHAPE_CLIENT = (RUNTIME / 'vehicle_client.lua').read_text('utf-8').replace(
        " local view=env.station(world)\n", " local view=env.station(world)\n testView=view\n", 1)
    SHAPE_CLEAN = ("\n        local kept={};for _,e in ipairs(events) do if not e:find('paused_unreadable') then kept[#kept+1]=e end end"
                   ";events=kept\n")

    def shape_end(self, name, view=None):
        self.shaped_ride(self.SHAPE_ENDS[name] + self.SHAPE_SETTLE + self.SHAPE_CLEAN, view=view, client=self.SHAPE_CLIENT)
        return self.lua.eval("pcm.bDefaultConstrainAspectRatio")

    def test_guard_no_16_9_default_while_a_ride_is_on_screen(self):
        """FIX(vehicle-view-default-shape) #1642: from the boarding to the exit the default is off (the body kept on
        screen at the boarding, our camera, the seat pawn); it was on, so that is said once."""
        shapes, lines = self.shaped_ride()
        frames = shapes.split()
        self.assertEqual(frames[0], 'Tb', shapes)
        self.assertTrue(all(f[0] == 'f' for f in frames if f[1] in 'cs'), shapes)
        self.assertIn('fc', frames, shapes)
        self.assertEqual(lines, 1, shapes)

    def test_guard_the_16_9_default_comes_back_when_the_ride_ends(self):
        """FIX(vehicle-view-default-shape) #1642: however the ride ends, once nothing of ours is on screen the
        default is as it was."""
        for name in self.SHAPE_ENDS:
            with self.subTest(end=name):
                self.assertEqual(self.shape_end(name), True, name)

    def test_guard_no_16_9_default_on_a_seat_whose_chase_camera_cannot_open(self):
        """FIX(vehicle-view-default-shape) #1642: a chase camera the engine refuses leaves the seat pawn on screen
        (vehicle-view-open-fails); the default stays off while this view follows that seat."""
        for way in ('attach_refused', 'view_refused'):
            with self.subTest(way=way):
                self.assertEqual(self.refused_default(way), (False, True))

    def refused_default(self, way, view=None):
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_view.lua')
        if view is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = view
        try:
            end = self.open_refused(way, self.SHAPE.replace('@ON@', 'true'))
            return self.lua.eval("pcm.bDefaultConstrainAspectRatio"), end.target
        finally:
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
            if saved is not None:
                RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = saved

    def test_guard_a_default_that_was_off_is_not_touched(self):
        """FIX(vehicle-view-default-shape) #1642: a default already off is left alone and nothing is said."""
        shapes, lines = self.shaped_ride(self.SHAPE_ENDS['stop_then_leave'] + self.SHAPE_SETTLE, on='false')
        self.assertEqual((set(f[0] for f in shapes.split()), lines), ({'f'}, 0), shapes)

    def test_undo_proof_the_16_9_default_guards_fail_without_their_parts(self):
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf8')
        cases = (
            ("   if closed then return putBack() end\n", "", ('stop_seated_then_a_hold',)),
            ("   if not s and not owed then return putBack() end -- vehicle-view-default-shape\n",
             "   if not s and not owed then return end\n", ('stop_then_leave', 'leave_then_stop', 'restore_error_after_stop')),
            ("  keep(pc) -- vehicle-view-default-shape\n end\n", " end\n", ('death_on_the_seat', 'spectator')),
        )
        for old, new, ends in cases:
            self.assertEqual(source.count(old), 1, old)
            for end in ends:
                with self.subTest(undo=old.strip(), end=end):
                    self.assertEqual(self.shape_end(end, view=source.replace(old, new)), False, end)
        seated = ("   local seated=p and (seat and same(p,seat.pawn) and same(pc,seat.pc) or same(p,attempted)"
                  " or same(p,waitTried))\n")
        self.assertEqual(source.count(seated), 1)
        self.assertEqual(self.refused_default('attach_refused', source.replace(seated, "   local seated=false\n")),
                         (True, True))
        off = "  m.bDefaultConstrainAspectRatio=false\n"
        self.assertEqual(source.count(off), 1)
        shapes, _ = self.shaped_ride(view=source.replace(off, ""))
        self.assertFalse(all(f[0] == 'f' for f in shapes.split() if f[1] in 'cs'), shapes)

    def test_guard_a_chase_camera_that_fails_to_open_leaves_the_view_to_the_engine(self):
        """FIX(vehicle-view-open-fails) #1642: an attach or view target the engine refuses ends the boarding's hold: the
        camera goes, the seat pawn is the view and the engine's own switch is back; the body is never kept on screen."""
        for way in ('attach_refused', 'view_refused'):
            with self.subTest(way=way):
                end = self.open_refused(way)
                self.assertEqual((end.dead, end.target, end.auto, end.errors), (True, True, True, 1), way)

    def test_undo_proof_the_open_guards_fail_without_their_fixes(self):
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf8')
        undo = (
            # No hold given back when the camera fails to open: the body stays on screen.
            ("  if h and (h.why=='board' or h.why=='ride') then give(pc,p) end -- vehicle-view-open-fails\n", "",
             'test_guard_a_chase_camera_that_fails_to_open_leaves_the_view_to_the_engine'),
        )
        for old, new, guard in undo:
            self.assertEqual(source.count(old), 1, old)
            with self.subTest(guard=guard):
                RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = source.replace(old, new)
                try:
                    result = unittest.TestResult()
                    VehicleClientTests(guard).run(result)
                finally:
                    RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
                self.assertTrue(result.failures or result.errors, guard + ' passed without: ' + old)

    def test_undo_proof_the_engine_fakes_refuse_the_04_line(self):
        """FIX(vehicle-camera-fov-84) #1642: the .004 call form (assert's message passed on) fails the field-of-view
        guard on the strict engine fakes, for every seat, with the engine's own words; the old lenient fake let it
        pass."""
        view = (RUNTIME / 'vehicle_view.lua').read_text('utf8')
        line = "SetFieldOfView(84) -- vehicle-camera-fov-84"
        self.assertEqual(view.count(line), 1)
        old = view.replace(line, "SetFieldOfView(assert(tonumber(84),'no_chase_fov'))")
        said = []
        def errors(test, lua):
            said.extend(line for line in lua.globals().events.values() if line.startswith('VEHICLE_VIEW_ERROR|'))
        with unittest.mock.patch.object(VehicleClientTests, 'assert_healthy', errors):
            wrong = self.seat_fov(view=old)
            self.doCleanups()
        self.assertEqual(len(wrong), 5, wrong)
        self.assertTrue(all('no ride camera' in w for w in wrong), wrong)
        self.assertTrue(said and all('UFunction expected 1 parameters, received 2' in line for line in said), said)
        lenient = FIXTURE.replace(" engine(c.CameraComponent,{SetFieldOfView=1})\n", "")
        self.assertNotEqual(lenient, FIXTURE)
        with unittest.mock.patch(__name__ + '.FIXTURE', lenient):
            self.assertEqual(self.seat_fov(view=old), [])

    def test_guard_no_engine_call_takes_several_values_as_its_last_argument(self):
        """#1642: Lua passes every value of a call in the last place, and the engine refuses a call with one value too
        many. No engine call (a method named as UE names them) in the Starter's Lua ends with assert(), pcall(),
        select(), unpack() or a string search or replace, each of which can give more than one value."""
        found, read = [], set()
        for folder in ('runtime-fixes', 'lua'):
            for path in sorted((RUNTIME.parent / folder).glob('*.lua')):
                read.add(path.name)
                found += engine_calls_with_several_values(path.read_text('utf8'), path.name)
        self.assertTrue({'vehicle_view.lua', 'vehicle_client.lua', 'client.lua'} <= read, sorted(read))
        self.assertEqual(found, [])

    def test_undo_proof_the_several_values_guard_finds_the_04_line(self):
        line = "  camera.CameraComponent:SetFieldOfView(assert(tonumber(boom.fov),'no_chase_fov')) -- vehicle-camera-fov\n"
        self.assertEqual(len(engine_calls_with_several_values(line, 'old')), 1)
        for fine in ("  camera.CameraComponent:SetFieldOfView(fov)\n", "  local v=x:GetAddress();assert(v,'a:b')\n",
                     "  pc:SetViewTargetWithBlend(camera,0,0,0,false)\n", "  env.report('a'..x:gsub('%c',''))\n"):
            self.assertEqual(engine_calls_with_several_values(fine, 'fine'), [], fine)

    def ride_shape(self, view=None):
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_view.lua')
        if view is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = view
        try:
            for role in self.TA_SEATS:
                run = self.start(WEAPON_FIXTURE)
                run(f"""
                    mount(13,'{role}',false)
                    assert(camera and not camera.dead,'{role} no ride camera')
                    assert(camera.CameraComponent.bConstrainAspectRatio==false,'{role} ride camera held to 16:9')
                    service.stop()
                """)
        finally:
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
            if saved is not None:
                RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = saved

    def test_guard_ride_shape_survives_target_activation(self):
        # #891: model the camera component returning to its default when activated.
        for state in ('reset', 'refused_once', 'normal'):
            with self.subTest(state=state):
                run = self.start(WEAPON_FIXTURE)
                run(f"""
                    local spawn,activate=world.SpawnActor,pc.SetViewTargetWithBlend
                    local count,constrained=0,true
                    function world:SpawnActor(cls,...)
                     local c=spawn(self,cls,...)
                     local component=c.CameraComponent
                     c.CameraComponent=setmetatable({{}},{{
                      __index=function(_,k)
                       if k=='bConstrainAspectRatio' then return constrained end
                       return component[k]
                      end,
                      __newindex=function(_,k,v)
                       if k~='bConstrainAspectRatio' then component[k]=v;return end
                       count=count+1
                       if '{state}'=='refused_once' and count==1 then error('not ready') end
                       constrained=v
                      end
                     }})
                     return c
                    end
                    function pc:SetViewTargetWithBlend(target,...)
                     activate(self,target,...)
                     if '{state}'=='reset' and target==camera then constrained=true end
                    end
                    mount(13,'grav_cycle',false)
                    assert(not constrained and camera.CameraComponent.fov==84 and pc.target==camera)
                    tick();tick();assert(count==('{state}'=='normal' and 1 or 2))
                    for _,line in ipairs(events) do assert(line~='VEHICLE_VIEW_SHAPE|kept_16_9') end
                    service.stop()
                """)

    def test_guard_a_ride_keeps_the_screens_own_shape(self):
        """FIX(vehicle-camera-screen-shape) T3FrontEndClient#891: no 16:9 bars on a wider screen while riding."""
        self.ride_shape()

    def test_undo_proof_the_screen_shape_guard_fails_without_its_fix(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf8')
        fix = "   camera.CameraComponent.bConstrainAspectRatio=false\n"
        self.assertEqual(source.count(fix), 1)
        with self.assertRaisesRegex(LuaError, 'held to 16:9'):
            self.ride_shape(source.replace(fix, ''))

    REFUSED_CAMERA = """
            local spawn=world.SpawnActor
            function world:SpawnActor(cls,...)
             local c=spawn(self,cls,...)
             local inner=c.CameraComponent
             local function refuse(k) if k=='bConstrainAspectRatio' then error('no such property') end end
             c.CameraComponent=setmetatable({},{__index=function(_,k) refuse(k);return inner[k] end,
                                                __newindex=function(_,k,v) refuse(k);inner[k]=v end})
             return c
            end
    """

    def refused_shape(self, view=None):
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_view.lua')
        if view is not None:
            RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = view
        try:
            run = self.start(WEAPON_FIXTURE + self.REFUSED_CAMERA)
            run("""
                local function said()
                 local n=0
                 for _,line in ipairs(events) do if line=='VEHICLE_VIEW_SHAPE|kept_16_9' then n=n+1 end end
                 return n
                end
                mount(13,'grav_cycle',false)
                assert(camera and not camera.dead and pc:GetViewTarget()==camera,'the ride view was lost')
                assert(said()==1,'the kept 16:9 picture is not reported once')
                -- A second ride in the same match: the view again, and no second line.
                possess(p);tick();tick()
                mount(14,'grav_cycle',false)
                assert(camera and not camera.dead and pc:GetViewTarget()==camera,'the ride view was lost')
                assert(said()==1,'the kept 16:9 picture is not reported once a match')
                service.stop()
            """)
        finally:
            RUNTIME_SOURCE_OVERRIDE.pop('vehicle_view.lua', None)
            if saved is not None:
                RUNTIME_SOURCE_OVERRIDE['vehicle_view.lua'] = saved

    def test_guard_a_camera_that_refuses_the_shape_keeps_the_ride_view(self):
        """vehicle-camera-screen-shape: a failed aspect write or read-back costs the bars only (Bots, #892 review)."""
        self.refused_shape()

    def test_guard_the_shape_warning_survives_a_service_restart_in_the_same_match(self):
        """FIX(vehicle-camera-screen-shape) #896: two rides and a restart still share one report."""
        source = (RUNTIME.parent / 'lua' / 'client.lua').read_text('utf-8')
        start = source.index(' local vehicleReportState\n')
        owner = source[start:source.index(' local vehiclePads,', start)]
        self.assertIn('report=vehicle_report_for(gs:GetAddress(),key),', source)
        run = self.start(WEAPON_FIXTURE + self.REFUSED_CAMERA + owner + """
            function startMatchService(match)
             env.gs=match
             env.report=vehicle_report_for(match:GetAddress(),tostring(world:GetAddress()))
             return modules.runtime(env)
            end
            env.report=vehicle_report_for(gs:GetAddress(),tostring(world:GetAddress()))
        """)
        run("""
            local function countWarnings()
             local n=0
             for _,line in ipairs(events) do if line=='VEHICLE_VIEW_SHAPE|kept_16_9' then n=n+1 end end
             return n
            end
            local function board(id)
             mount(id,'grav_cycle',false)
             assert(camera and not camera.dead and pc:GetViewTarget()==camera,'the ride view was lost')
             possess(p);tick();tick()
            end
            local function restart(match)
             service.stop()
             scheduled,side=nil,nil
             service=startMatchService(match)
            end
            board(13);board(14)
            assert(countWarnings()==1,'two rides warned twice')
            restart(gs);board(15)
            assert(countWarnings()==1,'a runtime restart warned again in the same match')
            local nextMatch=object()
            for name,value in pairs(gs) do nextMatch[name]=value end
            restart(nextMatch);board(16)
            assert(countWarnings()==2,'a fresh match needed its own warning')
            service.stop()
        """)

    def test_undo_proof_the_refused_shape_guard_fails_with_a_fatal_shape(self):
        from lupa.lua54 import LuaError
        source = (RUNTIME / 'vehicle_view.lua').read_text('utf8')
        guarded = ("  local shaped,free=pcall(function()\n"
                   "   return camera.CameraComponent.bConstrainAspectRatio==false or freeShape()\n"
                   "  end)\n"
                   "  if not (shaped and free) and not shapeSaid then shapeSaid=true;env.report('VEHICLE_VIEW_SHAPE|kept_16_9') end\n")
        fatal = ("  camera.CameraComponent.bConstrainAspectRatio=false\n"
                 "  assert(camera.CameraComponent.bConstrainAspectRatio==false,'chase_camera_shape')\n")
        self.assertEqual(source.count(guarded), 1)
        with self.assertRaisesRegex(LuaError, 'ride view was lost|not reported'):
            self.refused_shape(source.replace(guarded, fatal))
        errors = [line for line in self.lua.globals().events.values() if line.startswith('VEHICLE_VIEW_ERROR|')]
        self.assertTrue(errors and 'no such property' in errors[0], 'lost for another reason')
        self._cleanups.clear()  # the expected VEHICLE_VIEW_ERROR would fail the health check
        once = " and not shapeSaid then shapeSaid=true;env.report("
        self.assertEqual(source.count(once), 1)
        with self.assertRaisesRegex(LuaError, 'not reported once a match'):
            self.refused_shape(source.replace(once, " then env.report("))
        self._cleanups.clear()

    def test_missing_camera_probe_and_reentrant_view_change_leave_controls_available(self):
        for fault in ('missing', 'reentrant'):
            with self.subTest(fault=fault):
                run = self.start(WEAPON_FIXTURE + CAMERA_FIXTURE)
                run("""
                    mount(13,'scout_flier',false);tick()
                """)
                run("fault='" + fault + "'")
                run("""
                    wallAt=400
                    initial=camera.RootComponent.loc
                    tick({W=true});tick({W=true})
                    assert(visible[13].pawn.input.X>0 and camera.RootComponent.loc==initial)
                    if fault=='reentrant' then
                     assert(pc.target==external and camera.dead)
                     tick(held);assert(#actions==0)
                    else
                     assert(camera and not camera.dead and pc.target==camera)
                     fault=nil;tick()
                     assert(camera.RootComponent.loc.X-env.boomFor.scout_flier.pivot.X>=-400)
                    end
                    service.stop()
                """)

    def test_menu_pause_and_lost_input_disarm_until_release(self):
        for flag in ('clock.paused', 'pc.bShowMouseCursor', 'pc.ignoreMove', 'pc.ignoreLook'):
            with self.subTest(flag=flag):
                run = self.start(WEAPON_FIXTURE)
                run(f"""
                    mount(13,'grav_cycle');tick()
                    {flag}=true;tick(held)
                    {flag}=false;tick(held);assert(#actions==0)
                    tick();tick(held)
                """)
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|fire|13'])

    def test_watching_or_losing_active_seat_disables_fire(self):
        for state in ('env.player=false', 'ps.r_bDead=true', 'ps.bIsSpectator=true',
                      'ps.bOnlySpectator=true', 'pc.target=object()', 'pc.AcknowledgedPawn=p',
                      'pc.PlayerState=nil', 'visible[4].team=1', 'pc.remote=true'):
            with self.subTest(state=state):
                run = self.start(WEAPON_FIXTURE)
                run(f"mount(4,'scout_flier');tick();{state};tick(held);tick();tick(held)")
                self.assertEqual(self.actions(), [])

    def test_fire_refusal_is_private_temporary_and_for_the_current_ride(self):
        for role, passenger in (('scout_flier', False), ('grav_cycle', False), ('assault_tank', True)):
            with self.subTest(role=role):
                run = self.start(WEAPON_FIXTURE)
                run(f"mount(42,'{role}',{str(passenger).lower()});tick()")
                run("""
                    service.stationReply(object(),'fire|42|muzzle_blocked')
                    service.stationReply(pc,'fire|41|muzzle_blocked')
                    service.stationReply(pc,'fire|42|untrusted')
                    tick();assert(not label.text:find('Muzzle blocked') and not label.text:find('untrusted'))
                    service.stationReply(pc,'fire|42|muzzle_blocked')
                    tick();assert(label.text:find('Muzzle blocked'))
                    tick({},1.5);assert(not label.text:find('Muzzle blocked'))
                    service.stationReply(pc,'fire|42|no_mounts')
                    tick();assert(label.text:find('Vehicle weapon unavailable'))
                    mount(43,'scout_flier');tick();assert(not label.text:find('weapon unavailable'))
                """)

    def test_fire_requires_full_pack_digest_and_unique_vehicle_pack(self):
        for change in ('env.rows.packs=nil', 'env.rows.packs[3]=env.rows.packs[2]',
                       "env.rows.packs[2].sha256='046ff924'..string.rep('0',56)"):
            with self.subTest(change=change):
                run = self.start(WEAPON_FIXTURE + change)
                run("""
                    mount(5,'scout_flier');tick();tick({LeftMouseButton=true,W=true})
                    assert(label.text:find('Vehicle weapon unavailable'))
                    assert(pc.Pawn.input and not label.text:find('LMB fire'))
                    service.shot(pc,'5|1|0|0|0|100|100|100');assert(not shots)
                """)
                self.assertEqual(self.actions(), [])

    def test_shot_effect_receipt_only_reaches_local_viewer_and_stops_with_service(self):
        run = self.start(WEAPON_FIXTURE + 'env.player=false')
        run("""
            tick();assert(lastFrame==now)
            local message='1|1|0|0|1|3|5|8'
            service.shot(object(),message);service.shot(pc,string.rep('1',105))
            service.shot(pc,nil);service.shot(pc,'');assert(not shots)
            service.shot(pc,message);assert(shots==1 and lastShot==message and shotTime==now)
            service.stop();service.shot(pc,message);assert(shots==1 and shotClosed)
        """)
        self.assertEqual(self.actions(), [])

    def test_shrike_rear_engines_move_only_after_readback_and_return_to_rest(self):
        run = self.start(NOZZLE_FIXTURE)
        run("""
            assert(pose and not pose.visible and source.visible and pose.collision==0)
            tick();assert(not pose.visible and source.visible)
            tick();assert(not pose.visible and source.visible)
            tick();assert(pose.visible and not source.visible and visible[4].actor.RootComponent==source)
            assert(ready()==1 and changes==4)
            local driver=srv
            vertical=5200
            for i=1,12 do tick() end
            near(angle('L_rearEngine'),16);near(angle('R_rearEngine'),16)
            vertical=-2900
            for i=1,10 do tick() end
            near(angle('L_rearEngine'),-16);near(angle('R_rearEngine'),-16)
            vertical=0
            for i=1,10 do tick() end
            near(angle('L_rearEngine'),0);near(angle('R_rearEngine'),0)
            assert(not driver.input and pc.Pawn==p and #actions==0)
            local seen=changes;tick();tick();assert(seen==changes)
            visible[4]=nil;tick()
            assert(pose.dead and source.visible and not pose.visible)
        """)

    def test_shrike_keeps_original_on_bad_pose_missing_api_or_readback_failure(self):
        for state in ('badRef', 'missingBone', 'wrongMesh', 'noSetter', 'ignored', 'stuck', 'noClass'):
            with self.subTest(failure=state):
                run = self.start(NOZZLE_FIXTURE + state + '=true')
                run("""
                    for i=1,12 do tick() end
                    assert(ready()==0 and source.visible and (not pose or pose.dead))
                    assert(#actions==0 and created<=1 and not srv.input)
                    local failures=0
                    for _,msg in ipairs(events) do
                     if msg:match('^VEHICLE_NOZZLES_STATIC|id=4|') then failures=failures+1 end
                    end
                    assert(failures==1)
                """)

    def test_beowulf_upper_pivot_orbits_while_gunner_holds_heading(self):
        geometry = (RUNTIME / 'asset_pack_shapes.lua').read_text(encoding='utf8')
        run = self.start("tank=true\n" + NOZZLE_FIXTURE + """
            local shape=(function()
        """ + geometry + """
            end)()
            env.shapes.rotate,env.shapes.rotator_quat,env.shapes.quat_mul=shape.rotate,shape.rotator_quat,shape.quat_mul
            possess(srv)
        """)
        run("""
            service.spawned(pc,'aim|4|9000|1500|0|0','t3vehicleposev1')
            for i=1,6 do tick({},.05) end
            assert(pose and pose.visible and not source.visible and pose.collision==0)
            local bones=pose.values
            near(bones.turretTopPivot.Translation.X,30)
            near(bones.turretTopPivot.Translation.Y,-113)
            near(bones.turretTopRotate.Rotation.W,1)
            near(bones.turretRotate.Rotation.Z,math.sin(math.rad(45)))
            near(bones.turretAim.Rotation.X,math.sin(math.rad(7.5))*math.cos(math.rad(45)))
            tick({},1.1)
            assert(source.visible and pose.dead and pc.Pawn==srv)
        """)

    def test_shrike_delayed_motion_recovers_and_persistent_failure_restores_original(self):
        run = self.start(NOZZLE_FIXTURE + 'possess(srv)')
        run("""
            for i=1,3 do tick({},.05) end
            assert(ready()==1 and pose.visible)
            vertical=5000;tick({},.05)
            local good=pose.values;pose.values={}
            local before=changes
            tick({},.05);tick({},.05)
            assert(pose.visible and not source.visible and changes==before)
            pose.values=good;tick({},.05)
            assert(changes>before and pose.visible)
            ignored=true;vertical=-5000
            for i=1,18 do tick({W=true},.05) end
            assert(source.visible and pose.dead and created==1 and srv.input and pc.Pawn==srv)
        """)

    def test_nozzle_fault_preserves_pilot_control_and_removes_only_its_visual(self):
        run = self.start(NOZZLE_FIXTURE + 'possess(srv)')
        run("""
            tick();tick();tick()
            assert(ready()==1 and pose.visible)
            pose.SetBoneTransformByName=nil;vertical=500
            tick({W=true})
            assert(pose.dead and source.visible and srv.input and pc.Pawn==srv)
            assert(not srv.dead and not visible[4].actor.dead and not source.dead)
            tick({W=true})
            assert(srv.input and delay==1 and created==1)
        """)

    def test_spectator_sees_remote_thrust_and_shutdown_restores_source_without_seat(self):
        run = self.start(NOZZLE_FIXTURE + 'env.player=false;visible[4].team=1')
        run("""
            tick();tick();tick();vertical=2500
            tick({W=true,F7=true})
            assert(angle('L_rearEngine')>1 and pose.visible)
            assert(not camera and not srv.input and #actions==0)
            service.stop()
            assert(pose.dead and not pose.visible and source.visible)
        """)

    # FIX(vehicle-nozzles-local-visual) T3BackEndServer#944: this player's own model is spawned here (authority, not
    # replicated, no collision) and its row carries the fleet's pilotPose, as vehicle_fleet.lua localPilot gives it.
    LOCAL_SHRIKE = NOZZLE_FIXTURE + """
        a.authority,a.bReplicates=true,false
        function a:GetActorEnableCollision() return false end
        visible[4].pilotPose=function() end
    """

    # Every copy the module adds, and how many Shrikes show: the source mesh and each live copy that is visible.
    ONE_COPY = LOCAL_SHRIKE + """
        copies={}
        local add=a.AddComponentByClass
        function a:AddComponentByClass(...) local q=add(self,...);copies[#copies+1]=q;return q end
        function one(when)
         local shown=source.visible and 1 or 0
         for _,q in ipairs(copies) do if q.visible and not q.dead then shown=shown+1 end end
         assert(shown==1,'Shrikes shown '..when..': '..shown)
        end
        firstRow=visible[4]
        function again()
         local row={}
         for k,v in pairs(firstRow) do row[k]=v end
         visible[4]=row
        end
    """

    OBSERVED_SHRIKE = NOZZLE_FIXTURE + """
        shrikeActor=a
        visible[4]=nil
        a.authority,a.bReplicates=true,false
        function a:GetActorEnableCollision() return false end
    """

    def nozzles_undone(self, old, new):
        """Load vehicle_nozzles.lua with one change undone, for this test only."""
        source = (RUNTIME / 'vehicle_nozzles.lua').read_text('utf-8')
        self.assertEqual(source.count(old), 1, old)
        saved = RUNTIME_SOURCE_OVERRIDE.get('vehicle_nozzles.lua')
        RUNTIME_SOURCE_OVERRIDE['vehicle_nozzles.lua'] = source.replace(old, new)

        def restore():
            if saved is None:
                RUNTIME_SOURCE_OVERRIDE.pop('vehicle_nozzles.lua', None)
            else:
                RUNTIME_SOURCE_OVERRIDE['vehicle_nozzles.lua'] = saved
        self.addCleanup(restore)

    OWN_SHRIKE_MOVES = """
            for i=1,3 do tick() end
            assert(ready()==1,'own local shrike never ready')
            assert(pose.visible and not source.visible)
            vertical=5200
            for i=1,12 do tick() end
            near(angle('L_rearEngine'),16);near(angle('R_rearEngine'),16)
            visible[4]=nil;tick()
            assert(pose.dead and source.visible and not pose.visible)
    """

    def test_guard_own_local_shrike_moves_its_rear_engines(self):
        """FIX(vehicle-nozzles-local-visual) T3BackEndServer#944: (a) the Shrike this player flies is its local
        model."""
        self.start(self.LOCAL_SHRIKE)(self.OWN_SHRIKE_MOVES)

    def test_undo_proof_a_tank_only_local_model_fails_the_own_shrike_guard(self):
        from lupa.lua54 import LuaError
        self.nozzles_undone("return not a:HasAuthority() or (a.bReplicates==false",
                            "return not a:HasAuthority() or (row.role=='assault_tank' and a.bReplicates==false")
        with self.assertRaisesRegex(LuaError, 'own local shrike never ready'):
            self.start(self.LOCAL_SHRIKE)(self.OWN_SHRIKE_MOVES)

    OBSERVED_SHRIKE_MOVES = """
            env.fleet.observer=function(role,id)
             assert(role=='scout_flier' and id==4)
             return {observer=function() return shrikeActor end,release=function() end}
            end
            local z=300
            local function send() service.spawned(pc,'4|scout_flier|2|100|200|'..z..'|0|-90|0','t3vehicleposev1') end
            for i=1,5 do send();tick() end
            assert(ready()==1,'observed shrike never ready')
            assert(pose.visible and not source.visible)
            for i=1,12 do z=z+1040;send();tick() end
            near(angle('L_rearEngine'),16);near(angle('R_rearEngine'),16)
            for i=1,10 do send();tick() end
            near(angle('L_rearEngine'),0);near(angle('R_rearEngine'),0)
            service.stop()
            assert(pose.dead and source.visible and not pose.visible)
    """

    def test_guard_observed_shrike_moves_by_its_drawn_climb(self):
        """FIX(vehicle-nozzles-local-visual) T3BackEndServer#944: (b) a Shrike drawn from the host's poses has no hull
        here; its rear engines follow the climb of its drawn place."""
        self.start(self.OBSERVED_SHRIKE)(self.OBSERVED_SHRIKE_MOVES)

    def test_undo_proof_tank_only_pose_rows_fail_the_observed_shrike_guard(self):
        from lupa.lua54 import LuaError
        self.nozzles_undone("   if row.actor and not view.replica(id) then visit(row,now,aims) end",
                            "   if row.role=='assault_tank' and row.actor and not view.replica(id) then "
                            "visit(row,now,aims) end")
        with self.assertRaisesRegex(LuaError, 'observed shrike never ready'):
            self.start(self.OBSERVED_SHRIKE)(self.OBSERVED_SHRIKE_MOVES)

    # (setup, the reason said for vehicle 4 after 3 s, or None when nothing may be said)
    SKIPS = (("tank=true\n" + NOZZLE_FIXTURE, 'no_aim'),
             ("tank=true\n" + NOZZLE_FIXTURE + "srv.PlayerState=nil", None),
             (NOZZLE_FIXTURE + "source.visible=false", 'hidden'),
             (NOZZLE_FIXTURE + "a.authority=true", 'not_admitted'))

    SKIP_SAID = """
            function said(reason)
             local n=0
             for _,m in ipairs(events) do
              local mine=m:find('^VEHICLE_NOZZLES_SKIP|id=4|')
              if mine and (not reason or m=='VEHICLE_NOZZLES_SKIP|id=4|'..reason) then n=n+1 end
             end
             return n
            end
            for i=1,10 do tick() end
            assert(said(nil)==0,'said within 3 s: '..said(nil))
            for i=1,20 do tick() end
            if REASON then
             assert(said(REASON)==1,'not said once after 3 s: '..said(REASON))
            end
            assert(said(nil)==(REASON and 1 or 0),'other lines: '..said(nil))
    """

    def check_skips(self):
        # No subTest here: an undo proof needs the first failure raised to it.
        for setup, reason in self.SKIPS:
            self.start(setup)(self.SKIP_SAID.replace('REASON', repr(reason) if reason else 'nil'))

    def test_guard_a_crewed_vehicle_that_stays_still_says_why_once(self):
        """FIX(vehicle-nozzles-local-visual) T3BackEndServer#944: (c) each lasting reason, once per row; an empty tank
        and the first 2 s write nothing."""
        self.check_skips()

    def test_undo_proof_a_silent_or_early_skip_fails_the_guard(self):
        from lupa.lua54 import LuaError
        for old, new, says in (
                ("then skip(row,now,'no_aim') return end", "then return end", 'not said once after 3 s: 0'),
                ("    if why then skip(row,now,why) return end", "    if why then return end",
                 'not said once after 3 s: 0'),
                ("local SKIP_AFTER,SKIP_CAP=3,32", "local SKIP_AFTER,SKIP_CAP=0,32", 'said within 3 s: 1')):
            with self.subTest(undo=old):
                self.nozzles_undone(old, new)
                with self.assertRaisesRegex(LuaError, says):
                    self.check_skips()

    ONE_COPY_RIDES = """
            for i=1,4 do tick();one('while the copy comes up') end
            assert(ready()==1 and copies[1].visible,'the copy never came up')
            visible[4]=nil;tick();one('after the exit')
            again();for i=1,4 do tick();one('on re-entry') end
            assert(ready()==2,'the re-entry never moved')
            source:SetVisibility(true,false);tick();one('after the source was shown elsewhere')
            again();for i=1,4 do tick();one('on another re-entry') end
            assert(ready()==3,'the second re-entry never moved')
            wrongMesh=true;tick();one('after the model was replaced')
    """

    def test_guard_exactly_one_shrike_shows_in_every_ride_state(self):
        """FIX(vehicle-nozzles-local-visual) T3BackEndServer#944: the source mesh or the moving copy, never both and
        never neither: coming up, exit, re-entry, a source shown elsewhere, a replaced model."""
        self.start(self.ONE_COPY)(self.ONE_COPY_RIDES)

    def test_undo_proof_two_or_no_shrikes_fail_the_one_copy_guard(self):
        from lupa.lua54 import LuaError
        for old, new, says in (
                ("   assert(not c:IsVisible(),'source_shown')\n", "", 'shown elsewhere: 2'),
                ("then t.source:SetVisibility(true,false) end",
                 "and same(t.source:GetSkeletalMeshAsset(),t.mesh) then t.source:SetVisibility(true,false) end",
                 'model was replaced: 0')):
            with self.subTest(undo=old):
                self.nozzles_undone(old, new)
                with self.assertRaisesRegex(LuaError, says):
                    self.start(self.ONE_COPY)(self.ONE_COPY_RIDES)

    def start_with_spawn_effect(self):
        run = self.start()
        run("""
            local library,source,asset=object(),object(),object()
            function source:GetOwner()return p end
            function source:GetClass()return {GetFullName=function() return 'Class /Script/Niagara.NiagaraComponent' end} end
            function source:GetAsset()return asset end
            function asset:GetClass()return {GetFullName=function() return 'Class /Script/Niagara.NiagaraSystem' end} end
            p.JetpackNiagaraStart=source
            local find=StaticFindObject
            spawns,stops=0,0
            function StaticFindObject(path)
             if path=='/Script/Niagara.Default__NiagaraFunctionLibrary' then return library end
             return find(path)
            end
            function library:SpawnSystemAtLocation(w,fx,pos,r,scale,destroy,start,pool,cull)
             assert(w==world and fx==asset and pos.X==100 and r.Yaw==0 and scale.Z==1)
             assert(destroy and start and pool==0 and cull)
             spawns=spawns+1
             local c=object()
             function c:Deactivate()stops=stops+1 end
             return c
            end
        """)
        return run

    def test_spawn_effect_waits_for_matching_replica_expires_and_never_uses_the_source_component(self):
        self.start_with_spawn_effect()("""
            vehicle(1,'scout_flier');tick()
            service.spawned(object(),'1')
            service.spawned(pc,'01');service.spawned(pc,'1|asset')
            service.spawned(pc,'2');tick();assert(spawns==0)
            vehicle(2,'grav_cycle');tick();assert(spawns==1)
            service.spawned(pc,'2');tick();assert(spawns==1)
            service.spawned(pc,'3');tick({},1.3)
            vehicle(3,'scout_flier');tick()
            assert(spawns==1 and stops==1)
            service.spawned(pc,'1');tick()
            assert(spawns==2 and stops==1)
            service.stop();assert(stops==2)
        """)

    def test_wreck_clears_an_active_spawn_effect_without_stopping_another_vehicle(self):
        self.start_with_spawn_effect()("""
            vehicle(1,'scout_flier');vehicle(2,'grav_cycle')
            service.spawned(pc,'1');service.spawned(pc,'2');tick()
            assert(spawns==2 and stops==0)
            service.wreck(pc,'1');tick()
            assert(stops==1 and visible[1] and visible[2])
            service.wreck(pc,'1');tick()
            assert(stops==1 and spawns==2)
            service.stop();assert(stops==2)
        """)

    def start_pads(self, extra=''):
        return self.start("""
            env.player=false;ps.bOnlySpectator=true
            local find,cls=StaticFindObject,object()
            cls.name='Class /Script/Engine.PointLightComponent'
            function StaticFindObject(path)
             if path=='/Script/Engine.PointLightComponent' then return cls end
             return find(path)
            end
            local function pad()
             local a=object()
             a.bReplicates=false
             function a:AddComponentByClass(kind,manual,tr,defer)
              assert(kind==cls and manual and not defer)
              local c=object()
              function c:SetLightColor(value,srgb) self.tint=value;assert(not srgb) end
              function c:SetCastShadows(enable) assert(not enable) end
              function c:SetMobility(m) assert(m==2) end
              function c:SetAttenuationRadius(r) self.radius=r end
              function c:K2_SetWorldLocation(p,sweep,_,teleport) self.pos=p;assert(not sweep and teleport) end
              function c:SetIntensity(v) self.power=v end
              function c:K2_DestroyComponent(owner) assert(owner==a);self.dead=true end
              table.insert(a,c);return c
             end
             return a
            end
            west,east=pad(),pad()
            env.pads={a=west,b=east}
            for _,place in ipairs(env.actors) do
             if place.role=='vehicle_pad' then
              place.source_transform={position={500,-260,100},rotation={W=1},scale=place.team}
             end
            end
            env.shapes.rotate=function(rot,vec) assert(rot.W==1);return vec end
        """ + extra)

    def test_the_pad_spin_belongs_to_the_animation_player_not_the_lamps(self):
        # vehicle-scenery-animation (#638): one owner for BaseRotate; vehicle_lights only lights the pad.
        lights = (RUNTIME / 'vehicle_lights.lua').read_text(encoding='utf-8')
        for word in ('PoseableMeshComponent', 'SetBoneTransformByName', 'padMeshes', 'BaseRotate', 'SetVisibility'):
            self.assertNotIn(word, lights)
        run = self.start_pads("env.padMeshes={a=object()}")
        run("""
            service.pad(pc,'a|+1');tick({},.05);tick({},.5)
            assert(#west==2 and west[1].power>0 and not table.concat(events):find('LIGHTS_UNAVAILABLE'))
            service.stop();assert(west[1].dead and west[2].dead)
        """)

    def test_pad_cancellation_is_scoped_to_one_order_and_linked_pad(self):
        run = self.start_pads()
        run("""
            for _,bad in ipairs({'a|+0','a|+02','a|-0','a|+123456789','a|+1.2','a| +1',
                                'west|+1','a|+1|b','a|+1x','a||+1'}) do service.pad(pc,bad) end
            tick();assert(#west==0 and #east==0)
            service.pad(pc,'a|+1');service.pad(pc,'b|+2');tick()
            assert(#west==2 and #east==2)
            service.pad(object(),'a|-1');tick();assert(not west[1].dead)
            service.pad(pc,'a|-1');tick()
            assert(west[1].dead and west[2].dead and not east[1].dead)
            service.pad(pc,'a|+1');service.pad(pc,'a');tick();assert(#west==2)
            service.pad(pc,'a|-4');service.pad(pc,'a|+4');tick();assert(#west==2)
            service.pad(pc,'a|+6');tick();assert(#west==4)
            service.pad(pc,'a|-4');service.pad(pc,'a|+6');tick()
            assert(not west[4].dead and #west==4)
            service.pad(pc,'a|+8');tick()
            assert(west[4].dead and #west==6 and not east[2].dead)
            tick({},3);service.pad(pc,'a|+8');tick()
            assert(#west==6 and west[6].dead and east[2].dead)
        """)

    def test_deploy_lights_follow_local_pad_transform_across_teams_and_expire(self):
        run = self.start_pads()
        run("""
            service.pad(object(),'a');service.pad(pc,'west');service.pad(pc,'a|b');tick()
            assert(#west==0 and #east==0)
            service.pad(pc,'a');service.pad(pc,'b');tick()
            local x=west[1].pos.X
            assert(#west==2 and #east==2 and west[1].tint.B==1 and east[1].tint.R==1)
            assert(math.abs(x+west[2].pos.X-1000)<.001 and east[1].radius==2*west[1].radius)
            assert(west[1].power>0)
            service.pad(pc,'a');tick({},1.8)
            assert(west[1].pos.X~=x and #west==2)
            tick({},.55)
            assert(west[1].dead and west[2].dead and east[1].dead and east[2].dead)
            west.bReplicates=true;service.pad(pc,'a');service.pad(pc,'b');tick()
            assert(#west==2 and #east==4 and not east[4].dead)
            service.stop();assert(east[3].dead and east[4].dead)
        """)

    def test_grav_cycle_shape_only_on_live_matching_replica_including_spectators(self):
        run = self.start("env.player=false;ps.bOnlySpectator=true;vehicle(17,'grav_cycle');vehicle(18,'assault_tank')")
        run("""
            local c=visible[17].actor.RootComponent
            local count,morphs=0,{}
            function c:SetMorphTarget(name,n,remove)
             assert(remove and n>=0 and n<=1)
             count=count+1;morphs[name]=n
            end
            function c:GetMorphTarget(name) return morphs[name] end
            local data='17|3|30|10|0|100'
            service.shape(object(),data)
            pc.remote=true;service.shape(pc,data);pc.remote=false
            for _,bad in ipairs({'17|0|30|10|0|100','17|1|30|10|0|101','17|1|30|10|0|00',
                                 '18|1|30|10|0|100','19|1|30|10|0|100',data..'|0'}) do
             service.shape(pc,bad)
            end
            assert(not visible[18].shapeFailed and count==0)
            service.shape(pc,data)
            assert(count==4 and morphs.SKL_VEH_GravCycle_Front==.30 and morphs.SKL_VEH_GravCycle_Back==.1)
            assert(morphs.SKL_VEH_GravCycle_Left==0 and morphs.SKL_VEH_GravCycle_Right==1)
            service.shape(pc,data)
            service.shape(pc,'17|3|0|0|0|0')
            service.shape(pc,'17|1|0|0|0|0')
            assert(count==4 and not camera and #actions==0)
            visible[17]=nil
            service.shape(pc,'17|4|0|0|0|0')
            assert(count==4)
            tick();service.stop()
            service.shape(pc,data);assert(count==4)
        """)

    def test_missing_morph_api_does_not_disable_driver(self):
        run = self.start("possess(vehicle(42,'grav_cycle'))")
        run("""
            service.shape(pc,'42|1|20|30|40|10')
            assert(visible[42].shapeFailed)
            tick({W=true});assert(camera and pc.Pawn.input)
        """)

    def test_chase_hides_every_visual_under_our_first_person_gun_and_restores_it(self):
        # FIX(vehicle-chase-disc) #748: any weapon's effect, found by where it is attached
        # (under our own GetGunMesh1P), not by asset name, class or the actor that spawned it.
        for role in ('grav_cycle','assault_tank','scout_flier'):
            with self.subTest(role=role):
                run=self.start(WEAPON_FIXTURE + CAMERA_FIXTURE)
                run("""
                    local function scene(parent,visible)
                     local c=object();c.kids={};c.visible=visible;c.parent=parent;c.sets=0
                     function c:GetAttachParent()return self.parent end
                     function c:GetNumChildrenComponents()return #self.kids end
                     function c:GetChildComponent(n)return self.kids[n+1] end
                     function c:IsVisible()return self.visible end
                     function c:SetVisibility(v,children)assert(not children);self.visible=v;self.sets=self.sets+1 end
                     if parent then parent.kids[#parent.kids+1]=c end
                     return c
                    end
                    gun=scene(nil,true)
                    function p:GetGunMesh1P()return gun end
                    heavy=scene(gun,true)                         -- the Heavy Spinfusor energy
                    socket=scene(gun,true)                        -- a muzzle socket component
                    light=scene(socket,true);light.owner=object() -- another weapon's arcs, spawned by a weapon actor
                    off=scene(gun,false)                          -- already hidden by the game
                    far=scene(gun,true);far.world=object()        -- not in this world
                    body=scene(nil,true)                          -- on the body, not under the gun
                    tick()
                """)
                run(f"mount(13,'{role}')")
                run("""
                    assert(not heavy.visible and not socket.visible and not light.visible)
                    assert(not off.visible and off.sets==0 and far.visible and body.visible and gun.visible)
                    light.visible=true;tick({},.3);assert(not light.visible)
                    possess(p);tick()
                    assert(heavy.visible and socket.visible and light.visible and gun.visible)
                    assert(not off.visible and off.sets==0 and far.sets==0 and body.sets==0)
                    local n=0
                    for _,e in ipairs(events) do if e=='VEHICLE_GUN_EFFECTS_HIDDEN|3' then n=n+1 end end
                    assert(n==1,'one hidden-count line per ride')
                """)

    def test_chase_effects_stay_with_the_gun_they_were_taken_from(self):
        # FIX(vehicle-chase-disc) #748: restore only what is still under the same gun of our
        # own infantry. A dropped or swapped gun keeps whatever the game set.
        run=self.start(WEAPON_FIXTURE + CAMERA_FIXTURE)
        run("""
            local function scene(parent,visible)
             local c=object();c.kids={};c.visible=visible;c.parent=parent
             function c:GetAttachParent()return self.parent end
             function c:GetNumChildrenComponents()return #self.kids end
             function c:GetChildComponent(n)return self.kids[n+1] end
             function c:IsVisible()return self.visible end
             function c:SetVisibility(v)self.visible=v end
             if parent then parent.kids[#parent.kids+1]=c end
             return c
            end
            gun=scene(nil,true)
            function p:GetGunMesh1P()return gun end
            kept=scene(gun,true);moved=scene(gun,true)
            tick()
        """)
        run("mount(13,'scout_flier')")
        run("""
            assert(not kept.visible and not moved.visible)
            moved.parent=object()
            possess(p);tick()
            assert(kept.visible and not moved.visible)
        """)

    def test_missing_enemy_visual_tracks_pose_then_yields_to_replica_or_expiry(self):
        run=self.start()
        run("""
            local draws,drops=0,0
            env.fleet.observer=function(role,id)
             assert(role=='assault_tank' and id==42)
             return {observer=function(w,p,r)
              assert(w==world and r.Yaw==-90)
              draws=draws+1;lastX=p.X
             end,release=function()drops=drops+1 end}
            end
            local text='42|assault_tank|1|200|50|30|0|-90|0'
            function send(actor,x)service.spawned(actor,x,'t3vehicleposev1')end
            send(object(),text);send(pc,'1|invalid|1|0|0|0|0|0|0')
            send(pc,'42|assault_tank|1|3000000|0|0|0|0|0');tick();assert(draws==0)
            send(pc,text);tick();assert(draws==1 and lastX==200 and pc.Pawn==p and #actions==0)
            send(pc,text:gsub('200','400'));tick({},.04);assert(lastX>200 and lastX<400)
            local car=vehicle(42,'assault_tank')
            tick();assert(drops==1 and #actions==0)
            visible[42]=nil;tick()
            send(pc,text);tick();tick({},1.6);assert(drops==2)
            send(pc,text);tick();service.stop();assert(drops==3)
        """)

    def test_wreck_retires_only_its_observer_and_rejects_late_poses(self):
        self.start("env.player=false;ps.bOnlySpectator=true")("""
            local draws,drops={},{}
            env.fleet.observer=function(role,id)
             return {observer=function() draws[id]=(draws[id] or 0)+1 end,
                     release=function() drops[id]=(drops[id] or 0)+1 end}
            end
            local function send(id)
             service.spawned(pc,id..'|assault_tank|1|200|50|30|0|-90|0','t3vehicleposev1')
            end
            send(42);send(43);tick()
            service.wreck(object(),'42');service.wreck(pc,'042');tick()
            assert(draws[42]==2 and draws[43]==2 and not next(drops))
            service.wreck(pc,'42');service.wreck(pc,'42')
            send(42);tick()
            assert(drops[42]==1 and draws[42]==2 and draws[43]==3 and not drops[43])
            send(42);send(44);tick()
            assert(draws[42]==2 and draws[44]==1 and #actions==0 and pc.Pawn==p)
            service.stop()
            assert(drops[42]==1 and drops[43]==1 and drops[44]==1)
        """)

    def test_observer_mesh_uses_pack_paint_without_creating_a_pawn(self):
        lua=LuaRuntime()
        lua.globals().modules=lua.table()
        lua.execute(FIXTURE)
        for name in ('fleet','model'):
            lua.globals().modules[name]=lua.execute((RUNTIME / f'vehicle_{name}.lua').read_text('utf-8'))
        lua.execute("""
            env.rows.packs={{id='TA-VEH',sha256=string.rep('a',64)}}
            local base='/Game/Community/AssetPacks/TA/VEH/Test/'
            local choice={spec={role='assault_tank',mesh=base..'Tank',paints={base..'Paint'},scale=1.92},
                          seats={Seat_Driver={name='Seat_Driver'}}}
            local cls,mesh,mat=object(),object(),object()
            cls.name='Class /Script/Engine.SkeletalMeshActor'
            mesh.name='SkeletalMesh '..base..'Tank.Tank'
            mat.name='MaterialInstanceConstant '..base..'Paint.Paint'
            function StaticFindObject(path)
             if path=='/Script/Engine.SkeletalMeshActor' then return cls end
             if path==base..'Tank.Tank' then return mesh end
             if path==base..'Paint.Paint' then return mat end
            end
            local a,c=object(),object()
            a.authority,a.bReplicates,a.bReplicateMovement=true,false,false
            a.RootComponent,a.SkeletalMeshComponent=c,c
            function world:SpawnActor(k,pos,rot)assert(k==cls and pos.X==5);return a end
            function a:GetClass()return cls end
            function a:GetOwner()end
            function a:GetAttachParentActor()end
            function a:SetActorEnableCollision(v)self.collision=v end
            function a:GetActorEnableCollision()return self.collision end
            function a:K2_SetActorLocation(v)self.x=v.X end
            function a:K2_SetActorRotation(r)self.yaw=r.Yaw end
            function a:K2_DestroyActor()self.dead=true end
            function c:SetCollisionEnabled(v)self.collision=v end
            function c:GetCollisionEnabled()return self.collision end
            function c:SetRelativeScale3D(v)self.scale=v end
            function c:GetSkeletalMeshAsset()return self.mesh end
            function c:SetSkeletalMeshAsset(m)self.mesh=m end
            function c:SetMaterial(i,m)self.mat=m end
            function c:GetMaterial(i)return self.mat end
            function c:SetVisibility(v,b)self.visible=v end
            local fleet=modules.fleet(env,{choice},modules.model)
            fleet.prepare(world)
            local model=fleet.observer('assault_tank',42)
            model.observer(world,{X=5},{Yaw=0})
            assert(c.mesh==mesh and c.mat==mat and c.scale.X==1.92 and c.visible)
            assert(a.collision==false and c.collision==0 and pc.Pawn==p and not fleet.lookup(a))
            model.observer(world,{X=20},{Yaw=30})
            assert(a.x==20 and a.yaw==30 and model.release() and a.dead)
        """)

    def test_guard_the_fleet_says_why_a_vehicle_model_does_not_bind(self):
        """FIX(vehicle-bind-said) T3BackEndServer#1231: the nearest replicated model within 5 m of a pose names the
        first check it fails; none there is none_near; one that binds says so."""
        lua = LuaRuntime()
        lua.globals().modules = lua.table()
        lua.execute(FIXTURE)
        for name in ('fleet', 'model'):
            lua.globals().modules[name] = lua.execute(RUNTIME_SOURCE_OVERRIDE.get(f'vehicle_{name}.lua') or (RUNTIME / f'vehicle_{name}.lua').read_text('utf-8'))
        result = lua.execute("""
            local base='/Game/Community/AssetPacks/TA/VEH/Test/'
            local tag='046ff924'
            env.rows.packs={{id='TA-VEH',sha256=tag..string.rep('0',56)}}
            local choice={spec={role='scout_flier',mesh=base..'Ship',paints={base..'Paint'},scale=1},
                          seats={Seat_Driver={name='Seat_Driver'}}}
            function StaticFindObject(path) local o=object();o.name='SkeletalMesh '..path;return o end
            local actors={}
            function FindAllOf(name) assert(name=='SkeletalMeshActor');return actors end
            local pawn=vehicle(1,'scout_flier')
            local a=visible[1].actor
            local c=a.RootComponent
            actors[1]=a
            a.SkeletalMeshComponent,a.bReplicates,pawn.bReplicates=c,true,true
            function a:GetClass() return {GetFullName=function()return 'Class /Script/Engine.SkeletalMeshActor' end} end
            function a:GetAttachParentActor() return attachedTo end
            function a:K2_GetActorLocation() return {X=100,Y=0,Z=0} end
            attachedTo=pawn
            c.parent=pawn.RootComponent
            function c:GetAttachParent() return self.parent end
            function c:GetAttachSocketName()
             return {ToString=function() return 'TA_VEH_'..tag..'_scout_flier_T2_I1' end}
            end
            -- The model's own checks are another test's: here it accepts or refuses on demand.
            local fleet=modules.fleet(env,{choice},function() return {accepts=function() return accepting end} end)
            accepting=true
            fleet.prepare(world)
            local out={}
            local function ask(x) local r,n=fleet.why({X=x,Y=0,Z=0});out[#out+1]=r..'/'..n end
            ask(0)
            accepting=false;ask(0);accepting=true
            attachedTo=nil;ask(0)
            attachedTo=pawn;c.parent=nil;ask(0)
            ask(5000)
            a.bReplicates=false;ask(0)
            return table.concat(out,',')
        """)
        self.assertEqual(result.split(','), ['binds/1', 'model_refused/1', 'not_on_owner/1', 'not_on_capsule/1', 'none_near/0',
                                             'none_near/0'])

    def test_fleet_quarantines_only_the_lost_attachment_between_scans(self):
        lua = LuaRuntime()
        lua.globals().modules = lua.table()
        lua.execute(FIXTURE)
        for name in ('fleet', 'model'):
            lua.globals().modules[name] = lua.execute((RUNTIME / f'vehicle_{name}.lua').read_text('utf-8'))
        lua.execute("""
            local base='/Game/Community/AssetPacks/TA/VEH/Test/'
            local tag='046ff924'
            local function pack(value) return {id='TA-VEH',sha256=value..string.rep('0',56)} end
            env.rows.packs={{id='TA-BASE',sha256=string.rep('b',64)},pack(tag)}
            local choice={spec={role='scout_flier',mesh=base..'Ship',paints={base..'Paint'},scale=1},
                          seats={Seat_Driver={name='Seat_Driver'}}}
            local loaded={}
            function StaticFindObject(path)
             if loaded[path] then return loaded[path] end
             local asset=object()
             loaded[path]=asset
             asset.name=(path==base..'Ship.Ship' and 'SkeletalMesh ' or 'MaterialInstanceConstant ')..path
             return asset
            end
            local actors={}
            function FindAllOf(name) assert(name=='SkeletalMeshActor');return actors end
            local function replica(id)
             local pawn=vehicle(id,'scout_flier')
             local a=visible[id].actor
             local c=a.RootComponent
             actors[#actors+1]=a
             a.SkeletalMeshComponent,a.bReplicates,pawn.bReplicates=c,true,true
             function pawn:GetClass() return {GetFullName=function()return 'Class /Script/Engine.Character' end} end
             function a:GetClass() return {GetFullName=function()return 'Class /Script/Engine.SkeletalMeshActor' end} end
             function a:GetAttachParentActor() return pawn end
             function a:GetActorEnableCollision() return self.collision end
             function a:SetActorEnableCollision(value) self.collision=value end
             c.parent=pawn.RootComponent
             c.RelativeScale3D,c.RelativeLocation={X=1,Y=1,Z=1},{X=0,Y=0,Z=0}
             function c:GetAttachParent() return self.parent end
             function c:GetAttachSocketName()
              return {ToString=function() return 'TA_VEH_'..tag..'_scout_flier_T2_I'..id end}
             end
             function c:GetCollisionEnabled() return self.collision end
             function c:SetCollisionEnabled(value) self.collision=value end
             function c:GetSkeletalMeshAsset() return self.mesh end
             function c:SetSkeletalMeshAsset(value) self.mesh=value end
             function c:GetMaterial(i) return self.paint end
             function c:SetMaterial(i,value) self.paint=value end
             function c:SetVisibility(value,children)
              assert(value==true and children==false,'vehicle must not reveal attached riders')
              self.shown=value
             end
             function c:SetForceRefPose() self.forced=true end
             return pawn,c
            end
            local one,c=replica(1)
            local two,legacy=replica(2)
            setmetatable(legacy,{__newindex=function(t,k,v)
             if k=='VisibilityBasedAnimTickOption' then error('unavailable tick policy') end
             rawset(t,k,v)
            end})
            local fleet=modules.fleet(env,{choice},modules.model)
            fleet.prepare(world);fleet.refresh()
            local row,component=fleet.lookup(one)
            assert(row.id==1 and component==c and fleet.lookup(two).id==2)
            assert(c.shown and legacy.shown and not c.forced and not legacy.forced)
            assert(c.VisibilityBasedAnimTickOption==0 and legacy.VisibilityBasedAnimTickOption==nil)
            c.parent=two.RootComponent
            assert(not fleet.lookup(one) and fleet.lookup(two).id==2)
            c.parent=one.RootComponent
            assert(not fleet.lookup(one),'must wait for a new unique attachment scan')
            fleet.refresh();assert(fleet.lookup(one)==row)
            local original=c.mesh
            c.mesh=object()
            assert(not fleet.lookup(one) and fleet.lookup(two).id==2)
            fleet.refresh();assert(not fleet.lookup(one) and c.mesh~=original)
            c.mesh=original
            fleet.refresh();assert(fleet.lookup(one)==row and fleet.lookup(two).id==2)
            -- Controller replacement must recover the existing replica
            -- without rewriting an already fitted mesh or hijacking a foreign one.
            function c:SetSkeletalMeshAsset() error('mesh rewritten') end
            function c:SetMaterial() error('paint rewritten') end
            -- An existing overlay owns visibility, but the hidden source still drives seats.
            c.shown,c.VisibilityBasedAnimTickOption=false,3
            local fresh=modules.fleet(env,{choice},modules.model)
            fresh.prepare(world)
            local paint=c.paint
            c.mesh=object()
            fresh.refresh();assert(not fresh.lookup(one) and fresh.lookup(two).id==2)
            c.mesh,c.paint=original,object()
            fresh.refresh();assert(not fresh.lookup(one))
            c.paint,c.collision=paint,1
            fresh.refresh();assert(not fresh.lookup(one))
            assert(not c.shown and c.VisibilityBasedAnimTickOption==3)
            c.collision=0
            fresh.refresh();assert(fresh.lookup(one).id==1 and fresh.lookup(one)~=row)
            assert(not c.shown and c.VisibilityBasedAnimTickOption==0 and not c.forced)
            -- Simulate a verified replacement cook. The old tag is never
            -- accepted for the new descriptor, even on the same actor.
            env.rows.packs={pack('abc12345')}
            local updated=modules.fleet(env,{choice},modules.model)
            updated.prepare(world);updated.refresh()
            assert(not updated.lookup(one) and not updated.lookup(two))
            tag='abc12345'
            updated.refresh()
            assert(updated.lookup(one).id==1 and updated.lookup(two).id==2)
            assert(not fresh.lookup(one))
            for _,bad in ipairs({{}, {pack('bad')}, {pack('abc%1234')}, {pack(tag),pack(tag)}}) do
             env.rows.packs=bad
             assert(not pcall(modules.fleet,env,{choice},modules.model))
            end
        """)

    def test_choices_require_neutral_and_ignore_chords_holds_and_cooldown(self):
        run = self.start('keys.F5=true')
        run("""
            assert(label.text:find('F5  Grav Cycle') and label.text:find('F6  Beowulf') and label.text:find('F7  Shrike'))
            tick({F5=true});tick();tick({F6=true,F7=true});tick({F6=true})
            assert(#actions==0)
            tick();tick({F5=true});assert(label.text:find('Requesting Grav Cycle'))
            tick();tick({F6=true});tick({F6=true},5)
            assert(#actions==1)
            tick();tick({F6=true});assert(label.text:find('Requesting Beowulf'))
            tick({F6=true},5);tick();tick({F7=true});assert(label.text:find('Requesting Shrike'))
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|grav_cycle|0', 'VEHICLE_ACTION|assault_tank|0',
                                          'VEHICLE_ACTION|scout_flier|0'])

    def test_driver_receipt_needs_fresh_matching_order_and_possession(self):
        run = self.start()
        run("""
            local seen=0
            local craft=object()
            craft.PlayerState,craft.Controller=ps,pc
            env.fleet.pilot=function(owner,v,id,team,role)
              assert(owner==pc and v==craft and id==42 and team==2 and role=='scout_flier')
              seen=seen+1;return true
            end
            local text='scout_flier|driver|42|2'
            possess(craft);service.stationReply(pc,text)
            possess(p);tick();tick({F7=true});service.stationReply(pc,text)
            service.stationReply(pc,'scout_flier|ready')
            possess(craft);tick(nil,4.2)
            service.stationReply(object(),text)
            for _,bad in ipairs({'grav_cycle|driver|42|2','scout_flier|driver|42|1',
                                  'scout_flier|driver|000|2','scout_flier|driver|100000000|2'}) do
             service.stationReply(pc,bad)
            end
            assert(seen==0)
            service.stationReply(pc,text);service.stationReply(pc,text)
            assert(seen==1)
            for _,event in ipairs(events) do assert(not event:match('^VEHICLE_BOUND')) end
        """)

    def test_driver_receipt_expires_on_denial_timeout_or_replacement(self):
        for operation in ("service.stationReply(pc,'scout_flier|blocked')", 'tick(nil,19)',
                          'ps.r_bDead=true;tick();ps.r_bDead=false', 'ps.r_TeamId=1;tick();ps.r_TeamId=2'):
            with self.subTest(operation=operation):
                run = self.start()
                run("""
                    seen=false
                    env.fleet.pilot=function() seen=true end
                    tick();tick({F7=true})
                """)
                run(operation)
                run("""
                    local craft=object()
                    craft.PlayerState,craft.Controller=ps,pc
                    possess(craft);service.stationReply(pc,'scout_flier|driver|42|2')
                    assert(not seen)
                """)

    def test_picker_focus_matches_authorised_order_and_closes_on_control_loss(self):
        run = self.start("""
            modules.picker=function(ctx)
             assert(ctx==env)
             return {
              show=function(widget,canvas,index,at,note)
               assert(widget:GetOwningPlayer()==pc and canvas==label.parent and type(at)=='number')
               focus,message,displayed=index,note,true
               return true
              end,
              hide=function() displayed=false end,
              close=function() disposed=true end,
             }
            end
        """)
        run("""
            assert(displayed and not focus and label.text=='')
            local car=crewVehicle(65,'grav_cycle')
            tick();assert(message:find('Grav Cycle'))
            tick({F5=true,F7=true});assert(not focus and #actions==0)
            tick();tick({F7=true})
            assert(focus==3 and message:find('Requesting Shrike') and label.text=='')
            service.stationReply(pc,'scout_flier|deploy')
            tick();assert(focus==3 and message:find('Deploying Shrike'))
            service.stationReply(pc,'scout_flier|power')
            tick();assert(not displayed and label.text:find('Restore base power'))
            tick(nil,3);assert(displayed and not focus)
            pc.bShowMouseCursor=true;tick();assert(not displayed and not label.parent)
            pc.bShowMouseCursor=false;tick({F6=true});assert(not focus and #actions==1)
            tick();tick({F6=true});assert(focus==2)
            p.pos.X=4200;tick();assert(not displayed)
            p.pos.X=-1210;tick(nil,5);assert(displayed and not focus)
            tick({F5=true});assert(focus==1)
            possess(vehicle(73,'grav_cycle'));tick();assert(not displayed and label.text:find('Driver'))
            service.stop();assert(disposed)
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|scout_flier|0', 'VEHICLE_ACTION|assault_tank|0',
                                          'VEHICLE_ACTION|grav_cycle|0'])

    def test_picker_setup_failure_leaves_station_input_and_text_working(self):
        run = self.start("""
            attempts=0
            modules.picker=function()
             return {show=function() attempts=attempts+1;error('import failed') end,
                     close=function() disposed=true end}
            end
        """)
        run("""
            assert(label.text:find('F7  Shrike') and disposed)
            tick();tick({F5=true});assert(label.text:find('Requesting Grav Cycle'))
            tick(nil,5);assert(label.text:find('F5  Grav Cycle') and attempts==1)
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|grav_cycle|0'])

    def test_team_world_and_vertical_distance_before_arming(self):
        run = self.start('p.pos={X=0,Y=0,Z=0}')
        run("""
            assert(not label);tick({F6=true})
            -- The station's touch cylinder (10 cm half height about Z=210) and the 96 cm capsule meet up to Z=316.
            p.pos={X=-1210,Y=9000,Z=317};tick();tick({F6=true})
            p.pos.Z=316;tick({F6=true});assert(label.parent and #actions==0)
            p.world=object();tick();tick({F6=true});assert(not label.parent)
            p.world=nil;tick();tick({F7=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|scout_flier|0'])

    def test_f8_needs_fresh_edge_for_visible_seat_and_preserves_station_keys(self):
        run = self.start()
        run("""
            local car=crewVehicle(65,'grav_cycle')
            tick({G=true});assert(#actions==0)
            assert(label.text:find('Grav Cycle') and label.text:find('F5  Grav Cycle'))
            tick();tick({G=true,F7=true});tick({G=true})
            tick();pc.bShowMouseCursor=true;tick({G=true})
            pc.bShowMouseCursor=false;tick({G=true});assert(#actions==0)
            tick();tick({G=true});tick({G=true},5);assert(#actions==1)
            tick();tick({F6=true});assert(#actions==2)
            p.pos.X=4200;car.pos.X=4200;tick(nil,5)
            assert(label.text:find('Grav Cycle') and not label.text:find('F5'))
            tick({G=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|65', 'VEHICLE_ACTION|assault_tank|0',
                                          'VEHICLE_ACTION|board|65'])

    # GUARD(vehicle-prematch-order) T3BackEndServer#907
    def test_prematch_order_is_refused_locally_and_never_sent(self):
        run = self.start()
        run("""
            phase='GamePhase.WaitingForPlayers'
            tick();assert(label.text:find('Opens when the match starts') and not label.text:find('F5'))
            tick({F5=true});assert(#actions==0 and label.text:find('Vehicle station locked'))
            tick();tick({F7=true});tick({G=true});assert(#actions==0)
            phase='GamePhase.WaitingShip';tick(nil,3);tick({F6=true});assert(#actions==0)
            phase='GamePhase.GameplayStartPhase'
            tick(nil,3);assert(label.text:find('F5  Grav Cycle'))
            tick({F5=true});assert(#actions==1 and label.text:find('Requesting Grav Cycle'))
            -- Play stops being live with the order in flight: drop it and ignore late progress.
            phase='GamePhase.GameplayEndedPhase';tick()
            service.stationReply(pc,'grav_cycle|deploy');tick()
            assert(not label.text:find('Deploying') and label.text:find('Opens when the match starts'))
            -- A host refusal reaches the player too.
            phase='GamePhase.GameplayStartPhase';tick(nil,5)
            tick({F6=true});assert(#actions==2)
            service.stationReply(pc,'assault_tank|prematch');tick()
            assert(label.text:find('Vehicle station locked'))
            ended=true;tick(nil,3);tick({F7=true});assert(#actions==2)
        """)

    def stops(self):
        return [e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_STATION_STOP')]

    def test_guard_menu_requires_current_station_permission_on_new_hosts(self):
        run = self.start('env.vehicle_rules={station_busy_ms=5000}')
        run("""
            tick();tick({F7=true});assert(#actions==0)
            service.stationReply(pc,'menu|west');tick();tick({F7=true});assert(#actions==0)
            service.stationReply(pc,'menu|east');tick();assert(label.text:find('F5  Grav Cycle'))
            tick(nil,1.2);tick({F6=true});assert(#actions==0 and not pc:IsMoveInputIgnored())
            service.stationReply(pc,'menu|east');tick();tick({F7=true})
            assert(#actions==1 and pc.moveHolds==0)
        """)
        self.start()("tick();tick({F7=true});assert(#actions==1)")

    def test_guard_progress_during_short_possession_gap(self):
        for gap in ('pc.Pawn=nil', 'p.Controller=nil', 'p.PlayerState=nil'):
            for before in ('', 'tick()'):
                with self.subTest(gap=gap, before=before):
                    self.start()("""
                        tick();tick({F7=true})
                    """ + gap + ";" + before + """
                        service.stationReply(pc,'scout_flier|deploy');tick()
                        pc.Pawn=p;p.Controller=pc;p.PlayerState=ps;tick();tick(nil,5);tick({F6=true})
                        assert(p.CharacterMovement.stops==1 and #actions==1)
                    """)

    def test_guard_cancelled_order_cannot_bind_a_later_craft(self):
        self.start()("""
            tick();tick({F7=true});service.stationReply(pc,'scout_flier|deploy')
            pc.Pawn=nil;tick();tick(nil,1.1);pc.Pawn=p;tick()
            local craft=object();craft.PlayerState,craft.Controller=ps,pc
            local seen=0;env.fleet.pilot=function() seen=seen+1;return true end
            possess(craft);tick();service.stationReply(pc,'scout_flier|driver|42|2')
            assert(seen==0)
        """)

    def test_guard_stepping_onto_a_station_stops_and_holds_then_frees(self):
        """FIX(vehicle-station-stop) T3BackEndServer#991: TA's stop on entering, 1 s held, the view and menu free."""
        run = self.start('p.pos={X=15000,Y=0,Z=0}')
        run("""
            tick();assert(not p.CharacterMovement.stops and not pc:IsMoveInputIgnored())
            p.pos={X=-1210+100,Y=9000,Z=210};p.CharacterMovement.Velocity={X=-500,Y=0,Z=0}
            tick();assert(p.CharacterMovement.stops==1 and pc:IsMoveInputIgnored())
            assert(label.text:find('F5  Grav Cycle'),'the menu opens while held')
            tick();tick();tick();tick();assert(pc:IsMoveInputIgnored(),'held for 1 s')
            tick();assert(not pc:IsMoveInputIgnored() and p.CharacterMovement.stops==1,'free, and only on entering')
            p.pos={X=15000,Y=0,Z=0};tick();p.pos={X=-1210,Y=9000,Z=210};tick()
            assert(p.CharacterMovement.stops==2 and pc:IsMoveInputIgnored(),'stepping back on stops again')
            p.pos={X=-1210,Y=9000,Z=210+96+11};tick();tick(nil,1);assert(not pc:IsMoveInputIgnored())
            p.pos={X=15000,Y=0,Z=0};tick();p.pos={X=-1210,Y=9000,Z=210+96+9};tick()
            assert(p.CharacterMovement.stops==3,'its top reaches the body')
            -- Round: the 60 cm cylinder and the 42 cm capsule meet within 102 cm, never past it.
            p.pos={X=15000,Y=0,Z=0};tick();tick(nil,1);p.pos={X=-1210+103,Y=9000,Z=210};tick()
            assert(p.CharacterMovement.stops==3,'past its edge nothing stops')
            p.pos={X=-1210+101,Y=9000,Z=210};tick();assert(p.CharacterMovement.stops==4,'its edge reaches the body')
        """)
        self.assertEqual(self.stops(), ['VEHICLE_STATION_STOP|east|hold_ms=1000'] * 4)

    def test_guard_the_station_stop_follows_the_lobby(self):
        """FIX(vehicle-station-stop): station_stop_speed (source units/s, 0 any) and station_hold_ms, two games' values."""
        for rules, speed, stops, held in (('{}', 5000, 1, True),
                                          ('{station_stop_speed=22,station_hold_ms=0}', 22 * 1.92 - 1, 1, False),
                                          ('{station_stop_speed=22,station_hold_ms=0}', 22 * 1.92 + 1, None, False),
                                          ('{station_stop_speed=-1,station_hold_ms=0/0}', 5000, 1, True)):
            with self.subTest(rules=rules, speed=speed):
                run = self.start(f'p.pos={{X=15000,Y=0,Z=0}};env.vehicle_rules={rules}')
                run(f"""
                    tick();p.pos={{X=-1210,Y=9000,Z=210}};p.CharacterMovement.Velocity={{X=0,Y={speed},Z=0}}
                    tick();assert(p.CharacterMovement.stops=={stops or 'nil'},tostring(p.CharacterMovement.stops))
                    assert(pc:IsMoveInputIgnored()=={'true' if held else 'false'})
                """)

    def test_guard_a_station_in_use_or_unpowered_does_not_stop(self):
        """FIX(vehicle-station-stop): the host's one user and its power, seen in the player's own game."""
        for setup in ("local mate,ms=object(),object();ms.r_TeamId,ms.r_bDead=2,false;mate.pos={X=-1210,Y=9000,Z=210}"
                      ";mate.CapsuleComponent=p.CapsuleComponent;function mate:K2_GetActorLocation() return self.pos end"
                      ";function ms:GetPawn() return mate end;teammates={ps,ms};local infantry=env.infantry"
                      ";env.infantry=function(b) return b==mate or infantry(b) end",
                      "env.powered=function() return false end"):
            with self.subTest(setup=setup):
                run = self.start('p.pos={X=15000,Y=0,Z=0};' + setup)
                run("""
                    tick();p.pos={X=-1210,Y=9000,Z=210};tick()
                    assert(not p.CharacterMovement.stops and not pc:IsMoveInputIgnored())
                    assert(label.text:find('F5  Grav Cycle'),'the menu still opens')
                """)
                self.assertEqual(self.stops(), [])

    def test_guard_the_hold_always_ends(self):
        """FIX(vehicle-station-stop): a new body, the end of the runtime or a failing stop hands movement back."""
        for leave in ("p2=object();pc.Pawn=p2;tick()", "service.stop()", "now=now-.3;tick()"):
            with self.subTest(leave=leave):
                run = self.start()
                run(f"""
                    tick();assert(pc:IsMoveInputIgnored())
                    {leave}
                    assert(not pc:IsMoveInputIgnored())
                """)
        # A failure after the hold began (here its report) hands movement back and says so.
        run = self.start("""
            local plain=env.report
            env.report=function(m) if m:find('^VEHICLE_STATION_STOP|') then error('report') end plain(m) end
        """)
        run("tick();assert(p.CharacterMovement.stops==1 and not pc:IsMoveInputIgnored())")
        self.assertTrue([e for e in self.lua.globals().events.values()
                         if e.startswith('VEHICLE_STATION_STOP_FAILED|')])

    def test_guard_the_station_hold_is_handed_back_exactly_once(self):
        """FIX(vehicle-station-hold-once) #856: the station's hold ends on every path, and another holder's move hold
        (here one taken while the station holds) is never cleared with it."""
        for leave in ("p2=object();pc.Pawn=p2;tick()", "ps.r_bDead=true;tick()", "service.stop()",
                      "now=now-.3;tick()", "for _=1,5 do tick() end", "car=vehicle(13,'grav_cycle');possess(car);tick()",
                      "env.live=function() return false end;tick()",
                      "function pc:GetWorld() error('gone') end;tick()"):
            with self.subTest(leave=leave):
                run = self.start()
                run(f"""
                    tick();assert(pc.moveHolds==1,'held');pc:SetIgnoreMoveInput(true)
                    {leave}
                    assert(pc.moveHolds==1,'handed back once: '..pc.moveHolds)
                    pcall(tick);pcall(tick);pcall(service.stop)
                    assert(pc.moveHolds==1,'and only once: '..pc.moveHolds)
                    for k,v in pairs(events) do if v:find('^VEHICLE_UNAVAILABLE|') then events[k]='(expected) '..v end end
                """)

    def test_guard_picking_a_vehicle_releases_only_the_station_hold(self):
        run = self.start("env.vehicle_rules={station_hold_ms=10000}")
        run("""
            tick();assert(pc.moveHolds==1)
            pc:SetIgnoreMoveInput(true)
            tick({F7=true})
            assert(pc.moveHolds==1,'the pick must hand back just the station hold')
            tick();service.stop();assert(pc.moveHolds==1)
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|scout_flier|0'])

    def test_guard_pending_order_does_not_catch_a_returning_player(self):
        for progress in ('', 'deploy', 'ready'):
            with self.subTest(progress=progress):
                run = self.start()
                run("tick();tick({F7=true})")
                if progress:
                    run(f"service.stationReply(pc,'scout_flier|{progress}')")
                run("""
                    -- Leave the 102 cm edge and cross it again with the order still pending.
                    tick(nil,1);p.pos.X=-1210+103;tick()
                    p.CharacterMovement.Velocity.X=-500
                    p.pos.X=-1210+101;tick();tick({F5=true})
                    assert(p.CharacterMovement.stops==1 and p.CharacterMovement.Velocity.X==-500)
                    assert(not pc:IsMoveInputIgnored() and label.text:find('Shrike'))
                    service.stationReply(pc,'scout_flier|blocked')
                    tick(nil,3);assert(p.CharacterMovement.stops==1,'no new entry on denial')
                    p.pos.X=-1210+103;tick();p.pos.X=-1210+101;tick()
                    assert(p.CharacterMovement.stops==2 and pc:IsMoveInputIgnored(),'fresh entry')
                """)
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|scout_flier|0'])

    def test_guard_station_order_wait_is_bounded_and_does_not_renew_on_reentry(self):
        for delay, reply in ((4, ''), (78, 'deploy'), (48, 'ready')):
            with self.subTest(reply=reply):
                run = self.start()
                run("tick();tick({F7=true});p.pos.X=15000")
                if reply:
                    run(f"service.stationReply(pc,'scout_flier|{reply}')")
                run(f"""
                    tick(nil,{delay - .5});p.pos.X=-1210;tick()
                    assert(p.CharacterMovement.stops==1 and not pc:IsMoveInputIgnored())
                    tick({{F6=true}});assert(#actions==1)
                    p.pos.X=15000;tick();p.pos.X=-1210;tick()
                    assert(p.CharacterMovement.stops==2 and pc:IsMoveInputIgnored())
                    tick({{F6=true}});assert(#actions==2)
                """)

    def test_guard_late_station_progress_keeps_the_original_order_and_receipt(self):
        for phase, seconds in (('deploy', 19), ('ready', 19), ('deploy', 60), ('ready', 30), ('both', 60)):
            with self.subTest(phase=phase, seconds=seconds):
                run = self.start()
                run("""
                    tick();tick({F7=true});p.pos.X=15000
                    function reply(code)service.stationReply(pc,'scout_flier|'..code)end
                """)
                if phase == 'both':
                    run("reply('deploy');tick(nil,30);reply('ready')")
                    seconds -= 30
                else:
                    run(f"reply('{phase}')")
                run(f"tick(nil,{seconds});p.pos.X=-1210;tick();tick({{F6=true}})")
                run("""
                    assert(p.CharacterMovement.stops==1 and not pc:IsMoveInputIgnored())
                    assert(#actions==1 and actions[1]=='VEHICLE_ACTION|scout_flier|0')
                    local craft=object()
                    craft.PlayerState,craft.Controller=ps,pc
                    local bound=0
                    env.fleet.pilot=function(owner,pawn,id,team,role,deadline)
                        assert(owner==pc and pawn==craft and id==42 and team==2 and role=='scout_flier')
                        assert(deadline>now and deadline<=now+18,'do not prolong model binding')
                        bound=bound+1;return true
                    end
                    possess(craft);tick(nil,1)
                    reply('driver|42|2');reply('driver|42|2')
                    assert(bound==1,'late driver notice must bind exactly once')
                """)

    def test_guard_duplicate_progress_cannot_renew_the_station_receipt(self):
        for phase, delay in (('deploy', 78), ('ready', 48)):
            with self.subTest(phase=phase):
                run = self.start()
                run(f"""
                    tick();tick({{F7=true}})
                    function reply(code)service.stationReply(pc,'scout_flier|'..code)end
                    reply('{phase}');tick(nil,{delay - 1})
                    reply('{phase}');reply('deploy');tick(nil,2)
                    assert(label.text:find('F5  Grav Cycle'))
                    local craft=object()
                    craft.PlayerState,craft.Controller=ps,pc
                    local seen=false
                    env.fleet.pilot=function() seen=true end
                    possess(craft);reply('driver|42|2')
                    assert(not seen)
                """)

    def test_guard_confirmed_order_survives_a_brief_pawn_gap(self):
        for reply in ('deploy', 'ready'):
            with self.subTest(reply=reply):
                run = self.start()
                run(f"""
                    tick();tick({{F7=true}});service.stationReply(pc,'scout_flier|{reply}')
                    pc.Pawn=nil;tick()
                    p.CharacterMovement.Velocity.X=-500
                    pc.Pawn=p;tick();tick({{F6=true}})
                    assert(p.CharacterMovement.stops==1 and p.CharacterMovement.Velocity.X==-500)
                    assert(not pc:IsMoveInputIgnored() and label.text:find('Shrike'))
                    assert(#actions==1 and actions[1]=='VEHICLE_ACTION|scout_flier|0')
                    local craft=object()
                    craft.PlayerState,craft.Controller=ps,pc
                    local seen=0
                    env.fleet.pilot=function() seen=seen+1;return true end
                    possess(craft);tick();service.stationReply(pc,'scout_flier|driver|42|2')
                    assert(seen==1)
                """)

    def test_guard_station_gap_cannot_keep_a_stale_order(self):
        for change in ('tick(nil,1.1)', 'tick(nil,.6);tick(nil,.6)', 'ps.r_bDead=true;tick();ps.r_bDead=false',
                       'pc.remote=true;tick();pc.remote=false', 'ps.r_TeamId=1;tick();ps.r_TeamId=2',
                       'now=now-.3;tick()', 'ended=true;tick();ended=false', 'p.dead=true;tick();p.dead=false',
                       'p=setmetatable({},{__index=p})'):
            with self.subTest(change=change):
                run = self.start()
                run("""
                    tick();tick({F7=true});service.stationReply(pc,'scout_flier|deploy')
                    pc.Pawn=nil;tick()
                """)
                run(change)
                run("""
                    pc.Pawn=p;tick();tick({F6=true})
                    assert(p.CharacterMovement.stops==2 and #actions==2)
                """)

    def test_guard_station_order_survives_brief_missing_owner_fields(self):
        for reply in ('deploy', 'ready'):
            for change in ('p.Controller=nil', 'p.PlayerState=nil', 'p.Controller,p.PlayerState=nil,nil',
                           'pc.Pawn=nil;tick();pc.Pawn=p;p.Controller=nil'):
                with self.subTest(reply=reply, change=change):
                    run = self.start()
                    run(f"""
                        tick();tick({{F7=true}});service.stationReply(pc,'scout_flier|{reply}')
                        {change};tick({{F6=true}})
                        p.Controller,p.PlayerState=pc,ps
                        p.CharacterMovement.Velocity.X=-500
                        tick();tick({{F6=true}})
                        assert(p.CharacterMovement.stops==1 and p.CharacterMovement.Velocity.X==-500)
                        assert(not pc:IsMoveInputIgnored() and label.text:find('Shrike'))
                        assert(#actions==1 and actions[1]=='VEHICLE_ACTION|scout_flier|0')
                    """)

    def test_guard_station_owner_gap_rejects_foreign_or_late_returns(self):
        for change in ('p.Controller=object()', 'p.PlayerState=object()', 'p.Controller=nil;p.PlayerState=object()',
                       'p.PlayerState=nil;p.Controller=object()', 'p.Controller=nil;p.world=object()',
                       'p.PlayerState=nil;p.authority=true', 'p.Controller=nil;tick();p.Controller=object()',
                       'p.Controller=nil;tick();p.Controller=pc;p.PlayerState=nil;tick(nil,.9)'):
            with self.subTest(change=change):
                run = self.start()
                run(f"""
                    tick();tick({{F7=true}});service.stationReply(pc,'scout_flier|deploy')
                    {change};tick()
                    p.Controller,p.PlayerState,p.world,p.authority=pc,ps,world,false
                    tick();tick({{F6=true}})
                    assert(p.CharacterMovement.stops==2 and #actions==2)
                """)

    def test_guard_station_hold_ends_when_the_station_is_lost(self):
        for leave in ("p.pos.X=15000", "env.powered=function()return false end", "ended=true"):
            with self.subTest(leave=leave):
                run = self.start("env.vehicle_rules={station_hold_ms=10000}")
                run(f"""
                    tick();assert(pc.moveHolds==1)
                    {leave};tick();assert(pc.moveHolds==0)
                    tick();assert(p.CharacterMovement.stops==1)
                """)

    def test_guard_after_the_pick_the_player_goes_anywhere(self):
        """vehicle-order-anywhere (host FIX) seen in the Starter: the order's line stays with the player off the station."""
        run = self.start()
        run("""
            tick();tick({F7=true});assert(label.text:find('Requesting Shrike'))
            service.stationReply(pc,'scout_flier|deploy')
            p.pos={X=15000,Y=0,Z=0};tick()
            assert(label.text:find('Deploying Shrike') and label.text:find('moved into it when it'))
            service.stationReply(pc,'scout_flier|unseated');tick()
            assert(label.text:find('Your vehicle waits on its pad'))
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|scout_flier|0'])

    def test_station_progress_and_denial_follow_only_the_current_order(self):
        run = self.start()
        run("""
            service.stationReply(pc,'scout_flier|ready')
            tick();tick({F7=true})
            service.stationReply(object(),'scout_flier|power')
            service.stationReply(pc,'scout_flier|foreign')
            service.stationReply(pc,'grav_cycle|flag')
            tick();assert(label.text:find('Requesting Shrike'))
            service.stationReply(pc,'scout_flier|deploy')
            tick();assert(label.text:find('Deploying Shrike'))
            service.stationReply(pc,'scout_flier|ready')
            service.stationReply(pc,'scout_flier|deploy')
            tick();assert(label.text:find('Boarding shortly'))
            service.stationReply(pc,'scout_flier|power')
            service.stationReply(pc,'scout_flier|ready')
            tick();assert(label.text:find('Restore base power'))
            tick(nil,3);assert(label.text:find('Vehicle station'))
            tick({F5=true});possess(vehicle(73,'grav_cycle'));tick()
            service.stationReply(pc,'grav_cycle|limit')
            tick();assert(label.text:find('Driver') and not label.text:find('limit'))
        """)

    def test_driver_health_is_canonical_fresh_and_terminal(self):
        run = self.start()
        run(r"""
            local v=vehicle(91,'scout_flier');possess(v)
            local function send(s)service.health(pc,s)end
            send('91|9|1|1500');tick()
            service.health(object(),'91|9|2|1500')
            for _,s in ipairs({'','0|1|1|5','92|9|1|1500','091|9|1|1500','91|09|1|1500',
                 '91|9|01|1500','91|9|1|01500','91|9|1|1500\n','91|9|1|1500|','91|9|1|1500\0',
                 '91|+9|1|1500','91|9|-1|1500','91|9|0.5|1500','91|9|11|10','91|9|0|0',
                 '91|9|2|100001','91|100000000|1|1500','91|99999999999999999999|1|5'}) do send(s) end
            tick();assert(not label.text:find('Hull'))
            send('91|0|1500|1500');tick()
            assert(label.text:find('Hull 1500/1500') and label.text:find('Driver') and not label.text:find('Home exit'))
            send('91|3|700|1500');send('91|2|1000|1500');send('91|3|0|1500');send('91|4|250|1000')
            tick(nil,7);assert(label.text:find('Hull 700/1500'))
            send('91|3|700|1500');tick(nil,7);assert(label.text:find('Hull 700/1500'))
            send('91|2|500|1500');tick(nil,6);assert(not label.text:find('Hull'))
            send('91|3|700|1500');tick();assert(label.text:find('Hull 700/1500'))
            send('91|4|0|1500');send('91|5|10|1500');tick(nil,.01)
            assert(label.text:find('Hull destroyed'))
            tick(nil,3);send('91|6|1500|1500');tick();assert(not label.text:find('Hull'))
            assert(not actions[1])
        """)

    def test_passenger_health_checks_identity_at_receipt_and_forgets_display_on_exit(self):
        run = self.start()
        run("""
            local car=crewVehicle(634,'assault_tank')
            local seat=ride(634);tick()
            local function forged()service.health(pc,'634|9|0|3000')end
            for _,pair in ipairs({{env,'player'},{ps,'bIsSpectator'},{ps,'bOnlySpectator'},{ps,'r_bDead'},
                                 {pc,'remote'},{pc,'authority'}}) do
             local t,key=pair[1],pair[2];local was=t[key];t[key]=not was;forged();t[key]=was
            end
            ps.r_TeamId=1;forged();ps.r_TeamId=2
            pc.AcknowledgedPawn=p;forged();pc.AcknowledgedPawn=seat
            seat.RootComponent.socket='Other';forged();seat.RootComponent.socket='Passenger'
            local replacement=object();replacement.r_TeamId,replacement.r_bDead=2,false
            pc.PlayerState,seat.PlayerState=replacement,replacement;forged();pc.PlayerState,seat.PlayerState=ps,ps
            service.health(pc,'634|2|2010|3000');tick()
            assert(label.text:find('Passenger') and label.text:find('Hull 2010/3000') and not label.text:find('Backspace'))
            possess(p);forged();tick(nil,.01);assert(not label.text:find('Hull'))
            pc.AcknowledgedPawn=seat;possess(seat);tick();service.health(pc,'634|1|3000|3000');tick()
            assert(label.text:find('Passenger') and not label.text:find('Hull'))
            service.health(pc,'634|3|1990|3000');tick();assert(label.text:find('Hull 1990/3000'))
            pc.AcknowledgedPawn=nil;possess(vehicle(99999999,'grav_cycle'));tick(nil,.01)
            assert(not label.parent or not label.text:find('Hull'))
            tick();forged();assert(label.text:find('Driver') and not label.text:find('Hull'))
            service.health(pc,'99999999|99999999|100000|100000');tick()
            assert(label.text:find('Hull 100000/100000'))
            service.stop();forged();assert(not label.parent and not actions[1])
        """)

    def test_passenger_ack_speed_camera_and_exit_without_driver_input(self):
        run = self.start()
        run("""
            local car=crewVehicle(634,'assault_tank')
            local seat=ride(634);car.speed=2500
            pc.AcknowledgedPawn=p;tick();assert(not camera and not label.parent)
            assert(not service.hull(pc,seat))
            pc.AcknowledgedPawn=seat;tick({G=true})
            assert(service.hull(pc,seat)==car and not service.hull(pc,p) and not service.hull(nil,seat))
            assert(pc.target==camera and camera.RootComponent.parent==car.RootComponent)
            assert(label.text:find('Passenger') and label.text:find('90 km/h') and not label.text:find('thrust'))
            tick({G=true});tick({W=true,D=true,G=true},.4)
            assert(not car.input and not pc.rotation and #actions==0)
            pc.ignoreLook=true;tick({G=true},5);assert(not label.parent)
            pc.ignoreLook=false;tick({G=true});assert(#actions==0)
            tick();tick({G=true});tick({G=true});assert(#actions==1)
            service.stop();assert(camera.dead and pc.target==seat and not label.parent)
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|exit|634'])
        self.assertEqual([e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_BOUND|')],
                         ['VEHICLE_BOUND|634'] * 3)

    def test_f8_matches_rotated_host_hull_and_vertical_limits(self):
        # Same 90 degree pose as VehicleGroundTests. An infantry pawn at
        # the rear can reach the box while further from its pivot than 710 cm.
        for x, y, z, allowed in ((0, 705, 410, True), (0, 705, 411, False),
                                  (0, 706, 170, False), (521, 0, 0, False),
                                  (520, 0, 0, True), (0, 705, 170, True)):
            with self.subTest(offset=(x, y, z)):
                run = self.start('p.pos={X=15000,Y=0,Z=0}')
                run("""
                    v=crewVehicle(63,'assault_tank')
                    v.parts={{extent={X=465,Y=280,Z=120},z=50,yaw=90}}
                """)
                run(f"p.pos={{X=15000+({x}),Y={y},Z={z}}};tick();tick({{G=true}})")
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|63'] if allowed else [])

    def test_f8_uses_nearest_valid_surface_without_enabling_remote_or_invalid_boxes(self):
        run = self.start('p.pos={X=15000,Y=0,Z=0}')
        run("""
            local a=crewVehicle(11,'grav_cycle');a.pos.Y=140
            local b=crewVehicle(12,'assault_tank');b.pos.X=15650
            b.parts={{extent={X=10,Y=10,Z=10}},{x=-420,extent={X=160,Y=30,Z=50}}}
            local c=crewVehicle(13,'assault_tank');c.pos.X=16001
            c.parts={{x=-980,extent={X=160,Y=40,Z=50}}}
            local bad=crewVehicle(14,'grav_cycle')
            bad.parts={{owner=object(),extent={X=60,Y=20,Z=10}}}
            tick();assert(label.text:find('Beowulf'));tick({G=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|12'])

    def test_destroyed_driver_cannot_predict_thrust_or_turn_while_exit_retries(self):
        for role in ('scout_flier', 'grav_cycle', 'assault_tank'):
            with self.subTest(role=role):
                run = self.start()
                run(f"v=vehicle(91,'{role}');possess(v);tick()")
                run("""
                    service.health(pc,'91|1|0|1500')
                    pc.rotation,v.input,checkedDelta=nil,nil,nil
                    for _,dt in ipairs({.05,3}) do
                     tick({W=true,D=true,LeftShift=true},dt)
                     assert(not v.input and not pc.rotation and not checkedDelta)
                    end
                    tick();tick({G=true})
                    possess(vehicle(92,'scout_flier'));tick();tick({W=true,D=true},.05)
                    assert(pc.Pawn.input and pc.rotation.Yaw>0)
                """)
                self.assertEqual(self.actions(), ['VEHICLE_ACTION|exit|91'])

    def test_f8_skips_unavailable_seats_and_never_boards_a_changed_target(self):
        run = self.start('p.pos={X=15000,Y=0,Z=0}')
        run("""
            crewVehicle(1,'scout_flier')
            local enemy=crewVehicle(2,'grav_cycle');enemy.PlayerState.r_TeamId=1
            local fast=crewVehicle(3,'grav_cycle');fast.speed=401
            crewVehicle(4,'assault_tank');ride(4);possess(p)
            tick();tick({G=true});assert(not label and #actions==0)
            local first=crewVehicle(5,'grav_cycle');first.pos.X=15050
            tick();assert(label.text:find('Grav Cycle'))
            crewVehicle(6,'assault_tank');tick({G=true})
            assert(#actions==0 and label.text:find('Beowulf'))
            tick();tick({G=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|board|6'])

    def test_owner_restart_recovers_walk_or_fall_for_every_seat(self):
        for role in ('grav_cycle', 'assault_tank', 'scout_flier'):
            for passenger in (False, True):
                if passenger and role == 'scout_flier':
                    continue
                for mode in (1, 3):
                    with self.subTest(role=role, passenger=passenger, mode=mode):
                        run = self.start(RESTART_FIXTURE)
                        run(f"restart('{role}', {str(passenger).lower()}, {mode})")
                        run("""
                            pc.AcknowledgedPawn=p;tick();assert(not camera and writes==0)
                            pc.AcknowledgedPawn=seat;tick()
                            assert(writes==1 and seat.CharacterMovement.MovementMode==goal)
                            assert(pc.target==camera and service.hull(pc,seat)==car)
                            assert(table.concat(events,' '):find('VEHICLE_BOUND|53',1,true))
                            tick();tick({W=true})
                            if goal==0 then assert(not car.input and not seat.input)
                            else assert(car.input and car.input.X>0) end
                            for i=1,40 do tick({},.5) end
                            assert(writes==1 and label.parent and pc.target==camera)
                            tick({G=true});assert(actions[1]=='VEHICLE_ACTION|exit|53')
                            service.stop();assert(camera.dead)
                        """)

    def test_owner_restart_requires_confirmed_local_possession_and_matching_fleet(self):
        for passenger in (True, False):
            for fault in ('seat.role=1', 'pc.remote=true', 'ps.r_bDead=true', 'ps.bOnlySpectator=true',
                          'env.player=false', 'pc.AcknowledgedPawn=nil', 'ps.PawnPrivate=p',
                          'seat.Controller=object()', 'visible[53].team=1', 'visible[53]=nil',
                          'seat.foreign=true', 'seat.CharacterMovement.MovementMode=4',
                          'seat.CharacterMovement.MovementMode=6', 'seat.CharacterMovement.owner=p',
                          'seat.CapsuleComponent=object()', 'seat.bReplicates=false'):
                with self.subTest(passenger=passenger, fault=fault):
                    run = self.start(RESTART_FIXTURE)
                    run("restart('assault_tank'," + str(passenger).lower() + ",3);" + fault)
                    run("tick();tick();assert(writes==0 and not camera and not car.input);service.stop()")
        for fault in ("seat.RootComponent.socket='Other'", "seat.RootComponent.parent=object()",
                      "visible[53].model.passengerAnchor=function()return object()end"):
            run = self.start(RESTART_FIXTURE)
            run("restart('grav_cycle',true,1);" + fault)
            run("tick();tick();assert(writes==0 and not camera and not car.input);service.stop()")

    def test_already_bound_occupants_never_need_restart_apis(self):
        for passenger in (False, True):
            run = self.start(RESTART_FIXTURE)
            run("restart('grav_cycle'," + str(passenger).lower() + ",1)")
            run('''
                seat.GetLocalRole=nil
                seat.CharacterMovement.MovementMode=goal
                tick();assert(pc.target==camera and service.hull(pc,seat)==car)
                seat.CharacterMovement.MovementMode=3
                tick();tick()
                assert(writes==0 and not service.hull(pc,seat))
                assert(not table.concat(events,','):find('VEHICLE_RESTART'))
                service.stop()
            ''')

    def test_owner_restart_never_fights_later_correction_or_retries_broken_native_call(self):
        for fault in ('', 'refuse=true', 'explode=true'):
            run = self.start(RESTART_FIXTURE + fault)
            run("""
                restart('scout_flier',false,3);tick()
                assert(writes==1)
                seat.CharacterMovement.MovementMode=3
                for i=1,20 do tick({W=true}) end
                assert(writes==1 and not car.input and not service.hull(pc,seat))
                assert(not camera or camera.dead)
                refuse,explode=false,false
                possess(p);tick()
                restart('grav_cycle',true,1);tick()
                assert(writes==2 and service.hull(pc,seat)==car)
                service.stop()
            """)

    def test_passenger_waits_for_replicated_movement_and_keeps_ride_past_timeout(self):
        run = self.start()
        run("""
            local car=crewVehicle(85,'grav_cycle')
            local seat=ride(85)
            pc.AcknowledgedPawn=seat
            seat.CharacterMovement.MovementMode=1
            tick();tick({G=true,W=true},.2)
            assert(not service.hull(pc,seat) and not camera and #actions==0)
            assert(#events==0 or not table.concat(events,' '):find('VEHICLE_BOUND'))
            seat.CharacterMovement.MovementMode=0
            tick({G=true});tick()
            assert(service.hull(pc,seat)==car and pc.target==camera and label.text:find('Passenger'))
            local original=camera
            for i=1,41 do tick({W=true,D=true},.5) end
            assert(camera==original and pc.target==original and not car.input and #actions==0)
            tick({G=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|exit|85'])
        self.assertEqual([e for e in self.lua.globals().events.values() if e.startswith('VEHICLE_BOUND|')],
                         ['VEHICLE_BOUND|85'] * 6)

    def test_passenger_attachment_loss_does_not_retake_view_or_exit_another_ride(self):
        run = self.start()
        run("""
            local car=crewVehicle(51,'grav_cycle')
            local seat=ride(51);tick();assert(camera and pc.target==camera)
            local first=camera
            seat.RootComponent.socket='Other';tick({G=true})
            assert(first.dead and pc.target==seat and not label.parent)
            seat.RootComponent.socket='Passenger';tick({G=true})
            assert(camera==first and pc.target==seat and #actions==0)
            local other=crewVehicle(52,'assault_tank')
            local second=ride(52);tick({G=true});assert(#actions==0)
            assert(camera~=first and camera.RootComponent.parent==other.RootComponent)
            tick();tick({G=true});tick({G=true})
            local external=object();pc.target=external;tick()
            assert(camera.dead and pc.target==external)
            tick();service.stop();assert(pc.target==external)
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|exit|52'])

    def test_spectators_dead_unfocused_and_nonlocal_players_never_purchase(self):
        run = self.start()
        run("""
            for _,pair in ipairs({{env,'player'},{ps,'bIsSpectator'},{ps,'bOnlySpectator'},{ps,'r_bDead'},
                {pc,'remote'},{pc,'authority'},{pc,'bShowMouseCursor'},{pc,'ignoreMove'},{pc,'ignoreLook'},
                {p,'bInitialized'}}) do
             local t,key=pair[1],pair[2];local previous=t[key]
             tick();t[key]=not previous;tick({F5=true},5);assert(not label.parent,key)
             t[key]=previous;tick({F5=true});assert(#actions==0,key)
            end
            tick();tick({F5=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|grav_cycle|0'])

    def test_only_focused_pilot_uses_frame_cadence_without_duplicate_input(self):
        run = self.start()
        run("""
            assert(delay==16)
            local v=vehicle(5,'scout_flier')
            local count=0
            function v:AddMovementInput(d,k,forced)
             assert(d.X>0 and k==1 and not forced)
             count=count+1
            end
            possess(v);tick();assert(delay==1)
            -- A high-refresh game thread consumes input on the next frame.
            for frame=1,165 do
             assert(delay<1000/165)
             tick({W=true},1/165)
             tick({W=true},0)
             assert(count==frame)
            end
            pc.ignoreMove=true;tick({W=true})
            assert(delay==16 and count==165)
            pc.ignoreMove=false;tick();assert(delay==1)
            possess(p);tick();assert(delay==16)
            crewVehicle(6,'grav_cycle');local proxy=ride(6);tick()
            assert(delay==16 and pc.Pawn==proxy)
        """)

    def test_shrike_pilot_keeps_a_clear_hull_while_backing_out(self):
        run = self.start()
        run("""
            local v=vehicle(84,'scout_flier');possess(v)
            local writes=0
            visible[84].pilotPose=function() writes=writes+1 end
            function pc:GetInputAnalogKeyState(key) return key.KeyName=='MouseY' and -20 or 0 end
            tick();tick()
            local before=writes
            blockTilt=true
            tick({S=true},.02)
            assert(writes==before,'pilot tilted into cover')
            assert(v.input.X<0 and not v.CharacterMovement.stopped)
            blockTilt=false
            tick({S=true},.02)
            assert(writes==before+1)
            loseSeat=true;v.input=nil
            tick({W=true},.02)
            assert(not v.input and writes==before+1)
        """)

    def test_shrike_mouse_turn_dive_and_pullout(self):
        run = self.start()
        run("""
            local v=vehicle(84,'scout_flier');possess(v)
            local angle
            visible[84].pilotPose=function(pawn,rot) assert(pawn==v);angle=rot end
            local mx,my=0,0
            function pc:GetInputAnalogKeyState(key)
             return key.KeyName=='MouseX' and mx or my
            end
            tick();tick()
            mx,my=10,-18
            for i=1,10 do tick({W=true},.02) end
            assert(v.input.Z<0 and pc.rotation.Yaw>0)
            assert(camera.RootComponent.rot.Roll>0 and camera.RootComponent.rot.Pitch<-12)
            assert(angle.Pitch>0 and angle.Roll>0 and angle.Yaw~=-90)
            mx,my=0,22
            for i=1,22 do tick({W=true},.02) end
            assert(v.input.Z>0 and camera.RootComponent.rot.Pitch>-12)
            service.stop()
        """)

    def test_shrike_controls_current_instance_only_and_cleanup_restores_view(self):
        run = self.start()
        run("""
            local other=vehicle(7,'scout_flier')
            local v=vehicle(84,'scout_flier');possess(v)
            tick({W=true,G=true});assert(not v.input and #actions==0)
            assert(pc.target==camera and camera.RootComponent.parent==v.RootComponent)
            assert(service.hull(pc,v)==v and not service.hull(pc,other))
            assert(label.text:find('Shrike') and not label.text:find('climb/dive'))
            tick();tick({W=true,SpaceBar=true,F5=true});assert(v.input.X>0 and v.input.Z>0 and not other.input)
            pc.ignoreMove=true;tick({G=true});assert(not label.parent)
            pc.ignoreMove=false;tick({G=true});assert(#actions==0)
            tick();tick({G=true});tick({G=true});assert(#actions==1)
            live=false;tick();service.stop()
            assert(not scheduled and not label.parent and camera.dead and pc.target==v)
            assert(drops==2 and groundReleased==1)
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|exit|84'])

    def test_spectator_and_unacknowledged_pilot_cannot_move_or_exit(self):
        run = self.start('env.player=false;ps.bIsSpectator=true')
        run("""
            local v=vehicle(73,'scout_flier');possess(v)
            tick();tick({W=true});tick({G=true})
            assert(not camera and not label and not v.input and #actions==0)
            env.player=true;ps.bIsSpectator=false;pc.AcknowledgedPawn=p
            tick();tick({W=true});tick({G=true})
            assert(not camera and (not label or not label.parent) and not v.input and #actions==0)
            pc.AcknowledgedPawn=v
            tick({G=true});assert(camera and pc.target==camera and #actions==0)
            tick();tick({G=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|exit|73'])

    def test_temporary_player_state_loss_disarms_the_seat_without_dropping_peer_meshes(self):
        run = self.start()
        run("""
            local v=vehicle(91,'scout_flier');possess(v);tick()
            service.health(pc,'91|0|1500|1500');tick()
            assert(label.text:find('Hull 1500/1500'))
            pc.PlayerState=nil;tick({W=true,G=true})
            assert(not label.parent and not service.hull(pc,v) and drops==0)
            pc.PlayerState=ps;ps.world=object();tick({W=true,G=true})
            assert(not label.parent and not service.hull(pc,v) and drops==0)
            ps.world=nil;tick()
            assert(service.hull(pc,v)==v and label.parent and not label.text:find('Hull'))
            service.health(pc,'91|1|900|1500');tick()
            assert(label.text:find('Hull 900/1500') and drops==0 and #actions==0)
        """)

    def test_control_confirmation_requires_a_bound_pilot_and_survives_menu(self):
        run = self.start()
        run("""
            local function count()
             local n=0
             for _,e in ipairs(events) do if e:match('^VEHICLE_BOUND') then
              assert(e=='VEHICLE_BOUND|91');n=n+1
             end end
             return n
            end
            local v=vehicle(91,'scout_flier');possess(v)
            pc.AcknowledgedPawn=p;tick();assert(count()==0)
            pc.AcknowledgedPawn=v;v.CharacterMovement.MovementMode=3;tick();assert(count()==0)
            v.CharacterMovement.MovementMode=5;tick();tick();assert(count()==1)
            pc.bShowMouseCursor=true;tick({G=true},5);assert(count()==2 and #actions==0)
            visible[91]=nil;tick(nil,6);assert(count()==2)
            pc.bShowMouseCursor=false;tick(nil,6);assert(count()==2)
        """)

    def test_spectator_role_precedes_replicated_flags_during_possession(self):
        run = self.start('env.player=false')
        run("""
            local v=vehicle(55,'scout_flier');possess(v)
            tick();tick({W=true});tick({G=true})
            assert(not label and not v.input and #actions==0)
            assert(not camera and pc.target==v,'spectator role must block camera before PlayerState flags arrive')
        """)

    def test_dead_player_with_stale_possession_cannot_acquire_vehicle_camera(self):
        run = self.start('ps.r_bDead=true')
        run("""
            local v=vehicle(61,'scout_flier');possess(v)
            tick();tick({W=true});tick({G=true})
            assert(not label and not v.input and #actions==0)
            assert(not camera and pc.target==v,'dead player must not acquire a camera')
        """)

    def test_opposing_vehicle_does_not_show_driver_hud_or_take_input(self):
        run = self.start('ps.r_TeamId=1')
        run("""
            local v=vehicle(35,'scout_flier');possess(v)
            tick();tick({W=true});tick({G=true})
            assert(not camera and not v.input and #actions==0)
            assert(not label,'opposing replica showed driver HUD')
        """)

    def test_local_turn_ignores_only_the_current_hulls_attached_crew(self):
        # The host disables parked bodies' collision, but bActorEnableCollision
        # isn't a replicated property. Run the real pilot and hull sweep with
        # synthetic overlap results that honour the native ignore list.
        self.crew_turn('model')

    def test_guard_the_crew_on_the_hulls_capsule_is_left_out_of_the_turn(self):
        """FIX(vehicle-rider-seat) T3BackEndServer#1288, #1121: a newer host seats the riders' bodies on the hull's own
        capsule, at Driver and Passenger; the Starter's own sweeps leave them out there as on the model."""
        self.crew_turn('car')

    def test_undo_proof_the_capsule_crew_guard_fails_without_its_fix(self):
        """vehicle-rider-seat (T3BackEndServer#1288): the guard fails with the Starter's crew taken from the model only."""
        undo = (
            ("      if seat=='driver' or (seat=='passenger' and secondSeat(r,team)) then\n",
             "      if (seat=='driver' and holder==r.actor) or (seat=='passenger' and secondSeat(r,team)) then\n"),
            ("        local parked=env.infantry(body) and not valid(body.Controller)\n",
             "        local parked=holder==r.actor and env.infantry(body) and not valid(body.Controller)\n"),
        )
        for old, new in undo:
            with self.subTest(old=old):
                source = (RUNTIME / 'vehicle_station.lua').read_text('utf-8')
                self.assertEqual(source.count(old), 1, old)
                RUNTIME_SOURCE_OVERRIDE['vehicle_station.lua'] = source.replace(old, new)
                try:
                    result = unittest.TestResult()
                    VehicleClientTests('test_guard_the_crew_on_the_hulls_capsule_is_left_out_of_the_turn').run(result)
                finally:
                    RUNTIME_SOURCE_OVERRIDE.pop('vehicle_station.lua', None)
                self.assertTrue(result.failures or result.errors, 'the crew guard passed without: ' + old)

    def crew_turn(self, holder):
        run = self.start("""
            local boxHook
            function RegisterHook(path,before,after)
             if path:find('BoxTrace') then boxHook=after end
             return 1,2
            end
            function UnregisterHook() end
            local function ref(x)return {get=function()return x end}end
            function sys:BoxTraceMultiForObjects(who,a,b,e,r,types,complex,ignore)
             assert(who==car and complex)
             ignored={}
             for _,v in ipairs(ignore) do ignored[v]=true end
             local rows={}
             for _,v in ipairs(obstacles) do
              if not ignored[v] and (v==wall or types[3]==2) then rows[#rows+1]=v.RootComponent end
             end
             local hits={GetArrayNum=function()return #rows end}
             function hits:ForEach(fn)
              for i,c in ipairs(rows) do fn(i,ref({Component={Get=function()return c end}})) end
             end
             boxHook(ref(sys),ref(#rows>0),ref(who),nil,nil,nil,nil,nil,nil,nil,nil,ref(hits))
             return #rows>0
            end
            modules.ground=function(ctx)
             local _,remove,sweep=realGround(ctx)
             return function()return 0 end,remove,sweep
            end
            local bind=modules.spawn
            modules.spawn=function(ctx)
             local service=bind(ctx)
             local raw=service.bind_replica
             function service.bind_replica(p)
              local r=raw(p)
              local box=object()
              function box:GetOwner()return p end
              function box:K2_GetComponentRotation()return {Pitch=0,Yaw=0,Roll=0} end
              function box:K2_GetComponentLocation()return p:K2_GetActorLocation()end
              r.boxes={{component=box,extent={X=70,Y=70,Z=40}}}
              return r
             end
             return service
            end
        """)
        self.lua.globals().realGround = self.lua.execute((RUNTIME / 'vehicle_ground.lua').read_text('utf8'))
        run("""
            car=vehicle(61,'assault_tank');possess(car)
            car.CapsuleComponent=car.RootComponent
            function car.RootComponent:GetOwner()return car end
            function car.RootComponent:GetCollisionObjectType()return 2 end
            local model=visible[61].actor
            local holder=HOLDER
            local root=holder.RootComponent
            root.AttachChildren={GetArrayNum=function(self)return #self end}
            env.infantry=function(v)return v==p or v.foot==true end
            function body(socket,foot)
             local v,c=object(),object()
             v.RootComponent,v.CapsuleComponent,v.bReplicates,v.foot=c,c,true,foot
             function v:GetClass()return {GetFullName=function()return 'Class /Script/Engine.Character' end}end
             function v:GetAttachParentActor()return holder end
             c.parent,c.socket=root,socket
             function c:GetOwner()return v end
             function c:GetAttachParent()return self.parent end
             function c:GetAttachSocketName()return {ToString=function()return self.socket end}end
             function c:GetCollisionObjectType()return v==wall and 0 or 2 end
             function c:GetCollisionEnabled()return 1 end
             function c:GetCollisionResponseToChannel(ch)assert(ch==2);return 2 end
             if socket then table.insert(root.AttachChildren,c) end
             return v
            end
            pilot,passenger,proxy=body('Driver',true),body('Passenger',true),body('Passenger',false)
            wall,other=body(nil,false),body(nil,true)
            obstacles={pilot,passenger,proxy}
            tick();tick({D=true},.04)
            assert(not car.CharacterMovement.stopped and pc.rotation.Yaw>0,table.concat(events,','))
            assert(ignored[pilot] and ignored[passenger] and ignored[proxy] and ignored[car])
            function blocked(v)
             obstacles={pilot,passenger,proxy,v}
             tick({A=true},.06)
             assert(pc.rotation.Yaw==0 and not ignored[v],'the refused turn was made')
            end
            blocked(wall);blocked(other)
            -- A stale child on a different hull, or a new player at the
            -- same location, must immediately obstruct our next turn.
            passenger.RootComponent.parent=object();blocked(passenger)
            passenger.RootComponent.parent=root
            proxy.RootComponent.socket='Other';blocked(proxy)
            proxy.RootComponent.socket='Passenger'
            pilot.Controller=object();blocked(pilot)
            assert(not table.concat(events,','):find('trace_unavailable',1,true))
            service.stop()
        """.replace('HOLDER', holder))

    def test_a_walking_player_never_stops_the_local_prediction_but_a_wall_does(self):
        # FIX(vehicle-crowd-clear) #1036: the Starter predicts as the host decides: players and bots never stop a
        # driven hull, straight or turning; the host clears them out of it.
        # The host disables parked bodies' collision, but bActorEnableCollision
        # isn't a replicated property. Run the real pilot and hull sweep with
        # synthetic overlap results that honour the native ignore list.
        run = self.start("""
            local boxHook
            function RegisterHook(path,before,after)
             if path:find('BoxTrace') then boxHook=after end
             return 1,2
            end
            function UnregisterHook() end
            local function ref(x)return {get=function()return x end}end
            function sys:BoxTraceMultiForObjects(who,a,b,e,r,types,complex,ignore)
             assert(who==car and complex)
             ignored={}
             for _,v in ipairs(ignore) do ignored[v]=true end
             local rows={}
             for _,v in ipairs(obstacles) do
              if not ignored[v] and (v==wall or types[3]==2) then rows[#rows+1]=v.RootComponent end
             end
             local hits={GetArrayNum=function()return #rows end}
             function hits:ForEach(fn)
              for i,c in ipairs(rows) do fn(i,ref({Component={Get=function()return c end}})) end
             end
             boxHook(ref(sys),ref(#rows>0),ref(who),nil,nil,nil,nil,nil,nil,nil,nil,ref(hits))
             return #rows>0
            end
            modules.ground=function(ctx)
             local _,remove,sweep=realGround(ctx)
             return function()return 0 end,remove,sweep
            end
            local bind=modules.spawn
            modules.spawn=function(ctx)
             local service=bind(ctx)
             local raw=service.bind_replica
             function service.bind_replica(p)
              local r=raw(p)
              local box=object()
              function box:GetOwner()return p end
              function box:K2_GetComponentRotation()return {Pitch=0,Yaw=0,Roll=0} end
              function box:K2_GetComponentLocation()return p:K2_GetActorLocation()end
              r.boxes={{component=box,extent={X=70,Y=70,Z=40}}}
              return r
             end
             return service
            end
        """)
        self.lua.globals().realGround = self.lua.execute((RUNTIME / 'vehicle_ground.lua').read_text('utf8'))
        run("""
            car=vehicle(61,'assault_tank');possess(car)
            car.CapsuleComponent=car.RootComponent
            function car.RootComponent:GetOwner()return car end
            function car.RootComponent:GetCollisionObjectType()return 2 end
            local model=visible[61].actor
            local root=model.RootComponent
            root.AttachChildren={GetArrayNum=function(self)return #self end}
            env.infantry=function(v)return v==p or v.foot==true end
            function body(socket,foot)
             local v,c=object(),object()
             v.RootComponent,v.CapsuleComponent,v.bReplicates,v.foot=c,c,true,foot
             function v:GetClass()return {GetFullName=function()return 'Class /Script/Engine.Character' end}end
             function v:GetAttachParentActor()return model end
             c.parent,c.socket=root,socket
             function c:GetOwner()return v end
             function c:GetAttachParent()return self.parent end
             function c:GetAttachSocketName()return {ToString=function()return self.socket end}end
             function c:GetCollisionObjectType()return v==wall and 0 or 2 end
             function c:GetCollisionEnabled()return 1 end
             function c:GetCollisionResponseToChannel(ch)assert(ch==2);return 2 end
             if socket then table.insert(root.AttachChildren,c) end
             return v
            end
            pilot,passenger,proxy=body('Driver',true),body('Passenger',true),body('Passenger',false)
            wall,player=body(nil,false),body(nil,true)
            player.CharacterMovement=object()
            obstacles={pilot,passenger,proxy,player}
            tick();tick({W=true},.04)
            assert(not car.CharacterMovement.stopped,'a player stopped a straight move: '..table.concat(events,','))
            tick({D=true},.04)
            assert(not car.CharacterMovement.stopped and pc.rotation.Yaw>0,'a player stopped a turn')
            obstacles={pilot,passenger,proxy,player,wall};car.input=nil
            tick({A=true},.06)
            assert(pc.rotation.Yaw==0 and not car.input,'a wall must still stop the hull')
            assert(not table.concat(events,','):find('trace_unavailable',1,true))
            service.stop()
        """)

    def test_stationary_tank_turn_checks_wall_before_yaw_and_can_reverse(self):
        run = self.start()
        run("""
            local tank=vehicle(300,'assault_tank');possess(tank)
            tank.yaw=179;tick()
            wall=true;tick({D=true},.05)
            assert(math.abs(turnDelta.yaw-2.9)<.0001 and not tank.CharacterMovement.stopped)
            assert(pc.rotation.Yaw==179)
            wall=false;tick({A=true},.05)
            assert(math.abs(turnDelta.yaw+2.9)<.0001 and math.abs(pc.rotation.Yaw-176.1)<.0001)
            -- Server corrected the previous turn. Do not accumulate the denied heading.
            tank.yaw=179;wall=true;tick({A=true},.05)
            assert(pc.rotation.Yaw==179)
            wall=false;tick({D=true},.05)
            assert(math.abs(turnDelta.yaw-2.9)<.0001)
            tick({G=true})
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|exit|300'])

    def test_tank_hover_backspace_exit_and_external_camera_survives_close(self):
        run = self.start()
        run("""
            local tank=vehicle(301,'assault_tank');possess(tank)
            tick();tick({W=true,SpaceBar=true});assert(tank.input.X>0)
            assert(label.text:find('Beowulf') and not label.text:find('Auto hover'))
            local external=object();pc.target=external;tick();assert(camera.dead)
            tick({G=true});tick({G=true})
            service.stop();tick();assert(not scheduled and pc.target==external and not label.parent)
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|exit|301'])

    def test_missing_hud_recovers_without_losing_input_or_duplicate_labels(self):
        run = self.start('noHud=true')
        run("""
            tick({F7=true});assert(not label)
            noHud=false
            for i=1,22 do tick() end
            assert(label and label.parent);local first=label
            tick();assert(label==first)
            service.stop();service.stop();tick()
            assert(not first.parent and not scheduled)
        """)
        self.assertEqual(self.actions(), ['VEHICLE_ACTION|scout_flier|0'])
