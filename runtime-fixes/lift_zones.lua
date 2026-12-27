-- Map lift zones from a converted map's objectives.lua `lift_zones` field (T3BackEndServer#376,
-- Tribes3MapTool#148). Shared byte for byte by the host (host/lua/lift_zones.lua) and the client
-- (T3FrontEndClient lua/lift_zones.lua); shared-contracts.json pins this copy.
--
-- ta_conduit with jet_energy_free=true: while a pawn jets inside the zone, the energy it spent since the
-- last poll is given back through the native energy queue (ValCharacter:UpdateEnergy), so jetting costs
-- nothing there. Regeneration is untouched: energy_regen.lua and the native tick still own it. The host
-- result is authoritative; the client applies the same rule to its own pawn so its predicted energy bar
-- does not dip and snap back. Retail T3 lifts are native actors and never pass through this file.
local POLL_MS=50
-- FIX(lift-zone-capacity) Keep every convex piece of a multi-part conduit.
-- Depends on: identical host and Starter readers and the exporter limiting maps to 64 rows.
local MAX_ZONES=64
local MAX_PLANES=32
local PLANE_TOLERANCE_CM=1
local MAX_REFUND=20 -- energy per poll; native jet drain over 50 ms is a few points
local LIMIT_CM=2000000
local KINDS={ta_conduit=true}

local function finite(value)
 return type(value)=='number' and value==value and value>-LIMIT_CM and value<LIMIT_CM
end

local function point(value)
 return type(value)=='table' and #value==3 and finite(value[1]) and finite(value[2]) and finite(value[3])
end

-- One validated zone, or nil and the reason. Unknown kinds are reasons, not errors.
local function zone_row(row)
 if type(row)~='table' then return nil,'row' end
 local id=row.id
 if type(id)~='string' or #id<1 or #id>64 or not id:match('^[%w_%-]+$') then return nil,'id' end
 if not KINDS[row.kind] then return nil,'kind' end
 if row.jet_energy_free~=nil and type(row.jet_energy_free)~='boolean' then return nil,'jet_energy_free' end
 local low,high=row.box_min_cm,row.box_max_cm
 if not point(low) or not point(high) then return nil,'box' end
 for axis=1,3 do if not (low[axis]<high[axis]) then return nil,'box' end end
 local planes={}
 if row.planes_cm~=nil then
  local source=row.planes_cm
  if type(source)~='table' or #source<4 or #source>MAX_PLANES then return nil,'planes' end
  for i=1,#source do
   local plane=source[i]
   if type(plane)~='table' or #plane~=4 then return nil,'planes' end
   local nx,ny,nz,d=plane[1],plane[2],plane[3],plane[4]
   if not (finite(nx) and finite(ny) and finite(nz) and finite(d)) then return nil,'planes' end
   if math.abs(nx*nx+ny*ny+nz*nz-1)>0.001 then return nil,'planes' end
   planes[i]={nx,ny,nz,d}
  end
 end
 return {id=id,kind=row.kind,jet_energy_free=row.jet_energy_free==true,
         low={low[1],low[2],low[3]},high={high[1],high[2],high[3]},planes=planes}
end

