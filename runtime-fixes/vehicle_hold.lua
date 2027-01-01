-- How a player holds a driven hull, shared byte for byte by the host (vehicle_crowd.lua) and the Starter
-- (vehicle_driver.lua), so both reach the same answer (#1036, #1043, #1044). shared-contracts.json pins it.
-- Depends on: env.valid, env.vehicle_rules (the match's vehicle settings, the same on both sides), env.may_damage
-- (the team-kill setting, when there is one), env.body_loadout (the host's record of each body's class), env.rows.
-- T3's classes: the armor body each wears and the loadout id its player state reports. 527, 529 and 532 are confirmed
-- in a match (docs/gameplay/ARMOR_PERKS.md); 528, 530 and 531 follow their order and are not yet confirmed.
local CLASSES={{key='pathfinder',armor='Light',loadout=527},{key='sentinel',armor='Light',loadout=528},
 {key='raider',armor='Medium',loadout=529},{key='technician',armor='Medium',loadout=530},
 {key='doombringer',armor='Heavy',loadout=531},{key='juggernaut',armor='Heavy',loadout=532}}
return function(env)
 local valid=env.valid
 local rules=env.vehicle_rules or {}
 -- FIX(vehicle-rule-scale) T3FrontEndClient#258: keep crush threshold independent of the model unit.
 -- Depends on: the fleet rule_cm from asset_pack_contract and the shared vehicle runtime.
 local cm=env.ruleCm or (env.rows or {}).cm_per_unit
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function finite(n) return type(n)=='number' and math.abs(n)<math.huge end
 local function number(key)
  local v=tonumber(rules[key])
  if finite(v) and v>=0 then return v end
 end
 local health={}
 for _,c in ipairs(CLASSES) do
  local v=number('victim_health_'..c.key)
  if v and v>0 then health[c.key]=v end
 end
 -- The share of this damage the victim takes. The team-kill setting's env.may_damage decides. Until the host has
 -- it, this stand-in: enemies take it all, a teammate nothing, so a teammate with no room holds the hull, which
 -- stops against them (team kill off, DeadManWalking, Dec 23). TA itself crushes teammates (PancakeOther has no
 -- team check); with team kill on, the setting gives that back.
 local function standIn(attacker,victim,kind,source)
  if attacker~=victim then return 1 end
  return 0
 end
 local function share(attacker,victim,kind,source)
  local ok,n=pcall(env.may_damage or standIn,attacker,victim,kind,source)
  n=ok and tonumber(n)
  if finite(n) then return math.max(0,math.min(1,n)) end
  return standIn(attacker,victim,kind,source)
 end
 local function unit(v)
  local n=math.sqrt(v.X^2+v.Y^2+v.Z^2)
  if n>0 and finite(n) then return {X=v.X/n,Y=v.Y/n,Z=v.Z/n} end
 end
 -- FIX(vehicle-victim-class) #1036 [MUST STAY ACTIVE]: a player's class is the one their body was initialized with,
 -- never the player state's current loadout: a class picked while alive changes that at once, and would let a Sentinel
 -- or Doombringer take a Pathfinder's or Juggernaut's smaller share until the next spawn. Only a bot, whose class
 -- never changes while alive, is read from its player state.
 -- Depends on: network.lua's body_loadout (env.body_loadout) recording each body's loadout id when it becomes ready.
 local function loadout(body)
  local ok,id=pcall(env.body_loadout or function() return false end,body)
  if not ok or id==false then return end
  if id==nil then ok,id=pcall(function() return body.PlayerState:GetPlayerLoadoutId() end) end
  if ok then return tonumber(id) end
 end
 -- The victim's class: the one its loadout id names, when the body wears that class's armor. Otherwise (no recorded
 -- class, an unknown id, or another armor) the class of the body's armor with the least health, so a victim never
 -- takes a smaller share than TA would give it; unknown() is told (the host reports it once).
 local function class(body,unknown)
  local armor=body:GetClass():GetFullName():match('%.BP_TopazCharacter_(%a+)_C$')
  local id,least=loadout(body)
  for _,c in ipairs(CLASSES) do
   if c.armor==armor and health[c.key] then
    if c.loadout==id then return c.key end
    if not least or health[c.key]<health[least] then least=c.key end
   end
  end
  if least and unknown then unknown() end
  return least
 end
 -- FIX(vehicle-object-blocks-hull) #1180 [MUST STAY ACTIVE]: a body is a player's or bot's only when it wears one of
 -- the classes' armor. Any other character (an object built as one, such as a base turret) is an obstacle, as anything
 -- that isn't a pawn is to a TA vehicle: it stops the hull like a wall and is never put aside, pushed, run over or
 -- crushed. A class that can't be read counts as an obstacle. No setting changes the answer, so the host and the
 -- Starter always agree on it.
 -- Depends on: CLASSES naming every armor a player or bot wears; vehicle_runtime.lua handing this to every ground as
 -- crowdBody; vehicle_crowd.lua asking it before it touches a body.
 local function armored(body)
  local ok,yes=pcall(function()
   local armor=body:GetClass():GetFullName():match('%.BP_TopazCharacter_(%a+)_C$')
   for _,c in ipairs(CLASSES) do
    if c.armor==armor then return true end
   end
   return false
  end)
  return ok and yes==true
 end
 -- A body standing on the hull moves with it (Unreal reports its speed without the base's): it is not run over.
 -- ACharacter::BasedMovement is a reflected property; GetMovementBase() is C++ only.
 local function riding(car,body)
  local ok,base=pcall(function() return body.BasedMovement.MovementBase end)
  return ok and valid(base) and same(base:GetOwner(),car)
 end
 -- FIX(vehicle-held-body) #1043: which ways lead into a body, seen from the hull's own boxes where it stands now: a move
 -- along its side or away from it doesn't, however the two centres come closer. The body is its upright capsule.
 -- Depends on: vehicle_host.lua asking with the hull at the start of the move; the boxes' own places and rotations.
 local function sides(car,boxes)
  local at=car:K2_GetActorLocation()
  local shapes={}
  local readable=pcall(function()
   for i=1,#boxes do
    local c,e=boxes[i].component,boxes[i].extent
    local p,r=c:K2_GetComponentLocation(),c:K2_GetComponentRotation()
    local a,b,g=math.rad(r.Pitch),math.rad(r.Yaw),math.rad(r.Roll)
    local cp,sp,cy,sy,cr,sr=math.cos(a),math.sin(a),math.cos(b),math.sin(b),math.cos(g),math.sin(g)
    -- Unreal FRotator basis, as in vehicle_ground.lua.
    shapes[i]={p=p,axes={{cp*cy,cp*sy,sp,e.X},{sr*sp*cy-cr*sy,sr*sp*sy+cr*cy,-sr*cp,e.Y},
                         {-cr*sp*cy-sr*sy,-cr*sp*sy+sr*cy,cr*cp,e.Z}}}
    for _,x in ipairs(shapes[i].axes) do assert(finite(x[1]+x[2]+x[3]+x[4]+p.X+p.Y+p.Z)) end
   end
   assert(#shapes>0)
  end)
  -- The least of a function with one low point, between 0 and 1.
  local function least(f,steps)
   local lo,hi=0,1
   for _=1,steps do
    local a,b=lo+(hi-lo)/3,hi-(hi-lo)/3
    if f(a)<=f(b) then hi=b else lo=a end
   end
   local best=0
   for _,x in ipairs({1,lo,(lo+hi)/2}) do if f(x)<f(best) then best=x end end
   return best
  end
  -- From the box to a point: how far, and which way.
  local function out(s,x,y,z)
   x,y,z=x-s.p.X,y-s.p.Y,z-s.p.Z
   for _,a in ipairs(s.axes) do
    local k=x*a[1]+y*a[2]+z*a[3]
    k=math.max(-a[4],math.min(a[4],k))
    x,y,z=x-a[1]*k,y-a[2]*k,z-a[3]*k
   end
   return math.sqrt(x*x+y*y+z*z),x,y,z
  end
  local TOUCH=1  -- cm: nearer than this counts as touching
  -- The ways into this body (unit vectors a move may not have a part along), met(go): whether this move brings
  -- another box of the hull onto it, and how the ways were read: 'side' from the boxes, 'centre' from centre to
  -- centre, nil when nothing could be read.
  -- FIX(vehicle-held-stop) #1044 [MUST STAY ACTIVE]: the host's speed check lets a body explain a stop only when its
  -- side was read, from the boxes or centre to centre; the six ways given when nothing could be read explain nothing.
  -- Depends on: vehicle_host.lua's heldAhead() reading the third value.
  local function into(body)
   local c=body:K2_GetActorLocation()
   local r,h
   local ok,ways,met=pcall(function()
    assert(readable)
    local cap=body.CapsuleComponent
    r=cap:GetScaledCapsuleRadius()
    h=cap:GetScaledCapsuleHalfHeight()
    assert(finite(r) and finite(h) and r>0 and h>=r)
    local span=h-r
    local function gap(s,go,f,steps)
     local x,y,z=c.X-(go and go.X*f or 0),c.Y-(go and go.Y*f or 0),c.Z-(go and go.Z*f or 0)
     return out(s,x,y,z-span+2*span*least(function(k) return (out(s,x,y,z-span+2*span*k)) end,steps or 45))
    end
    local list,nearest,near,rest,floor={},nil,math.huge,{},r
    for _,s in ipairs(shapes) do
     local d,x,y,z=gap(s)
     assert(d>1e-6)  -- its middle is inside the hull: no side to tell
     local n={X=x/d,Y=y/d,Z=z/d}
     if d<=r+TOUCH then list[#list+1]=n;floor=math.min(floor,d) else rest[#rest+1]={s=s,d=d,n=n} end
     if d<near then near,nearest=d,n end
    end
    if #list==0 then list[1]=nearest end
    return list,function(go)
     local far=math.sqrt(go.X^2+go.Y^2+go.Z^2)
     for _,o in ipairs(rest) do
      -- Only a box the move brings nearer, and near enough, is worth the search.
      if o.d-far<floor and go.X*o.n.X+go.Y*o.n.Y+go.Z*o.n.Z>0 and
         gap(o.s,go,least(function(f) return (gap(o.s,go,f,22)) end,22))<floor-.01 then return true end
     end
     return false
    end
   end)
   if ok then return ways,met,'side' end
   -- FIX(vehicle-level-side) T3FrontEndClient#1117 [MUST STAY ACTIVE]: keep a straight line alongside a teammate.
   -- Depends on: one level box spanning the centre of an upright player. That point is as close to the box as
   -- any point on the capsule axis, so its horizontal normal is exact even while the height is unavailable.
   local one=readable and #shapes==1 and shapes[1]
   if one and finite(r) and r>0 and h==nil and one.axes[3][1]==0 and one.axes[3][2]==0
      and math.abs(c.Z-one.p.Z)<=one.axes[3][4] and armored(body) then
    local d,x,y=out(one,c.X,c.Y,c.Z)
    if d>1e-6 then return {{X=x/d,Y=y/d,Z=0}},function() return false end,'side' end
   end
   -- Unread, or deep inside: only away from it, centre from centre.
   local n=unit({X=c.X-at.X,Y=c.Y-at.Y,Z=c.Z-at.Z})
   return n and {n} or {{X=0,Y=0,Z=1},{X=0,Y=0,Z=-1},{X=1,Y=0,Z=0},{X=-1,Y=0,Z=0},{X=0,Y=1,Z=0},{X=0,Y=-1,Z=0}},
          function() return false end,n and 'centre' or nil
  end
  return into
 end
 -- The part of a move (or speed) nearest to it that has nothing along any of these ways. surfaces: those of the ways
 -- that are ground or walls. A player is no ramp, so it never climbs more than the surfaces alone would let it.
 local within
 function within(move,ways,surfaces)
  local function dot(a,b) return a.X*b.X+a.Y*b.Y+a.Z*b.Z end
  local function less(a,n,k) return {X=a.X-n.X*k,Y=a.Y-n.Y*k,Z=a.Z-n.Z*k} end
  local best,least={X=0,Y=0,Z=0},dot(move,move)
  local slack=1e-6*math.sqrt(least)
  local function try(x)
   for _,n in ipairs(ways) do if dot(x,n)>slack then return end end
   local d=less(x,move,1)
   d=dot(d,d)
   if d<least then best,least=x,d end
  end
  try({X=move.X,Y=move.Y,Z=move.Z})
  for i,n in ipairs(ways) do
   try(less(move,n,dot(move,n)))
   for j=1,i-1 do
    -- Two of them: along the line they share.
    local o=ways[j]
    local e=unit({X=n.Y*o.Z-n.Z*o.Y,Y=n.Z*o.X-n.X*o.Z,Z=n.X*o.Y-n.Y*o.X})
    if e then try(less({X=0,Y=0,Z=0},e,-dot(move,e))) end
   end
  end
  local top=surfaces and math.max(0,within(move,surfaces).Z)
  if top and best.Z>top+1e-6 then
   -- Level or down past them, or the same way only as far as that height: whichever is nearer to the move.
   local all={{X=0,Y=0,Z=1}}
   for _,n in ipairs(ways) do all[#all+1]=n end
   local level,k=within(move,all),top/best.Z
   local part={X=best.X*k,Y=best.Y*k,Z=top}
   local a,b=less(level,move,1),less(part,move,1)
   best=dot(b,b)<dot(a,a) and part or level
  end
  return best
 end
 -- FIX(vehicle-held-prediction) #1044: the Starter's guess of what the host's vehicle_crowd.lua does with one body
 -- the hull reaches, so its prediction stops where the host stops it. Only a body clear() would look at counts:
 -- here, colliding, not the driver's own body, not riding on the hull, ready and alive. here is the caller's own test
 -- (the Starter's never asks for authority).
 -- Depends on: vehicle_crowd.lua's clear() and hit() deciding by these same rules.
 local function eligible(car,body,original,here)
  local ok,yes=pcall(function()
   local h=body:GetHealth()
   return here(body) and body:GetActorEnableCollision() and not same(body,original) and not riding(car,body)
          and body.bInitialized==true and finite(h) and h>0
  end)
  return ok and yes==true
 end
 -- Whether an eligible body holds the hull: spot is evict()'s answer, v the hull's velocity (cm/s), part the share
 -- of a crush the body would take (share() above, so it follows the team-kill setting). As hit(): an unconfirmed
 -- check holds; a spot never does; no room holds unless the hull is at crush speed or more and the crush kills.
 -- A crush is counted as killing only when it is margin times the body's health or more: the host passes 1, as
 -- vehicle_crowd.lua kills; the Starter passes GUESS_MARGIN, so its guess near the edge holds the hull. A margin
 -- below 1 or unreadable, or a body whose health or class can't be read, is never counted killed.
 local GUESS_MARGIN=1.1
 local function holds(body,spot,v,part,margin)
  if spot==nil then return true end
  if spot~=false then return false end
  if not (finite(margin) and margin>=1) then return true end
  local crushSpeed,crushDamage=number('crush_speed'),number('crush_damage')
  if not (crushSpeed and crushDamage and cm and cm>0 and finite(part)) then return true end
  local speed=math.sqrt(v.X^2+v.Y^2+v.Z^2)/cm
  if not (finite(speed) and speed>=crushSpeed) then return true end
  local key=class(body)
  if not key then return true end
  local ok,now,most=pcall(function() return body:GetHealth(),body:GetHealthMax() end)
  if not (ok and finite(now) and finite(most) and now>0 and most>0) then return true end
  -- The host takes crushDamage*part TA points as a share of the class's TA health, applied to the T3 maximum.
  return not (crushDamage*part/health[key]*most>=now*margin)
 end
 return {health=health,share=share,unit=unit,loadout=loadout,class=class,riding=riding,sides=sides,within=within,
         eligible=eligible,holds=holds,guess_margin=GUESS_MARGIN,armored=armored}
end
