-- TA-VEH ground (#879 backend, #258 Starter). Only for opted-in paired matches.
return function(env,rangeOnly)
 local sys,world,valid=env.sys,env.world,env.valid
 local line='/Script/Engine.KismetSystemLibrary:LineTraceMultiForObjects'
 local box='/Script/Engine.KismetSystemLibrary:BoxTraceMultiForObjects'
 local capsuleTrace='/Script/Engine.KismetSystemLibrary:CapsuleTraceMultiForObjects'
 local clear={R=0,G=0,B=0,A=0}
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(o) return valid(o) and same(o:GetWorld(),world) end
 local function finite(n) return type(n)=='number' and math.abs(n)<math.huge end
 local function xyz(v) return v and finite(v.X) and finite(v.Y) and finite(v.Z) end
 -- Project the real, rotated boxes onto the selected horizontal exit axis.
 -- For entry, measure distance to their surfaces, not to a large tank's pivot.
 local function hull(car,boxes,origin,right,from)
  if not xyz(origin) or not xyz(from) or
     (from.X-origin.X)^2+(from.Y-origin.Y)^2+(from.Z-origin.Z)^2>1000^2 then return end
  local nearest,best,leftEdge,rightEdge,which=nil,math.huge,0,0,nil
  assert(#boxes>=1 and #boxes<=64,'invalid station hull')
  for i=1,#boxes do
   local c,e=boxes[i].component,boxes[i].extent
   assert(here(c) and same(c:GetOwner(),car) and c:GetCollisionEnabled()==1
       and xyz(e) and e.X>0 and e.Y>0 and e.Z>0,'invalid station box')
   local p,r=c:K2_GetComponentLocation(),c:K2_GetComponentRotation()
   assert(xyz(p) and finite(r.Pitch) and finite(r.Yaw) and finite(r.Roll),'invalid station box pose')
   local x,y,z=p.X-origin.X,p.Y-origin.Y,p.Z-origin.Z
   assert(x*x+y*y+z*z<=1000^2,'detached station box')
   local side=x*right.X+y*right.Y
   local pitch,yaw,roll=math.rad(r.Pitch),math.rad(r.Yaw),math.rad(r.Roll)
   local cp,sp=math.cos(pitch),math.sin(pitch)
   local cy,sy=math.cos(yaw),math.sin(yaw)
   local cr,sr=math.cos(roll),math.sin(roll)
   local span,dx,dy,dz=0,from.X-p.X,from.Y-p.Y,from.Z-p.Z
   local function axis(a,b,d,extent)
    assert(extent<=1000,'oversized station box')
    span=span+math.abs(a*right.X+b*right.Y)*extent
    local projection=math.max(-extent,math.min(extent,dx*a+dy*b+dz*d))
    dx,dy,dz=dx-a*projection,dy-b*projection,dz-d*projection
   end
   -- Unreal FRotator basis, including the replicated hover pitch and roll.
   axis(cp*cy,cp*sy,sp,e.X)
   axis(sr*sp*cy-cr*sy,sr*sp*sy+cr*cy,-sr*cp,e.Y)
   axis(-cr*sp*cy-sr*sy,-cr*sp*sy+sr*cy,cr*cp,e.Z)
   leftEdge,rightEdge=math.max(leftEdge,span-side),math.max(rightEdge,span+side)
   local horizontal=dx*dx+dy*dy
   if horizontal<=240^2 and math.abs(dz)<=240 and horizontal+dz*dz<best then
    nearest,best={X=p.X,Y=p.Y,Z=p.Z},horizontal+dz*dz
    -- vehicle-board-slope-path: the nearest box itself, for the boarding probe to stop where it meets it.
    which={at=nearest,e={X=e.X,Y=e.Y,Z=e.Z},axes={{cp*cy,cp*sy,sp},{sr*sp*cy-cr*sy,sr*sp*sy+cr*cy,-sr*cp},
           {-cr*sp*cy-sr*sy,-cr*sp*sy+sr*cy,cr*cp}}}
   end
  end
  return nearest,leftEdge,rightEdge,best,which
 end
 -- F8 needs the same surface test before the player has a seat. Do not
 -- register trace hooks or perform native access sweeps to draw a hint.
 if rangeOnly then
  assert(env.replica,'replica required for boarding hint')
  local noExit={X=0,Y=0}
  return function(car,boxes,at,from)
   local target,_,_,gap=hull(car,boxes,at,noExit,from)
   if target then return gap end
  end
 end
 env.scope()
 assert(valid(sys) and valid(world),'ground probe unavailable')
 env.signature(line,{{'WorldContextObject','ObjectProperty',0},{'Start','StructProperty',8},
  {'End','StructProperty',32},{'ObjectTypes','ArrayProperty',56},{'bTraceComplex','BoolProperty',72},
  {'ActorsToIgnore','ArrayProperty',80},{'DrawDebugType','ByteProperty',96},{'OutHits','ArrayProperty',104},
  {'bIgnoreSelf','BoolProperty',120},{'TraceColor','StructProperty',124},{'TraceHitColor','StructProperty',140},
  {'DrawTime','FloatProperty',156},{'ReturnValue','BoolProperty',160}})
 env.signature(box,{{'WorldContextObject','ObjectProperty',0},{'Start','StructProperty',8},
  {'End','StructProperty',32},{'HalfSize','StructProperty',56},{'Orientation','StructProperty',80},
  {'ObjectTypes','ArrayProperty',104},{'bTraceComplex','BoolProperty',120},{'ActorsToIgnore','ArrayProperty',128},
  {'DrawDebugType','ByteProperty',144},{'OutHits','ArrayProperty',152},{'bIgnoreSelf','BoolProperty',168},
  {'TraceColor','StructProperty',172},{'TraceHitColor','StructProperty',188},{'DrawTime','FloatProperty',204},
  {'ReturnValue','BoolProperty',208}})
 local primitive='/Script/Engine.PrimitiveComponent:'
 env.signature(primitive..'GetCollisionObjectType',{{'ReturnValue','ByteProperty',0}})
 env.signature(primitive..'GetCollisionEnabled',{{'ReturnValue','ByteProperty',0}})
 env.signature(primitive..'GetCollisionResponseToChannel',{{'Channel','ByteProperty',0},{'ReturnValue','ByteProperty',1}})
 local pending,closed,reported,blocked,least  -- least: the floor trace's own minZ, while it runs
 local function unavailable(reason)
  if not reported and env.report then
   reported=true
   env.report('GROUND|trace_unavailable|'..tostring(reason):sub(1,240))
  end
 end
 -- Object queries report even overlap-only objects as blocking. Inspect all hits
 -- in native trace order so those objects neither stop a box nor hide the floor.
 local function blocks(c,channel,shot)
  local kind=here(c) and c:GetCollisionObjectType()
  assert(kind==0 or kind==1 or kind==2 or (shot and (kind==5 or kind==6 or kind==7)),'invalid vehicle hit')
  local mode=c:GetCollisionEnabled()
  local response=c:GetCollisionResponseToChannel(channel)
  assert(response==0 or response==1 or response==2,'unknown collision response')
  assert(mode==0 or mode==1 or mode==2 or mode==3 or mode==4 or mode==5,'unknown collision mode')
  if response==2 and (mode==1 or mode==3 or mode==5) then return c end
 end
 -- FIX(vehicle-crowd-clear) #1036: a walking body (a player or bot) is a character whose capsule is its root and was
 -- hit. A vehicle's own capsule never collides (cast below), so another vehicle is only ever hit by its hull boxes.
 -- Depends on: pack hull boxes being separate components of the vehicle pawn, never its capsule.
 -- FIX(vehicle-object-blocks-hull) #1180 [MUST STAY ACTIVE]: only a character env.crowdBody calls a player's or bot's is
 -- a walking body. Any other character stops a driving sweep like a wall and is never in the crowd, on the host and in
 -- the Starter's prediction alike. With no env.crowdBody (an older caller), every such character is one, as before.
 -- Depends on: vehicle_runtime.lua's groundFactory handing vehicle_hold.lua's armored() as env.crowdBody.
 local crowdBody=env.crowdBody
 local function walker(c)
  local owner=here(c) and c:GetOwner()
  if here(owner) and same(owner.CapsuleComponent,c) and same(owner.RootComponent,c)
     and valid(owner.CharacterMovement) and (not crowdBody or select(2,pcall(crowdBody,owner))==true) then return owner end
 end
 -- A shot uses the physical projectile response (WorldDynamic, channel 1).
 -- Keep the first solid surface regardless of team or whether it can take
 -- damage. Never retain a hit, weak pointer or borrowed ImpactPoint.
 local function contact(q,hit)
  local c=hit.Component and hit.Component:Get()
  if valid(c) then
   if not blocks(c,1,true) then return end
   assert(not same(c:GetOwner(),q.pawn),'ignored hull returned')
  end
  local p=hit.ImpactPoint
  q.block=true
  if not xyz(p) then q.opaque=true;return end
  local r=q.ray
  local x,y,z=p.X-r.from.X,p.Y-r.from.Y,p.Z-r.from.Z
  local t=(x*r.x+y*r.y+z*r.z)/r.length2
  assert(t>=0 and t<=1 and (x-r.x*t)^2+(y-r.y*t)^2+(z-r.z*t)^2<=1,'off-segment hit')
  if q.first then
   assert(t>=q.first,'unsorted shot contacts')
   -- FIX(vehicle-shot-hull-seam) T3BackEndServer#1380: a tied seat and chassis can be one target.
   -- Depends on: vehicle_weapon verifying both boxes on one live ticket. A mixed tie stays blocked.
   if (t-q.first)^2*r.length2<=.01 and q.firstBox then
    if not valid(q.firstBox) or not valid(c) or hit.bStartPenetrating~=false or type(hit.bBlockingHit)~='boolean'
       or not (same(q.firstBox,c) or (r.sameHull and r.sameHull(q.firstBox,c)==true)) then
     q.component,q.firstBox=nil,nil
    elseif hit.bBlockingHit and not q.component and not same(q.firstBox,c) then
     q.component=c
    end
   end
   return
  end
  q.first,q.point=t,{X=p.X,Y=p.Y,Z=p.Z}
  if valid(c) and hit.bStartPenetrating==false and t>0 and type(hit.bBlockingHit)=='boolean' then
   q.firstBox=c
   if hit.bBlockingHit then q.component=c end
  end
 end
 -- Read borrowed TArray/FHitResult values only inside their native post hook.
 local function sample(q,context,returned,caller,output)
  if not same(context:get(),sys) or not same(caller:get(),q.pawn) then return end
  assert(not q.seen,'duplicate callback')
  q.seen=true
  local hits=output:get()
  local count=hits:GetArrayNum()
  assert(math.type(count)=='integer' and count>=0 and count<=256,'invalid trace count')
  q.found=count>0
  -- Some kit builds omit the post-hook return. Always check the direct return.
  if returned then
   local value=returned:get()
   assert(value==nil or value==q.found,'trace callback mismatch')
  end
  if count==0 then return end
  local seen=0
  hits:ForEach(function(_,item)
   seen=seen+1
   if q.ray then contact(q,item:get());return end
   if q.bodies then
    local c=blocks(item:get().Component:Get(),q.channel)
    local body=c and walker(c)
    if body and not q.seen_bodies[body:GetAddress()] then
     q.seen_bodies[body:GetAddress()]=true
     q.bodies[#q.bodies+1]=body
    end
    return
   end
   if q.camera then
    -- ECC_Camera. A multi-object trace can report overlap-only scenery
    -- first. Copy just the nearest blocking fraction inside the callback.
    local hit=item:get()
    if blocks(hit.Component:Get(),4) then
     local t=hit.bStartPenetrating and 0 or hit.Time
     assert(finite(t) and t>=0 and t<=1,'invalid camera hit')
     q.closest=math.min(q.closest or 1,t)
    end
    return
   end
   if q.seat then
    -- vehicle-board-slope-path: the line to the seat. Anything that blocks the player stops it, except the ground:
    -- a walkable face (as the floor reads it) of anything that isn't a force field.
    if q.block then return end
    local hit=item:get()
    local c=blocks(hit.Component:Get(),q.channel)
    if not c then return end
    local n,owner=hit.ImpactNormal,c:GetOwner()
    local field=false
    for _,a in ipairs(q.seat.fields) do if same(a,owner) then field=true end end
    if not field and hit.bBlockingHit==true and hit.bStartPenetrating==false and n and finite(n.Z)
       and n.Z>=.65 and n.Z<=1.001 then
     -- #1266: with the fields unreadable, a walkable face may be a field's: the line is unconfirmed, never clear.
     if q.seat.unknown then q.seat.unsure=true end
     return
    end
    q.block=true
    return
   end
   if q.block then return end
   local hit=item:get()
   local c=blocks(hit.Component:Get(),q.channel)
   if not c or (q.drive and walker(c)) then return end
   q.block=true
   if q.path==box then
    -- FIX(vehicle-contact-slide) #1037: copy where and how the box touched; the hit is only borrowed.
    -- Depends on: hits arriving nearest first, as the native trace orders them.
    local at,n=hit.Time,hit.Normal
    if finite(at) and at>=0 and at<=1 and xyz(n) and math.abs(n.X^2+n.Y^2+n.Z^2-1)<.01 then
     q.touch={at=at,normal={X=n.X,Y=n.Y,Z=n.Z},inside=hit.bStartPenetrating==true}
    end
    if not blocked then q.name=c:GetFullName() end
   elseif q.path==line and hit.bBlockingHit==true and hit.bStartPenetrating==false then
    local z,n=hit.ImpactPoint.Z,hit.ImpactNormal.Z
    if finite(z) and finite(n) and n>=(q.least or .65) and n<=1 then
     q.z,q.n=z,n
     -- FIX(vehicle-uphill-drive) #1037
     -- Depends on: vehicle_hover.lua reading the slope from it. Copied, because the hit is only borrowed.
     local x,y=hit.ImpactNormal.X,hit.ImpactNormal.Y
     if finite(x) and finite(y) then q.normal={X=x,Y=y,Z=n} end
    end
   end
  end)
  assert(seen==count,'incomplete trace array')
 end
 local function hook(path,index)
  local pre,post=RegisterHook(path,function()end,function(context,returned,caller,...)
   local q=pending
   if q and q.path==path then
    local output=select(index-1,...)
    local ok,why=pcall(sample,q,context,returned,caller,output)
    if not ok then q.reason=why end
   end
  end)
  assert(type(pre)=='number' and type(post)=='number','ground hook unavailable')
  return function() UnregisterHook(path,pre,post) end
 end
 local removeLine=hook(line,8)
 local installed,removeBox=pcall(hook,box,10)
 if not installed then removeLine();error(removeBox) end
 local function trace(path,pawn,detail,...)
  assert(not closed and not pending and valid(sys) and here(pawn),'invalid trace context')
  local capsule=pawn.CapsuleComponent
  assert(here(capsule) and same(capsule:GetOwner(),pawn),'invalid pawn capsule')
  local channel=capsule:GetCollisionObjectType()
  assert(finite(channel) and channel%1==0 and channel>=0 and channel<32,'invalid capsule channel')
  local seat=path==line and detail and detail.seat or nil
  local q={path=path,pawn=pawn,channel=channel,ray=path==line and not seat and detail,seat=seat,
           camera=path==box and detail==true,least=least,
           drive=path==box and detail=='drive',bodies=path==box and detail=='bodies' and {} or nil,seen_bodies={}}
  local call=path==line and sys.LineTraceMultiForObjects
             or path==capsuleTrace and sys.CapsuleTraceMultiForObjects or sys.BoxTraceMultiForObjects
  pending=q
  local ok,found=pcall(call,sys,pawn,...)
  pending=nil
  assert(ok,found)
  assert(not closed and q.seen and not q.reason and found==q.found,q.reason or 'unconfirmed trace')
  return q
 end
 -- The host identifies the occupied vehicle. Only ignore its own actor.
 -- false = clear, true = blocked (component optional), nil = unconfirmed.
 local function cast(car,from,to,sameHull,splashFields)
  if closed or pending then return nil end
  local ok,q=pcall(function()
   env.scope()
   if not (here(car) and car:HasAuthority() and car:GetActorEnableCollision()
        and xyz(from) and xyz(to)) then return end
   local capsule=car.CapsuleComponent
   if not (same(capsule,car.RootComponent) and same(capsule:GetOwner(),car)
        and capsule:GetCollisionEnabled()==0 and capsule:GetCollisionObjectType()==2) then return end
   local ray={from=from,x=to.X-from.X,y=to.Y-from.Y,z=to.Z-from.Z,sameHull=sameHull}
   ray.length2=ray.x^2+ray.y^2+ray.z^2
   if not (finite(ray.length2) and ray.length2>0) then return end
   -- WorldStatic, WorldDynamic, Pawn (including TA hull boxes), PhysicsBody,
   -- Vehicle and Destructible. Object query indices differ from channel IDs.
   -- FIX(force-field-splash) T3BackEndServer#997 [MUST STAY ACTIVE]: keep cover behind a field in the trace.
   -- Depends on: only the host's player splash ray supplying fields, after checking their own rule.
   local ignore={car}
   if splashFields then for _,field in ipairs(splashFields) do ignore[#ignore+1]=field end end
   local result=trace(line,car,ray,from,to,{0,1,2,3,4,5},true,ignore,0,{},true,clear,clear,0)
   if not (here(car) and car:HasAuthority() and car:GetActorEnableCollision()
        and same(capsule,car.CapsuleComponent) and same(capsule,car.RootComponent)) then return end
   if result.component and not here(result.component) then result.component=nil end
   return result
  end)
  if not ok then unavailable(q);return nil end
  if not q then return nil end
  if not q.block then return false end
  if q.opaque then return true end
  return true,q.component,q.point
 end
 -- FIX(vehicle-steep-face) T3BackEndServer#1037: minZ, optional: the least normal Z a face may have to count as ground,
 -- for a hover that sees faces as steep as its drive climbs. nil, or anything but a number above 0 and up to 1, keeps .65.
 -- Depends on: vehicle_hover.lua passing it only for a driven hull; every other caller passing none.
 local function floor(pawn,x,y,topZ,bottomZ,minZ)
  if closed or pending then return nil end
  env.scope()
  if not (finite(x) and finite(y) and finite(topZ) and finite(bottomZ) and topZ>bottomZ) then return nil end
  least=finite(minZ) and minZ>0 and minZ<=1 and minZ or nil
  local ok,q=pcall(trace,line,pawn,nil,{X=x,Y=y,Z=topZ},{X=x,Y=y,Z=bottomZ},
                     {0},true,{pawn},0,{},true,clear,clear,0)
  least=nil
  if not ok then unavailable(q);return nil end
  if q.z and q.z>=bottomZ and q.z<=topZ then return q.z,q.n,q.normal end
  return nil
 end
 -- Box traces do not rotate. Sweep a series of short chords at their
 -- midpoint orientation, expanding for the farthest corner's turn and
 -- the offset centre's arc. A level box needs no extra pad clearance.
 local function turningBox(pivot,p,r,e,step)
  local x,y=p.X-pivot.X,p.Y-pivot.Y
  local angle=math.rad(step)
  local extra=math.sqrt(e.X^2+e.Y^2+e.Z^2)*math.abs(angle)/2
             +math.sqrt(x*x+y*y)*angle^2/8
  local up=math.cos(math.rad(r.Pitch))*math.cos(math.rad(r.Roll))
  local extent={X=e.X+extra,Y=e.Y+extra,Z=e.Z+extra*math.sqrt(math.max(0,1-up*up))}
  return extent,function(i,finish)
   local c,s=math.cos(angle*i),math.sin(angle*i)
   finish.X=finish.X+(c-1)*x-s*y
   finish.Y=finish.Y+s*x+(c-1)*y
   return {Pitch=r.Pitch,Yaw=r.Yaw+step*(i-.5),Roll=r.Roll}
  end
 end
 local function sweep(pawn,original,boxes,delta,occupancy)
  if closed or pending then return true,1 end
  env.scope()
  local index=1
  local ok,hit=pcall(function()
   assert(here(original) and xyz(delta) and #boxes>0 and #boxes<=64,'invalid sweep')
   local yaw=delta.yaw or 0
   assert(finite(yaw) and math.abs(yaw)<=180,'invalid sweep yaw')
   local steps=math.max(1,math.min(16,math.ceil(math.abs(yaw)/2)))
   -- FIX(shrike-tilt-clearance) backend #906, Starter #258
   -- Depends on: pack boxes attached to the body at the pawn pivot and
   -- checking pitch/bank before either the mesh or query body is tilted.
   local pivot,arc
   if delta.tilt then
    local a,b=delta.tilt.from,delta.tilt.to
    local function change(x,y)
     assert(finite(x) and finite(y),'invalid tilt')
     return math.abs((x-y+180)%360-180)
    end
    assert(yaw==0,'tilt must be checked separately from steering')
    arc=math.min(2,math.rad(change(a.Pitch,b.Pitch)+change(a.Roll,b.Roll)+change(a.Yaw,b.Yaw)))
   end
   if yaw~=0 or arc then
    pivot=pawn:K2_GetActorLocation()
    assert(xyz(pivot),'invalid turn pivot')
   end
   -- FIX(vehicle-crowd-clear) #1036: players and bots never stop a moving hull, straight, turning or tilting, on
   -- the host and in the Starter's prediction alike: TA's Engine.Vehicle.EncroachingOn never lets a pawn stop a
   -- vehicle. The host clears anyone the hull reaches (vehicle_crowd.lua). Other vehicles' hulls (Pawn boxes),
   -- walls and objects still block; a clearance check (occupancy) still counts players.
   -- Depends on: walker() telling a body's capsule from a hull box; vehicle_host.lua clearing the crowd every move.
   local types={0,1,2}
   local detail=not occupancy and 'drive' or nil
   local ignore={pawn,original}
   -- FIX(vehicle-force-field-pass) backend #995, Tribes3MapTool#475: force fields this vehicle may pass (by the
   -- field's rule and the pilot's team), and any its hull is inside while this move heads out, are left out of the sweep.
   -- Depends on: env.fieldIgnores(pawn,original,boxes,delta) from the host's powered_shields or the client's field mirror.
   if env.fieldIgnores then
    for _,actor in ipairs(env.fieldIgnores(pawn,original,boxes,delta) or {}) do ignore[#ignore+1]=actor end
   end
   -- The Starter's own crew stay collidable locally, so every driving sweep (straight ones too, now that they see
   -- Pawn boxes, #1036) leaves them out, not only turns.
   if not occupancy and env.replica and env.turnCrew and same(pawn,original) then
    local read,crew=pcall(env.turnCrew,pawn)
    if read and crew then
     for _,actor in ipairs(crew) do ignore[#ignore+1]=actor end
    end
   end
   local first,which
   for i=1,#boxes do
    index=i
    local c,e=boxes[i].component,boxes[i].extent
    assert(here(c) and same(c:GetOwner(),pawn) and xyz(e) and e.X>0 and e.Y>0 and e.Z>0,'invalid box')
    local p,r=c:K2_GetComponentLocation(),c:K2_GetComponentRotation()
    assert(xyz(p) and finite(r.Pitch) and finite(r.Yaw) and finite(r.Roll),'invalid box pose')
    local start,turn=p
    if arc then
     -- The corner displacement cannot exceed radius times the sum of
     -- the rotation angles (or the diameter). Include the wing offset.
     local radius=math.sqrt((p.X-pivot.X)^2+(p.Y-pivot.Y)^2+(p.Z-pivot.Z)^2)
                 +math.sqrt(e.X^2+e.Y^2+e.Z^2)
     local pad=radius*arc
     assert(finite(pad),'invalid tilt sweep')
     e={X=e.X+pad,Y=e.Y+pad,Z=e.Z+pad}
    elseif pivot then e,turn=turningBox(pivot,p,r,e,yaw/steps) end
    for j=1,steps do
     local t=j/steps
     local dest={X=p.X+delta.X*t,Y=p.Y+delta.Y*t,Z=p.Z+delta.Z*t}
     local orientation=turn and turn(j,dest) or r
     assert(xyz(dest),'invalid sweep endpoint')
     local q=trace(box,pawn,detail,start,dest,e,orientation,types,true,ignore,0,{},true,clear,clear,0)
     if q.block then
      if not blocked and env.report then
       blocked=true
       env.report('GROUND|blocked|box='..i..'|component='..q.name)
      end
      -- A contact that can't be read blocks without saying where, as before.
      if not q.touch then return true end
      local at=q.touch.inside and 0 or (j-1+q.touch.at)/steps
      if not first or at<first.t then first,which={t=at,normal=q.touch.normal,inside=q.touch.inside},i end
      break
     end
     start=dest
    end
   end
   if first then index=which;return first end
   return false
  end)
  if not ok then unavailable(hit);return true,index end
  if hit==true then return true,index end
  if hit then return true,index,hit end
  return false
 end
 -- FIX(vehicle-board-slope-path) T3BackEndServer#1231 [MUST STAY ACTIVE]: the boarding path is the player's own body,
 -- SKIN inside its capsule (a capsule trace), from where the player stands to where it first meets the nearest hull
 -- box. It never starts inside what the player only stands on or touches, at any slope, step or wall angle, and still
 -- meets anything solid between the body and the hull (GS01 .007: the old box, wider than the body at its corners and
 -- reaching below its round bottom, started inside a steep slope, so every board there was refused). The capsule
 -- trace is hooked the first time it is needed. If it can't be, boarding keeps the box check it had before (a path check
 -- all the same, so nobody boards through a wall; only steep slopes refuse as before), said once per ground
 -- (GROUND|capsule_trace_fallback); one capsule call that fails or can't be read takes the box check for that request
 -- alone, without a line. Before either, and also when the body already touches the hull, a line from the body's centre
 -- to the seat itself (vehicle-board-seat-line, #1266) must meet nothing that blocks the player but the ground (a
 -- walkable face of anything but a force field): a hull straddling a field or a wall never lets a player on the blocked
 -- side board, however near it stands. Fields this player may pass are left out (env.bodyFields); fields that can't be
 -- read leave a walkable face on the line unconfirmed (nil).
 -- Out of reach is false,'reach'; something in the way false,'path'; unconfirmed nil.
 -- Depends on: trace() refusing an unconfirmed query; hull()'s 240 cm reach and nearest box; ignore exactly
 -- {player, hull}; the CapsuleTraceMultiForObjects layout below (as CapsuleTraceSingleForObjects', network.lua).
 local SKIN=2
 local removeCapsule,capsuleMissing
 local function capsuleReady()
  if removeCapsule then return true end
  if capsuleMissing then return false end
  local ok,why=pcall(function()
   env.signature(capsuleTrace,{{'WorldContextObject','ObjectProperty',0},{'Start','StructProperty',8},
    {'End','StructProperty',32},{'Radius','FloatProperty',56},{'HalfHeight','FloatProperty',60},
    {'ObjectTypes','ArrayProperty',64},{'bTraceComplex','BoolProperty',80},{'ActorsToIgnore','ArrayProperty',88},
    {'DrawDebugType','ByteProperty',104},{'OutHits','ArrayProperty',112},{'bIgnoreSelf','BoolProperty',128},
    {'TraceColor','StructProperty',132},{'TraceHitColor','StructProperty',148},{'DrawTime','FloatProperty',164},
    {'ReturnValue','BoolProperty',168}})
   return hook(capsuleTrace,10)
  end)
  if ok then removeCapsule=why;return true end
  capsuleMissing=true
  if env.report then env.report('GROUND|capsule_trace_fallback|'..tostring(why):sub(1,200)) end
  return false
 end
 -- How far a point is from a box ({at, e, axes}), and how far an upright segment (centre c, half length l) is.
 local function pointGap(p,b)
  local dx,dy,dz,s=p.X-b.at.X,p.Y-b.at.Y,p.Z-b.at.Z,0
  for k,a in ipairs(b.axes) do
   local o=math.max(0,math.abs(dx*a[1]+dy*a[2]+dz*a[3])-(k==1 and b.e.X or k==2 and b.e.Y or b.e.Z))
   s=s+o*o
  end
  return math.sqrt(s)
 end
 local function segmentGap(c,l,b)
  -- Convex along the segment: a ternary search finds its least distance.
  local lo,hi=-l,l
  for _=1,48 do
   local m1,m2=lo+(hi-lo)/3,hi-(hi-lo)/3
   if pointGap({X=c.X,Y=c.Y,Z=c.Z+m1},b)<=pointGap({X=c.X,Y=c.Y,Z=c.Z+m2},b) then hi=m2 else lo=m1 end
  end
  return pointGap({X=c.X,Y=c.Y,Z=c.Z+(lo+hi)/2},b)
 end
 -- An occupied vehicle stays collidable. Only this query ignores it and
 -- the boarding/riding infantry. The caller still owns the native fit check.
 local function access(car,original,boxes,boarding,destroyed,seat)
  if closed or pending or type(boarding)~='boolean' then return nil end
  local ok,result,why=pcall(function()
   env.scope()
   if not (here(car) and here(original) and not same(car,original)) then return end
   local cap=original.CapsuleComponent
   local function alive()
    if not (not closed and here(car) and car:HasAuthority() and here(original) and original:HasAuthority()
       and car:GetActorEnableCollision() and original.bInitialized==true
       and (not boarding or original:GetActorEnableCollision())
       and here(cap) and same(cap:GetOwner(),original) and same(cap,original.RootComponent)
       and same(cap,original.CapsuleComponent)) then return false end
    local health=original:GetHealth()
    return finite(health) and health>0
   end
   if not alive() then return end
   local radius,half=cap:GetScaledCapsuleRadius(),cap:GetScaledCapsuleHalfHeight()
   local at,yaw=car:K2_GetActorLocation(),car:K2_GetActorRotation().Yaw
   if not (finite(radius) and finite(half) and radius>0 and radius<=150 and half>=radius
       and half<=250 and xyz(at) and finite(yaw)) then return end
   local right={X=-math.sin(math.rad(yaw)),Y=math.cos(math.rad(yaw))}
   local from=at
   if boarding then from=original:K2_GetActorLocation() end
   local target,leftEdge,rightEdge,_,which=hull(car,boxes,at,right,from)
   local upright={Pitch=0,Yaw=0,Roll=0}
   local function clearPath(a,b,extent)
    return alive() and not trace(box,original,nil,a,b,extent,upright,{0,1,2},true,{original,car},0,{},true,clear,clear,0).block
   end
   if boarding then
    -- vehicle-board-slope-path: the body, SKIN inside its capsule, to where it first meets the nearest box.
    if not target then return false,'reach' end
    -- The check before #1231: an upright box from the capsule centre to the nearest box's centre.
    local function boxCheck()
     if clearPath(from,target,{X=radius,Y=radius,Z=half*.75}) then return alive() or nil end
     if alive() then return false,'path' end
    end
    -- The line to the seat, on every branch below. Unconfirmed: the whole check is unconfirmed (nil).
    -- FIX(vehicle-board-seat-line) T3BackEndServer#1266 [MUST STAY ACTIVE]: the line goes to the seat being boarded:
    -- the centre of every hull box of that seat's bone (`seat`, e.g. 'Driver'; the pack names each box's bone). With no
    -- such box (no seat named, or a role whose pack names none), it goes to both the hull's own location and the nearest
    -- box, so a nearest box on the player's side of a field never stands in for a seat beyond it. Fields that can't be
    -- read (env.bodyFields missing, throwing or unusable) leave a walkable face unconfirmed, never ground: no board
    -- across a field's flat face. Readable fields with none standing: as before.
    -- Depends on: asset_pack_contract.py and asset_pack_shapes.lua carrying a vehicle box's bone, vehicle_spawn.lua
    -- keeping it in record.boxes; vehicle_host.lua reclaim() asking for 'Driver', vehicle_seat.lua boardPassenger()
    -- for 'Passenger'.
    local fields,unknown={pass={},all={}},true
    if env.bodyFields then
     local read,got=pcall(env.bodyFields,original)
     if read and type(got)=='table' and type(got.pass)=='table' and type(got.all)=='table' then
      fields,unknown={pass=got.pass,all=got.all},false
     end
    end
    local ignore={original,car}
    for _,a in ipairs(fields.pass) do ignore[#ignore+1]=a end
    local ends={}
    if type(seat)=='string' then
     for _,b in ipairs(boxes) do
      if b.bone==seat then
       local p=b.component:K2_GetComponentLocation()
       if xyz(p) then ends[#ends+1]={X=p.X,Y=p.Y,Z=p.Z} end
      end
     end
    end
    if #ends==0 then
     ends[1]=target
     if (at.X-target.X)^2+(at.Y-target.Y)^2+(at.Z-target.Z)^2>1 then ends[2]={X=at.X,Y=at.Y,Z=at.Z} end
    end
    for _,to in ipairs(ends) do
     if not alive() then return end
     local d={fields=fields.all,unknown=unknown}
     if trace(line,original,{seat=d},from,to,{0,1,2},true,ignore,0,{},true,clear,clear,0).block then
      return false,'path'
     end
     if d.unsure then return end
    end
    local r,h=radius-SKIN,half-SKIN
    if not (r>0 and capsuleReady()) then return boxCheck() end
    local function gap(f)
     return segmentGap({X=from.X+(target.X-from.X)*f,Y=from.Y+(target.Y-from.Y)*f,Z=from.Z+(target.Z-from.Z)*f},h-r,which)-r
    end
    -- At the box centre the gap is below zero; the first touch is the one root of a convex gap between.
    -- Already touching it: the line to the seat above has checked what a hull straddling a field or a wall could hide.
    if gap(0)<=0 then return alive() or nil end
    local lo,hi=0,1
    for _=1,40 do
     local m=(lo+hi)/2
     if gap(m)<=0 then hi=m else lo=m end
    end
    local stop={X=from.X+(target.X-from.X)*hi,Y=from.Y+(target.Y-from.Y)*hi,Z=from.Z+(target.Z-from.Z)*hi}
    if not alive() then return end
    local read,q=pcall(trace,capsuleTrace,original,nil,from,stop,r,h,{0,1,2},true,{original,car},0,{},true,clear,clear,0)
    if not read then return boxCheck() end
    if q.block then return false,'path' end
    if alive() then return true end
    return
   end
   local start={X=at.X,Y=at.Y,Z=at.Z+half+8}
   local extent={X=radius+2,Y=radius+2,Z=half+4}
   local function exits(axis,negative,positive)
    for _,d in ipairs({positive+radius+24,-negative-radius-24}) do
     if math.abs(d)<=800 then
      local pos={X=at.X+axis.X*d,Y=at.Y+axis.Y*d,Z=start.Z}
      local overhead={X=pos.X,Y=pos.Y,Z=pos.Z+20}
      if clearPath(start,pos,extent) and clearPath(pos,overhead,extent) and alive() then return pos end
     end
    end
   end
   local side=exits(right,leftEdge,rightEdge)
   if side or destroyed~=true or not alive() then return side end
   -- A wreck cannot steer clear of a narrow passage. Sweep fore and aft
   -- with the same capsule clearance and headroom as the normal flanks.
   local forward={X=right.Y,Y=-right.X}
   local _,rear,front=hull(car,boxes,at,forward,from)
   return exits(forward,rear,front)
  end)
  if not ok then unavailable(result);return nil end
  return result,why
 end
 -- FIX(vehicle-crowd-clear) #1036: the walking bodies the hull's boxes reach: along the path from the hull's last
 -- checked spot (path, from the boxes' place now) or, with no path, inside them (the same short upward query as a
 -- clearance check). Never the hull itself; crew ride with collision off and are never found.
 -- Depends on: walker(); nil when the query is unavailable (the host then clears nobody this tick).
 local function crowd(car,boxes,path)
  if closed or pending then return nil end
  local ok,result=pcall(function()
   env.scope()
   assert(here(car) and #boxes>0 and #boxes<=64,'invalid crowd query')
   local found,seen={},{}
   for i=1,#boxes do
    local c,e=boxes[i].component,boxes[i].extent
    assert(here(c) and same(c:GetOwner(),car) and xyz(e) and e.X>0 and e.Y>0 and e.Z>0,'invalid box')
    local p,r=c:K2_GetComponentLocation(),c:K2_GetComponentRotation()
    assert(xyz(p) and finite(r.Pitch) and finite(r.Yaw) and finite(r.Roll),'invalid box pose')
    -- Along the move: from where the box was before it to where it is now.
    local d=path and xyz(path) and (path.X~=0 or path.Y~=0 or path.Z~=0) and path
    local from=d and {X=p.X-d.X,Y=p.Y-d.Y,Z=p.Z-d.Z} or p
    local q=trace(box,car,'bodies',from,d and p or {X=p.X,Y=p.Y,Z=p.Z+.5},e,r,{2},true,{car},0,{},true,clear,clear,0)
    for _,body in ipairs(q.bodies) do
     if not seen[body:GetAddress()] and not same(body,car) then
      seen[body:GetAddress()]=true
      found[#found+1]=body
     end
    end
   end
   return found
  end)
  if not ok then unavailable(result);return nil end
  return result
 end
 -- FIX(vehicle-crowd-exit-corridor) #1036 [MUST STAY ACTIVE]: where a body the hull reached is put. The path
 -- starts at the body's own position and counts walls, objects, the ground and every force field, so the body stays
 -- on its own side of them wherever the hull is. It ignores only the body and the hull, never env.fieldIgnores, and
 -- other players don't count (native movement separates them). The body's own side is tried first, then straight
 -- out from the hull through the body, then the far side.
 -- The path box fits inside the capsule (a body touching a wall or a slope doesn't already overlap it), and a start
 -- that overlaps something anyway (a body standing in a force field) proves nothing: that is unknown, never no room.
 -- taken: spots already given to other bodies this pass; a spot that close is moved along the hull instead.
 -- Returns the spot, false when there is no room (every path closed), or nil when a check could not be confirmed.
 -- Depends on: trace() refusing an unconfirmed query; vehicle_crowd.lua moving a body only to the spot this returns.
 local function evict(car,body,boxes,taken)
  if closed or pending then return nil end
  local ok,result=pcall(function()
   env.scope()
   assert(here(car) and here(body) and not same(car,body),'invalid eviction')
   local cap=body.CapsuleComponent
   assert(here(cap) and same(cap:GetOwner(),body) and same(cap,body.RootComponent),'invalid body capsule')
   local radius,half=cap:GetScaledCapsuleRadius(),cap:GetScaledCapsuleHalfHeight()
   local at,yaw,from=car:K2_GetActorLocation(),car:K2_GetActorRotation().Yaw,body:K2_GetActorLocation()
   assert(finite(radius) and finite(half) and radius>0 and radius<=150 and half>=radius and half<=250
          and xyz(at) and finite(yaw) and xyz(from),'invalid eviction pose')
   local right={X=-math.sin(math.rad(yaw)),Y=math.cos(math.rad(yaw))}
   local ox,oy=from.X-at.X,from.Y-at.Y
   local axes={}
   local side=ox*right.X+oy*right.Y
   local own=side<0 and {X=-right.X,Y=-right.Y} or right
   axes[1]=own
   local n=math.sqrt(ox*ox+oy*oy)
   if n>1 then axes[2]={X=ox/n,Y=oy/n} end
   axes[#axes+1]={X=-own.X,Y=-own.Y}
   local upright={Pitch=0,Yaw=0,Roll=0}
   -- Inside the capsule: the box's corners stay within the radius even against a wall at 45 degrees.
   local extent={X=radius*.65,Y=radius*.65,Z=math.max(half-8,half*.5)}
   local function open(a,b)
    return not trace(box,body,'drive',a,b,extent,upright,{0,1,2},true,{body,car},0,{},true,clear,clear,0).block
   end
   -- Level with the body, or a little up (a step or slope); only from a start that overlaps nothing.
   local lifts={}
   for _,lift in ipairs({8,half*.5}) do
    local start={X=from.X,Y=from.Y,Z=from.Z+lift}
    if open(start,{X=start.X,Y=start.Y,Z=start.Z+.5}) then lifts[#lifts+1]=start end
   end
   if #lifts==0 then return nil end
   local apart=2*radius+8
   local function free(pos)
    for _,s in ipairs(taken or {}) do
     if xyz(s) and (s.X-pos.X)^2+(s.Y-pos.Y)^2<apart^2 then return false end
    end
    return true
   end
   for _,axis in ipairs(axes) do
    local _,_,edge=hull(car,boxes,at,axis,at)
    assert(finite(edge),'invalid hull edge')
    local reach=edge+radius+24
    -- Straight out along the axis from where the body is, keeping its place along the hull.
    local out=reach-((from.X-at.X)*axis.X+(from.Y-at.Y)*axis.Y)
    if reach<=800 and out>0 then
     -- FIX(vehicle-crowd-corner) #1036 (host), #1140 (Starter) [MUST STAY ACTIVE]
     -- Depends on: hull() projecting every rotated box onto this unit axis.
     -- Search along the clearance line, even at the nose or tail. Keep the forward choice first on either flank.
     local step=apart+.01  -- A tenth of a millimetre for rounding, keeping free()'s full separation.
     local along=axis.X*right.X+axis.Y*right.Y<0 and -step or step
     local stepX,stepY=axis.Y*along,-axis.X*along
     for _,start in ipairs(lifts) do
      local base={X=from.X+axis.X*out,Y=from.Y+axis.Y*out,Z=start.Z}
      for _,k in ipairs({0,1,-1,2,-2}) do
       local pos={X=base.X+stepX*k,Y=base.Y+stepY*k,Z=base.Z}
       local outward=(pos.X-at.X)*axis.X+(pos.Y-at.Y)*axis.Y
       if outward>=reach-.01 and free(pos) and open(start,pos)
          and open(pos,{X=pos.X,Y=pos.Y,Z=pos.Z+20}) then return pos end
      end
     end
    end
   end
   return false
  end)
  if not ok then unavailable(result);return nil end
  return result
 end
 -- Local view only. Reuse the guarded native hook without sweeping
 -- riders as world geometry or consuming a movement collision.
 local function probe(car,from,to)
  env.scope()
  assert(not closed and not pending and here(car) and car:HasAuthority()==false
         and xyz(from) and xyz(to),'invalid camera query')
  local q=trace(box,car,true,from,to,{X=14,Y=14,Z=14},{Pitch=0,Yaw=0,Roll=0},
                {0,1},true,{car},0,{},true,clear,clear,0)
  return q.closest or 1
 end
 local function close()
  if closed then return end
  closed,pending=true,nil
  local ok,why=pcall(removeLine)
  removeBox()
  if removeCapsule then removeCapsule();removeCapsule=nil end
  assert(ok,why)
 end
 return floor,close,sweep,access,cast,env.replica and probe or nil,crowd,evict
end
