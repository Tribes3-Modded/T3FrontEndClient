-- TA Kismet launchers ("flingers") from a converted map's objectives.lua `launchers` field (T3BackEndServer#883,
-- Tribes3MapTool#398). Shared byte for byte by the host (host/lua/launchers.lua) and the client
-- (T3FrontEndClient lua/launchers.lua); shared-contracts.json pins this copy.
--
-- TA runs SeqAct_SetVelocity when a pawn starts touching the launcher's volume: the pawn's velocity is replaced by
-- a constant world velocity. velocity_cm_s is that velocity at the map's own scale: launches scale by distance only,
-- and nothing applies gravity to them (source_gravity_cm_s2 is recorded data). physics "keep" writes the movement
-- velocity as it is; "flying" and "falling" (TA set PHYS_Flying before every vertical launch) launch the character
-- with both overrides, so it leaves the ground. Team 1 or 2 launches only that CTF team. A launcher fires on entry,
-- once per touch; retrigger_s is kept per player (TA's ReTriggerDelay, 0.1 s by default, is per event). A touch is
-- the pawn's capsule meeting the volume, as TA's collision touch is, not its centre entering it.
-- The host result is authoritative; the client applies the same rule to its own pawn so it does not snap back.
-- FIX(ta-launchers) #883: a converted TA map's launchers set the touching player's velocity, as in TA.
-- Depends on: objective_layouts.lua keeping `launchers` on the map's descriptor, network.lua observing every ready
-- player's pawn, and Character:LaunchCharacter's parameters (checked by signature on the host).
local POLL_MS=30
local MAX_LAUNCHERS=32
local MAX_PLANES=32
local TOLERANCE_CM=1
local LIMIT_CM=2000000
local MAX_SPEED_CM_S=100000
local MAX_STEP_CM=3000 -- a longer step between two polls is a respawn or teleport: only where it ends counts
local MAX_RETRIGGER_S=60
local MAX_FIRE_REPORTS=200
local PHYSICS={keep=true,flying=true,falling=true}

local function finite(value)
 return type(value)=='number' and value==value and value>-LIMIT_CM and value<LIMIT_CM
end

local function point(value)
 return type(value)=='table' and #value==3 and finite(value[1]) and finite(value[2]) and finite(value[3])
end

-- One validated launcher, or nil and the reason.
local function launcher_row(row)
 if type(row)~='table' then return nil,'row' end
 local id=row.id
 if type(id)~='string' or #id<1 or #id>64 or not id:match('^[%w_%-]+$') then return nil,'id' end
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
 local v=row.velocity_cm_s
 if not point(v) then return nil,'velocity' end
 local speed=math.sqrt(v[1]*v[1]+v[2]*v[2]+v[3]*v[3])
 if not (speed>0 and speed<=MAX_SPEED_CM_S) then return nil,'velocity' end
 local team=row.team
 if team~=0 and team~=1 and team~=2 then return nil,'team' end
 if not PHYSICS[row.physics] then return nil,'physics' end
 local retrigger=row.retrigger_s
 if retrigger==nil then retrigger=0.1 end
 if type(retrigger)~='number' or not (retrigger>=0 and retrigger<=MAX_RETRIGGER_S) then return nil,'retrigger' end
 return {id=id,low={low[1],low[2],low[3]},high={high[1],high[2],high[3]},planes=planes,
         velocity={v[1],v[2],v[3]},team=team,physics=row.physics,retrigger=retrigger}
end

-- Validated launchers and the ids that were skipped with their reasons.
local function validate(rows)
 local launchers,skipped,seen={}, {}, {}
 if rows==nil then return launchers,skipped end
 if type(rows)~='table' then skipped[1]='launchers:table';return launchers,skipped end
 for i=1,#rows do
  local launcher,why=launcher_row(rows[i])
  if launcher and seen[launcher.id] then launcher,why=nil,'duplicate' end
  if launcher and #launchers>=MAX_LAUNCHERS then launcher,why=nil,'limit' end
  if launcher then
   launchers[#launchers+1]=launcher;seen[launcher.id]=true
  else
   local id=type(rows[i])=='table' and type(rows[i].id)=='string' and #rows[i].id<=64
            and rows[i].id:match('^[%w_%-]+$') or ('#'..i)
   skipped[#skipped+1]=id..':'..why
  end
 end
 return launchers,skipped
end

-- Whether a capsule (radius, half height; nil for a point) swept along a->b ({x,y,z} each) meets the launcher's
-- hull (its box and planes): each plane moves out by the capsule's reach along its normal. a==b tests one place.
local function hits(launcher,a,b,radius,half)
 radius=radius or 0
 local core=math.max(0,(half or 0)-radius)
 local t0,t1=0,1
 local dx,dy,dz=b[1]-a[1],b[2]-a[2],b[3]-a[3]
 local function limit(nx,ny,nz,d)
  local start=nx*a[1]+ny*a[2]+nz*a[3]-d-TOLERANCE_CM-radius-core*math.abs(nz)
  local rate=nx*dx+ny*dy+nz*dz
  if rate==0 then return start<=0 end
  local t=-start/rate
  if rate>0 then
   if t<t1 then t1=t end
  elseif t>t0 then
   t0=t
  end
  return t0<=t1
 end
 local low,high=launcher.low,launcher.high
 if not (limit(1,0,0,high[1]) and limit(-1,0,0,-low[1]) and limit(0,1,0,high[2]) and limit(0,-1,0,-low[2])
         and limit(0,0,1,high[3]) and limit(0,0,-1,-low[3])) then return false end
 for _,plane in ipairs(launcher.planes) do
  if not limit(plane[1],plane[2],plane[3],plane[4]) then return false end
 end
 return true
end

-- Pure policy for one pawn sample: the launchers that fire as the pawn moves from a (nil after a gap) to b.
-- state holds, per launcher id, whether the pawn was touching and when it last fired for this pawn.
-- A launcher fires when the pawn enters it or passes through it since the last sample, for its team, once the
-- pawn's retrigger delay has passed. Staying inside never fires again.
local function step(state,launchers,a,b,team,now,radius,half)
 local fired={}
 if a then
  local dx,dy,dz=b[1]-a[1],b[2]-a[2],b[3]-a[3]
  if dx*dx+dy*dy+dz*dz>MAX_STEP_CM*MAX_STEP_CM then a=nil end
 end
 for _,launcher in ipairs(launchers) do
  local row=state[launcher.id]
  if not row then row={};state[launcher.id]=row end
  local inside=hits(launcher,b,b,radius,half)
  local touched=inside or (a~=nil and hits(launcher,a,b,radius,half))
  if touched and not row.inside and (launcher.team==0 or launcher.team==team)
     and (row.fired==nil or now-row.fired>=launcher.retrigger) then
   fired[#fired+1]=launcher
   row.fired=now
  end
  row.inside=inside
 end
 return fired
end

local api={validate=validate,hits=hits,step=step,poll_ms=POLL_MS}

return setmetatable(api,{__call=function(_,env)
 local valid,report,scope=assert(env.valid),assert(env.report),assert(env.scope)
 local side=env.side
 assert(side=='host' or side=='client','launchers_side_required')
 local signature=env.signature
 if signature then
  signature('/Script/Engine.Character:LaunchCharacter',
   {{'LaunchVelocity','StructProperty',0},{'bXYOverride','BoolProperty',24},{'bZOverride','BoolProperty',25}})
  signature('/Script/TeamSupport.WithTeamInterface:GetTeamId',{{'ReturnValue','IntProperty',0}})
 end
 local cache={} -- raw launcher table -> validated launchers
 local tracked={} -- pawn key -> row
 local stopped,scheduled=false,false
 local now,fires=0,0
 local function launchers_for(rows)
  local hit=cache[rows]
  if hit then return hit end
  local launchers,skipped=validate(rows)
  hit={launchers=launchers}
  cache[rows]=hit
  report('LAUNCHERS|side='..side..'|launchers='..#launchers..'|skipped='..table.concat(skipped,','):sub(1,400))
  return hit
 end
 local function tick_row(key,row)
  local pawn=row.pawn
  if not valid(pawn) or pawn:GetAddress()~=row.address or pawn:GetFullName()~=row.name then tracked[key]=nil;return end
  if not pawn.bInitialized or pawn:GetHealth()<=0 then row.last=nil;return end
  local movement=pawn.CharacterMovement
  if not valid(movement) then return end
  local p=pawn:K2_GetActorLocation()
  local here={p.X,p.Y,p.Z}
  local fired=step(row.state,row.launchers,row.last,here,pawn:GetTeamId(),now,row.radius,row.half)
  row.last=here
  local launcher=fired[#fired] -- TA runs them in turn: the last velocity set is the one that stays
  if not launcher then return end
  local v=launcher.velocity
  local velocity={X=v[1],Y=v[2],Z=v[3]}
  if launcher.physics=='keep' then
   movement.Velocity=velocity
  else
   pawn:LaunchCharacter(velocity,true,true)
  end
  if fires<MAX_FIRE_REPORTS then
   fires=fires+1
   report('LAUNCHER_FIRE|side='..side..'|launcher='..launcher.id..'|physics='..launcher.physics..'|pawn='..row.name)
  end
 end
 local function schedule()
  ExecuteInGameThreadWithDelay(POLL_MS,function()
   if stopped then return end
   local ok,why=pcall(function()
    scope()
    now=now+POLL_MS/1000
    for key,row in pairs(tracked) do tick_row(key,row) end
    schedule()
   end)
   if not ok then stopped=true;report('LAUNCHERS_ERROR|side='..side..'|'..tostring(why):sub(1,500)) end
  end)
 end
 -- observe(pawn, rows): track this pawn against the map's raw launchers rows (nil clears it).
 return function(pawn,rows)
  if stopped or not valid(pawn) then return end
  local key=pawn:GetFullName()..'|'..tostring(pawn:GetAddress())
  local row=tracked[key]
  if rows==nil then tracked[key]=nil;return end
  local launchers=launchers_for(rows).launchers
  if #launchers==0 then tracked[key]=nil;return end
  if row and row.launchers==launchers then return end
  local capsule=pawn.CapsuleComponent
  local radius,half=0,0
  if valid(capsule) then radius,half=capsule:GetScaledCapsuleRadius(),capsule:GetScaledCapsuleHalfHeight() end
  tracked[key]={pawn=pawn,address=pawn:GetAddress(),name=pawn:GetFullName(),launchers=launchers,state={},
                radius=radius,half=half}
  if not scheduled then scheduled=true;schedule() end
 end
end})
