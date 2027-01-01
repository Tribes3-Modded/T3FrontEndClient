-- Private Direct vehicle controls (#258)
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
-- FIX(vehicle-own-mouse) T3BackEndServer#1157: the mouse turns a vehicle's view as far as the player's own look turns it
-- on foot, with their own sensitivity and invert-Y. look() learns that from the game itself: on foot, how far the game
-- turned the control rotation in one frame, over the mouse's analog value in that same frame (the value the driver reads
-- from GetInputAnalogKeyState). Each axis takes the median of its last 15 such frames once 60% of them agree with it
-- within 10%, and keeps the last such number. Frames without mouse movement, more than 45 degrees, a new body or a pitch
-- near the limits don't count.
-- Depends on: vehicle_client.lua reading twice, one frame apart, while the player looks around on foot;
-- vehicle_driver.lua handing look's scale to the controls. Only an axis with no number yet uses FIXED below.
local FIXED={yaw=.16,pitch=.145} -- degrees per count, only while the player's own look can't be read
local function look(read,later)
 local axes={yaw={list={}},pitch={list={}}}
 local pending
 local function wrap(a) return (a+180)%360-180 end
 local function finite(n) return type(n)=='number' and n==n and math.abs(n)<math.huge end
 local function add(axis,ratio)
  if not finite(ratio) or ratio==0 then return end
  local a=axes[axis]
  table.insert(a.list,ratio)
  if #a.list>15 then table.remove(a.list,1) end
  if #a.list<5 then return end
  local sorted={table.unpack(a.list)}
  table.sort(sorted)
  local m=sorted[(#sorted+1)//2]
  local near=0
  for _,r in ipairs(a.list) do if math.abs(r-m)<=math.abs(m)*.1 then near=near+1 end end
  if near*10>=#a.list*6 then a.value=m end
 end
 -- a and b: two readings, b one frame after a.
 local function pair(a,b)
  if not (b.time>a.time and b.pawn==a.pawn) then return end
  if b.delta and math.abs(b.time-a.time-b.delta)>b.delta*.25 then return end
  local turned=wrap(b.yaw-a.yaw)
  if b.dx~=0 and math.abs(turned)>1e-4 and math.abs(turned)<=45 then add('yaw',turned/b.dx) end
  local up=wrap(b.pitch-a.pitch)
  if b.dy~=0 and math.abs(up)>1e-4 and math.abs(up)<=45 and math.abs(wrap(a.pitch))<80 and math.abs(wrap(b.pitch))<80 then
   add('pitch',up/b.dy)
  end
 end
 local function reading()
  local ok,r=pcall(read)
  if not (ok and type(r)=='table' and finite(r.yaw) and finite(r.pitch) and finite(r.dx) and finite(r.dy)
          and finite(r.time)) then return end
  if not finite(r.delta) or r.delta<=0 then r.delta=nil end
  return r
 end
 local L={}
 -- ready(): whether the player still looks around on foot when the second reading is due.
 function L.sample(ready)
  local first=reading()
  if not first or pending and first.time>=pending and first.time<pending+1 then return end
  pending=first.time
  local ok,queued=pcall(later,function()
   pending=nil
   local fine,yes=pcall(ready)
   if not (fine and yes) then return end
   local second=reading()
   if second then pair(first,second) end
  end)
  if not ok or not queued then pending=nil end
 end
 -- Degrees per count for each axis, nil where the game hasn't shown it yet.
 function L.scale() return axes.yaw.value,axes.pitch.value end
 return L
end
-- FIX(vehicle-key) T3FrontEndClient#859: one key gets in and out of a vehicle, the player's own choice in the Starter, G by
-- default as TA's Use key (DefaultInput.ini GBA_Use; TribesGame.int "Press [GBA_Use] to exit or enter vehicle"). E,
-- F8, Home and BackSpace are no vehicle keys any more: E throws the flag for many players. A name that isn't a plain key
-- name, or one the drive itself reads, is G: pressing it must never also leave.
-- Depends on: the Starter's vehicle-key.json reaching env.vehicle_key (lua/client.lua); vehicle_client.lua taking the
-- same key through key() below.
local DRIVE={'W','S','A','D','Left','Right','SpaceBar','LeftControl','RightControl','LeftShift'}
local function key(name)
 if type(name)~='string' or not name:match('^%a[%w]*$') or #name>24 then return 'G' end
 for _,k in ipairs(DRIVE) do if k==name then return 'G' end end
 if name=='LeftMouseButton' or name=='RightMouseButton' or name=='MouseX' or name=='MouseY' or name=='Escape' then
  return 'G'
 end
 return name
end
local function controls(pc,motion,scale,exit)
 local keys={}
 for _,name in ipairs(DRIVE) do
  keys[name]={KeyName=FName(name)}
 end
 keys.vehicleKey={KeyName=FName(key(exit))}
 local mouseX,mouseY={KeyName=FName('MouseX')},{KeyName=FName('MouseY')}
 local function mouse()
  return pc:GetInputAnalogKeyState(mouseX),pc:GetInputAnalogKeyState(mouseY)
 end
 -- FIX(vehicle-own-mouse) T3BackEndServer#1157: the mouse's analog values as degrees of view, by the player's own look.
 -- Depends on: scale, look()'s L.scale, giving degrees per count for each axis or nil.
 local function degrees(dx,dy)
  local x,y
  if scale then
   local ok,a,b=pcall(scale)
   if ok then x,y=a,b end
  end
  local function usable(n) return type(n)=='number' and n==n and n~=0 and math.abs(n)<math.huge end
  return (dx or 0)*(usable(x) and x or FIXED.yaw),(dy or 0)*(usable(y) and y or FIXED.pitch)
 end
 local nose,target,steer=0,0,0
 local function clamp(x,m) return math.max(-m,math.min(m,x)) end
 -- Steering changes the nose first. Resolve thrust and slip against actual
 -- velocity so reversing a turn never rotates the existing momentum instantly.
 local function accelerate(c,v)
  local f=c.forward
  local along=v.X*f.X+v.Y*f.Y+v.Z*f.Z
  local speed=c.thrust>0 and (c.boost and 9430 or 5980) or -2875
  local drive=clamp((speed-along)*1.6, c.boost and 3738 or 3163)
  local grip=1.45
  local pull=math.max(0,math.min(1,along/3000))
  if c.thrust==0 then
   -- FIX(vehicle-empty-coast) T3BackEndServer#1035: the same slowing the host gives an empty Shrike.
   -- Depends on: vehicle_motion.lua's glide().
   local a=motion.glide(f,v)
   local g=980*f.Z*pull
   return {X=a.X-f.X*g,Y=a.Y-f.Y*g,Z=a.Z-f.Z*g+3738*c.climb}
  end
  drive=drive-980*f.Z*pull
  return {X=f.X*drive-(v.X-along*f.X)*grip,
          Y=f.Y*drive-(v.Y-along*f.Y)*grip,
          Z=f.Z*drive-(v.Z-along*f.Z)*grip+3738*c.climb}
 end
 local armed=false
 -- FIX(vehicle-key) #859: a held movement key must not prevent getting out.
 -- Depends on: a fresh release of the chosen key while focused, independent of the drive gate.
 local exitArmed=false
 local lift,bank=0,0
 local taps=false
 pcall(function() taps=pc.WasInputKeyJustPressed~=nil end)
 local function read()
  local down={}
  for name,key in pairs(keys) do
   down[name]=pc:IsInputKeyDown(key) or (taps and pc:WasInputKeyJustPressed(key))
  end
  return down
 end
 -- pilot: vehicle_flight.lua's nose, for a flyer with the original's flight.
 -- wheel: vehicle_hover.lua's, for a hull that turns toward the view.
 local function step(down,enabled,dt,heading,hoverTurn,dx,dy,pilot,wheel)
  local neutral=true
  for _,value in pairs(down) do if value then neutral=false;break end end
  if not enabled then armed=false elseif neutral then armed=true end
  local function held(k) return armed and down[k]==true end
  local function axis(a,b) return (held(a) and 1 or 0)-(held(b) and 1 or 0) end
  local toggle=enabled and exitArmed and down.vehicleKey
  exitArmed=enabled and not down.vehicleKey
  if toggle then
   armed=false;lift,bank=0,0;nose,target,steer=0,0,0
   return {action='toggle'}
  end
  dt=math.min(0.1,math.max(0,dt))
  local turn=axis('D','A')
  local thrust=axis('W','S')
  local climb=(held('SpaceBar') and 1 or 0)-((held('LeftControl') or held('RightControl')) and 1 or 0)
  -- FIX(vehicle-full-flight) T3BackEndServer#1037: here the mouse pushes the hull around, and nothing but the nose and
  -- boost climbs. The view moves as far per count as in the simple flight.
  -- Depends on: vehicle_flight.lua's pilot(); vehicle_driver.lua giving it the energy for the key.
  if pilot then
   if armed then
    local x,y=degrees(dx,dy)
    pilot.step(x,y,turn,dt)
   end
   return {armed=armed,heading=pilot.heading,bank=pilot.bank,pitch=pilot.pitch,thrust=thrust,climb=0,
           boost=false,key=held('LeftShift')}
  end
  if not hoverTurn and dx~=nil then
   if not armed then dx,dy,steer,target=0,0,0,nose end
   if dt>0 then
    local x,y=degrees(dx,dy)
    steer=clamp(steer+clamp(x,140*FIXED.yaw),55)
    target=clamp(target+clamp(y,140*FIXED.pitch),72)
   end
   local rate=clamp(steer*(1-math.exp(-dt*14)),165*dt)
   steer=steer-rate
   local delta=clamp(rate+turn*92*dt,motion.simpleTurn*dt) -- shared with the host's seat hold (#1279)
   heading=(heading+delta+180)%360-180
   nose=nose+clamp((target-nose)*(1-math.exp(-dt*10)),130*dt)
   bank=bank+(clamp(delta/math.max(dt,.001)*.43,52)-bank)*(1-math.exp(-dt*6))
   local y,p=math.rad(heading),math.rad(nose)
   local f={X=math.cos(y)*math.cos(p),Y=math.sin(y)*math.cos(p),Z=math.sin(p)}
   return {armed=armed,heading=heading,bank=bank,pitch=nose,thrust=thrust,climb=climb,
           forward=f,boost=held('LeftShift') and thrust>0,moving=thrust~=0 or climb~=0}
  end
  if hoverTurn then climb=0 end
  -- FIX(vehicle-view-steering) T3BackEndServer#1037: the view moves as far per count as the Shrike's nose.
  -- Depends on: vehicle_hover.lua's wheel; vehicle_driver.lua reading the mouse for it.
  if wheel then
   -- FIX(vehicle-key-steering) T3BackEndServer#1157: the arrow keys turn the view at the lobby's key rate, and A and D
   -- too when the lobby chose both; the hull follows the view.
   -- Depends on: vehicle_hover.lua's wheel carrying rate and ad.
   local keyed=axis('Right','Left')
   if wheel.ad then keyed=clamp(keyed+turn,1) end
   turn=0
   heading=armed and wheel.step(degrees(dx,0)+keyed*(wheel.rate or 0)*dt,dt) or heading
  end
  heading=(heading+turn*dt*(hoverTurn or 100)+180)%360-180
  local yaw=math.rad(heading)
  local mix=1-math.exp(-dt*6)
  bank=bank+(turn*25-bank)*mix
  lift=lift+(climb*14-lift)*mix
  local mag=math.max(1,math.sqrt(thrust^2+climb^2))
  -- FIX(vehicle-beowulf-tracks) #774: preserve the axis for differential steering.
  -- Depends on: vehicle_driver.lua passing a zero direct turn rate for that drive.
  -- FIX(vehicle-cycle-lean) #1119 [MUST STAY ACTIVE]: only the actual keys, even when they also steer.
  -- Depends on: axis reading armed keys. The wheel and the drive still use their original inputs.
  return {armed=armed,heading=heading,steer=turn,lean=axis('D','A'),bank=bank,pitch=lift,thrust=thrust,boost=held('LeftShift') and thrust>0,key=held('LeftShift'),
          direction={X=thrust*math.cos(yaw)/mag,Y=thrust*math.sin(yaw)/mag,Z=climb/mag},
          moving=thrust~=0 or climb~=0}
 end
 return read,step,mouse,accelerate,degrees
end
-- Called as before, controls(pc,motion[,scale]); look() rides along for vehicle_client.lua.
return setmetatable({look=look,fixed=FIXED,key=key},{__call=function(_,...) return controls(...) end})
