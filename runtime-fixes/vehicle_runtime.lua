-- One fleet per owned network world on maps carrying the verified TA station and vehicle pair.
return function(env)
 local rows,world,valid=env.rows,env.world,env.valid
 -- FIX(vehicle-rule-scale) T3FrontEndClient#258: keep settings in gameplay units even for metre-based models.
 -- Depends on: the fleet rule_cm from asset_pack_contract and the shared vehicle runtime.
 local choices=assert(rows.vehicles).choices
 env.ruleCm=rows.vehicles.rule_cm
 if env.ruleCm~=nil then assert(env.ruleCm>0 and env.ruleCm<math.huge,'vehicle rule scale') end
 local function module(name)
  return assert(loadfile(env.directory..'vehicle_'..name..'.lua'))()
 end
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local worldName=world:GetFullName()
 function env.worldMatches(w)
  return same(w,world) and w:GetFullName()==worldName and valid(env.gs)
      and same(env.gs:GetWorld(),world) and env.gs:HasAuthority()==env.host
 end
 -- FIX(vehicle-prematch-order) backend #907: stations open only in live play. Retail respawns every pawn
 -- when play starts, and an order held across that crashed the client (exit 3, Blueshift TA, test .011).
 -- Depends on: the replicated r_GameplayPhaseInfo tag (WaitingForPlayers/WaitingArea/WaitingShip before
 -- play) read the same way on host and client; vehicle_host and vehicle_client refusing when this is false.
 local livePhases={['GamePhase.GameplayStartPhase']=true,['GamePhase.OvertimePhase']=true,['GamePhase.SuddenDeath']=true}
 function env.matchLive()
  local gs=env.gs
  if not (valid(gs) and same(gs:GetWorld(),world)) then return false end
  local ok,live=pcall(function()
   return gs:HasMatchEnded()==false and livePhases[gs.r_GameplayPhaseInfo.Phase.TagName:ToString()]==true
  end)
  return ok and live==true
 end
 assert(env.worldMatches(world) and env.scope():IsServer(world)==env.host,'vehicle network world required')
 local shapes=env.shapes or assert(loadfile(env.directory..'asset_pack_shapes.lua'))()
 env.shapes=shapes
 -- FIX(asset-pack-neutral-team) #1112: plain station and neutral actors are no vehicle station; count only pairs.
 -- Depends on: asset_pack_shapes.pack_actors returning the station pair count third.
 local actorCount,actorProblem,stationPairs=shapes.pack_actors(rows,env.actors)
 assert(actorCount,actorProblem)
 assert((stationPairs or 0)>0,'missing vehicle station pair')
 local byId={}
 for _,row in ipairs(env.actors) do byId[row.id]=row end
 local terminals={}
 -- FIX(vehicle-station-touch) #991: TA's own touch cylinder of each station (TrVehicleStation's Touch), placed the way
 -- every pack shape is, the same on the host and in the Starter.
 -- Depends on: asset_pack_contract writing rows.vehicles.touch with the station role's source_scale and pivot.
 local touchRole=assert(rows.vehicles.touch,'vehicle_station_touch_required')
 for _,row in ipairs(env.actors) do
  if row.role=='vehicle_station' then
   local pad=byId[row.linked]
   local touch=assert(shapes.world_shapes(touchRole,row.source_transform,rows.cm_per_unit),'vehicle_station_touch')[1]
   terminals[#terminals+1]={team=row.team,id=row.id,position=row.source_transform.position_cm,
             pad=pad,frame=assert(shapes.source_transform(pad.source_transform)),touch=touch}
  end
 end
 -- The station of this team whose touch cylinder a pawn's capsule reaches, or nil. Upright, as TA's are.
 function env.touching(p,team)
  if not valid(p) or not same(p:GetWorld(),world) then return end
  local capsule=p.CapsuleComponent
  if not valid(capsule) then return end
  local pos=p:K2_GetActorLocation()
  local radius,half=capsule:GetScaledCapsuleRadius(),capsule:GetScaledCapsuleHalfHeight()
  for _,t in ipairs(terminals) do
   local at=t.touch
   if t.team==team and (pos.X-at.location.X)^2+(pos.Y-at.location.Y)^2<=(at.radius+radius)^2
      and math.abs(pos.Z-at.location.Z)<=at.half_height+half then return t end
  end
 end
 function env.nearby(p,team)
  if not valid(p) or not same(p:GetWorld(),world) then return end
  local pos=p:K2_GetActorLocation()
  local best,limit=nil,450^2
  for _,t in ipairs(terminals) do
   if t.team==team then
    local at=t.position
    local distance=(pos.X-at[1])^2+(pos.Y-at[2])^2+(pos.Z-at[3])^2
    if distance<=limit then best,limit=t,distance end
   end
  end
  return best
 end
 env.fleet=module('fleet')(env,choices,module('model'))
 env.spawnFactory=module('spawn')
 -- FIX(vehicle-object-blocks-hull) #1180 [MUST STAY ACTIVE]: every ground, the host's and the Starter's, is told which
 -- characters are players or bots by the shared vehicle_hold.lua, so both stop a hull at any other character.
 -- Without that file the ground counts every character, as before.
 -- Depends on: vehicle_hold.lua's armored(); vehicle_ground.lua's walker() asking env.crowdBody.
 local ground=module('ground')
 local holdRead,holdRules=pcall(function() return module('hold')({valid=valid}) end)
 local armored=holdRead and type(holdRules)=='table' and holdRules.armored or nil
 function env.groundFactory(ctx,...)
  if armored and ctx.crowdBody==nil then ctx.crowdBody=armored end
  return ground(ctx,...)
 end
 -- FIX(vehicle-full-drive) #1037
 -- Depends on: env.vehicle_rules holding the same values on the host and the Starter; none keeps the simple drive.
 local hover=module('hover')
 env.flight=module('flight')
 -- FIX(vehicle-steep-face) T3BackEndServer#1037: a lobby's drive numbers that give no usable steepest face keep .65;
 -- that is said once: VEHICLE_STEEPEST_DEFAULT|role|why.
 -- Depends on: vehicle_hover.lua's steepestProblem.
 local steepestTold=false
 env.hoverFactory=function(role,floor,cmPerUnit,rule,lean)
  -- FIX(vehicle-turret-turns) #944: the map's pack rows reach the hover, for its seats' turns.
  -- Depends on: asset_pack_contract.role_gameplay carrying seat_turns() on rows.roles[role].turns.
  local h=hover(role,floor,env.ruleCm or cmPerUnit,rule,lean,env.vehicle_rules,env.flight,env.rows)
  if h.steepestProblem and not steepestTold and env.report then
   steepestTold=true
   env.report('VEHICLE_STEEPEST_DEFAULT|'..role..'|'..h.steepestProblem)
  end
  return h
 end
 -- FIX(vehicle-full-flight) #1037: nothing for a role that doesn't fly, with the simple drive, or in a match of a host
 -- from before this flight: one that has it always names its choices.
 -- Depends on: env.vehicle_rules, as above; gameplay_settings.py handing over the choices at their defaults too.
 env.flightFactory=function(role)
  local rules=env.vehicle_rules
  return rules and rules[role..'_cap_reset']~=nil and env.flight.of(role,rules) or nil
 end
 env.motion=module('motion')
 if env.host then
  env.seatFactory,env.poseFactory=module('seat'),module('pose')
 else
  env.controlsFactory,env.driverFactory,env.viewFactory=module('controls'),module('driver'),module('view')
  env.hud=module('hud')
 end
 -- FIX(vehicle-sight) T3BackEndServer#1205: each seat's chase camera, behind and above the hull, is
 -- one table for the Starter and the host: the Starter places its camera by it, the host aims the Grav Cycle gun at
 -- that camera's point (vehicle_mounts.lua sight()).
 -- Depends on: vehicle_view.lua placing and turning the camera only from boomFor and the look; vehicle_mounts.lua.
 -- FIX(vehicle-camera-ta) T3FrontEndClient#873: the camera is TA's (UTVehicle.VehicleCalcCamera, TrVehicle.GetCameraFocus,
 -- TribesGame.u/UTGame.u): a pivot at the mesh's ViewSocket plus the seat's CameraBaseOffset, fixed on the hull; from
 -- it the view's up axis times the seat's EyeHeight (110; LookForwardDist 0) and the view's direction times
 -- CameraOffset x SeatCameraScale (1.0). It looks exactly the view's way: no tilt. Without bRotateCameraUnderVehicle
 -- (Grav Cycle, Beowulf) looking up shortens the arm by (|d|-|dz|)/(|d|+|dz|). Pivots in TA units in the hull's frame:
 -- the TA-VEH pack's ViewSocket on Root, folded as the mounts are, plus CameraBaseOffset (-20,0,10), (-65,0,30),
 -- (-150,0,0). CameraLag (0.02 s) is not carried.
 -- Depends on: TA-VEH 2026.12.31.001's skeletons (vehicle_mounts.lua's digest); the body on the hull at zero, yaw -90.
 local unit=rows.cm_per_unit
 local function boom(px,py,pz,eye,arm,under)
  return {pivot={X=px*unit,Y=py*unit,Z=pz*unit},eye=eye*unit,arm=arm*unit,under=under,
          position={X=arm*unit,Y=0,Z=eye*unit},pitch=0}
 end
 env.boomFor={grav_cycle=boom(-9.7601,.6235,46.6719,110,-250,false),
              assault_tank=boom(-148.6044,.6621,170.4399,110,-500,false),
              scout_flier=boom(-155.6188,0,51.0463,110,-300,true)}
 -- FIX(vehicle-camera-framing) T3BackEndServer#1624: the Grav Cycle's chase camera frames the bike as DeadManWalking's TA
 -- stills do (the bike 29 to 34% of the picture's height, the rider's top 13 to 17% below the reticle; our 250 at 84
 -- degrees on a 16:9 picture gave about 42% and 20%). framing is the arm (cm; 250 x 42 / 31.5 TA units) that gives the middle
 -- of that (31.5%) on a 16:9 picture whose field of view is kept across. The Starter's camera goes straight
 -- back (or in) along the view line to frame it on the player's own screen shape (vehicle_view.lua framed()); the arm
 -- above (TA's 250) stays the host's, whose sight() aims along the same line. Shrike and Beowulf: no framing.
 -- Depends on: vehicle_view.lua framed(); boomArm() keeping the arm along the view line.
 env.boomFor.grav_cycle.framing=250*42/31.5*unit
 -- FIX(vehicle-camera-fov-84) T3BackEndServer#1642: no vehicle carries its own field of view; the Starter's chase camera
 -- is 84 degrees for every seat, as in .003 (DeadManWalking withdrew TA's per-vehicle values, #1624).
 -- Depends on: vehicle_view.lua setting 84 on every seat's chase camera.
 -- FIX(vehicle-pack-seat-frame) T3FrontEndClient#258
 -- Depends on: the paired reader folding Eye through the same model skeleton as the seat, in source units.
 -- A socket view sits at the eye itself. The look controls orientation independently of the hull.
 for _,choice in ipairs(choices) do
  if choice.eye then
   local l,k=choice.eye.location,choice.spec.scale
   local b=boom(0,0,0,0,0,true)
   b.pivot={X=l[1]*k,Y=l[2]*k,Z=l[3]*k}
   if not choice.spec.forward_x then b.pivot.X,b.pivot.Y=b.pivot.Y,-b.pivot.X end
   env.boomFor[choice.spec.role]=b
  end
 end
 -- vehicle-camera-ta: the arm from the pivot for a look this many degrees up (negative: down), along the look's
 -- heading (x) and up (z).
 function env.boomArm(b,pitch)
  local p=math.rad(pitch or 0)
  local dx,dz=b.arm*math.cos(p),b.arm*math.sin(p)
  if not b.under and dz<0 then
   local n=math.abs(b.arm)
   local k=(n-math.abs(dz))/(n+math.abs(dz))
   dx,dz=dx*k,dz*k
  end
  return dx-b.eye*math.sin(p),dz+b.eye*math.cos(p)
 end
 -- FIX(vehicle-camera-pivot) T3BackEndServer#1289: the pivot turns with the hull as it is drawn. TA's GetCameraFocus
 -- (UTGame.u) takes the ViewSocket and CameraBaseOffset >> Rotation, the hull's whole rotation, for every vehicle, so a
 -- hull nose down, nose up or banked carries its pivot along and keeps its place on the screen. drawn is the model's
 -- rotation on the hull's root (+Y ahead, yaw -90 when level): vehicle_pose.lua's h.drawn on the host, row.actor's
 -- root in the Starter (vehicle_view.lua). Without one, or with one that isn't three numbers, the level hull's pivot.
 -- Depends on: the body on the root at zero; the pivot in the hull's frame (x ahead, y right, z up); Unreal's rotator
 -- axes, as asset_pack_shapes.lua's rotator_quat turns.
 function env.boomPivot(b,drawn)
  local v=b.pivot or {X=0,Y=0,Z=0}
  if not drawn then return v end
  local P,Y,R=drawn.Pitch,drawn.Yaw,drawn.Roll
  local function real(n) return type(n)=='number' and n==n and math.abs(n)<=720 end
  if not (real(P) and real(Y) and real(R)) then return v end
  local sp,cp,sy,cy=math.sin(math.rad(P)),math.cos(math.rad(P)),math.sin(math.rad(Y)),math.cos(math.rad(Y))
  local sr,cr=math.sin(math.rad(R)),math.cos(math.rad(R))
  local x,y,z=-v.Y,v.X,v.Z -- in the model's frame: +Y ahead, +X to the left
  return {X=x*cp*cy+y*(sr*sp*cy-cr*sy)-z*(cr*sp*cy+sr*sy),
          Y=x*cp*sy+y*(sr*sp*sy+cr*cy)+z*(cy*sr-cr*sp*sy),
          Z=x*sp-y*sr*cp+z*cr*cp}
 end
 env.station=module('station')(env)
 local service=module(env.host and 'host' or 'client')(env)
 local clock=StaticFindObject('/Script/Engine.Default__GameplayStatics')
 local running,closed,retries=true,false,0
 local function close()
  if closed then return true end
  running=false
  local ok,done,reason=pcall(service.close)
  if ok and done~=false then closed=true;return true end
  if retries==0 then env.report('VEHICLE_CLEANUP_PENDING|'..tostring(reason or done):sub(1,140)) end
  if env.host and retries<12 and env.worldMatches(world) then
   retries=retries+1
   ExecuteInGameThreadWithDelay(100,close)
  else
   env.report('VEHICLE_CLEANUP_INCOMPLETE')
  end
  return false
 end
 local function schedule()
  local ok,why=pcall(function()
   if not running then return end
   env.scope()
   if not env.worldMatches(world) or not env.live() then close();return end
   local now=clock:GetTimeSeconds(world)
   assert(type(now)=='number' and now>=0 and now<math.huge,'vehicle clock unavailable')
   -- Movement input is consumed once per frame. A 16 ms timer skips
   -- frames at high refresh rates, leaving the pilot braking under thrust.
   -- Keep the fleet scan and HUD throttled inside the viewer.
   local pilot=service.tick(now)
   local interval=env.host and 40 or (pilot and 1 or 16)
   assert(type(ExecuteInGameThreadWithDelay(interval,schedule))=='number','vehicle timer unavailable')
  end)
  if not ok then
   pcall(close)
   env.report('VEHICLE_UNAVAILABLE|'..tostring(why):sub(1,180))
   -- FIX(vehicle-runtime-restart) #1107: the caller may start vehicles again only after this stop cleaned up fully.
   -- Depends on: close() setting closed only once service.close() has released everything.
   if closed then service.failed=true end
  end
 end
 schedule()
 service.stop=close
 return service
end
