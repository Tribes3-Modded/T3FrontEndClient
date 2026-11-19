-- Follow authoritative release positions until native movement takes over.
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
 local function distance_squared(a,b)
  return (a.X-b.X)^2+(a.Y-b.Y)^2+(a.Z-b.Z)^2
 end
 signature(attach,{})
 signature(move,{})
 signature('/Script/Engine.Actor:K2_SetActorLocation',{{'NewLocation','StructProperty',0},{'bSweep','BoolProperty',24},
  {'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264},{'ReturnValue','BoolProperty',265}})
 signature('/Script/Engine.GameplayStatics:RebaseZeroOriginOntoLocal',{{'WorldContextObject','ObjectProperty',0},
  {'WorldLocation','StructProperty',8},{'ReturnValue','StructProperty',32}})
 signature('/Script/Engine.GameplayStatics:GetTimeSeconds',{{'WorldContextObject','ObjectProperty',0},{'ReturnValue','DoubleProperty',8}})
 local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics')
 local character=StaticFindObject('/Script/Valhalla.ValCharacter')
 assert(valid(statics),'flag_release_native_world_rebase_required')
 local function before_attach(context)
  local flag=context:get()
  if not active or not valid(flag) or flag:GetClass():GetFullName()~=flagClass
     or flag:HasAuthority() or not same(flag:GetWorld(),world) then return end
  scope()
  local root,holder=flag.RootComponent,flag.r_HeldBy
  if not valid(root) or not same(root:GetOwner(),flag) then return end
  local parent=root:GetAttachParent()
  if not valid(parent) then return end
  if not valid(holder) then
   -- Held state can clear before the engine processes the detach notification.
   local carrier=parent:GetOwner()
   if not valid(character) or not valid(carrier) or not carrier:IsA(character)
      or not same(carrier:GetWorld(),world) then return end
  end
  pending[flag:GetAddress()]={flag=flag,root=root,at=statics:GetTimeSeconds(world)}
 end
 local function on_movement(context)
  local flag=context:get()
  if not active or not valid(flag) then return end
  local id=flag:GetAddress()
  local release=pending[id]
  if not release then return end
  if flag:HasAuthority() or not same(flag:GetWorld(),world)
     or not same(flag,release.flag) or not same(flag.RootComponent,release.root)
     or statics:GetTimeSeconds(world)-release.at>0.20 then pending[id]=nil;return end
  if valid(release.root:GetAttachParent()) or valid(flag:GetOwner()) then return end
  local from=flag:K2_GetActorLocation()
  if not bounded_vector(from) then pending[id]=nil;return end
  -- A native move away from the last sample means the normal engine path
  -- has taken over. Never rewind it to an older position.
  if release.last and distance_squared(from,release.last)>1 then pending[id]=nil;return end
  local location=flag.ReplicatedMovement.Location
  if not bounded_vector(location) then return end
  local to=statics:RebaseZeroOriginOntoLocal(flag,{X=location.X,Y=location.Y,Z=location.Z})
  if not bounded_vector(to) then return end
  local distance=distance_squared(to,from)
  if distance>300^2 then pending[id]=nil;return end
  if distance<1 then
   release.last={X=from.X,Y=from.Y,Z=from.Z}
   return
  end
  scope()
  if not flag:K2_SetActorLocation({X=to.X,Y=to.Y,Z=to.Z},false,{},true) then pending[id]=nil;return end
  release.last={X=to.X,Y=to.Y,Z=to.Z}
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
 local pre,post=RegisterHook(attach,guarded(before_attach),function()end)
 local ok,mp,mq=pcall(RegisterHook,move,function()end,guarded(on_movement))
 if not ok then UnregisterHook(attach,pre,post);error(mp) end
 return {retire=function()
  active=false;pending={}
  local detach=pcall(UnregisterHook,attach,pre,post)
  local movement=pcall(UnregisterHook,move,mp,mq)
  return detach and movement
 end}
end
