-- TA-VEH hover (#879 backend, #258 Starter). Only for opted-in paired matches.
-- Clearances and speeds use physical units. Scale only the model-relative support points.
-- Support probes are paired at the front, middle and rear of each visual hull.
-- Simple uses the measured lower envelope in pilot-forward coordinates.
local profiles={
 assault_tank={clearance=130,speed=2415,boost=3450,turn=58,accel=1955,
               rails={{-363,345,2},{-21,303,1},{349,150,18}}},
 grav_cycle={clearance=95,speed=3910,boost=5865,turn=106,accel=3795,
             rails={{-109,18,23},{15,24,25},{96,6,7}},
             -- vehicle-steep-face: how far below a rail a face steeper than .65 still counts. TA's hover wheel ray:
             -- WheelRadius 40 plus SuspensionTravel 20 units (TribesGame.u), 115 cm.
             reach=(40+20)*1.92}
}
-- FIX(vehicle-beowulf-support) T3FrontEndClient#774 T3BackEndServer#1302: Full follows the six TA wheel points.
-- Depends on: vehicle_runtime.lua passing the lobby rules to both the driver's and the host's hover factories.
-- Rear, middle and front, cm forward and half-width. The right rear is 40 cm farther back (fourth field).
local tankWheels={{-208.8,141.3,0,-248.8},{-34.8,141.3,0},{146.2,141.3,0}}
-- FIX(vehicle-uphill-drive) #1037: what a hull can drive up. The host and the Starter use the same numbers.
-- TA's own numbers, Parting Gifts 2016 (TribesGame.u, TribesAscend.exe):
--   push, gravity  m/s2. Only their ratio counts here: it gives the steepest face and the lost speed uphill, on top of
--                  this vehicle's own push (accel). Grav Cycle: force 1100 over mass 18.17, 1040 units/s2 of gravity.
--                  A unit is 1.92 cm; the physics engine's metre is 50 of them, so .96 m.
--   level          the push stays level however steep the face is; otherwise it goes along the face.
--   walkable       a face with a lower normal Z than this gets no push uphill at all (TA: WalkableFloorZ).
-- Another game's or preset's numbers go in through the factory's last argument.
-- Depends on: vehicle_ground.lua's floor and sweep giving the surface's normal; vehicle_driver.lua handing face() to
-- vehicle_motion.lua's contact().
local uphill={
 grav_cycle={level=true,push=1100/18.17*.96,gravity=1040*.0192},
 assault_tank={walkable=.7}
}
-- FIX(vehicle-attitude) #1037: how the driver tilts a hull in the air. One law for every game, only the numbers differ:
--   turn = (force*stick - damping*spin - level*sin(pitch))/inertia   radians and seconds; stick -1 nose down, 1 nose up
--   control  what moves the stick: 'throttle' (forward is nose down), 'mouse', or nothing.
--   range    degrees the hull may lean before it is pulled back; nothing where levelling alone limits it.
--   mouse    how far the mouse moves the stick from the middle to its end, in radians. Tribes 2's is .785 for every
--            vehicle: its scripts misspell maxSteeringAngle, so their own value (.5 for the Beowulf) never took effect.
--   ground   how much of the stick stays near the ground, against what lines the hull up with it (sine of the angle).
-- TA (TribesAscend.exe 0xdb1c50, 0xdf0250): torque 18 against damping .1 per rad/s x 1000, so 10.3 degrees per second at
-- most; it holds its angle within 25 degrees. The inertia is computed from its collision boxes and only says how soon
-- that rate is reached. The Beowulf has no tilt control and holds its angle within 5 degrees.
-- Another game's or preset's numbers go in through the factory's last argument.
-- Depends on: vehicle_driver.lua sending the stick as the roll of the control rotation; vehicle_pose.lua reading it there
-- and working out the attitude itself with this law.
local attitude={
 grav_cycle={control='throttle',force=18,damping=100,level=0,inertia=10.76,range=25},
 assault_tank={range=5}
}
local FALL=980 -- cm/s2, what this drive falls with
local function clamp(v,n) return math.max(-n,math.min(n,v)) end
-- FIX(vehicle-steep-face) T3BackEndServer#1037: the steepest face a driven hover takes as ground. TA tests no slope
-- (TribesAscend.exe, ASVehicle's wheel loop 0x9d8ec8): its push alone decides, and a level push of p against weight g
-- holds a hull on a face of normal Z g/sqrt(p^2+g^2), TA's Grav Cycle .325 (71 degrees). Worked out from the drive's
-- own unboosted numbers (boost raises the limits, not the push), held to .325..65: no lobby value makes a face steeper
-- than TA's count, and .65 is what every other hover and caller takes. Without the full drive, or with a gravity near
-- 0 or a push that isn't a number, it is .65, and problem says why (vehicle_runtime.lua reports it once).
-- Depends on: vehicle_ground.lua's floor() taking minZ; the host's speed check counting a face under STAND only
-- through steep() (D.climb) and #1062's carries() keeping a hover of its own at .65 (vehicle_host.lua).
local STAND_PROBE,STEEPEST=.65,.325
local function steepestOf(drive)
 if not drive then return STAND_PROBE end
 local push,g=drive.push,drive.gravity
 local function number(n) return type(n)=='number' and n==n and math.abs(n)<math.huge end
 if not number(push) or not number(g) or g<1 then
  return STAND_PROBE,('push=%s,gravity=%s'):format(tostring(push),tostring(g))
 end
 return math.max(STEEPEST,math.min(STAND_PROBE,g/math.sqrt(push^2+g^2)))
end
-- FIX(vehicle-full-drive) #1037: the drive with the original game's own forces, for a lobby that sets the vehicle
-- handling to 'full'. Anything else, or a host without the setting, keeps the drive above ('simple').
-- The numbers are TA's (Parting Gifts 2016, TribesGame.u), in its units: 1 unit is 1.92 cm. The law is
-- TribesAscend.exe's:
--   push      thrust, or opposing_thrust against the way the hull goes, over mass; always level (0xdb1c50)
--   drag      long_damping along the hull, less with more throttle; side_damping across it; idle_damping both ways
--             with no throttle (0xd48b70), the only one on an empty hull
--   limiter   takes min(limiter_most,(speed/(limiter*air_speed))^2) of the force against the way the hull goes. In the
--             air it ignores climb and fall (0xd4df30)
--   cap       max_speed is a hard limit, times dive_multiplier while the hull falls. Whatever is above it is gone in the
--             same physics step: nothing eases it (0x9d9c1f to 0x9d9d34; 0xd9b0b0 for the fall)
--   boost     multiplies air_speed and max_speed, never the force. It takes boost_use energy per second, needs forward
--             throttle and boost_minimum percent of energy_pool to start, and stops at 0. Energy comes back only without
--             boost (TrVehicle.ToggleBoosters, ConsumeBoostPowerPool, CanActivateBoosters, ShouldRechargePowerPool)
--   boost_fade  seconds in which the higher limits go when boost ends. TA has none: 0, so the speed drops at once.
-- vehicle_rules replaces any number, as <role>_<name>.
-- Depends on: env.vehicle_rules holding the same values on the host and the Starter; vehicle_driver.lua and
-- vehicle_coast.lua calling hold() last; vehicle_driver.lua sending signal() as the roll of the control rotation;
-- vehicle_flight.lua holding the energy count, the signal and the cap that every boosting vehicle shares.
local full={
 grav_cycle={mass=18.17,thrust=1100,reverse_thrust=100,opposing_thrust=1100,
             long_damping=.15,side_damping=.4,idle_damping=.3,gravity=1040,gravity_scale=1,
             air_speed=2750,max_speed=2750,limiter=1.03,limiter_most=2,dive_multiplier=1.2,
             boost_multiplier=2,energy_pool=100,boost_use=20,energy_recharge=15,boost_minimum=15,boost_fade=0}
}
-- FIX(vehicle-view-steering) #1037: in the original the hull turns toward where the driver looks; A and D don't turn it.
-- TA's law (TribesAscend.exe 0xdb1c50) and numbers (TribesGame.u):
--   turn = (min(limit, gain*angle/pi) - 1000*damping*spin)/inertia   angle: from the hull to the view, radians and seconds
-- The inertia is computed from its collision boxes, so it is an estimate. It only says how soon the hull follows.
-- vehicle_rules replaces any number as <role>_turn_<name>. Without <role>_turn_control 'view' or 'both', A and D turn the
-- hull.
-- Depends on: env.vehicle_rules holding the same values on the host and the Starter; vehicle_controls.lua turning the
-- wheel; vehicle_host.lua taking turn below as the hull's fastest turn.
local steering={
 grav_cycle={gain=7000,limit=2000,damping=.4,inertia=11.1}
}
local function steeringOf(role,rules)
 local base=steering[role]
 local control=rules and rules[role..'_turn_control']
 if not base or not rules or rules.handling~='full' or control~='view' and control~='both' then return end
 local n={}
 -- FIX(vehicle-turn-parameters) T3BackEndServer#1037: ignore invalid steering coefficients before computing the turn rate.
 -- Depends on: the host and driver both using this profile for the wheel and the maximum turn.
 local function positive(x) return x and x>0 and x<math.huge end
 for k,v in pairs(base) do
  local value=tonumber(rules[role..'_turn_'..k])
  n[k]=positive(value) and value or v
 end
 -- Even finite operands can overflow or underflow together. Restore the pair that defines the rate.
 local drag=1000.0*n.damping
 if not positive(math.deg(n.limit/drag)) then
  n.limit,drag=base.limit,1000.0*base.damping
 end
 local S={rate=math.deg(n.limit/drag)} -- degrees per second at most
 -- FIX(vehicle-key-steering) T3BackEndServer#1157: keys turn the view too, and the hull follows it as it follows the
 -- mouse: the arrow keys (TA binds them to turning), and with 'both' A and D as well. rate: <role>_turn_key_rate in
 -- degrees per second, 0 to 720. TA uses 109.9 (#1172). A host without the setting sends none: no key turns the
 -- view then, as before.
 -- Depends on: vehicle_controls.lua reading the wheel's rate and ad; the host's hull turning no faster than S.rate.
 local keyRate=tonumber(rules[role..'_turn_key_rate'])
 keyRate=keyRate and keyRate==keyRate and math.max(0,math.min(720,keyRate)) or 0
 function S.wheel(heading)
  local w={heading=heading,look=heading,rate=keyRate,ad=control=='both'}
  local spin=0
  local function wrap(a) return (a+180)%360-180 end
  -- moved: how far the view turned, in degrees. In short steps, so every frame rate gets the same turn.
  function w.step(moved,dt)
   w.look=wrap(w.look+moved)
   local steps=math.ceil(dt/.005)
   for _=1,steps do
    local h=dt/steps
    local want=clamp(n.gain*math.rad(wrap(w.look-w.heading))/math.pi,n.limit)/drag
    spin=want+(spin-want)*math.exp(-drag/n.inertia*h)
    w.heading=wrap(w.heading+math.deg(spin)*h)
   end
   return w.heading
  end
  -- The hull couldn't turn: it stays at this heading, and the view goes on.
  function w.keep(at) w.heading,spin=at,0 end
  return w
 end
 return S
end
-- FIX(vehicle-view-pitch) #1104: the driver looks up and down; the hull stays level and the camera swings around it.
-- TA's limits are the vehicle's own (Pawn.ProcessViewRotation: ViewPitchMin -15000, ViewPitchMax 16383 of 65536 a
-- turn; the seat's 0 and 0 aren't used there). vehicle_rules replaces them as <role>_view_down and <role>_view_up, in
-- degrees from 0 to 90; 0 both ways keeps the view level. Either handling looks the same way.
-- Depends on: vehicle_driver.lua sending the view as the pitch of the control rotation; vehicle_host.lua keeping the
-- view it reads there within limit(); vehicle_view.lua's look() swinging the camera with it.
-- FIX(vehicle-turret-turns) T3BackEndServer#944: a vehicle seat's turret limits and turn rates (turns(seat): low and
-- high, degrees of pitch; yawRate and pitchRate, degrees a second) come from one place, the same on the host and in
-- the Starter:
--   1. the vehicle's asset pack: its gameplay.turns rows for the seat, as asset_pack_contract.py checks and carries
--      them (rows.roles[role].turns: {seat, low, high, yaw_rate, pitch_rate});
--   2. without them, TA's own values, held only in TA_TURNS below: the Beowulf's Seats ViewPitchMin and ViewPitchMax
--      and its TurretControls' LagDegreesPerSecond (TribesGame.u TrVehicle_Beowulf, AT_Beowulf; read on #944;
--      docs/TA_VEHICLE_WEAPONS.md). test_vehicle_steering checks they are what the Map Tool exports (Tribes3MapTool#729);
--   3. the lobby's settings override either, per seat kind (driver, gunner) and axis: <seat>_turret_view_down and
--      _view_up (0 to 90), <seat>_turret_yaw_rate and _pitch_rate (above 0, at most 720). Below 0 is the vehicle's own
--      (gameplay_settings.py's default).
-- Depends on: asset_pack_contract.py's turn rows; gameplay_settings.py's names and sentinel.
local u=360/65536
local TA_TURNS={assault_tank={driver={low=-5000*u,high=5000*u,yawRate=75,pitchRate=75},
                              ['gunner:1']={low=-7500*u,high=11500*u,yawRate=210,pitchRate=100}}}
local function number(x) return type(x)=='number' and x==x and math.abs(x)<math.huge end
local function packTurns(rows,role,seat)
 local r=type(rows)=='table' and type(rows.roles)=='table' and rows.roles[role]
 local list=type(r)=='table' and r.turns
 if type(list)~='table' then return end
 for _,t in ipairs(list) do
  if type(t)=='table' and t.seat==seat then
   local lo,hi,yaw,pitch=t.low,t.high,t.yaw_rate,t.pitch_rate
   if number(lo) and number(hi) and -90<=lo and lo<=0 and 0<=hi and hi<=90 and number(yaw) and yaw>0
      and yaw<=3600 and number(pitch) and pitch>0 and pitch<=3600 then
    return {low=lo,high=hi,yawRate=yaw,pitchRate=pitch}
   end
   return
  end
 end
end
local function turns(role,seat,rows,rules)
 local base=packTurns(rows,role,seat) or (TA_TURNS[role] or {})[seat]
 if not base then return end
 local t={low=base.low,high=base.high,yawRate=base.yawRate,pitchRate=base.pitchRate}
 local kind=type(seat)=='string' and seat:match('^(%a+)')
 if kind and type(rules)=='table' then
  local function rule(name) local v=rules[kind..'_turret_'..name] if number(v) and v>=0 then return v end end
  local down,up,yaw,pitch=rule('view_down'),rule('view_up'),rule('yaw_rate'),rule('pitch_rate')
  if down then t.low=-math.min(90,down) end
  if up then t.high=math.min(90,up) end
  if yaw and yaw>0 then t.yawRate=math.min(720,yaw) end
  if pitch and pitch>0 then t.pitchRate=math.min(720,pitch) end
 end
 return t
end
-- FIX(vehicle-turret-look) T3BackEndServer#944: a seat with a turret (turret: its turn rate in degrees a second, from
-- turns()) looks all the way round and up and down with the mouse, within turns()'s limits; A and D still turn the
-- hull, the mouse never does. The turret follows the look at its rate on the host. A turret's view is never nil: 0
-- both ways keeps its pitch level, and it still turns.
-- Depends on: vehicle_driver.lua reading the mouse for view.turret and sending the yaw in PACK3 (vehicle_flight.lua);
-- vehicle_weapon.lua aiming the seat from the host-held look by the same turns().
-- FIX(vehicle-turret-pitch-base) T3BackEndServer#944: a turret seat's pitch limits are the hull's, held once, as TA
-- holds them (TrVehicle_Tank.ProcessViewRotationBasedOnSeat -> TrVehicle_Tank.LimitViewRotation, both Beowulf seats):
--   base   the vehicle's own Rotation.Pitch x (1 - |view yaw - vehicle yaw| / 90 degrees), the yaw difference
--          normalised to 0..180 (16384 and 32768 of 65536): the hull's pitch looking ahead, 0 looking aside, minus it
--          looking back, linear in between; the hull's roll plays no part
--   limit  the view's pitch within base + low .. base + high (turns()'s limits); one out of that range goes to the edge
--          turretEdge() picks, by the view's own pitch (TA: (Pitch & 65535) < 32768), not the nearer edge
-- So up a 20 degree slope the driver's gun rises 27.466 above the hull, 47.466 above the horizon. No other clamp: the
-- view's limit() only keeps a pitch a pitch.
-- Depends on: vehicle_weapon.lua calling turretPitch() with the vehicle actor's pitch and the view's yaw beside it,
-- and handing step() no other pitch limit; vehicle_driver.lua holding the camera's look with view.clamp().
local function turretBase(hullPitch,dyaw)
 return hullPitch*(1-math.abs((dyaw+180)%360-180)/90)
end
-- The edge a view out of range goes to (TA's LimitViewRotation): at or above the horizon the upper one, else the lower,
-- even where that is the further one (a steep slope down). One place to change if that is ever decided otherwise.
local function turretEdge(view,base,low,high)
 if view>=0 then return base+high end
 return base+low
end
local function turretPitch(view,low,high,hullPitch,dyaw)
 local function angle(x) x=tonumber(x) if not number(x) then return 0 end return (x+180)%360-180 end
 view=angle(view)
 local base=turretBase(angle(hullPitch),angle(dyaw))
 if view>=base+low and view<=base+high then return view end
 return turretEdge(view,base,low,high)
end
local looking={grav_cycle={down=15000*360/65536,up=16383*360/65536}}
local function viewOf(role,rules,rows)
 local seat=turns(role,'driver',rows,rules)
 if seat then
  local down,up=-seat.low,seat.high
  -- vehicle-turret-pitch-base: limit() keeps a pitch a pitch (-90..90); clamp() is the seat's limits on the hull.
  return {down=down,up=up,turret={rate=seat.yawRate,pitchRate=seat.pitchRate},limit=function(pitch)
   pitch=tonumber(pitch)
   if pitch==nil or pitch~=pitch or math.abs(pitch)==math.huge then return 0 end
   return math.max(-90,math.min(90,(pitch+180)%360-180))
  end,clamp=function(pitch,hullPitch,dyaw) return turretPitch(pitch,-down,up,hullPitch,dyaw) end}
 end
 local base=looking[role]
 if not base then return end
 local function read(way)
  local v=tonumber(rules and rules[role..'_view_'..way])
  if v==nil or v~=v then return base[way] end
  return math.max(0,math.min(90,v))
 end
 local down,up=read('down'),read('up')
 if down==0 and up==0 then return end
 -- Any pitch, as a pitch the view may have: wrapped to -180..180, then held within the limits.
 return {down=down,up=up,limit=function(pitch)
  pitch=tonumber(pitch)
  if pitch==nil or pitch~=pitch or math.abs(pitch)==math.huge then return 0 end
  return math.max(-down,math.min(up,(pitch+180)%360-180))
 end}
end
-- FIX(vehicle-nose-aim) T3BackEndServer#1204: the nose follows where the driver looks up and down, as a lobby setting (TA's
-- doesn't: its mouse only turns the bike; docs/GAME_PRESETS.md). limit: how far the nose leans for the look, in degrees;
-- rate: how fast it gets there, in degrees a second. Only the drawn attitude changes: the drive, the hover's rails and
-- every check of the movement read the pawn, never this lean, and the total stays within what the hull may lean at all
-- (most).
-- No setting (an older host or lobby) is off, so both sides draw the same.
-- Depends on: the setting reaching the host and the Starter in every match ('always', gameplay_settings.py);
-- command.aim being the view's pitch held within the view's limits on both sides.
-- FIX(vehicle-nose-drawn) T3BackEndServer#1204 [MUST STAY ACTIVE]: the look leans only what is drawn (the mesh and the
-- muzzle), never the hull's collision boxes: update() returns the hull's own attitude, the ground's and W and S's, as a
-- fifth value. A look can then never put a box inside the ground or a wall, nor change what the hull drives over.
-- Depends on: vehicle_pose.lua and vehicle_driver.lua leaning the boxes by that fifth value only.
local aimed={grav_cycle={limit=25,rate=90}}
local function noseOf(role,rules)
 local base=aimed[role]
 if not base or not rules or rules[role..'_nose_follows_aim']~='on' then return end
 local function read(name,high)
  local v=tonumber(rules[role..'_nose_aim_'..name])
  if v==nil or v~=v then return base[name] end
  return math.max(0,math.min(high,v))
 end
 local n={limit=read('limit',90),rate=read('rate',720)}
 if n.limit>0 and n.rate>0 then return n end
end
local UNIT=1.92 -- cm in a unit
local METRE=50  -- units in the physics engine's metre: force and damping over mass count in those
-- FIX(vehicle-beowulf-tracks) T3FrontEndClient#774 T3BackEndServer#1221: the Beowulf's two drives.
-- Depends on: the paired lobby sending engine_torque on Full, support() returning individual contacts and
-- vehicle_controls.lua passing the steering axis apart from the driver's turret look.
-- #1221, survey of Parting Gifts. The engine runs in TA units, the tire solver in 50-unit metres.
-- As on the other hover, the existing vertical suspension supplies the ride height. Divide the load
-- among the actual contacts instead of assuming all six wheels are touching on every step.
local tank={
 engine_torque=7000,engine_damping=3.5,inside_track_torque=.225,turn_in_place=.45,
 mass=200.9,half_track=141.3,gravity=1040,gravity_scale=2,max_speed=1800,dive_multiplier=1.1,
 energy_pool=100,energy_recharge=10,boost_use=25,boost_multiplier=1.5,
 physics_step=.02,solver_iterations=8,
 -- FIX(beowulf-boost-threshold) T3BackEndServer#1221 T3FrontEndClient#1166: TA's Beowulf starts at 15%.
 -- Depends on: driveOf reading assault_tank_boost_minimum only for Full and flight.pool using percent of capacity.
 boost_minimum=15,boost_fade=0,
 wheel_radius=55,linear_damping=.01,yaw_inertia=1908,max_spin=7.19,grip_reduction=.97,grip_rate=1,
 long_stiffness=200,side_stiffness=20000
}
local function tire(slip,peak,tail,low)
 local x=math.abs(slip)
 if x>=tail then return low end
 if x>=peak then
  local t=(x-peak)/(tail-peak)
  return 1+(low-1)*t*t*(3-2*t)
 end
 local t=x/peak
 return t*(1+t-t*t)
end
local function tracks(n,flight)
 local metre=METRE*UNIT
 local axle=n.engine_torque*n.wheel_radius/METRE -- acceleration per unit of torque share, TA units/s²
 local gravity=n.gravity*n.gravity_scale*UNIT
 local D={numbers=n,gravity=gravity,top=n.max_speed*UNIT,turn=math.deg(n.max_spin),
          push=.5*axle*UNIT,limit=.5*axle*UNIT/n.engine_damping}
 local left,right,spin,grip=0,0,0,1
 function D.stopTurn() spin=0 end
 function D.cap(v) return D.top*(v.Z< -5 and n.dive_multiplier or 1) end
 function D.hold(a,v,dt)
  return flight.held(a,v,dt,D.cap({Z=v.Z+a.Z*dt}))
 end
 function D.climb(flat,up,speed,m)
  if flat<uphill.assault_tank.walkable then return -gravity*up end
  return D.push*m-gravity*up
 end
 D.signal,D.read,D.pool=flight.signal,flight.read,flight.pool(n)
 -- Wheel impulses include the lever arm about the vertical axis. Re-evaluate the error
 -- after each impulse. The eight rounds have no accumulated impulse feedback (#1221).
 -- FIX(vehicle-beowulf-tracks) T3FrontEndClient#774: use one force calibration across rendering rates.
 -- Depends on: every substep consuming h seconds, including subdivided frames.
 -- The TA tire formula changes grip as 1/dt². Keep its 60 Hz response as our
 -- reference and scale the impulse by elapsed time instead of scaling grip by FPS.
 local reference=1/60
 local rows={}
 local function contact(u,v,ground,dt)
  local count=#ground.contacts
  -- With balanced drive and no lateral motion, solving one wheel first
  -- would bias an otherwise straight launch to one side.
  local straight=count==6 and v==0 and spin==0 and left==right
  local load=n.mass*gravity/metre*ground.normal.Z/count
  local k=62.5^4*reference^2/(dt*load)
  for i,w in ipairs(ground.contacts) do
   local row=rows[i] or {}
   rows[i]=row
   local x,y=w[1]/metre,w[2]/metre
   local target=y<0 and left or right
   local along,side=u-spin*y,v+spin*x
   local slip=(along-target)/math.max(1,math.abs(target))
   local angle=math.atan(math.abs(side),math.abs(along))
   local a=tire(slip,1.5,2,.6)
   local b=tire(angle,.35,1.4,.7/.85)
   local ellipse=math.max(1,math.sqrt(a*a+b*b))
   local lateral=.85*(w[4]==2 and 1 or grip)
   row.x,row.y,row.target=x,y,target
   row.long=a>0 and 1/(1/n.mass+y*y/n.yaw_inertia+k*ellipse/(a*n.long_stiffness)) or 0
   row.side=b>0 and 1/(1/n.mass+x*x/n.yaw_inertia+k*ellipse/(b*lateral*n.side_stiffness)) or 0
  end
  for _=1,n.solver_iterations do
   for i=1,count do
    local r=rows[i]
    local f=(r.target-u+spin*r.y)*r.long
    u,spin=u+f/n.mass,spin-f*r.y/n.yaw_inertia
    local g=-(v+spin*r.x)*r.side
    v,spin=v+g/n.mass,spin+g*r.x/n.yaw_inertia
   end
  end
  if straight then v,spin=0,0 end
  spin=clamp(spin,n.max_spin)
  return u,v
 end
 function D.advance(v,c,s,command,ground,seconds)
  local dt=math.min(.1,seconds)
  if dt<=0 then return 0,0,0,0 end
  local steer=clamp(command.steer or 0,1)
  local thrust=clamp(command.thrust,1)
  if ground and ground.normal.Z<uphill.assault_tank.walkable and ground.grade*thrust>0 then thrust=0 end
  -- Each side normally gets half the engine. At full steer the inner side gets
  -- InsideTrackTorqueFactor of total torque. With no throttle the two sides oppose.
  local a,b=.5*thrust,.5*thrust
  if thrust==0 then a=.5*steer*n.turn_in_place;b=-a
  elseif steer>0 then b=b-thrust*steer*(.5-n.inside_track_torque)
  elseif steer<0 then a=a+thrust*steer*(.5-n.inside_track_torque) end
  local power=axle*(command.limits or 1)/METRE
  local x,y=(v.X*c+v.Y*s)/metre,(v.Y*c-v.X*s)/metre
  local u,w,angle=x,y,0
  -- #1313. Divide the entire frame into at most TA's five steps, even under a hitch.
  local steps=math.min(5,math.ceil(dt/n.physics_step))
  local h=dt/steps
  -- Sample both track speeds and the pull down a grade at mid-step.
  -- Otherwise long frames see the throttle change before any of the slope.
  local damping=n.engine_damping
  local blend=1-(1-damping*reference)^(h/(2*reference))
  local normal=ground and not command.empty and ground.normal
  local nx=normal and normal.X*c+normal.Y*s or 0
  local ny=normal and normal.Y*c-normal.X*s or 0
  local reaction=0
  local function halfStep()
   left=left+(a*power/damping-left)*blend
   right=right+(b*power/damping-right)*blend
  end
  for step=1,steps do
   halfStep()
   grip=grip+clamp(1-n.grip_reduction*math.abs(steer)-grip,n.grip_rate*h)
   local u0,w0=u,w
   local ca,sa=math.cos(angle),math.sin(angle)
   local fx,fy=ca*nx+sa*ny,ca*ny-sa*nx
   local offset=normal and gravity*h/metre*normal.Z/2 or 0
   if ground then
    u,w=contact(u+offset*fx,w+offset*fy,ground,h)
    u,w=u-offset*fx,w-offset*fy
   end
   halfStep()
   u,w=u*(1-n.linear_damping*h),w*(1-n.linear_damping*h)
   -- Later wheel samples in a long frame must see the downslope velocity
   -- picked up between them. Remove that temporary reaction before returning
   -- the drive force: update() projects the whole frame onto the slope once.
   if normal and step<steps then
    local lift=math.max(0,gravity*h/metre*normal.Z-(u-u0)*fx-(w-w0)*fy)
    u,w=u+lift*fx,w+lift*fy
    reaction=reaction+lift
   end
   local turn=spin*h
   local ca,sa=math.cos(turn),math.sin(turn)
   angle=angle+turn
   u,w=ca*u+sa*w,ca*w-sa*u
  end
  local ca,sa=math.cos(angle),math.sin(angle)
  local f,g=(ca*u-sa*w-x-reaction*nx)*metre/dt,(ca*w+sa*u-y-reaction*ny)*metre/dt
  -- The paired host bounds tire acceleration by the engine ramp. Braking can
  -- oppose the former drive and apply the reverse drive in the same frame.
  local force=math.sqrt(f*f+g*g)
  local push=D.push*(command.limits or 1)
  local speed=math.sqrt(x*x+y*y)*metre
  local nextSpeed=math.sqrt(u*u+w*w)*metre
  local scale=math.min(1,2*push/math.max(1,force))
  if nextSpeed>speed then
   scale=math.min(scale,push*dt/(nextSpeed-speed))
  end
  local ax,ay=(c*f-s*g)*scale,(s*f+c*g)*scale
  -- When boost ends on the flat the drive returns to its own speed with the
  -- engine damping. A downhill run or a fall keeps the separate hull limit.
  if ground and ground.normal.Z>=.99999 then
   local limit=D.limit*(command.limits or 1)
   local allowed=limit+math.max(0,speed-limit)*math.exp(-n.engine_damping*dt)
   local vx,vy=v.X+ax*dt,v.Y+ay*dt
   local fast=math.sqrt(vx*vx+vy*vy)
   if fast>allowed then ax,ay=(vx*allowed/fast-v.X)/dt,(vy*allowed/fast-v.Y)/dt end
  end
  return ax,ay,0,math.deg(angle)
 end
 return D
end
local function driveOf(role,rules,flight)
 local base=full[role]
 if role=='assault_tank' and rules and number(rules.assault_tank_engine_torque) then base=tank end
 if not base or not rules or rules.handling~='full' then return end
 local n={}
 for k,v in pairs(base) do n[k]=tonumber(rules[role..'_'..k]) or v end
 if base==tank then
  n.inside_track_torque=math.max(0,math.min(.49,n.inside_track_torque))
  n.solver_iterations=math.max(1,math.min(64,math.floor(n.solver_iterations)))
  n.physics_step=math.max(.001,math.min(.02,n.physics_step))
  return tracks(n,flight)
 end
 local push,back,against=n.thrust/n.mass*METRE*UNIT,n.reverse_thrust/n.mass*METRE*UNIT,n.opposing_thrust/n.mass*METRE*UNIT
 against=math.max(against,push)
 local long,side,idle=n.long_damping/n.mass*METRE,n.side_damping/n.mass*METRE,n.idle_damping/n.mass*METRE
 local limit,top=n.air_speed*n.limiter*UNIT,n.max_speed*UNIT
 local D={push=push,against=against,side=side,limit=limit,top=top,gravity=n.gravity*n.gravity_scale*UNIT,numbers=n}
 -- The part of the force the limiter takes at this speed. m: what boost does to the limits now, 1 without.
 local function taken(speed,m) return math.min(n.limiter_most,(speed/(limit*m))^2) end
 D.taken=taken
 -- The acceleration of everything but gravity. c,s: the heading. touching: the hull hovers or lies on something.
 function D.force(v,c,s,thrust,m,touching,empty)
  if empty then return -idle*v.X,-idle*v.Y,0 end
  local along,across=v.X*c+v.Y*s,v.Y*c-v.X*s
  local f=thrust*(thrust*along<0 and against or thrust>0 and push or back)-(1-math.abs(thrust))*long*along
  local g=-side*across
  local x,y=f*c-g*s,f*s+g*c
  if thrust==0 then x,y=x-idle*v.X,y-idle*v.Y end
  local z=touching and v.Z or 0
  local speed=math.sqrt(v.X^2+v.Y^2+z^2)
  if speed<1e-3 then return x,y,0 end
  local k=taken(speed,m)*math.sqrt(x^2+y^2)/speed
  return x-v.X*k,y-v.Y*k,-z*k
 end
 -- still: how fast it may sink and not count as falling. Level ground is never still to the last digit, so the drive
 -- needs a little fall.
 function D.cap(v,m,still) return top*m*(v.Z<-(still or 0) and n.dive_multiplier or 1) end
 -- The last word on a frame's acceleration: what is above the cap is gone at once.
 function D.hold(a,v,dt,m)
  return flight.held(a,v,dt,D.cap({Z=v.Z+a.Z*dt},m or 1,5))
 end
 -- How fast the push takes a hull up a face it goes up at this speed; one that slides back is slowed by the limiter.
 -- flat and up: the parts of the face's slope.
 function D.climb(flat,up,speed,m) return push*flat-D.gravity*up-(speed<0 and -push or push)*taken(speed,m) end
 -- The energy count and the word for boost are the same for every vehicle that boosts.
 D.signal,D.read,D.pool=flight.signal,flight.read,flight.pool(n)
 return D
end

-- face: the steepest face this look takes (nil: .65). A face steeper than .65 counts only within p.reach below the rail.
local function support(p,floor,pawn,x,y,z,yaw,time,face)
 local a=math.rad(yaw)
 local c,s=math.cos(a),math.sin(a)
 local hits,heights,slopes={}, {}, {}
 local nx,ny,nz=0,0,0
 local bottom,skew=z-(p.wheelDepth or 900),0
 for i,r in ipairs(p.rails) do
  local f,b=r[1],r[2]
  local sum,count,prev,lateral,station=0,0,nil,0,0
  for _,side in ipairs({-b,b}) do
   local along=side>0 and r[4] or f
   local h,_,n
   if face then h,_,n=floor(pawn,x+c*along-s*side,y+s*along+c*side,z+160,bottom,face)
   else h,_,n=floor(pawn,x+c*along-s*side,y+s*along+c*side,z+160,bottom) end
   if h and p.wheelDepth and h<bottom then h=nil end
   -- FIX(vehicle-steep-face) T3BackEndServer#1037: as TA's wheel, a steep face holds the hull only when it is that close:
   -- a hull beside a cliff or a base wall flies on. Depends on: floor() handing each hit's normal.
   if h and n and n.Z<STAND_PROBE and (not p.reach or h<z-p.reach) then h=nil end
   if h then
    if n then
     nx,ny,nz=nx+n.X,ny+n.Y,nz+n.Z
     if n.Z>0 then lateral=side*(n.X*s-n.Y*c)/n.Z end
    end
    sum,count=sum+h,count+1
    station=station+along
    hits[#hits+1]={along,side,h-r[3],i}
    if prev then
     slopes[#slopes+1]=(h-prev)/(2*b)
     skew=skew+(along-f)/(2*b)
    end
    prev=h
   end
  end
  -- A single hit on a tapered hull is off centre. Remove its lateral height
  -- using its own normal before comparing the front and rear of the hull.
  if count==1 then sum=sum-lateral end
  if count>0 then heights[#heights+1]={station/count,sum/count} end
 end
 if #heights==0 then return end
 local first,last=heights[1],heights[#heights]
 -- FIX(vehicle-one-pair-slope) T3BackEndServer#1037: with one pair of rays on the ground, the slope along the
 -- heading comes from the surface's own normal there, held to the same .60 as two pairs.
 -- Depends on: floor() handing each hit's normal; vehicle_pose.lua and vehicle_driver.lua tilting the hull to slope.
 local grade=first~=last and (last[2]-first[2])/(last[1]-first[1]) or (nz>0 and -(nx*c+ny*s)/nz or 0)
 local uphill=clamp(grade,.60)
 local right=0
 if #slopes>0 then
  for _,v in ipairs(slopes) do right=right+v/#slopes end
  -- The height difference across the staggered rear pair includes a little of the uphill slope.
  right=right-grade*skew/#slopes
 elseif nz>0 then
  -- No full pair left. Project the same normals onto the sideways axis.
  right=(nx*s-ny*c)/nz
 end
 right=clamp(right,.55)
 local top=-math.huge
 for _,hit in ipairs(hits) do top=math.max(top,hit[3]-uphill*hit[1]-right*hit[2]) end
 local long=math.sqrt(nx*nx+ny*ny+nz*nz)
 return {z=top+p.clearance,slope=uphill,cross=right,hits=#hits,contacts=hits,time=time,
         normal=long>0 and {X=nx/long,Y=ny/long,Z=nz/long} or {X=0,Y=0,Z=1},
         -- The surface's own steepness along the heading: a kerb between two rays is no hill.
         grade=nz>0 and -(nx*c+ny*s)/nz or 0}
end

return function(role,floor,cmPerUnit,rule,lean,rules,flight,rows)
 local profile=assert(profiles[role],'unknown hover role')
 rule=rule or uphill[role]
 lean=lean or attitude[role]
 local drive=driveOf(role,rules,flight)
 local steer=steeringOf(role,rules)
 -- Only a vehicle with a wheel reach of its own sees the steeper faces.
 local steepest,steepestProblem=STAND_PROBE,nil
 if profile.reach then steepest,steepestProblem=steepestOf(drive) end
 local scale=cmPerUnit==nil and 1 or cmPerUnit/1.92
 assert(scale>0 and scale<math.huge,'invalid hover scale')
 local p=setmetatable({rails={}},{__index=profile})
 local wheels=role=='assault_tank' and rules and rules.handling=='full'
 -- Like the 130 cm clearance, suspension reach is physical. A smaller model still reaches level ground.
 if wheels then p.wheelDepth=(55+45)*UNIT end
 for i,r in ipairs(wheels and tankWheels or profile.rails) do
  p.rails[i]={r[1]*scale,(drive and drive.advance and drive.numbers.half_track or r[2])*scale,r[3]*scale,r[4] and r[4]*scale}
 end
 p.reach=profile.reach and profile.reach*scale
 local pitch,roll,nextScan,ground=0,0,-1,nil
 local spin=0 -- radians per second, nose up
 local hovering=false
 local before={0,0,0}
 local nose,aim=noseOf(role,rules),0 -- aim: the nose's lean for the look, degrees nose up
 local most=math.max(lean.range or 0,32+math.deg(math.asin(clamp(lean.ground or 0,1))))
 -- The most a hull may gain up a face (cm/s2, along it): flat and up are the parts of the face's slope, share how much of
 -- the push goes into the face, speed what the hull has up it, top its speed on the level. Its own top speed up the
 -- face is where push, weight and TA's speed limiter (the square of the speed) balance. nil: this rule has no say.
 local function climb(flat,up,share,speed,top)
  if rule.walkable and flat<rule.walkable then return -FALL*up end
  if not rule.push then return end
  local left=(rule.level and share*flat or share)-rule.gravity/rule.push*up
  speed=math.max(0,speed)
  return math.max(p.accel*(left-(speed/top)^2),math.min(2*(top*math.sqrt(math.max(0,left))-speed),p.accel*left))
 end
 local function update(pawn,at,v,heading,command,time,dt)
  before[1],before[2],before[3]=pitch,roll,aim
  if time>=nextScan then
   -- FIX(vehicle-steep-face) T3BackEndServer#1037: only a driven hull: an empty, parked or coasting one has no push to
   -- hold it on a steep face, so it keeps .65 and slides off. Depends on: callers setting command.empty for a hull
   -- nobody drives (vehicle_coast.lua, vehicle_pose.lua).
   ground=support(p,floor,pawn,at.X,at.Y,at.Z,heading,time,
                  steepest<STAND_PROBE and not command.empty and steepest or nil)
   nextScan=time+1/40
  end
  local a=math.rad(heading)
  local c,s=math.cos(a),math.sin(a)
  local forward,side=v.X*c+v.Y*s,v.Y*c-v.X*s
  local target=(command.boost and p.boost or p.speed)*command.thrust
  local fx=clamp((target-forward)*(command.thrust==0 and 2.6 or 2),p.accel)
  local fy=clamp(-side*3,p.accel)
  local up,tilt,bank=-FALL,0,0
  local stick=command.stick or 0
  stick=stick==stick and clamp(stick,1) or 0 -- not a number: no tilt
  local gap=ground and at.Z-ground.z+p.clearance or nil
  if gap and gap<p.clearance+240 then
   tilt=math.deg(math.atan(ground.slope))+math.deg(math.asin(clamp(stick*(lean.ground or 0),1)))
   bank=-math.deg(math.atan(ground.cross))
   local vz=clamp(ground.slope*forward+ground.cross*side,2400)
   local way=command.thrust<0 and -1 or 1
   local steep=1+ground.grade^2
   if command.thrust~=0 and ground.grade*way>0 then
    -- Hovering over it: where the push isn't enough, the hull slows down and stays.
    local flat,speed=1/math.sqrt(steep),forward*way*math.sqrt(steep)
    local most=climb(flat,math.abs(ground.grade)*flat,1,speed,math.abs(target))
    if most then fx=way*math.min(fx*way,math.max(most,math.min(0,-2.6*speed))*flat) end
   end
   up=clamp((ground.z-at.Z)*(role=="grav_cycle" and 145 or 90)+(vz-v.Z)*16,5600)
  end
  -- FIX(vehicle-full-drive) #1037: here with the hover under it. Depends on: driveOf() and support()'s normal above.
  local wx,wy
  if drive then
   local near=gap~=nil and gap<p.clearance+240
   hovering=near
   local x,y,z
   if drive.advance then
    local delta
    x,y,z,delta=drive.advance(v,c,s,command,near and ground or nil,dt)
    if command.steer then command.heading=(heading+delta+180)%360-180 end
   else
    x,y,z=drive.force(v,c,s,command.thrust,command.limits or 1,near,command.empty)
   end
   up=z-drive.gravity
   if near and ground.normal.Z<STAND_PROBE then
    -- FIX(vehicle-steep-face) T3BackEndServer#1037: on a face steeper than .65, which only a driven hull sees, the face
    -- takes the part of push and weight that goes into it and the hull's speed into it, turned along the face: what is
    -- left is the drive's own along it (D.climb). That is all the host's steep() explains, so the hover never springs
    -- the hull out from a steep face or up it: it keeps the height over the face it has. A hull going off the face has
    -- its whole weight again.
    -- Depends on: support() handing the face's normal; steep() in vehicle_speed_check.lua (the speed into a face
    -- times its normal Z, and the shared climb).
    local n=ground.normal
    local vn=v.X*n.X+v.Y*n.Y+v.Z*n.Z
    if vn<=0 and not command.empty then
     local into=x*n.X+y*n.Y+up*n.Z
     if into<0 then x,y,up=x-n.X*into,y-n.Y*into,up-n.Z*into end
     local stop=math.min(5600,-vn/math.max(1/240,math.min(dt or .025,.1)))
     x,y,up=x+n.X*stop,y+n.Y*stop,up+n.Z*stop
    end
   elseif near then
    -- The hover only pushes up: over a crest the hull flies. On a slope the ground takes the part of push and weight
    -- that goes into it, and weight pulls the hull down the slope. An empty one is held, so it comes to rest.
    local n=ground.normal
    local rays,face=ground.slope*forward+ground.cross*side,-(n.X*v.X+n.Y*v.Y)/n.Z
    local vz=math.abs(rays)>math.abs(face) and rays or face
    local into=x*n.X+y*n.Y+up*n.Z
    local lift=(ground.z+vz*(time-ground.time)-at.Z)*(role=="grav_cycle" and 145 or 90)+(vz-v.Z)*16
    if into<0 and not command.empty then lift=lift+up-n.Z*into end
    lift=math.max(up,math.min(5600,lift))
    if lift>up and into<0 and not command.empty then x,y=x-n.X*into,y-n.Y*into end
    up=lift
   end
   wx,wy=x,y
  end
  dt=math.max(0,math.min(dt,.1))
  local alpha=1-math.exp(-dt*10)
  if gap and gap<p.clearance+240 then
   spin,pitch=0,pitch+(tilt-pitch)*alpha
  else
   -- In short steps, so every frame rate gets the same turn.
   local steps=math.ceil(dt/.005)
   for _=1,lean.damping and steps or 0 do
    local h=dt/steps
    local fade=math.exp(-lean.damping/lean.inertia*h)
    local push=(lean.force*stick-lean.level*math.sin(math.rad(pitch)))/lean.damping
    spin=push+(spin-push)*fade
    pitch=pitch+math.deg(spin)*h
   end
   local out=pitch-clamp(pitch,lean.range or 180)
   if out~=0 then
    pitch=pitch-out*alpha
    if out*spin>0 then spin=0 end
   end
  end
  roll=roll+(bank-roll)*alpha
  -- FIX(vehicle-nose-aim) T3BackEndServer#1204: on top of the lean above, the ground's and W and S's; in the air the
  -- two together lean no further than either may alone. Not a number: no look.
  -- Depends on: noseOf() above; dt held to .1 above.
  local shown=pitch
  if nose then
   local want=tonumber(command.aim)
   want=want and want==want and math.abs(want)<math.huge and clamp(want,nose.limit) or 0
   aim=aim+clamp(want-aim,nose.rate*dt)
   shown=pitch+aim
   if not (gap and gap<p.clearance+240) then shown=clamp(shown,math.max(nose.limit,lean.range or 0)) end
   shown=clamp(shown,most)
  end
  -- Mesh +Y faces forward. Positive roll in mesh space raises the nose when negated.
  return {X=wx or fx*c-fy*s,Y=wy or fx*s+fy*c,Z=up},
         {Pitch=roll,Yaw=-90,Roll=-shown},gap,ground and ground.hits or 0,
         {Pitch=roll,Yaw=-90,Roll=-clamp(pitch,most)}
 end
 -- For the contact with a face the hull is driven into: the wanted acceleration as this rule leaves it.
 local function face(command)
  local thrust=clamp(command.thrust,1)
  local a=math.rad(command.heading)
  local x,y=math.cos(a)*thrust,math.sin(a)*thrust
  local top=(command.boost and p.boost or p.speed)*math.abs(thrust)
  if drive and drive.advance then return end
  if drive then
   -- On a face the limiter counts the climb too. The rest is the forces themselves: the surface takes its part of them.
   local c,s,m,done=math.cos(a),math.sin(a),command.limits or 1,hovering
   return function(n,want,v)
    if done or n.Z<=0 then return want end
    done=true
    local x,y,z=drive.force(v,c,s,thrust,m,true)
    local u,w=drive.force(v,c,s,thrust,m,false)
    return {X=want.X+x-u,Y=want.Y+y-w,Z=want.Z+z}
   end
  end
  return function(n,want,v)
   local slope=math.sqrt(n.X^2+n.Y^2)
   if n.Z<=0 or slope<1e-3 then return want end
   local ux,uy=-n.X/slope,-n.Y/slope
   local share=x*ux+y*uy
   if share<=.01 then return want end
   local most=climb(n.Z,slope,share,(v.X*ux+v.Y*uy)*n.Z+v.Z*slope,top)
   if not most then return want end
   -- The hover doesn't hold a hull down that drives up a face. Where it lifts, it carries the hull's weight.
   local fall=rule.push and rule.gravity/rule.push*p.accel or FALL
   local up=want.Z<0 and math.max(want.Z/FALL,-1)*fall or want.Z
   local over=(want.X*ux+want.Y*uy)*n.Z+up*slope-most-(up+fall)*slope
   -- A level push gives no more than its own share; one along the face is all there is.
   if rule.level or not rule.push then over=math.max(0,over) end
   return {X=want.X-ux*n.Z*over,Y=want.Y-uy*n.Z*over,Z=up-slope*over}
  end
 end
 return {update=update,face=face,
         climb=function(n,speed,m)
          local up=math.sqrt(n.X^2+n.Y^2)
          return drive and drive.climb(n.Z,up,speed,m or 1) or climb(n.Z,up,1,speed,p.boost)
         end,
         drive=drive,
         -- FIX(vehicle-crease-slide) T3FrontEndClient#855 [MUST STAY ACTIVE]: cm/s2, what pulls the hull down with no
         -- ground in reach: the weight vehicle_motion.lua's contact() counts on faces too steep to climb.
         -- Depends on: the speed check falling with the same (drive.gravity, else 980).
         fall=drive and drive.gravity or FALL,
         -- Goes on from an attitude the hull already has.
         -- FIX(vehicle-nose-aim) T3BackEndServer#1204: aimed is the part of that attitude the look added (aimed()
         -- below, nil: none); it stays the look's, so a restart never turns it into the driver's own lean.
         -- Depends on: vehicle_pose.lua handing on aimed() with the attitude it restarts from.
         start=function(rot,aimed)
          local a=tonumber(aimed)
          if not (a and a==a and math.abs(a)<math.huge) then a=0 end
          pitch,roll,aim=-rot.Roll-a,rot.Pitch,a
         end,
         aimed=function() return aim end,
         -- The last attitude had no room: the hull stays as it was and stops turning.
         keep=function() pitch,roll,aim,spin=before[1],before[2],before[3],0 end,
         -- The most it ever leans, in degrees: along the steepest ground it follows, plus what the driver adds there.
         most=most,
         -- FIX(vehicle-nose-aim) T3BackEndServer#1204: {limit,rate} while the nose follows the look; nil: it doesn't.
         -- Depends on: noseOf() above.
         nose=nose,
         mouse=lean.mouse,
         -- Whether the hull is in the air for this rule, by the gap update() returns.
         airborne=function(gap) return not gap or gap>=p.clearance+240 end,
         control=lean.control,
         -- The hull's fastest turn, in degrees per second, and what steers it by the view (nil: A and D do).
         turn=steer and steer.rate or drive and drive.turn or p.turn,wheel=steer and steer.wheel,maxSpeed=p.boost+1800,clearance=p.clearance,
         -- How far the driver may look down and up (nil: the view stays level).
         view=viewOf(role,rules,rows),
         -- vehicle-turret-turns: this role's seat limits and rates (seat 'driver' or 'gunner:<n>'), or nil.
         turns=function(seat) return turns(role,seat,rows,rules) end,
         -- vehicle-turret-pitch-base: a seat's pitch within low..high on this hull (TA's LimitViewRotation).
         turretPitch=turretPitch,
         -- The steepest face a driven hull takes as ground (normal Z), and why it is .65 when a lobby value was unusable.
         steepest=steepest,steepestProblem=steepestProblem,
         -- What the last look found under the hull: {z,slope,cross,hits,normal,grade}, or nil.
         below=function() return ground end}
end
