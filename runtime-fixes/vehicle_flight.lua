-- TA-VEH flight (#1037). Shared by the host and the Starter; identical in both repositories.
-- FIX(vehicle-full-flight) #1037: a flyer with the original game's own physics, for a match that sets vehicle handling
-- to 'full'. Anything else, or a host without the setting, keeps the drive in vehicle_controls.lua ('simple').
-- The numbers are TA's Shrike (Parting Gifts 2016, TribesGame.u), in its units: 1 unit is 1.92 cm. The law is
-- TribesAscend.exe's (0xdee9d0 forces and turning, 0xd48820 gravity, 0xd48b70 drag, 0x9d8ac0 cap, 0xd9b3c0 bank):
--   thrust    along the nose. Against the way it flies opposing_thrust pushes instead; S is a throttle of only
--             reverse_throttle there
--   drag      times the velocity, always
--   nose_pull with W only: this times the speed along the nose, against the part of the velocity across the nose
--   gravity   times gravity_thrust with W, gravity_idle without, gravity_empty with nobody in it
--   ground    straight below: no gravity within float_height (but an empty hull keeps its own), push up within
--             push_height
--   boost     throttle, air_speed and max_speed times boost_multiplier, while the energy lasts. Without W or S it lifts
--             the hull with rise_thrust
--   cap       max_speed is a hard limit in every step, times dive_multiplier while the nose is below level
--   turning   how far the view moved in one tick, at most turn_limit, against turn_damping times the spin; its inertia
--             says how soon a turn rate is reached
-- Two differences are deliberate (approved Dec 24, docs/GAME_PRESETS.md), each a setting of its own:
--   cap_reset             TA sets a hull above its cap back to air_speed, so its top speed pulses. 0 holds it at the cap
--   turn_rate_reference   TA counts the view's movement per tick, so a faster game turns less. Every driver gets the
--                         turn of this many ticks a second; 0 is TA's own
-- One more has no setting: TA's nose_pull overshoots by one tick and trembles, ours stops at zero. The path is the same.
-- vehicle_rules replaces any number, as <role>_<name>.
-- Depends on: env.vehicle_rules holding the same values on the host and the Starter; vehicle_driver.lua sending the nose
-- as the control rotation and signal() as its roll; the host's own files taking their numbers from here.
local M={}
local full={
 scout_flier={mass=13.82,thrust=450,reverse_thrust=90,opposing_thrust=500,reverse_throttle=.1,drag=.1,nose_pull=.4,
              gravity=1040,gravity_thrust=.7,gravity_idle=.3,gravity_empty=.2,
              float_height=500,push_height=250,push=900,
              max_speed=3000,air_speed=2500,dive_multiplier=1.2,cap_reset=0,
              boost_multiplier=1.5,energy_pool=100,boost_use=25,energy_recharge=10,boost_minimum=15,boost_fade=0,
              boost_needs_thrust=0,rise_thrust=275,
              turn_limit=405,turn_damping=.3,turn_inertia_yaw=53,turn_inertia_pitch=47,turn_rate_reference=60,
              key_turn=0,pitch_limit=80,bank=20,bank_rate=1300,empty_hover=1}
}
local UNIT=1.92 -- cm in a unit
local METRE=50  -- units in the physics engine's metre: force and damping over mass count in those
local TURN=65536/360 -- the engine's turn units in a degree
local UNHEARD=1.5 -- seconds
local BOOST=4   -- degrees of roll that say boost is on, on top of the stick's one
local function dot(a,b) return a.X*b.X+a.Y*b.Y+a.Z*b.Z end
local function size(a) return math.sqrt(dot(a,a)) end
local function clamp(x,m) return math.max(-m,math.min(m,x)) end

-- FIX(vehicle-full-drive) #1037: signal, read, held and pool serve the Grav Cycle's drive too (vehicle_hover.lua).
-- Depends on: vehicle_runtime.lua handing this file to every hover.
-- The stick and the boost travel together as the roll of the control rotation.
function M.signal(stick,on) return stick+(on and BOOST or 0) end
function M.read(roll)
 local on=roll==roll and roll>BOOST/2 and roll<BOOST*2
 return on and roll-BOOST or roll,on
end
-- FIX(vehicle-sight-probe) T3BackEndServer#1205: how finely the roll of the control rotation reaches the host, asked once per
-- ride before the look's yaw may ride on it. The host says 'sight|<id>|ask'; the Starter sends PROBE as its roll for
-- HOLD seconds instead of its stick and boost; the host reads the roll for WINDOW seconds from its ask and decides with
-- sight(): 'fine' (at least READS reads within FINE of PROBE), 'coarse' (at least READS reads on the one step of a
-- one-byte roll nearest PROBE, STEP) or 'none'. PROBE lies outside every stick (-1..1) and boost (BOOST/2..BOOST*2)
-- value and off every byte step, so a probe read is never taken for either (probe()), and 'coarse' is told apart.
-- A Starter that packs with PACK2 (below) probes PROBE2 instead: inside the same band, so an older host takes it for a
-- probe and nothing else, but off PROBE's 'fine' and both byte steps, so an older host says 'none' (and 'off') to it.
-- sight() says 'fine2' for it. A host with PACK2 says 'on' to 'fine2' only.
-- Depends on: the host asking only a Starter that confirmed its seat, and an older Starter never answering.
M.SIGHT={probe=12.37,probe2=13.37,band=2,hold=.5,window=1.5,reads=3,step=360/256,most=64}
-- FIX(vehicle-sight-pack) T3BackEndServer#1205 [MUST STAY ACTIVE]: after the host's 'on', the roll carries the stick
-- (0.1 steps), the boost and the look's yaw beside the heading (OFFSETS: 0.25 degrees up to 20, whole degrees out to
-- 105), as one of BLOCKS blocks (one stick and boost each) of CELLS cells (one offset each) in FROM..TO, a range no
-- older reader takes for a boost (read()) and the probe never reaches. A cell is WIDTH wide, with one empty cell at
-- each end of every block: a read off by up to WIDTH/2 is the same offset, one off by up to WIDTH and a half is at most
-- the next offset, and never another stick or boost. 'fine' asks for a quarter of a cell, twice what a 16-bit roll can
-- be off by.
-- Depends on: the host unpacking only after its 'on', and the Starter packing only after it; the host holding the
-- offset to the firing cone (vehicle_weapon.lua).
local PACK={from=20,to=340,steps=10,near=20,fine=.25,most=105}
PACK.sticks=2*PACK.steps+1
PACK.blocks=2*PACK.sticks
PACK.half=math.floor(PACK.near/PACK.fine+.5)+(PACK.most-PACK.near)  -- offsets on each side of zero
PACK.cells=2*PACK.half+1
PACK.block=(PACK.to-PACK.from)/PACK.blocks
PACK.width=PACK.block/(PACK.cells+2)
M.PACK=PACK
M.SIGHT.fine=PACK.width/4
local function rounded(x) return math.floor(x+.5) end
-- The offset's cell, 0 to CELLS-1, for any finite yaw; held to MOST.
local function cell(yaw)
 local a=math.min(math.abs(yaw),PACK.most)
 local k=a<=PACK.near and rounded(a/PACK.fine) or PACK.near/PACK.fine+rounded(a-PACK.near)
 return PACK.half+(yaw<0 and -k or k)
