-- TA's own station and pad animation, played 1:1 for every viewer (#638, T3BackEndServer#889).
-- Local-only: never moves an actor, collision shape or replicated vehicle. Animation is art: any failure
-- leaves the static model that client.lua already checked against the mesh's reference pose.
-- FIX(vehicle-scenery-animation) #638
-- Depends on: client.lua passing sceneryMeshes only after the #633 reference pose check; the scenery row's
-- animation (asset_pack_contract._scenery_animation); the host's T3VehiclePadV1 and T3VehicleBoardV1.
-- FIX(vehicle-pack-notifies) #258, T3BackEndServer#1255
-- Depends on: vehicle-pad-socket-data passing the pack socket row to pack-socket-place. The cooked
-- mesh supplies the bone transform and needs no socket. asset_packs.notify_effect checks layer paths and duration. Only the material
-- rotates and scales particles. The mesh stays upright at unit size, even on a tilted socket.
-- FIX(pack-socket-place) T3FrontEndClient#1016, T3BackEndServer#1255: one place for every pack socket. A pack socket
-- is the pack's row {bone, location, rotation XYZW}, never a socket on the cooked mesh (the Map Tool writes none).
-- Its world transform is the bone's live world transform with the row's offset scaled and turned by the bone and the
-- row's turn after the bone's (UE's SocketLocal * BoneWorld). Returns the transform, or nil and a named reason.
-- Depends on: Map Tool meshes imported at import_uniform_scale 1 (source units) with the source-to-cm factor on the
-- component, so the bone's world Scale3D carries it; GetBoneIndex returning -1 for a bone the mesh lacks;
-- GetSocketTransform accepting a bone name.
local function qmul(a,b)
 return {X=a.W*b.X+a.X*b.W+a.Y*b.Z-a.Z*b.Y,Y=a.W*b.Y-a.X*b.Z+a.Y*b.W+a.Z*b.X,
         Z=a.W*b.Z+a.X*b.Y-a.Y*b.X+a.Z*b.W,W=a.W*b.W-a.X*b.X-a.Y*b.Y-a.Z*b.Z}
end
local function qrot(q,v)
 local tx,ty,tz=2*(q.Y*v[3]-q.Z*v[2]),2*(q.Z*v[1]-q.X*v[3]),2*(q.X*v[2]-q.Y*v[1])
 return v[1]+q.W*tx+(q.Y*tz-q.Z*ty),v[2]+q.W*ty+(q.Z*tx-q.X*tz),v[3]+q.W*tz+(q.X*ty-q.Y*tx)
end
local function place(c,row)
 if type(row)~='table' or type(row.bone)~='string' or type(row.location)~='table' or type(row.rotation)~='table' then
  return nil,'socket_row'
 end
 local bone=FName(row.bone)
 if c:GetBoneIndex(bone)<0 then return nil,'bone='..row.bone end
 local t=c:GetSocketTransform(bone,0)
 local q,s=t.Rotation,t.Scale3D or {X=1,Y=1,Z=1}
 if type(q.W)~='number' then return nil,'bone_rotation' end
 local l,r=row.location,row.rotation
 local x,y,z=qrot(q,{l[1]*s.X,l[2]*s.Y,l[3]*s.Z})
 return {Translation={X=t.Translation.X+x,Y=t.Translation.Y+y,Z=t.Translation.Z+z},
         Rotation=qmul(q,{X=r[1],Y=r[2],Z=r[3],W=r[4]})}
end
-- The same row relative to its bone: for a component attached to that bone (turret_anim's mounted parts).
local function relative(row,pos,q)
 local r=row.rotation
 local turn={X=r[1],Y=r[2],Z=r[3],W=r[4]}
 local x,y,z=qrot(turn,pos)
 return {row.location[1]+x,row.location[2]+y,row.location[3]+z},qmul(turn,q)
end
local function effectPlayer(env)
 local valid,world=env.valid,env.world
 local live,count,closed={},0,false
 local function remember(o)
  assert(valid(o),'effect_object')
  return {o=o,address=o:GetAddress(),name=o:GetFullName()}
 end
 local function held(r)
  return valid(r.o) and r.o:GetAddress()==r.address and r.o:GetFullName()==r.name
 end
 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
 end
 local function owned(r,l)
  local a=r.owner.o
  return held(r.owner) and a.bReplicates==false and same(a:GetWorld(),world)
   and (not l or held(l) and same(l.o:GetOwner(),a))
 end
 local function stop(r)
  if not live[r] then return end
  live[r]=nil
  for _,l in ipairs(r.layers) do
   count=count-1
   pcall(function() if owned(r,l) then l.o:K2_DestroyComponent(r.owner.o) end end)
  end
 end
 local function cancelPad(order)
  order.cancelled=true
  for r in pairs(live) do
   if r.padOrder==order then stop(r) end
  end
 end
 local function load(path,class)
  local o=StaticFindObject(path)
  if not valid(o) then o=env.load(path) end
  assert(valid(o) and o:GetFullName()==class..' '..path,'effect_asset='..path)
  return o
 end
 local function rotate(mid,q)
  if type(q)=='table' and q.Yaw then
   local y,p,r=math.rad(q.Yaw)/2,math.rad(q.Pitch)/2,math.rad(q.Roll)/2
   local cy,sy,cp,sp,cr,sr=math.cos(y),math.sin(y),math.cos(p),math.sin(p),math.cos(r),math.sin(r)
   q={X=cr*sp*sy-sr*cp*cy,Y=-cr*sp*cy-sr*cp*sy,Z=cr*cp*sy-sr*sp*cy,W=cr*cp*cy+sr*sp*sy}
  end
  mid:SetVectorParameterValue(FName('Effect rotation'),{R=q.X,G=q.Y,B=q.Z,A=1})
  mid:SetScalarParameterValue(FName('Effect rotation w'),q.W)
 end
 -- FIX(effect-assets-held) #1158: a layer's mesh and material load once. A played effect's
 -- component and material instance are destroyed when it ends, and nothing else held what they drew, so the engine
 -- freed both and the next play loaded them again on the game thread: the turret's muzzle flash (4 layers, 8 assets)
 -- and impact (3 layers, 6 assets) took 43 to 57 ms in that frame during play. Each distinct layer keeps one hidden
 -- holder component (no collision, never shown, outside the layer budget) on the owner that first played it; its
 -- StaticMesh and material slot hold both for as long as that owner lives. A holder that is gone is made again on the
 -- next play, up to HOLD_LIMIT per player (a pack's distinct layers, a few hundred at most). A holder that can't be
 -- made, or one past the limit, is reported once and never stops the effect.
 -- warm() queues an object's effects to be held when it is set up, so play never loads (see below).
 -- Depends on: the engine keeping what a live component's StaticMesh and override materials point to; stop() never
 -- destroying a holder; close() letting them go.
 local HOLD_LIMIT=256
 local holders,holding,holdReported,unheld={},0,false,{}
 -- A holder that can't be completed is destroyed at once and its layer is not tried again this match (unheld), so a
 -- failing layer never leaves components behind on its owner; its effect still plays and loads as before.
 local function drop(key,c,owner)
  unheld[key]=true
  pcall(function() if valid(c) and same(c:GetOwner(),owner) then c:K2_DestroyComponent(owner) end end)
 end
 local function hold(class,owner,layer,mesh,mat)
  local key=layer.mesh..'|'..layer.material
  if unheld[key] then return end
  local h=holders[key]
  if not (h and held(h) and same(h.o:GetOwner(),h.owner)) then
   if h then holders[key],holding=nil,holding-1 end
   assert(mesh,'effect_hold_mesh')
   assert(holding<HOLD_LIMIT,'effect_hold_limit')
   assert(not closed and valid(owner),'effect_hold_owner')
   local c=owner:AddComponentByClass(class,true,
    {Translation={X=0,Y=0,Z=0},Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}},false)
   local ok,made=pcall(function()
    local l=remember(c)
    l.owner=owner
    assert(same(c:GetOwner(),owner),'effect_hold_owner')
    c:SetVisibility(false,false)
    c:SetCollisionEnabled(0)
    c:SetGenerateOverlapEvents(false)
    c:SetCastShadow(false)
    c:SetMobility(2) -- as build() does: a Static component refuses SetStaticMesh once registered
    assert(c:SetStaticMesh(mesh)~=false,'effect_hold_mesh')
    return l
   end)
   if not ok then drop(key,c,owner);error(made,0) end
   -- A close() that ran during the set-up (from inside an engine call) already let the holders go: this one too. A
   -- component whose owner changed meanwhile is not this player's to keep or destroy.
   if closed or not same(c:GetOwner(),owner) then drop(key,c,owner);error(closed and 'effect_closed' or 'effect_hold_owner',0) end
   h=made
   holders[key],holding=h,holding+1
  end
  if mat and not h.mat then
   local ok,why=pcall(function() h.o:SetMaterial(0,mat) end)
   if not ok then
    -- Only this holder's own record goes: a replacement made meanwhile, or a close that already let it go, stays.
    if holders[key]==h then holders[key],holding=nil,holding-1 end
    drop(key,h.o,h.owner)
    error(why,0)
   end
   h.mat=true
  end
  return h
 end
 local function holdFailed(why)
  if holdReported then return end
  holdReported=true
  pcall(env.report,'ASSET_PACK_EFFECT_HOLD_UNAVAILABLE|'..tostring(why):sub(1,120))
 end
 -- effect-assets-held: warm(row,owner) holds a row's layers before it first plays, when the pack's objects are set
 -- up, so play never loads. tick() takes one step, at most one file, from the front of the queue: a layer's mesh
 -- makes its holder, its material goes into that holder on the next step. A layer whose owner is gone or whose file
 -- fails leaves the queue (play then loads it as before, once) and may be queued again.
 local warming,queued={},{}
 local function warm(row,owner)
  if closed or type(row)~='table' or type(row.layers)~='table' then return end
  local ok,a=pcall(remember,owner)
  if not ok then return end
  for _,layer in ipairs(row.layers) do
   local key=type(layer)=='table' and type(layer.mesh)=='string' and type(layer.material)=='string'
    and layer.mesh..'|'..layer.material
   if key and not queued[key] and #warming<HOLD_LIMIT then
    queued[key]=true
    warming[#warming+1]={key=key,layer=layer,owner=a}
   end
  end
 end
 local function warmStep()
  local w=warming[1]
  local o=w.owner.o
  -- Asked again after each file: a load can run engine code that closes the player or takes the owner away.
  local function ready()
   return not closed and not unheld[w.key] and held(w.owner) and o.bReplicates==false and same(o:GetWorld(),world)
  end
  if not ready() then return true end
  local h=holders[w.key]
  if h and held(h) and same(h.o:GetOwner(),h.owner) then
   if not h.mat then
    local mat=load(w.layer.material,'Material')
    if ready() and holders[w.key]==h then hold(nil,o,w.layer,nil,mat) end
   end
   return true
  end
  local class=StaticFindObject('/Script/Engine.StaticMeshComponent')
  assert(valid(class),'effect_class')
  local mesh=load(w.layer.mesh,'StaticMesh')
  if not ready() then return true end
  hold(class,o,w.layer,mesh,nil)
 end
 local function build(r,row,pos,q,scale)
  local class=StaticFindObject('/Script/Engine.StaticMeshComponent')
  assert(valid(class),'effect_class')
  for _,layer in ipairs(row.layers) do
   local mesh,mat=load(layer.mesh,'StaticMesh'),load(layer.material,'Material')
   assert(live[r] and owned(r),'effect_owner')
   local kept,why=pcall(hold,class,r.owner.o,layer,mesh,mat)
   if not kept then holdFailed(why) end
   assert(live[r] and owned(r),'effect_owner')
   local c=r.owner.o:AddComponentByClass(class,true,
    {Translation=pos,Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}},false)
   local l=remember(c)
   assert(owned(r,l),'effect_component')
   r.layers[#r.layers+1]=l;count=count+1
   c:SetVisibility(false,false)
   c:SetCollisionEnabled(0)
   c:SetGenerateOverlapEvents(false)
   c:SetCastShadow(false)
   c:SetMobility(2)
   assert(c:SetStaticMesh(mesh)~=false,'effect_mesh')
   c:K2_SetWorldLocation(pos,false,{},true)
   local mid=c:CreateDynamicMaterialInstance(0,mat,FName('None'))
   l.mid=remember(mid)
   mid:SetScalarParameterValue(FName(row.start_parameter),r.start)
   mid:SetScalarParameterValue(FName('Effect scale'),scale*row.units_per_metre/100)
   -- FIX(vehicle-weapon-layers) #674
   -- Depends on: the strip material using a world-space segment and the socket using local axis scales.
   if row.axes then
    mid:SetVectorParameterValue(FName('Effect axis scale'),{R=row.axes[1],G=row.axes[2],B=row.axes[3],A=1})
   end
   if row.segment then
    local d=row.segment
    mid:SetVectorParameterValue(FName('Effect segment'),{R=d.X,G=d.Y,B=d.Z,A=1})
    mid:SetScalarParameterValue(FName('Effect distance'),row.distance)
    c:SetBoundsScale(1+math.sqrt(d.X*d.X+d.Y*d.Y+d.Z*d.Z)/100)
   end
   rotate(mid,q)
  end
  for _,l in ipairs(r.layers) do
   assert(live[r] and owned(r,l),'effect_owner')
   l.o:SetVisibility(true,false)
  end
 end
 local function play(row,owner,pos,q,scale,now)
  if closed or not row or count+#row.layers>96 then return end
  local ok,a=pcall(remember,owner)
  if not ok then return end
  local r={owner=a,layers={},start=now,finish=now+row.duration_s}
  live[r]=true
  local done,why=pcall(build,r,row,pos,q,scale)
  if done then return r end
  stop(r)
  pcall(env.report,'ASSET_PACK_EFFECT_UNAVAILABLE|'..tostring(why):sub(1,120))
 end
 local function update(r)
  local t=r.follow and r.follow()
  for _,l in ipairs(r.layers) do
   if not owned(r,l) or not held(l.mid) then return false end
   if t then
    l.o:K2_SetWorldLocation(t.Translation,false,{},true)
    rotate(l.mid.o,t.Rotation)
   end
  end
  return true
 end
 local function tick(now)
  for r in pairs(live) do
   if now<r.start or now>=r.finish then stop(r)
   else
    local ok,keep=pcall(update,r)
    if not ok or not keep then stop(r) end
   end
  end
  local w=warming[1]
  if w and not closed then
   local ok,done=pcall(warmStep)
   if not ok then holdFailed(done) end
   if not ok or done then table.remove(warming,1);queued[w.key]=nil end
  end
 end
 return {play=play,stop=stop,cancelPad=cancelPad,tick=tick,warm=warm,place=place,relative=relative,close=function()
  closed=true
  for r in pairs(live) do stop(r) end
  -- effect-assets-held: a closed player lets go of what it held.
  warming,queued,holding,unheld={},{},0,{}
  for key,h in pairs(holders) do
   holders[key]=nil
   pcall(function() if held(h) and same(h.o:GetOwner(),h.owner) then h.o:K2_DestroyComponent(h.owner) end end)
  end
 end}
end

return function(env)
 if env.socketsOnly then return {place=place,relative=relative} end
 local effects=effectPlayer(env)
 if env.effectsOnly then return effects end
 local valid,rows=env.valid,env.rows
 local scenery=rows.vehicles and rows.vehicles.scenery or {}
 local SINGLE_NODE,COMPONENT_SPACE,RTS_COMPONENT=1,1,2
 local POSE_UNITS,POSE_TICKS,BOARD_WAIT,USE_EVERY=1.0,40,15,.1
 local items,stations,order={},{},{}
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 for _,p in ipairs(env.actors) do
  local spec=scenery[p.role] and scenery[p.role].animation
  if spec then
   local item={id=p.id,role=p.role,team=p.team,spec=spec,placement=p,inside=false}
   items[p.id]=item
   order[#order+1]=item
   if p.role=='vehicle_station' then stations[p.linked or false]=item end
  end
 end
 local function report(item,tag,extra)
  env.report(tag..'|id='..tostring(item.id)..'|role='..item.role..(extra or ''))
 end
 local function load(path)
  local full=path..'.'..assert(path:match('([^/]+)$'),'anim_path')
  local obj=StaticFindObject(full)
  if not valid(obj) then obj=env.load(full) end
  assert(valid(obj) and obj:GetFullName()=='AnimSequence '..full,'anim_asset='..path)
  return obj
 end
 -- FIX(vehicle-anim-threads) T3BackEndServer#1070: each thread keeps its own clock (position, rate, start time), so a
 -- trigger replaces only the clip on its own thread. The mesh shows the clip started last; when that clip ends, the
 -- clip it replaced is shown again at its own thread's position, as T2's two threads keep running side by side.
 -- Depends on: asset_pack_contract._scenery_sequence passing thread only when the pack carries it; a pack without
 -- threads keeping one thread ('main'), which plays exactly as before.
 -- FIX(vehicle-anim-loop) T3FrontEndClient#795: a rest the pack marks looping (T2's cyclic Power) loops for as long
 -- as the model lives: its clock wraps, so it never ends and the flipbooks it drives keep cycling.
 -- Depends on: asset_pack_contract passing loop only when states.loop is true; the validator refusing to reverse a
 -- looping rest, so a looping clock only ever runs forward.
 local function clock(th,now)
  local p=th.pos+th.rate*(now-th.at)
  if th.loop and th.length>0 then return p%th.length end
  return math.min(math.max(p,0),th.length)
 end
 -- A looping clock wraps below its length, so a looping clip never ends.
 local function ended(th,now)
  local p=clock(th,now)
  return (th.rate>0 and p>=th.length) or (th.rate<0 and p<=0)
 end
 local function show(item,key,th,now,pos)
  local c=item.source
  -- FIX(vehicle-anim-mode-arguments) #664: UE 5.3's SetAnimationMode(mode, bForceInitAnimScriptInstance) through
  -- UE4SS needs every parameter (no defaults); with one, every station and pad went static on .010.
  -- Depends on: UE4SS refusing a UFunction call that omits a parameter; EAnimationMode 1 = AnimationSingleNode.
  -- Only the playing sequence is held by the component. A Lua reference
  -- to a previous sequence can outlive the asset after garbage collection.
  local asset=load(th.anim.path)
  if item.current then assert(item.current(),'changed_vehicle') end
  c:SetAnimationMode(SINGLE_NODE,true)
  c:SetAnimation(asset)
  c:SetPlayRate(th.rate)
  c:SetPosition(pos,false)
  c:Play(th.loop==true)
  item.playing,item.started,item.shown=th.name,now,key
 end
 -- FIX(vehicle-anim-reverse) T3BackEndServer#1070: a trigger row may play its child in reverse (last frame back to
 -- the first, then hold it) and may resume from where that child is, as T2's setThreadDir does.
 -- Depends on: asset_pack_contract._scenery_animation passing direction and resume only when the pack carries them;
 -- the single node instance playing a negative rate backwards and holding the first frame when not looping.
 -- FIX(vehicle-anim-hold) #806: a clip may be held still, as T2's image threads hold a sequence at time scale 0. A
 -- trigger's hold puts its clip at a random position until the next trigger on its thread or for its seconds, then
 -- the thread goes back to the rest; a held rest shows its first frame, stopped.
 -- Depends on: asset_pack_contract._scenery_animation passing a trigger's hold {at, seconds} and rest_hold only when
 -- the pack carries them (T3BackEndServer#1096); a clip at rate 0 never ending, so uncover leaves it shown.
 -- quiet sets the thread's clip without showing it: uncover shows it when the clip on screen ends.
 local function play(item,name,now,row,quiet,readyAt)
  local anim=assert(item.anims[name],'anim_sequence='..tostring(name))
  local c=item.source
  local hold=row~=nil and row.hold or nil
  local held=hold~=nil or (row==nil and name==item.spec.rest and item.spec.rest_hold=='first')
  local reverse=not held and row~=nil and row.direction=='reverse'
  local key=anim.thread
  local was=item.threads[key]
  local resume=not held and row~=nil and row.resume==true and was~=nil and was.name==name
  local th={name=name,anim=anim,length=anim.length,rate=held and 0 or (reverse and -anim.rate or anim.rate),at=now,
            pos=hold and math.random()*anim.length or resume and clock(was,now) or (reverse and anim.length or 0),
            loop=item.spec.loop==true and name==item.spec.rest and not reverse,
            until_=hold and now+hold.seconds or nil}
  -- A model that finished loading mid-clip joins the original clock. Never start a finished clip.
  if readyAt and (ended(th,readyAt) or (th.until_ and readyAt>=th.until_)) then return end
  if anim.effects and th.rate>0 then
   -- Preserve the original deadline across forward resumes. Subtracting two world times
   -- can round the current frame below a cue which has already fired.
   th.cueStart=resume and was.rate==th.rate and was.cueStart or now-th.pos/th.rate
  end
  if hold then item.holding=true end
  item.threads[key]=th
  if quiet then return end
  if resume and item.playing==name and not readyAt then
   c:SetPlayRate(th.rate)
   c:Play(th.loop==true)
   item.started,item.shown=now,key
  else
   show(item,key,th,now,readyAt and clock(th,readyAt) or th.pos)
  end
  return th,resume
 end
 -- The clip shown has ended: show the latest-started other thread's clip at its own position. An end is handled
 -- once, and a clip shown already ended counts as handled, so the mesh never switches back and forth.
 local function showLatest(item,now)
  local best,bestKey
  for _,row in ipairs(item.spec.sequences) do
   local key=item.anims[row.name].thread
   local th=item.threads[key]
   if key~=item.shown and th and th.name==row.name and (not best or th.at>best.at) then best,bestKey=th,key end
  end
  if best then
   show(item,bestKey,best,now,clock(best,now))
   best.done=ended(best,now)
  end
 end
 local function uncover(item,now)
  local shown=item.threads[item.shown]
  if not shown or shown.done or not ended(shown,now) then return end
  shown.done=true
  showLatest(item,now)
 end
 -- A held trigger clip whose seconds have passed: its thread goes back to the rest, or, on a thread the rest does
 -- not use, ends and the latest other thread's clip shows.
 local function release(item,now)
  local restKey=item.anims[item.spec.rest].thread
  local any=false
  for key,th in pairs(item.threads) do
   if th.until_ then
    if now>=th.until_ then
     th.until_=nil
     -- Another thread's newer clip keeps the mesh until it ends.
     if key==restKey then play(item,item.spec.rest,now,nil,item.shown~=key)
     else
      item.threads[key]=nil
      if item.shown==key then showLatest(item,now) end
     end
    else any=true end
   end
  end
  item.holding=any or nil
 end
 -- FIX(vehicle-anim-flipbooks) T3BackEndServer#1070: a flipbook has no clock of its own. It shows the entry for its
 -- driving thread's time (the clip's position plus that sequence's start on the flipbook timeline), so it pauses,
 -- wraps, reverses and resumes with the clip; with no driving thread it shows entry 0. The driving thread is the
 -- first whose clip lists the slot: non-blend before blend, then higher priority, then sequence name (T2's order
 -- between equal threads is unstable, so the pack marks such a shape open). A frame is a texture swap on a
 -- dynamic instance of the slot's material, only when the entry changes, on every parameter the slot binds its texture
 -- to (a self-illuminating slot binds it as diffuse and emissive, so the glow changes with it).
 -- Depends on: asset_pack_contract._scenery_flipbooks passing ends, frames (1-based texture indices), total,
 -- parameters and textures; the dynamic instances being made before the spin copy takes the component's materials.
 -- The pack writes start and duration in seconds to 6 decimals, so a clip's end can land a few microseconds past an
 -- end time that is a whole number of ticks in the source (T2's plasma barrel Fire: 1.666667 + 0.766668 against
 -- 73/30). TICK_SLACK absorbs that rounding and stays far below one tick at 120 per second (8.3 ms).
 local TICK_SLACK=1e-5
 local function entryAt(f,time)
  -- Only a time past the total wraps (T2 truncates toward zero), so a time before the list shows entry 0.
  if f.total>0 and time>f.total+TICK_SLACK then time=time-f.total*math.floor(time/f.total) end
  for k,e in ipairs(f.ends) do if time<=e+TICK_SLACK then return k end end
  return #f.ends
 end
 local function flipbook(row,c)
   local f={slot=row.slot,parameters={},ends=row.ends,frames=row.frames,total=row.total,textures={},paths={}}
   for i,name in ipairs(row.parameters) do f.parameters[i]=FName(name) end
   assert(#f.parameters>0,'flipbook_parameters')
   for i,path in ipairs(row.textures) do
    local full=path..'.'..assert(path:match('([^/]+)$'),'flipbook_texture_path')
    local t=StaticFindObject(full)
    if not valid(t) then t=env.load(full) end
    assert(valid(t) and t:GetFullName()=='Texture2D '..full,'flipbook_texture='..path)
    f.textures[i],f.paths[i]=t,full
   end
   f.mid=c:CreateDynamicMaterialInstance(row.slot,nil,FName('None'))
   assert(valid(f.mid),'flipbook_material='..tostring(row.slot))
   return f
 end
 -- Art on art: a flipbook that can't be set up leaves its own slot as cooked, never the others or the model.
 local function flipbooks(item,c)
  local list={}
  for _,row in ipairs(item.spec.flipbooks) do
   local ok,f=pcall(flipbook,row,c)
   if ok then list[#list+1]=f
   else
    report(item,'ASSET_PACK_FLIPBOOK_STATIC','|reason='..tostring(f):gsub('[\r\n|]',' '):sub(1,120)..'|slot='..tostring(row.slot))
   end
  end
  return #list>0 and list or nil
 end
 -- Thread order for flipbooks and parts: non-blend first, then higher priority, then sequence name.
 local function before(a,b)
  return a[1]<b[1] or (a[1]==b[1] and (a[2]<b[2] or (a[2]==b[2] and a[3]<b[3])))
 end
 -- FIX(vehicle-kept-assets) T3BackEndServer#1248: a frame's texture is used again only while it is still that
 -- texture (valid, same full name); otherwise it is found by its path again. The material holds only the frame it
 -- shows, so the garbage collector can free the others between flips, and a freed slot can come back as another
 -- object that IsValid() accepts.
 -- Depends on: StaticFindObject never returning an object the collector has marked (UE 5.3 UObjectHash.cpp 712).
 local function frameTexture(f,k)
  local full,t=f.paths[k],f.textures[k]
  if valid(t) and t:GetFullName()=='Texture2D '..full then return t end
  t=StaticFindObject(full)
  if not valid(t) then t=env.load(full) end
  if valid(t) and t:GetFullName()=='Texture2D '..full then f.textures[k]=t;return t end
 end
 local function flip(item,now)
  for _,f in ipairs(item.flips) do
   local best,rank,start
   for index,row in ipairs(item.spec.sequences) do
    local th=item.threads[item.anims[row.name].thread]
    if th and th.name==row.name and row.flipbooks then
     for _,slot in ipairs(row.flipbooks.slots) do
      if slot==f.slot then
       local t=row.thread or {}
       local r={t.blend and 1 or 0,-(t.priority or 0),index}
       if not rank or before(r,rank) then
        best,rank,start=th,r,row.flipbooks.start
       end
      end
     end
    end
   end
   local entry=best and entryAt(f,clock(best,now)+start) or 1
   if entry~=f.entry then
    local t=frameTexture(f,f.frames[entry])
    if t then for _,name in ipairs(f.parameters) do f.mid:SetTextureParameterValue(name,t) end end
    f.entry=entry
   end
  end
 end
 -- FIX(vehicle-anim-part-visibility) #798: a part the pack's sequences show and hide (T2's object visibility) is
 -- shown or hidden through its bone. Each object takes its value from the first running thread whose sequence lists
 -- it (the flipbooks' order), else its default; a bone is hidden while every object on it is at or below the cutoff,
 -- and never while a bone below it carries a shown object (hiding a bone hides its children). A failure shows every
 -- part again, as cooked.
 -- Depends on: asset_pack_contract passing parts, visibility_cutoff and sequences[].visibility
 -- (asset-pack-part-visibility); each object being bound to the bone the pack names.
 -- A change whose square is above the pack's jump (T2: 0 to 1) switches halfway; any other blends.
 local function valueAt(v,values,pos,length,jump)
  local k=v.keyframes
  if k<=1 then return values[1] end
  local x=(length>0 and math.min(math.max(pos/length,0),1) or 0)*(v.cyclic and k or k-1)
  local i=math.floor(x)
  local a,b
  if v.cyclic then a,b=i%k+1,(i+1)%k+1
  elseif i>=k-1 then return values[k]
  else a,b=i+1,i+2 end
  local s1,s2,f=values[a],values[b],x-i
  if jump and (s1-s2)^2>jump then return f<0.5 and s1 or s2 end
  return s1+(s2-s1)*f
 end
 local function partsSetup(item,c)
  local parts={objects={},bones={},below={},hidden={}}
  for _,row in ipairs(item.spec.parts) do
   parts.objects[row.object]={bone=row.bone,default=row.vis}
   parts.bones[row.bone]=parts.bones[row.bone] or {}
   table.insert(parts.bones[row.bone],row.object)
  end
  -- Which of the pack's bones lie below each one, from the mesh's own bone tree.
  for name in pairs(parts.bones) do
   local parent,steps=c:GetParentBone(FName(name)):ToString(),0
   while parent~='None' and steps<256 do
    if parts.bones[parent] then
     parts.below[parent]=parts.below[parent] or {}
     table.insert(parts.below[parent],name)
    end
    parent,steps=c:GetParentBone(FName(parent)):ToString(),steps+1
   end
  end
  return parts
 end
 local function setBone(item,name,hide)
  for _,comp in ipairs({item.source,item.pose}) do
   if valid(comp) then
    if hide then comp:HideBoneByName(FName(name),0) else comp:UnHideBoneByName(FName(name)) end
   end
  end
 end
 local function showParts(item,now)
  local parts,cut=item.parts,item.spec.visibility_cutoff or 0
  local value={}
  for object,o in pairs(parts.objects) do value[object]=o.default end
  local ranked={}
  for index,row in ipairs(item.spec.sequences) do
   local th=item.threads[item.anims[row.name].thread]
   if th and th.name==row.name and row.visibility then
    local t=row.thread or {}
    ranked[#ranked+1]={rank={t.blend and 1 or 0,-(t.priority or 0),index},row=row,th=th}
   end
  end
  table.sort(ranked,function(a,b) return before(a.rank,b.rank) end)
  local taken={}
  for _,e in ipairs(ranked) do
   local pos=clock(e.th,now)
   for _,part in ipairs(e.row.visibility.parts) do
    if not taken[part.object] and parts.objects[part.object] then
     taken[part.object]=true
     value[part.object]=valueAt(e.row.visibility,part.vis,pos,e.th.length,item.spec.visibility_jump)
    end
   end
  end
  local shown={}
  for name,objects in pairs(parts.bones) do
   for _,object in ipairs(objects) do if value[object]>cut then shown[name]=true end end
  end
  for name in pairs(parts.bones) do
   local hide=not shown[name]
   for _,child in ipairs(hide and parts.below[name] or {}) do
    if shown[child] then
     hide=false
     if not parts.nested then
      parts.nested=true
      report(item,'ASSET_PACK_PARTS_NESTED','|bone='..name..'|below='..child)
     end
    end
   end
   if (parts.hidden[name]==true)~=hide then
    setBone(item,name,hide)
    parts.hidden[name]=hide
   end
  end
 end
 -- Every bone the pack names, on each component on its own: a hide or unhide that failed halfway leaves none hidden.
 local function showAll(item)
  local parts=item.parts
  item.parts=nil
  for name in pairs(parts and parts.bones or {}) do
   for _,comp in ipairs({item.source,item.pose}) do
    pcall(function() if valid(comp) then comp:UnHideBoneByName(FName(name)) end end)
   end
  end
 end
 local function partsTick(item,now)
  local ok,why=pcall(showParts,item,now)
  if not ok then
   showAll(item)
   report(item,'ASSET_PACK_PARTS_STATIC','|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120))
  end
 end
 -- The poseable copy that carries TA's spin controls on top of the played sequence.
 local function dropSpin(item)
  local p=item.pose
  item.pose,item.spinning=nil,false
  pcall(function() if valid(item.source) then item.source:SetVisibility(true,false) end end)
  pcall(function() if valid(p) then p:SetVisibility(false,false);p:K2_DestroyComponent(item.owner) end end)
 end
 -- Back to the static, checked reference pose.
 local function static(item,reason)
  if item.dead then return end
  item.dead=true
  item.opening=nil
  item.delayed=nil
  dropSpin(item)
  showAll(item)
  pcall(function()
   local c=item.source
   if not valid(c) then return end
   c:Stop()
   c:SetAnimation(nil)
   pcall(function() c.bForceRefpose=true end)
   c:SetSkinnedAssetAndUpdate(c:GetSkeletalMeshAsset(),true)
  end)
  report(item,'ASSET_PACK_ANIM_STATIC','|reason='..tostring(reason):gsub('[\r\n|]',' '):sub(1,120))
 end
 local function bind(item,c,now)
  item.source,item.owner=c,c:GetOwner()
  assert(valid(item.owner) and item.owner.bReplicates==false and c:GetCollisionEnabled()==0,'anim_owner')
  -- Kept with their addresses and full names, read only once the owner is known valid, so a queued delayed row
  -- can tell later whether they are still the same objects.
  item.sourceAddress,item.ownerAddress=c:GetAddress(),item.owner:GetAddress()
  item.sourceName,item.ownerName=c:GetFullName(),item.owner:GetFullName()
  item.anims,item.threads={},{}
  for _,row in ipairs(item.spec.sequences) do
   load(row.asset) -- validate every sequence before enabling the station
   item.anims[row.name]={path=row.asset,effects=row.effects,length=row.length,rate=row.rate,thread=row.thread and row.thread.name or 'main'}
   -- effect-assets-held: a pad's or station's cues are held on its own actor before they first play; that actor is
   -- local (the anim_owner assert above), as warm needs.
   for _,note in ipairs(row.effects or {}) do if type(note)=='table' then effects.warm(note.effect,item.owner) end end
   item.threaded=item.threaded or row.thread~=nil
  end
  if item.spec.flipbooks then item.flips=flipbooks(item,c) end
  if item.spec.parts then
   local ok,parts=pcall(partsSetup,item,c)
   if ok then item.parts=parts
   else report(item,'ASSET_PACK_PARTS_STATIC','|reason='..tostring(parts):gsub('[\r\n|]',' '):sub(1,120)) end
  end
  pcall(function() c.bForceRefpose=false end)
  play(item,item.spec.rest,now)
  if item.parts then partsTick(item,now) end
  item.checks=0
 end
 -- The played rest pose must match the pack's own (component space, source units) before anything moves.
 local function pose_error(item)
  local worst,where=0,nil
  for index,bone in ipairs(item.spec.bones) do
   local have=item.source:GetSocketTransform(FName(bone),RTS_COMPONENT).Translation
   local want=item.spec.rest_pose[index]
   local d=math.sqrt((have.X-want[1])^2+(have.Y-want[2])^2+(have.Z-want[3])^2)
   assert(d<math.huge,'anim_pose_nonfinite')
   if d>worst then worst,where=d,bone end
  end
  return worst,where
 end
 local function buildSpin(item)
  local c=item.source
  local class=StaticFindObject('/Script/Engine.PoseableMeshComponent')
  assert(valid(class) and class:GetFullName()=='Class /Script/Engine.PoseableMeshComponent','spin_class')
  local p=item.owner:AddComponentByClass(class,true,{Translation={X=0,Y=0,Z=0},
    Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}},false)
  item.pose=p
  assert(valid(p) and same(p:GetOwner(),item.owner),'spin_component')
  p:SetVisibility(false,false)
  p:SetCollisionEnabled(0)
  p.VisibilityBasedAnimTickOption=0
  assert(p:K2_AttachToComponent(c,FName('None'),2,2,2,false),'spin_attach')
  p:SetSkinnedAssetAndUpdate(c:GetSkeletalMeshAsset(),true)
  for i=0,c:GetNumMaterials()-1 do
   local material=c:GetMaterial(i)
   if valid(material) then p:SetMaterial(i,material) end
  end
  for name,hidden in pairs(item.parts and item.parts.hidden or {}) do
   if hidden then p:HideBoneByName(FName(name),0) end
  end
  item.speed,item.target,item.angle={}, {}, {}
  for i in ipairs(item.spec.spins) do item.speed[i],item.target[i],item.angle[i]=0,0,0 end
 end
 -- Rotation about the bone's own axis (bone space, as TA's spin control turns it).
 local function spun(q,axis,angle)
  local s,c=math.sin(angle/2),math.cos(angle/2)
  local x,y,z,w=axis[1]*s,axis[2]*s,axis[3]*s,c
  return {X=q.W*x+q.X*w+q.Y*z-q.Z*y,Y=q.W*y-q.X*z+q.Y*w+q.Z*x,
          Z=q.W*z+q.X*y-q.Y*x+q.Z*w,W=q.W*w-q.X*x-q.Y*y-q.Z*z}
 end
 local function spin(item,dt)
  local p,c=item.pose,item.source
  p:CopyPoseFromSkeletalComponent(c)
  if not item.spinning then
   -- Show the copy only once it matches the played pose.
   for _,bone in ipairs(item.spec.bones) do
    local a,b=c:GetSocketTransform(FName(bone),RTS_COMPONENT).Translation,p:GetSocketTransform(FName(bone),RTS_COMPONENT).Translation
    if (a.X-b.X)^2+(a.Y-b.Y)^2+(a.Z-b.Z)^2>POSE_UNITS^2 then
     item.copyTicks=(item.copyTicks or 0)+1
     assert(item.copyTicks<POSE_TICKS,'spin_copy')
     return
    end
   end
   item.spinning=true
   c:SetVisibility(false,false)
   p:SetVisibility(true,false)
   report(item,'ASSET_PACK_ANIM_SPIN')
  end
  for i,row in ipairs(item.spec.spins) do
   local speed,target=item.speed[i],item.target[i]
   if speed<target then speed=math.min(target,speed+row.degrees_per_second*dt/math.max(row.spin_up,1e-3))
   else speed=math.max(target,speed-row.degrees_per_second*dt/math.max(row.spin_down,1e-3)) end
   item.speed[i]=speed
   item.angle[i]=(item.angle[i]+math.rad(speed)*dt)%(2*math.pi)
   local name=FName(row.bone)
   local t=p:GetBoneTransformByName(name,COMPONENT_SPACE)
   p:SetBoneTransformByName(name,{Translation=t.Translation,Scale3D=t.Scale3D,
     Rotation=spun(t.Rotation,row.axis,item.angle[i])},COMPONENT_SPACE)
  end
 end
 -- FIX(vehicle-anim-trigger-delay) T3BackEndServer#1330: a trigger row that carries delay does not play when its
 -- event fires. It is queued on its placed model as {row, event, due} with due = now + delay, and tick plays it at
 -- due, as T2's schedule plays the clip when its time comes. T2 never cancels these schedules, so a queued row still
 -- plays at due even if another clip started on its thread meanwhile; each event queues its own row, so two events
 -- during a wait give two plays. A queued row is dropped only when the model goes away: static, closed, its mesh or
 -- owner gone or replaced, or a new world (now going backwards). A row without delay plays at once, as before.
 -- Depends on: asset_pack_contract._scenery_animation passing delay only when the pack carries it, a number above 0
 -- and up to 60 (part A); the validator refusing any other delay; an older contract dropping delay, so the row plays
 -- at once there.
 local function delayed(row)
  return type(row.delay)=='number' and row.delay>0
 end
 -- FIX(vehicle-pad-cancel-effect) T3BackEndServer#1255: keep the request identity through delayed
 -- clips and live layers. A cancelled order folds the pad and stops only its own cues. Successful
 -- boarding folds the pad but lets its one-shots finish.
 -- Depends on: vehicle_client.pad filtering serials and the host sending '-' only on cancellation.
 local function start(item,row,event,now,order,readyAt)
  local th,resumed=play(item,row.play,now,row,nil,readyAt)
  if not th then return false end
  if item.role=='vehicle_pad' then
   item.pending=nil
   if event=='request' and not order.cancelled and th.anim.effects and th.rate>0 then
    -- A resumed clip has already crossed its current frame. A fresh start includes time zero.
    item.pending={}
    for _,note in ipairs(th.anim.effects) do
     local at=th.cueStart+note.time/th.rate
     if (not readyAt or at>=readyAt) and (not resumed or (at>now and note.time>th.pos)) then
      item.pending[#item.pending+1]={at=at,note=note,order=order}
     end
    end
   end
  end
  if row.spin~=nil and item.target then
   for i,spinRow in ipairs(item.spec.spins) do item.target[i]=row.spin and spinRow.degrees_per_second or 0 end
  end
  report(item,'ASSET_PACK_ANIM','|event='..event..'|play='..row.play..(row.hold and '|hold'
   or row.direction=='reverse' and '|reverse' or ''))
  return true
 end
 -- The engine-object rule (T3BackEndServer#1248): the mesh and its owner are used after the wait only while each is
 -- still valid with the address and full name it had at bind; a freed slot can come back as another object that valid() accepts.
 local function kept(item)
  return valid(item.source) and item.source:GetAddress()==item.sourceAddress
   and item.source:GetFullName()==item.sourceName
   and valid(item.owner) and item.owner:GetAddress()==item.ownerAddress
   and item.owner:GetFullName()==item.ownerName
 end
 -- FIX(vehicle-pad-socket-data) T3BackEndServer#1255: the cue's socket is the pack's row, not a socket on the cooked
 -- mesh (the Map Tool writes none, so DoesSocketExist('FX_Spawner') failed on every order). The cue is placed by
 -- place() above from its bone's live world transform and the row's offset. Each failed condition has its own reason.
 -- Depends on: asset_packs._note_socket projecting {bone, location, rotation XYZW}; place() (pack-socket-place).
 local function notify(item,note,now,order)
  if order.cancelled then return end
  local row=note.socket
  local function frame()
   assert(not item.dead,'effect_dead')
   assert(kept(item),'effect_model_replaced')
   local c=item.pose or item.source
   assert(valid(c),'effect_component')
   assert(same(c:GetOwner(),item.owner),'effect_owner')
   local t,why=place(c,row)
   return assert(t,why and 'effect_'..why)
  end
  local t=frame()
  local r=effects.play(note.effect,item.owner,t.Translation,t.Rotation,scenery[item.role].scale,now)
  if r then
   if order.cancelled then effects.stop(r);return end
   r.padOrder=order
   if note.attach then r.follow=frame end
  end
 end
 local function playDue(item,now)
  local queued,left=item.delayed,{}
  item.delayed=nil
  if not kept(item) then item.dead=true;return end
  for _,q in ipairs(queued) do
   if now>=q.due then
    if q.opening then start(item,q.row,q.event,q.due,q.order,now)
    else start(item,q.row,q.event,now,q.order) end
   else left[#left+1]=q end
  end
  if #left>0 then item.delayed=left end
 end
 -- FIX(vehicle-opening-ready) #1157: keep only the latest request for each unready pad and station.
 -- Depends on: the verified rest pose releasing each model separately and pad/board retiring the matching request.
 local function fire(item,event,now,readyAt)
  if item.dead then return end
  if not item.source or item.checks~=nil then
   if event=='request' then item.opening=now end
   return
  end
  if item.role=='vehicle_pad' and event=='request' then item.padOrder={} end
  local active=false
  for _,row in ipairs(item.spec.triggers) do
   if row.event==event then
    local due=delayed(row) and now+row.delay or now
    if due>(readyAt or now) then
     item.delayed=item.delayed or {}
     table.insert(item.delayed,{row=row,event=event,due=due,order=item.padOrder,opening=readyAt~=nil})
     active=true
    elseif start(item,row,event,due,item.padOrder,readyAt) then active=true end
   end
  end
  -- A pad whose driver never boards still folds, as the host ends that order.
  item.waiting=event=='request' and item.role=='vehicle_pad' and (not readyAt or active) and now+BOARD_WAIT or nil
 end
 local function openReady(item,now)
  if not kept(item) or not same(item.source,env.sceneryMeshes[item.id])
     or not same(item.source:GetOwner(),item.owner) then item.opening=nil;return end
  local at=item.opening
  item.opening=nil
  if at then fire(item,'request',at,now) end
 end
 local function guarded(item,fn,...)
  local ok,why=pcall(fn,...)
  if not ok then static(item,why) end
 end
 -- A team member touching the station's own cylinder (TA's Touch) starts its use; leaving ends it.
 local function occupied(item,gs)
  local use=item.spec.use
  if not item.frame then
   item.frame=assert(env.shapes.source_transform(item.placement.source_transform),'use_frame')
   local unit=item.frame.scale*rows.cm_per_unit
   local d=env.shapes.rotate(item.frame.rotation,{use.centre[1]*unit,use.centre[2]*unit,use.centre[3]*unit})
   local p=item.frame.position
   item.use={X=p[1]+d[1],Y=p[2]+d[2],Z=p[3]+d[3],radius=use.radius*unit,half=use.half_height*unit}
  end
  local at,inside=item.use,false
  gs.PlayerArray:ForEach(function(_,element)
   if inside then return end
   local ps=element:get()
   if not valid(ps) or ps.r_TeamId~=item.team or ps.bOnlySpectator or ps.r_bDead then return end
   local pawn=ps:GetPawn()
   -- FIX(vehicle-station-missing-pawn) #638
   -- Depends on: valid accepting only nil or an object. A teammate can have no pawn during respawn.
   if not valid(pawn) then return end
   local capsule=pawn.CapsuleComponent
   if not valid(capsule) then return end
   local pos=pawn:K2_GetActorLocation()
   local reach=at.radius+capsule:GetScaledCapsuleRadius()
   inside=(pos.X-at.X)^2+(pos.Y-at.Y)^2<=reach^2
          and math.abs(pos.Z-at.Z)<=at.half+capsule:GetScaledCapsuleHalfHeight()
  end)
  return inside
 end
 -- FIX(vehicle-spawn-clips) #258: the host starts a clip once. A later replica takes over the
 -- same timeline from an observer, including any scheduled start and any looping rest.
 -- Depends on: the exact pack's projected spawn_animation and the current viewer's spawnedModel.
 -- The animation belongs only to the fitted cosmetic mesh. No pawn, query shape or transform writes.
 local arrivals,recent={},{}
 local hasSpawns=false
 for _,role in pairs(rows.roles or {}) do
  if role.spawn_animation then hasSpawns=true;break end
 end
 local function spawn(id,now)
  if not hasSpawns or arrivals[id]~=nil then return end
  if #recent>=64 then arrivals[table.remove(recent,1)]=nil end
  recent[#recent+1]=id
  arrivals[id]={id=id,at=now}
 end
 local function vehicleItem(row,spec,resolve)
  local id,role,a=row.id,row.role,row.actor
  local c=a.RootComponent
  local item={id=id,role=role,owner=a,source=c,spec=spec,anims={},threads={},
              ownerAddress=a:GetAddress(),ownerName=a:GetFullName(),
              sourceAddress=c:GetAddress(),sourceName=c:GetFullName()}
  local mesh=c:GetSkeletalMeshAsset()
  function item.current()
   return kept(item) and same(a:GetWorld(),env.world) and same(a.RootComponent,c)
    and same(a.SkeletalMeshComponent,c) and same(c:GetOwner(),a)
    and same(c:GetSkeletalMeshAsset(),mesh) and mesh:GetFullName()=='SkeletalMesh '..spec.mesh
    and c:GetCollisionEnabled()==0 and a:GetActorEnableCollision()==false
    and (not a:HasAuthority() or (a.bReplicates==false and (row.observer or row.pilotPose)))
    and same(row.actor,a) and row.role==role and resolve(id)==row
  end
  for _,seq in ipairs(spec.sequences) do
   item.anims[seq.name]={path=seq.asset,length=seq.length,rate=seq.rate,thread=seq.thread and seq.thread.name or 'main'}
  end
  return item
 end
 local function advanceSpawn(r,now,resolve)
  if now<(r.last or r.at) then return false end
  r.last=now
  if r.nextCheck and now<r.nextCheck then return true end
  local row=resolve(r.id)
  if not row or not valid(row.actor) or not valid(row.actor.RootComponent) then
   return not r.item and now-r.at<1.25
  end
  if not r.item and now-r.at>=1.25 then return false end
  if r.row~=row then
   local role=rows.roles and rows.roles[row.role]
   local spec=role and role.spawn_animation
   if not spec or row.id~=r.id then return false end
   if r.row and (r.item.role~=row.role or tonumber(r.row.team)~=tonumber(row.team)) then return false end
   local trigger
   for _,event in ipairs(spec.triggers) do
    if event.event=='vehicle_spawned' then
     if trigger or event.hold then return false end
     trigger=event
    end
   end
   if not trigger then return false end
   r.row,r.item,r.trigger=row,vehicleItem(row,spec,resolve),trigger
  end
  local item=r.item
  -- After the final key the mesh advances itself. Just watch for a replica taking over.
  if item.shown and not item.parts then r.nextCheck=now+.15;return true end
  if not item.current() then return false end
  local due=r.at+(r.trigger.delay or 0)
  if now<due then return true end
  if not item.shown then
   play(item,r.trigger.play,due,r.trigger,true)
   local key=item.anims[r.trigger.play].thread
   local th=item.threads[key]
   show(item,key,th,now,clock(th,now))
   if item.spec.parts then item.parts=partsSetup(item,item.source) end
   report(item,'ASSET_PACK_ANIM','|event=vehicle_spawned|play='..r.trigger.play)
  end
  if item.parts then
   partsTick(item,now)
   if ended(item.threads[item.shown],now) then item.parts=nil end
  end
  return true
 end
 local function tick(now,resolve)
  for id,r in pairs(arrivals) do
   if r and resolve then
    local ok,keep=pcall(advanceSpawn,r,now,resolve)
    if not ok then env.report('VEHICLE_SPAWN_CLIP_SKIP|id='..id..'|'..tostring(keep):sub(1,110)) end
    if not ok or not keep then arrivals[id]=false end
   end
  end
  effects.tick(now)
  for _,item in ipairs(order) do
   if item.pending and item.last and now<item.last then item.pending=nil end
   if not item.dead then
    -- A new world starts its clock again: rows queued in the old one are dropped.
    if item.delayed and item.last and now<item.last then item.delayed=nil end
    if item.opening and (now<item.opening or now>=item.opening+BOARD_WAIT or (item.last and now<item.last)) then
     item.opening=nil
    end
    local dt=math.min(math.max(now-(item.last or now),0),.1)
    item.last=now
    if not item.source then
     local c=env.sceneryMeshes[item.id]
     if valid(c) and c:IsVisible() then guarded(item,bind,item,c,now) end
    elseif not valid(item.source) or not valid(item.owner) then
     item.dead=true
     item.opening=nil
     item.delayed=nil
    elseif item.checks then
     item.checks=item.checks+1
     if item.checks>=2 then
      local ok,worst,bone=pcall(pose_error,item)
      if ok and worst<=POSE_UNITS then
       report(item,'ASSET_PACK_ANIM_READY','|worst='..string.format('%.3f',worst))
       if #item.spec.spins>0 then guarded(item,buildSpin,item) end
       item.checks=nil
       if item.opening then guarded(item,openReady,item,now) end
      elseif not ok or item.checks>=POSE_TICKS then
       static(item,ok and ('anim_pose|bone='..tostring(bone)..'|worst='..string.format('%.3f',worst)) or worst)
      end
     end
    else
     if item.pose then
      local ok,why=pcall(spin,item,dt)
      if not ok then dropSpin(item);report(item,'ASSET_PACK_ANIM_SPIN_STATIC','|reason='..tostring(why):sub(1,120)) end
     end
     if item.spec.use and env.gs and now>=(item.useDue or 0) then
      item.useDue=now+USE_EVERY
      local ok,inside=pcall(occupied,item,env.gs)
      if ok and inside~=item.inside then
       item.inside=inside
       guarded(item,fire,item,inside and 'use_enter' or 'use_leave',now)
      end
     end
     if item.waiting and now>=item.waiting then guarded(item,fire,item,'boarded',now) end
     if item.delayed then guarded(item,playDue,item,now) end
     if item.holding then guarded(item,release,item,now) end
     if item.threaded then guarded(item,uncover,item,now) end
     if item.parts then partsTick(item,now) end
     local pending=item.pending
     if pending then
      for i=#pending,1,-1 do
       -- Creating a component can deliver a cancellation or a replacement order.
       if item.pending~=pending then break end
       local q=pending[i]
       if now>=q.at then
        table.remove(pending,i)
        if now<q.at+q.note.effect.duration_s then
         local ok,why=pcall(notify,item,q.note,now,q.order)
         if not ok then report(item,'ASSET_PACK_EFFECT_UNAVAILABLE','|reason='..tostring(why):sub(1,120)) end
        end
       end
      end
      if item.pending==pending and #pending==0 then item.pending=nil end
     end
     if item.flips then
      local ok,why=pcall(flip,item,now)
      if not ok then
       item.flips=nil
       report(item,'ASSET_PACK_FLIPBOOK_STATIC','|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120))
      end
     end
    end
   end
  end
 end
 local function pad(id,serial,cancel,now)
  local item,station=items[id],stations[id]
  local prior=item or station
  if not prior then return end
  if serial and prior.serial and (serial<prior.serial or (serial==prior.serial and not cancel)) then return end
  if station then
   station.serial=serial or station.serial
   if cancel then station.opening=nil end
  end
  if item then
   if cancel then item.opening=nil end
   if cancel and item.padOrder and serial==item.serial then effects.cancelPad(item.padOrder) end
   item.serial=serial or item.serial
   -- TA has no cancelled order: a cancelled pad folds as when its driver boards.
   if not cancel then guarded(item,fire,item,'request',now)
   elseif item.waiting then guarded(item,fire,item,'boarded',now) end
  end
  if station and not cancel then guarded(station,fire,station,'request',now) end
 end
 local function board(id,serial,now)
  local item,station=items[id],stations[id]
  if station and (not station.serial or station.serial==serial) then station.opening=nil end
  if not item or (item.serial and serial~=item.serial) then return end
  item.opening=nil
  -- The 15-second automatic fold can precede a delayed cue. Only a real board ends cancellation.
  item.padOrder=nil
  guarded(item,fire,item,'boarded',now)
 end
 local function close()
  arrivals,recent={},{}
  effects.close()
  for _,item in ipairs(order) do
   if item.pose then dropSpin(item) end
   item.dead=true
   item.opening=nil
   item.delayed=nil
  end
 end
 return {tick=tick,pad=pad,board=board,spawn=spawn,close=close}
end
