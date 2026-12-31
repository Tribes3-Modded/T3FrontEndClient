-- TA base turret aim and recoil on the pack model (#648, T3BackEndServer#872). Local-only art: it never moves the
-- retail turret, its collision or its shots. The retail turret replicates where it aims: its actor yaw, and its pitch
-- as Pawn.RemoteViewPitch (one byte, 360/256 degrees a step; probe 1, Dec 20). Each fire reaches every client as
-- GameplayCue.Shoot.Fire on the turret's own ability system component (probe 2, Dec 20). TA's own controls do the
-- rest (pack.json model.aim, Tribes3MapTool#427): each look_at row turns its bone about its one allowed axis toward
-- the aim, within its limit, at its interp speed; each recoil row kicks its bone for its duration.
-- FIX(turret-model-aim) #648
-- Depends on: client.lua binding only a turret model whose reference pose check passed (#633); model.aim
-- validated by the backend (asset-pack-aim-contract); Pawn.RemoteViewPitch and the actor yaw being the retail
-- turret's replicated aim; PoseableMeshComponent SetBoneTransformByName in component space.
return function(env)
 local valid,quat,mul,rotate=env.valid,env.rotator_quat,env.quat_mul,env.rotate
 -- FIX(kept-object-identity) T3BackEndServer#1252: every engine object a turret row keeps for later ticks (its owner,
 -- source, pose and part components, its fire clips) is kept through env.keep, so valid() on it fails once its slot is
 -- another object. Depends on: client.lua's keep/valid pair.
 local keep=env.keep or function(o) return o end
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
 -- FIX(turret-control-space) #640 #661
 -- Depends on: the exporter retaining allow_rotation_space and blend_type from the AnimTree.
 -- The view axis belongs to the bone. The axis it may turn around can instead belong to the world,
 -- its parent, the actor or a different joint. Convert that frame to component space before solving.
 local identity={X=0,Y=0,Z=0,W=1}
 local function control_frame(item,pose,row)
  local space=row.allow_rotation_space
  if space=='BCS_WorldSpace' then return conj(item.frame) end
  if space=='BCS_ActorSpace' then return item.actorFrame end
  if space=='BCS_ComponentSpace' or space=='BCS_BaseMeshSpace' then return identity end
  if space=='BCS_ParentBoneSpace' then
   local parent=pose[item.parent[row.bone]]
   return parent and parent.q or identity
  end
  if space=='BCS_OtherBoneSpace' then return assert(pose[row.allow_rotation_other_bone],'aim_other').q end
  return pose[row.bone].q
 end
 local function ease(kind,t)
  if kind=='ABT_Cubic' then return t*t*(3-2*t) end
  if kind=='ABT_Sinusoidal' then return .5-.5*math.cos(math.pi*t) end
  local n=kind and tonumber(kind:match('^ABT_EaseInOutExponent([2-5])$'))
  if not n then return t end
  return t<.5 and .5*(2*t)^n or 1-.5*(2-2*t)^n
 end
 local function turn_toward(row,q,d,frame)
  local allowed
  for index,flag in ipairs(row.allow_rotation) do
   if flag then assert(not allowed,'aim_axes');allowed=index end
  end
  assert(allowed,'aim_axis')
  local k=rotate(frame or q,({{1,0,0},{0,1,0},{0,0,1}})[allowed])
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
 -- FIX(turret-shot-lead) T3BackEndServer#1439: the barrel points along the turret's led shot, not at its target.
 -- The host's turret ability adds the lead only when it fires, and the pawn's yaw and view pitch follow the target.
 -- After each fire cue the turret looks for its own new projectile (matched by Instigator, never by distance) at
 -- the LEAD_SCAN times after the cue, during engine ticks only, so the look lasts as long at any frame rate. All waiting turrets share one scan, and no more than
 -- LEAD_SCANS_PER_SECOND run across all turrets. The projectile gives the led direction. Its offset from the view,
 -- divided by the view's turning rate, gives how many seconds ahead the turret leads. Between shots the barrel aims
 -- that far ahead of the view's current turning: nothing for a standing target, the side the target moves to when
 -- it crosses, and back to the view once the turret stops turning (target lost). The look-at controls' own speed
 -- and limits still apply.
 -- Depends on: the fire cue reaching fired() (it drives recoil in game); env.find_projectiles listing the world's
 -- projectiles (no begin-play hook: the shipped UE4SS settings turn HookBeginPlay off); the projectile's Instigator
 -- being the turret pawn; its velocity, else its rotation, being the shot's direction (unproven in a match, #1439).
 -- The lead never turns the barrel more than LEAD_ANGLE off the view, and fades out over LEAD_FADE once the turret
 -- has gone LEAD_HOLD without firing, so a turret that only turns doesn't keep an old lead.
 -- FIX(turret-lead-smoothing) T3BackEndServer#1439: the led barrel turns smoothly ("jerky" in the .003 match).
 -- The view's rate is measured only when a new view arrives, over the time since the one before, so a view that
 -- replicates in steps gives a steady rate at any frame rate. The lead offset moves toward its target at no more
 -- than LEAD_SLEW, so a new estimate, a fade or a rate change never jumps the barrel. Each new estimate moves the
 -- lead up to LEAD_LEARN of the way, less for a turn slower than LEAD_FULL_RATE (its rate is noisier), and no
 -- estimate comes from a turn slower than LEAD_MIN_RATE. A turret's look takes
 -- its youngest unseen projectile and sets the older ones aside, so a shot still in flight from before is never
 -- read as the new one.
 -- Depends on: turret-shot-lead (fire cue, projectile scan, cue-time view); AActor GetGameTimeSinceCreation on
 -- the projectile, else the list's last entry, to tell the youngest.
 local LEAD_FILTER,LEAD_MAX,LEAD_MIN_RATE=.25,2,math.rad(2)
 local LEAD_STILL,LEAD_SLEW,LEAD_LEARN,LEAD_FULL_RATE=.25,math.rad(20),.5,math.rad(8)
 local leadWarned,find_shots,scan
 local LEAD_ANGLE,LEAD_HOLD,LEAD_FADE=math.rad(30),1,1
 local LEAD_SCAN,LEAD_SCANS_PER_SECOND={.03,.1,.25},6
 local leadClock,leadScans=0,{}
 local function view_angles(owner)
  local pitch=owner.RemoteViewPitch*360/256
  if pitch>180 then pitch=pitch-360 end
  return math.rad(owner:K2_GetActorRotation().Yaw),math.rad(pitch)
 end
 -- The view's turning rate, smoothed, and the led yaw and pitch for this frame.
 local function led_view(item,dt)
  local yaw,pitch=view_angles(item.owner)
  local lead=item.lead
  if not lead then
   lead={ahead=0,yawRate=0,pitchRate=0,yaw=yaw,pitch=pitch,age=0,offYaw=0,offPitch=0,seen={},seenOrder={}}
   item.lead=lead
  elseif dt>0 then
   -- As turret-lead-smoothing: one rate sample per new view, over the time since the last new view.
   lead.age=lead.age+dt
   local dy,dp=wrap(yaw-lead.yaw),pitch-lead.pitch
   if dy~=0 or dp~=0 then
    local k=math.min(1,lead.age/LEAD_FILTER)
    lead.yawRate=lead.yawRate+(dy/lead.age-lead.yawRate)*k
    lead.pitchRate=lead.pitchRate+(dp/lead.age-lead.pitchRate)*k
    lead.yaw,lead.pitch,lead.age=yaw,pitch,0
   elseif lead.age>LEAD_STILL then
    local k=1-math.min(1,dt/LEAD_FILTER)
    lead.yawRate,lead.pitchRate=lead.yawRate*k,lead.pitchRate*k
   end
  end
  lead.since=(lead.since or 0)+dt
  local weight=math.max(0,math.min(1,1-(lead.since-LEAD_HOLD)/LEAD_FADE))
  if weight==0 then lead.reported,lead.learned=nil,nil end
  local dy,dp=lead.ahead*lead.yawRate*weight,lead.ahead*lead.pitchRate*weight
  local angle=math.sqrt(dy*dy+dp*dp)
  if angle>LEAD_ANGLE then dy,dp=dy*LEAD_ANGLE/angle,dp*LEAD_ANGLE/angle end
  -- As turret-lead-smoothing: the offset moves toward the lead at no more than LEAD_SLEW.
  local ey,ep=dy-lead.offYaw,dp-lead.offPitch
  local gap,most=math.sqrt(ey*ey+ep*ep),LEAD_SLEW*dt
  if gap>most then ey,ep=ey*most/gap,ep*most/gap end
  lead.offYaw,lead.offPitch=lead.offYaw+ey,lead.offPitch+ep
  return yaw+lead.offYaw,pitch+lead.offPitch
 end
 local function led_direction(world_rotation,yaw,pitch)
  return rotate(conj(world_rotation),{math.cos(pitch)*math.cos(yaw),math.cos(pitch)*math.sin(yaw),math.sin(pitch)})
 end
 -- The pose for this frame: every look_at row in order, then every playing recoil row, from the reference pose.
 -- Returns {bone name: {rotation, translation}} in component space (source units).
 local function solve(item,d,dt)
  local pose={}
  for name,ref in pairs(item.base or item.ref) do pose[name]={q=ref.q,p=ref.p,settled=item.resetBase} end
  item.resetBase=nil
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
   local want,k=turn_toward(row,b.q,d,control_frame(item,pose,row))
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
   -- FIX(turret-aim-off-when-down) T3FrontEndClient#1002: a destroyed or unpowered turret shows its state clip.
   -- TA's turret switches its look-at controls off whenever it has no target, and losing power or being destroyed
   -- clears the target. A control blends out over its BlendOutTime and back in over its BlendInTime.
   -- Depends on: tick setting item.aiming from objective_state (objective-state-reading); state_pose giving the
   -- clip's pose as item.base; a nil item.aiming (a mounted part) leaving the control on.
   local on=item.aiming~=false and 1 or 0
   local time=on==1 and row.blend_in or row.blend_out
   local weight=state.weight or 1
   if type(time)=='number' and time>0 then
    weight=on>weight and math.min(on,weight+dt/time) or math.max(on,weight-dt/time)
   else weight=on end
   state.weight=weight
   turn_subtree(row.bone,axis_quat(k,state.angle*row.strength*weight),b.p)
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
     local rampIn=math.min(1,row.blend_in>0 and since/row.blend_in or 1)
     local rampOut=math.min(1,row.blend_out>0 and kick.left/row.blend_out or 1)
     local blend=ease(row.blend_type,rampIn)*ease(row.blend_type,rampOut)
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
  -- FIX(turret-fire-rebind) #648: retirement must not clear a newer binding at this address.
  -- Depends on: the fire hook looking up the latest live owner in byOwner.
  if byOwner[item.key]==item then byOwner[item.key]=nil end
  if item.sampler then
   pcall(function() if valid(item.sampler) then item.sampler:K2_DestroyComponent(item.owner) end end)
   item.sampler=nil
  end
  pcall(function() if valid(item.source) then item.source:SetVisibility(true,false) end end)
  pcall(function() if valid(item.pose) then item.pose:SetVisibility(false,false);item.pose:K2_DestroyComponent(item.owner) end end)
  for _,c in ipairs(item.parts or {}) do pcall(function() if valid(c) then c:K2_DestroyComponent(item.owner) end end) end
  report(item,'ASSET_PACK_TURRET_STATIC','|reason='..tostring(reason):gsub('[\r\n|]',' '):sub(1,120))
 end
 -- The poseable copy of a checked turret model, and each bone's reference pose in component space. Returns a
 -- function that lists a bone and every bone under it, from the mesh's own hierarchy.
 local function copy_pose(item)
  local source,owner=item.source,item.owner
  local class=StaticFindObject('/Script/Engine.PoseableMeshComponent')
  assert(valid(class) and class:GetFullName()=='Class /Script/Engine.PoseableMeshComponent','aim_class')
  local p=owner:AddComponentByClass(class,true,{Translation={X=0,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},
                                                Scale3D={X=1,Y=1,Z=1}},false)
  item.pose=keep(p)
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
  item.names,item.parent=names,parent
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
  return under
 end
 -- A checked turret model: a poseable copy carries the pack's controls on top of the reference pose.
 local mount_controls
 -- FIX(base-turret-idle-pose) #1012
 -- Depends on: the host's final lock bit, a unique checked TA placement and the same local viewer.
 -- A missing or expired record leaves legacy aim on. Silence and rotation never imply idle.
 local function fresh(item,record)
  local now=record.clock(record.map,item.owner)
  if not now or now-record.at<-.25 or now-record.at>=2 then return false end
  local team=item.owner:GetTeamId()
  if team~=1 and team~=2 then team=item.owner.PlayerState.r_TeamId end
  return team==item.team
 end
 local function target(text,clock)
  if type(text)~='string' or #text>256 then return end
  local map,epoch,id,team,seq,ms,bit=text:match(
   '^([%w_%-]+)|([1-9]%d*)|([%w_:%-]+)|([12])|([1-9]%d*)|(%d+)|([01])$')
  if not map or #epoch>10 or #seq>10 or #ms>11 then return end
  local found
  for _,item in ipairs(items) do
   if not item.dead and item.id==id and item.role=='base_turret' and not item.turns then
    if found then return end
    found=item
   end
  end
  if not found or found.team~=tonumber(team) then return end
  local notice={map=map,epoch=tonumber(epoch),seq=tonumber(seq),at=tonumber(ms)/1000,clock=clock,idle=bit=='0'}
  local old=found.notice
  if old and (notice.epoch<old.epoch or (notice.epoch==old.epoch and notice.seq<=old.seq)) then return end
  if fresh(found,notice) and not found.dead then
   if not notice.idle then notice.clock=nil end
   found.notice=notice
  end
 end
 local function bind(id,source,owner,spec,role,choice,team)
  local item={team=team,id=id,role=role,source=keep(source),owner=keep(owner),spec=spec,key=tostring(owner:GetAddress()),look={},kicks={},ticks=0}
  local ok,why=pcall(function()
   assert(type(spec)=='table' and type(spec.look_at)=='table' and #spec.look_at>0,'aim_spec')
   -- FIX(turret-part-bone-scope) #661: a mounted bone can share a name with a body bone.
   -- Depends on: the body solver addressing only the role's mesh. Other skeletons must not drive that mesh.
   for _,rows in ipairs({spec.look_at,spec.recoil or {}}) do
    for _,row in ipairs(rows) do
     assert(row.part==nil or row.part=='role','mounted_control='..tostring(row.part))
    end
   end
   local under=copy_pose(item)
   for _,row in ipairs(spec.look_at) do
    assert(item.ref[row.bone],'aim_bone='..tostring(row.bone))
    if row.allow_rotation_space=='BCS_ActorSpace' then item.needsActor=true end
    item.below[row.bone]=item.below[row.bone] or under(row.bone)
   end
   for index in ipairs(spec.look_at) do item.look[index]={angle=0} end
   for _,row in ipairs(spec.recoil or {}) do
    assert(item.ref[row.bone],'recoil_bone='..tostring(row.bone))
    item.below[row.bone]=item.below[row.bone] or under(row.bone)
   end
   if spec.parts then mount_controls(item,choice) end
  end)
  if not ok then drop(item,why);return end
  items[#items+1]=item
  byOwner[item.key]=item
  report(item,'ASSET_PACK_TURRET_BIND','|look_at='..#spec.look_at..'|recoil='..#(spec.recoil or {}))
 end
 -- FIX(turret-pack-turns) #661 (Tribes3MapTool#430): a turret model without model.aim (T2-BASE) turns from the
 -- pack's gameplay.turns. Each turn takes the aim's yaw (positive right) or pitch (positive up) in the placed
 -- model's own frame, keeps it within its signed limits and moves toward it at its own speed: constant degrees per
 -- second, or an approach rate. The mounted part's turn_speed replaces a turn's speed while that part is mounted.
 -- Depends on: asset_packs.turret_turns giving {turns, parts} only for a turret without model.aim; the model's
 -- reference pose showing each turn at its rest angle (yaw from +X, pitch from level); yaw turns listed before the
 -- pitch turns they carry, as the skeleton parents them.
 local function turn_speed(item,turn)
  local part=item.part
  return part and part.turn_speed and part.turn_speed[turn.id] or turn.speed
 end
 local function aim_angles(d)
  return math.deg(math.atan(d[2],d[1])),math.deg(math.atan(d[3],math.sqrt(d[1]*d[1]+d[2]*d[2])))
 end
 -- One turn's next angle (degrees): toward want, within its limits, at its speed.
 local function step_turn(turn,speed,angle,want,dt)
  if turn.min then want=math.max(turn.min,math.min(turn.max,want)) end
  local diff=want-angle
  if not turn.min then diff=math.deg(wrap(math.rad(diff))) end
  if speed.kind=='constant' then
   local most=speed.value*dt
   diff=math.max(-most,math.min(most,diff))
  else
   diff=diff*math.min(1,dt*speed.value)
  end
  angle=angle+diff
  if turn.min then return math.max(turn.min,math.min(turn.max,angle)) end
  return math.deg(wrap(math.rad(angle)))
 end
 local function solve_turns(item,d,dt)
  local pose={}
  for name,ref in pairs(item.ref) do pose[name]={q=ref.q,p=ref.p} end
  local yaw,pitch=aim_angles(d)
  local facing=0
  for index,turn in ipairs(item.spec.turns) do
   local state=item.look[index]
   state.angle=step_turn(turn,turn_speed(item,turn),state.angle,turn.axis=='yaw' and yaw or pitch,dt)
   local b=pose[turn.bone]
   local k=rotate(b.q,turn.axis_vector)
   -- The sign that turns the barrel right (yaw) or up (pitch) about this bone's axis.
   local sign
   if turn.axis=='yaw' then
    sign=k[3]
   else
    local f={math.cos(math.rad(facing)),math.sin(math.rad(facing)),0}
    sign=cross(k,f)[3]
   end
   assert(math.abs(sign)>1e-3,'turn_axis='..turn.id)
   sign=sign>0 and 1 or -1
   if turn.axis=='yaw' then facing=state.angle end
   local turned=math.rad(state.angle-turn.rest)*sign
   -- FIX(turret-turn-rest) #661: a poseable mesh retains the previous transform.
   -- Depends on: apply writing settled bones once even when the result equals the reference.
   if turned==0 and state.moved then
    for _,name in ipairs(item.below[turn.bone]) do pose[name].settled=true end
   end
   state.moved=turned~=0
   if state.moved then
    local q=axis_quat(k,turned)
    for _,name in ipairs(item.below[turn.bone]) do
     local c=pose[name]
     c.q=mul(q,c.q)
     local r=rotate(q,{c.p[1]-b.p[1],c.p[2]-b.p[2],c.p[3]-b.p[3]})
     c.p={b.p[1]+r[1],b.p[2]+r[2],b.p[3]+r[3]}
    end
   end
  end
  return pose
 end
 -- The mounted part this placement starts with: a part outside any swap group is always mounted; a group's part is
 -- the one the map's layout entry names (parts = {group = part id}, T2's initialBarrel). Without a choice, no part
 -- of that group is drawn and the role's own speeds apply.
 local function chosen_parts(spec,choice)
  local list={}
  for _,part in ipairs(spec.parts or {}) do
   if not part.swap_group or (type(choice)=='table' and choice[part.swap_group]==part.id) then list[#list+1]=part end
  end
  return list
 end
 -- A mounted part drawn on the poseable copy at its parent socket, so it follows the turned bones; its child socket
 -- sits on the parent socket with the part's offset (rotation pitch, yaw, roll in degrees).
 local function mount_part(item,part)
  local class=StaticFindObject(part.kind=='skeletal' and '/Script/Engine.SkeletalMeshComponent'
                               or '/Script/Engine.StaticMeshComponent')
  assert(valid(class),'part_class')
  local mesh=env.load_asset and env.load_asset(part.mesh)
  assert(valid(mesh),'part_mesh='..part.id)
  local c=item.owner:AddComponentByClass(class,true,{Translation={X=0,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},
                                                     Scale3D={X=1,Y=1,Z=1}},false)
  assert(valid(c),'part_component')
  item.parts[#item.parts+1]=c
  c:SetVisibility(false,false)
  c:SetCollisionEnabled(0)
  if part.kind=='skeletal' then
   c.VisibilityBasedAnimTickOption=0
   c:SetSkinnedAssetAndUpdate(mesh,true)
  else
   assert(c:SetStaticMesh(mesh)~=false,'part_set_mesh')
  end
  -- A bone of the model, or a socket the mesh defines (the Map Tool may export a mount either way).
  -- FIX(pack-socket-place) T3FrontEndClient#1016: a pack socket is the pack's row on a bone, never a socket in the
  -- cooked mesh. The part attaches to that bone, with the row's offset and turn folded in by the shared relative().
  -- Depends on: asset_packs._part projecting parent_row from model.sockets; client.lua passing pack_socket
  -- (vehicle_anim.lua socketsOnly); item.ref holding the model's own bones.
  local at,q,pos=part.parent_socket,quat(part.rotation),part.location
  local row=not item.ref[at] and part.parent_row
  if row then
   assert(env.pack_socket,'part_socket_helper')
   assert(item.ref[row.bone],'part_socket_bone='..row.bone)
   at=row.bone
   pos,q=env.pack_socket.relative(row,pos,q)
  else
   assert(item.ref[at] or item.pose:DoesSocketExist(FName(at)),'part_socket='..at)
  end
  assert(c:K2_AttachToComponent(item.pose,FName(at),2,2,2,false),'part_attach')
  if part.child_socket then
   local s=c:GetSocketTransform(FName(part.child_socket),RTS_COMPONENT)
   q=mul(q,conj(s.Rotation))
   local back=rotate(q,{s.Translation.X,s.Translation.Y,s.Translation.Z})
   pos={pos[1]-back[1],pos[2]-back[2],pos[3]-back[3]}
  end
  c:K2_SetRelativeTransform({Rotation=q,Translation={X=pos[1],Y=pos[2],Z=pos[3]},Scale3D={X=1,Y=1,Z=1}},false,{},true)
  return c
 end
 -- FIX(turret-mounted-recoil) #785
 -- Depends on: _turret_aim partitioning named recoil and the placement selecting this exact part.
 -- Use the mounted component for fire playback, with its own poseable copy only for a named kick.
 mount_controls=function(item,choice)
  item.parts,item.mounted,item.samplers={},{},{}
  for _,part in ipairs(chosen_parts(item.spec,choice)) do
   local before=#item.parts
   local ok,c=pcall(mount_part,item,part)
   if ok then
    local child={source=keep(c),owner=item.owner,part=part,partComponent=keep(c),kicks={},
                 spec={look_at={},recoil=part.recoil or {}}}
    item.mounted[#item.mounted+1]=child
    if #child.spec.recoil>0 then
     before=#item.parts
     local good,why=pcall(function()
      local under=copy_pose(child)
      for _,row in ipairs(child.spec.recoil) do
       assert(row.part==part.id and child.ref[row.bone],'part_recoil_bone='..tostring(row.bone))
       child.below[row.bone]=under(row.bone)
      end
     end)
     if child.pose then item.parts[#item.parts+1]=child.pose end
     if good then
      item.samplers[c]=true
     else
      child.pose=nil
      ok,c=false,why
     end
    end
   end
   if not ok then
    for k=#item.parts,before+1,-1 do
     local left=table.remove(item.parts,k)
     pcall(function() if valid(left) then left:K2_DestroyComponent(item.owner) end end)
    end
    report(item,'ASSET_PACK_TURRET_PART','|part='..tostring(part.id)..'|reason='
           ..tostring(c):gsub('[\r\n|]',' '):sub(1,120))
   end
  end
 end
 local function bind_turns(id,source,owner,spec,role,choice)
  local item={id=id,role=role,source=keep(source),owner=keep(owner),spec=spec,key=tostring(owner:GetAddress()),look={},kicks={},
              ticks=0,turns=true,parts={}}
  local ok,why=pcall(function()
   assert(type(spec)=='table' and type(spec.turns)=='table' and #spec.turns>0,'turns_spec')
   local under=copy_pose(item)
   for index,turn in ipairs(spec.turns) do
    assert(item.ref[turn.bone],'turn_bone='..tostring(turn.bone))
    item.below[turn.bone]=item.below[turn.bone] or under(turn.bone)
    item.look[index]={angle=turn.rest}
   end
   for _,part in ipairs(chosen_parts(spec,choice)) do
    -- A part that fails to mount is left off and reported; the turret still turns without it.
    local before=#item.parts
    local mounted,c=pcall(mount_part,item,part)
    if mounted then
     -- The part whose turn_speed and fire clips apply: the swappable one (a barrel), else the first mounted.
     if part.swap_group or not item.part then item.part,item.partComponent=part,keep(c) end
    else
     for k=#item.parts,before+1,-1 do
      local left=table.remove(item.parts,k)
      pcall(function() if valid(left) then left:K2_DestroyComponent(item.owner) end end)
     end
     report(item,'ASSET_PACK_TURRET_PART','|part='..tostring(part.id)..'|reason='
            ..tostring(c):gsub('[\r\n|]',' '):sub(1,120))
    end
   end
  end)
  if not ok then drop(item,why);return end
  items[#items+1]=item
  byOwner[item.key]=item
  report(item,'ASSET_PACK_TURRET_BIND','|turns='..#spec.turns..'|part='..tostring(item.part and item.part.id or 'none')
         ..'|fire='..#(item.part and item.part.fire or {}))
 end
 -- A shot plays the mounted part's fire clip. Rows with an order take turns, one per shot (T2's AA barrel: Fire1,
 -- then Fire2), back to the first after the last or after restart_after seconds without a shot; otherwise the
 -- first row plays (one clip at a time on the part).
 local function fire_part(item,now)
  local rows=item.part and item.part.fire
  local c=item.partComponent
  if not rows or #rows==0 or not valid(c) then return end
  local index=1
  if rows[1].order then
   local after=rows[1].restart_after
   index=item.fireNext or 1
   if after and item.firedAt and now-item.firedAt>after then index=1 end
   item.fireNext=index%#rows+1
  end
  item.firedAt=now
  local row=rows[index]
  local anim=item.fireAnims and item.fireAnims[index]
  if not valid(anim) then
   -- Found (or loaded) once per row, then kept for the turret's later shots.
   local full=row.asset..'.'..assert(row.asset:match('([^/]+)$'),'fire_path')
   anim=StaticFindObject(full)
   if not valid(anim) and env.load_asset then anim=env.load_asset(full) end
   assert(valid(anim),'fire_asset='..row.asset)
   item.fireAnims=item.fireAnims or {}
   item.fireAnims[index]=keep(anim)
  end
  c:SetAnimationMode(1,true)
  c:SetAnimation(anim)
  c:SetPlayRate(1)
  c:SetPosition(0,false)
  c:Play(false)
  if item.pose and not item.turns then item.clipLeft=row.length end
  return index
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
 -- FIX(turret-alternate-look) #661
 -- Depends on: the state mesh player restoring the checked source before clearing the override.
 -- Only switch the exact source we bound. A pending pose must not reveal itself over an alternate.
 local function show_pose(item,show)
  item.pose:SetVisibility(show,false)
  for _,c in ipairs(item.parts or {}) do
   if valid(c) then c:SetVisibility(show and not (item.samplers and item.samplers[c]),false) end
  end
 end
 local function set_alternate(owner,source,enabled)
  local item=valid(owner) and byOwner[tostring(owner:GetAddress())]
  if not item or item.dead or not same(item.owner,owner) or not same(item.source,source)
     or not valid(item.pose) then return false end
  item.alternate=enabled==true
  if not item.shown then return false end
  show_pose(item,not item.alternate)
  item.source:SetVisibility(item.alternate,false)
  return true
 end
 -- FIX(turret-state-poses) #640
 -- Depends on: an explicit clip for each replicated power/downed state, and the checked mesh
 -- having that skeleton. Read actual rotations from the clip, never synthesize them from positions.
 local function release_sampler(item)
  local c=item.sampler
  item.sampler=nil
  if c then pcall(function() if valid(c) then c:K2_DestroyComponent(item.owner) end end) end
 end
 local function start_sample(item,clip)
  local c=item.sampler
  if not c then
   local class=StaticFindObject('/Script/Engine.SkeletalMeshComponent')
   assert(valid(class) and class:GetFullName()=='Class /Script/Engine.SkeletalMeshComponent','state_class')
   c=item.owner:AddComponentByClass(class,true,{Translation={X=0,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},
                                    Scale3D={X=1,Y=1,Z=1}},false)
   item.sampler=c
   assert(valid(c) and same(c:GetOwner(),item.owner),'state_owner')
   c:SetVisibility(false,false)
   c:SetCollisionEnabled(0)
   c.VisibilityBasedAnimTickOption=0
   -- FIX(turret-state-mesh) #1002: the sampler takes the mesh from the checked model component, as copy_pose does.
   -- Depends on: UE 5.3 having GetSkeletalMeshAsset on a skeletal mesh component only, not on the poseable copy.
   c:SetSkinnedAssetAndUpdate(item.source:GetSkeletalMeshAsset(),true)
   c:SetAnimationMode(1,true)
  end
  local sequence=env.load_asset(clip.asset)
  assert(valid(sequence) and sequence:GetFullName()=='AnimSequence '..clip.asset,'state_clip')
  c:SetAnimation(sequence)
  c:SetPlayRate(0)
  c:SetPosition(0,false)
  c:Play(false)
  item.pending,item.wait=clip,0
 end
 local function sample(item,points)
  local c=item.sampler
  assert(valid(c) and same(c:GetOwner(),item.owner),'state_gone')
  local bones=item.spec.poses.bones
  assert(#bones==#item.names,'state_bones')
  local pose={}
  for i,name in ipairs(bones) do
   assert(item.ref[name],'state_bone')
   local t=c:GetSocketTransform(FName(name),RTS_COMPONENT)
   local v=t.Translation
   if points then
    local w=points[i]
    local error2=(v.X-w[1])^2+(v.Y-w[2])^2+(v.Z-w[3])^2
    assert(error2<math.huge,'state_position')
    if error2>POSE_UNITS^2 then return end
   end
   -- The moving clip already has component-space positions. Only the static poses need local blending.
   if item.spec.poses.deploy then
    local q=t.Rotation
    assert(math.abs(q.X^2+q.Y^2+q.Z^2+q.W^2-1)<.001 and v.X^2+v.Y^2+v.Z^2<math.huge,'deploy_transform')
    pose[name]={q={X=q.X,Y=q.Y,Z=q.Z,W=q.W},p={v.X,v.Y,v.Z}}
   else
    -- Blend in parent space so a turning joint cannot shorten its children.
    local localBone=c:GetSocketTransform(FName(name),3)
    local q,p=localBone.Rotation,localBone.Translation
    assert(math.abs(q.X^2+q.Y^2+q.Z^2+q.W^2-1)<.001 and p.X^2+p.Y^2+p.Z^2<math.huge,'state_transform')
    pose[name]={q={X=q.X,Y=q.Y,Z=q.Z,W=q.W},p={p.X,p.Y,p.Z}}
   end
  end
  return pose
 end
 local function blend(a,b,t)
  local q,r=a.q,b.q
  local u=1-t
  local v=q.X*r.X+q.Y*r.Y+q.Z*r.Z+q.W*r.W<0 and -t or t
  local x,y,z,w=u*q.X+v*r.X,u*q.Y+v*r.Y,u*q.Z+v*r.Z,u*q.W+v*r.W
  local length=math.sqrt(x*x+y*y+z*z+w*w)
  return {q={X=x/length,Y=y/length,Z=z/length,W=w/length},
          p={a.p[1]*u+b.p[1]*t,a.p[2]*u+b.p[2]*t,a.p[3]*u+b.p[3]*t}}
 end
 -- FIX(turret-deployment-clip) #640 #661
 -- Depends on: a one-shot deploy trigger with checked endpoints, and solve applying aim and recoil after sampling.
 -- Step the hidden clip once per frame without firing notifies. Retain its final transform, not the sampler.
 local function deploy_pose(item,clip,dt)
  if item.deployed then return end
  if not item.pending then
   start_sample(item,clip)
   item.position=0
   return
  end
  item.wait=item.wait+1
  if item.position==0 and item.wait<2 then return end
  local done=item.position>=clip.length
  local pose=sample(item,done and clip.last or item.position==0 and clip.points)
  if not pose then assert(item.wait<POSE_TICKS,'deploy_pose');return end
  item.base,item.wait=pose,0
  if done then
   release_sampler(item)
   item.deployed,item.pending=true,nil
  else
   item.position=math.min(clip.length,item.position+dt*clip.rate)
   item.sampler:SetPosition(item.position,false)
  end
 end
 local function state_pose(item,dt,down,power)
  local spec=item.spec.poses
  if spec.deploy then return deploy_pose(item,spec.deploy,dt) end
  -- A single temporary sampler is released after checking the three single-frame clips.
  if not item.samples then item.samples={} end
  for _,name in ipairs({'powered','unpowered','destroyed'}) do
   if not item.samples[name] then
    local clip=spec.clips[name]
    if not item.pending then start_sample(item,clip);return end
    item.wait=item.wait+1
    if item.wait<2 then return end
    local p=sample(item,clip.points)
    if not p then assert(item.wait<POSE_TICKS,'state_pose');return end
    item.samples[name],item.pending=p,nil
   end
  end
  release_sampler(item)
  -- FIX(turret-state-reading) #1002: the state comes from client.lua's objective_state, the reading its mesh
  -- states use, so a turret at health 0 or below folds even when its downed flag doesn't reach this client.
  -- Depends on: objective-state-reading (client.lua) passing objective_state in env; tick reading it once a frame
  -- and passing down and power here, the same reading that switches aim off (turret-aim-off-when-down).
  if not down and type(power)~='boolean' then return end
  local state=down and 'destroyed' or power and 'powered' or 'unpowered'
  if state~=item.state then
   item.previous,item.state,item.elapsed=item.current,state,0
   report(item,'ASSET_PACK_TURRET_STATE','|state='..state)
  elseif not item.previous then return end
  local duration=spec.clips[state].blend
  item.elapsed=item.elapsed+dt
  local t=(item.previous and duration>0) and math.min(1,item.elapsed/duration) or 1
  local current,base={},{}
  for _,name in ipairs(item.names) do
   local b=item.samples[state][name]
   if t<1 then b=blend(item.previous[name],b,t) end
   current[name]=b
   local parent=item.parent[name]
   if parent=='None' then base[name]=b
   else
    local up=assert(base[parent],'state_parent')
    local r=rotate(up.q,b.p)
    base[name]={q=mul(up.q,b.q),p={up.p[1]+r[1],up.p[2]+r[2],up.p[3]+r[3]}}
   end
  end
  item.current,item.base=current,base
  if t>=1 then item.previous=nil end
 end
 local function tick_mount(child,dt)
  assert(valid(child.source) and valid(child.pose) and same(child.source:GetOwner(),child.owner)
         and same(child.pose:GetOwner(),child.owner),'part_owner')
  -- Read the playing clip afresh. The previous tick's displacement must not feed back into the next kick.
  if child.clipLeft then
   child.clipLeft=child.clipLeft-dt
   if child.clipLeft<=0 then child.clipLeft=nil end
   child.base={}
   for name in pairs(child.ref) do
    local t=child.source:GetSocketTransform(FName(name),RTS_COMPONENT)
    child.base[name]={q=t.Rotation,p={t.Translation.X,t.Translation.Y,t.Translation.Z}}
   end
  end
  apply(child,solve(child,nil,dt))
 end
 local function tick(dt)
  local looked,why=pcall(find_shots,dt)
  if not looked and not leadWarned then leadWarned=true;env.report('ASSET_PACK_TURRET_LEAD_SKIPPED|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120)) end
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
      if not item.alternate then
       item.source:SetVisibility(false,false)
       show_pose(item,true)
      end
      report(item,'ASSET_PACK_TURRET_AIM')
     end
     -- One objective reading a frame: the state clip and the aim switch both take it (turret-aim-off-when-down).
     local readState,down,power=pcall(function() return env.objective_state(item.owner) end)
     if not readState then
      if not item.stateUnread then
       item.stateUnread=true
       report(item,'ASSET_PACK_TURRET_STATE_UNREAD','|reason='..tostring(down):gsub('[\r\n|]',' '):sub(1,120))
      end
      down,power=nil,nil
     end
     item.aiming=not (down or power==false)
     local notice=item.notice
     if notice and notice.idle and notice.clock then
      local ok,current=pcall(fresh,item,notice)
      if not ok or not current then notice.clock=nil
      else item.aiming=false end
     end
     if item.spec.poses and not item.statesFailed then
      local read,reason=pcall(state_pose,item,dt,down,power)
      if not read then
       release_sampler(item)
       if item.base then item.base,item.resetBase=nil,true end
       item.statesFailed=true
       report(item,'ASSET_PACK_TURRET_STATE_SKIPPED','|reason='..tostring(reason):gsub('[\r\n|]',' '):sub(1,120))
      end
     end
     local rotation=item.owner:K2_GetActorRotation()
     if item.needsActor then
      item.actorFrame=mul(conj(item.frame),quat({rotation.Pitch,rotation.Yaw,rotation.Roll}))
     end
     local d
     if item.turns then d=aim_direction(item.frame,rotation.Yaw,item.owner.RemoteViewPitch)
     else d=led_direction(item.frame,led_view(item,dt)) end
     apply(item,item.turns and solve_turns(item,d,dt) or solve(item,d,dt))
     if item.mounted then
      for _,child in ipairs(item.mounted) do
       if child.pose and (child.clipLeft or next(child.kicks)) then tick_mount(child,dt) end
      end
     end
    end)
    if not ok then drop(item,why);table.remove(items,index) end
   end
  end
 end
 local function kick(item)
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
 -- GameplayCue.Shoot.Fire on a bound turret's ability system component: start every recoil row.
 local function fired(owner)
  local item=valid(owner) and byOwner[tostring(owner:GetAddress())]
  if not item or item.dead or not same(item.owner,owner) or item.alternate then return end
  if item.turns then
   local ok,why=pcall(fire_part,item,env.clock and env.clock() or os.clock())
   if not ok then report(item,'ASSET_PACK_TURRET_FIRE_SKIPPED','|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120)) end
   return
  end
  kick(item)
  -- As turret-shot-lead: the cue starts the short look for this shot's projectile.
  -- The shot left along the view the turret had at its cue, not when its projectile turns up here.
  if item.lead then
   local lead=item.lead
   lead.wait,lead.step,lead.since=0,1,0
   lead.cueYaw,lead.cuePitch,lead.cueYawRate,lead.cuePitchRate=lead.yaw,lead.pitch,lead.yawRate,lead.pitchRate
  end
  if item.mounted then
   local now=env.clock and env.clock() or os.clock()
   for _,child in ipairs(item.mounted) do
    local played,why=pcall(fire_part,child,now)
    if not played then
     report(item,'ASSET_PACK_TURRET_FIRE_SKIPPED','|part='..child.part.id..'|reason='
            ..tostring(why):gsub('[\r\n|]',' '):sub(1,120))
    end
    if child.pose then kick(child) end
   end
  end
 end
 -- As turret-shot-lead: learn the lead from one projectile of this turret.
 local function learn(item,actor)
  local pawn=item.owner
  local v=actor:GetVelocity()
  local x,y,z=v.X,v.Y,v.Z
  if x*x+y*y+z*z<1 then
   local r=actor:K2_GetActorRotation()
   local f=rotate(quat({r.Pitch,r.Yaw,r.Roll}),{1,0,0})
   x,y,z=f[1],f[2],f[3]
  end
  local yaw,pitch=math.atan(y,x),math.atan(z,math.sqrt(x*x+y*y))
  local lead=item.lead
  local dy,dp=wrap(yaw-lead.cueYaw),pitch-lead.cuePitch
  local wy,wp=lead.cueYawRate,lead.cuePitchRate
  local rate=wy*wy+wp*wp
  if rate<LEAD_MIN_RATE^2 then return end
  local ahead=math.max(0,math.min(LEAD_MAX,(dy*wy+dp*wp)/rate))
  -- As turret-lead-smoothing: the first estimate of an engagement is taken, later ones move it part way.
  local share=LEAD_LEARN*math.min(1,math.sqrt(rate)/LEAD_FULL_RATE)
  lead.ahead=lead.learned and lead.ahead+(ahead-lead.ahead)*share or ahead
  lead.learned=true
  if not lead.reported then
   lead.reported=true
   report(item,'ASSET_PACK_TURRET_LEAD',string.format('|ahead=%.3f',lead.ahead))
  end
 end
 -- As turret-shot-lead: while any turret waits for its shot, one look at the world's projectiles per tick.
 find_shots=function(dt)
  leadClock=leadClock+dt
  local due=false
  for _,item in ipairs(items) do
   local lead=item.lead
   if lead and lead.wait then
    lead.wait=lead.wait+dt
    -- One scan however many of the times this tick passes.
    if LEAD_SCAN[lead.step] and lead.wait>=LEAD_SCAN[lead.step] then
     due=true
     while LEAD_SCAN[lead.step] and lead.wait>=LEAD_SCAN[lead.step] do lead.step=lead.step+1 end
    end
   end
  end
  if due and env.find_projectiles then scan() end
  -- A turret whose last time has passed stops looking.
  for _,item in ipairs(items) do
   local lead=item.lead
   if lead and lead.wait and not LEAD_SCAN[lead.step] then lead.wait=nil end
  end
 end
 scan=function()
  while leadScans[1] and leadClock-leadScans[1]>=1 do table.remove(leadScans,1) end
  if #leadScans>=LEAD_SCANS_PER_SECOND then return end
  leadScans[#leadScans+1]=leadClock
  -- As turret-lead-smoothing: each waiting turret's unseen projectiles; the youngest is this shot's.
  local found={}
  for _,actor in ipairs(env.find_projectiles()) do
   local pawn=valid(actor) and actor.Instigator
   local item=valid(pawn) and byOwner[tostring(pawn:GetAddress())]
   local lead=item and not item.dead and same(item.owner,pawn) and item.lead
   if lead and lead.wait then
    -- An address can be reused by a later actor: the key carries the actor's name too.
    local named,name=pcall(function() return actor:GetFullName() end)
    local key=tostring(actor:GetAddress())..'|'..(named and tostring(name) or '')
    if not lead.seen[key] then
     lead.seen[key]=true
     lead.seenOrder[#lead.seenOrder+1]=key
     if #lead.seenOrder>16 then lead.seen[table.remove(lead.seenOrder,1)]=nil end
     local read,age=pcall(function() return actor:GetGameTimeSinceCreation() end)
     -- An unreadable age counts as oldest; with none readable, the last listed wins.
     age=read and type(age)=='number' and age or math.huge
     local best=found[item]
     if not best or age<=best.age then found[item]={actor=actor,age=age} end
    end
   end
  end
  for item,best in pairs(found) do
   item.lead.wait=nil
   learn(item,best.actor)
  end
 end
 local function stop()
  for _,item in ipairs(items) do drop(item,'stopped') end
  items,byOwner={},{}
 end
 -- FIX(turret-pose-clock) #640
 -- Depends on: bind adding checked models and stop clearing all bindings on travel.
 return {target=target,bind=bind,bind_turns=bind_turns,set_alternate=set_alternate,tick=tick,fired=fired,stop=stop,active=function() return #items>0 end,
         aim_direction=aim_direction,turn_toward=turn_toward,solve=solve,solve_turns=solve_turns,step_turn=step_turn,
         chosen_parts=chosen_parts,fire_part=fire_part}
end
