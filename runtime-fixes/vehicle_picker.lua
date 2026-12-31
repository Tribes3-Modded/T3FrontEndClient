-- Local, input-transparent station menu. All five textures are from the signed
-- Starter inventory. Never accept artwork paths or widget names from a match.
return function(env)
 local valid,pc=env.valid,env.pc
 local files={'cycle','tank','shrike'}
 local ice={R=.165,G=.72,B=1,A=1}
 local amber={R=1,G=.48,B=.125,A=1}
 local root,parent,owner,caption,highlight,highlightSlot,strip
 local frames,textures={},{}
 local lastFocus,lastCaption,lastFrame,lastScale
 local closed=false
 local function same(a,b)
  return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()
 end
 local function hide()
  local child,canvas=root,parent
  root,parent,owner,caption,highlight,highlightSlot=nil,nil,nil,nil,nil,nil
  lastFocus,lastCaption,lastFrame,lastScale=nil,nil,nil,nil
  frames={}
  strip=nil
  if valid(child) and same(child:GetParent(),canvas) then child:RemoveFromParent() end
 end

 -- FIX(vehicle-kept-assets) T3BackEndServer#1248: an imported station image is used again only while it is still
 -- that image (valid, same full name); otherwise it is imported again. Once hide() removed the widgets nothing holds
 -- it, and a freed slot can come back as another object that IsValid() accepts.
 -- Depends on: the transient texture's full name being unique while it lives.
 local names={}
 local function texture(name)
  local t=textures[name]
  if not (valid(t) and t:GetFullName()==names[name]) then
   local lib=StaticFindObject('/Script/Engine.Default__KismetRenderingLibrary')
   assert(valid(lib),'missing image importer')
   local path=env.directory..'vehicle_picker_'..name..'.png'
   local tex=lib:ImportFileAsTexture2D(pc,path)
   assert(valid(tex),'missing station texture '..name)
   textures[name],names[name]=tex,tex:GetFullName()
  end
  return textures[name]
 end

 local function widget(kind)
  local cls=StaticFindObject('/Script/UMG.'..kind)
  assert(valid(cls),'missing '..kind)
  local w=StaticConstructObject(cls,owner)
  assert(valid(w),'cannot construct '..kind)
  w:SetVisibility(3) -- HitTestInvisible, including all children
  return w
 end
 local function place(canvas,child,x,y,w,h,z,center)
  local slot=canvas:AddChildToCanvas(child)
  assert(valid(slot),'missing station slot')
  local a=center and {X=.5,Y=.5} or {X=0,Y=0}
  slot:SetAutoSize(false)
  slot:SetAnchors({Minimum=a,Maximum=a})
  slot:SetAlignment(a)
  slot:SetOffsets({Left=x,Top=y,Right=w,Bottom=h})
  slot:SetZOrder(z)
  return slot
 end
 local function image(canvas,name,w,h)
  local child=widget('Image')
  child:SetBrushFromTexture(texture(name),false)
  return child,place(canvas,child,0,0,w,h,0)
 end
 local function window(x,y,w,h,z)
  local mask=widget('CanvasPanel')
  -- SynchronizeProperties applies ClipToBounds when this widget joins the tree.
  mask.Clipping=1
  return mask,place(root,mask,x,y,w,h,z)
 end
 local function build(overlay,panel)
  owner,parent=overlay,panel
  env.signature('/Script/Engine.KismetRenderingLibrary:ImportFileAsTexture2D',
   {{'WorldContextObject','ObjectProperty',0},{'Filename','StrProperty',8},{'ReturnValue','ObjectProperty',24}})
  root=widget('CanvasPanel')
  root:SetRenderTransformPivot({X=.5,Y=.5})
  image(root,'deck',1600,900)
  highlight,highlightSlot=window(128,393,448,400,1)
  local _,selection=image(highlight,'focus',1344,400)
  highlight:SetVisibility(1) -- Collapsed until the player requests a vehicle.
  for i,name in ipairs(files) do
   local mask=window(128+(i-1)*448,205,448,298,2)
   local art,slot=image(mask,name,448*5,298*5)
   art:SetColorAndOpacity(ice)
   frames[i]={art=art,slot=slot}
  end
  caption=widget('TextBlock')
  caption:SetJustification(1)
  local font=caption.Font
  font.Size=23
  caption:SetFont(font)
  caption:SetColorAndOpacity({SpecifiedColor={R=.75,G=.94,B=1,A=1},ColorUseRule=0})
  local textSlot=place(root,caption,0,379,0,0,3,true)
  textSlot:SetAutoSize(true)
  -- Reserve the scoreboard above and the native loadout and ability prompts below.
  local slot=place(panel,root,0,0,1600,900,12,true)
  local anchor={X=.5,Y=.4}
  slot:SetAnchors({Minimum=anchor,Maximum=anchor})
  return selection
 end
 local function fit(panel)
  local slate=StaticFindObject('/Script/UMG.Default__SlateBlueprintLibrary')
  local size=valid(slate) and slate:GetLocalSize(panel:GetCachedGeometry())
  if not size or size.X<=0 or size.Y<=0 then
   local layout=StaticFindObject('/Script/UMG.Default__WidgetLayoutLibrary')
   local pixels,dpi=layout:GetViewportSize(pc),layout:GetViewportScale(pc)
   assert(dpi>0,'invalid scale')
   size={X=pixels.X/dpi,Y=pixels.Y/dpi}
  end
  local scale=.69*math.min(size.X/1600,size.Y/900)
  assert(scale>0 and scale<math.huge,'invalid station size')
  if scale~=lastScale then
   root:SetRenderScale({X=scale,Y=scale})
   lastScale=scale
  end
 end
 local function show(overlay,panel,focus,now,message)
  if closed then return false end
  if not (same(owner,overlay) and same(parent,panel) and valid(root) and same(root:GetParent(),parent)) then
   hide()
   strip=build(overlay,panel)
  end
  fit(panel)
  if focus~=lastFocus then
   if focus then
    local x=(focus-1)*448
    highlightSlot:SetPosition({X=128+x,Y=393})
    strip:SetPosition({X=-x,Y=0})
   end
   highlight:SetVisibility(focus and 3 or 1)
   for i,f in ipairs(frames) do f.art:SetColorAndOpacity(i==focus and amber or ice) end
   lastFocus=focus
  end
  -- Sweep through 25 actual Blender views. The five-column atlas stays
  -- resident. Only the canvas offsets change when the angle changes.
  local frame=math.floor(12.5+12*math.sin(now*.92))
  if frame~=lastFrame then
   local at={X=-448*(frame%5),Y=-298*math.floor(frame/5)}
   for _,f in ipairs(frames) do f.slot:SetPosition(at) end
   lastFrame=frame
  end
  local text=message or 'Vehicle station'
  if text~=lastCaption then caption:SetText(FText(text));lastCaption=text end
  return true
 end
 return {show=show,hide=hide,close=function()
  closed=true
  textures={}
  hide()
 end}
end
