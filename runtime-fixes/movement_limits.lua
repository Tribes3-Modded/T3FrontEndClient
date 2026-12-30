-- A lobby's player movement limits (T3BackEndServer#1494): the jets' top speed, whether jets brake a faster player,
-- the fastest fall, the ski top speed, a flag carrier's top speed and a flag carrier's extra air drag. Shared byte for byte by the host (runtime-fixes/movement_limits.lua) and the Starter
-- (T3FrontEndClient runtime-fixes/movement_limits.lua); shared-contracts.json pins this copy. Both sides read the same
-- 'player' rules from the match (gameplay_settings.py), so the owning client predicts with the host's values.
--
-- A rule of -1 or a missing rule leaves the game's own values alone: nothing is written. km/h rules: 0 is no limit, any
-- other value is that limit. jet_brake: 'off' turns the jets' braking above their top speed off; 'on' is the game's.
-- flag_air_drag: 'off' removes a flag carrier's extra air resistance; 'on' is the game's.
-- The fields are on the player's ValCharacterMovementComponent (class defaults read in the #1494 probe, Dec 30):
-- MaxJetpackSpeed (Light 8960 cm/s = 322.6 km/h), BrakingDecelerationJetpacking 250 and
-- JetpackBrakingDecelerationWithFlag 85, FallingZTerminalVelocity -8000 (downward speed only) and
-- TerminalVelocityOverride 18000, MaxSkiSpeed 6200 (223 km/h), MaxMoveSpeedWhileHoldingFlag 5700 (205 km/h; the game
-- slows a faster carrier by FlagDecelRateWhenFasterThanMaxSpeed, left alone) and AirResistanceWithFlag 0.010
-- (Medium 0.015, Heavy 0.020; unit not decoded, so only on or off). Each original value is saved and written back when the match's rules end.
-- The fields are 32-bit floats: what the game stores after a write (8333.333 for 300 km/h) is kept and compared,
-- never the Lua number written, so a field is rewritten only when the game changed it, and restored at the end.
--
-- An armor with a lobby speed cap (env.caps, km/h per armor as the lobby's Speed caps field: 0 is T3, 1..999 a cap,
-- 1000 no limit) has every limit its rules leave at the game's own value lifted (km/h rules 0) and the jets' braking
-- off; speed_caps.lua then clamps the total for 1..999. A rule the lobby changed in Gameplay settings keeps its value.
-- The flag carrier's air drag is drag, not a limit, and stays as the rules say.
--
-- FIX(player-movement-limits) T3BackEndServer#1494
-- FIX(speed-caps-lift) T3BackEndServer#1494: Speed caps lifts T3's own limits for its armor.
-- Depends on: the pawn class BP_TopazCharacter_<Armor>_C naming the armor, as speed_caps.lua reads it, and both sides
-- passing the lobby's speedCaps as env.caps.
-- Depends on: the retail field names above on ValCharacterMovementComponent, gameplay_settings.py's 'player' group
-- reaching both sides unchanged, and speed_caps.lua clamping after this, so a lobby cap still wins.
local POLL_MS=25
local SAMPLE_POLLS=80 -- one MOVEMENT_LIMITS_SAMPLE line every 2 s while a rule is active
local NO_LIMIT_CM_S=1e9

local function cm_s(kmh) return kmh/0.036 end

-- rule name -> the fields it writes; value(rule, original) gives the number written.
local NATIVE={
 jet_speed_limit_kmh={
  {property='MaxJetpackSpeed',value=function(kmh) return kmh==0 and NO_LIMIT_CM_S or cm_s(kmh) end},
 },
 jet_brake={
  {property='BrakingDecelerationJetpacking',value=function() return 0 end},
  {property='JetpackBrakingDecelerationWithFlag',value=function() return 0 end},
 },
 ski_speed_limit_kmh={
  {property='MaxSkiSpeed',value=function(kmh) return kmh==0 and NO_LIMIT_CM_S or cm_s(kmh) end},
 },
 flag_speed_limit_kmh={
  {property='MaxMoveSpeedWhileHoldingFlag',value=function(kmh) return kmh==0 and NO_LIMIT_CM_S or cm_s(kmh) end},
 },
 flag_air_drag={
  {property='AirResistanceWithFlag',value=function() return 0 end},
 },
 fall_speed_limit_kmh={
  -- Negative: the limit on downward speed. The override is the next limit above it, so it never stays below.
  {property='FallingZTerminalVelocity',value=function(kmh) return kmh==0 and -NO_LIMIT_CM_S or -cm_s(kmh) end},
  {property='TerminalVelocityOverride',value=function(kmh,original)
   if kmh==0 then return NO_LIMIT_CM_S end
   return math.max(original,cm_s(kmh))
  end},
 },
}
local ORDER={'jet_speed_limit_kmh','jet_brake','fall_speed_limit_kmh','ski_speed_limit_kmh','flag_speed_limit_kmh',
 'flag_air_drag'}
local LIMITS={jet_speed_limit_kmh=true,fall_speed_limit_kmh=true,ski_speed_limit_kmh=true,flag_speed_limit_kmh=true}
-- What a speed cap lifts, for each rule the lobby left alone.
local LIFTED={jet_speed_limit_kmh=0,jet_brake='off',fall_speed_limit_kmh=0,ski_speed_limit_kmh=0,flag_speed_limit_kmh=0}
local ARMORS={'light','medium','heavy'}
-- Choices that change the game only when 'off'.
local TOGGLES={jet_brake=true,flag_air_drag=true}

