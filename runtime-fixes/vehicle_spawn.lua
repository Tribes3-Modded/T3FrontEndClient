-- TA-VEH spawn (#879 backend, #258 Starter). Only for opted-in paired matches.
local seats={grav_cycle={'Seat_Driver','Seat_Rear'},assault_tank={'Seat_Driver','Seat_Top'},
             scout_flier={'Seat_Driver'}}
local identity={position_cm={0,0,0},rotation_xyzw={0,0,0,1}}
-- FIX(vehicle-box-shot-channel) T3BackEndServer#1645: each projectile class whose own object channel the hull boxes must
-- block, read from the class's defaults at run time (never a typed channel). The boxes copy the capsule's answers, and
-- capsules ignore the game's own Projectile channel, so a disc flew through every hull and only its splash reached it.
-- The projectile parent, the grenade parent, the base turret and every player weapon (community_transport.py
-- PROJECTILE_INHERITANCE_CLASSES; a test keeps both lists equal). Host and every Starter read this one file.
-- Depends on: ValProjectile:GetCollisionComp answering on a class default; BP_ValChar_Master's mesh channel.
local SHOT_CLASSES={
 '/Game/Common/Projectiles/BP_Projectile_Master.BP_Projectile_Master_C',
 '/Game/Abilities/Devices/Grenade/BP_Projectile_Grenade_Master.BP_Projectile_Grenade_Master_C',
 '/Game/Topaz/Abilities/Weapons/Base_Turret/BP_Topaz_Projectile_BaseTurret.BP_Topaz_Projectile_BaseTurret_C',
 '/Game/Topaz/Abilities/Weapons/AssaultRifle/BP_Projectile_Topaz_AssaultRifle.BP_Projectile_Topaz_AssaultRifle_C',
 '/Game/Topaz/Abilities/Weapons/BoltLauncher/BP_Projectile_Topaz_BoltLauncher.BP_Projectile_Topaz_BoltLauncher_C',
 '/Game/Topaz/Abilities/Weapons/BXT1Rifle/BP_Projectile_Topaz_BXT1Rifle.BP_Projectile_Topaz_BXT1Rifle_C',
 '/Game/Topaz/Abilities/Weapons/ChainCannon/BP_Projectile_Topaz_ChainCannon.BP_Projectile_Topaz_ChainCannon_C',
 '/Game/Topaz/Abilities/Weapons/Chaingun/BP_Projectile_Topaz_Chaingun.BP_Projectile_Topaz_Chaingun_C',
 '/Game/Topaz/Abilities/Weapons/FusionMortar/BP_Projectile_FusionMortar.BP_Projectile_FusionMortar_C',
 '/Game/Topaz/Abilities/Weapons/Gladiator/BP_Projectile_Gladiator.BP_Projectile_Gladiator_C',
 '/Game/Topaz/Abilities/Weapons/GrenadeLauncher/BP_Projectile_GrenadeLauncher.BP_Projectile_GrenadeLauncher_C',
 '/Game/Topaz/Abilities/Weapons/HeavyBoltLauncher/BP_Projectile_Topaz_HeavyBoltLauncher.BP_Projectile_Topaz_HeavyBoltLauncher_C',
 '/Game/Topaz/Abilities/Weapons/HeavyHonorfusor/BP_Projectile_Topaz_HeavyHonorfusor.BP_Projectile_Topaz_HeavyHonorfusor_C',
 '/Game/Topaz/Abilities/Weapons/HeavySpinfusor/BP_Projectile_Topaz_HeavySpinfusor.BP_Projectile_Topaz_HeavySpinfusor_C',
 '/Game/Topaz/Abilities/Weapons/HeavySpinfusorXD/BP_Projectile_Topaz_HeavySpinfusorXD.BP_Projectile_Topaz_HeavySpinfusorXD_C',
 '/Game/Topaz/Abilities/Weapons/Honorfusor/BP_Projectile_Topaz_Honorfusor.BP_Projectile_Topaz_Honorfusor_C',
 '/Game/Topaz/Abilities/Weapons/Jackal/BP_Projectile_Jackal.BP_Projectile_Jackal_C',
 '/Game/Topaz/Abilities/Weapons/LightChaingun/BP_Projectile_Topaz_LightChaingun.BP_Projectile_Topaz_LightChaingun_C',
 '/Game/Topaz/Abilities/Weapons/LightHonorfusor/BP_Projectile_Topaz_LightHonorfusor.BP_Projectile_Topaz_LightHonorfusor_C',
 '/Game/Topaz/Abilities/Weapons/LightSpinfusor/BP_Projectile_Topaz_LightSpinfusor.BP_Projectile_Topaz_LightSpinfusor_C',
 '/Game/Topaz/Abilities/Weapons/LightSpinfusorXD/BP_Projectile_Topaz_LightSpinfusorXD.BP_Projectile_Topaz_LightSpinfusorXD_C',
 '/Game/Topaz/Abilities/Weapons/NovaColt/BP_Projectile_Topaz_NovaColt.BP_Projectile_Topaz_NovaColt_C',
 '/Game/Topaz/Abilities/Weapons/PhaseRifle/BP_Projectile_Topaz_PhaseRifle.BP_Projectile_Topaz_PhaseRifle_C',
 '/Game/Topaz/Abilities/Weapons/PlasmaGun/BP_Projectile_Topaz_PlasmaGun.BP_Projectile_Topaz_PlasmaGun_C',
 '/Game/Topaz/Abilities/Weapons/SaberLauncher/BP_Projectile_Topaz_SaberLauncher.BP_Projectile_Topaz_SaberLauncher_C',
 '/Game/Topaz/Abilities/Weapons/Sparrow/BP_Projectile_Topaz_Sparrow.BP_Projectile_Topaz_Sparrow_C',
 '/Game/Topaz/Abilities/Weapons/Spinfusor/BP_Projectile_Topaz_Spinfusor.BP_Projectile_Topaz_Spinfusor_C',
 '/Game/Topaz/Abilities/Weapons/SpinfusorXD/BP_Projectile_Topaz_SpinfusorXD.BP_Projectile_Topaz_SpinfusorXD_C',
 '/Game/Topaz/Abilities/Weapons/ThrowingKnives/BP_Projectile_Topaz_ThrowingKnives.BP_Projectile_Topaz_ThrowingKnives_C',
 '/Game/Topaz/Abilities/Weapons/Thumper/BP_Projectile_Topaz_Thumper.BP_Projectile_Topaz_Thumper_C',
}
local CHARACTER='/Game/Common/Character/BP_ValChar_Master.BP_ValChar_Master_C'
local replicas={}
local function bounded(n,limit) return type(n)=='number' and math.abs(n)<=limit end
local function xyz(v,limit) return v and bounded(v.X,limit) and bounded(v.Y,limit) and bounded(v.Z,limit) end
local function transform(p,q)
 return {Translation=p,Rotation=q,Scale3D={X=1,Y=1,Z=1}}
end

-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env)
 local valid,world,owned=env.valid,env.world,{}
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function guard(replica)
  env.scope()
  assert(valid(world) and valid(env.sys),'invalid vehicle world')
  assert((replica and env.replica==true) or (not replica and not env.replica),'wrong vehicle service side')
  local standalone=env.sys:IsStandalone(world)
  assert(standalone==false and type(env.paired)=='function' and env.paired(world)==true,
         'verified vehicle world required')
  assert(env.sys:IsServer(world)==(not replica),'wrong vehicle network side')
 end
 local function empty(pawn)
  return valid(pawn) and same(pawn:GetWorld(),world) and pawn:HasAuthority()==true
     and not valid(pawn.Controller) and not valid(pawn.PlayerState)
 end
 local function forget(key,pawn)
  guard()
  local saved=owned[key]
  if valid(pawn) or not saved or not rawequal(saved.pawn,pawn) then return false end
  if saved.model and not saved.model.release() then return false end
  owned[key]=nil
  return true
 end
 local function release(pawn)
  guard()
  assert(empty(pawn),'invalid or occupied vehicle')
  local key=pawn:GetAddress()
  local saved=owned[key]
  assert(saved and same(pawn,saved.pawn) and pawn:GetFullName()==saved.name,'unowned vehicle')
  if saved.model then assert(saved.model.release(),'vehicle attachment release failed') end
  pawn:K2_DestroyActor()
  owned[key]=nil
  return true
 end
 -- FIX(vehicle-box-shot-channel) T3BackEndServer#1645: the channels, read only from classes already in memory (never
 -- loaded here: that would stall the frame a hull first appears). A class not yet in memory, and the character mesh's
 -- channel if it could not be read, are read again at each later hull build; a channel found then is added to the
 -- boxes of every hull still on its ledger (owned on the host, replicas on a Starter), each box only while that same
 -- hull still owns it. Without the mesh's channel nothing is added, so no answer a player's body uses can change.
 -- Depends on: StaticFindObject (UE4SS) finding a loaded Blueprint class's defaults as Default__<class>; release(),
 -- forget() and unbind_replica() taking a hull's entry off its ledger when the hull goes.
 local shots={channels={},parts={},own={},read={},names={}}
 local function channel(n) return math.type(n)=='integer' and n>=0 and n<32 end
 local function present(path)
  local object=StaticFindObject((path:gsub('%.([%w_]+)$','.Default__%1')))
  assert(valid(object),'not in memory')
  return object
 end
 -- Reads what is still missing; returns the channels found this time.
 local function shotChannels()
  local fresh={}
  if not shots.mesh then
   local ok,part,mesh=pcall(function()
    local part=present(CHARACTER).Mesh
    -- FIX(test-lines-null-reads) T3BackEndServer#1656 [MUST STAY ACTIVE]: no read from a part that isn't valid(); a read on a null engine
    -- object ends the game, pcall or not. Depends on: valid() asking the engine (IsValid) first.
    assert(valid(part),'body mesh unavailable')
    return part,part:GetCollisionObjectType()
   end)
   if ok and channel(mesh) then shots.mesh,shots.meshPart=mesh,part;fresh.mesh=true end
  end
  for _,path in ipairs(SHOT_CLASSES) do
   if not shots.read[path] then
    local fine,part,ch=pcall(function()
     local part=present(path):GetCollisionComp()
     assert(valid(part),'collision part unavailable')
     return part,part:GetCollisionObjectType()
    end)
    if fine and channel(ch) then
     shots.read[path]=true
     shots.parts[#shots.parts+1]=part
     shots.own[#shots.parts]=ch -- vehicle-shot-box: the class's own type, for the engine's rule in shotStops()
     shots.names[#shots.parts]=path:match('%.([%w_]+)$') -- vehicle-shot-box: for passes= and the types line
     if not shots.channels[ch] then shots.channels[ch]=true;fresh[#fresh+1]=ch end
    end
   end
  end
  return fresh
 end
 -- The channels a box blocks for projectiles: never the capsule's own (kept) or the character mesh's.
 local function shotBlocks(kept)
  local list={}
  if shots.mesh then
   for ch in pairs(shots.channels) do if ch~=kept and ch~=shots.mesh then list[#list+1]=ch end end
  end
  table.sort(list)
  return list
 end
 -- FIX(vehicle-shot-box) T3BackEndServer#1645: each shape has a shot box: the same place, size and bone as its hull box,
 -- query only, no overlap events, answering block to each projectile channel the hull boxes block and nothing to any
 -- other channel, so traces by channel, sight, movement and the camera pass through it. Its object type is Vehicle
 -- (6), switched on once any projectile class read so far answers it with block: the engine stops a shot only when
 -- both sides block, the weaker answer deciding, so those classes stop on it and the others pass as they did before.
 -- The line then says partial and names the classes that pass (passes=), never ready; off, and fault, only while no
 -- read class blocks it; a later read where one does switches every live hull's box on. From the reading of every
 -- object query in host and Starter (the list on #1645), Vehicle is found only by the vehicle shot ray, which keeps
 -- what blocks WorldDynamic, so nothing else sees the box. No other type is taken: WorldDynamic is also found by the
 -- base turret's far head line, the observation turret, the slow field's step line and the flag lines, and
 -- WorldStatic by splash origins, lightning cover, fall damage, base placement, the hitscan check and bot routes.
 -- A shot stopping on it is the hull's (vehicle_damage.lua box.shot, isBox()).
 -- Depends on: shotBlocks() above; each class's default collision part answering GetCollisionResponseToChannel;
 -- vehicle_ground.lua blocks() allowing a shot hit on type 6; no other object query listing type 6.
 local SHOT_TYPES={6} -- Vehicle only: no other query changes (the list on #1645)
 local WORLD={[0]=true,[1]=true,[6]=true} -- types the box never answers, even when a projectile class has one
 -- The answer of a part to a type (0 ignore, 1 overlap, 2 block), or nil when it can't be read.
 local function answer(part,ch)
  if not valid(part) then return end -- test-lines-null-reads
  local ok,a=pcall(function() return part:GetCollisionResponseToChannel(ch) end)
  if ok and (a==0 or a==1 or a==2) then return a end
 end
 local function shotType()
  if #shots.parts==0 then return end
  for _,ch in ipairs(SHOT_TYPES) do
   for _,part in ipairs(shots.parts) do
    if answer(part,ch)==2 then return ch end -- vehicle-shot-box: one class that blocks it is enough
   end
  end
 end
 -- FIX(vehicle-shot-types) T3BackEndServer#1645: one line with every read class's answers to every object type
 -- (b block, o overlap, i ignore, u unread), and the classes that do not block WorldStatic, WorldDynamic or Vehicle by
 -- name: one match shows which type shots stop on, if Vehicle turns out not to be it. Readings only, from the
 -- classes already read; built and written only when a class has been read since the last one (class defaults do
 -- not change, so nothing else changes it), never at every hull build; at most TYPE_LINES a match.
 -- Depends on: shotChannels() keeping each read class's part and short name in the same order (shots.parts, names).
 local TYPE_LINES,NAMED=8,10
 local function typesLine()
  local cols,names={},{[0]={},[1]={},[6]={}}
  for ch=0,31 do
   local n={[0]=0,[1]=0,[2]=0,u=0}
   for i,part in ipairs(shots.parts) do
    local a=answer(part,ch)
    if a then n[a]=n[a]+1 else n.u=n.u+1 end
    if names[ch] and a~=2 then names[ch][#names[ch]+1]=shots.names[i] end
   end
   local got={}
   for _,k in ipairs({{2,'b'},{1,'o'},{0,'i'},{'u','u'}}) do
    if n[k[1]]>0 then got[#got+1]=k[2]..n[k[1]] end
   end
   cols[#cols+1]=ch..':'..table.concat(got,',')
  end
  local said={}
  for _,ch in ipairs({0,1,6}) do
   local list,more=names[ch],''
   if #list>NAMED then more=',+'..(#list-NAMED);list={table.unpack(list,1,NAMED)} end
   said[#said+1]=('no_block_%d=%s'):format(ch,#list>0 and table.concat(list,',')..more or '-')
  end
  return ('VEHICLE_SHOT_TYPES|read=%d|%s|%s'):format(#shots.parts,table.concat(cols,'|'),table.concat(said,'|'))
 end
 local function typesNote()
  if not env.report or #shots.parts==0 or (shots.typeLines or 0)>=TYPE_LINES then return end
  if #shots.parts==(shots.typesRead or 0) then return end -- no class read since the last line
  shots.typesRead,shots.typeLines=#shots.parts,(shots.typeLines or 0)+1
  pcall(env.report,typesLine())
 end
 -- The shot box's answers: block to each projectile channel the hull boxes block, never a world type. Nil until
 -- the body mesh is read (its channel is never one the box answers).
 local function shotAnswers(kept)
  local part,list=shots.meshPart,{}
  if not (shots.mesh and valid(part)) then return end -- test-lines-null-reads
  for _,ch in ipairs(shotBlocks(kept)) do
   if not WORLD[ch] then list[ch]=2 end
  end
  if next(list) then return list end
 end
 -- The engine's rule: a class stops on a box of type kind only when it blocks kind and the box blocks the class's
 -- own type; the weaker of the two answers decides.
 local function shotStops(kind,answers)
  local stops=0
  if not (kind and answers) then return stops end
  for i,part in ipairs(shots.parts) do
   local mine=answer(part,kind)
   if mine and math.min(mine,answers[shots.own[i]] or 0)==2 then stops=stops+1 end
  end
  return stops
 end
 -- One line at the first build of a match world, and one more each time a later build adds channels: which channels
 -- the boxes block, which classes are not read yet, and how each read class answers the box's own channel (the engine
 -- stops a shot only when both sides block).
 local function shotNote(kept,state)
  if not env.report then return end
  local meets,sees,tried={[0]=0,[1]=0,[2]=0},{[0]=0,[1]=0,[2]=0},{}
  for _,part in ipairs(shots.parts) do
   if valid(part) then -- test-lines-null-reads
    local ok,answer=pcall(function() return part:GetCollisionResponseToChannel(kept) end)
    if ok and meets[answer] then meets[answer]=meets[answer]+1 end
    -- vehicle-shot-box: and the same class's answer to the shot box's type.
    ok,answer=pcall(function() return shots.kind and part:GetCollisionResponseToChannel(shots.kind) end)
    if ok and sees[answer] then sees[answer]=sees[answer]+1 end
    for _,ch in ipairs(SHOT_TYPES) do
     ok,answer=pcall(function() return part:GetCollisionResponseToChannel(ch) end)
     if ok and answer==2 then tried[ch]=(tried[ch] or 0)+1 end
    end
   end
  end
  local answers=shotAnswers(kept)
  local said={}
  if answers then
   for _,ch in ipairs(shotBlocks(kept)) do
    if answers[ch] then said[#said+1]=ch..':'..answers[ch] end -- never a world or vehicle type
   end
  end
  local unread={}
  for _,path in ipairs(SHOT_CLASSES) do
   if not shots.read[path] then unread[#unread+1]=path:match('%.([%w_]+)$') end
  end
  local blocked=shotBlocks(kept)
  -- vehicle-shot-box: stops=k/read by the engine's rule; below every read class it is a fault, never ready.
  local stops=shotStops(shots.kind,answers)
  -- vehicle-shot-box: some classes stop and the rest pass as before: partial, with the ones that pass; none: fault.
  local passes={}
  if answers and shots.kind and stops<#shots.parts then
   for i,part in ipairs(shots.parts) do
    local mine=answer(part,shots.kind)
    if not (mine and math.min(mine,answers[shots.own[i]] or 0)==2) then passes[#passes+1]=shots.names[i] end
   end
  end
  if answers and stops==0 and #shots.parts>0 then state='fault'
  elseif answers and stops<#shots.parts then state='partial' end
  local types={}
  for _,ch in ipairs(SHOT_TYPES) do types[#types+1]=ch..':block'..(tried[ch] or 0) end
  pcall(env.report,('VEHICLE_BOX_SHOT|%s|blocked=%s|read=%d|unread=%s|box_channel=%d|meets=block:%d,overlap:%d,ignore:%d'
   ..'|shot_box=%s|shot_answers=%s|shot_meets=block:%d,overlap:%d,ignore:%d|stops=%d/%d|tried=%s|passes=%s')
   :format(state,#blocked>0 and table.concat(blocked,',') or '-',#shots.parts,
    #unread>0 and table.concat(unread,',') or '-',kept,meets[2],meets[1],meets[0],
    answers and tostring(shots.kind or 'none') or 'unavailable',#said>0 and table.concat(said,',') or '-',
    sees[2],sees[1],sees[0],stops,#shots.parts,table.concat(types,','),
    #passes>0 and table.concat(passes,',',1,math.min(#passes,NAMED))..(#passes>NAMED and ',+'..(#passes-NAMED) or '')
    or '-'))
 end
 -- At each build: read what is missing, add anything new to the boxes built before, say so.
 local function shotUpdate(kept)
  local before,was,read=#shotBlocks(kept),shots.kind,#shots.parts
  shotChannels()
  -- vehicle-shot-box: the type, chosen again from every class read so far; once on, it stays (a class read later
  -- that passes makes the line partial).
  shots.kind=shotType() or was
  local blocks=shotBlocks(kept)
  if #blocks>before or shots.kind~=was then
   for _,ledger in ipairs({owned,replicas}) do
    for key,ticket in pairs(ledger) do
     local p=ticket.pawn
     if ticket.boxes and valid(p) and not (env.destroyed and env.destroyed(p)) and p:GetAddress()==key
        and p:GetFullName()==ticket.name then
      for _,c in ipairs(ticket.boxes) do
       pcall(function()
        if valid(c) and same(c:GetOwner(),p) then
         for _,ch in ipairs(blocks) do c:SetCollisionResponseToChannel(ch,2) end
        end
       end)
      end
      -- vehicle-shot-box: a shot box takes each new projectile channel, and the type chosen now, then is on.
      local answers=ticket.shots and shotAnswers(kept)
      for _,c in ipairs(answers and ticket.shots or {}) do
       pcall(function()
        if valid(c) and same(p,c:GetOwner()) then
         for ch,a in pairs(answers) do c:SetCollisionResponseToChannel(ch,a) end
         if shots.kind then c:SetCollisionObjectType(shots.kind);c:SetCollisionEnabled(1) end
        end
       end)
      end
     end
    end
   end
  end
  typesNote() -- vehicle-shot-types
  if not shots.noted then
   shots.noted=true
   shotNote(kept,shots.mesh and 'ready' or 'unavailable')
  elseif #blocks>before or shots.kind~=was or #shots.parts>read then
   shotNote(kept,'added')
  end
  return blocks
 end
 local function attach(pawn,kind,parent,made)
  local c=pawn:AddComponentByClass(env.load_class(kind),true,
    transform({X=0,Y=0,Z=0},{X=0,Y=0,Z=0,W=1}),false)
  assert(valid(c) and same(c:GetOwner(),pawn),'vehicle component unavailable')
  made[#made+1]=c
  if kind=='BoxComponent' then c:SetCollisionEnabled(0) end
  c:SetMobility(2)
  assert(c:K2_AttachToComponent(parent,FName('None'),2,2,2,false),'vehicle attachment failed')
  return c
 end
 local function build(pawn,record,shapes,made,ticket)
  local capsule=pawn.CapsuleComponent
  assert(same(capsule,pawn.RootComponent) and same(capsule:GetOwner(),pawn),'missing vehicle capsule')
  local body=attach(pawn,'SceneComponent',capsule,made)
  body:K2_SetRelativeRotation({Pitch=0,Yaw=-90,Roll=0},false,{},true)
  record.body=body
  local responses={}
  for i=0,31 do responses[i]=capsule:GetCollisionResponseToChannel(i) end
  -- Only hull boxes receive the physical disc, stock blast test and
  -- mortar. Never change the parked infantry's collision profile.
  responses[1],responses[15],responses[23]=2,2,2
  -- FIX(vehicle-box-shot-channel) T3BackEndServer#1645: and each projectile class's own channel, so a disc stops on a
  -- hull as on a wall. Never the capsule's own channel or the character mesh's: players move and are hit as before.
  -- Depends on: shotChannels() above; both spawn() and bind_replica() building their boxes here.
  local kept=capsule:GetCollisionObjectType()
  for _,ch in ipairs(shotUpdate(kept)) do
   responses[ch]=2
  end
  -- vehicle-shot-box: each shape also gets a shot box (shotAnswers() above), in the same place, size and bone, on the
  -- type chosen by reading; the hull boxes stay as they were, for movement.
  -- Depends on: attach() keeping the box in made (unbind_replica()) and on the hull actor.
  local answers=shotAnswers(kept)
  for i,shape in ipairs(shapes) do
   local c=attach(pawn,'BoxComponent',body,made)
   c:K2_SetRelativeTransform(transform(shape.location,shape.rotation),false,{},true)
   c:SetBoxExtent(shape.extent,false)
   c:SetCollisionObjectType(capsule:GetCollisionObjectType())
   for ch=0,31 do c:SetCollisionResponseToChannel(ch,responses[ch]) end
   -- vehicle-box-shot-channel: kept with the hull's ledger entry, so a channel found later reaches this box too.
   ticket.boxes=ticket.boxes or {}
   ticket.boxes[#ticket.boxes+1]=c
   c:SetCollisionEnabled(1)
   assert(c:GetCollisionEnabled()==1,'vehicle box unavailable')
   -- FIX(vehicle-board-seat-line) T3BackEndServer#1266: the box's bone (the pack's Driver, Passenger ...), for the
   -- boarding line to the seat.
   -- Depends on: asset_pack_shapes.lua world_shapes() handing the bone on; vehicle_ground.lua access() reading it.
   record.boxes[i]={component=c,extent=shape.extent,bone=shape.bone}
   if answers then -- vehicle-shot-box
    local s
    local fine,why=pcall(function()
     s=attach(pawn,'BoxComponent',body,made)
     s:K2_SetRelativeTransform(transform(shape.location,shape.rotation),false,{},true)
     s:SetBoxExtent(shape.extent,false)
     s:SetGenerateOverlapEvents(false)
     s:SetCollisionResponseToAllChannels(0)
     for ch,a in pairs(answers) do s:SetCollisionResponseToChannel(ch,a) end
     -- No type every class blocks yet: the box stays off (attach() made it so) until shotUpdate() finds one.
     if shots.kind then
      s:SetCollisionObjectType(shots.kind)
      s:SetCollisionEnabled(1)
      assert(s:GetCollisionEnabled()==1,'vehicle shot box unavailable')
     end
     ticket.shots=ticket.shots or {}
     ticket.shots[#ticket.shots+1]=s
     record.boxes[i].shot=s
    end)
    if not fine then
     -- A shot box that can't be made never costs the hull: this hull's shot boxes go, and it is hit as before.
     answers=nil
     for j=#made,1,-1 do
      local c=made[j]
      local shot=rawequal(c,s)
      for k=1,i do shot=shot or (record.boxes[k] and rawequal(record.boxes[k].shot,c)) end
      if shot then pcall(function() c:K2_DestroyComponent(pawn) end);table.remove(made,j) end
     end
     for k=1,i do if record.boxes[k] then record.boxes[k].shot=nil end end
     ticket.shots=nil
     if env.report and not shots.failed then
      shots.failed=true
      pcall(env.report,'VEHICLE_SHOT_BOX|unavailable|'..tostring(why):sub(1,120))
     end
    end
   end
  end
  capsule:SetCollisionEnabled(0)
  assert(capsule:GetCollisionEnabled()==0,'vehicle capsule still enabled')
 end
 local function prepare(role,team)
  assert(seats[role],'invalid vehicle role')
  local rows=env.rows
  local row=rows.roles[role]
  -- FIX(vehicle-pack-seat-frame) T3FrontEndClient#258
  -- Depends on: the paired pack reader normalizing vehicle boxes to +Y forward before world_shapes.
  local pack=(rows.vehicles and rows.vehicles.pack) or 'TA-VEH'
  assert(row and row.pack==pack and pack:match('^[A-Z0-9]+%-VEH$'),'vehicle role required')
  local shapes=assert(env.shapes.world_shapes(row,identity,rows.cm_per_unit))
  assert(#shapes>0 and #shapes==#row.shapes,'missing vehicle boxes')
  for _,s in ipairs(shapes) do
   assert(s.kind=='box' and xyz(s.extent,10000) and xyz(s.location,10000),'invalid vehicle box')
  end
  local class=env.load_class('Character')
  assert(valid(class) and class:GetFullName()=='Class /Script/Engine.Character','invalid vehicle class')
  return class,shapes,{role=role,team=team,seats=row.driver_only and {'Seat_Driver'} or {table.unpack(seats[role])},boxes={}}
 end
 -- Keep the exact Lua handle per service. After despawn even GetAddress is
 -- unsafe, and another pawn may already occupy that slot in the shared index.
 local bindings=setmetatable({}, {__mode='k'})
 local function unbind_replica(pawn)
  guard(true)
  local key=assert(bindings[pawn],'unowned vehicle replica')
  local saved=replicas[key]
  -- FIX(vehicle-deleted-replica) #1107 [MUST STAY ACTIVE]: a hull the engine has deleted is gone, though its handle
  -- still reads valid until the engine frees it. Its components go with it; touching them broke the clean-up and
  -- stopped the vehicles for the match, the ride's exit view with them (GS01, Dec 24).
  -- Depends on: env.destroyed, the engine's own word on an actor (client.lua and network.lua), reaching this
  -- service through the station's ctx.
  if not valid(pawn) or (env.destroyed and env.destroyed(pawn)) then
   if saved and rawequal(saved.pawn,pawn) then replicas[key]=nil end
   bindings[pawn]=nil
   return true
  end
  assert(saved and rawequal(saved.pawn,pawn) and pawn:GetAddress()==key
         and pawn:GetFullName()==saved.name and same(pawn:GetWorld(),world)
         and same(pawn:GetClass(),saved.class) and pawn:HasAuthority()==false
         and pawn.bReplicates==true,'invalid vehicle replica')
  local capsule,made=saved.capsule,saved.made
  assert(same(capsule,pawn.CapsuleComponent) and same(capsule,pawn.RootComponent)
         and same(capsule:GetOwner(),pawn),'foreign replica capsule')
  -- Validate all owners before changing anything. Keep failures reserved for
  -- retry, and remove only local children, in reverse creation order.
  for _,c in ipairs(made) do
   assert(not valid(c) or same(c:GetOwner(),pawn),'foreign replica component')
  end
  for i=#made,1,-1 do
   local c=made[i]
   if valid(c) then c:K2_DestroyComponent(pawn) end
   made[i]=nil
  end
  if capsule:GetCollisionEnabled()~=saved.mode then capsule:SetCollisionEnabled(saved.mode) end
  assert(capsule:GetCollisionEnabled()==saved.mode,'vehicle replica collision restore failed')
  replicas[key],bindings[pawn]=nil,nil
  return true
 end
 -- Only the caller can match the model announcement to a replicated actor.
 -- This side never spawns, possesses, releases or destroys that actor.
 local function bind_replica(pawn,role)
  guard(true)
  local class,shapes,record=prepare(role)
  assert(valid(pawn) and same(pawn:GetWorld(),world) and same(pawn:GetClass(),class)
         and pawn:HasAuthority()==false and pawn.bReplicates==true,'invalid vehicle replica')
  local key=pawn:GetAddress()
  for address,saved in pairs(replicas) do
   if not valid(saved.pawn) then replicas[address]=nil end
  end
  assert(not replicas[key] and not bindings[pawn],'vehicle replica already bound')
  local capsule=pawn.CapsuleComponent
  assert(same(capsule,pawn.RootComponent) and same(capsule:GetOwner(),pawn),'missing replica capsule')
  local mode=capsule:GetCollisionEnabled()
  assert(type(mode)=='number' and mode%1==0 and mode>=0 and mode<=5,'unknown capsule collision mode')
  local made={}
  replicas[key]={pawn=pawn,name=pawn:GetFullName(),class=class,capsule=capsule,mode=mode,made=made}
  bindings[pawn]=key
  local ok,why=pcall(build,pawn,record,shapes,made,replicas[key])
  if ok then return record end
  unbind_replica(pawn)
  error(why)
 end
 local function spawn(role,team,pad)
  guard()
  assert(team==1 or team==2,'invalid vehicle team')
  local p,r=pad.location,pad.rotation
  assert(xyz(p,2000000) and r and bounded(r.Pitch,360) and bounded(r.Yaw,360)
         and bounded(r.Roll,360),'invalid vehicle pad')
  local class,shapes,record=prepare(role,team)
  if env.paired then
   assert(type(env.model_for)=='function' and type(env.pad_clear)=='function','vehicle station dependencies missing')
  end
  local pawn,api,pose
  if role=='grav_cycle' or role=='assault_tank' then
   -- FIX(vehicle-pad-and-binding) backend #890, Starter #258
   -- Depends on: AlwaysSpawn skips stock capsule adjustment. The station
   -- still sweeps every TA hull box before publishing and before boarding.
   api=StaticFindObject('/Script/Engine.Default__GameplayStatics')
   assert(valid(api) and api:GetFullName()=='GameplayStatics /Script/Engine.Default__GameplayStatics',
          'vehicle gameplay statics unavailable')
   pose=transform(p,env.shapes.rotator_quat({r.Pitch,r.Yaw,r.Roll}))
   pawn=api:BeginDeferredActorSpawnFromClass(world,class,pose,1,nil,0)
  else
   pawn=world:SpawnActor(class,p,r)
  end
  assert(empty(pawn) and same(pawn:GetClass(),class),'invalid vehicle spawn')
  local key=pawn:GetAddress()
  assert(not owned[key],'vehicle already owned')
  owned[key]={pawn=pawn,name=pawn:GetFullName()}
  local ok,why=pcall(function()
   if api then
    local finished=api:FinishSpawningActor(pawn,pose,0)
    assert(same(finished,pawn) and empty(pawn) and same(pawn:GetClass(),class),
           'vehicle finish identity mismatch')
   end
   local at=pawn:K2_GetActorLocation()
   -- #890. SpawnActor may depenetrate a stock Character capsule before
   -- the station can replace it with the vehicle's actual collision boxes.
   local dx,dy,dz=at.X-p.X,at.Y-p.Y,at.Z-p.Z
   local shift=dx*dx+dy*dy+dz*dz
   assert(shift>=0 and shift<math.huge,'invalid spawn position')
   if env.report and shift>1 then
    -- Diagnostics must not change boarding on builds without the getters.
    local ok,description=pcall(function()
     local root=pawn.RootComponent
     local name=root:GetClass():GetFullName()
     if not same(root,pawn.CapsuleComponent) then return name end
     return ('%s|radius_cm=%.2f|half_height_cm=%.2f'):format(
       name,root:GetScaledCapsuleRadius(),root:GetScaledCapsuleHalfHeight())
    end)
    env.report(('VEHICLE_SPAWN_ROOT|%s|dx=%.2f|dy=%.2f|dz=%.2f|%s'):format(
      role,dx,dy,dz,ok and description or 'bounds_unavailable'))
   end
   if shift>1 then
    local delta=('dx=%.2f|dy=%.2f|dz=%.2f'):format(dx,dy,dz)
    assert(env.paired and role~='scout_flier' and shift<=200^2,
           'vehicle pad blocked: spawn displacement '..delta)
   end
   local angle=pawn:K2_GetActorRotation()
   for _,axis in ipairs({'Pitch','Yaw','Roll'}) do
    assert(math.abs((angle[axis]-r[axis]+180)%360-180)<.1,'vehicle rotation shifted')
   end
   build(pawn,record,shapes,{},owned[key])
   if env.paired then
    -- Never choose another pad or add lift. Move only our new empty pawn
    -- after the capsule is off, then test its actual hull before publishing.
    if shift>1 then
     assert(empty(pawn) and pawn:K2_SetActorLocation(p,false,{},true),'pad correction refused')
     local final=pawn:K2_GetActorLocation()
     assert((p.X-final.X)^2+(p.Y-final.Y)^2+(p.Z-final.Z)^2<=1,'pad correction missed')
    end
    assert(env.pad_clear(pawn,record.boxes)==true,'vehicle pad blocked: hull overlap')
    local model=assert(env.model_for(role),'vehicle presentation unavailable')
    assert(model.team()==nil,'vehicle attachment already assigned')
    model.prepare(world)
    -- Own the attachment before publishing so a partial publish rolls back.
    owned[key].model=model
    pawn.CharacterMovement.DefaultLandMovementMode=5
    assert(pawn.CharacterMovement.DefaultLandMovementMode==5,'vehicle restart mode unavailable')
    model.publish(pawn,team)
    assert(model.team()==team and empty(pawn),'vehicle publication mismatch')
    record.model=model
   end
  end)
  if not ok then
   if valid(pawn) then release(pawn) else forget(key,pawn) end
   error(why)
  end
  return pawn,record
 end
 local function checked(fn,...)
  local ok,a,b=pcall(fn,...)
  if not ok then return nil,tostring(a) end
  return a,b
 end
 return {forget=forget,spawn=function(...)return checked(spawn,...)end,
         bind_replica=function(...)return checked(bind_replica,...)end,
         unbind_replica=function(...)return checked(unbind_replica,...)end,
         release=function(pawn)return checked(release,pawn)end}
end
