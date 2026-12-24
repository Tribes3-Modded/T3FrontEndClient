local legacyBlizzardWorld='/Game/Maps/Community/Snowblind/Arena_Snowblind_Blizzard_P.Arena_Snowblind_Blizzard_P:'
local originalFactory=(function()
-- Local cosmetic motion for the separately cooked Blizzard level.
-- Team objectives, pawn movement and weather lighting remain owned by the map/game.
return function(env)
 local valid,report=env.valid,env.report
 local prefix=legacyBlizzardWorld
 local states={}
 return function(context,pc)
  if not valid(context) or context:HasAuthority() or not context:GetFullName():find(prefix,1,true) then return end
  -- An authored descriptor takes precedence over the original Blizzard path.
  for _,row in pairs(env.descriptors or {})do
   if row.world==prefix and (row.weather_authored or row.weather_off) then return end
  end
  if not valid(pc) or not pc:IsLocalPlayerController() or pc:HasAuthority() then return end
  local world=context:GetWorld()
  if not valid(world) or pc:GetWorld():GetAddress()~=world:GetAddress() then return end
  local key=context:GetFullName()..'|'..string.format('%x',context:GetAddress())
  if states[key] then return end
  local clouds={}
  for _,actor in ipairs(FindAllOf('StaticMeshActor') or {}) do
   if valid(actor) and actor:GetWorld():GetAddress()==world:GetAddress() then
    local index=actor:GetFullName():match('^StaticMeshActor '..prefix:gsub('([^%w])','%%%1')..'PersistentLevel%.Snowblind_Snowfall_(%d+)$')
    if index then
     index=tonumber(index)
     assert(index>=0 and index<48,'snowfall_group_index_changed')
     clouds[#clouds+1]={actor=actor,index=index,speed=180+(index*37)%201,yaw=(index%4)*90}
    end
   end
  end
  assert(#clouds==48,'snowfall_expected_48_cooked_groups_got_'..#clouds)
  table.sort(clouds,function(a,b) return a.index<b.index end)
  for index,cloud in ipairs(clouds) do assert(cloud.index==index-1,'snowfall_group_identity_repeated') end
  local gameplay=StaticFindObject('/Script/Engine.Default__GameplayStatics')
  assert(valid(gameplay),'snowfall_gameplay_statics_missing')
  states[key]=true
  local last=nil
  local ticks=0
  local function tick()
   ExecuteInGameThreadWithDelay(20,function()
    if not valid(context) or not valid(pc) or not valid(world) then return end
    if context:GetWorld():GetAddress()~=world:GetAddress() or pc:GetWorld():GetAddress()~=world:GetAddress() then return end
    local ok,why=pcall(function()
     env.scope()
     local manager=pc.PlayerCameraManager
     if not valid(manager) then return end
     local location=manager:GetCameraLocation()
     local now=gameplay:GetTimeSeconds(context)
     local dt=last and math.max(0,math.min(now-last,1)) or 0
     last=now
     for _,cloud in ipairs(clouds) do
      assert(valid(cloud.actor),'snowfall_owned_group_lost')
      local old=cloud.z or (location.Z-1900+(cloud.index+.5)*4500/48)
      cloud.z=location.Z-1900+((old-cloud.speed*dt-(location.Z-1900))%4500)
      local dx=now*(240+(cloud.index*7)%220)+(cloud.index*317)%8000
      local dy=now*(-110+(cloud.index*11)%180)+(cloud.index*683)%8000
      local x=math.floor((location.X-dx)/8000+.5)*8000+dx
      local y=math.floor((location.Y-dy)/8000+.5)*8000+dy
      assert(cloud.actor:K2_TeleportTo({X=x,Y=y,Z=cloud.z},{Pitch=0,Yaw=cloud.yaw,Roll=0}),'snowfall_group_move_failed')
     end
     ticks=ticks+1
     if ticks%200==0 then report('SNOWFALL_SAMPLE|style=blizzard|ticks='..ticks..'|dt='..string.format('%.3f',dt)) end
    end)
    if not ok then report('SNOWFALL_ERROR|'..tostring(why));return end
    tick()
   end)
  end
  report('SNOWFALL_READY|style=blizzard|groups=48|requested_interval_ms=20|local_cosmetic=true')
  tick()
 end
end

end)()
local mapWeatherFactory=(function()
-- Cosmetic motion for cooked weather actors declared by the selected map.
local function number(value,min,max,default)
 if value==nil then return default end
 assert(type(value)=='number' and value>=min and value<=max,'weather_parameter_out_of_range')
 return value
end

local function ordered_count(values,max,error_name)
 assert(type(values)=='table',error_name)
 local count=0
 for i in pairs(values)do
  assert(type(i)=='number' and i%1==0 and i>=1 and i<=max,error_name)
  count=count+1
 end
 for i=1,count do assert(values[i]~=nil,error_name) end
 return count
end

local function finite(value)
 return type(value)=='number' and value>-math.huge and value<math.huge
end

local function box_vector(values,error_name)
 assert(ordered_count(values,3,error_name)==3
        and finite(values[1]) and finite(values[2]) and finite(values[3]),error_name)
 return {X=values[1],Y=values[2],Z=values[3]}
end

local function exclusion_boxes(values)
 local boxes={}
 if values==nil then return boxes end
 local count=ordered_count(values,16,'weather_exclusions_require_ordered_boxes')
 for i=1,count do
  local row=values[i]
  assert(type(row)=='table' and finite(row.yaw),'weather_exclusion_requires_yaw')
  local center=box_vector(row.center_cm,'weather_exclusion_requires_center_xyz')
  local half=box_vector(row.half_cm,'weather_exclusion_requires_half_xyz')
  assert(half.X>0 and half.Y>0 and half.Z>0,'weather_exclusion_requires_positive_half_extents')
  local angle=math.rad(row.yaw%360)
  boxes[i]={center=center,half=half,axis={X=math.cos(angle),Y=math.sin(angle),Z=0}}
 end
 return boxes
end

local function camera_fade(boxes,clouds,valid)
 local parameter=FName('WeatherOpacity')
 local opacity=1
 local function apply(value)
  for _,cloud in ipairs(clouds)do
   if cloud.enabled then
    assert(valid(cloud.actor),'weather_2026_owned_actor_lost')
    cloud.actor.StaticMeshComponent:SetScalarParameterValueOnMaterials(parameter,value)
   end
  end
 end
 apply(opacity)
 return function(p,dt)
  local inside=false
  for _,box in ipairs(boxes)do
   local x,y=p.X-box.center.X,p.Y-box.center.Y
   local axis,half=box.axis,box.half
   if math.abs(x*axis.X+y*axis.Y)<=half.X and math.abs(y*axis.X-x*axis.Y)<=half.Y
      and math.abs(p.Z-box.center.Z)<=half.Z then
    inside=true;break
   end
  end
  local nextOpacity=inside and math.max(0,opacity-2*dt) or math.min(1,opacity+2*dt)
  if nextOpacity~=opacity then
   apply(nextOpacity)
   opacity=nextOpacity
  end
 end
end

local function configure_lighting(config,descriptor,world,valid)
 if config==nil then return end
 assert(type(config)=='table' and type(config.actors)=='table'
        and #config.actors>=1 and #config.actors<=16,'weather_lighting_actor_contract')
 local intensity=number(config.intensity,0,1000000)
 assert(intensity~=nil,'weather_lighting_intensity_required')
 local wanted,lights={},{}
 for _,name in ipairs(config.actors)do
  assert(type(name)=='string' and name:match('^[%w_]+$'),'weather_lighting_actor_identity')
  local full='PointLight '..descriptor.world..'PersistentLevel.'..name
  assert(not wanted[full],'weather_lighting_repeated_actor')
  wanted[full]=true
 end
 for _,actor in ipairs(FindAllOf('PointLight') or {})do
  if valid(actor) and actor:GetWorld():GetAddress()==world:GetAddress() then
   local name=actor:GetFullName()
   if wanted[name] then
    local light=actor.LightComponent
    assert(not actor.bReplicates and valid(light) and light.Mobility==2,'weather_lighting_requires_local_movable_light')
    lights[#lights+1]=light
    wanted[name]=nil
   end
  end
 end
 assert(#lights==#config.actors,'weather_lighting_missing_cooked_actors')
 for _,light in ipairs(lights)do light:SetIntensity(intensity) end
end

local function suppress_weather(env)
 local valid=env.valid
 local selected
 for _,row in pairs(env.descriptors or {})do
  if row.weather_off then
   assert(not selected,'weather_off_requires_one_map')
   selected=row
  end
 end
 if not selected then return function() end end

 local names={}
 local legacyBlizzard=selected.world==legacyBlizzardWorld
 local prefix='StaticMeshActor '..selected.world..'PersistentLevel.'
 local lighting=selected.weather and selected.weather.lighting
 local legacySnow=legacyBlizzard and not selected.weather_authored
 if legacySnow then
  for i=0,47 do names[prefix..'Snowblind_Snowfall_'..i]=true end
 else
  for _,row in ipairs(selected.weather and selected.weather.actors or {})do
   names[prefix..row.actor]=true
  end
 end
 -- Weather the map draws itself is hidden too, whatever else the map has.
 local drawnRows=type(selected.weather_drawn)=='table' and selected.weather_drawn.actors
 for _,row in ipairs(type(drawnRows)=='table' and drawnRows or {})do
  if type(row)=='table' and type(row.actor)=='string' then names[prefix..row.actor]=true end
 end

 local configured
 return function(context,pc)
  if not valid(context) or not valid(pc) or not pc:IsLocalPlayerController() or context:HasAuthority()
       or not context:GetFullName():find(selected.world,1,true) then return end
  local world=context:GetWorld()
  if not valid(world) or pc:GetWorld():GetAddress()~=world:GetAddress() then return end
  local address=world:GetAddress()
  if configured==address then return end
  local fogs,hidden=0,0
  for _,actor in ipairs(FindAllOf('ExponentialHeightFog') or {})do
   if valid(actor) and actor:GetWorld():GetAddress()==address then
    local fog=actor.Component
    if valid(fog) then fog:SetVisibility(false,false);fogs=fogs+1 end
   end
  end
  if next(names) then
   for _,actor in ipairs(FindAllOf('StaticMeshActor') or {})do
    if valid(actor) and names[actor:GetFullName()] and actor:GetWorld():GetAddress()==address then
     local mesh=actor.StaticMeshComponent
     if not actor.bReplicates and valid(mesh) and mesh:GetCollisionEnabled()==0 then
      actor:SetActorHiddenInGame(true)
      hidden=hidden+1
     end
    end
   end
  end
  configure_lighting(lighting,selected,world,valid)
  configured=address
  env.report('WEATHER_OFF_READY|map='..selected.name..'|fog='..fogs..'|groups='..hidden)
 end
end

-- Weather a map draws itself (weather_drawn in the map's objectives). The map's cooked actors carry materials
-- that move the weather round the camera and mask it indoors on their own, under the map's own name for it, so
-- there is no list of kinds here and nothing is moved. The client gives the materials the indoor boxes, fades
-- them while the camera is indoors, and hides them for Weather Off (suppress_weather). A client from before this
-- key never reads it: the weather still shows there, without the half-second fade and Weather Off.
local function configure_drawn(descriptor,world,context,pc,env)
 local valid,report=env.valid,env.report
 local drawn=descriptor.weather_drawn
 assert(type(drawn)=='table','weather_drawn_invalid_descriptor')
 assert(type(drawn.kind)=='string' and #drawn.kind>=1 and #drawn.kind<=32 and drawn.kind:match('^[%w_]+$'),
        'weather_drawn_requires_its_name')
 local count=ordered_count(drawn.actors,64,'weather_drawn_actor_contract')
 assert(count>=1,'weather_drawn_actor_contract')
 assert(drawn.fade_when_camera_inside==nil or type(drawn.fade_when_camera_inside)=='boolean',
        'weather_camera_fade_requires_boolean')
 local boxes=exclusion_boxes(drawn.exclusions)
 local wanted={}
 for n,row in ipairs(drawn.actors)do
  assert(type(row)=='table' and type(row.actor)=='string' and row.actor:match('^[%w_]+$')
         and row.index==n-1,'weather_drawn_actor_identity')
  local full='StaticMeshActor '..descriptor.world..'PersistentLevel.'..row.actor
  assert(not wanted[full],'weather_drawn_repeated_actor');wanted[full]=row.index
 end
 local clouds={}
 for _,actor in ipairs(FindAllOf('StaticMeshActor')or{})do
  if valid(actor)and actor:GetWorld():GetAddress()==world:GetAddress()then
   local name=actor:GetFullName()
   local index=wanted[name]
   if index~=nil then
    assert(not actor.bReplicates and valid(actor.StaticMeshComponent) and actor.StaticMeshComponent:GetCollisionEnabled()==0,'weather_drawn_requires_nonreplicated_cosmetic_actor')
    clouds[#clouds+1]={actor=actor,index=index,enabled=true}
    wanted[name]=nil
   end
  end
 end
 if #clouds~=count then
  -- Map downloads can replace a level before the next Starter package supplies its matching descriptor.
  report('WEATHER_DRAWN_UNAVAILABLE|map='..descriptor.name..'|reason=missing_cooked_actors')
  return
 end
 for i,box in ipairs(boxes)do
  local prefix='WeatherBox'..i..'_'
  local center,half,axis=FName(prefix..'Center'),FName(prefix..'Half'),FName(prefix..'Axis')
  for _,cloud in ipairs(clouds)do
   local mesh=cloud.actor.StaticMeshComponent
   mesh:SetVectorParameterValueOnMaterials(center,box.center)
   mesh:SetVectorParameterValueOnMaterials(half,box.half)
   mesh:SetVectorParameterValueOnMaterials(axis,box.axis)
  end
 end
 report('WEATHER_DRAWN_READY|kind='..drawn.kind..'|layers='..count..'|boxes='..#boxes..'|local_cosmetic=true')
 if not (drawn.fade_when_camera_inside and #boxes>0) then return end
 local fade=camera_fade(boxes,clouds,valid)
 local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics');assert(valid(statics))
 local last=nil
 local function tick()
  ExecuteInGameThreadWithDelay(50,function()
   if not valid(context)or not valid(pc)or not valid(world)then return end
   if context:GetWorld():GetAddress()~=world:GetAddress()or pc:GetWorld():GetAddress()~=world:GetAddress()then return end
   local ok,why=pcall(function()
    env.scope()
    local manager=pc.PlayerCameraManager;if not valid(manager)then return end
    local now=statics:GetTimeSeconds(context)
    local dt=last and math.max(0,math.min(now-last,1))or 0;last=now
    fade(manager:GetCameraLocation(),dt)
   end)
   if not ok then report('WEATHER_DRAWN_ERROR|'..tostring(why));return end
   tick()
  end)
 end
 tick()
end

-- TA's camera weather (weather_camera in the map's objectives, T3FrontEndClient#786, Tribes3MapTool#558): the
-- snow, rain, ashes or leaves TA spawns in front of each player's camera (TrMapInfo.m_WeatherEffect), its weather
-- zones (TrWeatherVolume) and the emitters those zones switch. The Map Tool cooks one hidden actor per layer and
-- per zone emitter, with materials that draw only the sprites born between "Effect since" and "Effect until"
-- (game seconds) and carry world-space sprites back by "Effect carry" (cm/s) times their age. The client shows
-- them, keeps the layers distance_cm in front of the camera, and switches them as TA's Touch and UnTouch did: while
-- the local pawn's cylinder touches a zone, the weather stops (weather_off) and the zone's emitters start, for this
-- player only. Live sprites finish their lives either way, as UE3's DeactivateSystem let them.
-- FIX(ta-camera-weather) T3FrontEndClient#786: the camera weather is shown and moved by this client only, and a
-- zone's doorway snow starts only for a player inside it, never on a timer for everyone.
-- Depends on: the Map Tool naming the actors in weather_camera and giving their materials Effect since, until and
-- carry (Tribes3MapTool#558); the export never sending weather_camera beside weather or weather_drawn.
local FOREVER=1e9
local function camera_areas(values)
 local areas={}
 if values==nil then return areas end
 local count=ordered_count(values,256,'weather_camera_area_contract')
 local seen={}
 for i=1,count do
  local row=values[i]
  assert(type(row)=='table' and type(row.id)=='string' and #row.id<=128 and row.id:match('^[%w_.-]+$')
         and not seen[row.id],'weather_camera_area_identity')
  seen[row.id]=true
  assert(type(row.weather_off)=='boolean','weather_camera_area_switch_requires_boolean')
  local emitters={}
  for n=1,ordered_count(row.emitters,64,'weather_camera_area_emitters')do
   local name=row.emitters[n]
   assert(type(name)=='string' and name:match('^[%w_]+$') and #name<=128,'weather_camera_area_emitters')
   emitters[n]=name
  end
  local pieces={}
  local pieceCount=ordered_count(row.pieces,16,'weather_camera_area_requires_pieces')
  assert(pieceCount>=1,'weather_camera_area_requires_pieces')
  for p=1,pieceCount do
   local item=row.pieces[p]
   assert(type(item)=='table','weather_camera_area_piece')
   local planes={}
   local planeCount=ordered_count(item.planes,64,'weather_camera_area_piece')
   assert(planeCount>=4,'weather_camera_area_piece')
   for k=1,planeCount do
    local plane=item.planes[k]
    assert(ordered_count(plane,4,'weather_camera_area_piece')==4,'weather_camera_area_piece')
    local nx,ny,nz,d=plane[1],plane[2],plane[3],plane[4]
    assert(finite(nx) and finite(ny) and finite(nz) and finite(d)
           and math.abs(math.sqrt(nx*nx+ny*ny+nz*nz)-1)<=1e-3,'weather_camera_area_piece')
    planes[k]={nx,ny,nz,d,math.sqrt(nx*nx+ny*ny),math.abs(nz)}
   end
   pieces[p]=planes
  end
  areas[i]={id=row.id,weather_off=row.weather_off,emitters=emitters,pieces=pieces}
 end
 return areas
end

-- Whether the pawn's cylinder (radius r, half height h about p) touches the area: inside every plane of one piece,
-- each plane pushed out by the cylinder's reach along its normal. The Map Tool's weather_areas.inside is the same.
local function touches(area,p,r,h)
 for _,planes in ipairs(area.pieces)do
  local all=true
  for _,q in ipairs(planes)do
   if q[1]*p.X+q[2]*p.Y+q[3]*p.Z>q[4]+r*q[5]+h*q[6] then all=false;break end
  end
  if all then return true end
 end
 return false
end

local function configure_camera(descriptor,world,context,pc,env)
 local valid,report=env.valid,env.report
 local camera=descriptor.weather_camera
 assert(type(camera)=='table','weather_camera_invalid_descriptor')
 assert(type(camera.kind)=='string' and #camera.kind>=1 and #camera.kind<=32 and camera.kind:match('^[a-z]+$'),
        'weather_camera_requires_its_kind')
 local distance=number(camera.distance_cm,0,20000)
 assert(distance~=nil,'weather_camera_requires_distance')
 assert(type(camera.follow_rotation)=='boolean','weather_camera_rotation_requires_boolean')
 local count=ordered_count(camera.actors,8,'weather_camera_actor_contract')
 assert(count>=1,'weather_camera_actor_contract')
 local areas=camera_areas(camera.areas)
 local prefix='StaticMeshActor '..descriptor.world..'PersistentLevel.'
 local wanted,found,zone={},{},{}
 for n,row in ipairs(camera.actors)do
  assert(type(row)=='table' and type(row.actor)=='string' and row.actor:match('^[%w_]+$')
         and row.index==n-1,'weather_camera_actor_identity')
  assert(not wanted[prefix..row.actor],'weather_camera_repeated_actor')
  wanted[prefix..row.actor]=row.actor
 end
 for _,area in ipairs(areas)do
  for _,name in ipairs(area.emitters)do
   assert(wanted[prefix..name]==nil or zone[name],'weather_camera_area_emitter_is_a_layer')
   wanted[prefix..name]=name;zone[name]=true
  end
 end
 local total=0
 for _ in pairs(wanted)do total=total+1 end
 for _,actor in ipairs(FindAllOf('StaticMeshActor')or{})do
  if valid(actor)and actor:GetWorld():GetAddress()==world:GetAddress()then
   local name=wanted[actor:GetFullName()]
   if name then
    assert(not actor.bReplicates and valid(actor.StaticMeshComponent)
           and actor.StaticMeshComponent:GetCollisionEnabled()==0,'weather_camera_requires_nonreplicated_cosmetic_actor')
    found[name]=actor
   end
  end
 end
 local present=0
 for _ in pairs(found)do present=present+1 end
 if present~=total then
  -- Map downloads can replace a level before the next Starter package supplies its matching descriptor.
  report('WEATHER_CAMERA_UNAVAILABLE|map='..descriptor.name..'|reason=missing_cooked_actors')
  return
 end
 local since,untilName,carry=FName('Effect since'),FName('Effect until'),FName('Effect carry')
 local function switch(actor,from,to)
  local mesh=actor.StaticMeshComponent
  mesh:SetScalarParameterValueOnMaterials(since,from)
  mesh:SetScalarParameterValueOnMaterials(untilName,to)
 end
 local layers,emitters={},{}
 for _,row in ipairs(camera.actors)do layers[#layers+1]=found[row.actor] end
 for _,area in ipairs(areas)do
  for _,name in ipairs(area.emitters)do
   if not emitters[name] then emitters[name]={actor=found[name],on=false,since=FOREVER};emitters[#emitters+1]=name end
  end
 end
 -- Nothing is drawn until the first tick decides where the player is.
 for _,actor in ipairs(layers)do switch(actor,FOREVER,FOREVER);actor:SetActorHiddenInGame(false) end
 for _,name in ipairs(emitters)do switch(emitters[name].actor,FOREVER,FOREVER);emitters[name].actor:SetActorHiddenInGame(false) end
 local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics');assert(valid(statics))
 local weatherOn,weatherSince,last,lastTime=nil,FOREVER,nil,nil
 local function place(manager)
  -- TA: EmitterCameraLensEffectBase.UpdateLocation puts the emitter DistFromCamera along the view; m_bUpdateRotation
  -- off keeps its own rotation.
  local p,r=manager:GetCameraLocation(),manager:GetCameraRotation()
  local pitch,yaw=math.rad(r.Pitch),math.rad(r.Yaw)
  local at={X=p.X+distance*math.cos(pitch)*math.cos(yaw),Y=p.Y+distance*math.cos(pitch)*math.sin(yaw),
            Z=p.Z+distance*math.sin(pitch)}
  local turn=camera.follow_rotation and {Pitch=r.Pitch,Yaw=r.Yaw,Roll=r.Roll} or {Pitch=0,Yaw=0,Roll=0}
  for _,actor in ipairs(layers)do
   assert(valid(actor),'weather_camera_owned_actor_lost')
   assert(actor:K2_TeleportTo(at,turn),'weather_camera_move_failed')
  end
  return at
 end
 local function tick()
  ExecuteInGameThreadWithDelay(16,function()
   if not valid(context)or not valid(pc)or not valid(world)then return end
   if context:GetWorld():GetAddress()~=world:GetAddress()or pc:GetWorld():GetAddress()~=world:GetAddress()then return end
   local ok,why=pcall(function()
    env.scope()
    local manager=pc.PlayerCameraManager;if not valid(manager)then return end
    local now=statics:GetTimeSeconds(context)
    local at=place(manager)
    -- The pawn's own cylinder, as TA's Touch used it; with no pawn (dead, spectating) the player is in no zone.
    local pawn=pc.Pawn
    local capsule=valid(pawn) and pawn.CapsuleComponent or nil
    local inside={}
    local off=false
    if valid(capsule)then
     local p=pawn:K2_GetActorLocation()
     local r,h=capsule:GetScaledCapsuleRadius(),capsule:GetScaledCapsuleHalfHeight()
     for _,area in ipairs(areas)do
      if touches(area,p,r,h)then
       off=off or area.weather_off
       for _,name in ipairs(area.emitters)do inside[name]=true end
      end
     end
    end
    local jump=false
    local v={X=0,Y=0,Z=0}
    if last and now>lastTime then
     local dt=now-lastTime
     v={X=(at.X-last.X)/dt,Y=(at.Y-last.Y)/dt,Z=(at.Z-last.Z)/dt}
     -- A respawn or teleport: the old sprites are far behind, so the weather starts afresh where the camera is.
     jump=(at.X-last.X)^2+(at.Y-last.Y)^2+(at.Z-last.Z)^2>5000*5000
     if jump then v={X=0,Y=0,Z=0} end
    end
    last,lastTime=at,now
    for _,actor in ipairs(layers)do actor.StaticMeshComponent:SetVectorParameterValueOnMaterials(carry,v) end
    if weatherOn~=(not off) or (jump and not off) then
     -- Sprites born before the weather last started stay hidden; stopping keeps those born until now.
     if not off then weatherSince=now end
     for _,actor in ipairs(layers)do
      if off then switch(actor,weatherSince,weatherOn==nil and FOREVER or now) else switch(actor,now,FOREVER) end
     end
     weatherOn=not off
    end
    for _,name in ipairs(emitters)do
     local row=emitters[name]
     if row.on~=(inside[name]==true) then
      row.on=inside[name]==true
      if row.on then row.since=now;switch(row.actor,now,FOREVER) else switch(row.actor,row.since,now) end
     end
    end
   end)
   if not ok then report('WEATHER_CAMERA_ERROR|'..tostring(why));return end
   tick()
  end)
 end
 report('WEATHER_CAMERA_READY|kind='..camera.kind..'|layers='..count..'|areas='..#areas..'|emitters='..#emitters
        ..'|local_cosmetic=true')
 tick()
end

return function(env)
 local valid,report=assert(env.valid),assert(env.report)
 local descriptors=assert(env.descriptors)
 local states={}
 local drawnStates={}
 local cameraStates={}
 local clear=suppress_weather(env)
 return function(context,pc)
  clear(context,pc)
  if not valid(context) or not valid(pc) or not pc:IsLocalPlayerController() then return end
  local world=context:GetWorld()
  if not valid(world) or pc:GetWorld():GetAddress()~=world:GetAddress() then return end
  local descriptor=nil
  for _,row in pairs(descriptors)do
   if (row.weather or row.weather_drawn~=nil or row.weather_camera~=nil) and context:GetFullName():find(row.world,1,true)then
    assert(not descriptor,'weather_2026_ambiguous_world');descriptor=row
   end
  end
  if not descriptor then return end
  local weather=descriptor.weather
  if descriptor.weather_off then return end
  local key=descriptor.world..'|'..string.format('%x',world:GetAddress())
  local camera=descriptor.weather_camera
  if camera~=nil and not cameraStates[key] then
   cameraStates[key]=true
   -- A map shows one kind of weather: the export never sends weather_camera beside the others.
   local ok,why=true,'weather_camera_beside_other_weather'
   if weather==nil and descriptor.weather_drawn==nil then ok,why=pcall(configure_camera,descriptor,world,context,pc,env) else ok=false end
   if not ok then report('WEATHER_CAMERA_ERROR|'..tostring(why)) end
  end
  if descriptor.weather_drawn~=nil and not drawnStates[key] then
   drawnStates[key]=true
   local ok,why=pcall(configure_drawn,descriptor,world,context,pc,env)
   if not ok then report('WEATHER_DRAWN_ERROR|'..tostring(why)) end
  end
  if weather==nil then return end
  assert(type(weather)=='table','weather_2026_invalid_descriptor')
  local kind=weather.kind
  local sand=kind=='sand'
  local windOnly=kind=='wind'
  local lightingOnly=kind=='lighting'
  assert(sand or windOnly or lightingOnly or kind=='snow' or kind=='rain' or kind=='ash','weather_2026_unknown_kind')
  local count=type(weather.actors)=='table' and #weather.actors or 0
  assert((lightingOnly and count==0 and weather.lighting~=nil) or
         (not lightingOnly and count>=1 and count<=64),'weather_2026_actor_contract')
  if states[key]then return end
  local boxes=exclusion_boxes(weather.exclusions)
  assert(weather.fade_when_camera_inside==nil or type(weather.fade_when_camera_inside)=='boolean',
         'weather_camera_fade_requires_boolean')
  if lightingOnly then
   configure_lighting(weather.lighting,descriptor,world,valid)
   states[key]=true
   report('WEATHER_2026_READY|kind=lighting|groups=0|local_cosmetic=true')
   return
  end
  local density=number(weather.density,0,1,1)
  local active=math.floor(count*density+.5)
  local speed=number(weather.speed,0,10000,sand and 600 or kind=='rain' and 1600 or kind=='ash' and 110 or windOnly and 240 or 280)
  local windX,windY
  if weather.wind~=nil then
   local wind=weather.wind
   assert(type(wind)=='table' and #wind==2,'weather_wind_requires_xy')
   windX=number(wind[1],-10000,10000)
   windY=number(wind[2],-10000,10000)
  end
  local tint
  local c=weather.tint
  if c==nil then c=weather.color end
  if c~=nil then
   assert(type(c)=='table' and #c==3,'weather_color_requires_linear_rgb')
   tint={X=number(c[1],0,1),Y=number(c[2],0,1),Z=number(c[3],0,1)}
  end
  local wanted={}
  for n,row in ipairs(weather.actors)do
   assert(type(row)=='table' and type(row.actor)=='string' and row.actor:match('^[%w_]+$')
          and row.index==n-1,'weather_2026_actor_identity')
   local full='StaticMeshActor '..descriptor.world..'PersistentLevel.'..row.actor
   assert(not wanted[full],'weather_2026_repeated_actor');wanted[full]=row.index
  end
  local clouds={}
  for _,actor in ipairs(FindAllOf('StaticMeshActor')or{})do
   if valid(actor)and actor:GetWorld():GetAddress()==world:GetAddress()then
    local name=actor:GetFullName()
    local index=wanted[name]
    if index~=nil then
     assert(not actor.bReplicates and valid(actor.StaticMeshComponent) and actor.StaticMeshComponent:GetCollisionEnabled()==0,'weather_2026_requires_nonreplicated_cosmetic_actor')
     clouds[#clouds+1]={actor=actor,index=index}
     wanted[name]=nil
    end
   end
  end
  if #clouds~=count then
   -- Map downloads can replace a level before the next Starter package
   -- supplies its matching descriptor.
   states[key]=true
   report('WEATHER_2026_UNAVAILABLE|map='..descriptor.name..'|reason=missing_cooked_actors')
   return
  end
  configure_lighting(weather.lighting,descriptor,world,valid)
  local parameters={}
  for i in ipairs(boxes)do
   local prefix='WeatherBox'..i..'_'
   parameters[i]={center=FName(prefix..'Center'),half=FName(prefix..'Half'),axis=FName(prefix..'Axis')}
  end
  for _,cloud in ipairs(clouds)do
   local enabled=math.floor((cloud.index+1)*active/count)>math.floor(cloud.index*active/count)
   if enabled then
    local mesh=cloud.actor.StaticMeshComponent
    if tint then mesh:SetVectorParameterValueOnMaterials(FName('WeatherColor'),tint) end
    for i,box in ipairs(boxes)do
     local names=parameters[i]
     mesh:SetVectorParameterValueOnMaterials(names.center,box.center)
     mesh:SetVectorParameterValueOnMaterials(names.half,box.half)
     mesh:SetVectorParameterValueOnMaterials(names.axis,box.axis)
    end
   else
    cloud.actor:SetActorHiddenInGame(true)
   end
   cloud.enabled=enabled
  end
  local fade=weather.fade_when_camera_inside and #boxes>0 and active>0 and camera_fade(boxes,clouds,valid)
  local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics');assert(valid(statics))
  states[key]=true;local last=nil;local ticks=0
  local function tick()
   ExecuteInGameThreadWithDelay(50,function()
    if not valid(context)or not valid(pc)or not valid(world)then return end
    if context:GetWorld():GetAddress()~=world:GetAddress()or pc:GetWorld():GetAddress()~=world:GetAddress()then return end
    local ok,why=pcall(function()
     env.scope()
     local manager=pc.PlayerCameraManager;if not valid(manager)then return end
     local p=manager:GetCameraLocation();local now=statics:GetTimeSeconds(context)
     local dt=last and math.max(0,math.min(now-last,1))or 0;last=now
     if fade then fade(p,dt) end
     for _,cloud in ipairs(clouds)do
      assert(valid(cloud.actor),'weather_2026_owned_actor_lost')
      if cloud.enabled then
      local x,y,z,yaw
      if not sand then
       local old=cloud.z or(p.Z-1900+(cloud.index+.5)*4500/count)
       local fall=windOnly and 0 or speed*(180+(cloud.index*37)%201)/280
       z=p.Z-1900+((old-fall*dt-(p.Z-1900))%4500);cloud.z=z
       local dx=now*(windX or (windOnly and speed or 240+(cloud.index*7)%220))+(cloud.index*317)%8000
       local dy=now*(windY or (windOnly and 0 or -110+(cloud.index*11)%180))+(cloud.index*683)%8000
       x=math.floor((p.X-dx)/8000+.5)*8000+dx;y=math.floor((p.Y-dy)/8000+.5)*8000+dy;yaw=(cloud.index%4)*90
      else
       local drift=now*(windX or speed)
       local crosswind=now*(windY or 0)
       x=math.floor((p.X-drift)/25000)*25000+drift+(cloud.index-3)*25000
       y=math.floor((p.Y-crosswind)/100000+.5)*100000+crosswind;z=p.Z-5000;yaw=0
      end
      assert(cloud.actor:K2_TeleportTo({X=x,Y=y,Z=z},{Pitch=sand and 90 or 0,Yaw=yaw,Roll=0}),'weather_2026_move_failed')
      end
     end
     ticks=ticks+1
     if ticks%200==0 then report('WEATHER_2026_SAMPLE|kind='..weather.kind..'|ticks='..ticks)end
    end)
    if not ok then report('WEATHER_2026_ERROR|'..tostring(why));return end
    tick()
   end)
  end
  report('WEATHER_2026_READY|kind='..kind..'|groups='..active..'|local_cosmetic=true');tick()
 end
end

end)()
return function(env)
 local original=originalFactory(env);local newer=mapWeatherFactory(env)
 return function(...) original(...);newer(...) end
end
