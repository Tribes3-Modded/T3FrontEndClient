-- Cosmetic breakup after a host-confirmed hull loss. The network actor may
-- disappear before its controller message. Cache a short local pose sample,
-- never a pawn or rider, and never detach parts of a live vehicle.
return function(env,view)
 -- UE 5.3 uses different enums for the socket getter and bone setter.
 -- Actor space includes the owning actor's transform, even on a local effect.
 local socketComponent,componentSpace=2,1 -- RTS_Component, EBoneSpaces::ComponentSpace
 local world,valid,shapes=env.world,env.valid,env.shapes
 local roots={
  -- Each branch is a separate skinned island. Never split a triangle or
  -- move the two weighted front wheel bones independently. Velocities are
  -- in model units/s, rotations in degrees/s, relative to the intact shell.
  grav_cycle={14,{'handleSteering',68,154,110,230},{'B_axel',-85,-160,70,-290}},
  scout_flier={24,{'L_rearEngine',174,-182,80,-270},{'R_rearEngine',-174,-182,115,240},
                  {'L_frontEngineBase_pt',202,145,135,320},{'R_frontEngineBase_pt',-202,145,95,-275}},
  assault_tank={104,{'turretRotate',54,-90,155,90},{'L_engine_pt',158,95,82,280},
                    {'R_engine_pt',-158,95,125,-225}}
 }
 local specs,owners,latest,active={},{},{},{}
 local locations={} -- Copy the position even when the optional shell cannot be built.
 local last,scan,frame=0,0,0
 for _,choice in ipairs(env.rows.vehicles.choices) do specs[choice.spec.role]=choice.spec end
 for _,r in ipairs(env.actors) do
  if r.role=='vehicle_pad' and env.pads[r.id] then owners[r.team]=env.pads[r.id] end
 end
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(a)return valid(a) and same(a:GetWorld(),world) end
 local function localOwner(a)return here(a) and a.bReplicates==false end
 local function xyz(v)return {X=v.X,Y=v.Y,Z=v.Z} end
 local function copy(t)
  local q=t.Rotation
  return {Translation=xyz(t.Translation),Rotation={X=q.X,Y=q.Y,Z=q.Z,W=q.W},Scale3D=xyz(t.Scale3D)}
 end
 local function matches(a,b)
  for _,k in ipairs({'X','Y','Z'}) do
   if not (math.abs(a.Translation[k]-b.Translation[k])<=.5
      and math.abs(a.Scale3D[k]-b.Scale3D[k])<=.001) then return false end
  end
  local q,r=a.Rotation,b.Rotation
  return math.abs(1-math.abs(q.X*r.X+q.Y*r.Y+q.Z*r.Z+q.W*r.W))<=.0001
 end
 local function remove(id)
  local t=active[id]
  active[id]=nil
  for _,key in ipairs({'lamp','pose'}) do
   pcall(function()
    local c=t[key]
    if valid(c) and localOwner(t.owner) and same(c:GetOwner(),t.owner) then
     c:SetVisibility(false,false)
     c:K2_DestroyComponent(t.owner)
    end
   end)
  end
 end
 local function clear()
  for id in pairs(active) do remove(id) end
  latest,locations,scan,frame={},{},0,0
 end
 local function sample(r,now)
  local id,spec=r.id,specs[r.role]
  if not spec or active[id] or not localOwner(owners[r.team]) then return end
  local c=r.actor.RootComponent
  local pos=xyz(c:K2_GetComponentLocation())
  locations[id]={pos=pos,owner=owners[r.team],role=r.role,at=now}
  local t=latest[id]
  if not t or t.spec~=spec or t.owner~=owners[r.team] then t={spec=spec,owner=owners[r.team]} end
  -- vehicle-kept-assets: read from the shown model at every sample, with the full names prepare() checks.
  local mesh=c:GetSkeletalMeshAsset()
  if not valid(mesh) then return end
  local materials,names={},{}
  for i=1,#spec.paints do
   local m=c:GetMaterial(i-1)
   if not valid(m) then return end
   materials[i],names[i]=m,m:GetFullName()
  end
  t.mesh,t.meshName,t.materials,t.materialNames=mesh,mesh:GetFullName(),materials,names
  local rot=c:K2_GetComponentRotation()
  t.pos=pos
  t.rotation=shapes.rotator_quat({rot.Pitch,rot.Yaw,rot.Roll})
  t.v=xyz(r.pawn:GetVelocity())
  t.at=now
  latest[id]=t
 end
 local function component(t,kind)
  local key='/Script/Engine.'..kind
  local cls=StaticFindObject(key)
  assert(valid(cls) and cls:GetFullName()=='Class '..key,'debris_class')
  local c=t.owner:AddComponentByClass(cls,true,{Translation=t.pos,Rotation=t.rotation,
          Scale3D={X=1,Y=1,Z=1}},false)
  assert(valid(c) and same(c:GetOwner(),t.owner) and c.bReplicates==false,'local_debris_required')
  return c
 end
 local function flash(t)
  local lamp=component(t,'PointLightComponent')
  t.lamp=lamp
  lamp:SetMobility(2)
  lamp:SetCastShadows(false)
  lamp:SetAttenuationRadius(520*t.spec.scale)
  lamp:SetLightColor({R=1,G=.26,B=.035,A=1},false)
  lamp:K2_SetWorldLocation(t.pos,false,{},true)
  lamp:SetIntensity(1900)
 end
 -- FIX(vehicle-kept-assets) T3BackEndServer#1248: the wreck is drawn only from the model's mesh and materials as
 -- they still are: valid with the same full name, or found again by that path. The model that held them is gone by
 -- now, and a freed slot can come back as another object that IsValid() accepts.
 -- Depends on: sample() reading them with their full names; StaticFindObject never returning an object the collector
 -- has marked (UE 5.3 UObjectHash.cpp 712); a failed prepare() only skipping this wreck (tick()'s pcall).
 local function kept(o,name)
  if valid(o) and o:GetFullName()==name then return o end
  local path=type(name)=='string' and name:match('^%S+ (.+)$')
  local found=path and StaticFindObject(path)
  if valid(found) and found:GetFullName()==name then return found end
 end
 local function prepare(t)
  t.mesh=assert(kept(t.mesh,t.meshName),'debris_mesh_gone')
  for i,m in ipairs(t.materials) do t.materials[i]=assert(kept(m,t.materialNames[i]),'debris_material_gone') end
  local scale=t.spec.scale
  local p=component(t,'PoseableMeshComponent')
  t.pose=p
  p:SetVisibility(false,false)
  p:SetMobility(2)
  p:SetCollisionEnabled(0)
  p:SetAbsolute(true,true,true)
  p.VisibilityBasedAnimTickOption=0
  p:SetSkinnedAssetAndUpdate(t.mesh,true)
  assert(same(p:GetSkinnedAsset(),t.mesh) and p:GetNumBones()==t.parts[1],'debris_mesh')
  for i,m in ipairs(t.materials) do
   assert(valid(m),'debris_material')
   p:SetMaterial(i-1,m)
   assert(same(p:GetMaterial(i-1),m),'debris_slot')
  end
  p:K2_SetWorldTransform({Translation=t.pos,Rotation=t.rotation,
    Scale3D={X=scale,Y=scale,Z=scale}},false,{},true)
 end
 local function scatter(t,age)
  local p=t.pose
  local alpha=math.min(age,.65)
  for i=2,#t.parts do
   local d=t.parts[i]
   local b=t.bones[i]
   local v=b.base.Translation
   b.target={Translation={X=v.X+d[2]*alpha,Y=v.Y+d[3]*alpha,Z=v.Z+d[4]*alpha},
      Rotation=shapes.quat_mul(shapes.rotator_quat({d[5]*alpha,0,d[5]*alpha*.44}),b.base.Rotation),
      Scale3D=b.base.Scale3D}
   p:SetBoneTransformByName(b.name,b.target,componentSpace)
  end
 end
 local function animate(t,age)
  local p=t.pose
  assert(valid(p) and same(p:GetOwner(),t.owner) and p.bReplicates==false and p:GetCollisionEnabled()==0
      and same(p:GetSkinnedAsset(),t.mesh),'debris_owner')
  if not t.bones then
   -- The hidden pose must match every parent-space reference transform.
   for i=0,t.parts[1]-1 do
    local n=p:GetBoneName(i)
    if not matches(p:GetRefPoseTransform(i),p:GetSocketTransform(n,3)) then return end
   end
   t.bones={}
   for i=2,#t.parts do
    local n=FName(t.parts[i][1])
    assert(p:GetBoneIndex(n)>=0,'debris_bone')
    t.bones[i]={name=n,base=copy(p:GetSocketTransform(n,socketComponent))}
   end
   scatter(t,math.max(.035,age))
   return
  end
  for _,b in pairs(t.bones) do
   if not matches(b.target,p:GetSocketTransform(b.name,socketComponent)) then return end
  end
  -- Only cosmetic motion. Carry a bounded fraction of the last observed
  -- velocity, then let the parts arc back down under gravity.
  local v,at=t.v,t.pos
  local f=math.min(.18,450/math.max(1,math.sqrt(v.X*v.X+v.Y*v.Y+v.Z*v.Z)))
  local z=math.max(0,math.min(160,v.Z*f))
  p:K2_SetWorldLocation({X=at.X+age*v.X*f,Y=at.Y+age*v.Y*f,
        Z=at.Z+age*(320+z-490*age)},false,{},true)
  if not t.shown then p:SetVisibility(true,false);t.shown=true end
  scatter(t,age)
 end
 local function begin(id,now)
  local t=latest[id]
  if not t or active[id] or t.spent or now<t.at or now-t.at>=1 or not localOwner(t.owner) then return end
  local n=0
  for _ in pairs(active) do n=n+1 end
  if n>=8 then return end
  t.spent,t.start=true,now
  active[id]=t
  pcall(flash,t)
 end
 local function confirmed(id,now)
  local loc=locations[id]
  begin(id,now)
  if loc and now>=loc.at and now-loc.at<1 then return loc end
 end
 local function update(t,id,age)
  if valid(t.lamp) then t.lamp:SetIntensity(1900*math.max(0,1-age/.24)^2) end
  -- A blocked ejection can deliberately keep the real actor around.
  if not t.parts then
   if age>.23 or view.replica(id) then return end
   t.parts=assert(roots[t.spec.role])
   prepare(t)
  elseif not t.shown and age>.32 then
   remove(id)
  else animate(t,age) end
 end
 local warned
 local function tick(now)
  if now<last then clear() end
  last=now
  if now>=scan then
   scan=now+.075
   view.eachReplica(function(r)sample(r,now)end)
   for id,t in pairs(latest) do if now-t.at>=1 then latest[id]=nil end end
   for id,t in pairs(locations) do if now-t.at>=1 then locations[id]=nil end end
  end
  if now<frame or not next(active) then return end
  frame=now+1/40
  for id,t in pairs(active) do
   local age=now-t.start
   if age>=.65 or age<0 or not localOwner(t.owner) then remove(id)
   else
    local ok,why=pcall(update,t,id,age)
    if not ok then
     remove(id)
     if not warned then warned=true;env.report('VEHICLE_DEBRIS_SKIPPED|'..tostring(why):sub(1,100)) end
    end
   end
  end
 end
 return {begin=confirmed,tick=tick,close=clear}
end
