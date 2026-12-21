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
 return function(role,passenger,body,sequence,range)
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
  local start=add(pos,shapes.rotate(q,profile[barrel]),unit)
  local pitch=math.rad(profile.pitch or 0)
  local axis=shapes.rotate(q,{0,math.cos(pitch),math.sin(pitch)})
  local goal=add(start,axis,range)
  if point(start) and point(goal) then return pos,start,goal,barrel end
 end
end
