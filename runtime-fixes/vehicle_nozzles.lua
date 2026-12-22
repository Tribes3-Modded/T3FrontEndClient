-- Shrike thrust vectoring. The published TA-VEH .001 has no motion clip.
-- Keep the replicated root, rider attachment and seven collision boxes intact.
-- Show the local mesh only after its reference pose and a hidden
-- deflection have both been read back. No player input or host writes here.
return function(env,view)
 -- UE 5.3 uses different enums for the socket getter and bone setter.
 -- Actor space includes the owning actor's transform, even on a local effect.
 local socketComponent,componentSpace=2,1 -- RTS_Component, EBoneSpaces::ComponentSpace
 local valid,world=env.valid,env.world
 local meshName='SkeletalMesh /Game/Community/AssetPacks/TA/VEH/Shrike/SK_VEH_Shrike.SK_VEH_Shrike'
 -- Front engine pitch alone clips the body, so keep the front arms at rest.
 local parts={{'L_rearEngine',16},{'R_rearEngine',16}}
 -- FIX(beowulf-seat-aim) #944
 -- Depends on: confirmed host aim, TA-VEH bind transforms and non-colliding local pose components.
 local tankMesh='SkeletalMesh /Game/Community/AssetPacks/TA/VEH/Beowulf/SK_VEH_Beowulf.SK_VEH_Beowulf'
 local joints={{'turretRotate'},{'turretAim'},{'turretTopPivot'},{'turretTopRotate'}}
 local function allowed(row,a)
  return not a:HasAuthority() or (row.role=='assault_tank' and a.bReplicates==false
         and (row.observer or type(row.pilotPose)=='function') and a:GetActorEnableCollision()==false)
 end
 local tracks,rejected={},setmetatable({},{__mode='k'})
 local nextScan,nextFrame,last=0,0,nil
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(a) return valid(a) and same(a:GetWorld(),world) end
 local function copy(t)
  local v,q,s=t.Translation,t.Rotation,t.Scale3D
  return {Translation={X=v.X,Y=v.Y,Z=v.Z},Rotation={X=q.X,Y=q.Y,Z=q.Z,W=q.W},Scale3D={X=s.X,Y=s.Y,Z=s.Z}}
 end
 local function matches(a,b)
  for _,k in ipairs({'X','Y','Z'}) do
   if not (math.abs(a.Translation[k]-b.Translation[k])<=.5
       and math.abs(a.Scale3D[k]-b.Scale3D[k])<=.001) then return false end
  end
  local q,r=a.Rotation,b.Rotation
  return math.abs(1-math.abs(q.X*r.X+q.Y*r.Y+q.Z*r.Z+q.W*r.W))<=.0001
 end
 local function rotate(t,amount)
  -- Compose from the original component-space transform every time. Both
  -- mirrored engines use a lateral local X axis. Never accumulate rotations.
  local q=t.Rotation
  local c,s=math.cos(amount/2),math.sin(amount/2)
  return {Translation=t.Translation,Scale3D=t.Scale3D,Rotation={
   X=q.X*c+q.W*s,Y=q.Y*c+q.Z*s,Z=q.Z*c-q.Y*s,W=q.W*c-q.X*s}}
 end
 local function stop(id)
  local t=tracks[id]
  if not t then return end
  tracks[id]=nil
  pcall(function()
   if t.hidden and here(t.actor) and same(t.actor.RootComponent,t.source)
      and same(t.source:GetSkeletalMeshAsset(),t.mesh) then t.source:SetVisibility(true,false) end
  end)
  pcall(function()
   if valid(t.pose) and same(t.pose:GetOwner(),t.actor) then
    t.pose:SetVisibility(false,false)
    t.pose:K2_DestroyComponent(t.actor)
   end
  end)
 end
 local function close()
  for id in pairs(tracks) do stop(id) end
 end
 local function create(t)
  local c=t.source
  local mesh=c:GetSkeletalMeshAsset()
  local mat=c:GetMaterial(0)
  t.count=t.tank and 104 or 24
  assert(valid(mesh) and mesh:GetFullName()==(t.tank and tankMesh or meshName)
         and c:GetNumBones()==t.count and valid(mat),'vehicle_asset')
  local cls=StaticFindObject('/Script/Engine.PoseableMeshComponent')
  assert(valid(cls) and cls:GetFullName()=='Class /Script/Engine.PoseableMeshComponent','poseable_unavailable')
  t.mesh=mesh
  local p=t.actor:AddComponentByClass(cls,true,{Translation={X=0,Y=0,Z=0},
      Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}},false)
  t.pose=p
  assert(valid(p) and same(p:GetOwner(),t.actor) and p.bReplicates==false,'local_component_required')
  p:SetVisibility(false,false)
  p:SetCollisionEnabled(0)
  p.VisibilityBasedAnimTickOption=0
  assert(p:K2_AttachToComponent(c,FName('None'),2,2,2,false),'attach_failed')
  p:SetSkinnedAssetAndUpdate(mesh,true)
  p:SetMaterial(0,mat)
  assert(same(p:GetSkinnedAsset(),mesh) and same(p:GetMaterial(0),mat)
         and p:GetNumBones()==t.count and p:GetCollisionEnabled()==0,'pose_setup')
  if t.tank then
   local second=c:GetMaterial(1)
   assert(valid(second),'tank_material')
   p:SetMaterial(1,second)
   assert(same(p:GetMaterial(1),second),'tank_material')
  end
 end
 local function turret(t,a,b)
  local shapes=env.shapes
  local function turn(q,v,o)
   local r=shapes.rotate(q,{v.X-o.X,v.Y-o.Y,v.Z-o.Z})
   return {X=o.X+r[1],Y=o.Y+r[2],Z=o.Z+r[3]}
  end
  local function apply(i,yaw,pitch,pivot)
   local bone=t.bones[i]
   local target=copy(bone.rest)
   local q=shapes.rotator_quat({0,yaw,0})
   local center=t.bones[pivot].rest.Translation
   target.Translation=turn(q,target.Translation,center)
   if pivot==3 then
    local moved=t.bones[3].target.Translation
    for _,k in ipairs({'X','Y','Z'}) do
     target.Translation[k]=target.Translation[k]+moved[k]-center[k]
    end
   end
   local delta=shapes.quat_mul(q,shapes.rotator_quat({0,0,-pitch}))
   target.Rotation=shapes.quat_mul(delta,target.Rotation)
   bone.target=target
   t.pose:SetBoneTransformByName(bone.name,target,componentSpace)
  end
  apply(1,a.yaw,0,1)
  apply(2,a.yaw,a.pitch,1)
  apply(3,a.yaw,0,1)
  apply(4,b.yaw,b.pitch,3)
 end
 local function drive(t,u)
  if t.tank then
   return turret(t,{yaw=u*10,pitch=u*8},{yaw=-u*10,pitch=-u*8})
  end
  for _,bone in ipairs(t.bones) do
   bone.target=rotate(bone.rest,math.rad(bone.limit)*u)
   t.pose:SetBoneTransformByName(bone.name,bone.target,componentSpace)  -- EBoneSpaces::ComponentSpace
  end
 end
 local function probe(t)
  local p,c=t.pose,t.source
  for i=0,t.count-1 do
   local name=c:GetBoneName(i)
   if p:GetBoneIndex(name)~=i or not matches(c:GetRefPoseTransform(i),p:GetSocketTransform(name,3)) then
    return false
   end
  end
  t.bones={}
  for _,part in ipairs(t.tank and joints or parts) do
   local name=FName(part[1])
   assert(p:GetBoneIndex(name)>=0,'missing_engine_joint')
   t.bones[#t.bones+1]={name=name,rest=copy(p:GetSocketTransform(name,socketComponent)),limit=part[2]}
  end
  drive(t,.5)
  return true
 end
 local function update(t,now)
  local a,c,p=t.actor,t.source,t.pose
  assert(here(a) and allowed(t.row,a) and same(a,t.row.actor) and same(a.RootComponent,c)
     and same(c:GetSkeletalMeshAsset(),t.mesh) and valid(p) and same(p:GetAttachParent(),c)
     and same(p:GetSkinnedAsset(),t.mesh) and p:GetCollisionEnabled()==0 and p.bReplicates==false,'visual_changed')
  if not t.bones then
   if not probe(t) then assert(now<t.deadline,'bind_mismatch') end
   return
  end
  if not t.checked then
   for _,bone in ipairs(t.bones) do
    if not matches(bone.target,p:GetSocketTransform(bone.name,socketComponent)) then
     assert(now<t.deadline,'deflection_not_applied')
     return
    end
   end
   drive(t,0)
   t.checked=true
   return
  end
  if t.hidden then
   -- If a setter silently stops working, allow for a delayed pose refresh.
   -- Hold this target so the next read compares against the same command.
   assert(p:IsVisible(),'pose_hidden')
   for _,bone in ipairs(t.bones) do
    if not matches(bone.target,p:GetSocketTransform(bone.name,socketComponent)) then
     t.retryUntil=t.retryUntil or now+.5
     assert(now<t.retryUntil,'motion_stalled')
     return
    end
   end
   t.retryUntil=nil
  else
   for _,bone in ipairs(t.bones) do
    if not matches(bone.rest,p:GetSocketTransform(bone.name,socketComponent)) then
     assert(now<t.deadline,'neutral_not_applied')
     return
    end
   end
   assert(c:IsVisible(),'source_hidden')
   t.hidden=true
   c:SetVisibility(false,false)
   p:SetVisibility(true,false)
   t.at,t.u=now,0
   env.report('VEHICLE_NOZZLES_READY|id='..t.row.id)
  end
  if t.tank then
   if t.aim~=t.applied then
    turret(t,t.aim.driver,t.aim.gunner)
    t.applied=t.aim
   end
   return
  end
  local v=t.row.pawn:GetVelocity()
  local speed=math.sqrt(v.X*v.X+v.Y*v.Y+v.Z*v.Z)
  assert(speed<math.huge,'bad_velocity')
  local target=v.Z/math.max(2500,speed)
  local u=t.u+(target-t.u)*(1-math.exp(-9*(now-t.at)))
  if math.abs(target)<.0001 and math.abs(u)<.0001 then u=0 end
  if math.abs(u-target)<.0001 then u=target end
  if u~=t.u then drive(t,u) end
  t.at,t.u=now,u
 end
 local function visit(row,now,aims)
  local tank=row.role=='assault_tank'
  if tank and not (aims and aims[row.id]) then return end
  if (not tank and row.role~='scout_flier') or rejected[row] then return end
  local id=row.id
  local t=tracks[id]
  if t and t.row~=row then stop(id); t=nil end
  local ok,reason=pcall(function()
   if not t then
    local a=row.actor
    if not here(a) or not allowed(row,a) or not valid(a.RootComponent) or not a.RootComponent:IsVisible() then return end
    t={row=row,actor=a,source=a.RootComponent,deadline=now+1,tank=tank}
    tracks[id]=t
    create(t)
   else
    t.aim=tank and aims[id]
    update(t,now)
   end
   t.seen=now
  end)
  if not ok then
   stop(id);rejected[row]=true
   env.report('VEHICLE_NOZZLES_STATIC|id='..id..'|'..tostring(reason):sub(1,110))
  end
 end
 local function tick(now,aims,poses)
  if last and now<last then close();nextScan=0;nextFrame=0 end
  last=now
  if now<nextFrame then return end
  nextFrame=now+1/30
  if now>=nextScan then
   nextScan=now+.15
   view.eachReplica(function(row) visit(row,now,aims) end)
  else
   for id,t in pairs(tracks) do
    if view.replica(id)==t.row then visit(t.row,now,aims) end
   end
  end
  for id,row in pairs(poses or {}) do
   if row.role=='assault_tank' and row.actor and not view.replica(id) then visit(row,now,aims) end
  end
  for id,t in pairs(tracks) do if t.seen~=now then stop(id) end end
 end
 return {tick=tick,close=close}
end
