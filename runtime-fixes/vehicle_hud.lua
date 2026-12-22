-- Local station prompt and driver display on the owning player's match overlay.
return function(env)
 local valid,pc,world=env.valid,env.pc,env.world
 local overlay,panel,label,lastText,lastMarker
 local released,retry=false,0
 local function mark(message)
  if message~=lastMarker then
   lastMarker=message
   pcall(env.report,'HUD|'..message)
  end
 end
 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
 end
 -- FIX(vehicle-picker-fallback) #258
 -- Depends on: station actions remaining independent of optional artwork and widget construction.
 local picker,pickerFailed
 local function present(state,now)
  if pickerFailed then return false end
  if not state then
   if picker and picker.visible then picker.hide();picker.visible=false end
   return false
  end
  if not picker then picker=assert(loadfile(env.directory..'vehicle_picker.lua'))()(env) end
  picker.visible=picker.show(overlay,panel,state.focus,now,state.message)
  return picker.visible
 end
 local dot,slot,nextAim
 local function hide()
  local old=dot
  dot,slot,nextAim=nil,nil,nil
  if valid(old) and same(old:GetParent(),panel) then old:RemoveFromParent() end
 end
 local function detach()
  pcall(present,nil)
  pcall(hide)
  local old,canvas=label,panel
  label,panel,overlay,lastText=nil,nil,nil,nil
  if valid(old) and same(old:GetParent(),canvas) then old:RemoveFromParent() end
 end
 local function owned(widget)
  return valid(widget) and widget:GetFullName():find('/Engine/Transient.',1,true)
     and same(widget:GetWorld(),world) and same(widget:GetOwningPlayer(),pc)
 end
 local function canvas(widget,cls)
  local child=widget.Flags
  if not valid(child) then child=widget.Players end
  for _=1,12 do
   if not valid(child) then return end
   child=child:GetParent()
   if valid(child) and child:IsA(cls) then return child end
  end
 end
 local function attach()
  local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
  local cls=StaticFindObject('/Script/UMG.CanvasPanel')
  local textClass=StaticFindObject('/Script/UMG.TextBlock')
  if not (valid(sys) and not sys:IsStandalone(pc) and not sys:IsServer(pc) and valid(cls) and valid(textClass)) then return false end
  for _,candidate in ipairs(FindAllOf('UI_Game_Overlays_C') or {}) do
   if owned(candidate) then
    local parent=canvas(candidate,cls)
    if parent then
     panel,overlay=parent,candidate
     break
    end
   end
  end
  if not panel then return false end
  label=StaticConstructObject(textClass,overlay)
  if not valid(label) then return false end
  label:SetVisibility(4) -- SelfHitTestInvisible
  label:SetJustification(1)
  local font=label.Font
  font.Size=15
  label:SetFont(font)
  label:SetColorAndOpacity({SpecifiedColor={R=0.75,G=0.96,B=1,A=1},ColorUseRule=0})
  label:SetShadowColorAndOpacity({R=0,G=0,B=0,A=1})
  label:SetShadowOffset({X=2,Y=2})
  local slot=panel:AddChildToCanvas(label)
  if not valid(slot) then return false end
  -- Stay below the scoreboard and above the reticle and native loadout hint.
  local anchor={X=0.5,Y=0.19}
  slot:SetAnchors({Minimum=anchor,Maximum=anchor})
  slot:SetAlignment({X=0.5,Y=0.5})
  slot:SetAutoSize(true)
  slot:SetPosition({X=0,Y=0})
  slot:SetZOrder(10)
  return true
 end
 local function draw(text,state,now)
  env.scope()
  if not text then detach();return true end
  if not (valid(pc) and pc:IsLocalPlayerController() and same(pc:GetWorld(),world)) then return false end
  if not (owned(overlay) and valid(label) and same(label:GetParent(),panel)) then
   detach()
   if not attach() then return false end
  end
  local ok,shown=pcall(present,state,now)
  if not ok then
   if picker then pcall(picker.close) end
   picker,pickerFailed=nil,true
   mark('picker_unavailable')
  elseif shown then
   text=''
  end
  if text~=lastText then label:SetText(FText(text));lastText=text end
  return true
 end
 local function update(text,state,now)
  if released then return false end
  if retry>0 then retry=retry-1;return false end
  local ok,shown=pcall(draw,text,state,now)
  if ok and shown then return true end
  -- HUD teardown and respawn are normal. Avoid scanning all widgets every tick.
  pcall(detach)
  retry=19
  mark('unavailable')
  return false
 end
 -- A chase camera looks down at the craft. The screen centre would
 -- suggest an aim direction the gun cannot reach. Project the bore
 -- (see vehicle-steady-guide) at 120 metres, in the same DPI units as the game HUD.
 -- FIX(beowulf-seat-aim) #258 (backend #944)
 -- Depends on: the paired host and Starter matching aim records to the active vehicle ID.
 -- FIX(vehicle-steady-guide) #747, interim until backend #927
 -- Depends on: vehicle_mounts ray() returning each barrel's bore and its 1-based barrel number
 -- for shot numbers 0, 1, ... (barrel = shot % barrels + 1).
 -- Interim: a weapon with several barrels gets one steady mark at the midpoint of their
 -- bores, from the mount data, instead of following the next barrel. Shots still land about
 -- 0.75 m to either side until #927 makes them converge on the aim point as in TA.
 -- One-barrel weapons (the Beowulf seats) keep their own bore and aim.
 local function bore(role,passenger,body,ray,aim)
  local sum,count={X=0,Y=0,Z=0},0
  for shot=0,7 do
   local _,_,at,barrel=ray(role,passenger,body,shot,12000,aim)
   if not at or barrel~=shot+1 then break end
   sum.X,sum.Y,sum.Z,count=sum.X+at.X,sum.Y+at.Y,sum.Z+at.Z,count+1
  end
  if count>0 then return {X=sum.X/count,Y=sum.Y/count,Z=sum.Z/count} end
 end
 local function project(row,passenger,ray,seq,aim)
  if not owned(overlay) or not same(label:GetParent(),panel) or not valid(row.hull.body) then return end
  local at=bore(row.role,passenger,row.hull.body,ray,aim)
  local screen={}
  if not at or not pc:ProjectWorldLocationToScreen(at,screen,true) then return end
  screen=screen.ScreenLocation or screen
  local layout=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary')
  if not valid(layout) then return end
  local size,dpi=layout:GetViewportSize(pc),layout:GetViewportScale(pc)
  if not (dpi>0 and screen.X>=0 and screen.Y>=0 and screen.X<=size.X and screen.Y<=size.Y) then return end
  if not valid(dot) or not valid(slot) or not same(dot:GetParent(),panel) then
   hide()
   dot=StaticConstructObject(StaticFindObject('/Script/UMG.TextBlock'),overlay)
   if not valid(dot) then return end
   dot:SetVisibility(4)
   dot:SetText(FText('+'))
   local font=dot.Font
   font.Size=14
   dot:SetFont(font)
   dot:SetColorAndOpacity({SpecifiedColor={R=1,G=.83,B=.36,A=1},ColorUseRule=0})
   dot:SetShadowColorAndOpacity({R=0,G=0,B=0,A=1})
   dot:SetShadowOffset({X=1,Y=1})
   slot=panel:AddChildToCanvas(dot)
   if not valid(slot) then return end
   slot:SetAutoSize(true)
   slot:SetAlignment({X=.5,Y=.5})
   local corner={X=0,Y=0}
   slot:SetAnchors({Minimum=corner,Maximum=corner})
   slot:SetZOrder(9)
  end
  slot:SetPosition({X=screen.X/dpi,Y=screen.Y/dpi})
  return true
 end
 local function guide(row,passenger,ray,seq,now,aim)
  if not row or released or not valid(label) then
   if dot then pcall(hide) end
   return
  end
  if nextAim and now<nextAim and now>=nextAim-.025 then return end
  local ok,shown=pcall(project,row,passenger,ray,seq,aim)
  if not ok or not shown then pcall(hide) end
  nextAim=now+.025
 end
 local function release()
  if released then return end
  released=true
  pcall(detach)
  if picker then pcall(picker.close);picker=nil end
 end
 return update,release,guide
end
