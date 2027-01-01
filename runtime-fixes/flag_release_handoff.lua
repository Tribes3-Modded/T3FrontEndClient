-- Initialize a detached flag proxy from its first authoritative movement update.
return function(env)
 local valid,scope,signature,report=env.valid,env.scope,env.signature,env.report
 -- FIX(kept-object-identity) T3BackEndServer#1252: a release's flag and root and a blend row's mesh are kept through
 -- env.keep, so a later frame's valid() fails once a slot is another object. Depends on: client.lua's keep/valid pair.
 local keep=env.keep or function(o) return o end
 local attach='/Script/Engine.Actor:OnRep_AttachmentReplication'
 local move='/Script/Engine.Actor:OnRep_ReplicatedMovement'
 -- FIX(flag-stand-lift-on-state) T3FrontEndClient#1072: a stand flag's replication, passed on by address (stand
 -- flag address -> handler), sets its stand icon in that frame. One table lookup a call; called under pcall, so a
 -- failing handler never stops this service.
 -- Depends on: the flag marker service filling env.flag_events (client.lua flagStandEvents) once a second.
 local standEvents=env.flag_events or {}
 local flagClass='BlueprintGeneratedClass /Game/Topaz/Pickups/BP_TopazPickup_Flag.BP_TopazPickup_Flag_C'
 local world=env.world
 local active,logged=true,0
 local pending={}
 -- FIX(flag-placement-catch) #1173. A new notification can arrive during a native read.
 -- Depends on: each movement or attachment ending the previous placement for that flag alone.
 local placing={}
 -- The release offset is the carrier's speed times the network delay, in any
 -- throw direction. Limits follow both; fixed bounds only stop teleports.
 local MARGIN_CM,SANITY_CM,BASE_AGE,MAX_AGE,MAX_LOGS=400,4000,0.20,1.0,200
 local EASE_MIN,EASE_MAX,EASE_RATE=0.12,0.6,2500
 -- The thrower's flag art leads the trailing server flag by its own velocity
 -- times the full round trip. The flag state on screen is half a round trip
 -- old, and the thrower's pawn reaches the server half a round trip later, so
 -- the pawn and the server flag meet at the shown position + v x round trip.
 local LEAD_SHARE,LEAD_MAX_CM,LEAD_MAX_TIME,RETURN_JUMP_CM=1.0,4000,10,1000
 -- Surface margin, turn fade (over 60 degrees), expiry fade, grounded speed.
 local TRACE_MARGIN_CM,TURN_FADE,TURN_COS,EXPIRE_FADE,GROUND_VZ=30,0.15,0.5,0.2,50
 local leadOK=true
 local arc=env.arcTrace
 -- Per match: the first TRACE_TRIES sweeps that hit or fail decide whether the
 -- hit can be read here at all; if none could, stop sweeping and say so once.
 local TRACE_TRIES=3
 local traceTries,traceGood,traceOff=0,0,false
 local worldGravity
 local function arc_at(from,v,g,t)
  return {X=from.X+v.X*t,Y=from.Y+v.Y*t,Z=from.Z+v.Z*t+0.5*g*t*t}
 end
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()end
 local function bounded_vector(v)
  return type(v.X)=='number' and math.abs(v.X)<1e8
   and type(v.Y)=='number' and math.abs(v.Y)<1e8
   and type(v.Z)=='number' and math.abs(v.Z)<1e8
 end
 signature(attach,{})
 signature(move,{})
 signature('/Script/Engine.Actor:K2_SetActorLocation',{{'NewLocation','StructProperty',0},{'bSweep','BoolProperty',24},
  {'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264},{'ReturnValue','BoolProperty',265}})
 signature('/Script/Engine.GameplayStatics:RebaseZeroOriginOntoLocal',{{'WorldContextObject','ObjectProperty',0},
  {'WorldLocation','StructProperty',8},{'ReturnValue','StructProperty',32}})
 signature('/Script/Engine.GameplayStatics:GetTimeSeconds',{{'WorldContextObject','ObjectProperty',0},{'ReturnValue','DoubleProperty',8}})
 local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics')
 assert(valid(statics),'flag_release_native_world_rebase_required')
 -- Keep native flight and pickup collision at the server position. Only the
 -- non-colliding flag art bridges the one-off position correction.
 -- FIX(flag-release-handoff) #533, #536, #563: ease only the thrower's non-colliding flag art.
 -- Allowed distance = carrier speed x (age + round trip) + 4 m, at most 40 m;
 -- allowed age = 0.2 s + round trip, at most 1 s; ease time grows with distance.
 -- Depends on: per-world replication hooks, the local controller and the host's first detached position.
 local blends={}
 local function vector(v)return {X=v.X,Y=v.Y,Z=v.Z}end
 local function owned(row)
  local mesh=row.mesh
  if not valid(mesh) or not same(mesh:GetOwner(),row.flag) or not same(row.flag:GetWorld(),world)
     or not same(mesh:GetAttachParent(),row.root) or mesh:GetCollisionEnabled()~=0 then return false end
  -- A native pose change supersedes the offset we own.
  local v,last
  if row.interrupted then
   -- No trustworthy relative readback. Only the exact world target is ours.
   v,last=mesh:K2_GetComponentLocation(),row.interrupted
  else
   v,last=mesh.RelativeLocation,row.last
  end
  return math.abs(v.X-last.X)<.001 and math.abs(v.Y-last.Y)<.001 and math.abs(v.Z-last.Z)<.001
 end
 local function note(line)
  if logged>=MAX_LOGS then return end
  logged=logged+1
  report(line)
 end
 local function fields(release,distance,age,allowed)
  return string.format('distanceCm=%.1f|ageMs=%.0f|pingMs=%s|speed=%.0f|allowedCm=%.0f',
   distance,age*1000,release.ping and string.format('%.0f',release.ping*1000) or 'none',release.speed,allowed)
 end
 local function skipped(reason,release,distance,age,allowed,seeded)
  note('FLAG_RELEASE_HANDOFF_SKIPPED|reason='..reason..'|'..fields(release,distance or 0,age or 0,allowed or 0)
   ..'|seeded='..(seeded and 1 or 0))
 end
 -- Round trip in seconds from the local player's replicated ping, or nil.
 local function round_trip()
  local ok,ping=pcall(function()
   local ps=env.controller.PlayerState
   local exact=ps.ExactPing
   if type(exact)=='number' and exact>0 and exact<2000 then return exact/1000 end
   local compressed=ps.CompressedPing
   if type(compressed)=='number' and compressed>0 then return compressed*4/1000 end
  end)
  return ok and ping or nil
 end
 -- The carrier's speed at release (cm/s); 0 when unreadable.
 local function carrier_speed(carrier)
  local ok,v=pcall(function()return carrier:GetVelocity()end)
  if not ok or type(v)~='table' and type(v)~='userdata' then return 0 end
  local okv,speed,velocity=pcall(function()
   if not bounded_vector(v) then return 0 end
   return math.sqrt(v.X^2+v.Y^2+v.Z^2),vector(v)
  end)
  return okv and speed or 0,velocity
 end
 local function limits(release,age)
  local allowed=release.speed*(age+(release.ping or 0))+MARGIN_CM
  return math.min(allowed,SANITY_CM),math.min(BASE_AGE+(release.ping or 0),MAX_AGE)
 end
 local function ease_time(distance)
  return math.max(EASE_MIN,math.min(EASE_MAX,distance/EASE_RATE))
 end
 local function length(v)return math.sqrt(v.X^2+v.Y^2+v.Z^2)end
 -- FIX(flag-release-restore) #1149: retry a failed cleanup once, before the next drop can inherit the offset.
 -- Depends on: owned checking the kept mesh, its attachment, collision and last relative location.
 local function restore_picture(id,row)
  local running,hadOwner,owner=active
  local function restore()
   if not valid(row.flag) then return end
   if row.interrupted then
    hadOwner=false -- A loose flag had no owner when its picture started moving.
   elseif hadOwner==nil then
    local initial=row.flag:GetOwner()
    hadOwner=valid(initial)
    if hadOwner then owner=keep(initial) end
   end
   if not owned(row) or not same(row.root:GetOwner(),row.flag) then return end
   local current=row.flag:GetOwner()
   if (hadOwner and not same(owner,current)) or (not hadOwner and valid(current)) then return end
   if not same(row.flag.RootComponent,row.root) then return end
   if active~=running or pending[id] or blends[id] then return end
   row.mesh:K2_SetRelativeLocation(row.home,false,{},true)
  end
  -- A changed pose belongs to the game. Only an exception gets a second check, never a scheduled callback.
  if not pcall(restore) then restore() end
 end
 local function finish(id,reason)
  local blend=blends[id]
  if not blend then return end
  blends[id]=nil
  local lead=blend.lead
  if lead and lead.startCm then
   note(string.format('FLAG_RELEASE_LEAD|startCm=%.0f|endCm=%.0f|maxCm=%.0f|leadMs=%.0f|ms=%.0f|traceCapped=%d|traceFailed=%d|traceUnreadable=%d|traceRefused=%d|traceOff=%d|reason=%s',
    lead.startCm,lead.endCm,lead.maxCm,lead.time*1000,(lead.when-lead.began)*1000,lead.capped,lead.failed,
    lead.unreadable,lead.refused,traceOff and 1 or 0,reason or 'ended'))
  end
  for _,row in ipairs(blend) do
   if not row.writing then pcall(restore_picture,id,row) end
  end
 end
 -- FIX(flag-release-write) #1149: a catch or attachment can end the blend inside a world position write.
 -- Depends on: restore_picture checking the kept mesh, root, owner and pose again after the setter returns.
 local function write_picture(mesh,target)
  mesh:K2_SetWorldLocation(target,false,{},true)
  return vector(mesh.RelativeLocation)
 end
 local function place_picture(id,blend,row,target)
  row.writing=true
  local ok,last=pcall(write_picture,row.mesh,target)
  row.writing=nil
  if ok and bounded_vector(last) and blends[id]==blend then row.last=last;return true end
  -- A failed setter can already have moved the picture. Never finish a newer release.
  row.interrupted=target
  if blends[id]==blend then finish(id,'error') else pcall(restore_picture,id,row) end
  return false
 end
 local function prepare_visuals()
  signature('/Script/Engine.Actor:K2_GetComponentsByClass',{{'ComponentClass','ClassProperty',0},{'ReturnValue','ArrayProperty',8}})
  signature('/Script/Engine.PrimitiveComponent:GetCollisionEnabled',{{'ReturnValue','ByteProperty',0}})
  signature('/Script/Engine.SceneComponent:K2_GetComponentLocation',{{'ReturnValue','StructProperty',0}})
  for _,method in ipairs({'K2_SetWorldLocation','K2_SetRelativeLocation'}) do
   signature('/Script/Engine.SceneComponent:'..method,{{'NewLocation','StructProperty',0},
    {'bSweep','BoolProperty',24},{'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264}})
  end
  return StaticFindObject('/Script/Engine.MeshComponent')
 end
 local visualOK,meshClass=pcall(prepare_visuals)
 -- FIX(flag-throw-lead) T3BackEndServer#1171, T3BackEndServer#1174: the thrower's flag art flies ahead of
 -- the trailing server flag along its arc by velocity x round trip, never past where a slowing flag stops
 -- or the first surface on the arc, and with no visible jump at a bounce or expiry; picture only.
 -- Depends on: the release ease above, the local round trip, the flag's replicated LinearVelocity and
 -- arc_trace.lua's LineTraceSingleForObjects sweep (no readable sweep: the last cap read on this throw,
 -- else the last clear reach on a confirmed block or limited descent when tracing is disabled).
 local function flight_velocity(flag)
  local v=flag.ReplicatedMovement.LinearVelocity
  if v==nil or not bounded_vector(v) then return {X=0,Y=0,Z=0} end
  return vector(v)
 end
 -- Each replicated update measures the server flag's horizontal slowing, its
 -- gravity while airborne and whether it rests on the ground.
 local function sample_lead(state,flag)
  local now,v=statics:GetTimeSeconds(world),flight_velocity(flag)
  local horizontal=math.sqrt(v.X^2+v.Y^2)
  local ok,z=pcall(function() return flag.ReplicatedMovement.Location.Z end)
  if not ok or type(z)~='number' or not (math.abs(z)<1e8) then z=nil end
  if state.sampleTime and now>state.sampleTime then
   local dt=now-state.sampleTime
   local decel=(state.sampleH-horizontal)/dt
   state.decel=decel>0 and decel or nil
   local az=(v.Z-state.sampleVZ)/dt
   -- FIX(flag-landing-fallback) #1094: packet arrival time includes jitter.
   -- Depends on: paired replicated height and velocity on the same arc.
   -- Avoid dividing by a tiny height change near the apex, crossing a
   -- reversal, or carrying a bounced packet into the gravity estimate.
   if az<-50 then
    if z and state.sampleZ then
     local dz=z-state.sampleZ
     if math.abs(dz)>=5 and v.Z*state.sampleVZ>=0 then
      local g=(v.Z^2-state.sampleVZ^2)/(2*dz)
      if g<-50 and g>-5000 then state.gravity=g end
     end
    elseif az>-5000 then
     state.gravity=az
    end
   end
   local grounded=math.abs(v.Z)<GROUND_VZ and az>-50
   -- A cap read on one arc never outlives it: landing or lifting off clears it.
   if (state.grounded~=nil and grounded~=state.grounded) or (v.Z>0 and state.sampleVZ<0) then
    state.cap,state.reach,state.blocked,state.readHit=nil,nil,nil,nil
   end
   state.touchdown=grounded and (state.touchdown or (not state.grounded and state.sampleVZ<0))
   state.grounded=grounded
  end
  state.sampleZ=z
  state.sampleH,state.sampleVZ,state.sampleTime=horizontal,v.Z,now
 end
 local ZERO={X=0,Y=0,Z=0}
 local function scaled(v,k)return {X=v.X*k,Y=v.Y*k,Z=v.Z*k}end
 -- The world's gravity, read once, until two replicated samples measure the
 -- flag's own; nil when it cannot be read (then the first frames trace straight).
 local function world_gravity()
  if worldGravity==nil then
   local ok,z=pcall(function()
    signature('/Script/ValhallaUI.UILibrary:GetWorldSettings',{{'WorldContextObject','ObjectProperty',0},
     {'ReturnValue','ObjectProperty',8}})
    local library=StaticFindObject('/Script/ValhallaUI.Default__UILibrary')
    local settings=valid(library) and library:GetWorldSettings(world)
    assert(valid(settings),'no_world_settings')
    if settings.bGlobalGravitySet==true then return settings.GlobalGravityZ end
    return StaticFindObject('/Script/Engine.Default__PhysicsSettings').DefaultGravityZ
   end)
   worldGravity=ok and type(z)=='number' and z<-50 and z>-5000 and z or false
  end
  return worldGravity or nil
 end
 -- The latest time up to T at which the arc is still the margin short of a
 -- surface read earlier on this throw (a plane across the travel at the hit);
 -- nil once the server flag itself has reached it.
 local function cap_time(cap,at,v,g,T)
  local function past(t,margin)
   local p=arc_at(at,v,g,t)
   return (p.X-cap.point.X)*cap.dir.X+(p.Y-cap.point.Y)*cap.dir.Y+(p.Z-cap.point.Z)*cap.dir.Z
    >-(margin or TRACE_MARGIN_CM)
  end
  if past(0,0) then return nil end
  if not past(T) then return T end
  if past(0) then return 0 end
  local lo,hi=0,T
  for _=1,12 do
   local m=(lo+hi)/2
   if past(m) then hi=m else lo=m end
  end
  return lo
 end
 local function trace_failed(state,kind,detail)
  state.failed=state.failed+1
  if kind=='unreadable' then state.unreadable=state.unreadable+1 else state.refused=state.refused+1 end
  if traceGood>0 or traceOff then return end
  traceTries=traceTries+1
  if traceTries>=TRACE_TRIES then
   traceOff=true
   note('FLAG_RELEASE_LEAD_TRACE|unreadable|reason='..(kind=='unreadable' and 'unreadable' or 'refused')
    ..(detail and '|detail='..tostring(detail):gsub('[\r\n|]',' '):sub(1,160) or ''))
  end
 end
 -- FIX(flag-landing-fallback) T3BackEndServer#1171: never extrapolate past
 -- the last clear sweep when a blocked trace has no readable hit point.
 -- Depends on: arc_trace distinguishes a confirmed block from a refused call,
 -- and sample_lead clears the saved reach at landing, lift-off and bounce.
 local function target_lead(state,flag,at,v,speed)
  if speed<=0 then return ZERO end
  local T=state.time
  -- A slowing flag: lead no further than its stopping distance.
  local decel=state.slideDecel or state.decel
  if decel then T=math.min(T,math.sqrt(v.X^2+v.Y^2)/(2*decel)) end
  if state.slideLimit then T=math.min(T,state.slideLimit/speed) end
  T=math.min(T,LEAD_MAX_CM/speed)
  if T*speed<1 then return ZERO end
  local g=state.grounded and 0 or (state.gravity or world_gravity() or 0)
  local pc=env.controller
  -- Trace the margin past the lead too, so the cap takes hold before the
  -- picture comes within the margin of a surface, not after (no step back).
  local reach=T+TRACE_MARGIN_CM/math.max(length({X=v.X,Y=v.Y,Z=v.Z+g*T}),1)
  local swept=false
  if arc and not traceOff and valid(pc) then
   local clear,point,detail=arc.sweep(pc,at,v,g,reach,{flag,pc.Pawn})
   if clear then
    swept=true
    state.cap,state.reach,state.blocked=nil,nil,nil
    local hitV={X=v.X,Y=v.Y,Z=v.Z+g*clear}
    local hitSpeed=math.max(length(hitV),1)
    if clear<reach then
     traceGood=traceGood+1
     state.readHit=true
     state.cap={point=point,dir=scaled(hitV,1/hitSpeed)}
     local stop=math.max(0,clear-TRACE_MARGIN_CM/hitSpeed)
     if stop<T then state.capped=state.capped+1;T=stop end
    else
     state.reach={point=arc_at(at,v,g,reach),dir=scaled(hitV,1/hitSpeed)}
    end
   else
    trace_failed(state,point,detail)
    if point=='unreadable' and not state.cap then state.blocked=true end
   end
  end
  if state.blocked then
   -- The previous sweep included the margin. Stay there until the server
   -- catches up, even after the third failure turns off further sweeps.
   local stop=state.reach and cap_time(state.reach,at,v,g,T) or 0
   if stop<T then state.capped=state.capped+1;T=stop end
  elseif state.cap and not swept then
   local stop=cap_time(state.cap,at,v,g,T)
   if not stop then state.cap=nil
   elseif stop<T then state.capped=state.capped+1;T=stop end
  end
  -- Before any hit on this arc, a refused sweep gives us no floor.
  -- Keep the rise, then limit the prediction to one margin of fall time.
  -- Count time to the apex too, so a rising throw slows smoothly there.
  local blind=not swept and not state.cap and not state.blocked and not state.grounded
   and not state.readHit
  if blind and (g<0 or v.Z<0) then
   local down=math.max(0,-v.Z)
   local apex=v.Z>0 and -v.Z/g or 0
   local fall=math.sqrt(down^2+2*math.abs(g)*TRACE_MARGIN_CM)
   local stop=apex+2*TRACE_MARGIN_CM/(fall+down)
   -- Losing the service mid-flight must not yank the art back.
   local previous=state.reach and cap_time(state.reach,at,v,g,T) or 0
   stop=math.max(stop,previous)
   if stop<T then state.capped=state.capped+1;T=stop end
  end
  local lead=arc_at(ZERO,v,g,T)
  if blind then lead.Z=math.max(0,lead.Z) end
  local size=length(lead)
  return size>LEAD_MAX_CM and scaled(lead,LEAD_MAX_CM/size) or lead
 end
 -- The lead for this frame, or nil and why it ended.
 local function update_lead(state,flag,now)
  local at,v=flag:K2_GetActorLocation(),flight_velocity(flag)
  if not bounded_vector(at) then return nil,'gone' end
  local speed=length(v)
  -- The position changes only when a server update lands, so judge a step by
  -- the time since the last change, not by the frame time.
  local moved=state.at and length({X=at.X-state.at.X,Y=at.Y-state.at.Y,Z=at.Z-state.at.Z}) or 0
  -- FIX(flag-landing-fallback) #1094, T3BackEndServer#1171: the first slide
  -- sample includes time in the air. Do not grow the lead from that estimate,
  -- even when several frames or duplicate updates show the same position.
  -- Depends on: sample_lead detecting touchdown and the previous drawn offset.
  if not state.grounded then
   state.slideLimit,state.slideDecel=nil,nil
  elseif state.touchdown then
   state.touchdown=false
   local old=state.shown or ZERO
   state.slideLimit=math.max(0,math.sqrt(old.X^2+old.Y^2)-moved)
  elseif moved>0 then
   state.slideLimit,state.slideDecel=nil,nil
   -- Two positions on the slide give v0^2 - v1^2 = 2*a*distance.
   -- A packet's arrival time includes jitter and can give the wrong stop.
   local d=math.sqrt((at.X-state.at.X)^2+(at.Y-state.at.Y)^2)
   local loss=state.horizontal2-v.X^2-v.Y^2
   if d>0 and loss>0 then state.slideDecel=loss/(2*d) end
  end
  if not state.at or moved>0 then
   state.horizontal2=v.X^2+v.Y^2
   if state.at and moved>math.max(speed,state.moveSpeed)*math.max(now-state.moved,0)+RETURN_JUMP_CM then
    return nil,'returned'
   end
   state.at,state.moved,state.moveSpeed=at,now,speed
  end
  local frameTime=math.max(now-state.when,0)
  state.when=now
  local target=target_lead(state,flag,at,v,speed)
  local out,current=target,state.shown or target
  -- A turn over 60 degrees (a bounce) fades the old lead out and the new one in.
  local a,b=length(current),length(target)
  if not state.turn and a>=1 and b>=1
     and (current.X*target.X+current.Y*target.Y+current.Z*target.Z)/(a*b)<TURN_COS then
   state.turn={from=current,began=now}
  end
  if state.turn then
   local u=(now-state.turn.began)/TURN_FADE
   if u<1 then out=scaled(state.turn.from,1-u)
   elseif u<2 then out=scaled(target,u-1)
   else state.turn=nil end
  end
  -- A lead may shrink at once (a surface) but grows no faster than the flag
  -- moves plus the whole lead over a turn fade, so a new lead (say, a landed
  -- flag starting to slide) never pops and is caught up within TURN_FADE.
  if state.shown then
   local grown=length(out)
   local limit=length(state.shown)+(math.max(speed,500)+grown/TURN_FADE)*frameTime
   if grown>limit then out=scaled(out,limit/grown) end
  end
  state.shown=out
  -- The lifetime cap fades out; only the server's word snaps.
  local late=now-state.began-LEAD_MAX_TIME
  if late>=EXPIRE_FADE then return nil,'expired' end
  if late>0 then out=scaled(out,1-late/EXPIRE_FADE) end
  return out,length(out),speed<1 and b<1 and not state.turn
 end
 -- FIX(flag-release-transfer) #1113, T3BackEndServer#1539 and T3BackEndServer#1569. A catch or return can reach the HUD
 -- before owner and attachment replication. The previous holder may linger until the first loose sample.
 -- Depends on: TopPickup_Flag:GetHeldBy() reporting bReturned and Holder, and the identities at detach.
 local function transfer(release)
  local info=release.flag.GetHeldBy and release.flag:GetHeldBy()
  if not info then return end
  if info.bReturned==true then return 'returned' end
  if info.bReturned~=false then return end
  local holder=info.Holder
  if not valid(holder) then release.loose=true
  elseif release.loose or (not same(holder,release.carrier) and holder:GetAddress()~=release.holder) then
   return 'picked_up'
  end
 end
 local function transferred(release)
  -- A missing holder read leaves the ordinary owner and attachment checks in charge.
  local ok,reason=pcall(transfer,release)
  if ok then return reason end
 end
 local function smooth(id,release,delta,duration,stillNative)
  local flag,root=release.flag,release.root
  local components=flag:K2_GetComponentsByClass(meshClass)
  if type(components)~='table' or #components>12 then return false end
  if stillNative and not stillNative() then return false end
  -- FIX(flag-release-overlap) #853: only another local throw supersedes our own.
  -- Watched flags ease independently, including while the thrower's lead is active.
  -- Depends on: localThrow captured at detach and the per-flag callback identity check below.
  if release.localThrow then
   for other,prior in pairs(blends) do
    if other~=id and prior.localThrow then finish(other,'superseded') end
   end
  end
  local blend={localThrow=release.localThrow,release=release}
  blends[id]=blend
  for _,component in ipairs(components) do
   local mesh=component:get()
   if valid(mesh) and not same(mesh,root) and same(mesh:GetOwner(),flag)
     and same(mesh:GetAttachParent(),root) and mesh:GetCollisionEnabled()==0 then
    local pos=mesh:K2_GetComponentLocation()
    local home=vector(mesh.RelativeLocation)
    if bounded_vector(pos) and bounded_vector(home) then
      -- FIX(flag-release-mesh-identity) #1112, #1113. Never move art we cannot restore on pickup.
      -- Depends on: keep rejecting unnamed wrappers and owned rechecking attachment after the name read.
      local row={flag=flag,root=root,mesh=keep(mesh),home=home,last=home}
      if owned(row) and blends[id]==blend then
       if stillNative and (not stillNative(row) or blends[id]~=blend) then
        if blends[id]==blend then finish(id,'changed') end
        return false
       end
       blend[#blend+1]=row
       local target={X=pos.X+delta.X,Y=pos.Y+delta.Y,Z=pos.Z+delta.Z}
       if not place_picture(id,blend,row,target) then return false end
      end
    end
   end
  end
  if blends[id]~=blend then return false end
  if #blend==0 then blends[id]=nil;return false end
  local started=statics:GetTimeSeconds(world)
  -- Only the thrower's own art leads; other players' art eases with no lead (flag-release-watch-ease).
  local leadTime=release.localThrow and leadOK and release.ping and release.ping*LEAD_SHARE or 0
  if leadTime>0 then blend.lead={time=leadTime,began=started,when=started,maxCm=0,endCm=0,capped=0,failed=0,unreadable=0,refused=0} end
  local function frame()
   if blends[id]~=blend then return end
   local ok,stop=pcall(function()
    if not active or not valid(flag) or flag:HasAuthority() or not same(flag:GetWorld(),world)
      or not same(flag.RootComponent,root) then return 'gone' end
    -- The server's word ends the lead at once, with no blend.
    if valid(root:GetAttachParent()) then return 'reattached' end
    if valid(flag:GetOwner()) then return 'picked_up' end
    local reason=transferred(release)
    if reason then return reason end
    local now=statics:GetTimeSeconds(world)
    local t=(now-started)/duration
    if t<0 then return 'clock' end
    local lead,size,resting={X=0,Y=0,Z=0},0,true
    if blend.lead then
     local state=blend.lead
     lead,size,resting=update_lead(state,flag,now)
     if not lead then return size end
     state.startCm=state.startCm or size
     state.maxCm,state.endCm=math.max(state.maxCm,size),size
    else
     -- With no lead, a return home ends the ease at once too (the lead's own rule).
     local at=flag:K2_GetActorLocation()
     if not bounded_vector(at) then return 'gone' end
     local moved=blend.at and length({X=at.X-blend.at.X,Y=at.Y-blend.at.Y,Z=at.Z-blend.at.Z}) or 0
     if not blend.at or moved>0 then
      local speed=length(flight_velocity(flag))
      if blend.at and moved>math.max(speed,blend.speed)*math.max(now-blend.moved,0)+RETURN_JUMP_CM then
       return 'returned'
      end
      blend.at,blend.moved,blend.speed=at,now,speed
     end
    end
    if t>=1 and size<1 and resting then return blend.lead and 'rest' or 'done' end
    -- A loose flag can turn after detach. Rotate the mesh's native home with it,
    -- but ease the release displacement along its original world direction.
    local weight=t>=1 and 0 or 1-t*t*(3-2*t)
    local k=1-weight
    for _,row in ipairs(blend) do
     if not owned(row) then return 'native_pose' end
     local nextPos=row.home
     row.mesh:K2_SetRelativeLocation(nextPos,false,{},true)
     row.last=nextPos
     if weight>0 or size*k>0.01 then
      local w=row.mesh:K2_GetComponentLocation()
      if not bounded_vector(w) or not owned(row) or blends[id]~=blend then return 'native_pose' end
      local target={X=w.X+delta.X*weight+lead.X*k,Y=w.Y+delta.Y*weight+lead.Y*k,Z=w.Z+delta.Z*weight+lead.Z*k}
      if not place_picture(id,blend,row,target) then return end
     end
    end
    ExecuteInGameThreadAfterFrames(1,frame)
   end)
   -- A pickup and a new throw can replace this blend during a mesh update.
   if blends[id]~=blend then return end
   if not ok then
    finish(id,'error')
    if leadOK and blend.lead then
     leadOK=false
     report('FLAG_RELEASE_LEAD_UNAVAILABLE|'..tostring(stop):sub(1,300))
    end
   elseif stop then finish(id,stop) end
  end
  ExecuteInGameThreadAfterFrames(1,frame)
  return true
 end
 -- The carrier can be standing still while the flag flies several metres before
 -- its first packet. Only accept extra travel along the reported flight segment.
 local function watchedFlight(flag,release,age,delta)
  local v=flight_velocity(flag)
  local speed=length(v)
  if speed<1 then return end
  local along=-(v.X*delta.X+v.Y*delta.Y+v.Z*delta.Z)/speed
  if along<=0 then return end
  local travel=speed*math.min(age+(release.ping or 0),MAX_AGE)
  local t=math.min(along,travel)/speed
  if (delta.X+t*v.X)^2+(delta.Y+t*v.Y)^2+(delta.Z+t*v.Z)^2<=MARGIN_CM^2 then
   return math.min(travel+MARGIN_CM,SANITY_CM)
  end
 end
 -- #1069, T3BackEndServer#1539: a death drop has no thrower's prediction to bridge.
 -- Vital reads can disappear during detach. Require positive evidence of death.
 local function carrier_dead(pawn)
  if not valid(pawn) then return false end
  local ok,dead=pcall(function() return pawn.bInitialized==true and pawn:IsAlive()==false end)
  if ok and dead then return true end
  ok,dead=pcall(function()
   local ps=pawn.PlayerState
   return valid(ps) and ps.r_bDead==true
  end)
  return ok and dead
 end
 local function before_attach(context)
  local flag=context:get()
  if not active or not valid(flag) or flag:GetClass():GetFullName()~=flagClass
     or flag:HasAuthority() or not same(flag:GetWorld(),world) then return end
  scope()
  local id=flag:GetAddress()
  pending[id],placing[id]=nil,nil
  local root,holder=flag.RootComponent,flag.r_HeldBy
  if not valid(root) or not same(root:GetOwner(),flag) or not valid(root:GetAttachParent())
     or not valid(holder) then return end
  finish(flag:GetAddress(),'new_release')
  -- The replicated holder and the carrier mesh's owner can be different
  -- objects on the detach frame. Resolve the thrower while still attached.
  local pc=env.controller
  local carrier=root:GetAttachParent():GetOwner()
  local localThrow=valid(pc) and (same(holder,pc.Pawn) or same(holder,pc.PlayerState)
   or same(carrier,pc.Pawn))
  -- FIX(flag-local-native-placement) #1113, T3BackEndServer#1174. Keep the attached picture for both viewers.
  -- Depends on: the pre-detach hook running before native movement can place the root at the replicated target.
  local ok,carried=pcall(function()
   local p=flag:K2_GetActorLocation()
   if p and bounded_vector(p) then return vector(p) end
  end)
  local speed,velocity=0
  if valid(carrier) then speed,velocity=carrier_speed(carrier) end
  pending[id]={flag=keep(flag),root=keep(root),holder=holder:GetAddress(),carried=ok and carried or nil,
   carrier=valid(carrier) and keep(carrier) or nil,dead=carrier_dead(carrier),
   localThrow=localThrow,at=statics:GetTimeSeconds(world),
   speed=speed,velocity=velocity,ping=valid(pc) and round_trip() or nil}
 end
 local function show(id,release,delta,distance,age,allowed,back,stillNative)
  -- FIX(flag-release-watch-ease) #853: another player's throw also eases only the flag art, from where it
  -- was drawn on the carrier onto the flag, so it leaves from the carrier instead of jumping ahead. The
  -- world offset shrinks to zero while the mesh follows the moving root. The root and collision
  -- stay at the server's position. Only the thrower's own picture gets a lead.
  -- Depends on: flag-release-handoff, the attached pose, the first movement packet's
  -- velocity for delayed throws and owned frame callbacks (#833).
  local duration=ease_time(distance)
  local ok,started=false,false
  if visualOK and valid(meshClass) then
   ok,started=pcall(smooth,id,release,delta,duration,stillNative)
   if not ok and blends[id] and blends[id].release==release then finish(id,'error') end
  end
  if ok and started then
   note('FLAG_RELEASE_HANDOFF|'..fields(release,distance,age,allowed)
    ..string.format('|easeMs=%.0f%s|mode=%s',duration*1000,
     back and string.format('|nativeBackCmPerS=%.1f',back) or '',release.localThrow and 'blend' or 'watch'))
  else
   skipped('no_visual',release,distance,age,allowed,not back)
  end
 end
 -- FIX(flag-backward-handoff) #1165: a lost 20 Hz sample adds relative travel when a fast carrier
 -- throws straight back. Only native placement can qualify. Never grant extra actor movement.
 -- Depends on: the retained carrier velocity and position, measured RTT and the same loose movement sample.
 local SAMPLE=0.05
 -- The two signs of sin(180 +/- 5 degrees) can round to different sides of the same slope.
 local MAX_SLOPE=math.tan(math.rad(5))+1e-12
 local function backward(release,age,delta)
  local c=release.velocity
  -- The evidence rounds to whole milliseconds. Never qualify a reported age of 50 ms.
  if not c or not release.carried or release.dead or not release.ping or age>=SAMPLE-.0005 then return end
  local speed=math.sqrt(c.X^2+c.Y^2)
  if speed<1 then return end
  local x,y=c.X/speed,c.Y/speed
  local v=flight_velocity(release.flag)
  local along=x*v.X+y*v.Y
  local back=speed-along
  -- The flag still travels forward, but loses speed along the carrier's horizontal axis.
  -- Require a reverse impulse within five degrees and the carried picture ahead on that axis.
  if along<=0 or back<=0 or math.abs(x*v.Y-y*v.X)>back*MAX_SLOPE
     or x*delta.X+y*delta.Y<=0 or (x*delta.Y-y*delta.X)^2+delta.Z^2>MARGIN_CM^2 then return end
  -- A late sample can also include carrier travel beyond the measured round trip.
  -- Count at most one interval of that travel, only on a level line with a clear
  -- speed loss larger than the five-degree lateral allowance. Never infer extra ping.
  local ahead=x*delta.X+y*delta.Y
  local level=release.ping>=SAMPLE and back>speed*MAX_SLOPE and math.abs(c.Z)<=speed*MAX_SLOPE
     and math.abs(v.Z-c.Z)<=back*MAX_SLOPE
     and (x*delta.Y-y*delta.X)^2+delta.Z^2<=(ahead*MAX_SLOPE)^2
  return back,v,level and speed or 0
 end
 local function unchanged(a,b)
  return a and a.X==b.X and a.Y==b.Y and a.Z==b.Z
 end
 local function native_only(id,release,delta,distance,age,allowed,to,placed)
  local ok,back,v,carry=pcall(backward,release,age,delta)
  if not ok or not back then return false end
  local function bound(rate)
   return math.min(SANITY_CM,allowed+math.min(MARGIN_CM,rate*(SAMPLE-age)))
  end
  local cap=bound(back)
  if distance>cap and carry>0 then cap=bound(back+carry) end
  if distance>cap then return false end
  local flag,root=release.flag,release.root
  local target,source=vector(to),vector(flag.ReplicatedMovement.Location)
  local function sameSample(row)
   if not active or not valid(flag) or flag:HasAuthority() or not same(flag:GetWorld(),world)
      or not same(flag.RootComponent,root) or not same(root:GetOwner(),flag)
      or not valid(release.carrier) or carrier_dead(release.carrier) or not valid(env.controller)
      or same(env.controller.Pawn,release.carrier)~=release.localThrow then return false end
   local ok,reason=pcall(transfer,release)
   if not ok or reason or valid(root:GetAttachParent()) or valid(flag:GetOwner()) then return false end
   -- Recheck the release after the native owner calls, before moving any picture.
   local now=statics:GetTimeSeconds(world)-release.at
   if now<age or now>=SAMPLE or not valid(release.carrier) or carrier_dead(release.carrier) then return false end
   if row and not owned(row) then return false end
   local holder=flag.r_HeldBy
   if valid(holder) and holder:GetAddress()~=release.holder and not same(holder,release.carrier) then return false end
   return same(flag.RootComponent,root) and same(env.controller.Pawn,release.carrier)==release.localThrow
      and unchanged(flag.ReplicatedMovement.Location,source) and unchanged(flag.ReplicatedMovement.LinearVelocity,v)
  end
  local function stillNative(row)
   if placing[id]~=release or not valid(flag) then return false end
   local p=flag:K2_GetActorLocation()
   return bounded_vector(p) and (p.X-target.X)^2+(p.Y-target.Y)^2+(p.Z-target.Z)^2<1
      and sameSample(row) and active and not pending[id] and placing[id]==release
  end
  local function tryNative()
   -- The logged age and allowance describe the original movement notification.
   if stillNative() then show(id,release,delta,distance,age,cap,back,stillNative)
   else skipped('too_far',release,distance,age,allowed) end
  end
  if placed then return pcall(tryNative) end
  -- Movement can notify before native placement. Wait one frame only if still at the hands.
  local p=release.carried
  if (p.X-to.X-delta.X)^2+(p.Y-to.Y-delta.Y)^2+(p.Z-to.Z-delta.Z)^2>=1 then return false end
  if placing[id]~=release or pending[id] then return true end
  release.waiting=sameSample
  pending[id]=release
  local ok=pcall(ExecuteInGameThreadAfterFrames,1,function()
   if pending[id]~=release then return end
   pending[id]=nil
   placing[id]=release
   pcall(tryNative)
   if placing[id]==release then placing[id]=nil end
  end)
  if not ok and pending[id]==release then pending[id]=nil end
  return ok
 end
 local function place(id,flag,release,age,maxAge)
  local location=flag.ReplicatedMovement.Location
  if not bounded_vector(location) then return end
  local source=vector(location)
  local to=statics:RebaseZeroOriginOntoLocal(flag,vector(source))
  if not bounded_vector(to) then return end
  local from=flag:K2_GetActorLocation()
  if placing[id]~=release or not active or not bounded_vector(from) then return end
  -- A movement notification may already have placed the root. In that case
  -- bridge from the last attached picture without touching the actor again.
  local placed=(to.X-from.X)^2+(to.Y-from.Y)^2+(to.Z-from.Z)^2<1
  if placed and release.carried then from=release.carried end
  local delta={X=from.X-to.X,Y=from.Y-to.Y,Z=from.Z-to.Z}
  local distance=length(delta)
  local allowed=limits(release,age)
  if distance>SANITY_CM then skipped('teleport',release,distance,age,allowed);return end
  if distance<1 then skipped('no_offset',release,distance,age,allowed);return end
  if age>maxAge or distance>allowed then
   local flight=not release.localThrow and watchedFlight(flag,release,age,delta)
   if not flight and native_only(id,release,delta,distance,age,allowed,to,placed) then return end
   if not flight then skipped(age>maxAge and 'too_old' or 'too_far',release,distance,age,allowed);return end
   allowed=flight
  end
  -- Recheck after native reads, before seeding even a death drop. A catch
  -- during component discovery must also stop the first picture write.
  local function loose(row)
   local root=release.root
   if placing[id]~=release or not active or not same(flag,release.flag) or flag:HasAuthority()
      or not same(flag:GetWorld(),world) or not same(flag.RootComponent,root) or not same(root:GetOwner(),flag)
      or valid(flag:GetOwner()) or valid(root:GetAttachParent()) or transferred(release) then return false end
   if row and not owned(row) then return false end
   local holder=flag.r_HeldBy
   if valid(holder) and holder:GetAddress()~=release.holder and not same(holder,release.carrier) then return false end
   return same(flag.RootComponent,root) and unchanged(flag.ReplicatedMovement.Location,source)
      and active and placing[id]==release
  end
  local ok,current=pcall(loose)
  if not ok or not current then return end
  if not placed and not flag:K2_SetActorLocation({X=to.X,Y=to.Y,Z=to.Z},false,{},true) then
   skipped('seed_refused',release,distance,age,allowed);return
  end
  if release.dead then skipped('carrier_dead',release,distance,age,allowed,not placed);return end
  show(id,release,delta,distance,age,allowed,nil,loose)
 end
 local function on_movement(context)
  local flag=context:get()
  if not active or not valid(flag) then return end
  local id=flag:GetAddress()
  if placing[id] then placing[id]=nil end
  local event=standEvents[id]
  if event then pcall(event,id) end
  local blend=blends[id]
  if blend and same(flag,blend.release.flag) then
   local reason=transferred(blend.release)
   if reason then finish(id,reason)
   elseif blend.lead then sample_lead(blend.lead,flag) end
  end
  local release=pending[id]
  if not release then return end
  if release.waiting then
   -- Repeated notification of this sample can carry native placement. A new sample cancels the retry.
   local ok,unchangedSample=pcall(release.waiting)
   if (not ok or not unchangedSample) and pending[id]==release then pending[id]=nil end
   return
  end
  local age=statics:GetTimeSeconds(world)-release.at
  local _,maxAge=limits(release,0)
  if age<0 or flag:HasAuthority() or not same(flag:GetWorld(),world)
     or not same(flag,release.flag) or not same(flag.RootComponent,release.root) then pending[id]=nil;return end
  if age>MAX_AGE or (release.localThrow and age>maxAge) then pending[id]=nil;skipped('too_old',release,nil,age);return end
  release.dead=release.dead or carrier_dead(release.carrier)
  if valid(release.root:GetAttachParent()) then pending[id]=nil;skipped('reattached',release,nil,age);return end
  local reason=transferred(release)
  if reason then pending[id]=nil;skipped(reason,release,nil,age);return end
  local owner=flag:GetOwner()
  if valid(owner) then
   -- Owner and attachment notifications can land in separate packets.
   if owner:GetAddress()~=release.holder then pending[id]=nil;skipped('picked_up',release,nil,age) end
   return
  end
  if pending[id]~=release then return end
  pending[id]=nil
  placing[id]=release
  local ok,why=pcall(place,id,flag,release,age,maxAge)
  -- A read from a replaced throw cannot turn off the new throw or the other flag.
  if placing[id]~=release then return end
  placing[id]=nil
  if not ok then error(why,0) end
 end
 local function guarded(fn)
  return function(...)
   local ok,why=pcall(fn,...)
   if not ok and active then
    active=false;pending,placing={},{}
    report('FLAG_RELEASE_HANDOFF_UNAVAILABLE|'..tostring(why))
   end
  end
 end
 local function after_attach(context)
  local flag=context:get()
  if not active or not valid(flag) then return end
  local id=flag:GetAddress()
  if placing[id] then placing[id]=nil end
  local event=standEvents[id]
  if event then pcall(event,id) end
  if blends[id] and valid(flag.RootComponent) and valid(flag.RootComponent:GetAttachParent()) then finish(id,'reattached') end
 end
 local pre,post=RegisterHook(attach,guarded(before_attach),guarded(after_attach))
 local ok,mp,mq=pcall(RegisterHook,move,function()end,guarded(on_movement))
 if not ok then UnregisterHook(attach,pre,post);error(mp) end
 return {retire=function()
  active=false;pending,placing={},{}
  for id in pairs(blends) do finish(id,'retired') end
  local detach=pcall(UnregisterHook,attach,pre,post)
  local movement=pcall(UnregisterHook,move,mp,mq)
  return detach and movement
 end}
end
