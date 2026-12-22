-- Shared station aiming geometry (#879 / #258). Compiled neutral gameplay mount profile for
-- TA-VEH 2026.12.19.001 only. These six model-space points fold the reviewed
-- muzzle rows through gameplay.skeleton, excluding the live body transform.
-- No runtime dependency on cosmetic model sockets, map names or pad scale.
-- FIX(ta-base-station-repin) #872: the pinned TA-VEH 2026.12.21.001 pack.json (asset_pack_contract.TA_VEHICLE_PACK).
-- Its skeletons and muzzles are 2026.12.20.001's, so the points below are unchanged.
-- Depends on: TA_VEHICLE_PACK naming the same sha256; each mount row folded from that pack's gameplay.skeleton.
local digest='4bd12a0a0f9f443b39dc1d22e8743fec0e85a090ce6bc3bce60b7b483ebca8d9'
local mounts={
 -- Root / PilotGun01, PilotGun02. Alternate once per accepted shot.
 grav_cycle={{-14.6235,78.9666,56.4219},{13.3765,78.9666,56.4219}},
 scout_flier={{75.5,-.1188,10.0463},{-75,-.1188,10.0463}},
 -- turretAim / PilotGun and turretTopRotate / GunnerGun are separate weapons.
 -- Barrel forward is local -X on these two, +X on the Root pairs.
 assault_tank={{-.749,96.10216,185.05939},pitch=-2.7},
 gunner={{-65.7914,-93.1776,212.2823}}
}
local function finite(n) return type(n)=='number' and math.abs(n)<2000000 end
local function point(p) return p and finite(p.X) and finite(p.Y) and finite(p.Z) end
local function add(p,v,k) return {X=p.X+k*v[1],Y=p.Y+k*v[2],Z=p.Z+k*v[3]} end

return function(env)
 local rows,shapes=env.rows,env.shapes
 local admitted
 for _,pack in ipairs(rows.packs or {}) do
  if pack.id=='TA-VEH' then
   if admitted or pack.sha256~=digest then return end
   admitted=true
  end
 end
 if not admitted then return end
 -- The host uses the full ray. A seated player's HUD projects a guide
 -- along the same bore. Neither the reticle nor camera sets the shot.
 -- FIX(beowulf-seat-aim) #944
 -- Depends on: TA-VEH reference skeleton and +Y model forward. Seat limits
 -- are degrees, turn rates are degrees per second, and view is world space.
 local function clamp(x,a,b) return math.max(a,math.min(b,x)) end
 local function wrap(x) return (x+180)%360-180 end
 local function step(profile,last,body,view,dt)
  if not finite(dt) or dt<0 or not finite(view.Pitch) or not finite(view.Yaw) then return end
  local angle=body:K2_GetComponentRotation()
  if not finite(angle.Pitch) or not finite(angle.Yaw) or not finite(angle.Roll) then return end
  local hull=shapes.rotator_quat({angle.Pitch,angle.Yaw,angle.Roll})
  local inverse={X=-hull.X,Y=-hull.Y,Z=-hull.Z,W=hull.W}
  local facing=shapes.rotator_quat({view.Pitch,view.Yaw,0})
  local dir=shapes.rotate(inverse,shapes.rotate(facing,{1,0,0}))
  local flat=math.sqrt(dir[1]^2+dir[2]^2)
  local yaw=flat<1e-8 and last.yaw or math.deg(math.atan(-dir[1],dir[2]))
  local pitch=clamp(math.deg(math.atan(dir[3],flat)),profile.low,profile.high)
  local dy,dp=profile.yawRate*dt,profile.pitchRate*dt
  return {yaw=wrap(last.yaw+clamp(wrap(yaw-last.yaw),-dy,dy)),
          pitch=last.pitch+clamp(pitch-last.pitch,-dp,dp)}
 end
 local function around(q,p,v)
  local r=shapes.rotate(q,{v[1]-p[1],v[2]-p[2],v[3]-p[3]})
  return {r[1]+p[1],r[2]+p[2],r[3]+p[3]}
 end
 -- Folded Root -> turretRotate -> turretAim or turretTopPivot -> turretTopRotate.
 local base={0,-146.7149,137.9907}
 local hinge={0,-120.2005,189.2533}
 local top={-65.9671,-151.9411,179.4476}
 local upper={-65.7914,-145.9436,199.0323}
 local function ray(role,passenger,body,sequence,range,aim)
  if passenger and role~='assault_tank' then return end
  local profile=mounts[passenger and 'gunner' or role]
  local definition=rows.roles[role]
  if not profile or not definition or definition.pack~='TA-VEH' then return end
  local unit=definition.source_scale*rows.cm_per_unit
  local pos,angle=body:K2_GetComponentLocation(),body:K2_GetComponentRotation()
  if not point(pos) or not finite(unit) or unit<=0 or not finite(angle.Pitch)
     or not finite(angle.Yaw) or not finite(angle.Roll) then return end
  local q=shapes.rotator_quat({angle.Pitch,angle.Yaw,angle.Roll})
  local barrel=sequence%#profile+1
  local muzzle=profile[barrel]
  local pitch=math.rad(profile.pitch or 0)
  local bore={0,math.cos(pitch),math.sin(pitch)}
  if role=='assault_tank' and aim then
   local a=passenger and aim.gunner or aim.driver
   if not aim.driver or not finite(aim.driver.yaw) or (passenger and not aim.gunner)
      or not finite(a.yaw) or not finite(a.pitch) then return end
   local y=shapes.rotator_quat({0,a.yaw,0})
   local p=shapes.rotator_quat({0,0,-a.pitch})
   muzzle=around(y,passenger and top or base,around(p,passenger and upper or hinge,muzzle))
   if passenger then
    -- The upper pivot travels with the lower turret. Its aim is already hull-relative.
    local moved=around(shapes.rotator_quat({0,aim.driver.yaw,0}),base,top)
    for i=1,3 do muzzle[i]=muzzle[i]+moved[i]-top[i] end
   end
   bore=shapes.rotate(y,shapes.rotate(p,bore))
  end
  local start=add(pos,shapes.rotate(q,muzzle),unit)
  local axis=shapes.rotate(q,bore)
  local goal=add(start,axis,range)
  if point(start) and point(goal) then return pos,start,goal,barrel end
 end
 return ray,step
end
