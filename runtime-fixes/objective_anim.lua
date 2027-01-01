-- TA's looping objective animation (generator, sensor) on the checked pack model (#641, Tribes3MapTool#455).
-- TA loops Active under an AnimNodeScalePlayRate (AnimScale) and its client Tick eases the scale with
-- FClamp(FInterpTo(ScaleByValue, target, DeltaTime, m_fAnimInterpSpeed), 0, 1): toward full while every
-- full_when condition holds, otherwise toward otherwise. The generator never plays its Inactive sequence.
-- Local-only and art: it never moves an actor or a collision shape, and any failure leaves the still model.
-- FIX(objective-loop-rate) #641
-- Depends on: asset_packs._loop giving model.loop from pack.json model.animation.rate (T3BackEndServer
-- asset-pack-power-rate-contract); client.lua binding only after the #633 reference pose check.
-- client.lua sets bForceRefpose on every skeletal pack model for that check (asset-pack-skeletal-ref-pose), and a
-- forced reference pose draws no animation: bind clears it, as vehicle_anim.lua does, and still() sets it back with a
-- pose reset so a stopped loop shows the checked pose (DMW_Blueshift_TA on test .002: bound, never moved, Dec 21).
return function(env)
 local valid,report=env.valid,env.report
 -- FIX(kept-object-identity) T3BackEndServer#1252, #1538: a bound loop's component is kept through env.keep, so the
 -- tick's valid() fails once its slot is another object and the loop stops instead of driving that object.
 -- Depends on: client.lua's keep/valid pair.
 local keep=env.keep or function(o) return o end
 local SINGLE_NODE=1      -- EAnimationMode AnimationSingleNode (vehicle-anim-mode-arguments, #664)
 local SMALL_NUMBER=1e-8  -- UE3 FInterpTo returns the target once the squared distance is below this
 local START=1.0          -- AnimNodeScalePlayRate.ScaleByValue's default, where TA's scale starts
 -- FIX(objective-loop-binding) #1112. A stop or another bind can run inside a native call,
 -- even for the same objective and component. Only a completed bind is visible to tick.
 -- Depends on: keep/valid tracking component identity and stop retiring pending binds too.
 local items,bindings={},{}
 -- FIX(objective-loop-visual) #1174 [MUST STAY ACTIVE]
 -- Depends on: client.lua checking the original component, owner, world and mesh on each use.
 -- Retire a changed display without calling Stop or resetting its replacement's pose.
 local function current(id,item)
  if bindings[id]~=item.binding or not valid(item.component) or bindings[id]~=item.binding then return false end
  if item.displayed then
   local ok,shown=pcall(item.displayed)
   if not ok or not shown then
    if bindings[id]==item.binding then bindings[id],items[id]=nil,nil end
    return false
   end
  end
  return bindings[id]==item.binding
 end
 local M={}
 local function clamp(value,low,high) return math.max(low,math.min(high,value)) end
 -- UE3 Object.FInterpTo, then FClamp(..., 0, 1), as TrPowerGenerator.Tick and TrDeployable.Tick do.
 function M.ease(current,target,dt,speed)
  local value
  if speed<=0 then
   value=target
  else
   local distance=target-current
   if distance*distance<SMALL_NUMBER then value=target
   else value=current+distance*clamp(dt*speed,0,1) end
  end
  return clamp(value,0,1)
 end
 -- full when every full_when condition holds, else otherwise. holds(name) answers alive and powered.
 function M.target(loop,holds)
  for _,name in ipairs(loop.full_when) do
   if not holds(name) then return loop.otherwise end
  end
  return loop.full
 end
 local function still(id,item,reason)
  if bindings[id]~=item.binding then return end
  items[id]=nil
  pcall(function()
   local c=item.component
   if not current(id,item) then return end
   c:Stop()
   if not current(id,item) then return end
   pcall(function() c.bForceRefpose=true end)
   if not current(id,item) then return end
   local mesh=c:GetSkeletalMeshAsset()
   if current(id,item) then c:SetSkinnedAssetAndUpdate(mesh,true) end
  end)
  if bindings[id]~=item.binding then return end
  bindings[id]=nil
  report('ASSET_PACK_LOOP_STATIC|id='..tostring(id)..'|reason='..tostring(reason):gsub('[\r\n|]',' '):sub(1,120))
 end
 -- FIX(generator-panel-endpoints) #641
 -- Depends on: asset_packs._generator_panels checking the TA generator mesh, bones and damage parameters.
 -- Replicated health establishes destruction and full restoration only. It does not identify the damaged
 -- panel or the source's m_fMaxMorphDamage, so never distribute partial damage among the panels.
 local function stamp(o)
  assert(valid(o),'panel_object_gone')
  return {address=assert(o:GetAddress()),name=assert(o:GetFullName())}
 end
 local function matches(o,s)
  return valid(o) and o:GetAddress()==s.address and o:GetFullName()==s.name
 end
 local function panelState(c,loop)
  local owner=c:GetOwner()
  local mesh=stamp(c:GetSkeletalMeshAsset())
  assert(mesh.name=='SkeletalMesh '..loop.panel_mesh,'panel_mesh')
  return {owner=stamp(owner),world=stamp(owner:GetWorld()),component=stamp(c),mesh=mesh}
 end
 local function panels(id,item,snapshot,dt)
  local c,state=item.component,item.panels
  -- A notice can precede the next tick. Check the saved component before querying its owner.
  if not current(id,item) or not matches(c,state.component) then return end
  local actor=c:GetOwner()
  assert(matches(actor,state.owner),'panel_owner')
  local hp,maximum=actor:GetHealth(),actor:GetHealthMax()
  if type(maximum)~='number' or not (maximum>0 and maximum<math.huge) then return end
  local weight
  if snapshot then
   if not (hp>0 and hp<maximum and math.floor(hp/maximum*10000+.5)==snapshot.hp)
      or actor.r_TeamId~=snapshot.team or actor:HasAuthority() or not snapshot.owned() then return end
   state.serial=snapshot.serial
   weight=snapshot.text
  elseif hp==0 and actor:IsOnline()==false then weight=1
  elseif hp==maximum and actor:IsOnline()==true then weight=0
  else return end
  if weight==state.weight and not state.failed or (state.failed and weight==1) then return end
  if weight==0 and not state.dirty then return end
  if not current(id,item) then return end
  local function check()
   assert(items[id]==item and matches(c,state.component) and matches(actor,state.owner),'stale_panel')
   if snapshot then assert(snapshot.owned() and actor.r_TeamId==snapshot.team,'panel_viewer') end
   assert(matches(actor:GetWorld(),state.world) and matches(c:GetWorld(),state.world)
          and matches(c:GetSkeletalMeshAsset(),state.mesh)
          and matches(c:GetOwner(),state.owner) and matches(c,state.component) and items[id]==item,'stale_panel')
  end
  local rows=snapshot and snapshot.rows
  -- TrPowerGenerator.PlayRestoreHealthEffects uses FInterpTo toward zero on both channels.
  -- The native game reports full health, but does not identify the repair tool or automatic timer.
  if weight==0 and not state.failed and item.loop.restore_speed and state.previous then
   rows={}
   for i,pair in ipairs(state.previous) do
    local a=M.ease(pair[1],0,dt,item.loop.restore_speed)
    local b=M.ease(pair[2],0,dt,item.loop.restore_speed)
    rows[i]={a,b}
    if a>0 or b>0 then weight='restoring' end
   end
  end
  local function write(row,i)
   local morph=rows and rows[i][1] or weight
   local amount=rows and rows[i][2] or weight
   local target,scalar=FName(row.target),FName(row.scalar)
   check()
   c:SetMorphTarget(target,morph,true)
   check()
   assert(math.abs(c:GetMorphTarget(target)-morph)<.001,'panel_morph_readback')
   check()
   c:SetScalarParameterValueOnMaterials(scalar,amount)
  end
  -- A native setter may fail after a write. Keep a failed deformation until full repair so the
  -- still-owned component can be cleared. A bad target must not prevent clearing its siblings.
  check()
  state.dirty=true
  local problem
  state.weight=nil
  for i,row in ipairs(item.loop.panels) do
   local ok,why=pcall(write,row,i)
   if not ok then
    if weight==1 then error(why,0) end
    problem=why
   end
  end
  if problem then error(problem,0) end
  if weight==1 then
   rows={}
   for i in ipairs(item.loop.panels) do rows[i]={1,1} end
  end
  state.previous=weight~=0 and rows or nil
  state.weight,state.dirty=weight,weight~=0
 end
 local function panelFailure(id,why)
  report('ASSET_PACK_PANELS_SKIPPED|id='..tostring(id)..'|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120))
 end
 -- FIX(generator-panel-events) #641
 -- Depends on: the ordered five pairs for back/Front/Left/Right/Top and matching replicated health.
 -- Parse the entire snapshot before the first write. Never guess a panel from missing or delayed health.
 function M.snapshot(id,team,serial,hp,text,world,owned)
  local item=items[id]
  local state=item and item.panels
  if not state or state.failed or serial<=(state.serial or 0) or not matches(world,state.world) then return end
  local rows={}
  for field in (text..'|'):gmatch('([^|]*)|') do
   local m,s=field:match('^(%d+),(%d+)$')
   if not m or #m>5 or #s>5 or tonumber(m)>10000 or tonumber(s)>10000 or #rows>=5 then return end
   rows[#rows+1]={tonumber(m)/10000,tonumber(s)/10000}
  end
  if #rows~=5 then return end
  local ok,why=pcall(panels,id,item,{rows=rows,team=team,serial=serial,hp=hp,text=text,owned=owned})
  if not ok and not state.warned then panelFailure(id,why);state.warned=true end
 end
 -- Start the loop on a checked skeletal component. holds(name) is read every tick.
 function M.bind(id,component,loop,holds,displayed,visual)
  local binding={}
  bindings[id],items[id]=binding,nil
  local item={component=keep(component),loop=loop,holds=holds,scale=START,binding=binding,displayed=displayed}
  if not item.component then
   still(id,item,'loop_component_unidentified')
   return false
  end
  local function check() assert(current(id,item),'loop_component_gone') end
  local ok,why=pcall(function()
   check()
   local asset=env.load(loop.asset)
   check()
   assert(valid(asset) and asset:GetFullName()=='AnimSequence '..loop.asset,'loop_asset='..tostring(loop.asset))
   check()
   pcall(function() component.bForceRefpose=false end)
   -- UE 5.3's SetAnimationMode needs every parameter through UE4SS (#664).
   check()
   component:SetAnimationMode(SINGLE_NODE,true)
   check()
   component:SetAnimation(asset)
   check()
   component:SetPlayRate(START*loop.rate)
   check()
   component:SetPosition(0,false)
   check()
   component:Play(true)
   check()
   if loop.panels then
    local bound,state=pcall(panelState,component,loop)
    check()
    if bound then
     -- Returning from a destroyed mesh can leave material values on the live component.
     -- Carry only the matching panel values and sequence. Full health still drives the repair.
     local previous=visual and visual.panelRepair
     if previous and previous.dirty then
      local same=true
      for _,key in ipairs({'component','owner','world','mesh'}) do
       local a,b=previous[key],state[key]
       if a.address~=b.address or a.name~=b.name then same=false;break end
      end
      if same then
       state.dirty,state.serial=true,previous.serial
       if not previous.failed then state.previous=previous.previous end
      end
     end
     item.panels=state
     if visual then visual.panelRepair=state end
    else panelFailure(id,state) end
    check()
   end
  end)
  if not ok then
   still(id,item,why)
   return false
  end
  items[id]=item
  report('ASSET_PACK_LOOP|id='..tostring(id)..'|full_when='..table.concat(loop.full_when,'+'))
  return items[id]==item
 end
 function M.tick(dt)
  for id,item in pairs(items) do
   local ok,why=pcall(function()
    assert(current(id,item),'loop_component_gone')
    local scale=M.ease(item.scale,M.target(item.loop,item.holds),dt,item.loop.interp_speed)
    if scale~=item.scale then
     -- A state callback can stop the loop, replace it or cross a collection.
     if items[id]~=item then return end
     assert(current(id,item),'loop_component_gone')
     item.scale=scale
     item.component:SetPlayRate(scale*item.loop.rate)
    end
   end)
   -- Leave a newer binding alone even if the previous callback failed.
   if items[id]==item and not ok then still(id,item,why)
   elseif items[id]==item and item.panels then
    local applied,problem=pcall(panels,id,item,nil,dt)
    if not applied then
     local state=item.panels
     if not state.failed then panelFailure(id,problem) end
     state.failed=(state.failed or 0)+1
     if not state.dirty or state.failed>=3 then item.panels=nil end
    elseif item.panels.failed and not item.panels.dirty then
     item.panels=nil
    end
   end
  end
 end
 function M.scale(id) return items[id] and items[id].scale end
 function M.stop() items,bindings={},{} end
 return M
end
