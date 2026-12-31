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
-- Degrees per second: the most the simple drive turns a hull with neither hover nor flight (the simple Shrike;
-- vehicle_controls.lua step()). The host's seat hold allows the same turn (vehicle_host.lua seatLook(), #1279).
M.simpleTurn=180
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
-- FIX(vehicle-crease-slide) T3FrontEndClient#855 [MUST STAY ACTIVE]: vehicles slide along steep creases the way they
-- do on steep slopes. The faces a hull is against count as one surface: their normals, each weighted by the speed it
-- took (took[i]), so a face that took little counts little. Gullies drive like slopes: when that surface is no steeper
-- than limit (the steepest normal Z the hull climbs), this returns nil. Otherwise it returns the way up along it (unit),
-- for lift().
-- Depends on: nothing but the normals and their shares.
function M.rise(normals,took,limit)
 local sum,weight={X=0,Y=0,Z=0},0
 for i,n in ipairs(normals) do
  local w=tonumber(took and took[i]) or 0
  if w>0 and w<math.huge then sum,weight=add(sum,n,w),weight+w end
 end
 if weight<=0 then for _,n in ipairs(normals) do sum=add(sum,n,1) end end
 local l=size(sum)
 if not (l>1e-6) or not (tonumber(limit)) then return end
 local n=add({X=0,Y=0,Z=0},sum,1/l)
 if n.Z>=limit then return end
 local up=add({X=0,Y=0,Z=1},n,-n.Z)
 local u=size(up)
 if u<1e-6 then return end
 return add({X=0,Y=0,Z=0},up,1/u)
end
-- FIX(vehicle-crease-slide) T3FrontEndClient#855 [MUST STAY ACTIVE]: the limit rise() takes: the steepest face (normal
-- Z) the hull's own climb law (climb(n,speed), vehicle_hover.lua's climb) still pushes it up from a standstill, and
-- never steeper than most, the face that carries it anyway (TA's walkable floor, .7). A law with no say: most.
-- Depends on: climb() falling as faces get steeper.
function M.steepest(climb,most)
 most=tonumber(most) or .7
 local function up(z)
  local a=climb({X=math.sqrt(math.max(0,1-z*z)),Y=0,Z=z},0)
  return type(a)=='number' and a>0
 end
 if type(climb)~='function' or not up(most) then return most end
 if up(0) then return 0 end
 local low,high=0,most
 for _=1,40 do
  local z=(low+high)/2
  if up(z) then high=z else low=z end
 end
 return high
end
-- x with what goes into the faces taken out, as a slide along them leaves it: along one face, along the crease of
-- two, or nothing when they close it off.
function M.along(x,normals)
 for i,n in ipairs(normals) do
  local k=dot(x,n)
  if k<0 then x=add(x,n,-k) end
  for j=1,i-1 do
   local o=normals[j]
   if dot(x,o)<-1e-6 then
    local e={X=n.Y*o.Z-n.Z*o.Y,Y=n.Z*o.X-n.X*o.Z,Z=n.X*o.Y-n.Y*o.X}
    local l=dot(e,e)
    x=l>1e-6 and add({X=0,Y=0,Z=0},e,dot(x,e)/l) or {X=0,Y=0,Z=0}
    for q=1,i do if dot(x,normals[q])<-1e-3 then return {X=0,Y=0,Z=0} end end
   end
  end
 end
 return x
end
-- FIX(vehicle-crease-slide) T3FrontEndClient#855 [MUST STAY ACTIVE]: on faces too steep to climb the drive adds no
-- lift. v: the velocity after sliding along them; from: before them; had: the velocity the hull had without the
-- drive, its weight counted. Where the slide turned v upward (faster up than from), it keeps only what had keeps
-- along them, or from's own upward speed as far as had has it: the rest is taken back along the way up r (rise()).
-- v is never faster than from.
-- Depends on: rise(); along().
function M.lift(v,from,had,normals,r)
 if v.Z<=from.Z or r.Z<=1e-6 then return v end
 local most=math.max(M.along(had,normals).Z,math.min(from.Z,had.Z))
 if v.Z<=most then return v end
 v=add(v,r,(most-v.Z)/r.Z)
 local speed,top=size(v),size(from)
 if speed>top then v=add({X=0,Y=0,Z=0},v,top/speed) end
 return v
end
-- FIX(vehicle-contact-slide) #1037
-- Depends on: vehicle_ground.lua's sweep returning the nearest blocking contact {t,normal,inside}.
-- probe(delta) returns blocked,contact. face(normal,want,v), if given, says what the drive can do on that surface
-- (vehicle_hover.lua). Returns the acceleration to submit and whether a contact shaped it.
-- climb, if given: {limit=the steepest normal Z the hull climbs, gravity=cm/s2}. The faces met together then shape
-- the drive as one surface (vehicle-crease-slide): on one too steep to climb the drive adds no lift.
function M.contact(want,v,dt,lead,probe,face,climb)
 local touched=false
 local normals,took={},{}
 -- vehicle-crease-slide: the drive lifts the hull up no surface it can't climb.
 local from=add(v,want,dt)
 local function shaped(a)
  local r=climb and #normals>0 and M.rise(normals,took,climb.limit)
  if not r then return a end
  local nextV=add(v,a,dt)
  local had=add(v,{X=0,Y=0,Z=-(tonumber(climb.gravity) or 0)},dt)
  return add(a,add(M.lift(nextV,from,had,normals,r),nextV,-1),1/dt)
 end
 for _=1,PLANES do
  local nextV=add(v,want,dt)
  local delta={X=nextV.X*lead,Y=nextV.Y*lead,Z=nextV.Z*lead}
  local length=size(delta)
  if length==0 then return want,touched end
  local reach=add(delta,delta,SKIN/length)
  local blocked,c=probe(reach)
  if blocked==false then return shaped(want),touched end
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
  if need<=0 then return shaped(want),touched end
  want=add(want,n,need/dt)
  normals[#normals+1]=n
  took[#normals]=need
  for i=1,#normals-1 do
   local lost=-dot(add(v,want,dt),normals[i])
   if lost>0 then want=add(want,normals[i],lost/dt);took[i]=took[i]+lost end
  end
 end
 want=shaped(want)
 local nextV=add(v,want,dt)
 local length=size(nextV)
 if length>0 then
  local blocked,c=probe({X=nextV.X*dt,Y=nextV.Y*dt,Z=nextV.Z*dt})
  if blocked==false or (c and c.normal and dot(nextV,c.normal)>=0) then return want,true end
 end
 return {X=-v.X/dt,Y=-v.Y/dt,Z=-v.Z/dt},true
end
return M
