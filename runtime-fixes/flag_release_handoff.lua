-- Initialize a detached flag proxy from its first authoritative movement update.
return function(env)
 local valid,scope,signature,report=env.valid,env.scope,env.signature,env.report
 local attach='/Script/Engine.Actor:OnRep_AttachmentReplication'
 local move='/Script/Engine.Actor:OnRep_ReplicatedMovement'
 local flagClass='BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
 local world=env.world
 local active,reported=true,false
 local pending={}
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()end
 local function bounded_vector(v)
  return type(v.X)=='number' and math.abs(v.X)<1e8
   and type(v.Y)=='number' and math.abs(v.Y)<1e8
   and type(v.Z)=='number' and math.abs(v.Z)<1e8
 end
 signature(attach,{})
 signature(move,{})
 signature('/Script/Engine.Actor:K2_SetActorLocation',{{'NewLocation','StructProperty',0},{'bSweep','BoolProperty',24},
  {'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264},{'ReturnValue','BoolProperty',265}})
 signature('/Script/Engine.GameplayStatics:RebaseZeroOriginOntoLocal',{{'WorldContextObject','ObjectProperty',0},
  {'WorldLocation','StructProperty',8},{'ReturnValue','StructProperty',32}})
 signature('/Script/Engine.GameplayStatics:GetTimeSeconds',{{'WorldContextObject','ObjectProperty',0},{'ReturnValue','DoubleProperty',8}})
 local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics')
 assert(valid(statics),'flag_release_native_world_rebase_required')
 -- Keep native flight and pickup collision at the server position. Only the
 -- thrower's non-colliding flag art bridges the one-off position correction.
 -- FIX(flag-release-handoff) #533, #536, #563: ease only the thrower's non-colliding flag art.
 -- Depends on: per-world replication hooks, the local controller and the host's first detached position.
 local blends={}
 local function vector(v)return {X=v.X,Y=v.Y,Z=v.Z}end
 local function owned(row)
  local mesh=row.mesh
  if not valid(mesh) or not same(mesh:GetOwner(),row.flag) or not same(row.flag:GetWorld(),world)
     or not same(mesh:GetAttachParent(),row.root) or mesh:GetCollisionEnabled()~=0 then return false end
  -- A native pose change supersedes the offset we own.
  local v,last=mesh.RelativeLocation,row.last
  return math.abs(v.X-last.X)<.001 and math.abs(v.Y-last.Y)<.001 and math.abs(v.Z-last.Z)<.001
 end
 local function finish(id)
  local blend=blends[id]
  if not blend then return end
  blends[id]=nil
  for _,row in ipairs(blend) do
   pcall(function()
    if owned(row) then row.mesh:K2_SetRelativeLocation(row.home,false,{},true) end
   end)
  end
 end
 local function prepare_visuals()
  signature('/Script/Engine.Actor:K2_GetComponentsByClass',{{'ComponentClass','ClassProperty',0},{'ReturnValue','ArrayProperty',8}})
  signature('/Script/Engine.PrimitiveComponent:GetCollisionEnabled',{{'ReturnValue','ByteProperty',0}})
  signature('/Script/Engine.SceneComponent:K2_GetComponentLocation',{{'ReturnValue','StructProperty',0}})
  for _,method in ipairs({'K2_SetWorldLocation','K2_SetRelativeLocation'}) do
   signature('/Script/Engine.SceneComponent:'..method,{{'NewLocation','StructProperty',0},
    {'bSweep','BoolProperty',24},{'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264}})
  end
  return StaticFindObject('/Script/Engine.MeshComponent')
 end
 local visualOK,meshClass=pcall(prepare_visuals)
 local function smooth(id,release,delta)
  local flag,root=release.flag,release.root
  local components=flag:K2_GetComponentsByClass(meshClass)
  if type(components)~='table' or #components>12 then return end
  local blend={}
  blends[id]=blend
  for _,component in ipairs(components) do
   local mesh=component:get()
   if valid(mesh) and not same(mesh,root) and same(mesh:GetOwner(),flag)
     and same(mesh:GetAttachParent(),root) and mesh:GetCollisionEnabled()==0 then
    local pos=mesh:K2_GetComponentLocation()
    local home=vector(mesh.RelativeLocation)
    if bounded_vector(pos) and bounded_vector(home) then
     mesh:K2_SetWorldLocation({X=pos.X+delta.X,Y=pos.Y+delta.Y,Z=pos.Z+delta.Z},false,{},true)
     local start=vector(mesh.RelativeLocation)
     blend[#blend+1]={flag=flag,root=root,mesh=mesh,home=home,start=start,last=start}
    end
   end
  end
  if #blend==0 then blends[id]=nil;return end
  local started=statics:GetTimeSeconds(world)
  local function frame()
   if blends[id]~=blend then return end
   local ok,keep=pcall(function()
    if not active or not valid(flag) or flag:HasAuthority() or not same(flag:GetWorld(),world)
      or not same(flag.RootComponent,root) or valid(root:GetAttachParent()) or valid(flag:GetOwner()) then return end
    local t=(statics:GetTimeSeconds(world)-started)/.12
    if t<0 or t>=1 then return end
    -- Ease the correction in the moving root's local space. Never chase
    -- later packets or interpolate the flag back to a stale world point.
    local weight=1-t*t*(3-2*t)
    for _,row in ipairs(blend) do
     if not owned(row) then return end
     local a,b=row.start,row.home
     local nextPos={X=b.X+(a.X-b.X)*weight,Y=b.Y+(a.Y-b.Y)*weight,Z=b.Z+(a.Z-b.Z)*weight}
     row.mesh:K2_SetRelativeLocation(nextPos,false,{},true)
     row.last=nextPos
    end
    ExecuteInGameThreadAfterFrames(1,frame)
    return true
   end)
   if not ok or not keep then finish(id) end
  end
  ExecuteInGameThreadAfterFrames(1,frame)
 end
 local function before_attach(context)
  local flag=context:get()
  if not active or not valid(flag) or flag:GetClass():GetFullName()~=flagClass
     or flag:HasAuthority() or not same(flag:GetWorld(),world) then return end
  scope()
  pending[flag:GetAddress()]=nil
  local root,holder=flag.RootComponent,flag.r_HeldBy
  if not valid(root) or not same(root:GetOwner(),flag) or not valid(root:GetAttachParent())
     or not valid(holder) then return end
  finish(flag:GetAddress())
  -- The replicated holder and the carrier mesh's owner can be different
  -- objects on the detach frame. Resolve the thrower while still attached.
  local pc=env.controller
  local localThrow=valid(pc) and (same(holder,pc.Pawn) or same(holder,pc.PlayerState)
   or same(root:GetAttachParent():GetOwner(),pc.Pawn))
  pending[flag:GetAddress()]={flag=flag,root=root,holder=holder:GetAddress(),
   localThrow=localThrow,at=statics:GetTimeSeconds(world)}
 end
 local function on_movement(context)
  local flag=context:get()
  if not active or not valid(flag) then return end
  local id=flag:GetAddress()
  local release=pending[id]
  if not release then return end
  local age=statics:GetTimeSeconds(world)-release.at
  if age<0 or age>0.20 or flag:HasAuthority() or not same(flag:GetWorld(),world)
     or not same(flag,release.flag) or not same(flag.RootComponent,release.root)
     or valid(release.root:GetAttachParent()) then pending[id]=nil;return end
  local owner=flag:GetOwner()
  if valid(owner) then
   -- Owner and attachment notifications can land in separate packets.
   if owner:GetAddress()~=release.holder then pending[id]=nil end
   return
  end
  pending[id]=nil
  local location=flag.ReplicatedMovement.Location
  if not bounded_vector(location) then return end
  local to=statics:RebaseZeroOriginOntoLocal(flag,{X=location.X,Y=location.Y,Z=location.Z})
  if not bounded_vector(to) then return end
  local from=flag:K2_GetActorLocation()
  if not bounded_vector(from) then return end
  local distance=(to.X-from.X)^2+(to.Y-from.Y)^2+(to.Z-from.Z)^2
  if distance<1 or distance>300^2 then return end
  local delta={X=from.X-to.X,Y=from.Y-to.Y,Z=from.Z-to.Z}
  if not flag:K2_SetActorLocation({X=to.X,Y=to.Y,Z=to.Z},false,{},true) then return end
  if release.localThrow and visualOK and valid(meshClass) then
   if not pcall(smooth,id,release,delta) then finish(id) end
  end
  if not reported then
   reported=true
   report('FLAG_RELEASE_POSITION_SEEDED|distanceCm='..string.format('%.1f',math.sqrt(distance)))
  end
 end
 local function guarded(fn)
  return function(...)
   local ok,why=pcall(fn,...)
   if not ok and active then
    active=false;pending={}
    report('FLAG_RELEASE_HANDOFF_UNAVAILABLE|'..tostring(why))
   end
  end
 end
 local function after_attach(context)
  local flag=context:get()
  if not active or not valid(flag) then return end
  local id=flag:GetAddress()
  if blends[id] and valid(flag.RootComponent) and valid(flag.RootComponent:GetAttachParent()) then finish(id) end
 end
 local pre,post=RegisterHook(attach,guarded(before_attach),guarded(after_attach))
 local ok,mp,mq=pcall(RegisterHook,move,function()end,guarded(on_movement))
 if not ok then UnregisterHook(attach,pre,post);error(mp) end
 return {retire=function()
  active=false;pending={}
  for id in pairs(blends) do finish(id) end
  local detach=pcall(UnregisterHook,attach,pre,post)
  local movement=pcall(UnregisterHook,move,mp,mq)
  return detach and movement
 end}
end
