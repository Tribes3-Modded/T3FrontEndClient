-- TA-VEH driver (#879 backend, #258 Starter). Only for opted-in paired matches.
-- The caller owns focus, station bindings, probes and any request to leave a seat.
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env,world,view,floor,sweep)
 local valid=env.valid
 local session,closed
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(a) return valid(a) and same(a:GetWorld(),world) end
 local function finite(n) return type(n)=='number' and math.abs(n)<math.huge end
 local function pilot(pc,pawn)
  if not (here(pc) and pc:IsLocalPlayerController()==true and pc:HasAuthority()==false
      and here(pawn) and pawn:HasAuthority()==false and same(pc.Pawn,pawn) and same(pawn.Controller,pc)
      and same(pc.PlayerState,pawn.PlayerState)) then return false end
  -- AcknowledgedPawn is unavailable on some builds. Never drive a different acknowledged pawn.
  local ok,ack=pcall(function()return pc.AcknowledgedPawn end)
  return not ok or ack==nil or same(ack,pawn)
 end
 local function current(pc)
  if env.host or not valid(pc) then return end
  local pawn=pc.Pawn
  if not pilot(pc,pawn) then return end
  local row,component=view.lookup(pawn)
  if not (row and same(row.pawn,pawn) and here(row.actor) and same(component,row.actor.RootComponent)
      and (row.team==1 or row.team==2) and row.team==pc.PlayerState.r_TeamId
      and row.id and row.hull and valid(row.hull.body) and #row.hull.boxes>0
      and valid(pawn.CharacterMovement) and pawn.CharacterMovement.MovementMode==5) then return end
  return row
 end
 local function start(pc,row,now)
  env.signature('/Script/Engine.Controller:SetControlRotation',{{'NewRotation','StructProperty',0}})
  env.signature('/Script/Engine.Pawn:AddMovementInput',{{'WorldDirection','StructProperty',0},
      {'ScaleValue','FloatProperty',24},{'bForce','BoolProperty',28}})
  local read,step,mouse,accelerate=env.controlsFactory(pc)
  local hover
  if row.role~='scout_flier' then
   hover=env.hoverFactory(row.role,floor,env.rows.cm_per_unit)
  end
  return {pc=pc,ps=pc.PlayerState,pawn=row.pawn,actor=row.actor,id=row.id,body=row.hull.body,
          role=row.role,team=row.team,mouse=mouse,accelerate=accelerate,read=read,step=step,hover=hover,last=now,
          yaw=row.pawn:K2_GetActorRotation().Yaw}
 end
 local function matches(s,pc,row)
  return s and row and s.id==row.id and s.role==row.role and s.team==row.team
     and same(s.pc,pc) and same(s.ps,pc.PlayerState) and same(s.pawn,row.pawn)
     and same(s.actor,row.actor) and same(s.body,row.hull.body)
 end
 local function tick(pc,now,enabled)
  if closed then return end
  env.scope()
  if enabled~=true or not finite(now) or now<0 then session=nil;return end
  local row=current(pc)
  if not row then session=nil;return end
  -- Start with fresh key edges and terrain samples even for two identical models.
  if not matches(session,pc,row) or now<session.last then
   session=start(pc,row,now)
  elseif now==session.last then return end
  local s=session
  local dt=math.min(now-s.last,.1)
  s.last=now
  local dx,dy=0,0
  if not s.hover and s.mouse and dt>0 then
   local ok,x,y=pcall(s.mouse)
   if ok and finite(x) and finite(y) then dx,dy=x,y
   elseif not s.warned then s.warned=true;env.report('SHRIKE_MOUSE_UNAVAILABLE') end
  end
  local command=s.step(s.read(),true,dt,s.yaw,s.hover and s.hover.turn,dx,dy)
  local pawn=s.pawn
  if command.action then
   session=nil
   return 'exit',pawn
  end
  -- Still handle exit while a wreck is waiting for an open route.
  if not command.armed or (view.destroyed and view.destroyed(row)) then return end
  local move=pawn.CharacterMovement
  local limit=move.MaxAcceleration
  if not finite(limit) or limit<=0 then session=nil;return end
  local v=pawn:GetVelocity()
  local a,tilt
  if s.hover then
   a,tilt=s.hover.update(pawn,pawn:K2_GetActorLocation(),v,command.heading,command,now,dt)
   -- The query hull belongs to this viewer. The replicated visual belongs to the server.
   s.body:K2_SetRelativeRotation(tilt,false,{},true)
  else
   a=s.accelerate(command,v)
  end
  -- Saturate once so the predicted sweep matches the direction and magnitude submitted.
  local magnitude=math.sqrt(a.X*a.X+a.Y*a.Y+a.Z*a.Z)
  if not finite(magnitude) then session=nil;return end
  local scale=math.max(limit,magnitude)
  local input={X=a.X/scale,Y=a.Y/scale,Z=a.Z/scale}
  local lead=math.min(.07,math.max(.025,dt*2))
  local delta={X=(v.X+input.X*limit*lead)*lead,Y=(v.Y+input.Y*limit*lead)*lead,
               Z=(v.Z+input.Z*limit*lead)*lead}
  local yaw=pawn:K2_GetActorRotation().Yaw
  delta.yaw=(command.heading-yaw+180)%360-180
  if delta.X==0 and delta.Y==0 and delta.Z==0 and delta.yaw==0 then delta.Z=-1 end
  local blocked=sweep(pawn,pawn,row.hull.boxes,delta)
  if not pilot(pc,pawn) or move.MovementMode~=5 or pc.PlayerState.r_TeamId~=s.team then
   session=nil;return
  end
  if blocked~=false then
   move:StopMovementImmediately()
   -- A host correction may have rejected our previous heading. Start
   -- the next steering input at the actual hull, not a blocked request.
   if s.yaw~=yaw then pc:SetControlRotation({Pitch=0,Yaw=yaw,Roll=0}) end
   s.yaw=yaw
   if not s.blocked then env.report('VEHICLE_DRIVER|blocked|'..s.id) end
   s.blocked=true
   return
  end
  s.blocked=false
  -- A local pilot mesh has no replicated pose. Match the host's +Y
  -- mesh basis without writing to a replicated actor or steering the pawn.
  if row.pilotPose then
   if not s.hover then
    local p,b=math.rad(command.pitch),math.rad(command.bank)
    local sp,cp,sb,cb=math.sin(p),math.cos(p),math.sin(b),math.cos(b)
    tilt={Pitch=math.deg(math.asin(sb*cp)),Yaw=math.deg(math.atan(-cb,-sb*sp)),
          Roll=math.deg(math.atan(-sp,cb*cp))}
    -- FIX(shrike-tilt-clearance) backend #906, Starter #258
    -- Depends on: the shared hull sweep bounding the pitch/bank arc.
    -- A rejected local tilt must not suppress clear movement away from a wall.
    local d={X=0,Y=0,Z=.5,tilt={from=s.body.RelativeRotation,to=tilt}}
    local obstructed=sweep(pawn,pawn,row.hull.boxes,d)
    if not matches(s,pc,current(pc)) then session=nil;return end
    if obstructed==false then
     s.body:K2_SetRelativeRotation(tilt,false,{},true)
    else
     tilt=nil
    end
   end
   if tilt then row.pilotPose(pawn,tilt) end
  end
  if not s.hover and view.flight then view.flight(pc,row,command.pitch,command.bank) end
  s.yaw=command.heading
  pc:SetControlRotation({Pitch=0,Yaw=s.yaw,Roll=0})
  if magnitude>0 then pawn:AddMovementInput(input,1,false) end
  return nil,nil,command.boost
 end
 return {tick=tick,current=current,close=function()closed=true;session=nil end}
end
