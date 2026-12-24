-- TA-VEH hover (#879 backend, #258 Starter). Only for opted-in paired matches.
-- Clearances and speeds use physical units. Scale only the model-relative support points.
-- Support probes are paired at the front, middle and rear of each visual hull.
-- Their points are the measured lower envelope in pilot-forward coordinates.
local profiles={
 assault_tank={clearance=130,speed=2415,boost=3450,turn=58,accel=1955,
               rails={{-363,345,2},{-21,303,1},{349,150,18}}},
 grav_cycle={clearance=95,speed=3910,boost=5865,turn=106,accel=3795,
             rails={{-109,18,23},{15,24,25},{96,6,7}}}
}
-- FIX(vehicle-uphill-drive) #1037: what a hull can drive up. The host and the Starter use the same numbers.
-- TA's own numbers, Parting Gifts 2016 (TribesGame.u, TribesAscend.exe):
--   push, gravity  m/s2. Only their ratio counts here: it gives the steepest face and the lost speed uphill, on top of
--                  this vehicle's own push (accel). Grav Cycle: force 1100 over mass 18.17, 1040 units/s2 of gravity.
--                  A unit is 1.92 cm; the physics engine's metre is 50 of them, so .96 m.
--   level          the push stays level however steep the face is; otherwise it goes along the face.
--   walkable       a face with a lower normal Z than this gets no push uphill at all (TA: WalkableFloorZ).
-- Another game's or preset's numbers go in through the factory's last argument.
-- Depends on: vehicle_ground.lua's floor and sweep giving the surface's normal; vehicle_driver.lua handing face() to
-- vehicle_motion.lua's contact().
local uphill={
 grav_cycle={level=true,push=1100/18.17*.96,gravity=1040*.0192},
 assault_tank={walkable=.7}
}
-- FIX(vehicle-attitude) #1037: how the driver tilts a hull in the air. One law for every game, only the numbers differ:
--   turn = (force*stick - damping*spin - level*sin(pitch))/inertia   radians and seconds; stick -1 nose down, 1 nose up
--   control  what moves the stick: 'throttle' (forward is nose down), 'mouse', or nothing.
--   range    degrees the hull may lean before it is pulled back; nothing where levelling alone limits it.
--   mouse    how far the mouse moves the stick from the middle to its end, in radians. Tribes 2's is .785 for every
--            vehicle: its scripts misspell maxSteeringAngle, so their own value (.5 for the Beowulf) never took effect.
--   ground   how much of the stick stays near the ground, against what lines the hull up with it (sine of the angle).
-- TA (TribesAscend.exe 0xdb1c50, 0xdf0250): torque 18 against damping .1 per rad/s x 1000, so 10.3 degrees per second at
-- most; it holds its angle within 25 degrees. The inertia is computed from its collision boxes and only says how soon
-- that rate is reached. The Beowulf has no tilt control and holds its angle within 5 degrees.
-- Another game's or preset's numbers go in through the factory's last argument.
-- Depends on: vehicle_driver.lua sending the stick as the roll of the control rotation; vehicle_pose.lua reading it there
-- and working out the attitude itself with this law.
local attitude={
 grav_cycle={control='throttle',force=18,damping=100,level=0,inertia=10.76,range=25},
 assault_tank={range=5}
}
local FALL=980 -- cm/s2, what this drive falls with
local function clamp(v,n) return math.max(-n,math.min(n,v)) end
-- FIX(vehicle-full-drive) #1037: the drive with the original game's own forces, for a lobby that sets the vehicle
-- handling to 'full'. Anything else, or a host without the setting, keeps the drive above ('simple').
-- The numbers are TA's (Parting Gifts 2016, TribesGame.u), in its units: 1 unit is 1.92 cm. The law is
-- TribesAscend.exe's:
--   push      thrust, or opposing_thrust against the way the hull goes, over mass; always level (0xdb1c50)
--   drag      long_damping along the hull, less with more throttle; side_damping across it; idle_damping both ways
--             with no throttle (0xd48b70), the only one on an empty hull
--   limiter   takes min(limiter_most,(speed/(limiter*air_speed))^2) of the force against the way the hull goes. In the
--             air it ignores climb and fall (0xd4df30)
--   cap       max_speed is a hard limit, times dive_multiplier while the hull falls. Whatever is above it is gone in the
--             same physics step: nothing eases it (0x9d9c1f to 0x9d9d34; 0xd9b0b0 for the fall)
--   boost     multiplies air_speed and max_speed, never the force. It takes boost_use energy per second, needs forward
--             throttle and boost_minimum percent of energy_pool to start, and stops at 0. Energy comes back only without
--             boost (TrVehicle.ToggleBoosters, ConsumeBoostPowerPool, CanActivateBoosters, ShouldRechargePowerPool)
--   boost_fade  seconds in which the higher limits go when boost ends. TA has none: 0, so the speed drops at once.
-- vehicle_rules replaces any number, as <role>_<name>.
-- Depends on: env.vehicle_rules holding the same values on the host and the Starter; vehicle_driver.lua and
-- vehicle_coast.lua calling hold() last; vehicle_driver.lua sending signal() as the roll of the control rotation.
local full={
 grav_cycle={mass=18.17,thrust=1100,reverse_thrust=100,opposing_thrust=1100,
             long_damping=.15,side_damping=.4,idle_damping=.3,gravity=1040,gravity_scale=1,
             air_speed=2750,max_speed=2750,limiter=1.03,limiter_most=2,dive_multiplier=1.2,
             boost_multiplier=2,energy_pool=100,boost_use=20,energy_recharge=15,boost_minimum=15,boost_fade=0}
}
-- FIX(vehicle-view-steering) #1037: in the original the hull turns toward where the driver looks; A and D don't turn it.
-- TA's law (TribesAscend.exe 0xdb1c50) and numbers (TribesGame.u):
--   turn = (min(limit, gain*angle/pi) - 1000*damping*spin)/inertia   angle: from the hull to the view, radians and seconds
-- The inertia is computed from its collision boxes, so it is an estimate. It only says how soon the hull follows.
-- vehicle_rules replaces any number as <role>_turn_<name>. Without <role>_turn_control 'view', A and D turn the hull.
-- Depends on: env.vehicle_rules holding the same values on the host and the Starter; vehicle_controls.lua turning the
-- wheel; vehicle_host.lua taking turn below as the hull's fastest turn.
local steering={
 grav_cycle={gain=7000,limit=2000,damping=.4,inertia=11.1}
}
local function steeringOf(role,rules)
 local base=steering[role]
 if not base or not rules or rules.handling~='full' or rules[role..'_turn_control']~='view' then return end
 local n={}
 for k,v in pairs(base) do n[k]=tonumber(rules[role..'_turn_'..k]) or v end
 local drag=1000*n.damping
 local S={rate=math.deg(n.limit/drag)} -- degrees per second at most
 function S.wheel(heading)
  local w={heading=heading,look=heading}
  local spin=0
  local function wrap(a) return (a+180)%360-180 end
  -- moved: how far the view turned, in degrees. In short steps, so every frame rate gets the same turn.
  function w.step(moved,dt)
   w.look=wrap(w.look+moved)
   local steps=math.ceil(dt/.005)
   for _=1,steps do
    local h=dt/steps
    local want=clamp(n.gain*math.rad(wrap(w.look-w.heading))/math.pi,n.limit)/drag
    spin=want+(spin-want)*math.exp(-drag/n.inertia*h)
    w.heading=wrap(w.heading+math.deg(spin)*h)
   end
   return w.heading
  end
  -- The hull couldn't turn: it stays at this heading, and the view goes on.
  function w.keep(at) w.heading,spin=at,0 end
  return w
 end
 return S
end
local UNIT=1.92 -- cm in a unit
local METRE=50  -- units in the physics engine's metre: force and damping over mass count in those
local UNHEARD=1.5 -- seconds
local BOOST=4   -- degrees of roll that say boost is on, on top of the stick's one
local function driveOf(role,rules)
 local base=full[role]
 if not base or not rules or rules.handling~='full' then return end
 local n={}
 for k,v in pairs(base) do n[k]=tonumber(rules[role..'_'..k]) or v end
 local push,back,against=n.thrust/n.mass*METRE*UNIT,n.reverse_thrust/n.mass*METRE*UNIT,n.opposing_thrust/n.mass*METRE*UNIT
 against=math.max(against,push)
 local long,side,idle=n.long_damping/n.mass*METRE,n.side_damping/n.mass*METRE,n.idle_damping/n.mass*METRE
 local limit,top=n.air_speed*n.limiter*UNIT,n.max_speed*UNIT
 local D={push=push,against=against,side=side,limit=limit,top=top,gravity=n.gravity*n.gravity_scale*UNIT,numbers=n}
 -- The part of the force the limiter takes at this speed. m: what boost does to the limits now, 1 without.
 local function taken(speed,m) return math.min(n.limiter_most,(speed/(limit*m))^2) end
 D.taken=taken
 -- The acceleration of everything but gravity. c,s: the heading. touching: the hull hovers or lies on something.
 function D.force(v,c,s,thrust,m,touching,empty)
  if empty then return -idle*v.X,-idle*v.Y,0 end
  local along,across=v.X*c+v.Y*s,v.Y*c-v.X*s
  local f=thrust*(thrust*along<0 and against or thrust>0 and push or back)-(1-math.abs(thrust))*long*along
  local g=-side*across
  local x,y=f*c-g*s,f*s+g*c
  if thrust==0 then x,y=x-idle*v.X,y-idle*v.Y end
  local z=touching and v.Z or 0
  local speed=math.sqrt(v.X^2+v.Y^2+z^2)
  if speed<1e-3 then return x,y,0 end
  local k=taken(speed,m)*math.sqrt(x^2+y^2)/speed
  return x-v.X*k,y-v.Y*k,-z*k
 end
 -- still: how fast it may sink and not count as falling. Level ground is never still to the last digit, so the drive
 -- needs a little fall.
 function D.cap(v,m,still) return top*m*(v.Z<-(still or 0) and n.dive_multiplier or 1) end
 -- The last word on a frame's acceleration: what is above the cap is gone at once.
 function D.hold(a,v,dt,m)
  local x,y,z=v.X+a.X*dt,v.Y+a.Y*dt,v.Z+a.Z*dt
  local speed,most=math.sqrt(x^2+y^2+z^2),D.cap({Z=z},m or 1,5)
  if speed<=most then return a end
  local k=most/speed
  return {X=(x*k-v.X)/dt,Y=(y*k-v.Y)/dt,Z=(z*k-v.Z)/dt}
 end
 -- How fast the push takes a hull up a face it goes up at this speed; one that slides back is slowed by the limiter.
 -- flat and up: the parts of the face's slope.
 function D.climb(flat,up,speed,m) return push*flat-D.gravity*up-(speed<0 and -push or push)*taken(speed,m) end
 -- The stick and the boost travel together as the roll of the control rotation.
 function D.signal(stick,on) return stick+(on and BOOST or 0) end
 function D.read(roll)
  local on=roll==roll and roll>BOOST/2 and roll<BOOST*2
  return on and roll-BOOST or roll,on
 end
 -- One vehicle's energy, as the Starter counts it. The host has its own count and sends it (told()), as TA's
 -- SyncClientCurrentPowerPool does.
 function D.pool()
  local M={energy=n.energy_pool,on=false,m=1}
  local minimum=n.energy_pool*n.boost_minimum/100
  local off,held,refused=nil,false,false
  local time,since=0,nil -- since: boost is on from here, and the host hasn't said that it sees it
  local past,turns={},{}
  -- What is left of the boost's higher limits, this long after it ended.
  local function rest(seconds)
   if M.on then return 1 end
   return off and seconds<n.boost_fade and 1-seconds/n.boost_fade or 0
  end
  local function count(part,seconds)
   M.energy=math.min(n.energy_pool,M.energy+(part>0 and -n.boost_use*part or n.energy_recharge)*seconds)
  end
  local function turn(on,now)
   if M.on and not on then off=now end
   if M.on~=on then turns[#turns+1]={on=on,time=now,energy=M.energy};since=on and now or nil end
   M.on=on
  end
  -- key: the boost key is down. forward: the throttle is. A press with too little energy starts nothing until the key
  -- is let go; boost that ran out starts again by itself. Boost the host has said nothing about for UNHEARD seconds
  -- ends too, until the next press: the host holds the hull to the limits without it.
  function M.step(key,forward,now,dt)
   time=now
   if since and now-since>UNHEARD then refused,M.unheard=true,true;turn(false,now) end
   if not key then refused=false
   elseif not held then refused=not M.on and M.energy<minimum end
   held=key
   local want=key and forward and not refused
   if M.on and not want then turn(false,now)
   elseif want and not M.on and M.known and M.energy>=minimum then turn(true,now) end
   count(M.on and 1 or rest(now-(off or now)),dt)
   if M.on and M.energy<=0 then M.energy=0;turn(false,now) end
   M.m=1+(n.boost_multiplier-1)*rest(now-(off or now))
   past[#past+1]={time=now,energy=M.energy}
   while past[1] and now-past[1].time>1.5 do table.remove(past,1) end
   while turns[1] and now-turns[1].time>1.5 do table.remove(turns,1) end
   return M.on,M.m
  end
  -- The host's count is as old as the connection is slow. on: it has just seen boost start (true) or end (false), and
  -- that is compared with this count at the same moment. 'still': it goes on seeing it. 'no': it was told of boost but
  -- its count has too little to start one, so boost ends here and its count is taken over. Otherwise only what no count
  -- of the last moments explains is taken over.
  function M.told(energy,on)
   if on==true or on=='still' then since=nil end
   if on=='no' then
    turn(false,time)
    M.energy,M.known=math.min(n.energy_pool,energy),true
    past,turns={},{}
    return
   end
   if type(on)=='boolean' and M.known then
    local best
    for i,t in ipairs(turns) do
     if t.on==on and (not best or math.abs(energy-t.energy)<math.abs(energy-turns[best].energy)) then best=i end
    end
    if best then
     local by=energy-turns[best].energy
     for _=1,best do table.remove(turns,1) end
     for _,list in ipairs({turns,past}) do for _,p in ipairs(list) do p.energy=p.energy+by end end
     M.energy=math.min(n.energy_pool,M.energy+by)
    end
    return
   end
   local low,high=math.huge,-math.huge
   for _,p in ipairs(past) do low,high=math.min(low,p.energy),math.max(high,p.energy) end
   local by=(not M.known or #past==0) and energy-M.energy or energy<low-1 and energy-low or energy>high+1 and energy-high or 0
   M.known=true
   if by==0 then return end
   -- Below nothing too: then it waits longer, as the host does.
   M.energy=math.min(n.energy_pool,M.energy+by)
   past={}
  end
  return M
 end
 return D
end

local function support(p,floor,pawn,x,y,z,yaw,time)
 local a=math.rad(yaw)
 local c,s=math.cos(a),math.sin(a)
 local hits,heights,slopes={}, {}, {}
 local nx,ny,nz=0,0,0
 for i,r in ipairs(p.rails) do
  local f,b=r[1],r[2]
  local sum,count,prev=0,0,nil
  for _,side in ipairs({-b,b}) do
   local h,_,n=floor(pawn,x+c*f-s*side,y+s*f+c*side,z+160,z-900)
   if h then
    if n then nx,ny,nz=nx+n.X,ny+n.Y,nz+n.Z end
    sum,count=sum+h,count+1
    hits[#hits+1]={f,side,h-r[3]}
    if prev then slopes[#slopes+1]=(h-prev)/(2*b) end
    prev=h
   end
  end
  if count>0 then heights[#heights+1]={f,sum/count} end
 end
 if #heights==0 then return end
 local first,last=heights[1],heights[#heights]
 local uphill=first~=last and clamp((last[2]-first[2])/(last[1]-first[1]),.60) or 0
 local right=0
 if #slopes>0 then for _,v in ipairs(slopes) do right=right+v/#slopes end end
 right=clamp(right,.55)
 local top=-math.huge
 for _,hit in ipairs(hits) do top=math.max(top,hit[3]-uphill*hit[1]-right*hit[2]) end
 local long=math.sqrt(nx*nx+ny*ny+nz*nz)
 return {z=top+p.clearance,slope=uphill,cross=right,hits=#hits,time=time,
         normal=long>0 and {X=nx/long,Y=ny/long,Z=nz/long} or {X=0,Y=0,Z=1},
         -- The surface's own steepness along the heading: a kerb between two rays is no hill.
         grade=nz>0 and -(nx*c+ny*s)/nz or 0}
end

return function(role,floor,cmPerUnit,rule,lean,rules)
 local profile=assert(profiles[role],'unknown hover role')
 rule=rule or uphill[role]
 lean=lean or attitude[role]
 local drive=driveOf(role,rules)
 local steer=steeringOf(role,rules)
 local scale=cmPerUnit==nil and 1 or cmPerUnit/1.92
 assert(scale>0 and scale<math.huge,'invalid hover scale')
 local p=setmetatable({rails={}},{__index=profile})
 for i,r in ipairs(profile.rails) do
  p.rails[i]={r[1]*scale,r[2]*scale,r[3]*scale}
 end
 local pitch,roll,nextScan,ground=0,0,-1,nil
 local spin=0 -- radians per second, nose up
 local hovering=false
 local before={0,0}
 -- The most a hull may gain up a face (cm/s2, along it): flat and up are the parts of the face's slope, share how much of
 -- the push goes into the face, speed what the hull has up it, top its speed on the level. Its own top speed up the
 -- face is where push, weight and TA's speed limiter (the square of the speed) balance. nil: this rule has no say.
 local function climb(flat,up,share,speed,top)
  if rule.walkable and flat<rule.walkable then return -FALL*up end
  if not rule.push then return end
  local left=(rule.level and share*flat or share)-rule.gravity/rule.push*up
  speed=math.max(0,speed)
  return math.max(p.accel*(left-(speed/top)^2),math.min(2*(top*math.sqrt(math.max(0,left))-speed),p.accel*left))
 end
 local function update(pawn,at,v,heading,command,time,dt)
  before[1],before[2]=pitch,roll
  if time>=nextScan then
   ground=support(p,floor,pawn,at.X,at.Y,at.Z,heading,time)
   nextScan=time+1/40
  end
  local a=math.rad(heading)
  local c,s=math.cos(a),math.sin(a)
  local forward,side=v.X*c+v.Y*s,v.Y*c-v.X*s
  local target=(command.boost and p.boost or p.speed)*command.thrust
  local fx=clamp((target-forward)*(command.thrust==0 and 2.6 or 2),p.accel)
  local fy=clamp(-side*3,p.accel)
  local up,tilt,bank=-FALL,0,0
  local stick=command.stick or 0
  stick=stick==stick and clamp(stick,1) or 0 -- not a number: no tilt
  local gap=ground and at.Z-ground.z+p.clearance or nil
  if gap and gap<p.clearance+240 then
   tilt=math.deg(math.atan(ground.slope))+math.deg(math.asin(clamp(stick*(lean.ground or 0),1)))
   bank=-math.deg(math.atan(ground.cross))
   local vz=clamp(ground.slope*forward+ground.cross*side,2400)
   local way=command.thrust<0 and -1 or 1
   local steep=1+ground.grade^2
   if command.thrust~=0 and ground.grade*way>0 then
    -- Hovering over it: where the push isn't enough, the hull slows down and stays.
    local flat,speed=1/math.sqrt(steep),forward*way*math.sqrt(steep)
    local most=climb(flat,math.abs(ground.grade)*flat,1,speed,math.abs(target))
    if most then fx=way*math.min(fx*way,math.max(most,math.min(0,-2.6*speed))*flat) end
   end
   up=clamp((ground.z-at.Z)*(role=="grav_cycle" and 145 or 90)+(vz-v.Z)*16,5600)
  end
  -- FIX(vehicle-full-drive) #1037: here with the hover under it. Depends on: driveOf() and support()'s normal above.
  local wx,wy
  if drive then
   local near=gap~=nil and gap<p.clearance+240
   hovering=near
   local x,y,z=drive.force(v,c,s,command.thrust,command.limits or 1,near,command.empty)
   up=z-drive.gravity
   if near then
    -- The hover only pushes up: over a crest the hull flies. On a slope the ground takes the part of push and weight
    -- that goes into it, and weight pulls the hull down the slope. An empty one is held, so it comes to rest.
    local n=ground.normal
    local rays,face=ground.slope*forward+ground.cross*side,-(n.X*v.X+n.Y*v.Y)/n.Z
    local vz=math.abs(rays)>math.abs(face) and rays or face
    local into=x*n.X+y*n.Y+up*n.Z
    local lift=(ground.z+vz*(time-ground.time)-at.Z)*(role=="grav_cycle" and 145 or 90)+(vz-v.Z)*16
    if into<0 and not command.empty then lift=lift+up-n.Z*into end
    lift=math.max(up,math.min(5600,lift))
    if lift>up and into<0 and not command.empty then x,y=x-n.X*into,y-n.Y*into end
    up=lift
   end
   wx,wy=x,y
  end
  dt=math.max(0,math.min(dt,.1))
  local alpha=1-math.exp(-dt*10)
  if gap and gap<p.clearance+240 then
   spin,pitch=0,pitch+(tilt-pitch)*alpha
  else
   -- In short steps, so every frame rate gets the same turn.
   local steps=math.ceil(dt/.005)
   for _=1,lean.damping and steps or 0 do
    local h=dt/steps
    local fade=math.exp(-lean.damping/lean.inertia*h)
    local push=(lean.force*stick-lean.level*math.sin(math.rad(pitch)))/lean.damping
    spin=push+(spin-push)*fade
    pitch=pitch+math.deg(spin)*h
   end
   local out=pitch-clamp(pitch,lean.range or 180)
   if out~=0 then
    pitch=pitch-out*alpha
    if out*spin>0 then spin=0 end
   end
  end
  roll=roll+(bank-roll)*alpha
  -- Mesh +Y faces forward. Positive roll in mesh space raises the nose when negated.
  return {X=wx or fx*c-fy*s,Y=wy or fx*s+fy*c,Z=up},
         {Pitch=roll,Yaw=-90,Roll=-pitch},gap,ground and ground.hits or 0
 end
 -- For the contact with a face the hull is driven into: the wanted acceleration as this rule leaves it.
 local function face(command)
  local thrust=clamp(command.thrust,1)
  local a=math.rad(command.heading)
  local x,y=math.cos(a)*thrust,math.sin(a)*thrust
  local top=(command.boost and p.boost or p.speed)*math.abs(thrust)
  if drive then
   -- On a face the limiter counts the climb too. The rest is the forces themselves: the surface takes its part of them.
   local c,s,m,done=math.cos(a),math.sin(a),command.limits or 1,hovering
   return function(n,want,v)
    if done or n.Z<=0 then return want end
    done=true
    local x,y,z=drive.force(v,c,s,thrust,m,true)
    local u,w=drive.force(v,c,s,thrust,m,false)
    return {X=want.X+x-u,Y=want.Y+y-w,Z=want.Z+z}
   end
  end
  return function(n,want,v)
   local slope=math.sqrt(n.X^2+n.Y^2)
   if n.Z<=0 or slope<1e-3 then return want end
   local ux,uy=-n.X/slope,-n.Y/slope
   local share=x*ux+y*uy
   if share<=.01 then return want end
   local most=climb(n.Z,slope,share,(v.X*ux+v.Y*uy)*n.Z+v.Z*slope,top)
   if not most then return want end
   -- The hover doesn't hold a hull down that drives up a face. Where it lifts, it carries the hull's weight.
   local fall=rule.push and rule.gravity/rule.push*p.accel or FALL
   local up=want.Z<0 and math.max(want.Z/FALL,-1)*fall or want.Z
   local over=(want.X*ux+want.Y*uy)*n.Z+up*slope-most-(up+fall)*slope
   -- A level push gives no more than its own share; one along the face is all there is.
   if rule.level or not rule.push then over=math.max(0,over) end
   return {X=want.X-ux*n.Z*over,Y=want.Y-uy*n.Z*over,Z=up-slope*over}
  end
 end
 return {update=update,face=face,
         climb=function(n,speed,m)
          local up=math.sqrt(n.X^2+n.Y^2)
          return drive and drive.climb(n.Z,up,speed,m or 1) or climb(n.Z,up,1,speed,p.boost)
         end,
         drive=drive,
         -- Goes on from an attitude the hull already has.
         start=function(rot) pitch,roll=-rot.Roll,rot.Pitch end,
         -- The last attitude had no room: the hull stays as it was and stops turning.
         keep=function() pitch,roll,spin=before[1],before[2],0 end,
         -- The most it ever leans, in degrees: along the steepest ground it follows, plus what the driver adds there.
         most=math.max(lean.range or 0,32+math.deg(math.asin(clamp(lean.ground or 0,1)))),
         mouse=lean.mouse,
         -- Whether the hull is in the air for this rule, by the gap update() returns.
         airborne=function(gap) return not gap or gap>=p.clearance+240 end,
         control=lean.control,
         -- The hull's fastest turn, in degrees per second, and what steers it by the view (nil: A and D do).
         turn=steer and steer.rate or p.turn,wheel=steer and steer.wheel,maxSpeed=p.boost+1800,clearance=p.clearance}
end
