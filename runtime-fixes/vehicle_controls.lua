-- Private Direct vehicle controls (#258)
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(pc,motion)
 local keys={}
 for _,name in ipairs({'W','S','A','D','SpaceBar','LeftControl','RightControl','LeftShift','E','Home','BackSpace'}) do
  keys[name]={KeyName=FName(name)}
 end
 local mouseX,mouseY={KeyName=FName('MouseX')},{KeyName=FName('MouseY')}
 local function mouse()
  return pc:GetInputAnalogKeyState(mouseX),pc:GetInputAnalogKeyState(mouseY)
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
 local previous={}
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
  local finish=held('BackSpace') and not previous.BackSpace
  local toggle=(held('E') and not previous.E) or (held('Home') and not previous.Home)
  previous=down
  if toggle or finish then
   armed=false;lift,bank=0,0;nose,target,steer=0,0,0
   return {action=finish and 'end' or 'toggle'}
  end
  dt=math.min(0.1,math.max(0,dt))
  local turn=axis('D','A')
  local thrust=axis('W','S')
  local climb=(held('SpaceBar') and 1 or 0)-((held('LeftControl') or held('RightControl')) and 1 or 0)
  -- FIX(vehicle-full-flight) T3BackEndServer#1037: here the mouse pushes the hull around, and nothing but the nose and
  -- boost climbs. The view moves as far per count as in the simple flight.
  -- Depends on: vehicle_flight.lua's pilot(); vehicle_driver.lua giving it the energy for the key.
  if pilot then
   if armed then pilot.step((dx or 0)*.16,(dy or 0)*.145,turn,dt) end
   return {armed=armed,heading=pilot.heading,bank=pilot.bank,pitch=pilot.pitch,thrust=thrust,climb=0,
           boost=false,key=held('LeftShift')}
  end
  if not hoverTurn and dx~=nil then
   if not armed then dx,dy,steer,target=0,0,0,nose end
   if dt>0 then
    steer=clamp(steer+clamp(dx,140)*.16,55)
    target=clamp(target+clamp(dy,140)*.145,72)
   end
   local rate=clamp(steer*(1-math.exp(-dt*14)),165*dt)
   steer=steer-rate
   local delta=clamp(rate+turn*92*dt,180*dt)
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
   turn=0
   heading=armed and wheel.step((dx or 0)*.16,dt) or heading
  end
  heading=(heading+turn*dt*(hoverTurn or 100)+180)%360-180
  local yaw=math.rad(heading)
  local mix=1-math.exp(-dt*6)
  bank=bank+(turn*25-bank)*mix
  lift=lift+(climb*14-lift)*mix
  local mag=math.max(1,math.sqrt(thrust^2+climb^2))
  return {armed=armed,heading=heading,bank=bank,pitch=lift,thrust=thrust,boost=held('LeftShift') and thrust>0,key=held('LeftShift'),
          direction={X=thrust*math.cos(yaw)/mag,Y=thrust*math.sin(yaw)/mag,Z=climb/mag},
          moving=thrust~=0 or climb~=0}
 end
 return read,step,mouse,accelerate
end
