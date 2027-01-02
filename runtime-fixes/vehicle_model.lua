-- TA-VEH model (#879 backend, #258 Starter). Only for opted-in paired matches.
-- UE 5.3 FRepAttachment carries its name and relative transform. A capsule
-- uses its own transform for a named attachment. Only the viewer loads art.
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env)
 local valid,scope=env.valid,env.scope
 local spec=env.choice.spec
 assert(env.choice.seats.Seat_Driver and env.choice.seats.Seat_Driver.name=='Seat_Driver',
        'missing_driver_socket')
 -- FIX(vehicle-pack-seat-frame) T3FrontEndClient#258
 -- Depends on: vehicle_spawn using the common +Y body frame, including projected X-forward boxes.
 -- A mesh authored facing X is drawn a quarter turn round the body's *local* Z.
 -- Compose the two rotations before extracting angles, even when pitched and banked.
 local function quarter(r,sign)
  if not spec.forward_x then return r end
  local p,b=math.rad(r.Pitch),math.rad(r.Roll)
  local sp,cp,sb,cb=math.sin(p),math.cos(p),math.sin(b),math.cos(b)
  local yaw=r.Yaw+math.deg(math.atan(sign*cb,sign*sb*sp))
  return {Pitch=math.deg(math.asin(-sign*sb*cp)),Yaw=(yaw+180)%360-180,
          Roll=math.deg(math.atan(sign*sp,cb*cp))}
 end
 local function bodyRotation(r) return quarter(r,-1) end
 -- FIX(vehicle-rider-pose) T3BackEndServer#1452: Unreal's FRotator/FQuat conventions (UnrealMath.cpp), for the rider's
 -- capsule: the place that puts the body's mesh origin on the seat's rider place, read the same way on the host and
 -- every Starter. Depends on: asset_pack_contract._rotator_quat and _quat_rotator using the same conventions.
 local function quat(r)
  local h=math.pi/360
  local sp,cp=math.sin(r[1]*h),math.cos(r[1]*h)
  local sy,cy=math.sin(r[2]*h),math.cos(r[2]*h)
  local sr,cr=math.sin(r[3]*h),math.cos(r[3]*h)
  return {cr*sp*sy-sr*cp*cy,-cr*sp*cy-sr*cp*sy,cr*cp*sy-sr*sp*cy,cr*cp*cy+sr*sp*sy}
 end
 local function qmul(a,b)
  return {a[4]*b[1]+a[1]*b[4]+a[2]*b[3]-a[3]*b[2],a[4]*b[2]-a[1]*b[3]+a[2]*b[4]+a[3]*b[1],
          a[4]*b[3]+a[1]*b[2]-a[2]*b[1]+a[3]*b[4],a[4]*b[4]-a[1]*b[1]-a[2]*b[2]-a[3]*b[3]}
 end
 local function qinv(q) return {-q[1],-q[2],-q[3],q[4]} end
 local function qrot(q,v)
  local x,y,z,w=q[1],q[2],q[3],q[4]
  local tx,ty,tz=2*(y*v[3]-z*v[2]),2*(z*v[1]-x*v[3]),2*(x*v[2]-y*v[1])
  return {v[1]+w*tx+y*tz-z*ty,v[2]+w*ty+z*tx-x*tz,v[3]+w*tz+x*ty-y*tx}
 end
 local function rotator(q)
  local x,y,z,w=q[1],q[2],q[3],q[4]
  local test=z*x-w*y
  local yaw=math.deg(math.atan(2*(w*z+x*y),1-2*(y*y+z*z)))
  local function norm(a) a=a%360;if a>180 then a=a-360 end;return a end
  if test<-.4999995 then return {-90,yaw,norm(-yaw-2*math.deg(math.atan(x,w)))} end
  if test>.4999995 then return {90,yaw,norm(yaw-2*math.deg(math.atan(x,w)))} end
  return {math.deg(math.asin(2*test)),yaw,math.deg(math.atan(-2*(w*x+y*z),1-2*(x*x+y*y)))}
 end
 -- The 3P mesh's reference pose, in its own space, for one bone (cm): the bone's chain from the root.
 local function restPlace(mesh,bone)
  local chain,name={},FName(bone)
  for _=1,64 do
   local i=mesh:GetBoneIndex(name)
   if type(i)~='number' or i<0 then return nil end
   chain[#chain+1]=i
   local parent=mesh:GetParentBone(name)
   if not parent or parent:ToString()=='None' then break end
   name=parent
  end
  local t,q={0,0,0},{0,0,0,1}
  for n=#chain,1,-1 do
   local f=mesh:GetRefPoseTransform(chain[n])
   local fq={f.Rotation.X,f.Rotation.Y,f.Rotation.Z,f.Rotation.W}
   local at=qrot(q,{f.Translation.X,f.Translation.Y,f.Translation.Z})
   t={t[1]+at[1],t[2]+at[2],t[3]+at[3]}
   q=qmul(q,fq)
  end
  return t
 end
 local className='Class /Script/Engine.SkeletalMeshActor'
 local zero={X=0,Y=0,Z=0}
 local asset,materials,actor,world,team,localVisual
 local function anchor(t)
  return env.prefix..spec.role..'_T'..t..(env.id and '_I'..env.id or '')
 end
 local function attachment(c)
  local name=c:GetAttachSocketName():ToString():lower()
  for t=1,2 do if name==anchor(t):lower() then return t end end
 end
 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
 end
 local function craft(pawn)
  return valid(pawn) and pawn:GetClass():GetFullName()=='Class /Script/Engine.Character'
   and same(pawn:GetWorld(),world)
 end
 local function load(package,kind)
  local family=assert((spec.pack or 'TA-VEH'):match('^([A-Z0-9]+)%-VEH$'),'vehicle_pack')
  assert(package:match('^/Game/Community/AssetPacks/'..family..'/VEH/[%w_]+/[%w_]+$'),'foreign_vehicle_asset')
  local path=package..'.'..package:match('([^/]+)$')
  local obj=StaticFindObject(path)
  if not valid(obj) then obj=env.load(path) end
  assert(valid(obj) and obj:GetFullName()==kind..' '..path,'vehicle_asset_missing '..path)
  return obj
 end
 local function prepare(w)
  scope()
  assert(valid(w) and (not world or same(w,world)),'vehicle_world_changed')
  world=w
  if env.host or asset then return end
  local mesh=load(spec.mesh,'SkeletalMesh')
  assert(#spec.paints>=1 and #spec.paints<=(spec.forward_x and 256 or 2),'bad_paint_count')
  materials={}
  for i,name in ipairs(spec.paints) do materials[i]=load(name,'MaterialInstanceConstant') end
  asset=mesh
 end
 local function linked(a,pawn,expected)
  expected=expected or team
  return valid(a) and same(a:GetWorld(),world) and a:GetClass():GetFullName()==className
   and same(a:GetOwner(),pawn) and same(a:GetAttachParentActor(),pawn)
   and same(a.RootComponent,a.SkeletalMeshComponent)
   and same(a.RootComponent:GetAttachParent(),pawn.RootComponent)
   and not valid(a.ReplicatedMesh) and not valid(a.ReplicatedMaterial0) and not valid(a.ReplicatedMaterial1)
   and attachment(a.RootComponent)~=nil and (not expected or attachment(a.RootComponent)==expected)
 end
 local SLACK=.001 -- degrees: vehicle-tilt-readback
 local function aligned(r,slack)
  if spec.role=='scout_flier' then
   -- Validate the actual +Y forward axis. Pitch and bank together change
   -- all three Euler components, including yaw. Allow network quantization.
   local a,y,t=math.rad(r.Pitch),math.rad(r.Yaw),math.rad(r.Roll)
   local sa,ca,sy,cy=math.sin(a),math.cos(a),math.sin(y),math.cos(y)
   local st,ct=math.sin(t),math.cos(t)
   local forward=st*sa*cy-ct*sy
   local side=st*sa*sy+ct*cy
   return forward>=math.cos(math.rad(72.1)) and math.abs(side)<.018
      and -ca*sy>=math.cos(math.rad(52.1)) and ct*ca>0
  end
  -- FIX(vehicle-tilt-readback) T3BackEndServer#1204 [MUST STAY ACTIVE]: a tilt is set at 32 degrees at most, but the
  -- engine hands a changed rotation on as a quaternion and the component's rotation is converted back from it, which
  -- can come out a few millionths of a degree over for a tilt clamped to exactly 32 (the hover's most). The read-back
  -- gets SLACK more, far less than a replicated rotation's step (360/65536); what is set never does.
  -- Depends on: tilt() checking what it sets without slack; oriented() alone passing slack.
  local limit=32+(slack or 0)
  return math.abs(r.Pitch)<=limit and math.abs(r.Roll)<=limit and math.abs((r.Yaw+270)%360-180)<1
 end
 local function oriented(c)
  local scale=c.RelativeScale3D
  for _,axis in ipairs({'X','Y','Z'}) do
   -- Requiring both bounds also rejects NaN before a rotation retry.
   if not (math.abs(scale[axis]-spec.scale)<=.015 and math.abs(c.RelativeLocation[axis])<=1) then return false end
  end
  local r=bodyRotation(c.RelativeRotation)
  -- Replicated rotations can encode -10 degrees as 350.
  if aligned({Pitch=(r.Pitch+180)%360-180,Yaw=r.Yaw,Roll=(r.Roll+180)%360-180},SLACK) then return true end
  if math.abs(r.Pitch)<math.huge and math.abs(r.Roll)<math.huge and math.abs(r.Yaw)<math.huge then
   return false,'rotation_readback'
  end
  return false
 end
 local function ready(a,detached)
  local c=a.SkeletalMeshComponent
  if not detached and not oriented(c) then return false end
  if env.host then return not valid(c:GetSkeletalMeshAsset()) end
  if not same(c:GetSkeletalMeshAsset(),asset) then return false end
  for i,mat in ipairs(materials) do
   if not same(c:GetMaterial(i-1),mat) then return false end
  end
  return true
 end
 local function tilt(pawn,r)
  scope()
  assert(env.host and (spec.role=='assault_tank' or spec.role=='grav_cycle' or spec.role=='scout_flier')
         and craft(pawn) and pawn:HasAuthority() and linked(actor,pawn) and actor:HasAuthority()
         and aligned(r),'invalid_vehicle_tilt')
  actor.RootComponent:K2_SetRelativeRotation(quarter(r,1),false,{},true)
  assert(ready(actor),'vehicle_tilt_failed')
 end
 -- FIX(vehicle-rider-lean) T3BackEndServer#1654: the model's fixed turn on the hull's capsule, O, as spawnVisual() hangs
 -- it (Yaw -90 for a Y-forward mesh, zero for X-forward), for the riders' tilt (asset_pack_shapes tilt_of()).
 -- Depends on: tilt() and pilotPose() writing the tilt on top of it (quarter()); spawnVisual() hanging it with this.
 local function offset() return {Pitch=0,Yaw=spec.forward_x and 0 or -90,Roll=0} end
 local function spawnVisual(pawn,t,seat)
  local cls=StaticFindObject('/Script/Engine.SkeletalMeshActor')
  assert(valid(cls) and cls:GetFullName()==className,'vehicle_visual_class')
  local a=world:SpawnActor(cls,pawn:K2_GetActorLocation(),{Pitch=0,Yaw=0,Roll=0})
  assert(valid(a) and same(a:GetWorld(),world) and a:HasAuthority(),'vehicle_visual_spawn')
  if not env.host then
   assert(a.bReplicates==false and a.bReplicateMovement==false
          and a:GetClass():GetFullName()==className,'vehicle_local_spawn')
   localVisual={pawn=pawn,address=a:GetAddress(),name=a:GetFullName(),root=a.RootComponent,seat=seat}
  end
  actor,team=a,t
  a:SetActorEnableCollision(false)
  a:SetOwner(pawn)
  local c=a.SkeletalMeshComponent
  assert(same(c,a.RootComponent) and not a:GetActorEnableCollision(),'vehicle_visual_root')
  c:SetCollisionEnabled(0)
  -- Attach to the network-addressable capsule, never a host-only added component.
  assert(c:K2_AttachToComponent(pawn.RootComponent,FName(anchor(t)),2,2,2,false),'vehicle_visual_attach')
  c:K2_SetRelativeLocation(zero,false,{},true)
  c:K2_SetRelativeRotation(offset(),false,{},true)
  c:SetRelativeScale3D({X=spec.scale,Y=spec.scale,Z=spec.scale})
  return a,c
 end
 local function publish(pawn,t)
  scope()
  assert(env.host and craft(pawn) and pawn:HasAuthority() and pawn.bReplicates
         and not actor and (t==1 or t==2),'invalid_vehicle_publisher')
  local a,c=spawnVisual(pawn,t)
  assert(not a:GetActorEnableCollision() and c:GetCollisionEnabled()==0 and linked(a,pawn) and ready(a),
         'vehicle_publish_failed')
  -- Set relevance before SetReplicates registers the actor with the net driver.
  a.bAlwaysRelevant=true
  a:SetReplicateMovement(true)
  a:SetReplicates(true)
  a:ForceNetUpdate()
  assert(a.bAlwaysRelevant and not a.bOnlyRelevantToOwner and a.bReplicates and a.bReplicateMovement
         and linked(a,pawn) and ready(a) and c:GetCollisionEnabled()==0,'vehicle_publish_failed')
  env.report('VEHICLE_MODEL|host|'..spec.role..'|published')
 end
 -- FIX(vehicle-takeover) T3BackEndServer#1033 [MUST STAY ACTIVE]: keep the actor, its relative pose and instance id.
 -- Depends on: the host's exact capsule link and vehicle_fleet accepting a new team only on that same replica.
 local function transfer(pawn,t)
  scope()
  if not (env.host and (t==1 or t==2) and craft(pawn) and pawn:HasAuthority()
     and linked(actor,pawn) and actor:HasAuthority() and ready(actor)) then return false end
  local a,c,root,old=actor,actor.RootComponent,pawn.RootComponent,team
  local function ours()
   return actor==a and craft(pawn) and pawn:HasAuthority() and valid(a) and a:HasAuthority()
      and same(a.RootComponent,c) and same(a.SkeletalMeshComponent,c) and same(a:GetOwner(),pawn)
      and same(pawn.RootComponent,root) and same(c:GetAttachParent(),root)
  end
  local function attach(side)
   if not ours() then return false end
   local current=attachment(c)
   if current~=side then
    -- KeepRelative on every axis, including a banked or tilted hull. Never overwrite someone else's socket.
    if (current~=old and current~=t) or not c:K2_AttachToComponent(root,FName(anchor(side)),0,0,0,false)
       or not ours() or not linked(a,pawn,side) then return false end
    a:ForceNetUpdate()
   end
   return ours() and linked(a,pawn,side) and ready(a)
  end
  -- The native attach can throw after writing. Keep the exact actor and capsule available for recovery.
  local function undo()
   scope()
   if not attach(old) then return false end
   team=old
   return true
  end
  local ok,changed=pcall(attach,t)
  if not ok or not changed then
   local restored,done=pcall(undo)
   if not restored or not done then return false,undo end
   return false
  end
  team=t
  return true,undo
 end
 local function candidate(a,pawn)
  if not (valid(a) and not a:HasAuthority() and craft(pawn) and not pawn:HasAuthority()
     and linked(a,pawn) and oriented(a.RootComponent)) then return false end
  local c=a.RootComponent
  if not valid(c:GetSkeletalMeshAsset()) then return true end
  -- A controller replacement can recreate the local fleet in the same
  -- world. Reuse only an exact, already-fitted non-colliding replica.
  if a:GetActorEnableCollision()~=false or c:GetCollisionEnabled()~=0 then return false end
  return pcall(prepare,world) and ready(a)
 end
 local function fit(match,detached)
  -- No model or material references need to resolve on the headless host.
  local c=match.RootComponent
  local fitting=not valid(c:GetSkeletalMeshAsset())
  if fitting then
   match:SetActorEnableCollision(false)
   c:SetCollisionEnabled(0)
   assert(not match:GetActorEnableCollision() and c:GetCollisionEnabled()==0,'client_visual_collision')
   c:SetSkeletalMeshAsset(asset)
   for i,mat in ipairs(materials) do c:SetMaterial(i-1,mat) end
  end
  assert(ready(match,detached) and c:GetCollisionEnabled()==0,'client_vehicle_material_failed')
  -- Seat bones still drive attached riders when a local overlay hides the mesh.
  -- Keep the engine default on builds without this property. Never force a
  -- reference pose over morphs, reveal children, or unhide a reused source.
  pcall(function() c.VisibilityBasedAnimTickOption=0 end) -- AlwaysTickPoseAndRefreshBones
  if fitting then c:SetVisibility(true,false) end
 end
 -- The fleet checks the host's seat receipt before asking for a local visual.
 -- Recheck actual possession even between scans. Never promote a local actor to a replica.
 local function pilot(sys,pawn,t)
  local pc=env.pc
  if not (env.host==false and env.player==true and valid(pc) and same(pc:GetWorld(),world)
      and sys:IsStandalone(pc)==false and sys:IsServer(pc)==false
      and pc:IsLocalPlayerController() and not pc:HasAuthority()
      and (t==1 or t==2) and math.type(env.id)=='integer' and env.id>0 and env.id<=99999999
      and craft(pawn) and pawn.bReplicates==true and not pawn:HasAuthority() and pawn:GetLocalRole()==2
      and same(pawn.RootComponent,pawn.CapsuleComponent) and same(pawn.RootComponent:GetOwner(),pawn)
      and same(pc.Pawn,pawn) and same(pc.AcknowledgedPawn,pawn) and same(pawn.Controller,pc)) then return false end
  local ps=pc.PlayerState
  return valid(ps) and same(ps:GetWorld(),world) and same(ps,pawn.PlayerState) and same(ps.PawnPrivate,pawn)
      and ps.r_TeamId==t and ps.r_bDead==false and not ps.bIsSpectator and not ps.bOnlySpectator
 end
 -- FIX(vehicle-passenger-receipt) T3BackEndServer#1231: the passenger's own vehicle, drawn here as the driver's is:
 -- the host's model never reached GS01 (.005: none_near), so a passenger had nothing to bind to. The seat is the
 -- player's possessed stand-in attached by the host to this hull's own capsule at 'Passenger': that exact
 -- attachment, never a distance, names the hull. The hull is another player's, so here it is a simulated proxy.
 -- Depends on: vehicle_seat.lua attaching the stand-in to the hull's capsule; the fleet asking only with the host's
 -- passenger receipt for the vehicle this player asked to board (vehicle_fleet.lua passenger()).
 local function rider(sys,pawn,t)
  local pc=env.pc
  if not (env.host==false and env.player==true and valid(pc) and same(pc:GetWorld(),world)
      and sys:IsStandalone(pc)==false and sys:IsServer(pc)==false
      and pc:IsLocalPlayerController() and not pc:HasAuthority()
      and (t==1 or t==2) and math.type(env.id)=='integer' and env.id>0 and env.id<=99999999
      and craft(pawn) and pawn.bReplicates==true and not pawn:HasAuthority() and pawn:GetLocalRole()==1
      and same(pawn.RootComponent,pawn.CapsuleComponent) and same(pawn.RootComponent:GetOwner(),pawn)
      and not valid(pawn.RootComponent:GetAttachParent())) then return false end
  local p,ps=pc.Pawn,pc.PlayerState
  return craft(p) and not same(p,pawn) and p.bReplicates==true and not p:HasAuthority()
      and same(pc.AcknowledgedPawn,p) and same(p.Controller,pc) and same(p.RootComponent,p.CapsuleComponent)
      and same(p.RootComponent:GetOwner(),p)
      and same(p.RootComponent:GetAttachParent(),pawn.RootComponent) and same(p:GetAttachParentActor(),pawn)
      and p.RootComponent:GetAttachSocketName():ToString():lower()=='passenger'
      and valid(ps) and same(ps:GetWorld(),world) and same(ps,p.PlayerState) and same(ps.PawnPrivate,p)
      and ps.r_TeamId==t and ps.r_bDead==false and not ps.bIsSpectator and not ps.bOnlySpectator
 end
 local function seated(sys,pawn,t)
  if localVisual and localVisual.seat=='passenger' then return rider(sys,pawn,t) end
  return pilot(sys,pawn,t)
 end
 local function ownedVisual()
  return localVisual and valid(actor) and actor:GetAddress()==localVisual.address
     and actor:GetFullName()==localVisual.name and same(actor:GetWorld(),world)
     and actor:GetClass():GetFullName()==className and same(actor.RootComponent,localVisual.root)
     and actor:HasAuthority() and actor.bReplicates==false and actor.bReplicateMovement==false
 end
 local function find(pawn,only)
  local sys=scope()
  assert(not env.host and craft(pawn) and not pawn:HasAuthority() and valid(asset),'bad_vehicle_observer')
  if actor then
   if localVisual then
    if not (ownedVisual() and same(pawn,localVisual.pawn) and seated(sys,pawn,team)) then return end
   else
    assert(valid(actor) and not actor:HasAuthority(),'vehicle_visual_lost')
   end
   -- FIX(vehicle-local-row-refresh) T3FrontEndClient#869 [MUST STAY ACTIVE]: retry only the drawn rotation.
   -- Depends on: ownedVisual and seated above, linked and collision here, and ready checking mesh and paint
   -- even when the transform is checked separately. A failed read supplies no component to pilotPose.
   assert((not only or same(only,actor)) and linked(actor,pawn)
          and ready(actor,localVisual~=nil) and not actor:GetActorEnableCollision()
          and actor.RootComponent:GetCollisionEnabled()==0,'vehicle_visual_lost')
   if localVisual then
    local fits,why=oriented(actor.RootComponent)
    if not fits then return nil,why end
   end
   return actor.RootComponent
  end
  -- Owner, attachment and assets can arrive in different network frames.
  local match
  for _,a in ipairs(only and {only} or FindAllOf('SkeletalMeshActor') or {}) do
   if candidate(a,pawn) then
    assert(not match,'ambiguous_vehicle_visual')
    match=a
   end
  end
  if not match then return end
  fit(match)
  actor,team=match,attachment(match.RootComponent)
  env.report('VEHICLE_MODEL|client|'..spec.role..'|bound')
  return match.RootComponent
 end
 local function release()
  scope()
  if localVisual then
   -- The pawn may already be gone. Check the saved actor and root identities
   -- before cleanup, and leave any foreign or newly replicated actor alone.
   if valid(actor) then
    -- The read that lost the row can still fail during cleanup. Never destroy an unverified actor.
    local checked,ours=pcall(function()
     if not ownedVisual() then return false end
     local owner,parent=actor:GetOwner(),actor:GetAttachParentActor()
     return (not valid(owner) or same(owner,localVisual.pawn))
        and (not valid(parent) or same(parent,localVisual.pawn))
    end)
    if not (checked and ours) then return false,'foreign_visual' end
    actor:K2_DestroyActor()
   end
   localVisual=nil
  elseif env.host then
   if not actor then return true end
   if valid(actor) then
    assert(same(actor:GetWorld(),world) and actor:HasAuthority() and actor:GetClass():GetFullName()==className,
           'vehicle_visual_foreign')
    actor:K2_DestroyActor()
   end
  else
   -- Only observe destruction of the replicated actor. Never destroy it locally.
   assert(actor,'vehicle_never_bound')
   if valid(actor) then return false end
  end
  actor,team=nil,nil
  env.report('VEHICLE_MODEL|'..(env.host and 'host' or 'client')..'|'..spec.role..'|removed')
  return true
 end
 -- Cosmetic only. Never attach this actor to a pawn or register it for gameplay.
 local function observer(w,pos,rot)
  rot=quarter(rot,1)
  local sys=scope()
  assert(env.host==false and valid(env.pc) and same(env.pc:GetWorld(),w)
     and env.pc:IsLocalPlayerController() and not env.pc:HasAuthority()
     and not sys:IsServer(env.pc) and not sys:IsStandalone(env.pc),'vehicle_observer_scope')
  if not actor then
   prepare(w)
   local cls=StaticFindObject('/Script/Engine.SkeletalMeshActor')
   assert(valid(cls) and cls:GetFullName()==className,'vehicle_observer_class')
   local a=w:SpawnActor(cls,pos,rot)
   assert(valid(a) and same(a:GetWorld(),w) and a:HasAuthority() and not a.bReplicates
      and not a.bReplicateMovement and same(a.RootComponent,a.SkeletalMeshComponent),'vehicle_observer_spawn')
   actor=a
   localVisual={address=a:GetAddress(),name=a:GetFullName(),root=a.RootComponent,observer=true}
   a:SetActorEnableCollision(false)
   a.RootComponent:SetCollisionEnabled(0)
   a.RootComponent:SetRelativeScale3D({X=spec.scale,Y=spec.scale,Z=spec.scale})
   fit(a,true)
  else
   assert(ownedVisual() and localVisual.observer and not valid(actor:GetOwner())
       and not valid(actor:GetAttachParentActor()),'vehicle_observer_changed')
   actor:K2_SetActorLocation(pos,false,{},true)
   actor:K2_SetActorRotation(rot,true)
  end
 -- FIX(beowulf-seat-aim) #258 (backend #944)
 -- Depends on: the paired host and Starter matching aim records to the active vehicle ID.
  return actor
 end
 local function localPilot(pawn,t,seat)
  if env.host or actor then return end
  local ok,why=pcall(function()
   local sys=scope()
   if not world and valid(env.pc) then world=env.pc:GetWorld() end
   if seat=='passenger' then assert(rider(sys,pawn,t),'invalid_vehicle_rider')
   else assert(pilot(sys,pawn,t),'invalid_vehicle_pilot') end
   prepare(world)
   local a,c=spawnVisual(pawn,t,seat=='passenger' and seat or nil)
   fit(a)
   assert(same(find(pawn,a),c),'vehicle_local_fit')
  end)
  if not ok then
   if localVisual then pcall(release) end
   return nil,why
  end
  return actor
 end
 local function pilotPose(pawn,rot)
  if not localVisual or localVisual.seat or not aligned(rot) then return end
  local c=find(pawn,actor)
  if c then c:K2_SetRelativeRotation(quarter(rot,1),false,{},true) end
 end
 -- FIX(vehicle-rider-seat) T3BackEndServer#1288, #1121: where a rider sits on the hull's own capsule, the
 -- parent every Starter has (the host's model never reaches them, GS01 .005: none_near). The seat's place in
 -- the model (asset_pack_contract._seat_place) turned and scaled as spawnVisual() hangs the model on the capsule:
 -- at its centre, Yaw -90 for a Y-forward mesh or zero for X-forward, spec.scale. visible: whether the source draws the rider there (hidden unless said).
 -- Depends on: spawnVisual() keeping that transform; the contract's place, bone and visible on each seat.
 local function seatPlace(passenger)
  local name=passenger and ({grav_cycle='Seat_Rear',assault_tank='Seat_Top'})[spec.role] or 'Seat_Driver'
  local seat=env.choice.seats[name]
  local place=seat and seat.place
  assert(place and type(place.location)=='table' and type(place.rotation)=='table','unknown_seat_place')
  local l,r,k=place.location,place.rotation,spec.scale
  for i=1,3 do
   assert(type(l[i])=='number' and math.abs(l[i])<=2000 and type(r[i])=='number' and math.abs(r[i])<=360,
     'invalid_seat_place')
  end
  local function onCapsule(l,r)
   if spec.forward_x then return {l[1]*k,l[2]*k,l[3]*k},{r[1],r[2],r[3]} end
   return {l[2]*k,-l[1]*k,l[3]*k},{r[1],r[2]-90,r[3]}
  end
  local location,rotation=onCapsule(l,r)
  -- FIX(vehicle-rider-pose) T3BackEndServer#1452 #1121: a seat with clips the runtime reads also gives where the
  -- rider's mesh origin goes on the capsule (rider: the seat bone plus the pack's offset, turned and scaled as
  -- the seat), its clips and the checks the body must pass. Out of shape: no rider, the seat stays as today.
  -- Depends on: asset_pack_contract._rider; vehicle_seat.lua seatOffset() and vehicle_station.lua poseSync()
  -- reading rider the same way on the host and every Starter.
  local rider=seat.rider
  if type(rider)=='table' then
   local rl,rr=rider.location,rider.rotation
   local fine=type(rl)=='table' and type(rr)=='table' and type(rider.sets)=='table'
      and type(rider.check)=='table' and type(rider.check.rest)=='table'
      and type(rider.check.scale)=='number'
   for i=1,3 do
    fine=fine and type(rl[i])=='number' and math.abs(rl[i])<=2000 and type(rr[i])=='number' and math.abs(rr[i])<=360
   end
   if fine then
    local at,turn=onCapsule(rl,rr)
    rider={location=at,rotation=turn,sets=rider.sets,check=rider.check,scale=k}
   else rider=nil end
  else rider=nil end
  return {name=name,bone=seat.bone,visible=seat.visible==true,location=location,rotation=rotation,
          rider=seat.visible==true and rider or nil}
 end
 return {bodyRotation=bodyRotation,observer=observer,prepare=prepare,publish=publish,tilt=tilt,find=find,release=release,id=env.id,localPilot=localPilot,pilotPose=pilotPose,offset=offset,
         transfer=transfer,
         accepts=function(w,a,pawn)
          scope()
          assert(not env.host and valid(w) and (not world or same(w,world)),'invalid_vehicle_observer')
          world=w
          return candidate(a,pawn)
         end,
         passengerAnchor=function(p)
          scope()
          local name=({grav_cycle='Seat_Rear',assault_tank='Seat_Top'})[spec.role]
          local seat=name and env.choice.seats[name]
          assert(seat and seat.name==name and seat.bone=='Passenger','unknown_passenger_seat')
          assert(craft(p) and linked(actor,p) and actor:HasAuthority()==env.host
             and p:HasAuthority()==env.host and ready(actor),'invalid_passenger_parent')
          for i=1,3 do
           assert(math.abs(seat.location[i])<=250 and math.abs(seat.rotation[i])<=180,
              'invalid_passenger_offset')
          end
          return actor.RootComponent,seat
         end,
         driverAnchor=function(p)
          scope()
          assert(env.host and craft(p) and linked(actor,p) and actor:HasAuthority(),'invalid_driver_parent')
          local seat=env.choice.seats.Seat_Driver
          assert(seat.name=='Seat_Driver' and seat.bone=='Driver','unknown_driver_seat')
          for i=1,3 do
           assert(seat.location[i]==0 and seat.rotation[i]==0,'driver_socket_offset_changed')
          end
          return actor.RootComponent,seat
         end,
         seatPlace=seatPlace,
         -- FIX(vehicle-rider-pose) T3BackEndServer#1452 #1121: where a body's capsule goes on this seat so that its
         -- mesh origin lands on the seat's rider place: capsule = rider * inverse(the character's base mesh offset).
         -- Nil and why when the seat has no rider or the body fails a check: its 3P mesh is its Mesh, the clips'
         -- scale is the vehicle's, and each player bone the clips were made for is where model.rider says, within 1 cm.
         -- A failed check means today's place AND today's pose, on the host and every Starter alike, because both
         -- run this same function on the same body class and pack.
         -- Depends on: ACharacter's GetBaseTranslationOffset and GetBaseRotationOffsetRotator (class defaults, the same
         -- on every machine); USkinnedMeshComponent's GetBoneIndex, GetParentBone and GetRefPoseTransform.
         riderCapsule=function(passenger,body)
          local at=seatPlace(passenger)
          local rider=at.rider
          if not rider then return nil,'no_rider' end
          if math.abs(rider.scale-rider.check.scale)>rider.check.scale*1e-3 then return nil,'scale' end
          local ok,result,why=pcall(function()
           local mesh=body.Mesh
           if not (valid(mesh) and valid(body:GetMesh3P()) and mesh:GetAddress()==body:GetMesh3P():GetAddress()) then
            return nil,'mesh'
           end
           for _,row in ipairs(rider.check.rest) do
            local p,want=restPlace(mesh,row.bone),row.position
            if not p then return nil,'bone_missing' end
            if (p[1]-want[1])^2+(p[2]-want[2])^2+(p[3]-want[3])^2>1 then return nil,'bone_moved' end
           end
           local v,r=body:GetBaseTranslationOffset(),body:GetBaseRotationOffsetRotator()
           local qm=quat({r.Pitch,r.Yaw,r.Roll})
           local qc=qmul(quat(rider.rotation),qinv(qm))
           local tm=qrot(qc,{v.X,v.Y,v.Z})
           local l=rider.location
           return {location={l[1]-tm[1],l[2]-tm[2],l[3]-tm[3]},rotation=rotator(qc)}
          end)
          if not ok then return nil,'unread' end
          return result,why
         end,
         team=function()return team end,seat=env.choice.seats.Seat_Driver}
end
