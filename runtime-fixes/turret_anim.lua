-- TA base turret aim and recoil on the pack model (#648, T3BackEndServer#872). Local-only art: it never moves the
-- retail turret, its collision or its shots. The retail turret replicates where it aims: its actor yaw, and its pitch
-- as Pawn.RemoteViewPitch (one byte, 360/256 degrees a step; probe 1, Dec 20). Each fire reaches every client as
-- GameplayCue.Shoot.Fire on the turret's own ability system component (probe 2, Dec 20). TA's own controls do the
-- rest (pack.json model.aim, Tribes3MapTool#427): each look_at row turns its bone about its one allowed axis toward
-- the aim, within its limit, at its interp speed; each recoil row kicks its bone for its duration.
-- FIX(turret-model-aim) #648
-- Depends on: client.lua binding only a base_turret model whose reference pose check passed (#633); model.aim
-- validated by the backend (asset-pack-aim-contract); Pawn.RemoteViewPitch and the actor yaw being the retail
-- turret's replicated aim; PoseableMeshComponent SetBoneTransformByName in component space.
return function(env)
 local valid,quat,mul,rotate=env.valid,env.rotator_quat,env.quat_mul,env.rotate
 local COMPONENT_SPACE,RTS_COMPONENT=1,2
 local ROTATOR_RADIANS=2*math.pi/65536
 local POSE_UNITS,POSE_TICKS=1.0,40
 local items,byOwner={},{}
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 -- FIX(turret-role-animation) #661
 -- Depends on: client.lua passing the placement role after the aim specification.
 local function report(item,tag,extra)
  env.report(tag..'|id='..tostring(item.id)..'|role='..tostring(item.role)..(extra or ''))
 end
 local function conj(q) return {X=-q.X,Y=-q.Y,Z=-q.Z,W=q.W} end
 local function axis_quat(k,angle)
  local s=math.sin(angle/2)
  return {X=k[1]*s,Y=k[2]*s,Z=k[3]*s,W=math.cos(angle/2)}
 end
 local function dot(a,b) return a[1]*b[1]+a[2]*b[2]+a[3]*b[3] end
 local function cross(a,b) return {a[2]*b[3]-a[3]*b[2],a[3]*b[1]-a[1]*b[3],a[1]*b[2]-a[2]*b[1]} end
 local LOOK={AXIS_X={1,0,0},AXIS_Y={0,1,0},AXIS_Z={0,0,1}}
 -- The aim as a direction in the model's component space, from the replicated yaw and the RemoteViewPitch byte.
 local function aim_direction(world_rotation,yaw_degrees,pitch_byte)
  local pitch=pitch_byte*360/256
  if pitch>180 then pitch=pitch-360 end
  local y,p=math.rad(yaw_degrees),math.rad(pitch)
  return rotate(conj(world_rotation),{math.cos(p)*math.cos(y),math.cos(p)*math.sin(y),math.sin(p)}),pitch
 end
 -- The signed angle that turns the bone's look axis toward d about its one allowed bone-space axis.
 local function turn_toward(row,q,d)
  local allowed
  for index,flag in ipairs(row.allow_rotation) do
   if flag then assert(not allowed,'aim_axes');allowed=index end
  end
  assert(allowed,'aim_axis')
  local k=rotate(q,({{1,0,0},{0,1,0},{0,0,1}})[allowed])
  local look=assert(LOOK[row.look_at_axis],'aim_look_axis')
  local v=rotate(q,row.invert_look_at_axis and {-look[1],-look[2],-look[3]} or look)
  local vp={v[1]-k[1]*dot(v,k),v[2]-k[2]*dot(v,k),v[3]-k[3]*dot(v,k)}
  local dp={d[1]-k[1]*dot(d,k),d[2]-k[2]*dot(d,k),d[3]-k[3]*dot(d,k)}
  if dot(vp,vp)<1e-12 or dot(dp,dp)<1e-12 then return 0,k end
  return math.atan(dot(k,cross(vp,dp)),dot(vp,dp)),k
 end
 local function wrap(a)
  while a>math.pi do a=a-2*math.pi end
  while a<-math.pi do a=a+2*math.pi end
  return a
 end
 -- The pose for this frame: every look_at row in order, then every playing recoil row, from the reference pose.
 -- Returns {bone name: {rotation, translation}} in component space (source units).
 local function solve(item,d,dt)
  local pose={}
  for name,ref in pairs(item.ref) do pose[name]={q=ref.q,p=ref.p} end
  local function turn_subtree(bone,turn,pivot)
   for _,name in ipairs(item.below[bone]) do
    local b=pose[name]
    b.q=mul(turn,b.q)
    local r=rotate(turn,{b.p[1]-pivot[1],b.p[2]-pivot[2],b.p[3]-pivot[3]})
    b.p={pivot[1]+r[1],pivot[2]+r[2],pivot[3]+r[3]}
   end
  end
  for index,row in ipairs(item.spec.look_at) do
   local b=pose[row.bone]
   local want,k=turn_toward(row,b.q,d)
   if row.limit.enabled then
    local most=math.rad(row.limit.max_angle)
    want=math.max(-most,math.min(most,want))
   end
   local state=item.look[index]
   local step=math.min(1,dt*math.max(row.interp_speed,0))
   state.angle=row.interp_speed>0 and wrap(state.angle+wrap(want-state.angle)*step) or want
   if row.limit.enabled then
    local most=math.rad(row.limit.max_angle)
    state.angle=math.max(-most,math.min(most,state.angle))
   end
   turn_subtree(row.bone,axis_quat(k,state.angle*row.strength),b.p)
  end
  -- FIX(turret-recoil-rest) #640
  -- Depends on: apply writing the solved pose once when a kick expires, even outside the aim tree.
  for index,row in ipairs(item.spec.recoil or {}) do
   local kick=item.kicks[index]
   if kick then
    kick.left=kick.left-dt
    if kick.left<=0 then
     item.kicks[index]=nil
    -- Mark the final write without overwriting another control still moving this subtree.
    for _,name in ipairs(item.below[row.bone]) do pose[name].settled=true end
    else
     local alpha=kick.left/row.duration
     local since=row.duration-kick.left
     local blend=math.min(1,row.blend_in>0 and since/row.blend_in or 1)*math.min(1,row.blend_out>0 and kick.left/row.blend_out or 1)
     local function wave(part,axis)
      return part.amplitude[axis]*math.sin(kick.phase[part==row.rotation and 'rotation' or 'location'][axis]
                                           +kick.left*part.frequency[axis])*alpha*blend*row.strength
     end
     local b=pose[row.bone]
     local local_turn=quat({wave(row.rotation,1)*ROTATOR_RADIANS*180/math.pi,wave(row.rotation,2)*ROTATOR_RADIANS*180/math.pi,
                            wave(row.rotation,3)*ROTATOR_RADIANS*180/math.pi})
     local shift={wave(row.location,1),wave(row.location,2),wave(row.location,3)}
     -- Bone space: the kick turns and moves the bone in its own frame (TA's bBoneSpaceRecoil).
     local turn=row.bone_space and mul(mul(b.q,local_turn),conj(b.q)) or local_turn
     local move=row.bone_space and rotate(b.q,shift) or shift
     turn_subtree(row.bone,turn,b.p)
     for _,name in ipairs(item.below[row.bone]) do
      local c=pose[name]
      c.p={c.p[1]+move[1],c.p[2]+move[2],c.p[3]+move[3]}
     end
    end
   end
  end
  return pose
 end
 local function drop(item,reason)
  if item.dead then return end
  item.dead=true
  byOwner[item.key]=nil
  pcall(function() if valid(item.source) then item.source:SetVisibility(true,false) end end)
  pcall(function() if valid(item.pose) then item.pose:SetVisibility(false,false);item.pose:K2_DestroyComponent(item.owner) end end)
  report(item,'ASSET_PACK_TURRET_STATIC','|reason='..tostring(reason):gsub('[\r\n|]',' '):sub(1,120))
 end
 -- A checked turret model: a poseable copy carries the pack's controls on top of the reference pose.
 local function bind(id,source,owner,spec,role)
  local item={id=id,role=role,source=source,owner=owner,spec=spec,key=tostring(owner:GetAddress()),look={},kicks={},ticks=0}
  local ok,why=pcall(function()
   assert(type(spec)=='table' and type(spec.look_at)=='table' and #spec.look_at>0,'aim_spec')
   local class=StaticFindObject('/Script/Engine.PoseableMeshComponent')
   assert(valid(class) and class:GetFullName()=='Class /Script/Engine.PoseableMeshComponent','aim_class')
   local p=owner:AddComponentByClass(class,true,{Translation={X=0,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},
                                                 Scale3D={X=1,Y=1,Z=1}},false)
   item.pose=p
   assert(valid(p) and same(p:GetOwner(),owner),'aim_component')
   p:SetVisibility(false,false)
   p:SetCollisionEnabled(0)
   p.VisibilityBasedAnimTickOption=0
   assert(p:K2_AttachToComponent(source,FName('None'),2,2,2,false),'aim_attach')
   p:SetSkinnedAssetAndUpdate(source:GetSkeletalMeshAsset(),true)
   for i=0,source:GetNumMaterials()-1 do
    local material=source:GetMaterial(i)
    if valid(material) then p:SetMaterial(i,material) end
   end
   p:CopyPoseFromSkeletalComponent(source)
   -- The model stays where client.lua placed it (absolute); aim is turned into its component space.
   local r=source:K2_GetComponentRotation()
   item.frame=quat({r.Pitch,r.Yaw,r.Roll})
   -- Each driven bone and every bone under it, from the mesh's own hierarchy.
   item.ref,item.below={},{}
   local names,parent={},{}
   for index=0,source:GetNumBones()-1 do
    local name=source:GetBoneName(index):ToString()
    names[#names+1]=name
    local up=source:GetParentBone(FName(name))
    parent[name]=up and up:ToString() or 'None'
    local t=source:GetSocketTransform(FName(name),RTS_COMPONENT)
    item.ref[name]={q=t.Rotation,p={t.Translation.X,t.Translation.Y,t.Translation.Z}}
   end
   local function under(bone)
    local list,seen={bone},{[bone]=true}
    local grew=true
    while grew do
     grew=false
     for _,name in ipairs(names) do
      if not seen[name] and seen[parent[name]] then seen[name]=true;list[#list+1]=name;grew=true end
     end
    end
    return list
   end
   for _,row in ipairs(spec.look_at) do
    assert(item.ref[row.bone],'aim_bone='..tostring(row.bone))
    item.below[row.bone]=item.below[row.bone] or under(row.bone)
   end
   for index in ipairs(spec.look_at) do item.look[index]={angle=0} end
   for _,row in ipairs(spec.recoil or {}) do
    assert(item.ref[row.bone],'recoil_bone='..tostring(row.bone))
    item.below[row.bone]=item.below[row.bone] or under(row.bone)
   end
  end)
  if not ok then drop(item,why);return end
  items[#items+1]=item
  byOwner[item.key]=item
  report(item,'ASSET_PACK_TURRET_BIND','|look_at='..#spec.look_at..'|recoil='..#(spec.recoil or {}))
 end
 local function apply(item,pose)
  for name,b in pairs(pose) do
   local r=item.ref[name]
   if b.settled or b.q~=r.q or b.p~=r.p then
    item.pose:SetBoneTransformByName(FName(name),{Rotation=b.q,Translation={X=b.p[1],Y=b.p[2],Z=b.p[3]},
                                                  Scale3D={X=1,Y=1,Z=1}},COMPONENT_SPACE)
   end
  end
 end
 local function tick(dt)
  for index=#items,1,-1 do
   local item=items[index]
   if item.dead then
    table.remove(items,index)
   elseif not valid(item.owner) or not valid(item.source) or not valid(item.pose) then
    drop(item,'gone');table.remove(items,index)
   else
    local ok,why=pcall(function()
     if not item.shown then
      -- Show the copy only once it matches the checked model's reference pose.
      item.ticks=item.ticks+1
      for name,ref in pairs(item.ref) do
       local have=item.pose:GetSocketTransform(FName(name),RTS_COMPONENT).Translation
       if (have.X-ref.p[1])^2+(have.Y-ref.p[2])^2+(have.Z-ref.p[3])^2>POSE_UNITS^2 then
        assert(item.ticks<POSE_TICKS,'aim_copy')
        return
       end
      end
      item.shown=true
      item.source:SetVisibility(false,false)
      item.pose:SetVisibility(true,false)
      report(item,'ASSET_PACK_TURRET_AIM')
     end
     local rotation=item.owner:K2_GetActorRotation()
     local d=aim_direction(item.frame,rotation.Yaw,item.owner.RemoteViewPitch)
     apply(item,solve(item,d,dt))
    end)
    if not ok then drop(item,why);table.remove(items,index) end
   end
  end
 end
 -- GameplayCue.Shoot.Fire on a bound turret's ability system component: start every recoil row.
 local function fired(owner)
  local item=valid(owner) and byOwner[tostring(owner:GetAddress())]
  if not item or item.dead then return end
  for index,row in ipairs(item.spec.recoil or {}) do
   local phase={rotation={},location={}}
   for _,part in ipairs({'rotation','location'}) do
    for axis=1,3 do
     phase[part][axis]=row[part].phase_start[axis]=='ERS_Random' and math.random()*2*math.pi or row[part].phase[axis]
    end
   end
   item.kicks[index]={left=row.duration,phase=phase}
  end
 end
 local function stop()
  for _,item in ipairs(items) do drop(item,'stopped') end
  items,byOwner={},{}
 end
 -- FIX(turret-pose-clock) #640
 -- Depends on: bind adding checked models and stop clearing all bindings on travel.
 return {bind=bind,tick=tick,fired=fired,stop=stop,active=function() return #items>0 end,
         aim_direction=aim_direction,turn_toward=turn_toward,solve=solve}
end