end
local function offset(c)
 local k=c-PACK.half
 local a=math.abs(k)
 local yaw=a<=PACK.near/PACK.fine and a*PACK.fine or PACK.near+(a-PACK.near/PACK.fine)
 return k<0 and -yaw or yaw
end
-- The roll for a stick (-1..1), a boost and an offset in degrees; nil when one is not a number.
function M.pack(stick,on,yaw)
 if type(stick)~='number' or stick~=stick or type(yaw)~='number' or yaw~=yaw or math.abs(yaw)==math.huge then return end
 yaw=(yaw+180)%360-180
 local block=2*math.max(0,math.min(PACK.sticks-1,rounded((stick+1)*PACK.steps)))+(on and 1 or 0)
 return PACK.from+block*PACK.block+(cell(yaw)+1.5)*PACK.width
end
-- The stick, the boost and the offset a packed roll carries; nil for a roll outside FROM..TO or not a number.
function M.unpack(roll)
 if type(roll)~='number' or roll~=roll or math.abs(roll)==math.huge then return end
 local p=roll%360-PACK.from
 if p<0 or p>=PACK.to-PACK.from then return end
 local block=math.min(PACK.blocks-1,math.floor(p/PACK.block))
 local c=math.max(0,math.min(PACK.cells-1,math.floor((p-block*PACK.block)/PACK.width)-1))
 return (block//2)/PACK.steps-1,block%2==1,offset(c)
end
-- FIX(vehicle-sight-pack-limits) T3BackEndServer#1205 [MUST STAY ACTIVE]: the player controller's view update holds the
-- roll of the control rotation within its camera manager's ViewRollMin..ViewRollMax (APlayerCameraManager::
-- LimitViewRoll, FMath::ClampAngle; -89.9 and 89.9 in this game's own constructor). PACK lies outside them for every
-- stick from -0.5 to 0.5 (and some of -0.6 and 0.6): the Grav Cycle's with the throttle let go, a Shrike's always.
-- Such a roll arrives as 89.9 or -89.9: stick -0.6, boost on, offset -48, or stick 0.6, boost off, offset 48 (GS01,
-- test .007: 9 of 12 shots aimed 48 degrees aside). PACK2 carries the same three inside the limits with ROOM to
-- spare: in SPANS, never a stick (-1..1), an older reader's boost (BOOST/2..BOOST*2), the probe band or a limit. The
-- stick goes in quarter steps (9 sticks: -1, 0 and 1 exact, as the throttle sends them), the offsets as PACK's;
-- BLOCKS blocks of BLOCK degrees with CELLS+2 cells each, so a cell is 0.026 degrees and 'fine2' a quarter of one, over
-- twice what a 16-bit roll can be off by. The Starter probes PROBE2 and packs with PACK2 only when its own limits hold
-- both (fits()). The host says 'on' only to PROBE2 and reads PACK2 only then; an older Starter (PROBE, 'fine') is told
-- 'off' and drives with its plain words, without a look. A roll PACK2 refuses is no reading at all: no look, no word
-- for boost, no new stick; plain() names the words a Starter sends before it heard 'on', read as before.
-- Depends on: the engine's ClampAngle leaving a roll within the limits as it is; the host deciding by the probe which
-- packing a Starter sends; PACK's offsets (cell(), offset()).
local LIMIT={roll=89.9,room=.5}
local PACK2={spans={{-88.5,-2.5},{16,88.5}},steps=4,block=8.6}
PACK2.sticks=2*PACK2.steps+1
PACK2.blocks=2*PACK2.sticks
PACK2.cells=PACK.cells
PACK2.width=PACK2.block/(PACK2.cells+2)
PACK2.starts={}
for _,span in ipairs(PACK2.spans) do
 for i=0,math.floor((span[2]-span[1])/PACK2.block+1e-9)-1 do
  if #PACK2.starts<PACK2.blocks then PACK2.starts[#PACK2.starts+1]=span[1]+i*PACK2.block end
 end
end
assert(#PACK2.starts==PACK2.blocks,'PACK2 does not fit its spans')
M.LIMIT,M.PACK2=LIMIT,PACK2
M.SIGHT.fine2=PACK2.width/4
function M.pack2(stick,on,yaw)
 if type(stick)~='number' or stick~=stick or type(yaw)~='number' or yaw~=yaw or math.abs(yaw)==math.huge then return end
 yaw=(yaw+180)%360-180
 local block=2*math.max(0,math.min(PACK2.sticks-1,rounded((stick+1)*PACK2.steps)))+(on and 1 or 0)
 return PACK2.starts[block+1]+(cell(yaw)+1.5)*PACK2.width
end
-- The stick, the boost and the offset a PACK2 roll carries, the roll as sent or as the engine wraps it; nil for any
-- other roll.
function M.unpack2(roll)
 if type(roll)~='number' or roll~=roll or math.abs(roll)==math.huge then return end
 local r=(roll+180)%360-180
 for i,from in ipairs(PACK2.starts) do
  if r>=from and r<from+PACK2.block then
   local block=i-1
   local c=math.max(0,math.min(PACK2.cells-1,math.floor((r-from)/PACK2.width)-1))
   return (block//2)/PACK2.steps-1,block%2==1,offset(c)
  end
 end
end
-- Whether a camera manager's ViewRollMin and ViewRollMax hold every PACK2 roll and PROBE2, with ROOM to spare, as
-- ClampAngle sees them: an arc from lo, (hi-lo)%360 long. Anything not a number holds nothing.
function M.fits(lo,hi)
 local function number(x) return type(x)=='number' and x==x and math.abs(x)<math.huge end
 if not (number(lo) and number(hi)) then return false end
 local arc=(hi-lo)%360
 local function at(x) return (x-lo)%360 end
 local function inside(x) return at(x)>=LIMIT.room and at(x)<=arc-LIMIT.room end
 for _,span in ipairs(PACK2.spans) do
  if not (inside(span[1]) and inside(span[2]) and at(span[1])<=at(span[2])) then return false end
 end
 return inside(M.SIGHT.probe2)
end
-- FIX(vehicle-cycle-lean) T3FrontEndClient#1119 [MUST STAY ACTIVE]: a throttle has three positions.
-- Only on a ride that agreed to lean, use the other six positions for the two key directions.
-- Depends on: PACK2 keeping nine quarter steps and its existing limits, boost, yaw and plain words.
-- The three ordinary throttle positions still mean no lean, including while awaiting the answer.
M.SIGHT.probeLean=12.87
local leans={[-1]={[-1]=-.75,[1]=-.5},[0]={[-1]=-.25,[1]=.25},[1]={[-1]=.5,[1]=.75}}
function M.leanStick(stick,side)
 return leans[stick] and leans[stick][side] or stick
end
function M.splitLean(stick)
 if leans[stick] then return stick,0 end
 local throttle=stick<=-.5 and -1 or stick>=.5 and 1 or 0
 return throttle,stick==leans[throttle][-1] and -1 or 1
end
function M.fitsLean(lo,hi)
 if not M.fits(lo,hi) then return false end
 local at=(M.SIGHT.probeLean-lo)%360
 return at>=LIMIT.room and at<=(hi-lo)%360-LIMIT.room
end
function M.probedLean(reads)
 local s=M.SIGHT
 if #reads<s.reads then return false end
 for _,r in ipairs(reads) do
  if not (math.abs((r-s.probeLean+180)%360-180)<=s.fine2) then return false end
 end
 return true
end
-- FIX(vehicle-turret-pack) T3BackEndServer#944 [MUST STAY ACTIVE]: a seat with a turret (vehicle_hover.lua
-- view.turret) has no stick, and its look goes all the way round, past PACK2's 105 degrees. After the host's 'on' to
-- PROBE3, its roll carries the boost and the look's yaw beside the heading, -180 to 180 in STEP steps: BLOCKS blocks
-- (boost off, boost on) at STARTS, inside PACK2's spans, so the view-roll limits leave them as they are, never a
-- stick, an older reader's boost, the probe band or a limit. A block has CELLS+2 cells of WIDTH (0.05 degrees), one
-- empty at each end, and 'fine3' asks for a quarter of one: over twice what a 16-bit roll can be off by. PROBE3 lies
-- in the probe band (an older host takes it for a probe and nothing else), off PROBE's 'fine', PROBE2's 'fine2' and
-- every byte step, so an older host says 'none' (and 'off') to it, and that Starter drives with its plain words.
-- unpack3() gives a finite yaw within -180..180 or nothing: no roll outside a block, nor one that isn't a number,
-- is ever a look.
-- Depends on: the host saying 'on' to 'fine3' only for a turret seat and unpacking PACK3 only then; the Starter
-- probing PROBE3 only when fits3() holds and packing PACK3 only after that 'on'.
local PACK3={starts={-86,16.25},block=72,step=.25}
PACK3.half=math.floor(180/PACK3.step+.5)
PACK3.cells=2*PACK3.half+1
PACK3.width=PACK3.block/(PACK3.cells+2)
M.PACK3=PACK3
M.SIGHT.probe3=11.37
M.SIGHT.fine3=PACK3.width/4
function M.pack3(on,yaw)
 if type(yaw)~='number' or yaw~=yaw or math.abs(yaw)==math.huge then return end
 local k=math.max(-PACK3.half,math.min(PACK3.half,rounded(((yaw+180)%360-180)/PACK3.step)))
 return PACK3.starts[on and 2 or 1]+(k+PACK3.half+1.5)*PACK3.width
end
-- The boost and the look's yaw a PACK3 roll carries, the roll as sent or as the engine wraps it; nil for any other.
function M.unpack3(roll)
 if type(roll)~='number' or roll~=roll or math.abs(roll)==math.huge then return end
 local r=(roll+180)%360-180
 for i,from in ipairs(PACK3.starts) do
  if r>=from and r<from+PACK3.block then
   local c=math.max(0,math.min(PACK3.cells-1,math.floor((r-from)/PACK3.width)-1))
   return i==2,(c-PACK3.half)*PACK3.step
  end
 end
end
-- Whether the limits hold every PACK3 roll and PROBE3, as fits() asks for PACK2 (PACK3's blocks lie in its spans).
function M.fits3(lo,hi)
 if not M.fits(lo,hi) then return false end
 local arc=(hi-lo)%360
 local function inside(x) local a=(x-lo)%360 return a>=LIMIT.room and a<=arc-LIMIT.room end
 return inside(M.SIGHT.probe3)
end
-- Whether a roll is one a Starter sends before it heard 'on': a stick (-1..1), a stick with the boost (read()) or the
-- probe. Never one at a view-roll limit, nor any packed one.
function M.plain(roll)
 if type(roll)~='number' or roll~=roll or math.abs(roll)==math.huge then return false end
 local r=(roll+180)%360-180
 return math.abs(r)<=1 or select(2,M.read(r)) or M.probe(r)
end
-- Whether a roll is the probe, read finely or coarsely: never a stick or a boost.
function M.probe(roll)
 if type(roll)~='number' or roll~=roll then return false end
 return math.abs((roll+180)%360-180-M.SIGHT.probe)<=M.SIGHT.band
end
function M.sight(reads)
 local S=M.SIGHT
 local fine,fine2,fine3,coarse=0,0,0,0
 local snap=math.floor(S.probe/S.step+.5)*S.step
 local snap2=math.floor(S.probe2/S.step+.5)*S.step
 local snap3=math.floor(S.probe3/S.step+.5)*S.step
 for _,r in ipairs(type(reads)=='table' and reads or {}) do
  if type(r)=='number' and r==r then
   r=(r+180)%360-180
   if math.abs(r-S.probe)<=S.fine then fine=fine+1
   -- vehicle-sight-pack-limits: PROBE2, from a Starter that packs with PACK2.
   elseif math.abs(r-S.probe2)<=S.fine2 then fine2=fine2+1
   -- vehicle-turret-pack: PROBE3, from a Starter that packs a turret seat's look with PACK3.
   elseif math.abs(r-S.probe3)<=S.fine3 then fine3=fine3+1
   elseif math.abs(r-snap)<=S.step/64 or math.abs(r-snap2)<=S.step/64 or math.abs(r-snap3)<=S.step/64 then
    coarse=coarse+1
   end
  end
 end
 return fine3>=S.reads and 'fine3' or fine2>=S.reads and 'fine2' or fine>=S.reads and 'fine'
        or coarse>=S.reads and 'coarse' or 'none'
end
-- The last word on a frame's acceleration: what is above the cap (most) is gone at once, down to `to` if that is less.
function M.held(a,v,dt,most,to)
 local x,y,z=v.X+a.X*dt,v.Y+a.Y*dt,v.Z+a.Z*dt
 local speed=math.sqrt(x^2+y^2+z^2)
 if speed<=most then return a end
 local k=(to or most)/speed
 return {X=(x*k-v.X)/dt,Y=(y*k-v.Y)/dt,Z=(z*k-v.Z)/dt}
end
-- One vehicle's energy, as the Starter counts it. The host has its own count and sends it (told()), as TA's
-- SyncClientCurrentPowerPool does.
function M.pool(n) return function()
  local E={energy=n.energy_pool,on=false,m=1}
  local minimum=n.energy_pool*n.boost_minimum/100
  local off,held,refused=nil,false,false
  local time,since=0,nil -- since: boost is on from here, and the host hasn't said that it sees it
  local past,turns={},{}
  -- What is left of the boost's higher limits, this long after it ended.
  local function rest(seconds)
   if E.on then return 1 end
   return off and seconds<n.boost_fade and 1-seconds/n.boost_fade or 0
  end
  local function count(part,seconds)
   E.energy=math.min(n.energy_pool,E.energy+(part>0 and -n.boost_use*part or n.energy_recharge)*seconds)
  end
  local function turn(on,now)
   if E.on and not on then off=now end
   if E.on~=on then turns[#turns+1]={on=on,time=now,energy=E.energy};since=on and now or nil end
   E.on=on
  end
  -- key: the boost key is down. forward: the throttle is. A press with too little energy starts nothing until the key
  -- is let go; boost that ran out starts again by itself. Boost the host has said nothing about for UNHEARD seconds
  -- ends too, until the next press: the host holds the hull to the limits without it.
  function E.step(key,forward,now,dt)
   time=now
   if since and now-since>UNHEARD then refused,E.unheard=true,true;turn(false,now) end
   if not key then refused=false
   elseif not held then refused=not E.on and E.energy<minimum end
   held=key
   local want=key and forward and not refused
   if E.on and not want then turn(false,now)
   elseif want and not E.on and E.known and E.energy>=minimum then turn(true,now) end
   count(E.on and 1 or rest(now-(off or now)),dt)
   if E.on and E.energy<=0 then E.energy=0;turn(false,now) end
   E.m=1+(n.boost_multiplier-1)*rest(now-(off or now))
   past[#past+1]={time=now,energy=E.energy}
   while past[1] and now-past[1].time>1.5 do table.remove(past,1) end
   while turns[1] and now-turns[1].time>1.5 do table.remove(turns,1) end
   return E.on,E.m
  end
  -- The host's count is as old as the connection is slow. on: it has just seen boost start (true) or end (false), and
  -- that is compared with this count at the same moment. 'still': it goes on seeing it. 'no': it was told of boost but
  -- its count has too little to start one, so boost ends here and its count is taken over. Otherwise only what no count
  -- of the last moments explains is taken over.
  function E.told(energy,on)
   if on==true or on=='still' then since=nil end
   if on=='no' then
    turn(false,time)
    E.energy,E.known=math.min(n.energy_pool,energy),true
    past,turns={},{}
    return
   end
   if type(on)=='boolean' and E.known then
    local best
    for i,t in ipairs(turns) do
     if t.on==on and (not best or math.abs(energy-t.energy)<math.abs(energy-turns[best].energy)) then best=i end
    end
    if best then
     local by=energy-turns[best].energy
     for _=1,best do table.remove(turns,1) end
     for _,list in ipairs({turns,past}) do for _,p in ipairs(list) do p.energy=p.energy+by end end
     E.energy=math.min(n.energy_pool,E.energy+by)
    end
    return
   end
   local low,high=math.huge,-math.huge
   for _,p in ipairs(past) do low,high=math.min(low,p.energy),math.max(high,p.energy) end
   -- FIX(vehicle-boost-absolute-receipt) T3BackEndServer#1221 T3FrontEndClient#1166: 1+(.1-1) falls below .1.
   -- Depends on: only first or history-free readings being absolute. Keep matching history and later costs.
   local absolute=not E.known or #past==0
   local by=absolute and energy-E.energy or energy<low-1 and energy-low or energy>high+1 and energy-high or 0
   E.known=true
   if by==0 then return end
   -- Below nothing too: then it waits longer, as the host does.
   E.energy=math.min(n.energy_pool,absolute and energy or E.energy+by)
   past={}
  end
  return E
end end

-- The unit vector of a nose: heading and pitch in degrees.
function M.nose(heading,pitch)
 local y,p=math.rad(heading),math.rad(pitch)
 return {X=math.cos(y)*math.cos(p),Y=math.sin(y)*math.cos(p),Z=math.sin(p)}
end
-- Turns a nose {heading,pitch} toward the claimed one, the shortest way, by at most `most` degrees about each of the
-- hull's two axes. Returns the degrees it turned, and how many of them were about the busier axis.
function M.follow(at,heading,pitch,most)
 local a,b=M.nose(at.heading,at.pitch),M.nose(heading,pitch)
 local angle=math.deg(math.acos(clamp(dot(a,b),1)))
 local h=math.rad(at.heading)
 local right=math.abs(b.Y*math.cos(h)-b.X*math.sin(h))
 local side=math.sin(math.rad(angle))
 local up=math.sqrt(math.max(0,side^2-right^2))
 local share=side>1e-6 and math.max(right,up)/side or 1
 if angle*share<=most or angle<1e-3 then at.heading,at.pitch=heading,pitch;return angle,angle*share end
 most=most/share
 if side<1e-6 then at.heading=at.heading+most;return most,most end -- straight back: any way is the shortest
 local i,j=math.sin(math.rad(angle-most))/side,math.sin(math.rad(most))/side
 local c={X=a.X*i+b.X*j,Y=a.Y*i+b.Y*j,Z=a.Z*i+b.Z*j}
 at.heading,at.pitch=math.deg(math.atan(c.Y,c.X)),math.deg(math.asin(clamp(c.Z,1)))
 return most,most*share
end

-- The flight of one role, or nothing when this match or this role has none.
function M.of(role,rules)
 local base=full[role]
 if not base or not rules or rules.handling~='full' then return end
 local n={}
 for k,v in pairs(base) do n[k]=tonumber(rules[role..'_'..k]) or v end
 local k=METRE/n.mass   -- per second, for each unit of drag
 local F={numbers=n,top=n.max_speed*UNIT,float=n.float_height*UNIT,near=n.push_height*UNIT,
          fall=n.gravity*UNIT,push=n.push*k*UNIT,
          empties=n.empty_hover~=0,
          rate=math.deg(n.turn_limit/(1000*n.turn_damping)), -- degrees per second, about each of its two axes
          signal=M.signal,read=M.read,pool=M.pool(n)}
 -- What boost needs besides its key.
 function F.may(thrust) return n.boost_needs_thrust==0 or thrust>0 end
 -- The acceleration at the velocity v with the nose f (a unit vector). thrust: 1 W, -1 S, 0 neither. above: cm of air
 -- straight below the hull, nil for none in reach. empty: nobody is in it. dt: the frame, so that nose_pull stops at
 -- zero; without it the pull is whole.
 function F.force(v,f,thrust,boost,above,empty,dt)
  local along=dot(v,f)
  local gas=thrust>0 and (boost and n.boost_multiplier or 1) or thrust<0 and -n.reverse_throttle or 0
  local push=along*gas<0 and n.opposing_thrust*gas or gas>0 and n.thrust*gas or gas<0 and -n.reverse_thrust or 0
  local p,d=push*k*UNIT,n.drag*k
  local x,y,z=f.X*p-v.X*d,f.Y*p-v.Y*d,f.Z*p-v.Z*d
  if gas>0 and along>0 then
   local a,b,c=v.X-along*f.X,v.Y-along*f.Y,v.Z-along*f.Z
   local across=math.sqrt(a^2+b^2+c^2)
   if across>1e-3 then
    local pull=n.nose_pull*k*along
    if dt and dt>0 then pull=math.min(pull,across/dt) end
    x,y,z=x-a/across*pull,y-b/across*pull,z-c/across*pull
   end
  end
  local weight=empty and n.gravity_empty or gas>0 and n.gravity_thrust or n.gravity_idle
  if above and above<=F.float then
   if not empty then weight=0 end
   if above<F.near then z=z+F.push end
  end
  if boost and thrust==0 and not empty then z=z+n.rise_thrust*k*UNIT end
  return {X=x,Y=y,Z=z-weight*F.fall}
 end
 -- m: what boost does to the limits now, 1 without. down: the nose is below level.
 function F.cap(m,down) return F.top*m*(down and n.dive_multiplier or 1) end
 -- What the cap leaves of a hull that is above it.
 function F.after(m,down) return n.cap_reset~=0 and math.min(n.air_speed*UNIT*m,F.cap(m,down)) or F.cap(m,down) end
 function F.hold(a,v,dt,m,down) return M.held(a,v,dt,F.cap(m or 1,down),F.after(m or 1,down)) end
 -- The bank at this turn about the hull's own axis, in degrees per second.
 function F.lean(turn) return clamp(math.rad(turn)*1000/n.bank_rate,1)*n.bank end
 -- One driver's nose. right, up: how far the view moved in this frame, in degrees. key: 1 for D, -1 for A.
 function F.pilot(heading,pitch)
  local P={heading=heading,pitch=pitch or 0,bank=0}
  local yaw,nose=0,0 -- radians per second, about the hull's own axes
  local function spin(now,moved,inertia,dt)
   local ticks=n.turn_rate_reference>0 and n.turn_rate_reference*dt or 1
   local most=1000*n.turn_damping
   local want=clamp(moved*TURN/ticks,n.turn_limit)/most
   return want+(now-want)*math.exp(-dt*most/inertia)
  end
  function P.step(right,up,key,dt)
   if dt<=0 then return end
   if n.key_turn~=0 and key~=0 then right=key*1e6 end
   yaw,nose=spin(yaw,right,n.turn_inertia_yaw,dt),spin(nose,up,n.turn_inertia_pitch,dt)
   P.pitch=P.pitch+math.deg(nose)*dt
   if math.abs(P.pitch)>n.pitch_limit then P.pitch,nose=clamp(P.pitch,n.pitch_limit),0 end
   P.heading=(P.heading+math.deg(yaw)*dt/math.cos(math.rad(P.pitch))+180)%360-180
   P.bank=F.lean(math.deg(yaw))
  end
  -- There was no room for the turn: the hull keeps this heading. It can still raise or lower its nose.
  function P.keep(heading) P.heading,P.bank,yaw=heading,0,0 end
  return P
 end
 return F
end
return M
