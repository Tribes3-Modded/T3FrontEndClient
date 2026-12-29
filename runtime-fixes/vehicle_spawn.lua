-- TA-VEH spawn (#879 backend, #258 Starter). Only for opted-in paired matches.
local seats={grav_cycle={'Seat_Driver','Seat_Rear'},assault_tank={'Seat_Driver','Seat_Top'},
             scout_flier={'Seat_Driver'}}
local identity={position_cm={0,0,0},rotation_xyzw={0,0,0,1}}
local replicas={}
local function bounded(n,limit) return type(n)=='number' and math.abs(n)<=limit end
local function xyz(v,limit) return v and bounded(v.X,limit) and bounded(v.Y,limit) and bounded(v.Z,limit) end
local function transform(p,q)
 return {Translation=p,Rotation=q,Scale3D={X=1,Y=1,Z=1}}
end

-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env)
 local valid,world,owned=env.valid,env.world,{}
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function guard(replica)
  env.scope()
  assert(valid(world) and valid(env.sys),'invalid vehicle world')
  assert((replica and env.replica==true) or (not replica and not env.replica),'wrong vehicle service side')
  local standalone=env.sys:IsStandalone(world)
  assert(standalone==false and type(env.paired)=='function' and env.paired(world)==true,
         'verified vehicle world required')
  assert(env.sys:IsServer(world)==(not replica),'wrong vehicle network side')
 end
 local function empty(pawn)
  return valid(pawn) and same(pawn:GetWorld(),world) and pawn:HasAuthority()==true
     and not valid(pawn.Controller) and not valid(pawn.PlayerState)
 end
 local function forget(key,pawn)
  guard()
  local saved=owned[key]
  if valid(pawn) or not saved or not rawequal(saved.pawn,pawn) then return false end
  if saved.model and not saved.model.release() then return false end
  owned[key]=nil
  return true
 end
 local function release(pawn)
  guard()
  assert(empty(pawn),'invalid or occupied vehicle')
  local key=pawn:GetAddress()
  local saved=owned[key]
  assert(saved and same(pawn,saved.pawn) and pawn:GetFullName()==saved.name,'unowned vehicle')
  if saved.model then assert(saved.model.release(),'vehicle attachment release failed') end
  pawn:K2_DestroyActor()
  owned[key]=nil
  return true
 end
 local function attach(pawn,kind,parent,made)
  local c=pawn:AddComponentByClass(env.load_class(kind),true,
    transform({X=0,Y=0,Z=0},{X=0,Y=0,Z=0,W=1}),false)
  assert(valid(c) and same(c:GetOwner(),pawn),'vehicle component unavailable')
  made[#made+1]=c
  if kind=='BoxComponent' then c:SetCollisionEnabled(0) end
  c:SetMobility(2)
  assert(c:K2_AttachToComponent(parent,FName('None'),2,2,2,false),'vehicle attachment failed')
  return c
 end
 local function build(pawn,record,shapes,made)
  local capsule=pawn.CapsuleComponent
  assert(same(capsule,pawn.RootComponent) and same(capsule:GetOwner(),pawn),'missing vehicle capsule')
  local body=attach(pawn,'SceneComponent',capsule,made)
  body:K2_SetRelativeRotation({Pitch=0,Yaw=-90,Roll=0},false,{},true)
  record.body=body
  local responses={}
  for i=0,31 do responses[i]=capsule:GetCollisionResponseToChannel(i) end
  -- Only hull boxes receive the physical disc, stock blast test and
  -- mortar. Never change the parked infantry's collision profile.
  responses[1],responses[15],responses[23]=2,2,2
  for i,shape in ipairs(shapes) do
   local c=attach(pawn,'BoxComponent',body,made)
   c:K2_SetRelativeTransform(transform(shape.location,shape.rotation),false,{},true)
   c:SetBoxExtent(shape.extent,false)
   c:SetCollisionObjectType(capsule:GetCollisionObjectType())
   for ch=0,31 do c:SetCollisionResponseToChannel(ch,responses[ch]) end
   c:SetCollisionEnabled(1)
   assert(c:GetCollisionEnabled()==1,'vehicle box unavailable')
   -- FIX(vehicle-board-seat-line) T3BackEndServer#1266: the box's bone (the pack's Driver, Passenger ...), for the
   -- boarding line to the seat.
   -- Depends on: asset_pack_shapes.lua world_shapes() handing the bone on; vehicle_ground.lua access() reading it.
   record.boxes[i]={component=c,extent=shape.extent,bone=shape.bone}
  end
  capsule:SetCollisionEnabled(0)
  assert(capsule:GetCollisionEnabled()==0,'vehicle capsule still enabled')
 end
 local function prepare(role,team)
  assert(seats[role],'invalid vehicle role')
  local rows=env.rows
  local row=rows.roles[role]
  -- FIX(vehicle-pack-seat-frame) T3FrontEndClient#258
  -- Depends on: the paired pack reader normalizing vehicle boxes to +Y forward before world_shapes.
  local pack=(rows.vehicles and rows.vehicles.pack) or 'TA-VEH'
  assert(row and row.pack==pack and pack:match('^[A-Z0-9]+%-VEH$'),'vehicle role required')
  local shapes=assert(env.shapes.world_shapes(row,identity,rows.cm_per_unit))
  assert(#shapes>0 and #shapes==#row.shapes,'missing vehicle boxes')
  for _,s in ipairs(shapes) do
   assert(s.kind=='box' and xyz(s.extent,10000) and xyz(s.location,10000),'invalid vehicle box')
  end
  local class=env.load_class('Character')
  assert(valid(class) and class:GetFullName()=='Class /Script/Engine.Character','invalid vehicle class')
  return class,shapes,{role=role,team=team,seats=row.driver_only and {'Seat_Driver'} or {table.unpack(seats[role])},boxes={}}
 end
 -- Keep the exact Lua handle per service. After despawn even GetAddress is
 -- unsafe, and another pawn may already occupy that slot in the shared index.
 local bindings=setmetatable({}, {__mode='k'})
 local function unbind_replica(pawn)
  guard(true)
  local key=assert(bindings[pawn],'unowned vehicle replica')
  local saved=replicas[key]
  -- FIX(vehicle-deleted-replica) #1107 [MUST STAY ACTIVE]: a hull the engine has deleted is gone, though its handle
  -- still reads valid until the engine frees it. Its components go with it; touching them broke the clean-up and
  -- stopped the vehicles for the match, the ride's exit view with them (GS01, Dec 24).
  -- Depends on: env.destroyed, the engine's own word on an actor (client.lua and network.lua), reaching this
  -- service through the station's ctx.
  if not valid(pawn) or (env.destroyed and env.destroyed(pawn)) then
   if saved and rawequal(saved.pawn,pawn) then replicas[key]=nil end
   bindings[pawn]=nil
   return true
  end
  assert(saved and rawequal(saved.pawn,pawn) and pawn:GetAddress()==key
         and pawn:GetFullName()==saved.name and same(pawn:GetWorld(),world)
         and same(pawn:GetClass(),saved.class) and pawn:HasAuthority()==false
         and pawn.bReplicates==true,'invalid vehicle replica')
  local capsule,made=saved.capsule,saved.made
  assert(same(capsule,pawn.CapsuleComponent) and same(capsule,pawn.RootComponent)
         and same(capsule:GetOwner(),pawn),'foreign replica capsule')
  -- Validate all owners before changing anything. Keep failures reserved for
  -- retry, and remove only local children, in reverse creation order.
  for _,c in ipairs(made) do
   assert(not valid(c) or same(c:GetOwner(),pawn),'foreign replica component')
  end
  for i=#made,1,-1 do
   local c=made[i]
   if valid(c) then c:K2_DestroyComponent(pawn) end
   made[i]=nil
  end
  if capsule:GetCollisionEnabled()~=saved.mode then capsule:SetCollisionEnabled(saved.mode) end
  assert(capsule:GetCollisionEnabled()==saved.mode,'vehicle replica collision restore failed')
  replicas[key],bindings[pawn]=nil,nil
  return true
 end
 -- Only the caller can match the model announcement to a replicated actor.
 -- This side never spawns, possesses, releases or destroys that actor.
 local function bind_replica(pawn,role)
  guard(true)
  local class,shapes,record=prepare(role)
  assert(valid(pawn) and same(pawn:GetWorld(),world) and same(pawn:GetClass(),class)
         and pawn:HasAuthority()==false and pawn.bReplicates==true,'invalid vehicle replica')
  local key=pawn:GetAddress()
  for address,saved in pairs(replicas) do
   if not valid(saved.pawn) then replicas[address]=nil end
  end
  assert(not replicas[key] and not bindings[pawn],'vehicle replica already bound')
  local capsule=pawn.CapsuleComponent
  assert(same(capsule,pawn.RootComponent) and same(capsule:GetOwner(),pawn),'missing replica capsule')
  local mode=capsule:GetCollisionEnabled()
  assert(type(mode)=='number' and mode%1==0 and mode>=0 and mode<=5,'unknown capsule collision mode')
  local made={}
  replicas[key]={pawn=pawn,name=pawn:GetFullName(),class=class,capsule=capsule,mode=mode,made=made}
  bindings[pawn]=key
  local ok,why=pcall(build,pawn,record,shapes,made)
  if ok then return record end
  unbind_replica(pawn)
  error(why)
 end
 local function spawn(role,team,pad)
  guard()
  assert(team==1 or team==2,'invalid vehicle team')
  local p,r=pad.location,pad.rotation
  assert(xyz(p,2000000) and r and bounded(r.Pitch,360) and bounded(r.Yaw,360)
         and bounded(r.Roll,360),'invalid vehicle pad')
  local class,shapes,record=prepare(role,team)
  if env.paired then
   assert(type(env.model_for)=='function' and type(env.pad_clear)=='function','vehicle station dependencies missing')
  end
  local pawn,api,pose
  if role=='grav_cycle' or role=='assault_tank' then
   -- FIX(vehicle-pad-and-binding) backend #890, Starter #258
   -- Depends on: AlwaysSpawn skips stock capsule adjustment. The station
   -- still sweeps every TA hull box before publishing and before boarding.
   api=StaticFindObject('/Script/Engine.Default__GameplayStatics')
   assert(valid(api) and api:GetFullName()=='GameplayStatics /Script/Engine.Default__GameplayStatics',
          'vehicle gameplay statics unavailable')
   pose=transform(p,env.shapes.rotator_quat({r.Pitch,r.Yaw,r.Roll}))
   pawn=api:BeginDeferredActorSpawnFromClass(world,class,pose,1,nil,0)
  else
   pawn=world:SpawnActor(class,p,r)
  end
  assert(empty(pawn) and same(pawn:GetClass(),class),'invalid vehicle spawn')
  local key=pawn:GetAddress()
  assert(not owned[key],'vehicle already owned')
  owned[key]={pawn=pawn,name=pawn:GetFullName()}
  local ok,why=pcall(function()
   if api then
    local finished=api:FinishSpawningActor(pawn,pose,0)
    assert(same(finished,pawn) and empty(pawn) and same(pawn:GetClass(),class),
           'vehicle finish identity mismatch')
   end
   local at=pawn:K2_GetActorLocation()
   -- #890. SpawnActor may depenetrate a stock Character capsule before
   -- the station can replace it with the vehicle's actual collision boxes.
   local dx,dy,dz=at.X-p.X,at.Y-p.Y,at.Z-p.Z
   local shift=dx*dx+dy*dy+dz*dz
   assert(shift>=0 and shift<math.huge,'invalid spawn position')
   if env.report and shift>1 then
    -- Diagnostics must not change boarding on builds without the getters.
    local ok,description=pcall(function()
     local root=pawn.RootComponent
     local name=root:GetClass():GetFullName()
     if not same(root,pawn.CapsuleComponent) then return name end
     return ('%s|radius_cm=%.2f|half_height_cm=%.2f'):format(
       name,root:GetScaledCapsuleRadius(),root:GetScaledCapsuleHalfHeight())
    end)
    env.report(('VEHICLE_SPAWN_ROOT|%s|dx=%.2f|dy=%.2f|dz=%.2f|%s'):format(
      role,dx,dy,dz,ok and description or 'bounds_unavailable'))
   end
   if shift>1 then
    local delta=('dx=%.2f|dy=%.2f|dz=%.2f'):format(dx,dy,dz)
    assert(env.paired and role~='scout_flier' and shift<=200^2,
           'vehicle pad blocked: spawn displacement '..delta)
   end
   local angle=pawn:K2_GetActorRotation()
   for _,axis in ipairs({'Pitch','Yaw','Roll'}) do
    assert(math.abs((angle[axis]-r[axis]+180)%360-180)<.1,'vehicle rotation shifted')
   end
   build(pawn,record,shapes,{})
   if env.paired then
    -- Never choose another pad or add lift. Move only our new empty pawn
    -- after the capsule is off, then test its actual hull before publishing.
    if shift>1 then
     assert(empty(pawn) and pawn:K2_SetActorLocation(p,false,{},true),'pad correction refused')
     local final=pawn:K2_GetActorLocation()
     assert((p.X-final.X)^2+(p.Y-final.Y)^2+(p.Z-final.Z)^2<=1,'pad correction missed')
    end
    assert(env.pad_clear(pawn,record.boxes)==true,'vehicle pad blocked: hull overlap')
    local model=assert(env.model_for(role),'vehicle presentation unavailable')
    assert(model.team()==nil,'vehicle attachment already assigned')
    model.prepare(world)
    -- Own the attachment before publishing so a partial publish rolls back.
    owned[key].model=model
    pawn.CharacterMovement.DefaultLandMovementMode=5
    assert(pawn.CharacterMovement.DefaultLandMovementMode==5,'vehicle restart mode unavailable')
    model.publish(pawn,team)
    assert(model.team()==team and empty(pawn),'vehicle publication mismatch')
    record.model=model
   end
  end)
  if not ok then
   if valid(pawn) then release(pawn) else forget(key,pawn) end
   error(why)
  end
  return pawn,record
 end
 local function checked(fn,...)
  local ok,a,b=pcall(fn,...)
  if not ok then return nil,tostring(a) end
  return a,b
 end
 return {forget=forget,spawn=function(...)return checked(spawn,...)end,
         bind_replica=function(...)return checked(bind_replica,...)end,
         unbind_replica=function(...)return checked(unbind_replica,...)end,
         release=function(pawn)return checked(release,pawn)end}
end
