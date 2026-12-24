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
local FALL=980 -- cm/s2, what this drive falls with
local function clamp(v,n) return math.max(-n,math.min(n,v)) end

local function support(p,floor,pawn,x,y,z,yaw)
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
 return {z=top+p.clearance,slope=uphill,cross=right,hits=#hits,
         -- The surface's own steepness along the heading: a kerb between two rays is no hill.
         grade=nz>0 and -(nx*c+ny*s)/nz or 0}
end

return function(role,floor,cmPerUnit,rule)
 local profile=assert(profiles[role],'unknown hover role')
 rule=rule or uphill[role]
 local scale=cmPerUnit==nil and 1 or cmPerUnit/1.92
 assert(scale>0 and scale<math.huge,'invalid hover scale')
 local p=setmetatable({rails={}},{__index=profile})
 for i,r in ipairs(profile.rails) do
  p.rails[i]={r[1]*scale,r[2]*scale,r[3]*scale}
 end
 local pitch,roll,nextScan,ground=0,0,-1,nil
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
  if time>=nextScan then
   ground=support(p,floor,pawn,at.X,at.Y,at.Z,heading)
   nextScan=time+1/40
  end
  local a=math.rad(heading)
  local c,s=math.cos(a),math.sin(a)
  local forward,side=v.X*c+v.Y*s,v.Y*c-v.X*s
  local target=(command.boost and p.boost or p.speed)*command.thrust
  local fx=clamp((target-forward)*(command.thrust==0 and 2.6 or 2),p.accel)
  local fy=clamp(-side*3,p.accel)
  local up,tilt,bank=-FALL,0,0
  local gap=ground and at.Z-ground.z+p.clearance or nil
  if gap and gap<p.clearance+240 then
   tilt=math.deg(math.atan(ground.slope))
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
  local alpha=1-math.exp(-math.max(0,math.min(dt,.1))*10)
  pitch=pitch+(tilt-pitch)*alpha
  roll=roll+(bank-roll)*alpha
  -- Mesh +Y faces forward. Positive roll in mesh space raises the nose when negated.
  return {X=fx*c-fy*s,Y=fx*s+fy*c,Z=up},
         {Pitch=roll,Yaw=-90,Roll=-pitch},gap,ground and ground.hits or 0
 end
 -- For the contact with a face the hull is driven into: the wanted acceleration as this rule leaves it.
 local function face(command)
  local thrust=clamp(command.thrust,1)
  local a=math.rad(command.heading)
  local x,y=math.cos(a)*thrust,math.sin(a)*thrust
  local top=(command.boost and p.boost or p.speed)*math.abs(thrust)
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
         climb=function(n,speed) return climb(n.Z,math.sqrt(n.X^2+n.Y^2),1,speed,p.boost) end,
         turn=p.turn,maxSpeed=p.boost+1800,clearance=p.clearance}
end
