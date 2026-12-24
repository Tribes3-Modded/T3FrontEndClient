-- TA-VEH view (#879 backend, #258 Starter). Only for opted-in paired matches.
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env,world,view,probe)
 local valid=env.valid
 local active,attempted,closed,resume
 -- FIX(vehicle-exit-view) #749: the exit restore, armed by the pawn change or by the ride ending first.
 -- Depends on: restoreEyes below clearing these on a new ride, an error or close.
 local returning,checking,clockNow
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(a) return valid(a) and same(a:GetWorld(),world) end
 -- FIX(vehicle-driver-view) #258
 -- Depends on: The Starter role being known before replicated player flags, plus live possession and team checks.
 local function possessed(pc)
  if env.host or not env.player or not here(pc) or not pc:IsLocalPlayerController() or pc:HasAuthority() then return end
  local p,ps=pc.Pawn,pc.PlayerState
  if here(p) and here(ps) and not p:HasAuthority() and same(p.Controller,pc) and same(p.PlayerState,ps)
     and ps.r_bDead==false and not ps.bIsSpectator and not ps.bOnlySpectator then return p end
 end
 local function current(pc,p)
  local r,c=view.lookup(p)
  if not r and view.passengerRow then
   -- The possessed proxy is the view to restore. Follow only its verified hull.
   local seat=view.passengerRow(pc)
   if not seat or same(p,seat.pawn) then return end
   r,c=view.lookup(seat.pawn)
   if r~=seat then return end
  elseif not r or not same(p,r.pawn) then return end
  local car=r.pawn
  if here(car) and not car:HasAuthority() and valid(car.RootComponent)
     and r.id and env.boomFor[r.role] and here(r.actor)
     and same(c,r.actor.RootComponent) and same(r.actor:GetOwner(),car)
     and (r.team==1 or r.team==2) and r.team==pc.PlayerState.r_TeamId
     and r.hull and valid(r.hull.body) and #r.hull.boxes>0
     and valid(car.CharacterMovement) and car.CharacterMovement.MovementMode==5 then return r end
 end
 local function release()
  local s=active
  active=nil
  if not s or not here(s.camera) then return end
  -- Only restore our own view. A death camera, menu or manual switch wins.
  local ok,why=pcall(function()
   local p=possessed(s.pc)
   if p and same(s.pc.PlayerState,s.ps) and same(s.pc:GetViewTarget(),s.camera) then
    s.pc:SetViewTargetWithBlend(p,0,0,0,false)
    -- FIX(vehicle-exit-view) #749: the host can end the ride (seat row, parked hull) a tick
    -- before the client sees the infantry pawn. Arm the restore now, for the pawn change.
    -- Depends on: our own chase camera still being the view target when the ride ends.
    if same(p,s.pawn) then returning={pc=s.pc,ps=s.ps,team=s.team,pawn=s.pawn,armed=clockNow} end
   end
  end)
  s.camera:K2_DestroyActor()
  if not ok then env.report('VEHICLE_VIEW_ERROR|'..tostring(why):sub(1,160)) end
 end
 local function open(pc,p,r)
  env.signature('/Script/Engine.PlayerController:SetViewTargetWithBlend',{{'NewViewTarget','ObjectProperty',0},
   {'BlendTime','FloatProperty',8},{'BlendFunc','ByteProperty',12},{'BlendExp','FloatProperty',16},
   {'bLockOutgoing','BoolProperty',20}})
  env.signature('/Script/Engine.SceneComponent:K2_AttachToComponent',{{'Parent','ObjectProperty',0},
   {'SocketName','NameProperty',8},{'LocationRule','EnumProperty',16},{'RotationRule','EnumProperty',17},
   {'ScaleRule','EnumProperty',18},{'bWeldSimulatedBodies','BoolProperty',19},{'ReturnValue','BoolProperty',20}})
  local cls=StaticFindObject('/Script/Engine.CameraActor')
  assert(valid(cls) and cls:GetFullName()=='Class /Script/Engine.CameraActor','no_chase_camera')
  local boom=env.boomFor[r.role]
  active={pc=pc,ps=pc.PlayerState,pawn=p,actor=r.actor,id=r.id,team=r.team,role=r.role,
          car=r.pawn,root=r.pawn.RootComponent,
          localPilot=same(p,r.pawn) and r.actor.bReplicates==false and type(r.pilotPose)=='function'}
  local camera=world:SpawnActor(cls,r.pawn:K2_GetActorLocation(),{Pitch=0,Yaw=0,Roll=0})
  active.camera=camera
  assert(here(camera),'bad_chase_camera')
  camera:SetActorEnableCollision(false)
  -- The displayed mesh has its own basis and banking. Follow the pilot's yaw instead.
  local root=camera.RootComponent
  assert(root:K2_AttachToComponent(active.root,FName('None'),2,2,2,false),'chase_camera_attach')
  root:K2_SetRelativeLocation(boom.position,false,{},true)
  root:K2_SetRelativeRotation({Pitch=boom.pitch,Yaw=0,Roll=0},false,{},true)
  camera.CameraComponent:SetFieldOfView(84)
  assert(same(possessed(pc),p) and same(pc:GetViewTarget(),p) and current(pc,p)==r,'occupant_changed')
  pc:SetViewTargetWithBlend(camera,0,0,0,false)
  assert(same(pc:GetViewTarget(),camera),'chase_camera_rejected')
  env.report('VEHICLE_VIEW|bound|'..r.id)
 end
 -- Only this ride's exact view can authorize fire. Another camera may
 -- share its parent, for example while a spectator view takes over.
 function view.chaseActive(pc,r)
  local s=active
  return s and r and same(s.pc,pc) and same(s.ps,pc.PlayerState) and same(s.pawn,pc.Pawn)
      and s.id==r.id and s.team==r.team and s.role==r.role and same(s.actor,r.actor)
      and here(s.camera) and same(pc:GetViewTarget(),s.camera)
      and same(s.car,r.pawn) and same(s.root,r.pawn.RootComponent)
      and same(s.camera.RootComponent:GetAttachParent(),s.root)
 end
 function view.flight(pc,r,pitch,bank)
  if r.role~='scout_flier' or not view.chaseActive(pc,r) then return end
  local boom=env.boomFor[r.role]
  local x,z=boom.position.X,boom.position.Z
  local angle=math.rad(pitch)
  active.boom={X=x*math.cos(angle)-z*math.sin(angle),Z=x*math.sin(angle)+z*math.cos(angle)}
  if not probe then
   active.camera.RootComponent:K2_SetRelativeLocation({X=active.boom.X,Y=0,Z=active.boom.Z},false,{},true)
  end
  active.camera.RootComponent:K2_SetRelativeRotation(
    {Pitch=boom.pitch+pitch,Yaw=0,Roll=bank*.22},false,{},true)
 end
 local function clearance(s,now)
  local boom=s.boom or env.boomFor[s.role].position
  local at=s.car:K2_GetActorLocation()
  local yaw=math.rad(s.car:K2_GetActorRotation().Yaw)
  local function cast(x,z)
   local t=probe(s.car,at,{X=at.X+math.cos(yaw)*x,Y=at.Y+math.sin(yaw)*x,Z=at.Z+z})
   assert(type(t)=='number' and t>=0 and t<=1,'bad view clearance')
   return t
  end
  local t=cast(boom.X,boom.Z)
  if t<1 then t=math.max(0,t-3/math.sqrt(boom.X^2+boom.Z^2)) end
  -- Pull in immediately, ease out in 200 ms. Retain full height at
  -- a wall only if the higher placement is clear of overhangs too.
  if s.fraction and now>=s.time then t=math.min(t,s.fraction+(now-s.time)*5) end
  local x,z=boom.X*t,boom.Z*t
  if t<1 and boom.Z>0 and cast(x,boom.Z)==1 then z=boom.Z end
  return t,x,z
 end
 local function adjust(pc,p,r,now)
  if not probe or not active then return end
  local s=active
  local ok,t,x,z=pcall(clearance,s,now)
  if active~=s then return end
  if not (view.chaseActive(pc,r) and same(possessed(pc),p) and current(pc,p)==r) then return release() end
  if not ok then
   if not s.warned then
    s.warned=true
    env.report('VEHICLE_VIEW_PROBE_SKIPPED|'..tostring(t):sub(1,120))
   end
   return
  end
  local boom=env.boomFor[s.role].position
  if (s.x or boom.X)~=x or (s.z or boom.Z)~=z then
   s.camera.RootComponent:K2_SetRelativeLocation({X=x,Y=0,Z=z},false,{},true)
  end
  s.fraction,s.time,s.x,s.z=t,now,x,z
 end
 -- A brief PlayerState reference gap destroys our camera and disarms
 -- the gun. Allow one rebind only on the same ride when the engine has
 -- returned to the seat pawn. Losing possession or another view wins.
 local function stateGap(s,pc)
  if not (env.player and same(pc,s.pc) and here(pc) and pc:IsLocalPlayerController()
    and not pc:HasAuthority() and here(s.pawn) and same(pc.Pawn,s.pawn)
    and same(s.pawn.Controller,pc) and not s.pawn:HasAuthority() and here(s.ps)
    and s.ps.r_bDead==false and not s.ps.bIsSpectator and not s.ps.bOnlySpectator
    and s.ps.r_TeamId==s.team) then return false end
  local a,b=pc.PlayerState,s.pawn.PlayerState
  return (not valid(a) and same(b,s.ps)) or (not valid(b) and same(a,s.ps))
 end
 -- FIX(vehicle-exit-view) Starter #258, backend #906, #749
 -- Depends on: the same live local owner acknowledging the infantry pawn after possession,
 -- and TopPlayerController.IsThirdPerson/ToggleThirdPerson; GetCameraLocation and
 -- GetPawnViewLocation for the check line.
 -- A third/first cycle refreshes the native body and gun as well as the camera.
 -- Each exit reports once: VEHICLE_EXIT_VIEW|restored|... or |skipped|<reason>.
 local function note(s,outcome)
  if s.noted then return end
  s.noted=true
  env.report('VEHICLE_EXIT_VIEW|'..outcome)
 end
 local function restoreEyes(pc,p,now)
  local s=returning
  if not s then return end
  local function skip(why) returning=nil;note(s,'skipped|'..why) end
  if not same(pc,s.pc) then return skip('controller') end
  if not here(s.ps) or (valid(pc.PlayerState) and not same(pc.PlayerState,s.ps)) then return skip('player_state') end
  if s.ps.r_bDead~=false then return skip('dead') end
  if s.ps.bIsSpectator or s.ps.bOnlySpectator then return skip('spectator') end
  if s.ps.r_TeamId~=s.team then return skip('team') end
  if not s.at then
   -- Armed when the ride ended: wait for the pawn change. Still seated after 10 s is not an exit.
   if valid(pc.Pawn) and same(pc.Pawn,s.pawn) then
    if now<s.armed or now-s.armed>10 then returning=nil end
    return
   end
   s.at=now
  end
  if now<s.at or now-s.at>3 then return skip('timeout|'..(s.waiting or 'pawn')) end
  if not p or same(p,s.pawn) then s.waiting='pawn';return end
  if not env.infantry(p) then return skip('not_infantry') end
  if s.body and not same(p,s.body) then return skip('other_body') end
  s.body=p
  local target=pc:GetViewTarget()
  if valid(target) and not same(target,p) and not same(target,s.pawn) then return skip('other_view') end
  if not same(target,p) then s.waiting='view_target';return end
  if not same(pc.AcknowledgedPawn,p) then s.waiting='acknowledged';return end
  if not same(s.ps.PawnPrivate,p) then s.waiting='player_state_pawn';return end
  if not p.bInitialized then s.waiting='initialized';return end
  if pc.bShowMouseCursor then s.waiting='cursor';return end
  if pc:IsLookInputIgnored() then s.waiting='look_ignored';return end
  -- Wait one complete tick for the possession restart to settle.
  if not s.ready then s.ready=true;return end
  returning=nil
  env.signature('/Script/Topaz.TopPlayerController:IsThirdPerson',{{'ReturnValue','BoolProperty',0}})
  env.signature('/Script/Topaz.TopPlayerController:ToggleThirdPerson',{})
  if pc:IsThirdPerson()~=false then return note(s,'skipped|third_person') end
  pc:ToggleThirdPerson()
  if pc:IsThirdPerson()~=true then return note(s,'skipped|toggle_no_effect') end
  if not (same(possessed(pc),p) and same(pc:GetViewTarget(),p)) then return note(s,'skipped|changed_during_toggle') end
  pc:ToggleThirdPerson()
  -- Check one tick later what the player sees, so a live test settles a body that didn't refresh.
  checking={s=s,pc=pc,p=p,at=now}
 end
 local function checkEyes(pc,now)
  local c=checking
  if not c or now<=c.at then return end
  checking=nil
  local function bit(v) return v==true and '1' or v==false and '0' or '?' end
  local ok,third,cm,noSee=pcall(function()
   env.signature('/Script/Engine.PlayerCameraManager:GetCameraLocation',{{'ReturnValue','StructProperty',0}})
   env.signature('/Script/Engine.Pawn:GetPawnViewLocation',{{'ReturnValue','StructProperty',0}})
   local a,b=pc.PlayerCameraManager:GetCameraLocation(),c.p:GetPawnViewLocation()
   local d=math.sqrt((a.X-b.X)^2+(a.Y-b.Y)^2+(a.Z-b.Z)^2)
   local mesh,noSee=c.p.Mesh,nil
   if valid(mesh) then noSee=mesh.bOwnerNoSee end
   return pc:IsThirdPerson(),math.floor(d+.5),noSee
  end)
  if not ok then return note(c.s,'restored|check_unavailable') end
  if not same(possessed(pc),c.p) then return note(c.s,'restored|check_changed') end
  note(c.s,'restored|third='..bit(third)..'|camera_cm='..tostring(cm)..'|body_hidden='..bit(noSee))
 end
 -- FIX(vehicle-pilot-camera-handoff) backend #926, Starter #258
 -- Depends on: vehicle_fleet.lookup returning only the unique verified model for this pawn.
 -- The camera is attached to the pawn, not its temporary pilot mesh. When
 -- that mesh is retired keep the existing camera only on the original seat.
 local function handoff(s,pc,p,r,now)
  if not (same(pc,s.pc) and same(pc.PlayerState,s.ps) and s.ps.r_TeamId==s.team
     and same(p,s.pawn) and same(p,s.car) and same(pc.AcknowledgedPawn,p)
     and same(s.ps.PawnPrivate,p) and same(p.RootComponent,s.root)
     and here(s.camera) and same(pc:GetViewTarget(),s.camera)
     and same(s.camera.RootComponent:GetAttachParent(),s.root)) then return false end
  if s.waitAt and (now<s.waitAt or now-s.waitAt>1) then return false end
  if not r then
   -- While the replacement is incomplete the fleet has no row, so the
   -- normal seat tick disarms fire and discards the previous hull reading.
   if valid(s.actor) or view.lookup(p) then return false end
   s.waitAt=s.waitAt or now
   return true
  end
  if s.id~=r.id or s.team~=r.team or s.role~=r.role or not same(r.pawn,p)
     or r.actor.bReplicates~=true or r.pilotPose then return false end
  s.actor,s.localPilot,s.waitAt=r.actor,false,nil
  return true
 end
 local function update(pc,now)
  local p=possessed(pc)
  local old=active
  if old and same(old.pc,pc) and here(pc) and not same(pc.Pawn,old.pawn) then
   local target=pc:GetViewTarget()
   if not valid(target) or same(target,old.camera) or same(target,old.pawn) or same(target,pc.Pawn) then
    returning={pc=pc,ps=old.ps,team=old.team,pawn=old.pawn,armed=now,at=now}
   else
    note({},'skipped|other_view_at_exit')
   end
  end
  local prior=resume
  resume=nil
  if not p then
   if active and stateGap(active,pc) and here(active.camera) and same(pc:GetViewTarget(),active.camera) then
    active.lostAt=now
    resume=active
   elseif prior and stateGap(prior,pc) and now>=prior.lostAt and now-prior.lostAt<=1 then
    local target=pc:GetViewTarget()
    if not valid(target) or same(target,prior.pawn) then resume=prior end
   end
   return release()
  end
  if not same(p,attempted) then attempted=nil;prior=nil end
  if not active and attempted and not prior then return end
  local r=current(pc,p)
  if prior and not (r and now>=prior.lostAt and now-prior.lostAt<=1
     and same(prior.pc,pc) and same(prior.ps,pc.PlayerState) and same(prior.pawn,p)
     and prior.id==r.id and prior.role==r.role and prior.team==r.team
     and same(prior.actor,r.actor) and same(prior.car,r.pawn)
     and same(prior.root,r.pawn.RootComponent)) then return end
  local s=active
  if s then
   if s.localPilot and (not r or s.waitAt or not same(s.actor,r.actor)) then
    if not handoff(s,pc,p,r,now) then return release() end
    if not r then return end
   end
   if not view.chaseActive(pc,r) then return release() end
   return adjust(pc,p,r,now)
  end
  -- Possession may be ahead of the client's replicated acknowledgement.
  -- Do not consume the single chase-camera attempt against the old pawn.
  local known,ack=pcall(function()return pc.AcknowledgedPawn end)
  if known and ack~=nil and not same(ack,p) then return end
  if not r or pc.bShowMouseCursor or pc:IsMoveInputIgnored() or pc:IsLookInputIgnored() then return end
  local clock=StaticFindObject('/Script/Engine.Default__GameplayStatics')
  if not valid(clock) or clock:IsGamePaused(world) then return end
  env.signature('/Script/Engine.Controller:GetViewTarget',{{'ReturnValue','ObjectProperty',0}})
  -- FIX(vehicle-delayed-view-target) backend #926, Starter #258
  -- Depends on: the same-seat checks and original lostAt deadline above.
  -- PlayerState can settle before the engine clears the destroyed camera.
  -- Wait through an empty target only. A live foreign view ends recovery.
  local target=pc:GetViewTarget()
  if prior and not valid(target) then resume=prior;return end
  if not same(target,p) then return end
  attempted=p
  returning,checking=nil,nil
  open(pc,p,r)
  adjust(pc,p,r,now)
 end
 local function tick(pc,now)
  if closed then return end
  env.scope()
  clockNow=now
  local ok,why=pcall(update,pc,now)
  if ok and returning and not active then ok,why=pcall(function()restoreEyes(pc,possessed(pc),now)end) end
  if ok and checking and not active then ok,why=pcall(checkEyes,pc,now) end
  if not ok then
   release()
   if returning then note(returning,'skipped|error') end
   resume,returning,checking=nil,nil,nil
   env.report('VEHICLE_VIEW_ERROR|'..tostring(why):sub(1,160))
  end
 end
 -- FIX(vehicle-exit-view-after-stop) #1107 [MUST STAY ACTIVE]: a ride that ends as the vehicles stop (an error, the
 -- match, leaving) still gets its exit view: the restore already armed runs on its own timer to the end, under the
 -- same checks and time limits as before. Dropping it left the camera in the body (GS01, Dec 24).
 -- Depends on: release() arming the restore for our own view; restoreEyes() and checkEyes() ending it themselves;
 -- env.live() saying when this world is gone.
 local function finish()
  local clock=StaticFindObject('/Script/Engine.Default__GameplayStatics')
  local function step()
   local s=returning or checking and checking.s
   if not s then return end
   local ok,why=pcall(function()
    env.scope()
    if not env.live() then
     returning,checking=nil,nil
     return note(s,'skipped|world')
    end
    local now=clock:GetTimeSeconds(world)
    assert(type(now)=='number' and now>=0 and now<math.huge,'vehicle clock unavailable')
    clockNow=now
    if returning then restoreEyes(s.pc,possessed(s.pc),now) end
    if checking then checkEyes(checking.pc,now) end
   end)
   if not ok then
    returning,checking=nil,nil
    note(s,'skipped|error')
    env.report('VEHICLE_VIEW_ERROR|'..tostring(why):sub(1,160))
   elseif returning or checking then
    ExecuteInGameThreadWithDelay(16,step)
   end
  end
  step()
 end
 local function close()
  if closed then return end
  env.scope()
  release()
  closed,resume=true,nil
  finish()
 end
 return {tick=tick,close=close}
end
