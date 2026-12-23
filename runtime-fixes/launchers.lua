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
--
-- Velocity zones (objectives.lua `velocity_zones`, Tribes3MapTool#485, #486, T3BackEndServer#1009) are touches
-- that read the toucher's velocity: an optional gate fires only while one axis of the velocity at entry compares
-- so with a value (Hellfire's one-way launchers), then set_cm_s replaces the velocity as a launcher does, or scale
-- multiplies each axis (Perdition's brake zones). A zone is never a launcher row.
--
-- Teleports and corrections: between two polls the pawn's path is only swept when the step is one its velocity
-- explains: |b-a-(va+vb)/2*dt| <= |vb-va|*dt/2 + accel*dt^2/2, where accel bounds the pawn's acceleration (gravity,
-- ground or air acceleration and the jet). The first term holds any one change of velocity in the poll (a landing on
-- a slope, a jet switched on), so skiing is never a correction. A step it doesn't explain (a respawn, a station or
-- vehicle exit, a server correction on the client) fires nothing: it only records where the pawn now is, so a
-- client corrected after a fling it predicted is not flung a second time. Past MAX_GAP (the time in which a path's
-- bend from a straight line, accel*dt^2/8, can reach the capsule's radius) a straight sweep can't stand for the
-- path, so the step is a teleport too.
-- FIX(ta-launchers) #883: a converted TA map's launchers set the touching player's velocity, as in TA.
-- Depends on: objective_layouts.lua keeping `launchers` on the map's descriptor, network.lua observing every ready
-- player's pawn, and Character:LaunchCharacter's parameters (checked by signature on the host).
-- FIX(ta-velocity-zones) Tribes3MapTool#485, #486, T3BackEndServer#1009: gated and scaled touches fire as TA ran them,
-- and a step the pawn's velocity doesn't explain (a teleport or correction) fires nothing, for launchers and zones.
-- Depends on: objective_layouts.lua keeping `velocity_zones` apart from `launchers`, network.lua passing the game
-- clock and the jet's acceleration limit (open: read from the game, never tuned), and Velocity, MaxAcceleration and
-- GetGravityZ on the pawn's CharacterMovement.
local POLL_MS=30
local MAX_LAUNCHERS=32
local MAX_PLANES=32
local TOLERANCE_CM=1
local LIMIT_CM=2000000
local MAX_SPEED_CM_S=100000
local MAX_ZONES=32
local MAX_SCALE=10
local GATE_OPS={['<']=true,['<=']=true,['>']=true,['>=']=true,['==']=true}
local AXES={x=1,y=2,z=3}
local MAX_RETRIGGER_S=60
local MAX_FIRE_REPORTS=200
local PHYSICS={keep=true,flying=true,falling=true}

local function finite(value)
 return type(value)=='number' and value==value and value>-LIMIT_CM and value<LIMIT_CM
end

local function point(value)
 return type(value)=='table' and #value==3 and finite(value[1]) and finite(value[2]) and finite(value[3])
end

local function speed_ok(v)
 local speed=math.sqrt(v[1]*v[1]+v[2]*v[2]+v[3]*v[3])
 return speed>0 and speed<=MAX_SPEED_CM_S
end

-- One validated launcher (zone=false) or velocity zone (zone=true), or nil and the reason.
local function launcher_row(row,zone)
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
 local result={id=id,low={low[1],low[2],low[3]},high={high[1],high[2],high[3]},planes=planes}
 if zone then
  if row.velocity_cm_s~=nil then return nil,'velocity' end
  local gate=row.gate
  if gate~=nil then
   if type(gate)~='table' or not AXES[gate.axis] or not GATE_OPS[gate.op] or not finite(gate.value_cm_s)
      or math.abs(gate.value_cm_s)>MAX_SPEED_CM_S then return nil,'gate' end
   result.gate={axis=AXES[gate.axis],op=gate.op,value=gate.value_cm_s}
  end
  local set,scale=row.set_cm_s,row.scale
  if (set==nil)==(scale==nil) then return nil,'set_or_scale' end
  if set~=nil then
   if not result.gate then return nil,'gate' end -- an ungated set is a launcher
   if not point(set) or not speed_ok(set) then return nil,'set' end
   result.velocity={set[1],set[2],set[3]}
  else
   if not point(scale) then return nil,'scale' end
   for axis=1,3 do if not (scale[axis]>=0 and scale[axis]<=MAX_SCALE) then return nil,'scale' end end
   result.scale={scale[1],scale[2],scale[3]}
  end
 else
  if row.gate~=nil or row.set_cm_s~=nil or row.scale~=nil then return nil,'zone' end
  local v=row.velocity_cm_s
  if not point(v) or not speed_ok(v) then return nil,'velocity' end
  result.velocity={v[1],v[2],v[3]}
 end
 local team=row.team
 if team~=0 and team~=1 and team~=2 then return nil,'team' end
 if not PHYSICS[row.physics] then return nil,'physics' end
 local retrigger=row.retrigger_s
 if retrigger==nil then retrigger=0.1 end
 if type(retrigger)~='number' or not (retrigger>=0 and retrigger<=MAX_RETRIGGER_S) then return nil,'retrigger' end
 result.team,result.physics,result.retrigger=team,row.physics,retrigger
 return result
end

-- Validated launchers (or, with zone=true, velocity zones) and the ids that were skipped with their reasons.
-- seen: ids already taken (the launchers, when validating zones).
local function validate(rows,zone,seen)
 local launchers,skipped={}, {}
 seen=seen or {}
 local limit=zone and MAX_ZONES or MAX_LAUNCHERS
 if rows==nil then return launchers,skipped end
 if type(rows)~='table' then skipped[1]=(zone and 'velocity_zones' or 'launchers')..':table';return launchers,skipped end
 for i=1,#rows do
  local launcher,why=launcher_row(rows[i],zone)
  if launcher and seen[launcher.id] then launcher,why=nil,'duplicate' end
  if launcher and #launchers>=limit then launcher,why=nil,'limit' end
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
-- The second result is the fraction of a->b at which it first touches.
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
 return true,t0
end

local function length(x,y,z) return math.sqrt(x*x+y*y+z*z) end

-- The longest time between two polls a straight sweep may stand for: a path whose acceleration is at most accel
-- bends at most accel*dt^2/8 from its chord, which must stay within the capsule's radius.
local function max_gap(accel,radius)
 return math.sqrt(8*math.max(radius or 0,TOLERANCE_CM)/accel)
end

-- Whether the step a->b over dt seconds is one the velocities va (at a) and vb (at b) explain under accel (cm/s^2).
local function explained(a,b,va,vb,dt,accel,radius)
 if not (dt>0 and dt<=max_gap(accel,radius)) then return false end
 local ex=b[1]-a[1]-(va[1]+vb[1])/2*dt
 local ey=b[2]-a[2]-(va[2]+vb[2])/2*dt
 local ez=b[3]-a[3]-(va[3]+vb[3])/2*dt
 local slack=length(vb[1]-va[1],vb[2]-va[2],vb[3]-va[3])*dt/2+accel*dt*dt/2+TOLERANCE_CM
 return length(ex,ey,ez)<=slack
end

local function passes(gate,v)
 if not gate then return true end
 local value,limit,op=v[gate.axis],gate.value,gate.op
 if op=='<' then return value<limit elseif op=='<=' then return value<=limit
 elseif op=='>' then return value>limit elseif op=='>=' then return value>=limit end
 return value==limit
end

-- Pure policy for one pawn sample: the launchers and zones that fire as the pawn moves from sample a (nil when
-- first seen) to sample b. A sample is {p={x,y,z}, v={x,y,z}, t=seconds}; accel bounds the pawn's acceleration.
-- state holds, per id, whether the pawn was touching and when it last fired for this pawn.
-- One fires when the pawn enters it or passes through it since the last sample, for its team, once the pawn's
-- retrigger delay has passed, and (a zone) when its gate passes on the velocity at entry. Staying inside never
-- fires again. A step the velocity doesn't explain fires nothing; it only records where the pawn is.
local function step(state,items,a,b,team,radius,half,accel)
 local fired={}
 local swept=a~=nil and explained(a.p,b.p,a.v,b.v,b.t-a.t,accel,radius)
 local corrected=a~=nil and not swept
 for _,item in ipairs(items) do
  local row=state[item.id]
  if not row then row={};state[item.id]=row end
  local inside=hits(item,b.p,b.p,radius,half)
  local touched,at=inside,1
  if swept then
   local through,t=hits(item,a.p,b.p,radius,half)
   if through then touched,at=true,t end
  end
  if touched and not corrected and not row.inside and (item.team==0 or item.team==team)
     and (row.fired==nil or b.t-row.fired>=item.retrigger) then
   local v=b.v
   if swept then
    v={a.v[1]+(b.v[1]-a.v[1])*at,a.v[2]+(b.v[2]-a.v[2])*at,a.v[3]+(b.v[3]-a.v[3])*at}
   end
   if passes(item.gate,v) then
    fired[#fired+1]=item
    row.fired=b.t
   end
  end
  row.inside=inside
 end
 return fired
end

-- The velocity after the fired items run in turn on velocity v (TA runs them in order: a set replaces, a scale
-- multiplies), and whether any set launches the character (physics flying or falling).
local function apply(fired,v)
 local x,y,z,launch=v[1],v[2],v[3],false
 for _,item in ipairs(fired) do
  if item.scale then
   x,y,z=x*item.scale[1],y*item.scale[2],z*item.scale[3]
  else
   x,y,z=item.velocity[1],item.velocity[2],item.velocity[3]
   launch=item.physics~='keep'
  end
  if item.scale and item.physics~='keep' then launch=true end
 end
 return {x,y,z},launch
end

local api={validate=validate,hits=hits,step=step,apply=apply,explained=explained,max_gap=max_gap,poll_ms=POLL_MS}

return setmetatable(api,{__call=function(_,env)
 local valid,report,scope=assert(env.valid),assert(env.report),assert(env.scope)
 local side=env.side
 assert(side=='host' or side=='client','launchers_side_required')
 -- env.now(pawn): game seconds (GameplayStatics:GetTimeSeconds). env.jet_cm_s2: the jet's acceleration limit.
 local clock=assert(env.now,'launchers_clock_required')
 local jet=env.jet_cm_s2
 assert(type(jet)=='number' and jet>0 and jet<LIMIT_CM,'launchers_jet_limit_required')
 local signature=env.signature
 if signature then
  signature('/Script/Engine.Character:LaunchCharacter',
   {{'LaunchVelocity','StructProperty',0},{'bXYOverride','BoolProperty',24},{'bZOverride','BoolProperty',25}})
  signature('/Script/TeamSupport.WithTeamInterface:GetTeamId',{{'ReturnValue','IntProperty',0}})
 end
 local cache={} -- raw launchers table -> raw zones table -> validated rows
 local tracked={} -- pawn key -> row
 local stopped,scheduled=false,false
 local fires=0
 local none={}
 local function items_for(rows,zones)
  local by=cache[rows or none]
  if not by then by={};cache[rows or none]=by end
  local hit=by[zones or none]
  if hit then return hit end
  local launchers,skipped=validate(rows)
  local seen={}
  for _,launcher in ipairs(launchers) do seen[launcher.id]=true end
  local valid_zones,skipped_zones=validate(zones,true,seen)
  local items={}
  for _,item in ipairs(launchers) do items[#items+1]=item end
  for _,item in ipairs(valid_zones) do items[#items+1]=item end
  for _,why in ipairs(skipped_zones) do skipped[#skipped+1]=why end
  hit={items=items}
  by[zones or none]=hit
  report('LAUNCHERS|side='..side..'|launchers='..#launchers..'|zones='..#valid_zones..'|skipped='
         ..table.concat(skipped,','):sub(1,400))
  return hit
 end
 local function tick_row(key,row)
  local pawn=row.pawn
  if not valid(pawn) or pawn:GetAddress()~=row.address or pawn:GetFullName()~=row.name then tracked[key]=nil;return end
  if not pawn.bInitialized or pawn:GetHealth()<=0 then row.last=nil;return end
  local movement=pawn.CharacterMovement
  if not valid(movement) then return end
  local p,v=pawn:K2_GetActorLocation(),movement.Velocity
  local here={p={p.X,p.Y,p.Z},v={v.X,v.Y,v.Z},t=clock(pawn)}
  local accel=math.abs(movement:GetGravityZ())+movement.MaxAcceleration+jet
  local fired=step(row.state,row.items,row.last,here,pawn:GetTeamId(),row.radius,row.half,accel)
  row.last=here
  if #fired==0 then return end
  local after,launch=apply(fired,here.v)
  local velocity={X=after[1],Y=after[2],Z=after[3]}
  if launch then
   pawn:LaunchCharacter(velocity,true,true)
  else
   movement.Velocity=velocity
  end
  for _,item in ipairs(fired) do
   if fires<MAX_FIRE_REPORTS then
    fires=fires+1
    local kind=(item.gate or item.scale) and 'VELOCITY_ZONE_FIRE|side='..side..'|zone=' or 'LAUNCHER_FIRE|side='..side..'|launcher='
    report(kind..item.id..'|physics='..item.physics..'|pawn='..row.name)
   end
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
   if not ok then stopped=true;report('LAUNCHERS_ERROR|side='..side..'|'..tostring(why):sub(1,500)) end
  end)
 end
 -- observe(pawn, rows, zones): track this pawn against the map's raw launchers and velocity_zones rows (both nil
 -- clears it).
 return function(pawn,rows,zones)
  if stopped or not valid(pawn) then return end
  local key=pawn:GetFullName()..'|'..tostring(pawn:GetAddress())
  local row=tracked[key]
  if rows==nil and zones==nil then tracked[key]=nil;return end
  local items=items_for(rows,zones).items
  if #items==0 then tracked[key]=nil;return end
  if row and row.items==items then return end
  local capsule=pawn.CapsuleComponent
  local radius,half=0,0
  if valid(capsule) then radius,half=capsule:GetScaledCapsuleRadius(),capsule:GetScaledCapsuleHalfHeight() end
  tracked[key]={pawn=pawn,address=pawn:GetAddress(),name=pawn:GetFullName(),items=items,state={},
                radius=radius,half=half}
  if not scheduled then scheduled=true;schedule() end
 end
end})
