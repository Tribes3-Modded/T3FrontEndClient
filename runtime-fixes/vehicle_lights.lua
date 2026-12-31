-- Local-only deployment lights and centre ring. Never move a pad actor,
-- collision shape or replicated vehicle.
return function(env)
 local valid,world=env.valid,env.world
 local pads,running={},{}
 local duration=2.5
 local color={{R=.045,G=.45,B=1,A=1},{R=1,G=.095,B=.025,A=1}}
 for _,p in ipairs(env.actors) do
  if p.role=='vehicle_pad' and env.pads[p.id] then
   pads[p.id]={owner=env.pads[p.id],team=p.team,frame=env.shapes.source_transform(p.source_transform)}
  end
 end
 local function here(actor)
  if not valid(actor) or actor.bReplicates~=false then return false end
  local w=actor:GetWorld()
  return valid(w) and valid(world) and w:GetAddress()==world:GetAddress()
 end
 -- The pad's own spin is TA's, played by vehicle_anim.lua (#638); these are only the lamps.
 local function remove(id)
  local cue=running[id]
  if not cue then return end
  running[id]=nil
  for _,lamp in ipairs(cue.lamps) do
   pcall(function()
    if valid(lamp) then
     lamp:SetIntensity(0)
     lamp:K2_DestroyComponent(cue.pad.owner)
    end
   end)
  end
 end
 local function clear()
  for id in pairs(running) do remove(id) end
 end
 local function begin(id,now,serial,cancel)
  local pad=pads[id]
  if not pad then return end
  if serial then
   if pad.latest and (serial<pad.latest or (serial==pad.latest and not cancel)) then return end
   pad.latest=serial
   remove(id)
   if cancel then return end
  elseif pad.latest or running[id] then return end
  if not here(pad.owner) or not pad.frame then return end
  local n=0
  for _ in pairs(running) do n=n+1 end
  if n>=8 then return end
  running[id]={pad=pad,start=now,lamps={}}
 end
 local function update(cue,u)
  local pad=cue.pad
  local frame=pad.frame
  -- FIX(vehicle-rule-scale) T3FrontEndClient#258: keep the local deployment lamps in gameplay units.
  -- Depends on: the fleet rule_cm from asset_pack_contract and the shared vehicle runtime.
  local unit=(env.ruleCm or env.rows.cm_per_unit)*frame.scale
  local radius=355*unit*(1-u^3)
  local height=(110+40*u)*unit
  local angle=2*math.pi*(u+u^2)
  local brightness=math.sin(math.pi*u)^.5*(1+u*3)
  for i=1,2 do
   local x,y=math.cos(angle)*radius,math.sin(angle)*radius
   local d=env.shapes.rotate(frame.rotation,{x,y,height})
   local p=frame.position
   local at={X=p[1]+d[1],Y=p[2]+d[2],Z=p[3]+d[3]}
   local lamp=cue.lamps[i]
   if not lamp then
    local cls=StaticFindObject('/Script/Engine.PointLightComponent')
    assert(valid(cls) and cls:GetFullName()=='Class /Script/Engine.PointLightComponent','point_light_class')
    local tr={Translation=at,Rotation=frame.rotation,Scale3D={X=1,Y=1,Z=1}}
    lamp=pad.owner:AddComponentByClass(cls,true,tr,false)
    assert(valid(lamp),'point_light_missing')
    cue.lamps[i]=lamp
    lamp:SetMobility(2)
    lamp:SetCastShadows(false)
    lamp:SetAttenuationRadius(295*unit)
    lamp:SetLightColor(color[pad.team],false)
   end
   assert(valid(lamp),'point_light_lost')
   lamp:K2_SetWorldLocation(at,false,{},true)
   lamp:SetIntensity(125*brightness)
   angle=angle+math.pi
  end
 end
 local function tick(now)
  for id,cue in pairs(running) do
   local u=(now-cue.start)/duration
   if u>=1 or u<0 or not here(cue.pad.owner) then remove(id)
   elseif not cue.due or now>=cue.due then
    cue.due=now+1/30
    update(cue,u)
   end
  end
 end
 return {begin=begin,tick=tick,close=clear}
end
