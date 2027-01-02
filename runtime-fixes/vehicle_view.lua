-- TA-VEH view (#879 backend, #258 Starter). Only for opted-in paired matches.
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env,world,view,probe)
 local valid=env.valid
 local active,attempted,closed,resume
 local shapeSaid -- vehicle-camera-screen-shape: the kept 16:9 picture is reported once a match
local framedSaid -- vehicle-camera-framing: each framing (axis, screen, arm) is reported once a match
local defaultSaid -- vehicle-view-default-shape: the camera manager's 16:9 default is reported once a match
 -- vehicle-ride-wait-view: the seat pawn a waiting camera was opened for (one per seat).
 local waitTried
 -- FIX(vehicle-exit-view) #749: the exit restore, armed by the pawn change or by the ride ending first.
 -- Depends on: restoreEyes below clearing these on a new ride, an error or close.
 local returning,checking,clockNow
 -- vehicle-exit-view-settle: a first-person switch we owe after leaving the game in third person.
 local owed
 -- FIX(vehicle-exit-view-any-ride) T3BackEndServer#1107: the seat the player last held, with or without a chase
 -- camera. When the player leaves it for another body within SEAT_S s of last holding it, and no chase camera of
 -- ours armed the exit view, the exit view is armed now: an exit before the camera switched, a ride the host ended
 -- after the camera had gone, or a stop of the vehicles while seated with no camera all get the same restore.
 -- Depends on: view.lookup and view.passengerRow naming the seat (vehicle_station.lua); restoreEyes() taking a
 -- returning record armed at the pawn change (at=now) or, on a stop while seated, waiting for it (armed only).
 local seat
 -- vehicle-exit-view-before: the player's view on foot, last read before the ride (third: true in third person).
 local footView,busy,footError
 local SEAT_S=1
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(a) return valid(a) and same(a:GetWorld(),world) end
 -- FIX(vehicle-view-switch) T3BackEndServer#1626: the engine's own switch to a newly possessed pawn is held off while
 -- a ride is on and while the view after it is put right (vehicle_client.lua's view.viewHold), so the seat pawn's eye
 -- point (inside the seated body) and the body before it is ready are never drawn. A ride's camera stays on screen
 -- through the change of pawn (release()); from it the view goes straight to the next seat's camera (open()) or, once
 -- the body is ready, to its eyes (restoreEyes(): after the settle and the one cycle, or at the hold's deadline); a
 -- kept camera nothing takes over goes after SEAT_S s (tick()). A restore that stops for any reason gives the view to
 -- the body (leave()). Without the hold (an unwritable flag) every switch is as before.
 -- Depends on: view.viewHold's get/take/give/peek; steady(), restoreEyes() and the ride's checks taking the kept camera
 -- for the body; FTViewTarget.CheckViewTarget falling back to the pawn when a kept camera is gone.
 local function holding(pc) local v=view.viewHold;return v and v.get(pc) end
 local function give(pc,to) local v=view.viewHold;if v then v.give(pc,to) end end
 -- Our last chase camera, still on screen through a change of pawn.
 local function kept(pc)
  local h=holding(pc)
  if h and h.why=='between' and h.mine and here(h.on) and same(pc:GetViewTarget(),h.on) then return h.on end
 end
 -- What a new ride's camera switches from instead of the pawn: the body a boarding kept, or a kept camera.
 local function keptFor(pc)
  local h=holding(pc)
  if h and (h.why=='board' or h.why=='between') and valid(h.on) and same(pc:GetViewTarget(),h.on) then return h.on end
 end
 -- A restore that ends: the body gets the view from a kept camera; with no live body the engine has it; a seat pawn's
 -- view waits for that seat's camera (tick() bounds that wait; finish() ends it once the vehicles have stopped).
 local possessed
 local function leave(pc)
  local h=holding(pc)
  if not (h and h.why=='between') then return end
  local read,p=pcall(function() return possessed(pc) end)
  p=read and p or nil
  if p and not env.infantry(p) then return end
  give(pc,p)
 end
 -- FIX(vehicle-driver-view) #258
 -- Depends on: The Starter role being known before replicated player flags, plus live possession and team checks.
 function possessed(pc)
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
 -- FIX(vehicle-exit-view-after-stop) T3BackEndServer#1377: close can beat the first tick on foot.
 -- Depends on: possession, player state, the view and finish() checking both acknowledgements.
 local function stoppedOnFoot(s,p,reason)
  -- A wreck can clear the camera or the old seat before the new target arrives (#749, #813).
  -- Wait for restoreEyes to see the acknowledged infantry body. Never replace another live view.
  if not clockNow or returning or checking or owed or not here(s.pc) or not here(s.ps)
     or not same(s.pc.PlayerState,s.ps) or s.ps.r_TeamId~=s.team then return end
  local target=s.pc:GetViewTarget()
  if valid(target) and not same(target,p) and not same(target,s.pawn) then return end
  if (p and not same(p,s.pawn) and env.infantry(p)) or (not p and not valid(s.pc.Pawn)) then
   returning={pc=s.pc,ps=s.ps,team=s.team,pawn=s.pawn,body=p,armed=clockNow,at=clockNow}
   env.report('VEHICLE_RIDE_END|'..tostring(s.id)..'|seen='..reason)
  end
 end
 local function release(stopping)
  local s=active
  active=nil
  if not s then return end
  local h=holding(s.pc)
  if not here(s.camera) then
   -- vehicle-view-switch: nothing of ours is on screen; the engine's fallback has the view and its switch comes back.
   if h and h.why=='ride' then give(s.pc) end
   if stopping and not valid(s.camera) then stoppedOnFoot(s,possessed(s.pc),'camera_gone') end
   return
  end
  -- Only restore our own view. A death camera, menu or manual switch wins.
  local keep
  local ok,why=pcall(function()
   local p=possessed(s.pc)
   -- vehicle-view-switch: a short gap with no pawn (alive, not spectating) keeps the camera too; tick() bounds it.
   local ps=s.pc.PlayerState
   if not p and not stopping and h and h.why=='ride' and not valid(s.pc.Pawn) and same(ps,s.ps) and ps.r_bDead==false
      and not ps.bIsSpectator and not ps.bOnlySpectator and same(s.pc:GetViewTarget(),s.camera) then keep=true end
   if p and same(s.pc.PlayerState,s.ps) and same(s.pc:GetViewTarget(),s.camera) then
    -- vehicle-view-switch: held, the camera stays on screen through the change of pawn, for the exit's restore or the
    -- next seat's camera to take over.
    keep=not stopping and h and h.why=='ride'
    if not keep then s.pc:SetViewTargetWithBlend(p,0,0,0,false) end
    -- FIX(vehicle-exit-view) #749: the host can end the ride (seat row, parked hull) a tick
    -- before the client sees the infantry pawn. Arm the restore now, for the pawn change.
    -- Depends on: our own chase camera still being the view target when the ride ends.
    if clockNow and same(p,s.pawn) then
     returning={pc=s.pc,ps=s.ps,team=s.team,pawn=s.pawn,armed=clockNow}
     env.report('VEHICLE_RIDE_END|'..tostring(s.id)..'|seen=ride_ended')
    end
   end
   if stopping then stoppedOnFoot(s,p,'pawn_changed') end
  end)
  -- vehicle-view-switch: not kept (a death or spectator view: no possessed pawn; a stop): the camera goes and the
  -- ride's hold is given back at once, before any respawn.
  if not (keep and view.viewHold.take(s.pc,'between',s.camera,true,clockNow)) then
   s.camera:K2_DestroyActor()
   h=holding(s.pc)
   if h and h.why=='ride' then give(s.pc) end
  end
  if not ok then env.report('VEHICLE_VIEW_ERROR|'..tostring(why):sub(1,160)) end
 end
 -- FIX(vehicle-ride-wait-view) T3BackEndServer#1231: with the host's seat (view.awaiting) and no model bound yet, the
 -- chase camera opens behind the hull at once (VEHICLE_VIEW|waiting) and the ride takes it over when its row binds
 -- (VEHICLE_VIEW|bound); GS01 .005 showed the body's own view for the whole wait, up to 15 s.
 -- Depends on: view.awaiting() (vehicle_client.lua) naming this pawn, role and id; the camera hanging from the pawn,
 -- which is the hull the row's pawn will be.
 -- FIX(vehicle-camera-framing) T3BackEndServer#1624: a seat whose boom has a framing gets its arm for this player's
 -- screen at each opening (a boarding, a seat change): the picture's height angle follows the axis the game keeps the
 -- field of view on (LocalPlayer.AspectRatioAxisConstraint: 0 height, 1 width, 2 the longer side), and the arm is the
 -- framing's 16:9 arm times 16:9's height tangent over this screen's. Width kept: the 84 degrees go across the screen,
 -- so the height tangent is tan(42) times height over width. Height kept (axis 0, and axis 2 on a screen taller than
 -- wide): UE5 turns the 84 degrees into a height angle through the camera's own AspectRatio (tan(42) over it, for both
 -- axes; r.UseLegacyMaintainYFOVViewMatrix off, the default), not the screen's; .002 took the whole 84 degrees as the
 -- height there and put the camera at 360 on a 3440x1440 screen, and only the rider's back showed. A window resized
 -- during a ride is taken at the next opening. Unreadable, or an odd size, is 16:9. One line says what was read.
 -- The longer arm needs the wall check (clearance(), the ground's box sweep against walls and terrain): with no probe
 -- (this player is the host) the camera stays at TA's arm, as before (wall_check=0 in the line).
 -- Depends on: vehicle_runtime.lua's boomFor framing; SetFieldOfView(84); our camera not held to 16:9 (freeShape);
 -- clearance() pulling the camera in before a wall on any arm.
 local FOV_TAN=math.tan(math.rad(42)) -- half of 84 degrees
 local function framed(pc,boom,role,camera)
  if not boom.framing then return boom end
  local axis,w,h
  pcall(function()
   local a=pc.Player.AspectRatioAxisConstraint
   if a==0 or a==1 or a==2 then axis=a end
  end)
  pcall(function()
   local size=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary'):GetViewportSize(pc)
   local x,y=tonumber(size.X),tonumber(size.Y)
   if x and y and x>=320 and y>=200 and x/y>=.5 and x/y<=4 then w,h=x,y end
  end)
  local aspect
  pcall(function()
   local c=camera.CameraComponent
   if not valid(c) then return end
   local a=tonumber(c.AspectRatio)
   if a and a>=.5 and a<=4 then aspect=a end
  end)
  local tall=axis==0 or axis==2 and w and w<h
  local tangent=FOV_TAN*9/16
  if tall then tangent=FOV_TAN/(aspect or 16/9)
  elseif axis and w then tangent=FOV_TAN*h/w end
  local arm=probe and -boom.framing*(FOV_TAN*9/16)/tangent or boom.arm
  local copy={}
  for k,v in pairs(boom) do copy[k]=v end
  copy.arm,copy.position=arm,{X=arm,Y=boom.position.Y,Z=boom.position.Z}
  local line=role..'|axis='..tostring(axis or 'unread')..'|viewport='..(w and (math.floor(w)..'x'..math.floor(h)) or 'unread')
             ..'|aspect='..(aspect and ('%.2f'):format(aspect) or 'unread')
             ..'|arm='..math.floor(-arm+.5)..(probe and '' or '|wall_check=0')
  framedSaid=framedSaid or {}
  if not framedSaid[line] then framedSaid[line]=true;env.report('VEHICLE_VIEW_FRAME|'..line) end
  return copy
 end
 -- The ride's boom: its own framing, or the shared one.
 local function boomOf(s) return s.frame or env.boomFor[s.role] end
 local function open(pc,p,r,wait)
  env.signature('/Script/Engine.PlayerController:SetViewTargetWithBlend',{{'NewViewTarget','ObjectProperty',0},
   {'BlendTime','FloatProperty',8},{'BlendFunc','ByteProperty',12},{'BlendExp','FloatProperty',16},
   {'bLockOutgoing','BoolProperty',20}})
  env.signature('/Script/Engine.SceneComponent:K2_AttachToComponent',{{'Parent','ObjectProperty',0},
   {'SocketName','NameProperty',8},{'LocationRule','EnumProperty',16},{'RotationRule','EnumProperty',17},
   {'ScaleRule','EnumProperty',18},{'bWeldSimulatedBodies','BoolProperty',19},{'ReturnValue','BoolProperty',20}})
  local cls=StaticFindObject('/Script/Engine.CameraActor')
  assert(valid(cls) and cls:GetFullName()=='Class /Script/Engine.CameraActor','no_chase_camera')
  local seat=r or wait
  -- FIX(vehicle-passenger-receipt) T3BackEndServer#1231: a passenger waits behind the hull its seat is attached to.
  -- Depends on: vehicle_client.lua putting that hull in the wait (seatWait.hull) from the host's passenger receipt.
  local car=r and r.pawn or (wait.hull and same(p:GetAttachParentActor(),wait.hull) and wait.hull) or p
  local boom=assert(env.boomFor[seat.role],'no_chase_boom')
  active={pc=pc,ps=pc.PlayerState,pawn=p,actor=r and r.actor,id=seat.id,team=seat.team,role=seat.role,
          car=car,root=car.RootComponent,waiting=not r,model=r and r.model,frame=boom,
          localPilot=r and same(p,r.pawn) and r.actor.bReplicates==false and type(r.pilotPose)=='function' or false}
  local camera=world:SpawnActor(cls,car:K2_GetActorLocation(),{Pitch=0,Yaw=0,Roll=0})
  active.camera=camera
  assert(here(camera),'bad_chase_camera')
  -- vehicle-camera-framing: once the camera is there, for its own AspectRatio.
  boom=framed(pc,boom,seat.role,camera)
  active.frame=boom
  camera:SetActorEnableCollision(false)
  -- The displayed mesh has its own basis and banking. Follow the pilot's yaw instead.
  local root=camera.RootComponent
  assert(root:K2_AttachToComponent(active.root,FName('None'),2,2,2,false),'chase_camera_attach')
  local pv=boom.pivot or {X=0,Y=0,Z=0}
  root:K2_SetRelativeLocation({X=pv.X+boom.position.X,Y=pv.Y,Z=pv.Z+boom.position.Z},false,{},true)
  -- vehicle-camera-pivot: the arm it was placed with, for a new attitude of the hull (adjust()).
  active.arm={boom.position.X,boom.position.Z}
  root:K2_SetRelativeRotation({Pitch=boom.pitch,Yaw=0,Roll=0},false,{},true)
  -- FIX(vehicle-camera-fov-84) T3BackEndServer#1642: every seat's view is 84 degrees, as in .003; DeadManWalking
  -- withdrew TA's per-vehicle field of view (#1624). One value, the engine's count: .004 passed assert's message too,
  -- the engine refused the call and no seat had a chase camera.
  -- Depends on: SetFieldOfView taking one parameter (UE 5.3 CameraComponent.h).
  camera.CameraComponent:SetFieldOfView(84) -- vehicle-camera-fov-84
  -- FIX(vehicle-camera-screen-shape) T3FrontEndClient#891: a ride's view keeps the screen's own shape, as on foot; the
  -- engine sets bConstrainAspectRatio on every CameraActor (CameraActor.cpp), which drew a 16:9 picture with bars at
  -- the sides of a wider screen and changed the picture size at each boarding and exit.
  -- Depends on: the chase camera being our own CameraActor, and its CameraComponent's BlueprintReadWrite
  -- bConstrainAspectRatio (UE 5.3 CameraComponent.h). A failed write costs the bars only, never the ride view.
  local function freeShape()
   camera.CameraComponent.bConstrainAspectRatio=false
   return camera.CameraComponent.bConstrainAspectRatio==false
  end
  pcall(freeShape)
  assert(same(possessed(pc),p) and (same(pc:GetViewTarget(),p) or keptFor(pc)) and (r and current(pc,p)==r
         or not r and view.awaiting(pc,p,clockNow)==wait),'occupant_changed')
  pc:SetViewTargetWithBlend(camera,0,0,0,false)
  assert(same(pc:GetViewTarget(),camera),'chase_camera_rejected')
  -- vehicle-view-switch: straight from the eyes or the last seat's camera; the ride holds the engine's switch off.
  if view.viewHold then view.viewHold.take(pc,'ride',nil,false,clockNow) end
  -- Confirm the activated component once. Retry only if activation left the view constrained.
  local shaped,free=pcall(function()
   return camera.CameraComponent.bConstrainAspectRatio==false or freeShape()
  end)
  if not (shaped and free) and not shapeSaid then shapeSaid=true;env.report('VEHICLE_VIEW_SHAPE|kept_16_9') end
  env.report('VEHICLE_VIEW|'..(r and 'bound|' or 'waiting|')..seat.id)
 end
 -- FIX(vehicle-view-open-fails) T3BackEndServer#1642: a chase camera that fails to open keeps nothing on screen of
 -- ours: the camera goes and the boarding's or the ride's hold is given to the seat pawn, so the engine's own view is
 -- drawn, as before the hold. In .004 the boarding's hold kept the body on screen for the whole ride.
 -- Depends on: release(true) removing the camera and giving the view to the pawn; view.viewHold.give switching from
 -- what the hold kept; tick() reporting the error (the one attempt per pawn stays).
 local function opened(pc,p,r,wait)
  local ok,why=pcall(open,pc,p,r,wait)
  if ok then return end
  release(true)
  local h=holding(pc)
  if h and (h.why=='board' or h.why=='ride') then give(pc,p) end -- vehicle-view-open-fails
  error(why,0)
 end
 -- FIX(vehicle-view-default-shape) T3BackEndServer#1642: no 16:9 bars at any moment of a ride. A view target with no
 -- camera of its own (the body a hold keeps on screen, a seat pawn when the chase camera can't open) is drawn with the
 -- camera manager's defaults (APlayerCameraManager bDefaultConstrainAspectRatio, DefaultAspectRatio): 16:9 with bars
 -- on a wider screen, seen in .004 at 3440x1440. While a vehicle view or hold is ours (our camera, a hold, a restore
 -- or check of ours, a seat of ours) that default is off; it is put back as soon as none is: after the
 -- exit, a death or another view, at the stop or error once the last restore ends, and on an error here. Only a
 -- default that was on is touched; that is said once a match.
 -- Depends on: tick() and finish()'s step() calling keep(); vehicle_client.lua's view.viewHold.take() calling
 -- view.defaultShape().
 local freed
 local function freeDefault(pc)
  if freed then return end
  local m=pc.PlayerCameraManager
  if not here(m) or m.bDefaultConstrainAspectRatio~=true then return end
  m.bDefaultConstrainAspectRatio=false
  freed=m
  if not defaultSaid then defaultSaid=true;env.report('VEHICLE_VIEW_SHAPE|default_16_9') end
 end
 local function putBack()
  local m=freed
  freed=nil
  if valid(m) then pcall(function() m.bDefaultConstrainAspectRatio=true end) end -- vehicle-view-default-shape
 end
 local function keep(pc)
  local ok=pcall(function()
   -- After close() only a restore still running is ours; its timer puts the default back when it ends.
   if returning or checking then return freeDefault(pc) end
   if closed then return putBack() end
   local p=possessed(pc)
   -- A seat of ours: the one this view follows, or the pawn whose chase camera or wait view it tried (one that could
   -- not open leaves that seat pawn on screen).
   local seated=p and (seat and same(p,seat.pawn) and same(pc,seat.pc) or same(p,attempted) or same(p,waitTried))
   if active or holding(pc) or seated then freeDefault(pc) else putBack() end
  end)
  if not ok then putBack() end
 end
 function view.defaultShape(pc) keep(pc) end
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
 -- FIX(vehicle-aim-said) T3BackEndServer#1205: what this player's screen centre is as a shot of vehicle id arrives, for
 -- the line beside the host's VEHICLE_AIM: the chase camera's world yaw and pitch, the hull pawn's yaw it hangs from,
 -- the heading sent as the control yaw and the look beside it. nil without this player's chase view of that vehicle.
 -- Depends on: active holding the ride's camera as the view target; vehicle_driver.lua sending the heading as the
 -- control rotation's yaw.
 function view.aimSeen(pc,id)
  local s=active
  if not (s and s.id==id and same(s.pc,pc) and here(s.camera) and same(pc:GetViewTarget(),s.camera)
          and valid(s.car)) then return end
  local cam,hull,sent=s.camera:K2_GetActorRotation(),s.car:K2_GetActorRotation(),pc:GetControlRotation()
  return cam.Yaw,cam.Pitch,hull.Yaw,sent.Yaw,s.look or 0
 end
 -- FIX(vehicle-view-steering) T3BackEndServer#1037: the camera goes around the hull to look this many degrees beside its
 -- heading. It keeps its distance and height.
 -- Depends on: clearance() probing that way; a new ride's camera starting straight behind the hull.
 -- FIX(vehicle-camera-ta) T3FrontEndClient#873: around the seat's pivot (boomFor's pivot), fixed on the hull, as TA's
 -- camera goes; look() and flight() take the arm from env.boomArm, clearance() probes from the pivot.
 -- Depends on: env.boomFor's pivot and env.boomArm (vehicle_runtime.lua).
 -- FIX(vehicle-camera-pivot) T3BackEndServer#1289: the pivot turns with the hull as this player sees it drawn, nose up,
 -- nose down and banked (TA's GetCameraFocus turns it by the hull's whole rotation), so the hull keeps its place on the
 -- screen; the host's sight() turns it by the attitude it draws. attitude() is the drawn rotation on the hull's root:
 -- row.actor's root, the host's model or pilotPose for a local pilot; nil while there is none (a waiting camera).
 -- Depends on: env.boomPivot (vehicle_runtime.lua); row.actor.RootComponent carrying the drawn attitude in the frame
 -- the camera hangs in (vehicle_client.lua drawn()); adjust() placing again when it changes.
 local function attitude(s)
  local c=valid(s.actor) and s.actor.RootComponent
  -- FIX(vehicle-pack-seat-frame) T3FrontEndClient#258
  -- Depends on: vehicle_runtime's hull-space Eye pivot and vehicle_model undoing the visual's basis.
  local r=valid(c) and c.RelativeRotation
  if r and s.model and s.model.bodyRotation then r=s.model.bodyRotation(r) end
  if r then return {Pitch=r.Pitch,Yaw=r.Yaw,Roll=r.Roll} end
 end
 local function turned(s)
  local d,n=s.drawn,attitude(s)
  if not d or not n then return (d==nil)~=(n==nil) end
  return d.Pitch~=n.Pitch or d.Yaw~=n.Yaw or d.Roll~=n.Roll
 end
 local function place(s,x,z)
  local a=math.rad(s.look or 0)
  s.drawn,s.arm=attitude(s),{x,z}
  local pv=env.boomPivot(env.boomFor[s.role],s.drawn)
  s.camera.RootComponent:K2_SetRelativeLocation({X=pv.X+x*math.cos(a),Y=pv.Y+x*math.sin(a),Z=pv.Z+z},false,{},true)
 end
 function view.flight(pc,r,pitch,bank)
  if r.role~='scout_flier' or not view.chaseActive(pc,r) then return end
  local boom=boomOf(active)
  local bx,bz=env.boomArm(boom,pitch)
  active.boom={X=bx,Z=bz}
  if not probe then place(active,bx,bz) end
  active.camera.RootComponent:K2_SetRelativeRotation(
    {Pitch=boom.pitch+pitch,Yaw=active.look or 0,Roll=bank*.22},false,{},true)
 end
 -- FIX(vehicle-view-pitch) T3BackEndServer#1104: looking up or down swings the camera around the hull the other way,
 -- at its distance, and turns it that way; the hull stays level.
 -- Depends on: clearance() probing toward s.boom; vehicle_driver.lua holding pitch within vehicle_hover.lua's view.
 function view.look(pc,r,degrees,pitch)
  pitch=pitch or 0
  if not view.chaseActive(pc,r) or degrees==(active.look or 0) and pitch==(active.lookPitch or 0) then return end
  local s=active
  local boom=boomOf(s) -- vehicle-camera-framing
  s.look,s.lookPitch=degrees,pitch
  local was=s.boom
  if pitch~=0 then
   local bx,bz=env.boomArm(boom,pitch)
   s.boom={X=bx,Z=bz}
  else
   s.boom=nil
  end
  if s.boom or was then
   local b,t=s.boom or boom.position,s.fraction or 1
   s.x,s.z=b.X*t,b.Z*t
  end
  place(s,s.x or boom.position.X,s.z or boom.position.Z)
  s.camera.RootComponent:K2_SetRelativeRotation({Pitch=boom.pitch+pitch,Yaw=degrees,Roll=0},false,{},true)
 end
 local function clearance(s,now)
  local boom=s.boom or boomOf(s).position -- vehicle-camera-framing
  if boom.X==0 and boom.Z==0 then return 1,0,0 end
  local at=s.car:K2_GetActorLocation()
  local hull=math.rad(s.car:K2_GetActorRotation().Yaw)
  local yaw=hull+math.rad(s.look or 0)
  -- vehicle-camera-ta: probe from the seat's pivot on the hull; vehicle-camera-pivot: turned with the hull as drawn.
  local pv=env.boomPivot(env.boomFor[s.role],attitude(s))
  at={X=at.X+pv.X*math.cos(hull)-pv.Y*math.sin(hull),Y=at.Y+pv.X*math.sin(hull)+pv.Y*math.cos(hull),Z=at.Z+pv.Z}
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
  if not active then return end
  -- vehicle-camera-pivot: a hull drawn at a new attitude carries the pivot, and the camera on its arm, along.
  if not probe then
   local s=active
   if s.arm and turned(s) then place(s,s.arm[1],s.arm[2]) end
   return
  end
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
  local boom=boomOf(s).position
  if (s.x or boom.X)~=x or (s.z or boom.Z)~=z or turned(s) then
   place(s,x,z)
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
 -- the body's place plus BaseEyeHeight for the check line.
 -- A third/first cycle refreshes the native body and gun as well as the camera.
 -- Each exit reports once: VEHICLE_EXIT_VIEW|restored|... or |skipped|<reason>.
 -- FIX(vehicle-exit-view-late-log) T3BackEndServer#1377: an exit whose hold ended unsettled (s.timedOut, the
 -- settle_timeout line) reports once the late watch is over, as one of two lines: late_restored|after_s=<seconds
 -- since the exit>|... when the view came right late, or the settle_timeout line with |late=<how the watch ended>
 -- when it never did. Before, both wrote settle_timeout at the hold's end.
 -- Depends on: vehicle-exit-view-late-settle setting s.timedOut instead of reporting at the hold's end, and ending
 -- the watch itself; clockNow being the time of the tick that ends it; s.at being the exit's time.
 local function note(s,outcome)
  if s.noted then return end
  s.noted=true
  local held=s.timedOut
  if held then
   local rest=outcome:match('^stopped|restored(.*)$') or outcome:match('^restored(.*)$')
   if rest then
    local after=clockNow and s.at and string.format('%.1f',math.max(0,clockNow-s.at)) or '?'
    outcome='late_restored|after_s='..after..rest
   else
    local why=outcome:match('^stopped|([^|]+)') or outcome:match('^skipped|([^|]+)') or outcome:match('^([^|]+)')
    -- Within the 400 characters of any exit line: the held values give way, never the reason.
    local tail='|late='..tostring(why or '?'):sub(1,40)
    outcome=held:sub(1,400-#tail)..tail
   end
  end
  env.report('VEHICLE_EXIT_VIEW|'..outcome:sub(1,400))
 end
 -- FIX(vehicle-exit-view-settle) #1107: after a ride ends the body is still attached, flying or without collision for a
 -- moment. A third/first switch in that moment left the camera in the chest. A cycle goes to real third person,
 -- waits until the body has settled (ours, detached, walking or falling, collision on) for SETTLE_TICKS ticks in a row,
 -- then goes back to first person and checks every CHECK_EVERY s for CHECK_S s. A check that sees the body unlike the
 -- player's own on foot or the camera away from the eyes starts the cycle again, up to CYCLES times. It never acts while
 -- the game is in third person on its own, nor once the pawn has changed, died, lost its initialization or another view
 -- (death or spectator camera) has the screen. Every probe is read on its own; one line gives the values and probe errors.
 -- FIX(vehicle-exit-view-no-flash) #749, T3FrontEndClient#813: the body first settles in first person with no switch,
 -- then gets exactly one cycle; the check runs after it, and only a view it finds wrong gets another. Each switch is a
 -- flash on screen (GS01 .003: four cycles, view right). One cycle is what puts the view right: GS01 .004 made the
 -- first one depend on the check and left the camera in the body, because nothing the check reads differs for that
 -- fault (camera 2 cm from the eyes, body_hidden=0 and on_foot=0 both in a right view and in that one).
 -- Depends on: vehicle-exit-view-settle's cycle repairing the view; checkEyes() for any repeat.
 -- Depends on: possessed() rejecting dead and spectating players; Pawn.CharacterMovement.MovementMode (1 walking,
 -- 3 falling); RootComponent:GetAttachParent(); GetActorEnableCollision(); TopPlayerController.IsThirdPerson/Toggle.
 local SETTLE_TICKS,SETTLE_S,CHECK_EVERY,CHECK_S,CYCLES,CAMERA_CM,OWED_S=3,3,.25,3,4,40,30
 -- FIX(vehicle-exit-view-late-settle) T3BackEndServer#1377: the parked rider can stay attached past the first wait.
 -- Depends on: steady() keeping the same body on screen and bodyState() checking each consecutive tick.
 local HOLD_S,LATE_S=9,15
 -- FIX(vehicle-exit-view-third) T3BackEndServer#1377: a player in third person when the ride ends gets the same repair,
 -- mirrored, and keeps third person: the body settles in third person with no switch, then one cycle (first person
 -- until the body has settled, then third person again) and the checks. A skip left the third-person camera in the
 -- chest (GS01 test-v2026.12.30.003, Katabatic: three exits, each VEHICLE_EXIT_VIEW|skipped|third_person). s.home is the
 -- view the player gets back (true: third person): the one they had when the body came back, or the one from before
 -- the ride (vehicle-exit-view-before); the cycle holds the other one. A check in third
 -- person finds the view wrong while the camera is nearer the eyes than THIRD_CM (the chest is 60 cm below them).
 -- The player switching view during it still ends it, and only what was switched here is ever switched back.
 -- Depends on: restoreEyes() setting s.home once, from IsThirdPerson, before the first phase; every switch, stop,
 -- owed view and check below reading the home view from s.home, never a fixed first person.
 local THIRD_CM=100
 -- FIX(vehicle-exit-view-third-chest) T3BackEndServer#1377: the chest is below the eyes; a third-person camera that a
 -- wall or the hull pulled in is near them too, but behind them and not below. Only a camera both nearer than THIRD_CM
 -- and more than CHEST_CM below the eyes is the chest (60 cm below them); a pulled-in boom gets no extra cycle.
 -- Depends on: eyeReadings() returning how far the camera is below the eyes (drop) beside the distance.
 local CHEST_CM=30
 local function chest(cm,drop) return type(cm)=='number' and cm<THIRD_CM and type(drop)=='number' and drop>CHEST_CM end
 local function holds(s) return s.home~=true end
 local function switched(s) return s.home==true and 'first_person' or 'third_person' end
 local function probe(errs,name,fn)
  local ok,v=pcall(fn)
  if ok then return v end
  errs[#errs+1]=name..':'..tostring(v):gsub('[|;\r\n]',' '):sub(1,80)
 end
 local function bit(v) return v==true and '1' or v==false and '0' or '?' end
 -- The body the ride ended into, still ours, alive, initialized and on screen.
 local function steady(pc,s)
  local p=possessed(pc)
  if p and same(p,s.body) and p.bInitialized and (same(pc:GetViewTarget(),p) or kept(pc)) then return p end
 end
 local function ownsInput(pc,s,p)
  return same(pc.PlayerState,s.ps) and s.ps.r_TeamId==s.team and same(pc.AcknowledgedPawn,p)
     and same(s.ps.PawnPrivate,p) and not pc.bShowMouseCursor and not pc:IsLookInputIgnored()
 end
 local function bodyState(p)
  local errs={}
  local attached=probe(errs,'attach',function()
   env.signature('/Script/Engine.SceneComponent:GetAttachParent',{{'ReturnValue','ObjectProperty',0}})
   return valid(p.RootComponent:GetAttachParent())
  end)
  local mode=probe(errs,'mode',function()return p.CharacterMovement.MovementMode end)
  local collision=probe(errs,'collision',function()
   env.signature('/Script/Engine.Actor:GetActorEnableCollision',{{'ReturnValue','BoolProperty',0}})
   return p:GetActorEnableCollision()
  end)
  return attached==false and (mode==1 or mode==3) and collision==true,
   'attached='..bit(attached)..'|mode='..tostring(mode or '?')..'|collision='..bit(collision),errs
 end
 local function payOwed(pc,now)
  local o=owed
  if not o then return end
  if not same(pc,o.pc) or now<o.at or now-o.at>OWED_S then
   owed=nil
   return env.report('VEHICLE_EXIT_VIEW_OWED|expired')
  end
  local p=possessed(pc)
  -- FIX(vehicle-exit-view-owed-infantry) T3BackEndServer#1377: an owed view is paid only onto the infantry body. A
  -- ride's pawn reads its missing bInitialized as a truthy UE4SS TrivialObject (third-person-ski-vehicle-pawn), so a
  -- boarding within OWED_S was taken for the body and got the switch.
  -- Depends on: env.infantry naming the player's infantry pawn; payOwed() waiting, not paying, until it is possessed.
  if not (p and p.bInitialized==true and env.infantry(p) and same(pc:GetViewTarget(),p)
     and same(pc.AcknowledgedPawn,p)) then return end
  owed=nil
  local want=o.want==true
  if pc:IsThirdPerson()~=(not want) then
   return env.report('VEHICLE_EXIT_VIEW_OWED|'..(want and 'already_third' or 'already_first'))
  end
  pc:ToggleThirdPerson()
  env.report('VEHICLE_EXIT_VIEW_OWED|'..(want and 'third_person' or 'first_person')..'|third='..bit(pc:IsThirdPerson()))
 end
 local function cycleLine(s,outcome,values,errs)
  local line=outcome..'|cycles='..tostring(s.cycle or 0)..'|settle_ticks='..tostring(s.ticks or 0)
  if values then line=line..'|'..values end
  if errs and #errs>0 then line=line..'|errors='..table.concat(errs,';') end
  return line:sub(1,400)
 end
 local function sayCycle(s,outcome,values,errs) note(s,cycleLine(s,outcome,values,errs)) end
 local function eyeReadings(pc,c,errs)
  local lens=probe(errs,'camera',function()
   env.signature('/Script/Engine.PlayerCameraManager:GetCameraLocation',{{'ReturnValue','StructProperty',0}})
   return pc.PlayerCameraManager:GetCameraLocation()
  end)
  -- vehicle-exit-view-settle: the eyes as the engine places them by default, the body's place plus its eye height.
  -- FIX(vehicle-exit-view-own-body) #749: only these; Pawn:GetPawnViewLocation can't be called from here (every GS01
  -- .002 and .003 exit failed it with loaded_identity_required).
  -- Depends on: Pawn.BaseEyeHeight and K2_GetActorLocation being readable on the body.
  -- BaseEyeHeight only: a crouched exit reads a few cm off, well inside CAMERA_CM.
  local eyes=probe(errs,'eyes',function()
   local at,h=c.p:K2_GetActorLocation(),c.p.BaseEyeHeight
   assert(type(h)=='number','no eye height')
   return {X=at.X,Y=at.Y,Z=at.Z+h}
  end)
  local cm=lens and eyes and probe(errs,'distance',function()
   return math.floor(math.sqrt((lens.X-eyes.X)^2+(lens.Y-eyes.Y)^2+(lens.Z-eyes.Z)^2)+.5)
  end)
  local noSee=probe(errs,'body',function()return c.p.Mesh.bOwnerNoSee end)
  -- FIX(vehicle-exit-view-own-body) #749: the body's flag in this player's own first person on foot, read before the
  -- ride (vehicle_client.lua view.onFoot()); nil until seen.
  -- Depends on: view.onFoot() reading it only on foot, in first person, while busy() says nothing of ours is at work.
  local foot=view.onFoot and view.onFoot()
  if type(foot)~='boolean' then foot=nil end
  local drop=lens and eyes and probe(errs,'drop',function() return eyes.Z-lens.Z end)
  return cm,noSee,foot,drop
 end
 local function restoreEyes(pc,p,now,observe)
  local s=returning
  if not s then return end
  local function skip(why)
   returning=nil
   leave(pc) -- vehicle-view-switch
   if not s.cycle then return note(s,'skipped|'..why) end
   -- vehicle-exit-view-settle: we put the game in third person; the next live body gets first person back.
   if s.phase=='settle' and (not observe or why=='dead') then owed={pc=pc,at=now,want=s.home==true} end
   sayCycle(s,'stopped|'..why)
  end
  if not same(pc,s.pc) then return skip('controller') end
  if not here(s.ps) or (valid(pc.PlayerState) and not same(pc.PlayerState,s.ps)) then return skip('player_state') end
  if s.ps.r_bDead~=false then return skip('dead') end
  if s.ps.bIsSpectator or s.ps.bOnlySpectator then return skip('spectator') end
  if s.ps.r_TeamId~=s.team then return skip('team') end
  if s.phase or (observe and s.ready) then
   local body=steady(pc,s)
   local function stop(why,values,errs)
    returning=nil
    leave(pc) -- vehicle-view-switch
    -- We put the game in third person: the player's next live body gets first person back.
    if s.phase=='settle' and why=='changed' and not observe then owed={pc=pc,at=now,want=s.home==true} end
    if not s.cycle then return note(s,'skipped|'..why) end
    return sayCycle(s,'stopped|'..why,values,errs)
   end
   if not body then return stop('changed') end
   env.signature('/Script/Topaz.TopPlayerController:IsThirdPerson',{{'ReturnValue','BoolProperty',0}})
   env.signature('/Script/Topaz.TopPlayerController:ToggleThirdPerson',{})
   -- A stopped clock does not suspend ownership. Observe only, without counting a tick.
   if observe then
    local third=pc:IsThirdPerson()
    if s.phase=='settle' then
     if third~=holds(s) then return stop(s.home and 'left_first' or 'left_third') end
    elseif third~=(s.home==true) then return stop(switched(s)) end
    if not ownsInput(pc,s,body) then return stop('input') end
    return
   end
   local late=s.phase=='late'
   if (late or s.phase=='third') and not ownsInput(pc,s,body) then return stop('changed') end
   if s.phase=='first' or late then
    -- vehicle-exit-view-no-flash: settle in the player's own view, no switch; then one cycle, on the next tick.
    if pc:IsThirdPerson()~=(s.home==true) then return stop(switched(s)) end
    if late and (now<s.since or now-s.since>LATE_S) then return stop('late_timeout') end
    local ok=bodyState(body)
    s.ticks=ok and s.ticks+1 or 0
    if s.ticks<SETTLE_TICKS and (late or (now>=s.since and now-s.since<=SETTLE_S)) then return end
    s.latePending,s.readyAt=late,now
    s.phase,s.ticks='third',0
    return
   end
   if s.phase=='third' then
    -- vehicle-exit-view-settle: never act once the player has switched the view on their own.
    if pc:IsThirdPerson()~=(s.home==true) then return stop(switched(s)) end
    local clock=StaticFindObject('/Script/Engine.Default__GameplayStatics')
    if not valid(clock) or clock:IsGamePaused(world)~=false then return stop('paused') end
    if s.latePending then
     if now<s.readyAt or now-s.since>LATE_S then return stop('late_timeout') end
     if now==s.readyAt or s.reading then return end
     -- Camera and mesh reads can run game code. Recheck the live state after the probes.
     s.reading=true
     local cm,noSee,foot,drop=eyeReadings(pc,{p=body},{})
     s.reading=nil
     if returning~=s then return end
     local settled=bodyState(body)
     local at=clock:GetTimeSeconds(world)
     if not (at>=now and at-s.since<=LATE_S) then return stop('late_timeout') end
     if not env.live() or clock:IsGamePaused(world)~=false or not same(steady(pc,s),body)
        or not ownsInput(pc,s,body) or pc:IsThirdPerson()~=(s.home==true) then return stop('changed') end
     -- A new attachment restarts the count, never the deadline.
     if not settled then s.phase,s.ticks='late',0;return end
     -- Only skip a late retry. The .004 first cycle is mandatory even near the eyes.
     if s.home then
      if type(cm)=='number' and not chest(cm,drop) then return stop('restored') end
     elseif cm==0 and foot~=nil and noSee==foot then return stop('restored') end
     s.latePending=nil
    end
    pc:ToggleThirdPerson()
    if pc:IsThirdPerson()~=holds(s) then return stop('toggle_no_effect') end
    s.phase,s.since,s.ticks,s.cycle='settle',now,0,(s.cycle or 0)+1
    return
   end
   if pc:IsThirdPerson()~=holds(s) then return stop(s.home and 'left_first' or 'left_third') end
   local ok,values,errs=bodyState(body)
   if now<s.since or now-s.since>HOLD_S then
    -- Return control at the deadline. Watch once in first person for a late, stable detach.
    pc:ToggleThirdPerson()
    local third=pc:IsThirdPerson()
    values=values..'|third='..bit(third)
    if now<s.since or third~=(s.home==true) or s.watched or s.cycle>=CYCLES then return stop('settle_timeout',values,errs) end
    -- vehicle-exit-view-late-log: the line waits for the watch's end, which writes it once (note()).
    s.timedOut=cycleLine(s,'stopped|settle_timeout',values,errs)
    s.phase,s.since,s.ticks,s.watched='late',now,0,true
    leave(pc) -- vehicle-view-switch: control comes back at the deadline, the eyes as they are
    return
   end
   s.ticks=ok and s.ticks+1 or 0
   if s.ticks<SETTLE_TICKS then return end
   pc:ToggleThirdPerson()
   if pc:IsThirdPerson()~=(s.home==true) then return stop('toggle_no_effect') end
   returning=nil
   leave(pc) -- vehicle-view-switch: the body is ready; straight to its eyes
   checking={s=s,pc=pc,p=body,at=now,next=now+CHECK_EVERY}
   return
  end
  if observe then
   -- A delayed acknowledgement can still arrive. Do not follow a different pawn or target.
   if s.body then
    if not same(p,s.body) then return skip('other_body') end
   end
   local target=pc:GetViewTarget()
   if valid(target) and not same(target,p) and not same(target,s.pawn) and not kept(pc) then
    return skip('other_view')
   end
   return
  end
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
  if valid(target) and not same(target,p) and not same(target,s.pawn) and not kept(pc) then
   return skip('other_view')
  end
  if not (same(target,p) or kept(pc)) then s.waiting='view_target';return end
  if not same(pc.AcknowledgedPawn,p) then s.waiting='acknowledged';return end
  if not same(s.ps.PawnPrivate,p) then s.waiting='player_state_pawn';return end
  if not p.bInitialized then s.waiting='initialized';return end
  if pc.bShowMouseCursor then s.waiting='cursor';return end
  if pc:IsLookInputIgnored() then s.waiting='look_ignored';return end
  -- Wait one complete tick for the possession restart to settle.
  if not s.ready then s.ready=true;return end
  env.signature('/Script/Topaz.TopPlayerController:IsThirdPerson',{{'ReturnValue','BoolProperty',0}})
  env.signature('/Script/Topaz.TopPlayerController:ToggleThirdPerson',{})
  -- vehicle-exit-view-third: the view the player has now is the one they get back.
  local home=pc:IsThirdPerson()
  if type(home)~='boolean' then returning=nil;return note(s,'skipped|view_unknown') end
  -- FIX(vehicle-exit-view-before) T3BackEndServer#1377: the view they get back is the one they had on foot before the
  -- ride (footView), not one the game's key set during it, which our chase camera hides (DeadManWalking, Dec 30). When
  -- the two differ, the body is held in the view it has until it settles, then switched to the earlier one, and the
  -- checks follow: the settle phase of the cycle, counted as one. An earlier view not read for this player keeps the
  -- view they have now.
  -- Depends on: onFoot() reading footView only on foot with no seat, chase camera or restore of ours at work; the
  -- settle phase switching to s.home once the body settles, and owing s.home to a death during it.
  local before=footView and same(footView.pc,pc) and same(footView.ps,s.ps) and footView.third
  if type(before)=='boolean' and before~=home then
   s.home,s.phase,s.since,s.ticks,s.cycle=before,'settle',now,0,1
   return restoreEyes(pc,p,now)
  end
  -- vehicle-exit-view-no-flash: the body settles in that view; a cycle only if the check finds the view wrong.
  s.home,s.phase,s.since,s.ticks=home,'first',now,0
  return restoreEyes(pc,p,now)
 end
 local function checkEyes(pc,now,observe)
  local c=checking
  if not c then return end
  local s=c.s
  local function stop(outcome,values,errs) checking=nil;return sayCycle(s,outcome,values,errs) end
  if not same(pc,c.pc) or not steady(pc,s) then return stop('stopped|changed',c.values,c.errs) end
  if observe then
   if not ownsInput(pc,s,c.p) then return stop('stopped|changed',c.values,c.errs) end
   if pc:IsThirdPerson()~=(s.home==true) then
    return stop(s.home and 'stopped|player_first' or 'stopped|player_third',c.values,c.errs)
   end
   return
  end
  if now<c.next then return end
  c.next=now+CHECK_EVERY
  -- vehicle-exit-view-settle: each probe on its own, so one that fails names itself and the rest still count.
  local errs={}
  local third=probe(errs,'third',function()return pc:IsThirdPerson() end)
  local cm,noSee,foot,drop=eyeReadings(pc,c,errs)
  c.values='third='..bit(third)..'|camera_cm='..tostring(cm or '?')..'|body_hidden='..bit(noSee)
    ..'|on_foot='..bit(foot)
  -- vehicle-exit-view-third-chest: a third-person exit also says how far the camera sits below the eyes, so the line
  -- shows how near the inferred limits (THIRD_CM, CHEST_CM) a real exit comes.
  if s.home then c.values=c.values..'|drop_cm='..(type(drop)=='number' and tostring(math.floor(drop+.5)) or '?') end
  c.errs=errs
  if third==holds(s) then return stop(s.home and 'stopped|player_first' or 'stopped|player_third',c.values,errs) end
  -- vehicle-exit-view-own-body: the body is wrong only when it differs from this player's own on foot; unknown, only
  -- the camera counts. vehicle-exit-view-third: in third person only the camera counts, too near the eyes.
  local wrong
  if s.home then
   wrong=chest(cm,drop)
  else
   local body=foot~=nil and type(noSee)=='boolean' and noSee~=foot
   wrong=body or (type(cm)=='number' and cm>CAMERA_CM)
  end
  if wrong then
   if (s.cycle or 0)>=CYCLES then return stop('unrestored',c.values,errs) end
   checking=nil
   s.phase,s.ticks='third',0
   returning=s
   return
  end
  if now-c.at>=CHECK_S then return stop('restored',c.values,errs) end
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
  s.actor,s.localPilot,s.waitAt,s.model=r.actor,false,nil,r.model
  return true
 end
 local function update(pc,now)
  local p=possessed(pc)
  local old=active
  if old and same(old.pc,pc) and here(pc) and not same(pc.Pawn,old.pawn) then
   local target=pc:GetViewTarget()
   if not valid(target) or same(target,old.camera) or same(target,old.pawn) or same(target,pc.Pawn) then
    returning={pc=pc,ps=old.ps,team=old.team,pawn=old.pawn,armed=now,at=now}
    env.report('VEHICLE_RIDE_END|'..tostring(old.id)..'|seen=pawn_changed')
   else
    note({},'skipped|other_view_at_exit')
   end
  end
  -- FIX(vehicle-exit-view-any-ride) T3BackEndServer#1107: follow the seat; leaving it for another live body within
  -- SEAT_S s, with no chase camera of ours (old) and no restore armed for that seat, arms the exit view.
  -- Depends on: possessed() being nil for a dead player, so a respawn after a death on the seat is not a ride end.
  -- A short death, spectator visit or team change also ends the last seat before close().
  if seat and (not same(pc,seat.pc) or not same(pc.PlayerState,seat.ps) or seat.ps.r_bDead~=false
     or seat.ps.bIsSpectator or seat.ps.bOnlySpectator or seat.ps.r_TeamId~=seat.team) then
   -- vehicle-exit-view-before: a death on the seat owes the next body the view from before the ride.
   if same(pc,seat.pc) and same(pc.PlayerState,seat.ps) and seat.ps.r_bDead==true and not owed and footView
      and same(footView.pc,pc) and same(footView.ps,seat.ps) then owed={pc=pc,at=now,want=footView.third} end
   seat=nil
  end
  if p then
   if seat and not same(p,seat.pawn) then
    if not old and same(pc,seat.pc) and now>=seat.seen and now-seat.seen<=SEAT_S
       and not (returning and same(returning.pawn,seat.pawn)) then
     returning={pc=pc,ps=seat.ps,team=seat.team,pawn=seat.pawn,armed=now,at=now}
     env.report('VEHICLE_RIDE_END|'..tostring(seat.id)..'|seen=pawn_changed_no_view')
    end
    seat=nil
   end
   if seat then
    seat.seen=now
   else
    local r=view.lookup(p)
    if not (r and same(r.pawn,p)) then r=view.passengerRow and view.passengerRow(pc) end
    if r and r.id and r.team==pc.PlayerState.r_TeamId then
     seat={pc=pc,ps=pc.PlayerState,team=r.team,pawn=p,id=r.id,seen=now}
    end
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
  if not same(p,waitTried) then waitTried=nil end
  if not active and attempted and not prior then return end
  local r=current(pc,p)
  if prior and not (r and now>=prior.lostAt and now-prior.lostAt<=1
     and same(prior.pc,pc) and same(prior.ps,pc.PlayerState) and same(prior.pawn,p)
     and prior.id==r.id and prior.role==r.role and prior.team==r.team
     and same(prior.actor,r.actor) and same(prior.car,r.pawn)
     and same(prior.root,r.pawn.RootComponent)) then return end
  local s=active
  if s then
   -- vehicle-ride-wait-view: the ride takes over the waiting camera, its own seat only; else the wait goes on.
   if s.waiting then
    if not r then
     local w=view.awaiting and view.awaiting(pc,p,now)
     if w and w.id==s.id and w.role==s.role and same(p,s.pawn) and same(pc:GetViewTarget(),s.camera) then return end
     return release()
    end
    if not (s.id==r.id and s.role==r.role and s.team==r.team and same(r.pawn,s.car) and same(p,s.pawn)
       and same(r.pawn.RootComponent,s.root)) then return release() end
    s.waiting,s.actor,attempted,s.model=false,r.actor,p,r.model
    s.localPilot=same(p,r.pawn) and r.actor.bReplicates==false and type(r.pilotPose)=='function'
    env.report('VEHICLE_VIEW|bound|'..r.id)
   end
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
  local wait=not r and not same(waitTried,p) and view.awaiting and view.awaiting(pc,p,now)
  if not (r or wait) or pc.bShowMouseCursor or pc:IsMoveInputIgnored() or pc:IsLookInputIgnored() then return end
  local clock=StaticFindObject('/Script/Engine.Default__GameplayStatics')
  if not valid(clock) or clock:IsGamePaused(world) then return end
  env.signature('/Script/Engine.Controller:GetViewTarget',{{'ReturnValue','ObjectProperty',0}})
  -- FIX(vehicle-delayed-view-target) backend #926, Starter #258
  -- Depends on: the same-seat checks and original lostAt deadline above.
  -- PlayerState can settle before the engine clears the destroyed camera.
  -- Wait through an empty target only. A live foreign view ends recovery.
  local target=pc:GetViewTarget()
  if prior and not valid(target) then resume=prior;return end
  if not (same(target,p) or keptFor(pc)) then return end -- vehicle-view-switch
  -- vehicle-exit-view-late-log: a late watch that a new ride ends still reports its exit, once.
  local s=returning or checking and checking.s
  if s and s.timedOut then note(s,'stopped|new_ride') end
  returning,checking,owed=nil,nil,nil
  if wait then
   waitTried=p
   return opened(pc,p,nil,wait)
  end
  attempted=p
  opened(pc,p,r)
  adjust(pc,p,r,now)
 end
 -- vehicle-exit-view-before: on foot, with no seat, chase camera, restore, check or owed view of ours at work, the
 -- view the player has is the one a ride's end gives back. A key pressed during a ride is never read here.
 local function onFoot(pc)
  if busy() or seat or not here(pc) then return end
  local p=possessed(pc)
  if not (p and env.infantry(p) and same(pc:GetViewTarget(),p) and same(pc.AcknowledgedPawn,p)) then return end
  if view.passengerRow and view.passengerRow(pc) then return end
  env.signature('/Script/Topaz.TopPlayerController:IsThirdPerson',{{'ReturnValue','BoolProperty',0}})
  local third=pc:IsThirdPerson()
  if type(third)=='boolean' then footView={pc=pc,ps=pc.PlayerState,third=third} end
 end
 local function tick(pc,now)
  if closed then return end
  env.scope()
  clockNow=now
  local ok,why=pcall(update,pc,now)
  if ok and returning and not active then ok,why=pcall(function()restoreEyes(pc,possessed(pc),now)end) end
  -- vehicle-exit-view-before: the read is its own: an error forgets the earlier view (the exit keeps the view it has)
  -- and is said once, never ending a view of ours.
  local read,err=pcall(onFoot,pc)
  if not read then
   footView=nil
   if not footError then footError=true;env.report('VEHICLE_VIEW_ERROR|on_foot|'..tostring(err):sub(1,140)) end
  end
  if ok and checking and not active then ok,why=pcall(checkEyes,pc,now) end
  if owed and not active then
   local paid,err=pcall(payOwed,pc,now)
   if not paid then owed=nil;env.report('VEHICLE_VIEW_ERROR|'..tostring(err):sub(1,160)) end
  end
  -- vehicle-view-switch: a kept camera that no restore and no new seat took over goes after SEAT_S s (a seat the host
  -- gave waits its own time), the view to the pawn; a ride's hold without its ride ends.
  local watched,err2=pcall(function()
   local h=holding(pc)
   if not h or active then return end
   if h.why=='ride' then return give(pc) end
   if h.why~='between' or returning or checking then return end
   local p=possessed(pc)
   if p and view.awaiting and view.awaiting(pc,p,now) then return end
   if not h.since or now<h.since or now-h.since>SEAT_S then give(pc,p) end
  end)
  if not watched then give(pc);env.report('VEHICLE_VIEW_ERROR|hold|'..tostring(err2):sub(1,150)) end
  if not ok then
   release()
   leave(pc) -- vehicle-view-switch
   -- vehicle-exit-view-late-log: so does a late watch's check that an error ends.
   local s=returning or checking and checking.s
   if returning or (s and s.timedOut) then note(s,'skipped|error') end
   resume,returning,checking=nil,nil,nil
   env.report('VEHICLE_VIEW_ERROR|'..tostring(why):sub(1,160))
  end
  keep(pc) -- vehicle-view-default-shape
 end
 -- FIX(vehicle-exit-view-after-stop) #1107 [MUST STAY ACTIVE]: a ride that ends as the vehicles stop (an error, the
 -- match, leaving) still gets its exit view: the restore already armed runs on its own timer to the end, under the
 -- same checks and time limits as before. Dropping it left the camera in the body (GS01, Dec 24).
 -- Depends on: release() arming the restore for our own view; restoreEyes() and checkEyes() ending it themselves;
 -- env.live() saying when this world is gone.
 local function finish()
  local clock=StaticFindObject('/Script/Engine.Default__GameplayStatics')
  -- A paused or frozen world cannot advance the normal game-time deadlines.
  local last,stalls=nil,0
  local function step()
   local s=returning or checking and checking.s
   if not s and not owed then return putBack() end -- vehicle-view-default-shape
   local ok,why=pcall(function()
    env.scope()
    if not env.live() then
     returning,checking,owed=nil,nil,nil
     local h=view.viewHold and view.viewHold.peek()
     if h and h.why=='between' then give(h.pc) end -- vehicle-view-switch
     if s then note(s,'skipped|world') end
     return
    end
    local now=clock:GetTimeSeconds(world)
    assert(type(now)=='number' and now>=0 and now<math.huge,'vehicle clock unavailable')
    local paused=clock:IsGamePaused(world)~=false
    if paused or (last and now<=last) then
     -- Ignore elapsed samples, never a manual switch or a loss of control.
     if returning then restoreEyes(s.pc,possessed(s.pc),now,true)
     elseif checking then checkEyes(s.pc,now,true) end
     if owed and here(owed.pc) and owed.pc:IsThirdPerson()==(owed.want==true) then owed=nil end
     stalls=stalls+1
     if stalls<120 then return end
     -- Only a forced hold may wait through a longer pause. Bound it by one hold's
     -- worth of 16 ms callbacks. On resume let the detached body settle normally.
     local held=returning and s.phase=='settle'
     if held and paused and stalls<math.ceil(HOLD_S*1000/16) then return end
     -- At the bound, undo only our own switch, even if the game is still paused.
     returning,checking,owed=nil,nil,nil
     if held and same(steady(s.pc,s),s.body) and ownsInput(s.pc,s,s.body)
        and s.pc:IsThirdPerson()==holds(s) then s.pc:ToggleThirdPerson() end
     if s then leave(s.pc) end -- vehicle-view-switch
     if s then note(s,'skipped|clock_stalled') end
     return
    end
    last,stalls,clockNow=now,0,now
    if not s then return payOwed(owed.pc,now) end
    if returning then restoreEyes(s.pc,possessed(s.pc),now) end
    if checking then checkEyes(checking.pc,now) end
   end)
   if not ok then
    returning,checking,owed=nil,nil,nil
    if s then pcall(leave,s.pc) end -- vehicle-view-switch
    if s then note(s,'skipped|error') end
    env.report('VEHICLE_VIEW_ERROR|'..tostring(why):sub(1,160))
    step() -- vehicle-view-default-shape: nothing is pending now
   elseif returning or checking or owed then
    ExecuteInGameThreadWithDelay(16,step)
   else
    -- vehicle-view-switch: the restore is over, however it ended, and no tick() watches a kept camera any more.
    local h=view.viewHold and view.viewHold.peek()
    if h and h.why=='between' and not pcall(function() give(h.pc,possessed(h.pc)) end) then give(h.pc) end
    step() -- vehicle-view-default-shape: nothing is pending now
   end
  end
  step()
 end
 local function close()
  if closed then return end
  env.scope()
  -- A new restore starts at shutdown, not at the last vehicle tick. Keep any older deadlines.
  local ok,now=pcall(function()return StaticFindObject('/Script/Engine.Default__GameplayStatics'):GetTimeSeconds(world) end)
  clockNow=ok and type(now)=='number' and now>=0 and now<math.huge and now or nil
  local camera=active
  release(true)
  -- FIX(vehicle-exit-view-any-ride) T3BackEndServer#1107: a stop while seated with no chase camera waits for the pawn
  -- change, as release() does for a camera. Another view (death or spectator camera, a manual switch) wins.
  -- Depends on: finish() running the armed restore on its own timer (vehicle-exit-view-after-stop).
  if not camera and not returning and seat and clockNow then
   local p=possessed(seat.pc)
   if same(p,seat.pawn) and same(seat.pc:GetViewTarget(),seat.pawn) then
    returning={pc=seat.pc,ps=seat.ps,team=seat.team,pawn=seat.pawn,armed=clockNow}
   elseif clockNow>=seat.seen and clockNow-seat.seen<=SEAT_S then
    stoppedOnFoot(seat,p,'pawn_changed_no_view')
   end
  end
  -- vehicle-view-switch: a kept camera no restore will end goes now, the view to the body.
  local h=view.viewHold and view.viewHold.peek()
  if h and h.why~='board' and not returning and not checking then give(h.pc,possessed(h.pc)) end
  closed,resume=true,nil
  finish()
 end
 -- vehicle-exit-view-own-body: a chase view, a restore, its check or an owed switch of ours is at work.
 function busy() return (active or returning or checking or owed)~=nil end
 view.busy=busy
 return {tick=tick,close=close,busy=busy}
end
