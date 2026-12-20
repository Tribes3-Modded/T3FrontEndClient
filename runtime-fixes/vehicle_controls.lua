-- TA-VEH controls (#879 backend, #258 Starter). Only for opted-in paired matches.
return function(pc)
 local keys={}
 for _,name in ipairs({'W','S','A','D','SpaceBar','LeftControl','RightControl','LeftShift','Home','BackSpace'}) do
  keys[name]={KeyName=FName(name)}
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
 local function step(down,enabled,dt,heading,hoverTurn)
  local neutral=true
  for _,value in pairs(down) do if value then neutral=false;break end end
  if not enabled then armed=false elseif neutral then armed=true end
  local function held(k) return armed and down[k]==true end
  local function axis(a,b) return (held(a) and 1 or 0)-(held(b) and 1 or 0) end
  local finish=held('BackSpace') and not previous.BackSpace
  local toggle=held('Home') and not previous.Home
  previous=down
  if toggle or finish then
   armed=false;lift,bank=0,0
   return {action=finish and 'end' or 'toggle'}
  end
  dt=math.min(0.1,math.max(0,dt))
  local turn=axis('D','A')
  local thrust=axis('W','S')
  local climb=(held('SpaceBar') and 1 or 0)-((held('LeftControl') or held('RightControl')) and 1 or 0)
  if hoverTurn then climb=0 end
  heading=(heading+turn*dt*(hoverTurn or 100)+180)%360-180
  local yaw=math.rad(heading)
  local mix=1-math.exp(-dt*6)
  bank=bank+(turn*25-bank)*mix
  lift=lift+(climb*14-lift)*mix
  local mag=math.max(1,math.sqrt(thrust^2+climb^2))
  return {armed=armed,heading=heading,bank=bank,pitch=lift,thrust=thrust,boost=held('LeftShift') and thrust>0,
          direction={X=thrust*math.cos(yaw)/mag,Y=thrust*math.sin(yaw)/mag,Z=climb/mag},
          moving=thrust~=0 or climb~=0}
 end
 return read,step
end