-- Validated zones and the ids that were skipped with their reasons.
local function validate(rows)
 local zones,skipped,seen={}, {}, {}
 if rows==nil then return zones,skipped end
 if type(rows)~='table' then skipped[1]='lift_zones:table';return zones,skipped end
 for i=1,#rows do
  local zone,why=zone_row(rows[i])
  if zone and seen[zone.id] then zone,why=nil,'duplicate' end
  if zone and #zones>=MAX_ZONES then zone,why=nil,'limit' end
  if zone then
   zones[#zones+1]=zone;seen[zone.id]=true
  else
   local id=type(rows[i])=='table' and type(rows[i].id)=='string' and #rows[i].id<=64
            and rows[i].id:match('^[%w_%-]+$') or ('#'..i)
   skipped[#skipped+1]=id..':'..why
  end
 end
 return zones,skipped
end

local function contains(zone,x,y,z)
 local low,high=zone.low,zone.high
 if x<low[1] or y<low[2] or z<low[3] or x>high[1] or y>high[2] or z>high[3] then return false end
 for _,plane in ipairs(zone.planes) do
  if plane[1]*x+plane[2]*y+plane[3]*z>plane[4]+PLANE_TOLERANCE_CM then return false end
 end
 return true
end

-- The free-jetting zone holding (x,y,z), or nil.
local function free_jet_zone(zones,x,y,z)
 for _,zone in ipairs(zones) do
  if zone.jet_energy_free and contains(zone,x,y,z) then return zone end
 end
end

-- Pure policy for one pawn sample: returns the energy to give back (0 for none) and updates the row.
-- A drop counts while the pawn jets inside a free zone, or jetted inside one at the previous poll
-- (the drain of the last interval lands before the jet flag clears). Gains are kept.
-- A drop larger than MAX_REFUND in one poll is not jet drain (or an earlier refund never landed):
-- resynchronise instead of growing the refund.
local function refund(row,energy,jetting,inside)
 local amount=0
 local previous=row.energy
 if previous and energy<previous and inside and (jetting or row.jetting) then amount=previous-energy end
 if amount>MAX_REFUND then amount=0 end
 row.energy=energy+amount
 row.jetting=jetting and inside
 return amount
end

local api={validate=validate,contains=contains,free_jet_zone=free_jet_zone,refund=refund,poll_ms=POLL_MS}

return setmetatable(api,{__call=function(_,env)
 local valid,report,scope=assert(env.valid),assert(env.report),assert(env.scope)
 local side=env.side
 assert(side=='host' or side=='client','lift_zones_side_required')
 local signature=env.signature
 if signature then
  signature('/Script/Valhalla.ValCharacter:GetEnergy',{{'ReturnValue','FloatProperty',0}})
  signature('/Script/Valhalla.ValCharacter:UpdateEnergy',{{'DeltaEnergy','FloatProperty',0}})
 end
 local cache={} -- raw zone table -> validated zones
 local tracked={} -- pawn key -> row
 local stopped,scheduled=false,false
 local function zones_for(rows)
  local hit=cache[rows]
  if hit then return hit end
  local zones,skipped=validate(rows)
  hit={zones=zones}
  cache[rows]=hit
  report('LIFT_ZONES|side='..side..'|zones='..#zones..'|skipped='..table.concat(skipped,','):sub(1,400))
  return hit
 end
 -- FIX(lift-held-prediction) #811 T3FrontEndClient#724
 -- Depends on: the host accepting jet intent or a pressed GA_Jetpack spec
 -- before the movement active flag arrives. Other ability costs are not jets.
 local function held(pawn,movement)
  if movement.bWantsToJetpack==true then return true end
  local system=pawn.AbilitySystemComponent
  if not valid(system) then return false end
  local pressed=false
  system.ActivatableAbilities.Items:ForEach(function(_,item)
   local spec=item:get()
   if spec.InputPressed and valid(spec.Ability) and spec.Ability:GetClass():GetFullName()==
      'BlueprintGeneratedClass /Game/Abilities/Devices/Jet_Pack/GA_Jetpack.GA_Jetpack_C' then pressed=true end
  end)
  return pressed
 end
 local function tick_row(key,row)
  local pawn=row.pawn
  if not valid(pawn) or pawn:GetAddress()~=row.address or pawn:GetFullName()~=row.name then tracked[key]=nil;return end
  if not pawn.bInitialized or pawn:GetHealth()<=0 then row.energy,row.jetting=nil,false;return end
  local movement=pawn.CharacterMovement
  if not valid(movement) then return end
  local p=pawn:K2_GetActorLocation()
  local zone=free_jet_zone(row.zones,p.X,p.Y,p.Z)
  local jetting=movement.bIsJetpackActive==true
  if side=='client' and zone and not jetting then
   -- Missing ability data during possession must not stop future polls.
   local ok,pressed=pcall(held,pawn,movement)
   jetting=ok and pressed
  end
  local amount=refund(row,pawn:GetEnergy(),jetting,zone~=nil)
  if zone and zone~=row.zone then report('LIFT_ZONE_ENTER|side='..side..'|zone='..zone.id..'|pawn='..row.name) end
  row.zone=zone
  if amount>0 then
   pawn:UpdateEnergy(amount)
   if not row.reported then row.reported=true;report('LIFT_ZONE_FREE_JET|side='..side..'|zone='..zone.id..'|refund='..amount..'|pawn='..row.name) end
  end
 end
 local function schedule()
  ExecuteInGameThreadWithDelay(POLL_MS,function()
   if stopped then return end
   local ok,why=pcall(function()
    scope()
    for key,row in pairs(tracked) do tick_row(key,row) end
    schedule()
   end)
   if not ok then stopped=true;report('LIFT_ZONES_ERROR|side='..side..'|'..tostring(why):sub(1,500)) end
  end)
 end
 -- observe(pawn, rows): track this pawn against the map's raw lift_zones rows (nil clears it).
 return function(pawn,rows)
  if stopped or not valid(pawn) then return end
  local key=pawn:GetFullName()..'|'..tostring(pawn:GetAddress())
  local row=tracked[key]
  if rows==nil then tracked[key]=nil;return end
  local zones=zones_for(rows).zones
  if #zones==0 then tracked[key]=nil;return end
  if row and row.zones==zones then return end
  tracked[key]={pawn=pawn,address=pawn:GetAddress(),name=pawn:GetFullName(),zones=zones}
  if not scheduled then scheduled=true;schedule() end
 end
end})
