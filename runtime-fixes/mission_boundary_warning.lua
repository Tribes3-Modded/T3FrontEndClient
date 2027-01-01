-- Local HUD notices share one ClientMessage hook. No match state is changed.
return function(env)
 local valid,scope,report=assert(env.valid),assert(env.scope),assert(env.report)
 local now=env.now or os.time
 local state
 local prefix='T3MissionWarning'
 local max_vertices=32
 local out_of_bounds='OUT OF BOUNDS  ·  RETURN TO THE PLAY AREA'
 local flag_grace='RETURN TO THE FLAG AREA  ·  FLAG RETURN TIMER ACTIVE'
 local player_grace_format='OUT OF BOUNDS  ·  RETURN WITHIN %d s'
 local flag_messages={
  t3flagboundarydrop='FLAG DROPPED AT THE MISSION BOUNDARY',
  t3flagboundaryreturn='FLAG RETURNED HOME  ·  OUT OF BOUNDS',
 }
 local hook_attempted=false
 local function same(a,b)
  return a~=nil and b~=nil and valid(a) and valid(b)
     and a:GetAddress()==b:GetAddress() and a:GetFullName()==b:GetFullName()
 end
 local function tagged(actor,name)return actor:ActorHasTag(FName(prefix..name))end
 local function signature(path,fields)
  local fn=StaticFindObject(path)
  assert(valid(fn) and fn:GetFullName()=='Function '..path,'boundary_warning_function_required='..path)
  local count=0
  fn:ForEachProperty(function(prop)
   count=count+1
   local field=assert(fields[count],'boundary_warning_signature_changed='..path)
   assert(prop:GetFullName()==field[2]..' '..path..':'..field[1] and prop:GetOffset_Internal()==field[3],
          'boundary_warning_signature_changed='..path)
  end)
  assert(count==#fields,'boundary_warning_signature_changed='..path)
 end
 local function numbered(actor,prefix,min)
  local number
  for i=min,max_vertices do
   if tagged(actor,prefix..i)then
    assert(not number,'ambiguous_boundary_warning_marker')
    number=i
   end
  end
  return assert(number,'missing_boundary_warning_marker')
 end
 local function point(actor)
  local p=actor:K2_GetActorLocation()
  for _,axis in ipairs({'X','Y','Z'})do
   assert(type(p[axis])=='number' and math.abs(p[axis])<=1e7,'invalid_boundary_warning_location')
  end
  return {X=p.X,Y=p.Y,Z=p.Z}
 end
 local function cross(ax,ay,bx,by)return ax*by-ay*bx end
 local function next_index(i,vertices)return i%#vertices+1 end
 local function contains(zone,p)
  if (zone.floor and p.Z<zone.floor) or (zone.ceiling and p.Z>zone.ceiling) then return false end
  local vertices,inside=zone.vertices,false
  for i,a in ipairs(vertices)do
   local b=vertices[next_index(i,vertices)]
   local side=cross(b.X-a.X,b.Y-a.Y,p.X-a.X,p.Y-a.Y)
   if side==0 and p.X>=math.min(a.X,b.X) and p.X<=math.max(a.X,b.X)
      and p.Y>=math.min(a.Y,b.Y) and p.Y<=math.max(a.Y,b.Y) then return true end
   if (a.Y>p.Y)~=(b.Y>p.Y) and (side>0)==(b.Y>a.Y) then inside=not inside end
  end
  return inside
 end
 local function crossed_notch(zone,a,b)
  -- The endpoints may both be in bounds on a fast pass through a concave notch.
  local dx,dy=b.X-a.X,b.Y-a.Y
  if dx==0 and dy==0 then return false end
  local vertices,cuts=zone.vertices,{0,1}
  for i,c in ipairs(vertices) do
   local d=vertices[next_index(i,vertices)]
   local ex,ey=d.X-c.X,d.Y-c.Y
   local denominator=cross(dx,dy,ex,ey)
   if denominator~=0 then
    local t=cross(c.X-a.X,c.Y-a.Y,ex,ey)/denominator
    local u=cross(c.X-a.X,c.Y-a.Y,dx,dy)/denominator
    if t>0 and t<1 and u>=0 and u<=1 then cuts[#cuts+1]=t end
   end
  end
  table.sort(cuts)
  for i=2,#cuts do
   if cuts[i]-cuts[i-1]>1e-7 then
    local t=(cuts[i-1]+cuts[i])/2
    if not contains(zone,{X=a.X+t*dx,Y=a.Y+t*dy,Z=a.Z+t*(b.Z-a.Z)}) then return true end
   end
  end
  return false
 end
 local function read_zone(world)
  local cue
  for _,actor in ipairs(FindAllOf('AmbientSound') or {})do
   if valid(actor) and same(actor:GetWorld(),world) and (tagged(actor,'Cue') or tagged(actor,'FilteredCue'))then
    assert(not cue,'duplicate_boundary_warning_cue')
    cue=actor
   end
  end
  if not cue then return end
  local component=cue.AudioComponent
  assert(valid(component) and same(component:GetOwner(),cue) and valid(component.Sound),
         'boundary_warning_cue_required')
  local size=numbered(cue,'Count',3)
  local zone={vertices={},cue=cue,audio=component,character=StaticFindObject('/Script/Valhalla.ValCharacter')}
  local filtered=tagged(cue,'FilteredCue')
  local foot,vehicle=tagged(cue,'WarnFoot'),tagged(cue,'WarnVehicle')
  assert(filtered~=tagged(cue,'Cue') and (filtered and foot~=vehicle or not filtered and not foot and not vehicle),
         'invalid_boundary_warning_audience')
  if filtered then
   signature('/Script/Engine.Actor:GetAttachParentActor',{{'ReturnValue','ObjectProperty',0}})
   signature('/Script/Engine.PrimitiveComponent:GetCollisionObjectType',{{'ReturnValue','ByteProperty',0}})
   zone.audience=foot and 'foot' or 'vehicle'
   zone.pawn=StaticFindObject('/Script/Engine.Pawn')
   zone.primitive=StaticFindObject('/Script/Engine.PrimitiveComponent')
   zone.wheeled=StaticFindObject('/Script/ChaosVehicles.WheeledVehiclePawn')
   assert(valid(zone.character) and valid(zone.pawn) and valid(zone.primitive),
          'boundary_warning_audience_types_required')
  end
  for _,actor in ipairs(FindAllOf('TargetPoint') or {})do
   if valid(actor) and same(actor:GetWorld(),world) and tagged(actor,'')then
    if tagged(actor,'Floor') or tagged(actor,'Ceiling')then
     local cap=tagged(actor,'Floor') and 'floor' or 'ceiling'
     assert(not zone[cap],'duplicate_boundary_warning_cap')
     zone[cap]=point(actor).Z
    else
     local i=numbered(actor,'Vertex',1)
     assert(i<=size and not zone.vertices[i],'duplicate_boundary_warning_vertex')
     zone.vertices[i]=point(actor)
    end
   end
  end
  for i=1,size do assert(zone.vertices[i],'missing_boundary_warning_vertex') end
  assert(tagged(cue,'Floor')==(zone.floor~=nil) and tagged(cue,'Ceiling')==(zone.ceiling~=nil),
         'missing_boundary_warning_cap')
  assert(not zone.floor or not zone.ceiling or zone.floor<zone.ceiling,'invalid_boundary_warning_height')
  return zone
 end
 local function is_vehicle(zone,world,actor)
  if not valid(actor) or not same(actor:GetWorld(),world) or not actor:IsA(zone.pawn) then return false end
  if valid(zone.wheeled) and actor:IsA(zone.wheeled) then return true end
  local root=actor.RootComponent
  return valid(root) and root:IsA(zone.primitive) and same(root:GetOwner(),actor) and root:GetCollisionObjectType()==6
 end
 local function boundary_actor(zone,world,pawn,pc)
  -- The TA driver and passenger are Engine.Character pawns, not wheeled
  -- vehicles. Sample the same verified hull as the host for either seat.
  if env.crewHull then
   local ok,car=pcall(env.crewHull,pc,pawn)
   if ok and valid(car) and same(car:GetWorld(),world) then return car,'vehicle' end
  end
  if not zone.audience then return pawn end
  if pawn:IsA(zone.character) then
   local parent=pawn:GetAttachParentActor()
   if is_vehicle(zone,world,parent) then return parent,'vehicle' end
   return pawn,'foot'
  end
  if is_vehicle(zone,world,pawn) then return pawn,'vehicle' end
 end
 local function detach(row)
  if row and row.label and valid(row.label)then row.label:RemoveFromParent()end
  if row then row.label,row.text=nil,nil end
 end
 local function canvas(world,owner)
  local cls=StaticFindObject('/Script/UMG.CanvasPanel')
  if not valid(cls)then return end
  for _,overlay in ipairs(FindAllOf('UI_Game_Overlays_C') or {})do
   if valid(overlay) and overlay:GetFullName():find('/Engine/Transient.',1,true)
      and same(overlay:GetWorld(),world) and (not owner or same(overlay:GetOwningPlayer(),owner))then
    local child=overlay.Flags
    if owner and not valid(child) then child=overlay.Players end
    local parent=valid(child) and child:GetParent() or nil
    for _=1,12 do
     if not valid(parent)then break end
     if parent:IsA(cls)then return parent,overlay end
     parent=parent:GetParent()
    end
   end
  end
 end
 local function show(row,text)
  local panel,overlay=canvas(row.world,row.owner)
  if not panel then detach(row);return end
  if valid(row.label) and same(row.label:GetParent(),panel)then
   if row.text~=text then row.label:SetText(FText(text));row.text=text end
   return
  end
  detach(row)
  local cls=StaticFindObject('/Script/UMG.TextBlock')
  assert(valid(cls),'boundary_warning_text_block_required')
  local label=StaticConstructObject(cls,overlay)
  assert(valid(label),'boundary_warning_create_failed')
  row.label,row.text=label,text
  label:SetText(FText(text))
  label:SetColorAndOpacity({SpecifiedColor={R=1,G=0.65,B=0.19,A=1},ColorUseRule=0})
  label:SetShadowColorAndOpacity({R=0,G=0,B=0,A=0.95})
  label:SetShadowOffset({X=2,Y=2})
  label:SetVisibility(4) -- SelfHitTestInvisible
  local slot=panel:AddChildToCanvas(label)
  assert(valid(slot),'boundary_warning_canvas_slot_required')
  -- Keep safety warnings below the match-start announcement. Team news has its own lower label.
  local anchor={X=0.5,Y=row.anchor or (row.owner and 0.70 or 0.36)}
  slot:SetAnchors({Minimum=anchor,Maximum=anchor})
  slot:SetAlignment({X=0.5,Y=0.5})
  slot:SetAutoSize(true)
  slot:SetPosition({X=0,Y=0})
  slot:SetZOrder(50)
 end
 -- FIX(confirmed-team-switch) #566
 -- Depends on: the host's confirmed T3TeamSwitch sequence per world and the local HUD canvas.
 -- The recipient may be respawning, or watching a teammate switch. Never infer a move from a pawn.
 local schedule
 local function team_switch(row,message)
  local text=message and message:get()
  if not text then return end
  if type(text)~='string' then text=text:ToString() end
  if type(text)~='string' or #text>108 then return end
  local seq,side,name=text:match('^([1-9][0-9]*)|([AB])|(.+)$')
  if not seq or #seq>9 or #name>96 or name:find('[%z\1-\31\127<>|]') or name:find('^ ')
     or name:find(' $') or not utf8.len(name) then return end
  local number=tonumber(seq)
  if number<=row.sequence then return end
  row.sequence=number
  local team=row.team or {world=row.world,owner=row.pc}
  team.line,team.expires=name..' switched to Team '..side,now()+4
  row.team=team
  schedule(row)
 end
 local function clear_news(row,key)
  if row and row[key] then
   pcall(detach,row[key])
   row[key]=nil
  end
 end
 local function clear_all_news(row)
  clear_news(row,'team')
  clear_news(row,'station')
  clear_news(row,'wait')
 end
 local function update_news(row,key,ps)
  local item=row[key]
  if item and (now()>=item.expires or not same(ps:GetWorld(),row.world)
      or not pcall(show,item,item.line)) then clear_news(row,key) end
 end
 -- FIX(station-lock-notice) #1123, T3BackEndServer#1103: show a short countdown only to the
 -- player whose own touch was refused. Never draw server text or start another timer.
 -- Depends on: inventoryClock validating the local pack viewer and reading the host's match clock.
 local function remaining(row,item,fresh)
  if row.ps.r_bDead==true or not same(row.pc.Pawn,item.pawn) or not same(item.pawn:GetWorld(),row.world)
     or not same(row.ps:GetWorld(),row.world) then return end
  local clock=env.inventoryClock(row.pc,item.map)
  if type(clock)~='number' then return end
  local ms=clock*1000
  if ms>=item.sent-250 and ms<item.deadline and (not fresh or ms<item.sent+2000) then
   return math.ceil((item.deadline-math.max(ms,item.sent))/1000)
  end
 end
 local function station_wait(row,message)
  local text=message:get()
  if type(text)~='string' then text=text:ToString() end
  if type(text)~='string' or #text>154 then return end
  local map,sent,deadline=text:match('^([%w_%-]+)|(%d+)|(%d+)$')
  if not map or #map>128 or #sent>11 or #deadline>12 then return end
  sent,deadline=tonumber(sent),tonumber(deadline)
  if sent<=(row.waitSent or -1) or deadline<=sent or deadline-sent>120000 then return end
  local item={world=row.world,owner=row.pc,anchor=0.54,pawn=row.pc.Pawn,map=map,sent=sent,deadline=deadline}
  local ok,left=pcall(remaining,row,item,true)
  if not ok or not left then return end
  clear_news(row,'wait')
  row.waitSent=sent
  item.expires,item.ticks=now()+4,40
  row.wait=item
  schedule(row)
 end
 local function tick(row)
  local pc,ps,zone=row.pc,row.ps,row.zone
  if not valid(pc) or not valid(ps) or not pc:IsLocalPlayerController() or not same(pc.PlayerState,ps)
     or not same(pc:GetWorld(),row.world)then
   clear_all_news(row);detach(row);return false
  end
  update_news(row,'team',ps)
  update_news(row,'station',ps)
  if row.wait then
   local ok,left=pcall(remaining,row,row.wait)
   if ok and left and row.wait.ticks>0 then
    row.wait.ticks=row.wait.ticks-1
    row.wait.line=('Inventory station ready in %d s'):format(left)
    update_news(row,'wait',ps)
   else clear_news(row,'wait') end
  end
  if not zone and not row.flag_notices then return row.team~=nil or row.station~=nil or row.wait~=nil end
  local pawn=pc.Pawn
  if not valid(pawn) or not same(pawn:GetWorld(),row.world) or ps.r_bDead==true then
   row.pawn,row.warning_actor,row.last,row.hold,row.notice,row.grace=nil,nil,nil,nil,nil,nil
   row.player_grace=nil
   if ps.r_bDead==true then row.character,row.entered=nil,nil end
   detach(row);return true
  end
  if not same(row.pawn,pawn)then
   row.pawn,row.warning_actor,row.last,row.hold=pawn,nil,nil,nil
   detach(row)
  end
  local warning
  if zone and valid(zone.cue) and same(zone.cue:GetWorld(),row.world)then
   -- Like Tribes 2, warn only after leaving: a life that starts outside (a spawn bunker beyond the
   -- source mission area) stays quiet until the player has been inside once, on foot or mounted.
   if valid(zone.character) and pawn:IsA(zone.character) and not same(row.character,pawn) then
    if row.character then row.notice,row.grace=nil,nil end
    row.character,row.entered=pawn,nil
   end
   local actor,audience=boundary_actor(zone,row.world,pawn,pc)
   local at=actor and point(actor)
   local inside=at and contains(zone,at)
   if inside then row.entered=true end
   local sampled=actor
   if zone.audience and zone.audience~=audience then sampled=nil end
   if not same(row.warning_actor,sampled) then
    row.warning_actor,row.last,row.hold=sampled,nil,nil
   end
   if sampled then
    if row.last and row.inside and (not inside or crossed_notch(zone,row.last,at))then
     if inside then row.hold=now()+3 end
     assert(valid(zone.audio) and same(zone.audio:GetOwner(),zone.cue),'boundary_warning_cue_changed')
     zone.audio:Play(0)
     report('MISSION_BOUNDARY_WARNING|crossed=true')
    end
    row.last,row.inside=at,inside
    if row.entered and (not inside or row.hold and now()<row.hold) then warning=out_of_bounds end
   end
  end
  if row.grace then warning=flag_grace end
  local player_grace=row.player_grace
  if player_grace then
   local seconds=math.ceil(player_grace.expires-now())
   if seconds>0 and same(player_grace.pawn,pawn) then warning=player_grace_format:format(seconds)
   else row.player_grace=nil end
  end
  local notice=row.notice
  if notice and now()<notice.expires then warning=notice.text else row.notice=nil end
  if warning then show(row,warning) else detach(row)end
  return true
 end
 local function has_flag_limits(world)
  for _,marker in ipairs(FindAllOf('TargetPoint') or {})do
   if valid(marker) and same(marker:GetWorld(),world)
      and (marker:ActorHasTag(FName('T3MissionFlagMin')) or marker:ActorHasTag(FName('T3MissionFlagPolygon')))then
    return true
   end
  end
  return false
 end
 local function hook_notices()
  if not hook_attempted then
   hook_attempted=true
   local installed,why=pcall(function()
    local path='/Script/Engine.PlayerController:ClientMessage'
    signature(path,{{'S','StrProperty',0},{'Type','NameProperty',16},{'MsgLifeTime','FloatProperty',24}})
    local pre,post=RegisterHook(path,function()end,function(context,message,kind)
     local row=state
     if not row then return end
     local ok,problem=pcall(function()
      scope()
      local pc=context:get()
      if not same(pc,row.pc) or not same(pc:GetWorld(),row.world) or not pc:IsLocalPlayerController()
         or not same(pc.PlayerState,row.ps) then return end
      local tag=kind:get():ToString():lower()
      local visual=tag=='t3vehicleposev1' or tag=='t3vehicleshapev1' or tag=='t3vehiclespawnv1' or tag=='t3vehiclewreckv1'
                   or tag=='t3vehiclepadv1' or tag=='t3vehicleshotv1' or tag=='t3vehicleboardv1'
                   or tag=='t3lightningstrikev1' or tag=='t3forcefieldrulesv1' or tag=='t3inventoryvisitv1' or tag=='t3generatorpanelsv1' or tag=='t3turretaimv1'
      if row.visualsOnly and not visual then return end
      if visual or tag=='t3vehiclehullv1' or tag=='t3vehiclestationv1' or tag=='t3inheritancev1' then
       local receive=env.crewHealth
       -- FIX(inheritance-receipts) #551
       -- Depends on: the local controller, state and world checks surrounding this player-only dispatch.
       if tag=='t3inheritancev1' then receive=env.inheritanceReceipt end
       if tag=='t3vehiclestationv1' then receive=env.stationReply end
       if tag=='t3vehicleshapev1' then receive=env.vehicleShape end
       if tag=='t3vehiclespawnv1' or tag=='t3vehicleposev1' then receive=env.vehicleSpawn end
       if tag=='t3vehiclewreckv1' then receive=env.vehicleWreck end
       if tag=='t3vehiclepadv1' then receive=env.vehiclePad end
       if tag=='t3vehicleboardv1' then receive=env.vehicleBoard end
       if tag=='t3vehicleshotv1' then receive=env.vehicleShot end
       -- FIX(force-field-client-rules) T3BackEndServer#995: the lobby's force field rules, sent once by the host.
       -- Depends on: powered_shields.lua notify() sending 'players=..|shots=..' as T3ForceFieldRulesV1.
       if tag=='t3forcefieldrulesv1' then receive=env.forceFieldRules end
       -- FIX(t2-lightning-client) T3BackEndServer#1283: host lightning strike notice for players and spectators.
       -- Depends on: host/lua/lightning.lua sending T3LightningStrikeV1 and lua/client.lua passing lightningStrike.
       if tag=='t3lightningstrikev1' then receive=env.lightningStrike end
       -- FIX(inventory-visit-playback) #642. Only this world's local controller can receive a station visit.
       -- Depends on: the host sending T3InventoryVisitV1 only for accepted visits.
       if tag=='t3inventoryvisitv1' then receive=env.inventoryVisit end
       -- FIX(generator-panel-events) #641
       -- Depends on: the optional, server-only visual notice reaching players and spectators.
       if tag=='t3generatorpanelsv1' then receive=env.generatorPanels end
       -- FIX(base-turret-idle-pose) #1012
       -- Depends on: the Starter's checked pack viewer accepting this visual-only message.
       if tag=='t3turretaimv1' then receive=env.turretTarget end
       if receive and same(row.ps:GetWorld(),row.world) then
        local text=message:get()
        if type(text)~='string' then text=text:ToString() end
        receive(pc,text,tag)
       end
       return
      end
      -- FIX(station-class-off-notice) #1116, T3BackEndServer#1230: display a fixed local message even
      -- when the failed swap left this player dead. Never reuse the boundary or team switch label.
      -- Depends on: the host sending the off token once and the existing local world and controller checks.
      if tag=='t3stationclassoffv1' then
       if row.stationTold or not same(row.ps:GetWorld(),row.world) then return end
       local token=message:get()
       if type(token)~='string' then token=token:ToString() end
       if token=='off' then
        row.stationTold=true
        row.station={world=row.world,owner=pc,anchor=0.62,expires=now()+6,
                     line='Station class change is off for the rest of this match.'}
        schedule(row)
       end
       return
      end
      if tag=='t3inventorylockv1' then station_wait(row,message);return end
      if tag=='t3teamswitch' then
       if same(row.ps:GetWorld(),row.world) then team_switch(row,message) end
       return
      end
      if tag=='t3boundaryplayer' then
       if not row.zone then return end
       local text=message:get()
       if type(text)~='string' then text=text:ToString() end
       if text=='Back in the play area.' then
        row.player_grace=nil
       else
        -- The host sends rounded seconds in its legacy ClientMessage text.
        local seconds=tonumber(text:match('^OUT OF BOUNDS  ·  RETURN WITHIN (%d%d?) s$'))
        if seconds and seconds>=1 and seconds<=60 and valid(pc.Pawn) and row.ps.r_bDead~=true then
         row.player_grace={pawn=pc.Pawn,expires=now()+seconds}
        end
       end
       return
      end
      if not row.flag_notices then return end
      local text=flag_messages[tag]
      if text then
       row.grace=nil
       row.notice={text=text,expires=now()+4}
       report('MISSION_FLAG_LIMIT_NOTICE_RECEIVED')
      elseif tag=='t3flagboundarygrace' then
       row.grace=true
       row.notice=nil
       report('MISSION_FLAG_LIMIT_GRACE_NOTICE_RECEIVED')
      elseif tag=='t3flagboundarygracecleared' then
       row.grace=nil
       report('MISSION_FLAG_LIMIT_GRACE_NOTICE_CLEARED')
      end
     end)
     if not ok then report('MISSION_FLAG_LIMIT_HUD_UNAVAILABLE|'..tostring(problem):sub(1,260)) end
    end)
    assert(type(pre)=='number' and type(post)=='number','boundary_flag_notice_hook_required')
   end)
   if not installed then report('MISSION_FLAG_LIMIT_HUD_UNAVAILABLE|'..tostring(why):sub(1,260)) end
  end
 end
 schedule=function(row)
  if row.scheduled then return end
  local handle=ExecuteInGameThreadWithDelay(100,function()
   if state~=row then return end
   row.scheduled=false
   local ok,why=pcall(function()
    scope()
    if tick(row)then schedule(row)end
   end)
   if not ok then clear_all_news(row);detach(row);report('MISSION_BOUNDARY_WARNING_UNAVAILABLE|'..tostring(why):sub(1,300))end
  end)
  assert(type(handle)=='number','boundary_warning_timer_required')
  row.scheduled=true
 end
 return function(pc,ps,visualsOnly)
  if not valid(pc) or not valid(ps) or not pc:IsLocalPlayerController() or not same(pc.PlayerState,ps)then return end
  local world=pc:GetWorld()
  if not valid(world)then return end
  if state and state.visualsOnly==visualsOnly and same(state.pc,pc) and same(state.ps,ps) and same(state.world,world)then return end
  local sequence=state and same(state.world,world) and state.sequence or 0
  clear_all_news(state)
  detach(state)
  state={pc=pc,ps=ps,world=world,sequence=sequence,visualsOnly=visualsOnly}
  local ok,why=pcall(function()
   scope()
   hook_notices()
   if visualsOnly or env.boundary_warnings==false then return end
   local read,zone=pcall(read_zone,world)
   if read then state.zone=zone
   else report('MISSION_BOUNDARY_WARNING_UNAVAILABLE|'..tostring(zone):sub(1,300))end
   state.flag_notices=has_flag_limits(world)
   if state.zone or state.flag_notices then schedule(state)end
   if state.zone then report('MISSION_BOUNDARY_WARNING_READY')end
  end)
  if not ok then report('MISSION_BOUNDARY_WARNING_UNAVAILABLE|'..tostring(why):sub(1,300))end
 end
end
