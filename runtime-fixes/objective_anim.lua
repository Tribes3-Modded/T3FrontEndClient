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
 local SINGLE_NODE=1      -- EAnimationMode AnimationSingleNode (vehicle-anim-mode-arguments, #664)
 local SMALL_NUMBER=1e-8  -- UE3 FInterpTo returns the target once the squared distance is below this
 local START=1.0          -- AnimNodeScalePlayRate.ScaleByValue's default, where TA's scale starts
 local items={}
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
  items[id]=nil
  pcall(function()
   local c=item.component
   if not valid(c) then return end
   c:Stop()
   pcall(function() c.bForceRefpose=true end)
   c:SetSkinnedAssetAndUpdate(c:GetSkeletalMeshAsset(),true)
  end)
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
 local function panels(id,item)
  local c,state=item.component,item.panels
  local actor=c:GetOwner()
  assert(matches(actor,state.owner),'panel_owner')
  local hp,maximum=actor:GetHealth(),actor:GetHealthMax()
  if type(maximum)~='number' or not (maximum>0 and maximum<math.huge) then return end
  local weight
  if hp==0 and actor:IsOnline()==false then weight=1
  elseif hp==maximum and actor:IsOnline()==true then weight=0
  else return end
  if weight==state.weight and not state.failed or (state.failed and weight==1) then return end
  if weight==0 and not state.dirty then return end
  local function check()
   assert(matches(actor:GetWorld(),state.world) and matches(c:GetSkeletalMeshAsset(),state.mesh)
          and matches(c:GetOwner(),state.owner) and matches(c,state.component) and items[id]==item,'stale_panel')
  end
  local function write(row)
   local target,scalar=FName(row.target),FName(row.scalar)
   check()
   c:SetMorphTarget(target,weight,true)
   check()
   assert(math.abs(c:GetMorphTarget(target)-weight)<.001,'panel_morph_readback')
   check()
   c:SetScalarParameterValueOnMaterials(scalar,weight)
  end
  -- A native setter may fail after a write. Keep a failed deformation until full repair so the
  -- still-owned component can be cleared. A bad target must not prevent clearing its siblings.
  check()
  state.dirty=true
  local problem
  for _,row in ipairs(item.loop.panels) do
   local ok,why=pcall(write,row)
   if not ok then
    if weight==1 then error(why,0) end
    problem=why
   end
  end
  if problem then error(problem,0) end
  state.weight,state.dirty=weight,weight==1
 end
 local function panelFailure(id,why)
  report('ASSET_PACK_PANELS_SKIPPED|id='..tostring(id)..'|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120))
 end
 -- Start the loop on a checked skeletal component. holds(name) is read every tick.
 function M.bind(id,component,loop,holds)
  local ok,why=pcall(function()
   local asset=env.load(loop.asset)
   assert(valid(asset) and asset:GetFullName()=='AnimSequence '..loop.asset,'loop_asset='..tostring(loop.asset))
   pcall(function() component.bForceRefpose=false end)
   -- UE 5.3's SetAnimationMode needs every parameter through UE4SS (#664).
   component:SetAnimationMode(SINGLE_NODE,true)
   component:SetAnimation(asset)
   component:SetPlayRate(START*loop.rate)
   component:SetPosition(0,false)
   component:Play(true)
  end)
  if not ok then
   still(id,{component=component},why)
   return false
  end
  items[id]={component=component,loop=loop,holds=holds,scale=START}
  if loop.panels then
   local bound,state=pcall(panelState,component,loop)
   if bound then items[id].panels=state else panelFailure(id,state) end
  end
  report('ASSET_PACK_LOOP|id='..tostring(id)..'|full_when='..table.concat(loop.full_when,'+'))
  return true
 end
 function M.tick(dt)
  for id,item in pairs(items) do
   local ok,why=pcall(function()
    assert(valid(item.component),'loop_component_gone')
    local scale=M.ease(item.scale,M.target(item.loop,item.holds),dt,item.loop.interp_speed)
    if scale~=item.scale then
     item.scale=scale
     item.component:SetPlayRate(scale*item.loop.rate)
    end
   end)
   if not ok then still(id,item,why)
   elseif item.panels then
    local applied,problem=pcall(panels,id,item)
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
 function M.stop() items={} end
 return M
end
