-- Shared station aiming geometry (#879 / #258). Compiled neutral gameplay mount profile for
-- TA-VEH 2026.12.19.001 only. These six model-space points fold the reviewed
-- muzzle rows through gameplay.skeleton, excluding the live body transform.
-- No runtime dependency on cosmetic model sockets, map names or pad scale.
-- FIX(ta-base-station-repin) #872: the pinned TA-VEH 2026.12.29.004 pack.json (asset_pack_contract.TA_VEHICLE_PACK).
-- Its skeletons, sockets and muzzles are 2026.12.20.001's, so the points below are unchanged.
-- Depends on: TA_VEHICLE_PACK naming the same sha256; each mount row folded from that pack's gameplay.skeleton.
local digest='8b7257c4fa23fb42ffc6982b650904d7d90a75b34e057732275ec398380ff942'
local mounts={
 -- Root / PilotGun01, PilotGun02. Alternate once per accepted shot. sight: the barrels aim at the camera's point
 -- (TrVehicle.GetWeaponAim), so the screen's centre is the reticle (sight() below). held: the trigger is held, the
 -- host firing on its own clock while it is (holds() below). The Shrike's are TA's too (scout-flier-gun, #927):
 -- TrVehicle_Shrike overrides neither GetWeaponAim nor the held fire.
 grav_cycle={{-14.6235,78.9666,56.4219},{13.3765,78.9666,56.4219},sight=true,held=true},
 scout_flier={{75.5,-.1188,10.0463},{-75,-.1188,10.0463},sight=true,held=true},
 -- turretAim / PilotGun and turretTopRotate / GunnerGun are separate weapons.
 -- Barrel forward is local -X on these two, +X on the Root pairs. gunnerHeld: the gunner's trigger is held, the host
 -- firing the chaingun on its own clock while it is (beowulf-gunner-gun, T3BackEndServer#1450: TA's
 -- TrVehicleWeapon_BeowulfGunner is a TrVehicleWeapon_FullAuto).
 assault_tank={{-.749,96.10216,185.05939},pitch=-2.7,gunnerHeld=true},
 gunner={{-65.7914,-93.1776,212.2823}}
}
local function finite(n) return type(n)=='number' and math.abs(n)<2000000 end
local function point(p) return p and finite(p.X) and finite(p.Y) and finite(p.Z) end
local function add(p,v,k) return {X=p.X+k*v[1],Y=p.Y+k*v[2],Z=p.Z+k*v[3]} end

-- FIX(vehicle-pack-bores) T3FrontEndClient#785, T3BackEndServer#1070
-- Depends on: the paired reader folding both fixed driver barrels in muzzle order.
-- Query bodies are +Y forward. The visible observer mesh uses the pack's +X frame.
local function fixedPair(definition)
 local pair=definition and definition.bores
 if type(pair)~='table' or #pair~=2 or definition.pack~='T2-VEH' then return end
 local profile={sight=true,held=true}
 for i=1,2 do
  local b=pair[i]
  if type(b)~='table' then return end
  local v,d=b.location,b.direction
  if type(v)~='table' or type(d)~='table' then return end
  for k=1,3 do if not finite(v[k]) or not finite(d[k]) then return end end
  if math.abs(d[1]^2+d[2]^2+d[3]^2-1)>.00001 then return end
  profile[i]={v[1],v[2],v[3],direction={d[1],d[2],d[3]}}
 end
 return profile
end

return function(env)
 local rows,shapes=env.rows,env.shapes
 local projected=rows.vehicles and rows.vehicles.pack=='T2-VEH'
 local profiles=mounts
 local admitted
 for _,pack in ipairs(rows.packs or {}) do
  if pack.id=='TA-VEH' then
   if projected then return end
   if admitted or pack.sha256~=digest then return end
   admitted=true
  elseif pack.id=='T2-VEH' then
   if admitted or not projected or type(pack.sha256)~='string' or #pack.sha256~=64
      or not pack.sha256:match('^[0-9a-f]+$') or pack.sha256~=rows.vehicles.sha256 then return end
   -- A seat with no unique weapon can still turn. Never supply a legacy muzzle.
   profiles={scout_flier=fixedPair(rows.roles and rows.roles.scout_flier)}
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
 local function ray(role,passenger,body,sequence,range,aim,modelFrame)
  if passenger and role~='assault_tank' then return end
  local profile=profiles[passenger and 'gunner' or role]
  local definition=rows.roles[role]
  if not profile or not definition or definition.pack~=(projected and 'T2-VEH' or 'TA-VEH') then return end
  local unit=definition.source_scale*rows.cm_per_unit
  local pos,angle=body:K2_GetComponentLocation(),body:K2_GetComponentRotation()
  if not point(pos) or not finite(unit) or unit<=0 or not finite(angle.Pitch)
     or not finite(angle.Yaw) or not finite(angle.Roll) then return end
  local q=shapes.rotator_quat({angle.Pitch,angle.Yaw,angle.Roll})
  local barrel=sequence%#profile+1
  local muzzle=profile[barrel]
  local pitch=math.rad(profile.pitch or 0)
  local bore={0,math.cos(pitch),math.sin(pitch)}
  if projected then
   bore=muzzle.direction
   if not modelFrame then
    muzzle={-muzzle[2],muzzle[1],muzzle[3]}
    bore={-bore[2],bore[1],bore[3]}
   end
  elseif role=='assault_tank' and aim then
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
 -- FIX(vehicle-sight) T3BackEndServer#1205: where a seat's chase camera is and the way it looks, worked out the same
 -- on the host and in the Starter: the camera sits boomFor's place behind and above the hull, swung around it by the
 -- driver's look (yaw beside the hull, pitch up or down) around the seat's pivot, and looks the look's way.
 -- sight() returns the camera's place and a unit vector along the screen's centre, or nil for a seat whose gun doesn't
 -- aim that way.
 -- A wall that pulls the Starter's camera in moves it toward the hull, not its direction: a few metres beside a point
 -- the gun's range away.
 -- Depends on: env.boomFor and env.boomArm (vehicle_runtime.lua) and vehicle_view.lua's look() and place() using them
 -- this way; the camera attached to the hull's root.
 -- FIX(vehicle-camera-ta) T3FrontEndClient#873: the camera is TA's: around the seat's pivot on the hull, the arm from
 -- env.boomArm (eye height, distance, shorter looking up where TA shortens it), and no tilt.
 -- Depends on: env.boomFor's pivot and env.boomArm (vehicle_runtime.lua).
 local function sighted(role,passenger)
  local profile=profiles[role]
  return not passenger and type(profile)=='table' and profile.sight==true
 end
 -- FIX(vehicle-camera-pivot) T3BackEndServer#1289: drawn, the hull's attitude as drawn on its root, turns the pivot
 -- with the hull (env.boomPivot), as the Starter's vehicle_view.lua place() does with the attitude it shows.
 -- Depends on: env.boomPivot (vehicle_runtime.lua); the host passing only the attitude it worked out itself
 -- (vehicle_weapon.lua: vehicle_pose.lua's h.drawn), never one the Starter claims.
 local function sight(role,car,look,pitch,drawn)
  local boom=env.boomFor and env.boomFor[role]
  if not sighted(role) or not boom or not finite(look) or not finite(pitch) then return end
  local pos,angle=car:K2_GetActorLocation(),car:K2_GetActorRotation()
  local pitch0,roll=angle.Pitch or 0,angle.Roll or 0 -- an upright hull's root
  if not point(pos) or not finite(pitch0) or not finite(angle.Yaw) or not finite(roll) then return end
  local q=shapes.rotator_quat({pitch0,angle.Yaw,roll})
  local p,l=math.rad(pitch),math.rad(look)
  local bx,bz=env.boomArm(boom,pitch)
  local pv=env.boomPivot(boom,drawn)
  local eye=add(pos,shapes.rotate(q,{pv.X+bx*math.cos(l),pv.Y+bx*math.sin(l),pv.Z+bz}),1)
  local ahead=shapes.rotate(q,shapes.rotate(shapes.rotator_quat({boom.pitch+pitch,look,0}),{1,0,0}))
  if point(eye) then return eye,{X=ahead[1],Y=ahead[2],Z=ahead[3]} end
 end
 -- FIX(scout-flier-gun) #927: the seats whose fire is held (the profile's held), so the Starter sends 'fire' while it
 -- is and 'stop' on the release, and every other seat one request at a time.
 -- Depends on: the host's vehicle_weapon.lua firing each of these seats on its clock (its <role>_gun_ rules).
 -- FIX(beowulf-gunner-gun) T3BackEndServer#1450: a vehicle's gunner seat is held when its profile says so
 -- (gunnerHeld); a passenger of any other vehicle still asks one request at a time.
 -- Depends on: the host firing that seat's gun on its clock (its <role>_gunner_gun_ rules).
 local function holds(role,passenger)
  local profile=profiles[role]
  if type(profile)~='table' then return false end
  if passenger then return profile.gunnerHeld==true end
  return profile.held==true
 end
 return ray,step,sight,sighted,holds
end
