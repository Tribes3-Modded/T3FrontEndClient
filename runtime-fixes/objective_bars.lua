-- TA's objective overlay (#692): the name, shield bar and health bar that TrGameObjective.PostRenderFor draws over a
-- base objective through TrHUD.DrawHealthBar and DrawMarkerText, shown only while the player aims at it
-- (DeadManWalking, Dec 21: "two bars, shield on top and health under it", only when aiming at the target).
-- Values from Parting Gifts TribesGame.u defaults (read Dec 21):
--   Default__TrGameObjective: m_fObjectiveHealthBarWidth 75, Height 10, PlacementY 30, m_fObjectiveShieldBarPlacementY
--     36, m_fObjectiveNamePlacementY -40, m_bPostRenderForEnemy True. TrPowerGenerator: bar width 150, MarkerOffset
--     96. TrDeployable_BaseTurret: MarkerOffset 130, m_bUsesShieldHealth, m_ShieldMaxHealth 1000. TrDeployable (radar
--     sensor): MarkerOffset 96; TrDeployable_RadarSensor: m_bUsesShieldHealth. m_sScreenName "Generator", "Base
--     Turret", "Radar Sensor".
--   Default__TrHUD: ColorFriend (119,186,255), ColorEnemy (248,83,83), ObjectiveInfoMaxDist 20000;
--     m_OverheadNumberColorShieldMax (83,83,255), TA's shield colour.
-- The two placements are 6 apart; the shield bar sits directly above the health bar, 6 tall, as DeadManWalking
-- described TA. The vehicle station (TrVehicleStation: 4000 health, m_bPostRenderForEnemy, m_sScreenName "Vehicle
-- Station", TrStation MarkerOffset 48, no shield health) draws its health from its hidden retail radar
-- (T3BackEndServer#947, client-station-radar), aimed through the station's own client pack collision.
-- Health and shield are the replicated retail actor's own native GetHealth/GetHealthMax and GetShields/GetShieldsMax
-- (TribesRivals.exe); the host sends nothing for it. Local-only HUD: any failure hides the bars and logs once; it
-- never ends the match.
-- FIX(objective-health-bars) #692
-- Depends on: lua/client.lua binding each built pack generator, turret and radar with its pack collision components
-- and source transform; the retail objectives answering GetHealth/GetHealthMax on the client; a pack collision
-- component answering K2_LineTraceComponent; UI_Game_Overlays_C's canvas (as vehicle_hud.lua uses it).
return function(env)
 local valid,report=env.valid,env.report
 -- FIX(kept-object-identity) T3BackEndServer#1252, #1538: the bound objective, its collision components, the overlay,
 -- its widgets and the controller the frame loop follows are kept through env.keep, so valid() on each fails once its
 -- slot is another object: a gone objective draws no bar, a gone overlay is attached again.
 -- Depends on: client.lua's keep/valid pair.
 local keep=env.keep or function(o) return o end
 -- FIX(objective-bar-frame-loop) #715: lua/client.lua's client_tick runs once a second, so bars placed from it
 -- trailed the target and jumped when the view moved (DeadManWalking, test .010: "they should stay locked to the
 -- asset"). client_tick now only keeps a loop alive: it aims every 100 ms (the traces) and, while a bar is shown,
 -- reprojects that target's cached box every game-thread frame with no traces, so the cost stays flat.
 -- Depends on: ExecuteInGameThreadWithDelay(1, fn) running fn on the next game-thread tick (as the 25 ms ski and
 -- speed polls use it); without a timer the bars fall back to client_tick's once-a-second update.
 local schedule=env.schedule or function(ms,fn) return ExecuteInGameThreadWithDelay(ms,fn) end
 local clock=env.clock or os.clock
 local M={}
 M.ROLES={
  generator={name='Generator',width=150,marker=96,shield=false},
  base_turret={name='Base Turret',width=75,marker=130,shield=true},
  sensor={name='Radar Sensor',width=75,marker=96,shield=true},
  -- FIX(station-health-only) #876: no name or shield above a station, on foot or while riding.
  -- Depends on: the station's hidden radar supplying health and the draw pass hiding unused widgets.
  -- FIX(station-hud-strip) #876: use the CTF score bar's slim team accents at twice their brush size.
  -- Depends on: WBP_Game_ScoreBar_CTF Image_3 (friendly) and Image_147 (enemy), 32 x 2, opacity .25.
  -- The station uses that aspect ratio at 64 x 4 UI units. Generator dimensions are unmeasured.
  vehicle_station={width=64,height=4,marker=48,shield=false},
 }
 -- FIX(objective-bars-game-overlay-roles) #780: DeadManWalking prefers the game's own objective bar ("we prefer the
 -- retail health bar, it's cleaner", Dec 25). A role whose retail objective carries the game's overlay (generator,
 -- base turret, radar sensor: BP_OverlayWidget_*_C in a TopOverlayComponent, kept above the pack model by
 -- objective-overlay-kept) never binds here, so ours is never drawn for it; the role decides, never the map. The old
 -- check of whether the game's bar was on screen (objective-bars-yield-to-game) is gone: it asked the widget for its
 -- parts with UserWidget.GetWidgetFromName, which is plain C++, not a UFUNCTION, so UE4SS answered a TrivialObject,
 -- every read failed and both bars showed (GS01, test .003, Dec 25). The vehicle station has no overlay of the
 -- game's (its radar's is off, station-radar-overlay-off), so ours stays there.
 -- Depends on: the retail generator, base turret and radar sensor each carrying the game's overlay, and
 -- objective-overlay-kept keeping it shown above the pack model.
 -- FIX(station-radar-overlay-off) #780: the vehicle station is left out: its hidden radar's overlay is off (lua/client.lua
 -- hide_station_radar), so the game draws no bar there and ours stays.
 -- Depends on: hide_station_radar switching the radar's TopOverlayComponent off.
 M.GAME_OVERLAY={generator=true,base_turret=true,sensor=true}
 M.BAR_Y,M.BAR_HEIGHT=30,10
 M.SHIELD_HEIGHT=36-30
 M.NAME_Y=-40
 M.REACH_UNITS=20000  -- TrHUD.ObjectiveInfoMaxDist, TA units
 -- FIX(objective-bar-placement) #713: TA draws the bars below a marker raised by MarkerOffset, which put them across
 -- the target in UE5 (DeadManWalking, Dec 21, test .009: "needs to be moved up so it doesn't block the view of the
 -- target"; worst when zoomed, as a fixed world offset doesn't grow with the target on screen). The block now sits
 -- GAP UI units above the projected top of the target's collision box, at any distance and field of view, and
 -- never leaves the top of the screen (TOP_MARGIN keeps the name readable).
 -- Depends on: KismetSystemLibrary.GetComponentBounds answering each bound pack collision component, and
 -- PlayerController.ProjectWorldLocationToScreen; with no bounds the TA marker point is the top.
 M.GAP=6
 M.TOP_MARGIN=12-(-40)
 M.FRIEND={R=119/255,G=186/255,B=1,A=1}
 M.ENEMY={R=248/255,G=83/255,B=83/255,A=1}
 M.SHIELD={R=83/255,G=83/255,B=1,A=1}
 M.BACK={R=0,G=0,B=0,A=0.5}
 -- Linear brush colours from the same team accents for a missing or rebuilding HUD.
 local HUD_FRIEND={R=0,G=.174647,B=.846873,A=1}
 local HUD_ENEMY={R=.73791,G=0,B=.013702,A=1}
 local function finite(v) return type(v)=='number' and v==v and v>-math.huge and v<math.huge end
 local function fraction(value,max)
  if not finite(value) or not finite(max) or max<=0 then return 0 end
  return math.max(0,math.min(1,value/max))
 end
 -- The overlay's parts relative to the projected marker point, in UI units: an optional name and each bar as a
 -- background and a fill from its left edge. nil for a role TA draws no bar for.
 function M.layout(role,friendly,health,healthMax,shield,shieldMax,hudColour)
  local ta=M.ROLES[role]
  if not ta then return nil end
  local colour=friendly and M.FRIEND or M.ENEMY
  local left=-ta.width/2
  local parts={}
  if ta.name then parts.name={text=ta.name,y=M.NAME_Y,colour=colour} end
  -- Keep the bottom aligned with the model lift and collision clearance at every viewport scale.
  local height=ta.height or M.BAR_HEIGHT
  local h={x=left,y=M.BAR_Y+M.BAR_HEIGHT-height,width=ta.width,height=height,
           fill=fraction(health,healthMax)*ta.width,colour=colour,back=M.BACK}
  if role=='vehicle_station' then
   local c=hudColour or (friendly and HUD_FRIEND or HUD_ENEMY)
   h.colour=c
   h.back={R=c.R,G=c.G,B=c.B,A=.25}
  end
  parts.health=h
  if ta.shield and shieldMax~=nil then
   parts.shield={x=left,y=M.BAR_Y-M.SHIELD_HEIGHT,width=ta.width,height=M.SHIELD_HEIGHT,
                 fill=fraction(shield,shieldMax)*ta.width,colour=M.SHIELD}
  end
  return parts
 end
 -- TA's marker point: the source actor's location raised by its MarkerOffset (TA units, not draw scaled).
 -- FIX(station-hud-units) #876: frame.position is already in centimetres. Convert only the TA offset.
 -- Depends on: client.lua passing the same rule unit for the marker and TrHUD aim reach.
 function M.marker(role,frame,rule_cm)
  local ta=M.ROLES[role]
  if not ta or type(frame)~='table' or type(frame.position)~='table' or not finite(rule_cm) then return nil end
  local p=frame.position
  return {X=p[1],Y=p[2],Z=p[3]+ta.marker*rule_cm}
 end
 -- Where the overlay's origin goes (UI units), so the block's bottom (the health bar) sits GAP above the target's
 -- on-screen top. box={min=,max=} is the target's world box; its top is the highest projected top-face corner, as
 -- raising a point in front of the camera always moves it up the screen. project(point) answers {X,Y} or nil
 -- (behind the camera). Without a box (or no corner in front) the marker point stands in for the top.
 function M.anchor(box,marker,project)
  local top,left,right
  if type(box)=='table' and box.min and box.max then
   for _,x in ipairs({box.min.X,box.max.X}) do
    for _,y in ipairs({box.min.Y,box.max.Y}) do
     local s=project({X=x,Y=y,Z=box.max.Z})
     if s and finite(s.X) and finite(s.Y) then
      top=math.min(top or s.Y,s.Y);left=math.min(left or s.X,s.X);right=math.max(right or s.X,s.X)
     end
    end
   end
  end
  if not top and marker then
   local s=project(marker)
   if s and finite(s.X) and finite(s.Y) then top,left,right=s.Y,s.X,s.X end
  end
  if not top then return nil end
  return {X=(left+right)/2,Y=math.max(M.TOP_MARGIN,top-M.GAP-(M.BAR_Y+M.BAR_HEIGHT))}
 end
 -- The camera's forward vector from a rotator in degrees.
 function M.forward(rotation)
  local p,y=math.rad(rotation.Pitch),math.rad(rotation.Yaw)
  return {X=math.cos(p)*math.cos(y),Y=math.cos(p)*math.sin(y),Z=math.sin(p)}
 end
 -- The objective the aim ray hits first, and where. hit(entry,from,to) answers a point on its collision or nil;
 -- clear(entry,from,point) answers whether nothing else blocks the view to it.
 function M.aimed(entries,from,direction,reach,hit,clear)
  local to={X=from.X+direction.X*reach,Y=from.Y+direction.Y*reach,Z=from.Z+direction.Z*reach}
  local best,bestPoint,bestDistance
  for _,entry in pairs(entries) do
   local point=hit(entry,from,to)
   if point then
    local d=(point.X-from.X)^2+(point.Y-from.Y)^2+(point.Z-from.Z)^2
    if not bestDistance or d<bestDistance then best,bestPoint,bestDistance=entry,point,d end
   end
  end
  if best and clear(best,from,bestPoint) then return best,bestPoint end
 end

 local entries={}
 local reported={}
 local function note(key,line)
  if reported[key] then return end
  reported[key]=true
  pcall(report,line)
 end
 function M.bind(id,role,actor,components,frame,cm_per_unit,meshes,lift)
  -- A replacement using a game overlay or still missing collision must not inherit a station bar.
  if id~=nil then entries[id]=nil end
  if not M.ROLES[role] or not valid(actor) or type(components)~='table' or #components==0 then return end
  if M.GAME_OVERLAY[role] then note('game_role_'..role,'OBJECTIVE_BAR_GAME_ROLE|role='..role);return end
  local marker=M.marker(role,frame,cm_per_unit)
  if not marker then note('marker_'..role,'OBJECTIVE_BAR_UNAVAILABLE|role='..role..'|reason=marker');return end
  local held={}
  for i,c in ipairs(components) do held[i]=keep(c) or c end
  entries[id]={id=id,role=role,actor=keep(actor),components=held,marker=marker,meshes=meshes,lift=lift}
 end

 -- Native drawing: one name, two backgrounds and two fills, reused for whichever objective is aimed at.
 local overlay,panel,widgets,shownRole
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function remove()
  local old,canvas=widgets,panel
  widgets,panel,overlay,shownRole=nil,nil,nil,nil
  for _,w in pairs(old or {}) do
   pcall(function() if valid(w.widget) and same(w.widget:GetParent(),canvas) then w.widget:RemoveFromParent() end end)
  end
 end
 local function hide()
  for _,w in pairs(widgets or {}) do pcall(function() if valid(w.widget) then w.widget:SetVisibility(2) end end) end  -- Hidden
  shownRole=nil
 end
 local function canvas_of(widget,cls)
  local child=widget.Flags
  if not valid(child) then child=widget.Players end
  for _=1,12 do
   if not valid(child) then return end
   child=child:GetParent()
   if valid(child) and child:IsA(cls) then return child end
  end
 end
 local function attach(pc)
  local cls=StaticFindObject('/Script/UMG.CanvasPanel')
  local imageClass=StaticFindObject('/Script/UMG.Image')
  local textClass=StaticFindObject('/Script/UMG.TextBlock')
  assert(valid(cls) and valid(imageClass) and valid(textClass),'umg_classes')
  local world=pc:GetWorld()
  for _,candidate in ipairs(FindAllOf('UI_Game_Overlays_C') or {}) do
   if valid(candidate) and candidate:GetFullName():find('/Engine/Transient.',1,true)
      and same(candidate:GetWorld(),world) and same(candidate:GetOwningPlayer(),pc) then
    local parent=canvas_of(candidate,cls)
    if parent then panel,overlay=keep(parent),keep(candidate);break end
   end
  end
  assert(panel,'overlay_canvas')
  widgets={}
  local corner={X=0,Y=0}
  local function add(key,widget,z)
   assert(valid(widget),'widget_'..key)
   widget:SetVisibility(2)
   local slot=panel:AddChildToCanvas(widget)
   assert(valid(slot),'slot_'..key)
   slot:SetAnchors({Minimum=corner,Maximum=corner})
   slot:SetZOrder(z)
   widgets[key]={widget=keep(widget),slot=keep(slot)}
  end
  for _,key in ipairs({'healthBack','healthFill','shieldBack','shieldFill'}) do
   local image=StaticConstructObject(imageClass,overlay)
   add(key,image,key:find('Fill') and 9 or 8)
   widgets[key].slot:SetAutoSize(false)
   widgets[key].slot:SetAlignment({X=0,Y=0})
  end
  local name=StaticConstructObject(textClass,overlay)
  add('name',name,9)
  name:SetJustification(1)
  local font=name.Font
  font.Size=12
  name:SetFont(font)
  name:SetShadowColorAndOpacity({R=0,G=0,B=0,A=1})
  name:SetShadowOffset({X=1,Y=1})
  widgets.name.slot:SetAutoSize(true)
  widgets.name.slot:SetAlignment({X=0.5,Y=0.5})
 end
 local function place(key,x,y,width,height,colour)
  local w=widgets[key]
  if width<=0 then w.widget:SetVisibility(2);return end
  w.widget:SetColorAndOpacity(colour)
  w.slot:SetPosition({X=x,Y=y})
  w.slot:SetSize({X=width,Y=height})
  w.widget:SetVisibility(3)  -- HitTestInvisible
 end
 local function draw(pc,at,parts)
  if not (widgets and valid(panel) and valid(overlay) and same(overlay:GetOwningPlayer(),pc)
          and valid(widgets.name.widget) and same(widgets.name.widget:GetParent(),panel)) then
   remove()
   attach(pc)
  end
  local h=parts.health
  place('healthBack',at.X+h.x,at.Y+h.y,h.width,h.height,h.back)
  place('healthFill',at.X+h.x,at.Y+h.y,h.fill,h.height,h.colour)
  local s=parts.shield
  if s then
   place('shieldBack',at.X+s.x,at.Y+s.y,s.width,s.height,M.BACK)
   place('shieldFill',at.X+s.x,at.Y+s.y,s.fill,s.height,s.colour)
  else
   widgets.shieldBack.widget:SetVisibility(2)
   widgets.shieldFill.widget:SetVisibility(2)
  end
  local name=widgets.name
  if not parts.name then name.widget:SetVisibility(2);return end
  if name.text~=parts.name.text then name.widget:SetText(FText(parts.name.text));name.text=parts.name.text end
  name.widget:SetColorAndOpacity({SpecifiedColor=parts.name.colour,ColorUseRule=0})
  name.slot:SetPosition({X=at.X,Y=at.Y+parts.name.y})
  name.widget:SetVisibility(3)
 end

 -- The score HUD applies GetColorByName('Friendly'/'Enemy') to these two images. Read only the
 -- local player's current pair at aim time. Copy the channels, never retain a widget or native struct.
 local function hud_colour(pc,friendly)
  local function tint(image)
   if not valid(image) then return end
   local c=image.ColorAndOpacity
   if not c then return end
   local r,g,b,a=c.R,c.G,c.B,c.A
   if finite(r) and finite(g) and finite(b) and finite(a) and a>0
      and r>=0 and g>=0 and b>=0 and r+g+b>0 then
    return {R=r,G=g,B=b,A=1}
   end
  end
  for _,bar in ipairs(env.score_bars()) do
   if valid(bar) and same(bar:GetOwningPlayer(),pc) and same(bar:GetWorld(),pc:GetWorld()) then
    local a,b=tint(bar.FriendlyScoreFill),tint(bar.EnemyScoreFill)
    if a and b and (a.R~=b.R or a.G~=b.G or a.B~=b.B) then return friendly and a or b end
   end
  end
 end
 local function team_of(actor)
  local team=-1
  pcall(function() team=actor:GetTeamId() end)
  if team~=1 and team~=2 then pcall(function() team=actor.r_TeamId end) end
  if team~=1 and team~=2 then pcall(function() team=actor.PlayerState.r_TeamId end) end
  return team
 end
 local function point_of(out)
  local p=type(out)=='table' and (out.HitLocation or out) or nil
  if p and finite(p.X) and finite(p.Y) and finite(p.Z) then return {X=p.X,Y=p.Y,Z=p.Z} end
 end
 local function native_hit(entry,from,to)
  if not valid(entry.actor) then return end
  for _,component in ipairs(entry.components) do
   if valid(component) then
    -- FIX(trace-component-arity) #692: the retail UE5 K2_LineTraceComponent takes 9 parameters (HitLocation,
    -- HitNormal, BoneName and OutHit outs); UE4SS refuses 8, which hid every bar on test-v2026.12.21.008.
    -- Depends on: UPrimitiveComponent::K2_LineTraceComponent's UE5 signature in TribesRivals.exe.
    local out,hit={},{}
    if component:K2_LineTraceComponent(from,to,true,false,false,out,{},{},hit)==true then
     return point_of(out) or point_of(hit.ImpactPoint) or component:K2_GetComponentLocation()
    end
   end
  end
 end
 -- The world box of the target's pack collision (FIX(objective-bar-placement)); nil when no component answers.
 local function native_box(entry,sys)
  local lo,hi
  for _,component in ipairs(entry.components) do
   if valid(component) then
    local origin,extent={},{}
    if pcall(function() sys:GetComponentBounds(component,origin,extent,{}) end) then
     local o,e=origin.Origin or origin,extent.BoxExtent or extent
     if finite(o.X) and finite(o.Y) and finite(o.Z) and finite(e.X) and finite(e.Y) and finite(e.Z) then
      lo=lo or {X=math.huge,Y=math.huge,Z=math.huge}
      hi=hi or {X=-math.huge,Y=-math.huge,Z=-math.huge}
      for _,k in ipairs({'X','Y','Z'}) do
       lo[k]=math.min(lo[k],o[k]-math.abs(e[k]));hi[k]=math.max(hi[k],o[k]+math.abs(e[k]))
      end
     end
    end
   end
  end
  return lo and {min=lo,max=hi}
 end
 local NO_COLOUR={R=0,G=0,B=0,A=0}
 local function native_clear(pc,pawn,sys)
  return function(entry,from,point)
   -- Stop just short of the hit so the objective's own surface never counts as the block.
   local dx,dy,dz=point.X-from.X,point.Y-from.Y,point.Z-from.Z
   local length=math.sqrt(dx*dx+dy*dy+dz*dz)
   if length<=10 then return true end
   local k=(length-5)/length
   local stop={X=from.X+dx*k,Y=from.Y+dy*k,Z=from.Z+dz*k}
   local blocked=sys:LineTraceSingleForObjects(pc,from,stop,{0,1},true,{pawn,entry.actor},0,{},true,
                                               NO_COLOUR,NO_COLOUR,0)
   return blocked~=true
  end
 end
 local function read_health(entry)
  local actor=entry.actor
  local ok,health,max=pcall(function() return actor:GetHealth(),actor:GetHealthMax() end)
  if not ok or not finite(health) or not finite(max) then
   note('health_'..entry.role,'OBJECTIVE_BAR_UNAVAILABLE|role='..entry.role..'|reason=health')
   return
  end
  local shield,shieldMax
  if M.ROLES[entry.role].shield then
   local sok,s,smax=pcall(function() return actor:GetShields(),actor:GetShieldsMax() end)
   if sok and finite(s) and finite(smax) then shield,shieldMax=s,smax
   else note('shield_'..entry.role,'OBJECTIVE_BAR_UNAVAILABLE|role='..entry.role..'|reason=shield') end
  end
  return health,max,shield,shieldMax
 end
 -- FIX(station-model-lift) #876: use the same model-top lift as the retail pack overlays. Only the
 -- visual supplies bounds. The station collision still decides aim and the hidden radar supplies health.
 -- Depends on: lua/client.lua publishing a shown station component by id, sometimes after radar binding.
 -- Refresh at the aim poll, never per frame. Keep collision placement until the visual is ready.
 local function model_top(entry,sys)
  if entry.role~='vehicle_station' or not entry.meshes or not finite(entry.lift) then return end
  local mesh=entry.meshes[entry.id]
  if not valid(mesh) or not mesh:IsVisible() then return end
  local origin,extent={},{}
  sys:GetComponentBounds(mesh,origin,extent,{})
  local o,e=origin.Origin or origin,extent.BoxExtent or extent
  if finite(o.X) and finite(o.Y) and finite(o.Z) and finite(e.Z) and e.Z>0
     and finite(o.Z+e.Z+entry.lift) then
   return {X=o.X,Y=o.Y,Z=o.Z+e.Z+entry.lift}
  end
 end
 -- The aim poll (every AIM_SECONDS): the traces that pick or clear the target, its health and its layout.
 local function aim(pc,rule_cm)
  local pawn,ps=pc.Pawn,pc.PlayerState
  local camera=pc.PlayerCameraManager
  if not (valid(pawn) and valid(ps) and valid(camera)) then return end
  local viewer=ps.r_TeamId
  if viewer~=1 and viewer~=2 then return end
  local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
  assert(valid(sys),'kismet_system')
  local from,rotation=camera:GetCameraLocation(),camera:GetCameraRotation()
  local entry=M.aimed(entries,from,M.forward(rotation),M.REACH_UNITS*rule_cm,native_hit,native_clear(pc,pawn,sys))
  if not entry then return end
  local health,max,shield,shieldMax=read_health(entry)
  if not health then return end
  local team=team_of(entry.actor)
  if team~=1 and team~=2 then return end
  -- Pack actors never move: the box read once keeps the block locked to the target (FIX(objective-bar-frame-loop)).
  entry.box=entry.box or native_box(entry,sys)
  local ok,top=pcall(model_top,entry,sys)
  local friendly,tint=team==viewer
  if entry.role=='vehicle_station' and env.score_bars then
   local read,c=pcall(hud_colour,pc,friendly)
   if read then tint=c end
  end
  return {entry=entry,top=ok and top,parts=M.layout(entry.role,friendly,health,max,shield,shieldMax,tint)}
 end
 -- The frame step: reproject the shown target's cached box and redraw. No traces (FIX(objective-bar-frame-loop)).
 local function place(pc,target)
  local entry,parts=target.entry,target.parts
  local layout=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary')
  assert(valid(layout),'widget_layout')
  local dpi=layout:GetViewportScale(pc)
  if not (finite(dpi) and dpi>0) then return end
  local function project(point)
   local out={}
   if not pc:ProjectWorldLocationToScreen(point,out,true) then return end
   local screen=out.ScreenLocation or out
   if finite(screen.X) and finite(screen.Y) then return {X=screen.X/dpi,Y=screen.Y/dpi} end
  end
  if not valid(entry.actor) then return end  -- destroyed while aimed: gone at once
  local at=M.anchor(entry.box,entry.marker,project)
  if not at or entries[entry.id]~=entry then return end
  -- Never lower the bar over the projected collision silhouette, even with a short visual or a scoped view.
  local screen=target.top and project(target.top)
  if screen then at.Y=math.max(M.TOP_MARGIN,math.min(at.Y,screen.Y-M.BAR_Y-M.BAR_HEIGHT)) end
  if entries[entry.id]~=entry then return end
  draw(pc,at,parts)
  if shownRole~=entry.role then
   shownRole=entry.role
   note('shown_'..entry.role,'OBJECTIVE_BAR_SHOWN|role='..entry.role..'|shield='..(parts.shield and 1 or 0))
  end
  return true
 end
 M.FRAME_MS=1        -- the next game-thread tick, while a bar is shown
 M.AIM_MS=100        -- the aim poll's period, and the loop's while nothing is shown
 M.AIM_SECONDS=M.AIM_MS/1000
 M.RETRY_SECONDS=1   -- after a HUD failure (teardown, respawn), look again this much later
 M.KEEPALIVE_SECONDS=3  -- the loop stops when client_tick has not kept it alive this long
 M.STALL_SECONDS=1      -- a loop whose step has not run this long (a dropped timer) is started again
 local retryUntil=0
 local current  -- {entry=,parts=}: the target the last aim poll chose
 local function update(pc,cm_per_unit,aiming)
  if clock()<retryUntil then return end
  if not next(entries) or not valid(pc) or not finite(cm_per_unit) then
   current=nil
   if shownRole then pcall(hide) end
   return
  end
  local ok,shown=pcall(function()
   if aiming then current=aim(pc,cm_per_unit) end
   return current~=nil and place(pc,current)
  end)
  if ok and shown then return end
  if shownRole or not ok then pcall(hide) end
  if not ok then
   -- HUD teardown and respawn are normal: drop the widgets and look again a little later.
   current=nil
   pcall(remove)
   retryUntil=clock()+M.RETRY_SECONDS
   note('tick_'..tostring(shown):sub(1,60),'OBJECTIVE_BAR_UNAVAILABLE|reason='..tostring(shown):gsub('[\r\n|]',' '):sub(1,160))
  end
 end
 -- The loop: client_tick (once a second) calls M.tick to keep it alive with the current controller. It aims every
 -- AIM_SECONDS and runs at frame rate only while a bar is shown; otherwise it waits AIM_MS between steps.
 local loop={running=false,token=0,kept=0,stepped=0,aimAt=0}
 local function start()
  loop.token=loop.token+1
  local mine=loop.token
  loop.running,loop.aimAt=true,0
  local function step()
   if mine~=loop.token then return end
   local now=clock()
   loop.stepped=now
   local aiming=now>=loop.aimAt
   if aiming then loop.aimAt=now+M.AIM_SECONDS end
   update(loop.pc,loop.cm,aiming)
   if not next(entries) or not valid(loop.pc) or clock()-loop.kept>M.KEEPALIVE_SECONDS then
    loop.running,current=false,nil
    if shownRole then pcall(hide) end
    return
   end
   local ok,handle=pcall(schedule,shownRole and M.FRAME_MS or M.AIM_MS,step)
   if not ok or type(handle)~='number' then
    loop.running=false
    note('frame_timer','OBJECTIVE_BAR_UNAVAILABLE|reason=frame_timer')
   end
  end
  step()
 end
 function M.tick(pc,cm_per_unit)
  loop.pc,loop.cm,loop.kept=keep(pc),cm_per_unit,clock()
  if loop.running and clock()-loop.stepped<=M.STALL_SECONDS then return end
  start()
 end
 function M.stop()
  entries={}
  loop.token,loop.running,loop.pc,current=loop.token+1,false,nil,nil
  retryUntil=0
  pcall(remove)
 end
 return M
end