return function(env)
 local valid,report=env.valid,env.report
 local rules=type(env.rules)=='table' and env.rules or {}
 local caps=type(env.caps)=='table' and env.caps or {}
 local function changes(lifted)
  local list={}
  for _,name in ipairs(ORDER) do
   local value=rules[name]
   local set=(LIMITS[name] and type(value)=='number' and value==math.floor(value) and value>=0 and value<=1000)
    or (TOGGLES[name] and value=='off')
   if not set and lifted then value,set=LIFTED[name],LIFTED[name]~=nil end
   if set then list[#list+1]={name=name,value=value,fields=NATIVE[name]} end
  end
  return list
 end
 -- speed-caps-lift: one list for every armor, and its own for each armor with a cap.
 local active,byArmor,any=changes(false),{},false
 any=#active>0
 for _,armor in ipairs(ARMORS) do
  local cap=caps[armor]
  if type(cap)=='number' and cap>0 and cap<=1000 then byArmor[armor]=changes(true);any=true end
 end

 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function player_movement(pawn)
  if not valid(pawn) or pawn.bInitialized~=true then return end
  -- Player bodies only (people and bots), never base turrets, which also have bot player states.
  local armor=pawn:GetClass():GetFullName():match('%.BP_TopazCharacter_(%a+)_C$')
  if not armor then return end
  local movement=pawn.CharacterMovement
  if valid(movement) and same(movement:GetOwner(),pawn) then return movement,armor:lower() end
 end

 -- Saved originals, per component and field, so the match's end puts every value back.
 local saved,order,warned={},{},false
 local function apply(pawn)
  local movement,armor=player_movement(pawn)
  if not movement then return end
  local base=tostring(movement:GetAddress())
  for _,rule in ipairs(byArmor[armor] or active) do
   for _,field in ipairs(rule.fields) do
    local k=base..'|'..field.property
    local entry=saved[k]
    if entry and not same(entry.object,movement) then entry=nil end
    if not entry then
     local original=movement[field.property]
     if type(original)~='number' then
      if not warned then warned=true;report('MOVEMENT_LIMIT_FIELD_MISSING|'..rule.name..'|'..field.property) end
      goto next_field
     end
     entry={object=movement,property=field.property,original=original,value=field.value(rule.value,original)}
     saved[k]=entry;order[#order+1]=k
     report('MOVEMENT_LIMIT_SET|'..rule.name..'|'..field.property..'|from='..tostring(original)..'|to='..tostring(entry.value))
    end
    if entry.stored==nil or movement[field.property]~=entry.stored then
     movement[field.property]=entry.value;entry.stored=movement[field.property]
    end
    ::next_field::
   end
  end
  return movement
 end

 local function restore()
  local count=0
  for _,k in ipairs(order) do
   local entry=saved[k]
   if entry and valid(entry.object) and entry.stored~=nil and entry.object[entry.property]==entry.stored then
    entry.object[entry.property]=entry.original;count=count+1
   end
  end
  saved,order={},{}
  return count
 end

 local function sample(movement,pawn)
  local v=movement.Velocity
  local h=math.sqrt(v.X*v.X+v.Y*v.Y)
  report(('MOVEMENT_LIMITS_SAMPLE|kmh=%.0f|horizontal_kmh=%.0f|vertical_kmh=%.0f|jet=%s|MaxJetpackSpeed=%s|FallingZTerminalVelocity=%s|BrakingDecelerationJetpacking=%s|ski=%s|MaxSkiSpeed=%s|MaxMoveSpeedWhileHoldingFlag=%s|AirResistanceWithFlag=%s|authority=%s')
   :format(math.sqrt(h*h+v.Z*v.Z)*0.036,h*0.036,v.Z*0.036,tostring(movement.bIsJetpackActive),
    tostring(movement.MaxJetpackSpeed),tostring(movement.FallingZTerminalVelocity),
    tostring(movement.BrakingDecelerationJetpacking),tostring(movement.bWantsToSki),tostring(movement.MaxSkiSpeed),
    tostring(movement.MaxMoveSpeedWhileHoldingFlag),tostring(movement.AirResistanceWithFlag),tostring(pawn:HasAuthority())))
 end

 -- pawns(): the pawns this side moves itself (the host: every player's; the Starter: its own). live(): keep going.
 local running=false
 local function start(pawns,live)
  if running or not any then return end
  running=true
  local polls=0
  local function poll()
   local ok,again=pcall(function()
    if not live() then return false end
    if env.scope then env.scope() end
    polls=polls+1
    local fastest,fastest_pawn,top=nil,nil,-1
    for _,pawn in ipairs(pawns()) do
     local done,movement=pcall(apply,pawn)
     if not done then
      if not warned then warned=true;report('MOVEMENT_LIMIT_ERROR|'..tostring(movement):sub(1,250)) end
     elseif movement and polls%SAMPLE_POLLS==0 then
      local v=movement.Velocity
      local speed=v.X*v.X+v.Y*v.Y+v.Z*v.Z
      if speed>top then fastest,fastest_pawn,top=movement,pawn,speed end
     end
    end
    if fastest then pcall(sample,fastest,fastest_pawn) end
    return true
   end)
   if ok and again then ExecuteInGameThreadWithDelay(POLL_MS,poll)
   else
    running=false
    local done,count=pcall(restore)
    report('MOVEMENT_LIMITS_RESTORED|'..tostring(done and count or count))
    if not ok then report('MOVEMENT_LIMIT_ERROR|'..tostring(again):sub(1,250)) end
   end
  end
  local names={}
  for _,rule in ipairs(active) do names[#names+1]=rule.name..'='..rule.value end
  for _,armor in ipairs(ARMORS) do
   if byArmor[armor] then names[#names+1]=armor..'=lifted' end
  end
  report('MOVEMENT_LIMITS_READY|'..table.concat(names,','))
  poll()
 end

 return {start=start,apply=apply,restore=restore,active=any}
end
