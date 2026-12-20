-- Local-only deployment lights and centre ring. Never move a pad actor,
-- collision shape or replicated vehicle.
return function(env)
 local valid,world=env.valid,env.world
 local pads,running={},{}
 local duration=2.5
 local color={{R=.045,G=.45,B=1,A=1},{R=1,G=.095,B=.025,A=1}}
 for _,p in ipairs(env.actors) do
  if p.role=='vehicle_pad' and env.pads[p.id] then
   pads[p.id]={owner=env.pads[p.id],team=p.team,frame=env.shapes.source_transform(p.source_transform)}
  end
 end
 local function here(actor)
  if not valid(actor) or actor.bReplicates~=false then return false end
  local w=actor:GetWorld()
  return valid(w) and valid(world) and w:GetAddress()==world:GetAddress()
 end
 -- The .002 pad has no motion clip. BaseRotate is a rigid centre ring
 -- with no child joints. Keep the collision and the #633 reference mesh
 -- intact. Animate a local copy only after a hidden round-trip check.
 local path='/Game/Community/AssetPacks/TA/BASE/VehiclePad/SK_STN_VehicleSpawner.SK_STN_VehicleSpawner'
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function restore(cue)
  local t=cue.ring
  if not t then return end
  cue.ring=nil
  pcall(function()
   if t.hidden and valid(t.source) and same(t.source:GetOwner(),t.owner)
    and same(t.source:GetSkeletalMeshAsset(),t.mesh) then t.source:SetVisibility(true,false) end
  end)
  pcall(function()
   if valid(t.pose) and same(t.pose:GetOwner(),t.owner) then
    t.pose:SetVisibility(false,false)
    t.pose:K2_DestroyComponent(t.owner)
   end
  end)
 end
 local function build(t)
  local c=t.source
  assert(same(c:GetOwner(),t.owner) and c.bReplicates==false and c:IsVisible()
   and c:GetCollisionEnabled()==0 and c:GetNumBones()==112,'pad_source')
  t.mesh=c:GetSkeletalMeshAsset()
  assert(valid(t.mesh) and t.mesh:GetFullName()=='SkeletalMesh '..path,'pad_asset')
  local cls=StaticFindObject('/Script/Engine.PoseableMeshComponent')
  assert(valid(cls) and cls:GetFullName()=='Class /Script/Engine.PoseableMeshComponent','pad_class')
  local p=t.owner:AddComponentByClass(cls,true,{Translation={X=0,Y=0,Z=0},
    Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}},false)
  t.pose=p
  assert(valid(p) and same(p:GetOwner(),t.owner) and p.bReplicates==false,'pad_component')
  p:SetVisibility(false,false)
  p:SetCollisionEnabled(0)
  p.VisibilityBasedAnimTickOption=0
  assert(p:K2_AttachToComponent(c,FName('None'),2,2,2,false),'pad_attach')
  p:SetSkinnedAssetAndUpdate(t.mesh,true)
  for i=0,1 do
   local material=c:GetMaterial(i)
   assert(valid(material),'pad_material')
   p:SetMaterial(i,material)
   assert(same(p:GetMaterial(i),material),'pad_material')
  end
  assert(p:GetNumBones()==112 and p:GetCollisionEnabled()==0,'pad_setup')
 end
 local function matches(a,b)
  for _,k in ipairs({'X','Y','Z'}) do
   if not (math.abs(a.Translation[k]-b.Translation[k])<=.5
       and math.abs(a.Scale3D[k]-b.Scale3D[k])<=.001) then return false end
  end
  local q,r=a.Rotation,b.Rotation
  return math.abs(1-math.abs(q.X*r.X+q.Y*r.Y+q.Z*r.Z+q.W*r.W))<=.0001
 end
 local function turn(t,angle)
  local q,c,s=t.rest,math.cos(angle/2),math.sin(angle/2)
  local target={Translation=t.origin,Scale3D=t.scale,Rotation={
   X=c*q.X-s*q.Y,Y=s*q.X+c*q.Y,Z=c*q.Z+s*q.W,W=c*q.W-s*q.Z}}
  t.pose:SetBoneTransformByName(t.name,target,1) -- EBoneSpaces::ComponentSpace
  return target
 end
 local function rotate(cue,id,u)
  local t=cue.ring
  if not t then
   local source=env.padMeshes and env.padMeshes[id]
   if not source or u>.25 then return end
   t={source=source,owner=cue.pad.owner,deadline=u+.12}
   cue.ring=t
   build(t)
   return
  end
  local c,p=t.source,t.pose
  assert(same(c,env.padMeshes[id]) and same(c:GetOwner(),t.owner) and same(c:GetSkeletalMeshAsset(),t.mesh)
   and valid(p) and same(p:GetAttachParent(),c) and same(p:GetSkinnedAsset(),t.mesh)
   and p:GetCollisionEnabled()==0 and p.bReplicates==false,'pad_changed')
  if not t.rest then
   for i=0,111 do
    local name=c:GetBoneName(i)
    if p:GetBoneIndex(name)~=i or not matches(c:GetRefPoseTransform(i),p:GetSocketTransform(name,3)) then
     assert(u<t.deadline,'pad_bind')
     return
    end
   end
   t.name=FName('BaseRotate')
   assert(p:GetBoneIndex(t.name)>=0,'pad_joint')
   local a=p:GetSocketTransform(t.name,2) -- RTS_Component
   local v,q,k=a.Translation,a.Rotation,a.Scale3D
   assert(v.X^2+v.Y^2+v.Z^2<.25,'pad_pivot')
   t.origin,t.scale={X=v.X,Y=v.Y,Z=v.Z},{X=k.X,Y=k.Y,Z=k.Z}
   t.rest={X=q.X,Y=q.Y,Z=q.Z,W=q.W}
   t.probe=turn(t,math.rad(8))
   return
  end
  if not t.hidden then
   if not matches(t.probe,p:GetSocketTransform(t.name,2)) then
    assert(u<t.deadline,'pad_stalled')
    return
   end
   assert(c:IsVisible(),'pad_hidden')
   t.hidden=true
   c:SetVisibility(false,false)
   p:SetVisibility(true,false)
   env.report('VEHICLE_PAD_ROTATION|id='..id)
  end
  turn(t,2*math.pi*u*u*(3-2*u))
 end
 local function remove(id)
  local cue=running[id]
  if not cue then return end
  running[id]=nil
  restore(cue)
  for _,lamp in ipairs(cue.lamps) do
   pcall(function()
    if valid(lamp) then
     lamp:SetIntensity(0)
     lamp:K2_DestroyComponent(cue.pad.owner)
    end
   end)
  end
 end
 local function clear()
  for id in pairs(running) do remove(id) end
 end
 local function begin(id,now,serial,cancel)
  local pad=pads[id]
  if not pad then return end
  if serial then
   if pad.latest and (serial<pad.latest or (serial==pad.latest and not cancel)) then return end
   pad.latest=serial
   remove(id)
   if cancel then return end
  elseif pad.latest or running[id] then return end
  if not here(pad.owner) or not pad.frame then return end
  local n=0
  for _ in pairs(running) do n=n+1 end
  if n>=8 then return end
  running[id]={pad=pad,start=now,lamps={}}
 end
 local function update(cue,u)
  local pad=cue.pad
  local frame=pad.frame
  local unit=env.rows.cm_per_unit*frame.scale
  local radius=355*unit*(1-u^3)
  local height=(110+40*u)*unit
  local angle=2*math.pi*(u+u^2)
  local brightness=math.sin(math.pi*u)^.5*(1+u*3)
  for i=1,2 do
   local x,y=math.cos(angle)*radius,math.sin(angle)*radius
   local d=env.shapes.rotate(frame.rotation,{x,y,height})
   local p=frame.position
   local at={X=p[1]+d[1],Y=p[2]+d[2],Z=p[3]+d[3]}
   local lamp=cue.lamps[i]
   if not lamp then
    local cls=StaticFindObject('/Script/Engine.PointLightComponent')
    assert(valid(cls) and cls:GetFullName()=='Class /Script/Engine.PointLightComponent','point_light_class')
    local tr={Translation=at,Rotation=frame.rotation,Scale3D={X=1,Y=1,Z=1}}
    lamp=pad.owner:AddComponentByClass(cls,true,tr,false)
    assert(valid(lamp),'point_light_missing')
    cue.lamps[i]=lamp
    lamp:SetMobility(2)
    lamp:SetCastShadows(false)
    lamp:SetAttenuationRadius(295*unit)
    lamp:SetLightColor(color[pad.team],false)
   end
   assert(valid(lamp),'point_light_lost')
   lamp:K2_SetWorldLocation(at,false,{},true)
   lamp:SetIntensity(125*brightness)
   angle=angle+math.pi
  end
 end
 local function tick(now)
  for id,cue in pairs(running) do
   local u=(now-cue.start)/duration
   if u>=1 or u<0 or not here(cue.pad.owner) then remove(id)
   elseif not cue.due or now>=cue.due then
    cue.due=now+1/30
    if not cue.static then
     local ok,why=pcall(rotate,cue,id,u)
     if not ok then
      restore(cue)
      cue.static=true
      local reason=tostring(why):match('(pad_%w+)$') or 'unavailable'
      env.report('VEHICLE_PAD_STATIC|id='..id..'|reason='..reason)
     end
    end
    update(cue,u)
   end
  end
 end
 return {begin=begin,tick=tick,close=clear}
end
