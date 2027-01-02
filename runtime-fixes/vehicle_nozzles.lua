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
 -- FIX(vehicle-nozzles-local-visual) T3BackEndServer#944: every vehicle model this Starter draws moves its parts, for
 -- every role alike: the host's replicated model, this player's own local model (pilot or passenger) and a model
 -- drawn from the host's poses. A crewed vehicle whose parts stay still for SKIP_AFTER seconds says why, once per row
 -- and reason: VEHICLE_NOZZLES_SKIP|id=<id>|<reason>. Exactly one copy shows: the source mesh is hidden only while the
 -- moving copy is up, and every end of the copy shows the source again while it is still the actor's root.
 -- Depends on: vehicle_model.lua spawnVisual() and observer() giving a local model bReplicates false and collision
 -- off; vehicle_fleet.lua giving this player's own row a pilotPose; vehicle_client.lua giving a pose row observer=true
 -- and its drawn place in row.at.
 local function allowed(row,a)
  return not a:HasAuthority() or (a.bReplicates==false
         and (row.observer or type(row.pilotPose)=='function') and a:GetActorEnableCollision()==false)
 end
 local tracks,rejected={},setmetatable({},{__mode='k'})
 local nextScan,nextFrame,last=0,0,nil
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(a) return valid(a) and same(a:GetWorld(),world) end
 -- Only a lasting state is said: an empty hull or the first moments of a ride write nothing.
 local SKIP_AFTER,SKIP_CAP=3,32
 local waits,said,skips=setmetatable({},{__mode='k'}),setmetatable({},{__mode='k'}),0
 local function crewed(row)
  if type(row.pilotPose)=='function' then return true end
  local p=row.pawn
  return valid(p) and valid(p.PlayerState)
 end
 local function skip(row,now,reason)
  local ok,aboard=pcall(crewed,row)
  if not (ok and aboard) then waits[row]=nil;return end
  local w=waits[row]
  if not w or w.reason~=reason then w={reason=reason,since=now};waits[row]=w end
  local seen=said[row] or {}
  said[row]=seen
  if now-w.since<SKIP_AFTER or seen[reason] or skips>=SKIP_CAP then return end
  seen[reason],skips=true,skips+1
  env.report('VEHICLE_NOZZLES_SKIP|id='..tostring(row.id)..'|'..reason)
 end
 -- An observer row has no hull here: its climb is the change of its drawn place between visits.
 local function climb(t,now)
  local p=t.row.pawn
  if p~=nil then return p:GetVelocity() end
  local at=t.row.at
  assert(type(at)=='table','no_pose')
  local x,y,z,before=at[1],at[2],at[3],t.from
  t.from={x,y,z,now}
  if not before or now<=before[4] then return {X=0,Y=0,Z=0} end
  local dt=now-before[4]
  return {X=(x-before[1])/dt,Y=(y-before[2])/dt,Z=(z-before[3])/dt}
 end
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
 -- vehicle-cycle-lean-view: a visibility write can fail silently or throw after it took effect.
 -- Retry once now, then once on the next frame or at close. Never follow a replacement component.
 local pending={}
 local function original(t)
  local a,c=t.actor,t.source
  return here(c) and here(a) and same(c:GetOwner(),a) and c:GetFullName()==t.rootName
     and a:GetFullName()==t.actorName and same(a.RootComponent,c)
 end
 local function reveal(t)
  local c=t.source
  if not here(c) or c:IsVisible() or not original(t) or tracks[t.row.id] then return true end
  c:SetVisibility(true,false)
  return c:IsVisible()
 end
 local function restore(t,lastTry)
  pending[t]=nil
  for _=1,lastTry and 1 or 2 do
   local ok,done=pcall(reveal,t)
   if ok and done then return end
  end
  if not lastTry then pending[t]=true
  else pcall(env.report,'VEHICLE_NOZZLES_STATIC|id='..t.row.id..'|cycle_restore') end
 end
 local function finish()
  for t in pairs(pending) do restore(t,true) end
 end
 -- Hide and remove independently. Either call may fail or change the component before returning.
 local function retireCopy(t)
  local p,a=t.pose,t.actor
  local function act(remove)
   if not (here(p) and here(a) and p:GetFullName()==t.copyName and p:GetAddress()==t.copyAddress
       and a:GetFullName()==t.actorName and same(p:GetOwner(),a) and p.bReplicates==false) then return end
   if remove then p:K2_DestroyComponent(a);return true end
   p:SetVisibility(false,false)
   return not p:IsVisible()
  end
  for stage=1,2 do
   for _=1,2 do
    local ok,done=pcall(act,stage==2)
    if ok and done==nil then return end
    if ok and done then break end
   end
  end
 end
 local function stop(id)
  local t=tracks[id]
  if not t then return end
  tracks[id]=nil
  for i=#(t.parts or {}),1,-1 do
   local c=t.parts[i].component
   pcall(function()
    if valid(c) and c.bReplicates==false and same(c:GetOwner(),t.actor) then
     pcall(function() c:SetVisibility(false,false) end)
     c:K2_DestroyComponent(t.actor)
    end
   end)
  end
  pcall(function()
   -- A replaced mesh is shown too: the copy that stood in for it is gone.
   if t.cycle and t.hidden then restore(t)
   elseif t.hidden and here(t.actor) and same(t.actor.RootComponent,t.source) then t.source:SetVisibility(true,false) end
  end)
  if t.cycle then retireCopy(t);return end
  pcall(function()
   if valid(t.pose) and same(t.pose:GetOwner(),t.actor) then
    t.pose:SetVisibility(false,false)
    t.pose:K2_DestroyComponent(t.actor)
   end
  end)
 end
 local function close()
  for id in pairs(tracks) do stop(id) end
  finish()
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
   assert(not c:IsVisible(),'source_shown')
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
  local v=climb(t,now)
  local speed=math.sqrt(v.X*v.X+v.Y*v.Y+v.Z*v.Z)
  assert(speed<math.huge,'bad_velocity')
  local target=v.Z/math.max(2500,speed)
  local u=t.u+(target-t.u)*(1-math.exp(-9*(now-t.at)))
  if math.abs(target)<.0001 and math.abs(u)<.0001 then u=0 end
  if math.abs(u-target)<.0001 then u=target end
  if u~=t.u then drive(t,u) end
  t.at,t.u=now,u
 end
 -- FIX(vehicle-part-pose) #785: skeletal attachments belong to this viewer, never to the host's hull.
 -- Depends on: asset_packs projecting one exact-version mount chain, and shown supplying host-relative angles.
 local function loadPart(path,kind)
  local obj=StaticFindObject(path)
  if not valid(obj) then obj=env.load(path) end
  assert(valid(obj) and obj:GetFullName()==kind..' '..path,'part_asset')
  return obj
 end
 -- FIX(vehicle-cycle-lean-view) #1119: bank only a local copy. The source still drives the seat,
 -- camera, shots, animation and collision. A Y-forward mesh rolls about its local Y (Pitch).
 -- Depends on: the fleet's approved model and paints, the driver's own keys or a fresh host pose,
 -- and stop() restoring the source when the row disappears, changes or fails a read.
 local leaderChecked
 local function cycleCopy(t)
  local a,c=t.actor,t.source
  local mesh=c:GetSkeletalMeshAsset()
  local spec
  for _,choice in ipairs(env.rows.vehicles.choices) do
   if choice.spec.role=='grav_cycle' then spec=choice.spec end
  end
  local path=spec and spec.mesh..'.'..spec.mesh:match('([^/]+)$')
  assert(path and valid(mesh) and mesh:GetFullName()=='SkeletalMesh '..path,'cycle_mesh')
  t.actorName,t.rootName=a:GetFullName(),c:GetFullName()
  if not leaderChecked then
   env.signature('/Script/Engine.SkinnedMeshComponent:SetLeaderPoseComponent',
    {{'NewLeaderBoneComponent','ObjectProperty',0},{'bForceUpdate','BoolProperty',8},{'bInFollowerShouldTickPose','BoolProperty',9}})
   leaderChecked=true
  end
  local cls=loadPart('/Script/Engine.SkeletalMeshComponent','Class')
  local p=a:AddComponentByClass(cls,true,{Translation={X=0,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},
                                        Scale3D={X=1,Y=1,Z=1}},false)
  assert(valid(p) and p.bReplicates==false and same(p:GetOwner(),a) and not same(p,c),'cycle_copy')
  t.pose,t.mesh,t.forwardX=p,mesh,spec.forward_x
  t.copyName,t.copyAddress=p:GetFullName(),p:GetAddress()
  p:SetVisibility(false,false)
  p:SetCollisionEnabled(0)
  assert(p:K2_AttachToComponent(c,FName('None'),2,2,2,false),'cycle_attach')
  p:SetSkeletalMeshAsset(mesh)
  p:SetLeaderPoseComponent(c,true,false)
  for i=0,#spec.paints-1 do
   local mat=c:GetMaterial(i)
   assert(valid(mat),'cycle_paint')
   p:SetMaterial(i,mat)
   assert(same(p:GetMaterial(i),mat),'cycle_copy_paint')
  end
 end
 local function bank(t,side)
  local a,c,p=t.actor,t.source,t.pose
  local row=t.row
  assert(here(a) and allowed(row,a) and same(row.actor,a) and same(a.RootComponent,c)
     and same(c:GetSkeletalMeshAsset(),t.mesh) and valid(p) and same(p:GetOwner(),a)
     and p.bReplicates==false and p:GetCollisionEnabled()==0 and same(p:GetAttachParent(),c)
     and same(p:GetSkeletalMeshAsset(),t.mesh),'cycle_changed')
  if row.panelWeights and row.shapeRev~=t.shapeRev then
   view.deformCycle(p,row.panelWeights)
   t.shapeRev=row.shapeRev
  end
  local pitch,roll=t.forwardX and 0 or side*10,t.forwardX and side*10 or 0
  if side~=t.side then
   p:K2_SetRelativeRotation({Pitch=pitch,Yaw=0,Roll=roll},false,{},true)
   t.side=side
  end
  local r=p.RelativeRotation
  assert(math.abs(r.Pitch-pitch)<.001 and math.abs(r.Yaw)<.001 and math.abs(r.Roll-roll)<.001,'cycle_rotation')
  if not t.hidden then
   assert(c:IsVisible() and original(t) and tracks[row.id]==t,'cycle_source')
   t.hidden=true
   local ok=pcall(function() c:SetVisibility(false,false) end)
   -- A setter can synchronously stop the service before applying its write.
   if tracks[row.id]~=t then
    restore(t)
    if pending[t] then restore(t,true) end
    return
   end
   assert(ok and not c:IsVisible() and original(t) and here(p) and same(p:GetOwner(),a)
      and same(p:GetAttachParent(),c) and p.bReplicates==false and tracks[row.id]==t,'cycle_hidden')
   p:SetVisibility(true,false)
  end
  assert(p:IsVisible() and not c:IsVisible(),'cycle_visibility')
 end
 local function mount(t,spec)
  local parent=t.byName[spec.parent].component
  local socket=FName(spec.parent_socket)
  assert(parent:GetBoneIndex(socket)>=0 or parent:DoesSocketExist(socket),'missing_mount')
  local cls=loadPart(spec.turns and '/Script/Engine.PoseableMeshComponent'
                    or '/Script/Engine.SkeletalMeshComponent','Class')
  local mesh=loadPart(spec.mesh,'SkeletalMesh')
  local c=t.actor:AddComponentByClass(cls,true,{Translation={X=0,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},
                                              Scale3D={X=1,Y=1,Z=1}},false)
  local item={component=c,mesh=mesh,parent=parent,spec=spec,bones={}}
  t.parts[#t.parts+1],t.byName[spec.id]=item,item
  assert(valid(c) and c.bReplicates==false and same(c:GetOwner(),t.actor),'part_owner')
  c:SetVisibility(false,false)
  c:SetCollisionEnabled(0)
  c.VisibilityBasedAnimTickOption=0
  c:SetSkinnedAssetAndUpdate(mesh,true)
  for _,paint in ipairs(spec.materials) do
   local material=loadPart(paint.asset,'MaterialInstanceConstant')
   c:SetMaterial(paint.slot,material)
   assert(same(c:GetMaterial(paint.slot),material),'part_paint')
  end
  assert(c:K2_AttachToComponent(parent,socket,2,2,2,false),'attach_mount')
  local shapes=env.shapes
  local q,pos=shapes.rotator_quat(spec.offset.rotation),spec.offset.location
  if spec.child_socket then
   local name=FName(spec.child_socket)
   assert(c:GetBoneIndex(name)>=0 or c:DoesSocketExist(name),'missing_child_mount')
   local child=c:GetSocketTransform(name,socketComponent)
   local r=child.Rotation
   q=shapes.quat_mul(q,{X=-r.X,Y=-r.Y,Z=-r.Z,W=r.W})
   local a=child.Translation
   local back=shapes.rotate(q,{a.X,a.Y,a.Z})
   pos={pos[1]-back[1],pos[2]-back[2],pos[3]-back[3]}
  end
  c:K2_SetRelativeTransform({Rotation=q,Translation={X=pos[1],Y=pos[2],Z=pos[3]},Scale3D={X=1,Y=1,Z=1}},false,{},true)
  for _,turn in ipairs(spec.turns or {}) do
   local name=FName(turn.bone)
   assert(c:GetBoneIndex(name)>=0,'part_bone')
   local rest=copy(c:GetSocketTransform(name,socketComponent))
   local axis=shapes.rotate(rest.Rotation,turn.axis_vector)
   local sign=turn.axis=='yaw' and axis[3] or -axis[2]
   assert(math.abs(sign)>.001,'part_axis')
   item.bones[#item.bones+1]={name=name,turn=turn,rest=rest,axis=axis,sign=sign>0 and 1 or -1}
  end
 end
 local function checkParts(t)
  local a,c=t.actor,t.source
  assert(tracks[t.row.id]==t and here(a) and allowed(t.row,a) and same(a,t.row.actor)
         and same(a.RootComponent,c) and same(c:GetSkeletalMeshAsset(),t.mesh) and c:IsVisible(),'changed_vehicle')
  for _,item in ipairs(t.parts) do
   local p=item.component
   assert(valid(p) and same(p:GetOwner(),a) and same(p:GetAttachParent(),item.parent)
          and same(p:GetSkinnedAsset(),item.mesh) and p:GetCollisionEnabled()==0 and p.bReplicates==false,'part_changed')
  end
 end
 -- Apply yaw first. Each sibling pitch pivot moves with yaw, never with the other sibling.
 -- Always start from the component-space bind pose, including the return to neutral.
 local function poseParts(t,aim,now)
  checkParts(t)
  -- A component-space setter can be silently refused. Check it on the next visit, with the same
  -- delayed-refresh tolerance as the TA mesh. Keep the last command still until the pose catches up.
  for _,item in ipairs(t.parts) do
   for _,b in ipairs(item.bones) do
    if b.target and not matches(b.target,item.component:GetSocketTransform(b.name,socketComponent)) then
     t.retryUntil=t.retryUntil or now+.5
     assert(now<t.retryUntil,'mount_pose_stalled')
     return
    end
   end
  end
  t.retryUntil=nil
  if t.ready and t.applied==aim then return end
  local shapes=env.shapes
  for _,item in ipairs(t.parts) do
   local yaw,pivot
   for _,b in ipairs(item.bones) do
    local turn,k=b.turn,b.axis
    local seat=aim and aim[turn.seat=='driver' and 'driver' or 'gunner']
    local angle=seat and seat[turn.axis] or turn.rest
    local half=math.rad(angle-turn.rest)*.5*b.sign
    local s=math.sin(half)/math.sqrt(k[1]^2+k[2]^2+k[3]^2)
    local delta={X=k[1]*s,Y=k[2]*s,Z=k[3]*s,W=math.cos(half)}
    local target=copy(b.rest)
    local point=target.Translation
    if turn.axis=='yaw' then
     yaw,pivot=delta,point
    else
     local offset=shapes.rotate(yaw,{point.X-pivot.X,point.Y-pivot.Y,point.Z-pivot.Z})
     point.X,point.Y,point.Z=pivot.X+offset[1],pivot.Y+offset[2],pivot.Z+offset[3]
     delta=shapes.quat_mul(yaw,delta)
    end
    target.Rotation=shapes.quat_mul(delta,b.rest.Rotation)
    item.component:SetBoneTransformByName(b.name,target,componentSpace)
    b.target=target
   end
  end
  if not t.ready then
   checkParts(t)
   for _,item in ipairs(t.parts) do item.component:SetVisibility(true,false) end
   t.ready=true
  end
  t.applied=aim
 end
 local function fire(id,seat,barrel,now)
  local t=tracks[id]
  if not t or not t.ready or view.shotSource(id)~=t.row then return end
  local barrels=t.model[seat==0 and 'driver' or 'gunner']
  local item=barrels and t.byName[barrels[barrel]]
  local rows=item and item.spec.fire
  if not rows or item.failed then return end
  local ok,reason=pcall(function()
   local after=rows[1].restart_after
   local n=item.nextClip or 1
   if after and item.lastClip and now-item.lastClip>after then n=1 end
   local path=rows[n].asset
   local clip=loadPart(path..'.'..path:match('([^/]+)$'),'AnimSequence')
   checkParts(t)
   local c=item.component
   c:SetAnimationMode(1,true)
   c:SetAnimation(clip)
   c:SetPlayRate(1)
   c:SetPosition(0,false)
   c:Play(false)
   item.lastClip,item.nextClip=now,rows[1].order and n%#rows+1 or 1
  end)
  if not ok then
   item.failed=true
   env.report('VEHICLE_PART_FIRE_SKIP|id='..id..'|'..tostring(reason):sub(1,110))
  end
 end
 local pilotCycle,pilotBank
 local function visit(row,now,aims)
  local role=env.rows and env.rows.roles and env.rows.roles[row.role]
  local model=role and role.mounted_model
  local tank=not model and row.role=='assault_tank'
  local cycle=not model and row.role=='grav_cycle'
  if (not model and not tank and not cycle and row.role~='scout_flier') or rejected[row] then return end
  if tank and not (aims and aims[row.id]) then skip(row,now,'no_aim') return end
  local id=row.id
  local t=tracks[id]
  if t and t.row~=row then stop(id); t=nil end
  -- The local driver's keys last exactly this frame. Only a host update has a delivery allowance.
  local side=cycle and (row==pilotCycle and pilotBank or
             row.leanAt and now>=row.leanAt and now-row.leanAt<1 and row.lean)
  if cycle and not ((side==1 or side==-1) and view.leanLive(row)) then
   if t then stop(id) end
   return
  end
  local ok,reason=pcall(function()
   if not t then
    local a=row.actor
    local why=not valid(a) and 'no_actor' or not here(a) and 'other_world' or not allowed(row,a) and 'not_admitted'
              or not valid(a.RootComponent) and 'no_root' or not a.RootComponent:IsVisible() and 'hidden' or nil
    if why then skip(row,now,why) return end
    waits[row]=nil
    t={row=row,actor=a,source=a.RootComponent,deadline=now+1,tank=tank}
    tracks[id]=t
    if cycle then
     t.cycle=true
     cycleCopy(t)
     bank(t,side)
    elseif model then
     t.model,t.mesh,t.parts,t.byName=model,t.source:GetSkeletalMeshAsset(),{},{role={component=t.source}}
     assert(valid(t.mesh) and t.mesh:GetFullName()=='SkeletalMesh '..model.mesh,'mount_source')
     for _,spec in ipairs(model.parts) do mount(t,spec) end
     poseParts(t,aims and aims[id],now)
    else
     create(t)
    end
   elseif t.cycle then
    bank(t,side)
   elseif t.model then
    poseParts(t,aims and aims[id],now)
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
 -- FIX(vehicle-turret-smooth) T3BackEndServer#944: a turret is drawn turning every frame, for its driver, its gunner
 -- and everybody watching. A seat's drawn aim glides from where it is drawn to each aim record over AIM_EVERY s (the
 -- records' spacing, vehicle_host.lua publishPose()), never faster than the seat's turn rates (vehicle_hover.lua
 -- turns(), as the host turns it), and turns on through a record that does not come.
 -- This player's own driver seat follows their own look at once (own: the host's law, vehicle_mounts.lua step() at the
 -- seat's rates with the pitch held on the hull, on the look this Starter sends). The host's aim is the one that counts
 -- for the shot: once the look and the host's aim have both held still for SETTLE s and still differ, the drawn
 -- turret turns to the host's at the seat's rates. A shot is drawn from the muzzle of the turret as drawn here.
 -- Depends on: vehicle_client.lua handing shown() the host's aim records, rate(id,seat) from vehicle_hover.lua
 -- turns() and own from its ownTurret(); AIM_EVERY and SETTLE matching vehicle_host.lua publishPose()'s record
 -- spacing and repeat; vehicle_client.lua's muzzleAt() and aiming guide reading what shown() returns.
 local AIM_EVERY,SETTLE,SAME=.1,.5,.01
 local seats={'driver','gunner'}
 local drawnAims,shownAims,shownAt={},{},nil
 local function wrap(x) return (x+180)%360-180 end
 local function most(d,limit)
  if limit and math.abs(d)>limit then return limit*(d>0 and 1 or -1) end
  return d
 end
 local function capped(s,r,yaw,pitch,dt)
  s.yaw=wrap(s.yaw+most(wrap(yaw-s.yaw),r and r.yawRate*dt))
  s.pitch=s.pitch+most(pitch-s.pitch,r and r.pitchRate*dt)
 end
 local function follow(s,r,now,dt)
  local u=math.min(1,math.max(0,(now-s.at)/AIM_EVERY))
  capped(s,r,s.from.yaw+wrap(s.to.yaw-s.from.yaw)*u,s.from.pitch+(s.to.pitch-s.from.pitch)*u,dt)
 end
 local function differ(a,b) return math.abs(wrap(a.yaw-b.yaw))>SAME or math.abs(a.pitch-b.pitch)>SAME end
 local function predict(e,s,r,own,now,dt)
  local goal=own.target({yaw=s.yaw,pitch=s.pitch})
  if not goal then return follow(s,r,now,dt) end
  if not e.goal or differ(goal,e.goal) then e.goal,e.goalAt=goal,now end
  if now-math.max(e.goalAt,s.changed)>=SETTLE and differ(s.to,goal) then
   return capped(s,r,s.to.yaw,s.to.pitch,dt)
  end
  local n=own.step({yaw=s.yaw,pitch=s.pitch},dt)
  if n then s.yaw,s.pitch=n.yaw,n.pitch end
 end
 local function seatOf(a) return {yaw=a.yaw,pitch=a.pitch} end
 local function shown(now,aims,rate,own)
  if type(aims)~='table' then return end
  if shownAt and now<shownAt then drawnAims,shownAims,shownAt={},{},nil end
  local dt=shownAt and math.min(1,now-shownAt) or 0
  -- A new aim's turn starts at the last frame, so the frame that brings it turns on, not stands still.
  local before=shownAt or now
  shownAt=now
  local out={}
  for id,rec in pairs(aims) do
   local e=drawnAims[id]
   if not e then
    e={rec=rec}
    for _,k in ipairs(seats) do
     local a=rec[k]
     e[k]={yaw=a.yaw,pitch=a.pitch,from=seatOf(a),to=seatOf(a),at=now,changed=now}
    end
    drawnAims[id]=e
   elseif e.rec~=rec then
    e.rec=rec
    for _,k in ipairs(seats) do
     local a,s=rec[k],e[k]
     if a.yaw~=s.to.yaw or a.pitch~=s.to.pitch then
      s.from,s.to,s.at,s.changed=seatOf(s),seatOf(a),before,now
     end
    end
   end
   for _,k in ipairs(seats) do
    local s,r=e[k],rate and rate(id,k)
    if own and own.id==id and k=='driver' then predict(e,s,r,own,now,dt) else follow(s,r,now,dt) end
   end
   local d,g,was=e.driver,e.gunner,shownAims[id]
   if was and was.driver.yaw==d.yaw and was.driver.pitch==d.pitch and was.gunner.yaw==g.yaw
      and was.gunner.pitch==g.pitch then
    out[id]=was
   else
    out[id]={driver=seatOf(d),gunner=seatOf(g)}
   end
  end
  for id in pairs(drawnAims) do if not aims[id] then drawnAims[id]=nil end end
  shownAims=out
  return out
 end
 local function tick(now,aims,poses,own,side)
  finish()
  -- Forget the previous pilot's update on taking the controls, not when yielding them.
  if side and own~=pilotCycle then own.lean,own.leanAt=nil,nil end
  pilotCycle,pilotBank=side and own or nil,side
  if last and now<last then close();nextScan=0;nextFrame=0 end
  last=now
  -- A tap may be shorter than the regular fleet scan.
  if now<nextScan and own and side and side~=0 and not tracks[own.id] then visit(own,now,aims) end
  if now<nextFrame then
   -- vehicle-turret-smooth: a turret already drawn turns every frame; everything else keeps to 30 a second.
   for id,t in pairs(tracks) do
    if (t.cycle or t.tank and t.hidden or t.model) and (view.replica(id)==t.row or (poses and poses[id]==t.row)) then
     visit(t.row,now,aims)
    elseif t.cycle then stop(id)
    end
   end
   return
  end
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
   if row.actor and not view.replica(id) then visit(row,now,aims) end
  end
  for id,t in pairs(tracks) do if t.seen~=now then stop(id) end end
 end
 -- FIX(vehicle-weapon-layers) #674
 -- Depends on: the visible pose replacing the actor's rest mesh only while the original is hidden.
 -- FIX(pack-socket-place) #1016: the gun's socket is a pack row placed on this mesh by vehicle_anim's place(); the
 -- cooked mesh has no sockets, so this hands over only the visible mesh.
 -- Depends on: vehicle_shot placing the pack socket row with place().
 function view.shotMesh(row)
  local t=tracks[row.id]
  local a=row.actor
  if not here(a) then return end
  local c=t and t.row==row and t.hidden and t.pose or a.RootComponent
  if not here(c) or not same(c:GetOwner(),a) or not c:IsVisible() then return end
  return c
 end
 -- FIX(vehicle-rider-lean) T3BackEndServer#1654 #1452 #1119: the tilt of the part drawn for this hull now, for its
 -- riders (vehicle_station.lua leanSync()), as TA hangs a rider on the vehicle mesh's seat socket (SitDriver,
 -- SetBase). The part is the one view.shotMesh names: the model, or the Grav Cycle's lean copy while it is shown, so
 -- the model's own attitude and the copy's lean on top of it both count, on every vehicle and seat. part names it, so
 -- a switch is seen; shown() says whether it is still the one drawn. read() gives its world rotation with its own
 -- tilt from level on the hull (asset_pack_shapes tilt_of(): turn, the world quaternion P*O^-1*H^-1 from the part's
 -- rotation P, the model's turn on the capsule O and the hull capsule's rotation H; pitch, yaw and roll, the tilt's
 -- own in the capsule's frame, never P's Euler numbers) and its origin (pivot). The lean copy's bank and the local
 -- pilot's pose are part of P, so they count alike. Nil without a bound replica or a shown part.
 -- Depends on: view.shotMesh naming the shown part; the model hung on the hull's capsule at its centre with
 -- row.model.offset() (vehicle_model.lua spawnVisual(), tilt(), pilotPose()); bank() tilting the copy on the model.
 function view.riderLean(id)
  local row=view.replica(id)
  local c=row and view.shotMesh(row)
  if not c then return end
  return {part=c:GetAddress(),shown=function() return here(c) and c:IsVisible() end,read=function()
   -- FIX(test-lines-null-reads) T3BackEndServer#1656 [MUST STAY ACTIVE]: the part is looked at again before any read; a handle is kept
   -- across frames. Depends on: here() asking the engine first (valid).
   assert(here(c),'rider lean part')
   local cap=here(row.pawn) and row.pawn.RootComponent
   assert(cap and here(cap) and type(row.model.offset)=='function','rider lean hull')
   local at=c:K2_GetComponentLocation()
   local turn,own=env.shapes.tilt_of(c:K2_GetComponentRotation(),row.model.offset(),cap:K2_GetComponentRotation())
   return {turn=turn,pivot={at.X,at.Y,at.Z},pitch=own.pitch,yaw=own.yaw,roll=own.roll}
  end}
 end
 return {tick=tick,close=close,shown=shown,fire=fire}
end
