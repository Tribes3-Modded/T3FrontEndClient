-- TA-VEH motion (#1037). Shared by the host and the Starter; identical in both repositories.
-- Turns the acceleration a controller wants into the one Unreal's flying movement must be given, and turns contact into
-- acceleration too, because acceleration is the only part of a move the host replays.
local FRICTION=.15 -- half of the engine's default fluid friction (0.3), as PhysFlying uses it
local FLOOR=10     -- cm/s2. Keeps the engine's speed cap (MaxFlySpeed*|a|/MaxAcceleration) above every vehicle speed.
local SKIN=3       -- cm. More than a 40 ms chord cuts into a curve driven at 5600 cm/s2 (1.1 cm).
local PLANES=3
local function dot(a,b) return a.X*b.X+a.Y*b.Y+a.Z*b.Z end
local function add(a,b,k) return {X=a.X+b.X*k,Y=a.Y+b.Y*k,Z=a.Z+b.Z*k} end
local function size(a) return math.sqrt(dot(a,a)) end

local M={}
M.maxAcceleration=400000
-- FIX(vehicle-steady-speed) #1037
-- Depends on: the host and the Starter setting the same movement values.
function M.limits(move)
 move.MaxAcceleration=M.maxAcceleration
 move.MaxFlySpeed=1e9
 move.BrakingDecelerationFlying=0
 move.BrakingFrictionFactor=0
end
-- Keeps the top speed each vehicle has always had: the drive may turn or slow the vehicle there, but not add to it.
function M.hold(want,v,dt,top)
 local nextV=add(v,want,dt)
 local speed,most=size(nextV),math.max(top,size(v))
 if speed<=most then return want end
 return add(want,nextV,(most/speed-1)/dt)
end
-- FIX(vehicle-empty-coast) T3BackEndServer#1035: what slows a flying hull with no throttle: a little along its nose
-- (forward, a unit vector), more across it. The Starter's Shrike and the host's empty one use the same.
-- Depends on: vehicle_controls.lua and vehicle_coast.lua both calling this.
function M.glide(forward,v)
 local along=dot(v,forward)
 local a=add({X=0,Y=0,Z=0},forward,-along*.13)
 return add(a,add(v,forward,-along),-.44)
end
-- state.owed carries what one frame could not express into the next.
function M.submit(state,want,v,dt)
 local owed=state.owed or {X=0,Y=0,Z=0}
 want=add(want,owed,1)
 local speed=size(v)
 local w=add(want,v,2*FRICTION)
 local length=size(w)
 local a={X=0,Y=0,Z=0}
 if length>1e-6 then
  local k=math.min(M.maxAcceleration,math.max(FLOOR,length-FRICTION*speed))/length
  a={X=w.X*k,Y=w.Y*k,Z=w.Z*k}
 end
 local got=add(a,v,-FRICTION)
 if length>1e-6 then got=add(add(got,v,-FRICTION),w,FRICTION*speed/length) end
 owed=add(want,got,-1)
 local n=size(owed)
 local most=2*FRICTION*speed+FLOOR
 state.owed=n>most and add({X=0,Y=0,Z=0},owed,most/n) or owed
 return a
end
-- FIX(vehicle-contact-slide) #1037
-- Depends on: vehicle_ground.lua's sweep returning the nearest blocking contact {t,normal,inside}.
-- probe(delta) returns blocked,contact. face(normal,want,v), if given, says what the drive can do on that surface
-- (vehicle_hover.lua). Returns the acceleration to submit and whether a contact shaped it.
function M.contact(want,v,dt,lead,probe,face)
 local touched=false
 local normals={}
 for _=1,PLANES do
  local nextV=add(v,want,dt)
  local delta={X=nextV.X*lead,Y=nextV.Y*lead,Z=nextV.Z*lead}
  local length=size(delta)
  if length==0 then return want,touched end
  local reach=add(delta,delta,SKIN/length)
  local blocked,c=probe(reach)
  if blocked==false then return want,touched end
  if not (c and c.normal) then break end
  touched=true
  local n=c.normal
  -- FIX(vehicle-uphill-drive) #1037
  -- Depends on: vehicle_hover.lua's face().
  if face then
   want=face(n,want,v)
   nextV=add(v,want,dt)
   reach=add({X=0,Y=0,Z=0},nextV,lead*(1+SKIN/length))
  end
  local gap=c.inside and 0 or math.max(0,-dot(reach,n)*c.t-SKIN)
  local need=-gap/lead-dot(nextV,n)
  if need<=0 then return want,touched end
  want=add(want,n,need/dt)
  normals[#normals+1]=n
  for i=1,#normals-1 do
   local lost=-dot(add(v,want,dt),normals[i])
   if lost>0 then want=add(want,normals[i],lost/dt) end
  end
 end
 local nextV=add(v,want,dt)
 local length=size(nextV)
 if length>0 then
  local blocked,c=probe({X=nextV.X*dt,Y=nextV.Y*dt,Z=nextV.Z*dt})
  if blocked==false or (c and c.normal and dot(nextV,c.normal)>=0) then return want,true end
 end
 return {X=-v.X/dt,Y=-v.Y/dt,Z=-v.Z/dt},true
end
return M
