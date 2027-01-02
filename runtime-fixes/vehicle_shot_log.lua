-- FIX(vehicle-shot-log) T3BackEndServer#1535 #1645: on a Starter on the test channel only, one line for each of this
-- player's own shots that stops on a vehicle's hull, near one, or after its line crossed one, as this game saw it. It
-- carries what the host's VEHICLE_SHOT line carries for the same shot: the hull id, the distance, the weapon (the
-- projectile's class), the projectile's collision channel and the hull box's answer to that channel (0 ignore, 1
-- overlap, 2 block). Read only: nothing is sent, moved or changed. No player names.
-- Depends on: client.lua passing testLogging on as env.test_logging; vehicle_client.lua loading this only then;
-- ValProjectile:OnProjectileStopped running in this game for the player's own shots; the station's rows carrying the
-- hull boxes (r.hull.boxes) built by vehicle_spawn.lua's bind_replica; client.lua's env.shot_stops (test-hit-counts)
-- handing it each OnProjectileStopped from the one registration it shares with the hit counts.
-- FIX(test-lines-null-reads) T3BackEndServer#1656 [MUST STAY ACTIVE]: nothing here reads from a projectile, its
-- collision part, a box, a hit part or its owner, the controller or a vehicle pawn before valid() on exactly that
-- object: a read on a null engine object ends the game, pcall or not (2027.01.02.001 crashed on joining).
-- Depends on: env.valid asking the engine (IsValid) without reading the object's fields.
return function(env,view)
 local valid,report=env.valid,env.report
 local LINES,NEAR=400,400
 local lines,closed=0,false
 local function finite(v) return type(v)=='number' and v==v and v~=math.huge and v~=-math.huge end
 local function point(v) return v~=nil and finite(v.X) and finite(v.Y) and finite(v.Z) end
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function rows()
  local list={}
  pcall(view.eachReplica,function(r) list[#list+1]=r end)
  local ok,own=pcall(function() return view.driverRow and view.driverRow(env.pc) end)
  if ok and own then list[#list+1]=own end
  return list
 end
 local function boxes(r)
  return r and r.hull and r.hull.boxes or {}
 end
 local function at(component)
  if not valid(component) then return end -- test-lines-null-reads
  local ok,p=pcall(function() return component:K2_GetComponentLocation() end)
  if ok and point(p) then return p end
 end
 local function nearest(list,p)
  local best,distance
  for _,r in ipairs(list) do
   for _,box in ipairs(boxes(r)) do
    local c=at(box.component)
    if c then
     local d=math.sqrt((c.X-p.X)^2+(c.Y-p.Y)^2+(c.Z-p.Z)^2)
     if not distance or d<distance then best,distance=r,d end
    end
   end
  end
  return best,distance
 end
 local function crossed(list,from,to)
  local dx,dy,dz=to.X-from.X,to.Y-from.Y,to.Z-from.Z
  local n2=dx*dx+dy*dy+dz*dz
  if not (finite(n2) and n2>=1) then return end
  local best,along
  for _,r in ipairs(list) do
   for _,box in ipairs(boxes(r)) do
    local c,e=at(box.component),box.extent
    if c and point(e) then
     local k=math.max(0,math.min(1,((c.X-from.X)*dx+(c.Y-from.Y)*dy+(c.Z-from.Z)*dz)/n2))
     local gap=math.sqrt((from.X+dx*k-c.X)^2+(from.Y+dy*k-c.Y)^2+(from.Z+dz*k-c.Z)^2)
     if k<1 and gap<=math.sqrt(e.X^2+e.Y^2+e.Z^2) and (not along or k<along) then best,along=r,k end
    end
   end
  end
  if best then return best,along*math.sqrt(n2) end
 end
 local function facts(projectile,r)
  local weapon,channel,answer,sees,shotAnswer,shotSees='?','?','?','?','-','-'
  pcall(function() weapon=projectile:GetClass():GetFName():ToString() end)
  local part
  pcall(function()
   part=projectile:GetCollisionComp()
   if not valid(part) then part=nil;return end -- test-lines-null-reads
   local c=part:GetCollisionObjectType()
   if finite(c) then channel=c end
  end)
  local box=boxes(r)[1]
  if finite(channel) and box and valid(box.component) then
   pcall(function() answer=box.component:GetCollisionResponseToChannel(channel) end)
   -- The shot's own answer to the box's channel: the engine stops it only when both sides block (backend #1645).
   pcall(function() sees=part:GetCollisionResponseToChannel(box.component:GetCollisionObjectType()) end)
   -- FIX(vehicle-shot-box) T3BackEndServer#1645: the same both ways for the shot box built with it ('-': none).
   -- Depends on: vehicle_spawn.lua keeping the shot box as box.shot on the same record.boxes entry.
   local shot=box.shot
   if shot~=nil and valid(shot) then
    shotAnswer,shotSees='?','?'
    pcall(function() shotAnswer=shot:GetCollisionResponseToChannel(channel) end)
    pcall(function() shotSees=part:GetCollisionResponseToChannel(shot:GetCollisionObjectType()) end)
   end
  end
  return ('weapon=%s|ch=%s|box=%s|sees=%s|shot=%s|shot_sees=%s'):format(tostring(weapon),tostring(channel),
   tostring(answer),tostring(sees),tostring(shotAnswer),tostring(shotSees))
 end
 local function line(kind,r,distance,projectile,predicted)
  lines=lines+1
  pcall(report,('VEHICLE_SHOT_SEEN|%s|%s|%s|%s|%s|%s'):format(kind,r and r.id or '-',r and r.role or '-',
   finite(distance) and ('%.1f'):format(distance) or '-',predicted and 'predicted' or 'replicated',facts(projectile,r)))
 end
 -- FIX(vehicle-shot-seen-skip) T3BackEndServer#1645: and why a stop gave no line, once per reason a match and at most
 -- SKIPS: not this player's shot (the shooter's and this player's pawn's classes, once per pair), no point, no
 -- vehicle listed, or none hit, crossed or near (the nearest box's distance). Classes only, no names.
 -- Depends on: stopped() below naming each way out; valid() before every read (test-lines-null-reads).
 local SKIPS,skipped,skipSaid=8,0,{}
 local function skip(key,line)
  if skipSaid[key] or skipped>=SKIPS then return end
  skipSaid[key]=true
  skipped=skipped+1
  pcall(report,'VEHICLE_SHOT_SEEN_SKIP|'..line)
 end
 local function className(o)
  if not valid(o) then return 'none' end -- test-lines-null-reads
  local ok,name=pcall(function() return o:GetClass():GetFName():ToString() end)
  return ok and tostring(name) or '?'
 end
 local function own(projectile)
  local shooter=projectile.Instigator
  local pc=env.pc
  if valid(pc) and same(shooter,pc.Pawn) then return true end -- test-lines-null-reads
  local ok,r=pcall(function() return view.driverRow and view.driverRow(env.pc) end)
  return ok and r and same(shooter,r.pawn)
 end
 local function stopped(context,hit)
  if closed or lines>=LINES then return end
  local projectile=context:get()
  if not valid(projectile) then return end
  if not own(projectile) then
   local pc=env.pc
   local pair=('shooter=%s|pawn=%s'):format(className(projectile.Instigator),className(valid(pc) and pc.Pawn or nil))
   return skip('own|'..pair,'not_own|'..pair)
  end
  local s=hit:get()
  local p=s and (point(s.ImpactPoint) and s.ImpactPoint or s.Location)
  if not point(p) then return skip('point','no_point') end
  local list=rows()
  if #list==0 then return skip('rows','no_vehicle') end
  local predicted=projectile.bIsClientProjectile==true
  local component=s.Component and s.Component:Get()
  local actor=valid(component) and component:GetOwner()
  for _,r in ipairs(list) do
   if actor and same(actor,r.pawn) then
    local _,d=nearest({r},p)
    return line('direct',r,d,projectile,predicted)
   end
  end
  -- The line from where the shooter stands now to where the shot stopped: a log line, not a hit.
  local from
  local shooter=projectile.Instigator
  if valid(shooter) then
   local ok,origin=pcall(function() return shooter:K2_GetActorLocation() end)
   if ok and point(origin) then from=origin end
  end
  if from then
   local r,along=crossed(list,from,p)
   if r then return line('through',r,along,projectile,predicted) end
  end
  local r,d=nearest(list,p)
  if r and d<=NEAR then return line('near',r,d,projectile,predicted) end
  skip('near','not_near|nearest='..(finite(d) and ('%.1f'):format(d) or '-')..'|from='..(from and 'shooter' or '-'))
 end
 -- FIX(test-hit-counts) T3BackEndServer#1512: no hook of its own; the one shared registration hands each stop here.
 -- Depends on: client.lua's env.shot_stops (testEvents.on_stop), given only on the test channel.
 local off=env.shot_stops(function(context,hit)
  local ok,why=pcall(stopped,context,hit)
  if not ok and lines<LINES then lines=LINES;pcall(report,'VEHICLE_SHOT_SEEN_ERROR|'..tostring(why):sub(1,160)) end
 end)
 -- FIX(vehicle-ride-lines) T3BackEndServer#1651: on the test channel only, the local player's ride as timed lines
 -- (client.lua's report prints each to the UE4SS log with its time), so a frame-time recording can be lined up with
 -- sitting still and driving: VEHICLE_RIDE|board|exit|still|moving|<role>|<driver or passenger>|<id>. Still: under
 -- STILL cm/s for STILL_S s; moving: over it again. Read at most every ROUND s, at most RIDE_LINES a run, no names.
 -- Depends on: vehicle_client.lua's tick handing the local row (driver or passenger) and the time on the test channel.
 local ROUND,STILL,STILL_S,RIDE_LINES=.5,100,2,400
 local ride={lines=0,at=-math.huge}
 local function riding(row,passenger,now)
  if closed or ride.lines>=RIDE_LINES or (now>=ride.at and now<ride.at+ROUND) then return end
  ride.at=now
  local key=row and ('%s|%s|%s'):format(tostring(row.role),passenger and 'passenger' or 'driver',tostring(row.id)) or nil
  local say
  if key~=ride.key then
   say=key and 'board|'..key or 'exit|'..ride.key
   ride.key,ride.still,ride.since=key,false,now
  elseif key then
   if not valid(row.pawn) then return end -- test-lines-null-reads
   local ok,v=pcall(function() return row.pawn:GetVelocity() end)
   if not (ok and point(v)) then return end
   if v.X*v.X+v.Y*v.Y+v.Z*v.Z>=STILL*STILL then ride.since=now end
   local still=now-ride.since>=STILL_S
   if still~=ride.still then ride.still=still;say=(still and 'still|' or 'moving|')..key end
  end
  if say then ride.lines=ride.lines+1;pcall(report,'VEHICLE_RIDE|'..say) end
 end
 return {ride=riding,close=function()
  if closed then return end
  closed=true
  pcall(off)
 end}
end
