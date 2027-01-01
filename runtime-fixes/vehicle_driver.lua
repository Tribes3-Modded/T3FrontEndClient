-- TA-VEH driver (#879 backend, #258 Starter). Only for opted-in paired matches.
-- The caller owns focus, station bindings, probes and any request to leave a seat.
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env,world,view,floor,sweep,crowd,evict)
 local valid=env.valid
 local session,closed,unheard
 local SEAT_DEG=1.5 -- vehicle-seat-heading: above the replicated rotation's step, 360/256 degrees
 local SEAT_SLACK=.15 -- vehicle-seat-heading: seconds for frames that don't line up (the host's speed check's JITTER)
 local seen -- vehicle-seat-heading: {key=<pawn address>, at=<time>} when this controller was first seen in its pawn
 local told={} -- the host's last word on each vehicle's boost energy
 -- FIX(vehicle-sight-probe) T3BackEndServer#1205: the host's sight words for each ride: 'ask' starts the probe (HOLD seconds
 -- of the probe roll PROBE2, stick and boost released), 'on' or 'off' is its answer; after 'on' the roll is packed
 -- (below).
 -- Depends on: vehicle_flight.lua's SIGHT; vehicle_client.lua handing on only sight|<id>|ask, on or off for its ride.
 local sights={}
 -- FIX(vehicle-sight-probe-held-keys) T3BackEndServer#1205: when a probe ends with fewer frames than the host needs to
 -- read it (SIGHT.reads), once per ask: VEHICLE_SIGHT_PROBE|<vehicle>|<frames>. A full probe logs nothing.
 -- Depends on: vehicle_flight.lua's SIGHT.reads, the host's count of reads for 'fine2'.
 local function starved(id,w)
  w.told=true
  local need=env.flight and env.flight.SIGHT and env.flight.SIGHT.reads or 0
  -- FIX(test-logging-channel) T3BackEndServer#1512: a Starter on the test channel only.
  -- Depends on: client.lua passing testLogging on as env.test_logging.
  if env.test_logging==true and (w.frames or 0)<need then env.report('VEHICLE_SIGHT_PROBE|'..id..'|'..(w.frames or 0)) end
 end
 -- FIX(vehicle-sight-pack-limits) T3BackEndServer#1205 [MUST STAY ACTIVE]: the engine's view update holds the roll
 -- within the camera manager's ViewRollMin..ViewRollMax; most of PACK lies outside and arrived at the host as 89.9 (a
 -- look 48 degrees aside). At an ask this Starter reads its own limits: when they hold all of PACK2 and PROBE2
 -- (vehicle_flight.lua fits()), it probes PROBE2 and, after the host's 'on', packs with PACK2; an older host says 'off'
 -- to PROBE2. When they don't, or can't be read, it sends no probe at all (the host says 'none' and 'off': no look,
 -- never a wrong one) and logs VEHICLE_SIGHT_LIMIT|<min>|<max> once per match. It never sends PACK.
 -- Depends on: vehicle_flight.lua's fits(), SIGHT.probe2 and pack2(); the host reading PACK2 only after 'fine2'.
 local limitSaid
 -- FIX(vehicle-turret-look) T3BackEndServer#944 [MUST STAY ACTIVE]: a seat with a turret (vehicle_hover.lua
 -- view.turret) reads the mouse for its look and never for the hull: A and D turn the hull, the mouse looks all the way
 -- round it (s.turretYaw, beside the heading) and up and down within the view's limits (s.lookPitch). The camera goes
 -- with the look (vehicle_view.lua look()); the pitch goes as the control rotation's pitch and the yaw in PACK3
 -- (vehicle_flight.lua) after the host's 'on' to PROBE3, while the control rotation's yaw stays the heading. Without
-- that 'on' the look's yaw stays 0: the camera looks along the heading, where the host aims. The host
 -- turns the turret toward the look at its own rate. When this Starter can't read a turret seat's mouse it says so once
 -- per match: VEHICLE_AIM_UNREAD|<vehicle>|<role>|driver. Nothing is logged when the look is read.
 -- Depends on: vehicle_controls.lua's step() taking no dx for a hover's heading without a wheel, and degrees(); the host
 -- unpacking PACK3 only after its 'on' to 'fine3' for a turret seat; fits3() at the ask.
 local aimUnread
 local function rollLimits(pc)
  local ok,lo,hi=pcall(function()
   local m=pc.PlayerCameraManager
   if not valid(m) then return end
   return m.ViewRollMin,m.ViewRollMax
  end)
  if ok then return lo,hi end
 end
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(a) return valid(a) and same(a:GetWorld(),world) end
 local function finite(n) return type(n)=='number' and math.abs(n)<math.huge end
 -- FIX(vehicle-turn-adopt) T3BackEndServer#1285: the host's heading for the ride this player drives (turn|<vehicle>|
 -- <hundredths of a degree>, vehicle_client.lua) is taken at the next frame of that same ride, so the vehicle and the
 -- view stay together; the drive goes on from there. Nothing else sets it: no look, flick or frame rate. A host that
 -- sends no turn| leaves the drive as it was.
 -- Depends on: vehicle_client.lua handing on only turn|<id>|<n> for this driver's own ride, through view.turn, which
 -- this drive sets on the view it is given (vehicle_station.lua makes one drive per view); start() making a new session
 -- for every ride, so a word never reaches another one.
 local turned
 local function turn(id,yaw)
  local s=session
  if type(id)~='number' or not finite(yaw) or math.abs(yaw)>180 or not s or s.id~=id then return end
  turned={s=s,yaw=yaw}
 end
 -- FIX(vehicle-held-prediction) #1044: where the host holds the hull at a player (no room to put them aside and no
 -- crush that kills), the driver stops there too, instead of driving in and being put back. The rules are the host's
 -- own (vehicle_hold.lua); what the Starter can't judge is guessed to hold, and so is a crush near the edge.
 -- Depends on: vehicle_station.lua handing the ground's crowd and evict; the host sending its crush numbers in every
 -- vehicle match (gameplay_settings 'always'); vehicle_hold.lua pinned identical in host and Starter. Without the
 -- file, or without crowd and evict, the driver drives as before.
 local hold,holdUnknown
 if crowd and evict then
  local ok,rules=pcall(function() return assert(loadfile(env.directory..'vehicle_hold.lua'))()(env) end)
  if ok then hold=rules else env.report('VEHICLE_HOLD_UNAVAILABLE|'..tostring(rules):sub(1,120)) end
 end
 -- The driver's own body and the crew ride with the vehicle (the host turns their collision off; the Starter may not
 -- see that), so a body of the pilot's or one attached to the vehicle never holds it. Unreadable: never holds either.
 local function aboard(s,body,car)
  local ok,yes=pcall(function()
   if same(body.PlayerState,s.ps) then return true end
   local c=body.RootComponent
   for _=1,8 do
    c=c:GetAttachParent()
    if not valid(c) then return false end
    local o=c:GetOwner()
    if same(o,car) or same(o,s.actor) then return true end
   end
   return true
  end)
  return not ok or yes
 end
 -- The ways into the bodies that hold the hull along nextV this frame, or nil when none does.
 local function holding(s,pawn,boxes,nextV,frame)
  local n=math.sqrt(nextV.X^2+nextV.Y^2+nextV.Z^2)
  if not (n>0 and finite(n)) then return end
  local k=frame+3/n  -- this frame's move and a 3 cm skin, seen from where it ends
  local bodies=crowd(pawn,boxes,{X=-nextV.X*k,Y=-nextV.Y*k,Z=-nextV.Z*k})
  if not bodies then return end
  local into,ways,taken
  for _,body in ipairs(bodies) do
   if not aboard(s,body,pawn) and hold.eligible(pawn,body,nil,here) then
    taken=taken or {}
    local spot=evict(pawn,body,boxes,taken)
    if spot==nil and not holdUnknown then holdUnknown=true;env.report('VEHICLE_HOLD_UNKNOWN|'..s.id) end
    if type(spot)=='table' then taken[#taken+1]=spot end
    local ok,victim=pcall(body.GetTeamId,body)
    if not ok or victim==nil then victim=s.team end  -- as the host: an unreadable team is the driver's
    if hold.holds(body,spot,nextV,hold.share(s.team,victim,'player','crush'),hold.guess_margin) then
     into=into or hold.sides(pawn,boxes)
     ways=ways or {}
     for _,w in ipairs((into(body))) do ways[#ways+1]=w end
    end
   end
  end
  return ways
 end
 local function pilot(pc,pawn)
  if not (here(pc) and pc:IsLocalPlayerController()==true and pc:HasAuthority()==false
      and here(pawn) and pawn:HasAuthority()==false and same(pc.Pawn,pawn) and same(pawn.Controller,pc)
      and same(pc.PlayerState,pawn.PlayerState)) then return false end
  -- AcknowledgedPawn is unavailable on some builds. Never drive a different acknowledged pawn.
  local ok,ack=pcall(function()return pc.AcknowledgedPawn end)
  return not ok or ack==nil or same(ack,pawn)
 end
 local function current(pc)
  if env.host or not valid(pc) then return end
  local pawn=pc.Pawn
  if not pilot(pc,pawn) then return end
  local row,component=view.lookup(pawn)
  if not (row and same(row.pawn,pawn) and here(row.actor) and same(component,row.actor.RootComponent)
      and (row.team==1 or row.team==2) and row.team==pc.PlayerState.r_TeamId
      and row.id and row.hull and valid(row.hull.body) and #row.hull.boxes>0
      and valid(pawn.CharacterMovement) and pawn.CharacterMovement.MovementMode==5) then return end
  return row
 end
 -- FIX(vehicle-attitude) T3BackEndServer#1037: the stick that tilts a hover (-1 nose down, 1 nose up) goes to the host
 -- as the roll of the control rotation, one degree at most. The player's own view never keeps it.
 -- Depends on: vehicle_pose.lua on the host reading it there; vehicle_hover.lua's control, airborne() and keep().
 local function settle(s)
  if s.sent==0 or not valid(s.pc) then return end
  local r=s.pc:GetControlRotation()
  s.pc:SetControlRotation({Pitch=r.Pitch,Yaw=r.Yaw,Roll=0})
  s.sent=0
 end
 local function release()
  local s=session
  session=nil
  if s then settle(s) end
 end
 -- vehicle-seat-heading-replicated: the hull's rotation the host last replicated to this Starter, or nil.
 -- The engine sends ReplicatedMovement to simulated proxies only, so a hull first seen here once already this player's
 -- (not relevant here before seating: a far pad, beyond the cull distance) keeps the default, {0,0,0} at the world's
 -- origin. It counts as received only when its Location lies within SEAT_FAR of the hull's own: the hull stands where
 -- the host last sent it (held while being seated, no drive yet), and 3 m is far above the replicated location's
 -- rounding (1 cm at most) and an empty hull's drift between two updates, and far below any hull's distance from the
 -- origin that a default would show. One never received is ordinary (a seat taken from far away): the ride keeps the
 -- hull's own and says so once a match, as no fault (VEHICLE_SEAT_HEADING|<vehicle>|own_yaw). One that can't be read
 -- is a fault, named once a match (VEHICLE_SEAT_HEADING_FAULT|<vehicle>), and the ride keeps the hull's own too.
 local SEAT_FAR=300
 local headingFault,headingOwn
 local function replicated(pawn,id)
  local ok,yaw,far=pcall(function()
   local m=pawn.ReplicatedMovement
   local at,here=m.Location,pawn:K2_GetActorLocation()
   local d=math.sqrt((at.X-here.X)^2+(at.Y-here.Y)^2+(at.Z-here.Z)^2)
   assert(finite(d),'replicated_location_unreadable')
   if d>SEAT_FAR then return nil,true end
   return m.Rotation.Yaw
  end)
  if ok and far then
   -- test-logging-channel (T3BackEndServer#1512): the ordinary case is said by a test-channel Starter only.
   if env.test_logging==true and not headingOwn then headingOwn=true;env.report('VEHICLE_SEAT_HEADING|'..tostring(id)..'|own_yaw') end
   return
  end
  if ok and finite(yaw) then return (yaw+180)%360-180 end
  if not headingFault then headingFault=true;env.report('VEHICLE_SEAT_HEADING_FAULT|'..tostring(id)) end
 end
 local function start(pc,row,now)
  env.signature('/Script/Engine.Controller:SetControlRotation',{{'NewRotation','StructProperty',0}})
  env.signature('/Script/Engine.Controller:GetControlRotation',{{'ReturnValue','StructProperty',0}})
  env.signature('/Script/Engine.Pawn:AddMovementInput',{{'WorldDirection','StructProperty',0},
      {'ScaleValue','FloatProperty',24},{'bForce','BoolProperty',28}})
  -- FIX(vehicle-own-mouse) T3BackEndServer#1157: the mouse moves the view by the player's own look on foot.
  -- Depends on: env.look from vehicle_client.lua; without it the controls keep their fixed degrees per count.
  -- FIX(vehicle-key) T3FrontEndClient#859: the player's key leaves. Depends on: env.vehicle_key (lua/client.lua).
  local read,step,mouse,accelerate,degrees=env.controlsFactory(pc,env.motion,env.look and env.look.scale,env.vehicle_key)
  local hover,flight
  if row.role~='scout_flier' then
   hover=env.hoverFactory(row.role,floor,env.rows.cm_per_unit)
  else
   -- FIX(vehicle-full-flight) T3BackEndServer#1037: nothing with the simple handling.
   -- Depends on: vehicle_flight.lua, and the host flying by the same settings.
   flight=env.flightFactory and env.flightFactory(row.role) or nil
  end
  local yaw=row.pawn:K2_GetActorRotation().Yaw
  -- FIX(vehicle-seat-heading) T3BackEndServer#1279 [MUST STAY ACTIVE]: the ride starts at the heading the host gave the
  -- hull before this player sat in it (vehicle_station.lua's row.heading, taken once), never at the view this Starter
  -- had on foot. The host turns this view to the hull when it seats the player (vehicle_seat.lua face()). A hull the
  -- player's own mouse turned while being seated is kept where it is if the vehicle could have turned that far since
  -- this controller was first seen in it (its turn rate times the time since, plus SEAT_SLACK; SEAT_DEG at least; the
  -- simple drive's rate is env.motion.simpleTurn): the host takes the same turn (vehicle_host.lua seatLook()). One
  -- turned further (a view from on foot, or a flick faster than the vehicle turns) is turned back by the drive's first
  -- step through the turn's own sweep (tick()), as any turn: a turn without room keeps where the hull is. From there
  -- the drive turns no faster than that rate, so every look it sends is within the host's room and the host's hold
  -- ends at the first of them. No line here: this side never holds, so nothing it sees is odd; the host names an odd
  -- hold (VEHICLE_SEAT_HELD). A ride that starts again later finds no heading and keeps the hull's own.
  -- Depends on: vehicle_station.lua writing row.heading only while no controller here holds the hull; tick() noting
  -- when this controller was first seen in its pawn (seen); the replicated rotation's precision (360/256 degrees at
  -- worst) staying under SEAT_DEG; the host allowing at least this turn (its time since seating is longer); each drive
  -- turning no faster than the rate read here (vehicle_controls.lua step(), vehicle_hover.lua, vehicle_flight.lua).
  local before=row.heading
  row.heading=nil
  -- FIX(vehicle-seat-heading-replicated) T3BackEndServer#1279 [MUST STAY ACTIVE]: when the scan left no heading (the
  -- hull was not a bound row while it stood empty, as on getting back on with a stale row), the first start after
  -- seating takes the hull's rotation the host last replicated here instead (replicated()). The hull's own yaw
  -- follows this controller's, so it is the view on foot, not the hull's heading (test .003, Katabatic: 136 degrees
  -- off). A ride that starts again in the same seat keeps the hull's own: it is the driven heading by then.
  -- Depends on: AActor.ReplicatedMovement holding the last rotation and location the host sent while the hull was a
  -- simulated proxy here (it is not sent to the controlling Starter, nor written on it; never sent, it stays {0,0,0});
  -- the hull standing within SEAT_FAR of that location at the first start; tick() noting this seat (seen).
  local key=row.pawn:GetAddress()
  local first=seen and seen.key==key and not seen.started
  if type(before)~='number' and first then before=replicated(row.pawn,row.id) end
  if type(before)=='number' then
   local rate=flight and flight.rate or hover and hover.turn or env.motion.simpleTurn
   local since=seen and seen.key==row.pawn:GetAddress() and math.max(0,now-seen.at) or 0
   local room=math.max(SEAT_DEG,(finite(rate) and rate or 0)*(since+SEAT_SLACK))
   if math.abs((yaw-before+180)%360-180)>room then yaw=before end
  end
  local drive=flight or hover and hover.drive
  local s={pc=pc,ps=pc.PlayerState,pawn=row.pawn,actor=row.actor,id=row.id,body=row.hull.body,
          wheel=hover and hover.wheel and hover.wheel(yaw),fuel=drive and drive.pool(),drive=drive,flight=flight,pilot=flight and flight.pilot(yaw,0),role=row.role,team=row.team,mouse=mouse,degrees=degrees,accelerate=accelerate,read=read,step=step,hover=hover,last=now,stick=0,sent=0,
          yaw=yaw}
  -- vehicle-seat-heading-replicated: this seat's first start is spent only once it has returned, so a start that
  -- fails on the way and is tried again on a later tick still takes the replicated heading.
  if first then seen.started=true end
  return s
 end
 local function matches(s,pc,row)
  return s and row and s.id==row.id and s.role==row.role and s.team==row.team
     and same(s.pc,pc) and same(s.ps,pc.PlayerState) and same(s.pawn,row.pawn)
     and same(s.actor,row.actor) and same(s.body,row.hull.body)
 end
 local function tick(pc,now,enabled)
  if closed then return end
  env.scope()
  -- vehicle-seat-heading: the time this controller was first seen in the pawn it has now, for start()'s room.
  if finite(now) then
   local p=valid(pc) and pc.Pawn or nil
   local key=valid(p) and p:GetAddress() or nil
   if not seen or seen.key~=key or now<seen.at then seen={key=key,at=now} end
  end
  if enabled~=true or not finite(now) or now<0 then release();return end
  local row=current(pc)
  if not row then release();return end
  -- Start with fresh key edges and terrain samples even for two identical models.
  if not matches(session,pc,row) or now<session.last then
   session=start(pc,row,now)
  elseif now==session.last then return end
  local s=session
  local dt=math.min(now-s.last,.1)
  s.lean=nil
  s.last=now
  -- vehicle-turn-adopt: the host's heading, for this same ride only.
  local given=turned
  turned=nil
  if given and given.s==s then
   s.yaw=given.yaw
   if s.pilot then s.pilot.keep(given.yaw) end
   if s.wheel then s.wheel.keep(given.yaw) end
   if s.drive and s.drive.stopTurn then s.drive.stopTurn() end
  end
  local dx,dy=0,0
  if (not s.hover or s.wheel or s.hover.control=='mouse' or s.hover.view) and s.mouse and dt>0 then
   local ok,x,y=pcall(s.mouse)
   if ok and finite(x) and finite(y) then dx,dy=x,y
   elseif not s.warned then s.warned=true;env.report('SHRIKE_MOUSE_UNAVAILABLE') end
  end
  -- vehicle-turret-look: a turret seat whose mouse isn't read has no look to aim with.
  local turret=s.hover and s.hover.view and s.hover.view.turret
  if turret and not aimUnread and (not s.mouse or s.warned) then
   aimUnread=true
   env.report('VEHICLE_AIM_UNREAD|'..s.id..'|'..s.role..'|driver')
  end
  -- FIX(vehicle-beowulf-tracks) #774: the drive supplies yaw before the normal turn sweep.
  -- Depends on: vehicle_controls.lua passing steer, and the paired Full drive consuming it in update().
  local tracks=s.drive and s.drive.advance
  local command=s.step(s.read(),true,dt,s.yaw,tracks and 0 or s.hover and s.hover.turn,dx,dy,s.pilot,s.wheel)
  -- FIX(vehicle-exit-first) T3FrontEndClient#856: the exit goes out before anything else the frame does. An exit's
  -- command carries nothing but the action; the full drive's energy step read its thrust and broke off the Starter's
  -- vehicles, so neither the exit nor another seat confirmation went out until the host's 15 s ran out (#749's body).
  -- Depends on: vehicle_controls.lua's step() returning {action=...} alone for the player's vehicle key (#859).
  if command.action then
   release()
   return 'exit',s.pawn
  end
  -- FIX(vehicle-own-mouse) T3BackEndServer#1157: up and down by the player's own look, at most 20.3 degrees a frame (as
  -- 140 counts were before).
  -- Depends on: the controls' degrees().
  local up=s.degrees and select(2,s.degrees(0,dy)) or dy*.145
  up=math.max(-20.3,math.min(20.3,up))
  -- vehicle-sight-probe: from the first frame after the ask, for HOLD seconds, the probe is sent in place of the stick and
  -- the boost, and this drive goes as the host reads it: no stick, no boost.
  local probing=env.flight and env.flight.SIGHT
  local word=probing and sights[s.id]
  if word and word.ask and word.from==nil then
   -- vehicle-sight-pack-limits: once, at the first frame after the ask.
   local lo,hi=rollLimits(pc)
   -- vehicle-turret-look: a turret seat probes PROBE3 and packs with PACK3 when the limits hold them.
   word.three=turret~=nil and probing.probe3~=nil and env.flight.pack3~=nil and env.flight.fits3~=nil
              and env.flight.fits3(lo,hi)
   word.two=not word.three and probing.probe2~=nil and env.flight.pack2~=nil
            and env.flight.fits~=nil and env.flight.fits(lo,hi)
   -- FIX(vehicle-cycle-lean) #1119 [MUST STAY ACTIVE]: ask only on this cycle and only if its limits fit.
   -- Depends on: a fresh host offer before the first probe and a matching acknowledgement after it.
   word.lean=word.two and word.owner==row and s.role=='grav_cycle' and s.hover and s.hover.control=='throttle'
             and env.flight.leanStick and env.flight.fitsLean and env.flight.fitsLean(lo,hi)
   if not (word.two or word.three) then
    word.ask=nil
    if not limitSaid then
     limitSaid=true
     local function said(x) return type(x)=='number' and x==x and ('%.3f'):format(x) or '-' end
     env.report('VEHICLE_SIGHT_LIMIT|'..said(lo)..'|'..said(hi))
    end
   end
  end
  if word and word.ask then
   word.from=word.from or now
   if now>=word.from+probing.hold or now<word.from then word.ask=nil end
  end
  if word and word.from and not word.ask and not word.told then starved(s.id,word) end
  if not (word and word.ask) then probing=nil end
  local probe=probing and (word.three and probing.probe3 or probing.probe2)
  if probing and word.lean then probe=probing.probeLean end
  if s.hover then
   if not command.armed or probing then s.stick=0
   elseif s.hover.control=='throttle' then s.stick=-command.thrust
   elseif s.hover.control=='mouse' then
    -- As much turn per count as the Shrike's nose gets.
    s.stick=math.max(-1,math.min(1,s.stick+math.rad(up)/s.hover.mouse))
   end
   command.stick=s.stick
   -- FIX(vehicle-view-pitch) T3BackEndServer#1104: the mouse looks up and down within the lobby's limits, as fast as
   -- the Shrike's nose takes it; the hull stays level.
   -- Depends on: vehicle_hover.lua's view; vehicle_view.lua's look(); the host reading the pitch sent below.
   if s.hover.view and command.armed then
    s.lookPitch=s.hover.view.limit((s.lookPitch or 0)+up)
    -- FIX(vehicle-turret-pitch-base) T3BackEndServer#944: a turret seat's look is held as the host holds the gun, on
    -- the hull (TrVehicle_Tank.LimitViewRotation): from the vehicle's own pitch and the look's yaw beside it.
    -- Depends on: vehicle_hover.lua view.clamp(); the vehicle actor's rotation (level when it can't be read).
    if turret and s.hover.view.clamp then
     local ok,hull=pcall(function() return s.pawn:K2_GetActorRotation().Pitch end)
     s.lookPitch=s.hover.view.clamp(s.lookPitch,ok and hull or 0,s.turretYaw or 0)
    end
    -- vehicle-turret-look: the look's yaw beside the heading, all the way round; at most 90 degrees a frame. Only
    -- while the host takes it (its 'on' to PROBE3): otherwise the host aims at the heading, so the camera stays there
    -- too (yaw 0), as before, and shows where shots go: during the probe, after 'off' or 'none', or without fits3().
    if turret and word and word.on and word.three then
     local side=s.degrees and (s.degrees(dx,0)) or dx*.145
     side=math.max(-90,math.min(90,finite(side) and side==side and side or 0))
     s.turretYaw=((s.turretYaw or 0)+side+180)%360-180
    elseif turret then
     s.turretYaw=0
    end
   end
   -- FIX(vehicle-nose-aim) T3BackEndServer#1204: the nose leans for the same look the host reads, when the lobby says so.
   -- Depends on: vehicle_hover.lua's nose; the host's vehicle_pose.lua reading the pitch sent below.
   command.aim=s.hover.view and s.lookPitch or 0
  end
  -- FIX(vehicle-full-drive) T3BackEndServer#1037
  -- Depends on: vehicle_flight.lua's pool() and signal(); the host's boost message, before which no boost starts.
  if s.fuel then
   for _,word in ipairs(told[s.id] or {}) do s.fuel.told(word[1],word[2]) end
   told[s.id]=nil
   local may=command.thrust>0
   if s.flight then may=s.flight.may(command.thrust) end
   command.boost,command.limits=s.fuel.step(command.armed and command.key==true and not probing,may,now,dt)
   if s.fuel.unheard and not unheard then unheard=true;env.report('VEHICLE_BOOST|unheard|'..s.id) end
  end
  local pawn=s.pawn
  -- Still handle exit while a wreck is waiting for an open route.
  local wrecked=view.destroyed and view.destroyed(row)
  if not command.armed or wrecked then
   -- FIX(vehicle-sight-probe-held-keys) T3BackEndServer#1205: a driver still holding a key from boarding (the drive
   -- arms only once every key is up) sends the probe all the same, for the whole HOLD: the roll alone, as the host
   -- reads it (neither stick nor boost), so the hull doesn't move by it. GS01 .001: VEHICLE_SIGHT|1|none.
   -- Depends on: vehicle_controls.lua's step() arming only after every key is up; the host reading the probe as
   -- neither stick nor boost; settle() clearing s.sent afterwards.
   if probing and not wrecked then
    local r=pc:GetControlRotation()
    pc:SetControlRotation({Pitch=r.Pitch,Yaw=r.Yaw,Roll=probe})
    s.sent,s.boosted=probe,false
    word.frames=(word.frames or 0)+1
   else
    settle(s)
   end
   return
  end
  local move=pawn.CharacterMovement
  local limit=move.MaxAcceleration
  if not finite(limit) or limit<=0 then release();return end
  local v=pawn:GetVelocity()
  local a,tilt,shown
  if s.hover then
   local gap
   -- FIX(vehicle-nose-drawn) T3BackEndServer#1204 [MUST STAY ACTIVE]: the query boxes lean by the hull's own attitude
   -- (the fifth value); the look's lean is drawn by the host's model only, so a look never wedges a box in the ground.
   -- Depends on: vehicle_hover.lua's update() returning the hull's attitude as its fifth value.
   a,shown,gap,_,tilt=s.hover.update(pawn,pawn:K2_GetActorLocation(),v,command.heading,command,now,dt)
   -- As on the host: in the air a tilt needs room for its arc.
   if s.hover.airborne(gap) then
    local d={X=0,Y=0,Z=.5,tilt={from=s.body.RelativeRotation,to=tilt}}
    local obstructed=sweep(pawn,pawn,row.hull.boxes,d)
    if not matches(s,pc,current(pc)) then release();return end
    if obstructed~=false then s.hover.keep();tilt=nil end
   else
    -- FIX(vehicle-ground-tilt-room) T3BackEndServer#1204: as on the host (env.groundTilt), on the ground the new
    -- attitude alone is tried on the query hull and taken back; one that leaves a box inside something is not taken.
    -- Depends on: vehicle_ground.lua's sweep reporting a start inside as contact.inside.
    local r=s.body.RelativeRotation
    local was={Pitch=r.Pitch,Yaw=r.Yaw,Roll=r.Roll}
    s.body:K2_SetRelativeRotation(tilt,false,{},true)
    local ok,hit,_,c=pcall(sweep,pawn,pawn,row.hull.boxes,{X=0,Y=0,Z=.5})
    s.body:K2_SetRelativeRotation(was,false,{},true)
    if not matches(s,pc,current(pc)) then release();return end
    if not (ok and (hit==false or (c~=nil and not c.inside))) then s.hover.keep();tilt=nil end
   end
   -- The query hull belongs to this viewer. The replicated visual belongs to the server.
   if tilt then s.body:K2_SetRelativeRotation(tilt,false,{},true) end
  elseif s.flight then
   -- The same law and numbers as the host's (vehicle_flight.lua).
   local F,at=s.flight,pawn:K2_GetActorLocation()
   local h=floor(pawn,at.X,at.Y,at.Z,at.Z-F.float)
   if not matches(s,pc,current(pc)) then release();return end
   command.forward=env.flight.nose(command.heading,command.pitch)
   command.down=command.forward.Z<0
   a=F.force(v,command.forward,command.thrust,command.boost,h and at.Z-h or nil,false,math.max(dt,.004))
  else
   a=s.accelerate(command,v)
  end
  if not (finite(a.X) and finite(a.Y) and finite(a.Z)) then release();return end
  local yaw=pawn:K2_GetActorRotation().Yaw
  local turn=(command.heading-yaw+180)%360-180
  -- Check the turn on its own: a refused turn keeps the old heading but never the vehicle's speed.
  if turn~=0 then
   local stuck=sweep(pawn,pawn,row.hull.boxes,{X=0,Y=0,Z=.5,yaw=turn})
   if not pilot(pc,pawn) or move.MovementMode~=5 or pc.PlayerState.r_TeamId~=s.team then release();return end
   if stuck~=false then
    if s.yaw~=yaw then pc:SetControlRotation({Pitch=s.lookPitch or 0,Yaw=yaw,Roll=0}) end
    command.heading,turn=yaw,0
    if tracks then s.drive.stopTurn() end
    if s.pilot then s.pilot.keep(yaw) end
    if s.wheel then s.wheel.keep(yaw) end
   end
  end
  -- FIX(vehicle-contact-slide) #1037
  -- Depends on: vehicle_ground.lua's sweep returning the nearest blocking contact {t,normal,inside}.
  -- FIX(vehicle-crease-slide) T3FrontEndClient#855 [MUST STAY ACTIVE]: vehicles slide along steep creases the way
  -- they do on steep slopes: the faces met together are one surface, and on one too steep to climb the drive adds no
  -- lift. s.climb: the steepest face the hover's own climb takes, and its weight.
  -- Depends on: vehicle_motion.lua's contact(), rise() and steepest(); vehicle_hover.lua's climb and fall.
  if s.hover and not s.climb then
   s.climb={limit=env.motion.steepest(s.hover.climb,.7),gravity=s.hover.fall}
  end
  local frame=math.max(dt,.004)
  local lead=math.min(.07,math.max(.025,frame*2))
  local touched
  local surfaces={}  -- the walls and ground this frame's contact met
  local drive=s.drive
  a=drive and drive.hold(a,v,frame,command.limits,command.down) or env.motion.hold(a,v,frame,s.hover and s.hover.maxSpeed or 9430)
  a,touched=env.motion.contact(a,v,frame,lead,function(delta)
   delta.yaw=turn
   local blocked,_,contact=sweep(pawn,pawn,row.hull.boxes,delta)
   if blocked~=false and contact and contact.normal then surfaces[#surfaces+1]=contact.normal end
   return blocked,contact
  -- FIX(vehicle-uphill-drive) #1037
  -- Depends on: vehicle_hover.lua's face().
  end,s.hover and command.thrust~=0 and s.hover.face(command) or nil,s.climb)
  if not pilot(pc,pawn) or move.MovementMode~=5 or pc.PlayerState.r_TeamId~=s.team then release();return end
  if drive and touched then a=drive.hold(a,v,frame,command.limits,command.down) end
  -- FIX(vehicle-held-prediction) #1044: no part of the move into a held player; the turn waits, as it does at a wall.
  -- Depends on: vehicle_hold.lua's within() as the host's speed check uses it.
  local nextV={X=v.X+a.X*frame,Y=v.Y+a.Y*frame,Z=v.Z+a.Z*frame}
  local held=hold and holding(s,pawn,row.hull.boxes,nextV,frame)
  local uncut=a
  if held then
   local go=hold.within(nextV,held,#surfaces>0 and surfaces or nil)
   if go.X~=0 or go.Y~=0 or go.Z~=0 then
    local stuck=sweep(pawn,pawn,row.hull.boxes,{X=go.X*frame,Y=go.Y*frame,Z=go.Z*frame})
    if not pilot(pc,pawn) or move.MovementMode~=5 or pc.PlayerState.r_TeamId~=s.team then release();return end
    if stuck~=false then go={X=0,Y=0,Z=0} end
   end
   a={X=(go.X-v.X)/frame,Y=(go.Y-v.Y)/frame,Z=(go.Z-v.Z)/frame}
   command.heading=yaw
   if tracks then s.drive.stopTurn() end
   if s.pilot then s.pilot.keep(yaw) end
   if s.wheel then s.wheel.keep(yaw) end
   if not s.held then s.held=true;env.report('VEHICLE_DRIVER|held|'..s.id) end
  end
  if touched and not s.blocked then env.report('VEHICLE_DRIVER|contact|'..s.id) end
  s.blocked=touched
  -- FIX(vehicle-steady-speed) #1037
  -- Depends on: vehicle_station.lua setting env.motion's movement limits on both sides.
  s.motion=s.motion or {}
  -- What one frame could not express is never owed into a held player either.
  local owed=s.motion.owed
  if held and owed then s.motion.owed=hold.within(owed,held) end
  a=env.motion.submit(s.motion,a,v,frame)
  -- The boost test below reads the drive's own acceleration: the hold's stop says nothing about the boost.
  local drove=held and env.motion.submit({owed=owed},uncut,v,frame) or a
  local input={X=a.X/limit,Y=a.Y/limit,Z=a.Z/limit}
  -- A local pilot mesh has no replicated pose. Match the host's +Y
  -- mesh basis without writing to a replicated actor or steering the pawn.
  if row.pilotPose then
   if not s.hover then
    local p,b=math.rad(command.pitch),math.rad(command.bank)
    local sp,cp,sb,cb=math.sin(p),math.cos(p),math.sin(b),math.cos(b)
    tilt={Pitch=math.deg(math.asin(sb*cp)),Yaw=math.deg(math.atan(-cb,-sb*sp)),
          Roll=math.deg(math.atan(-sp,cb*cp))}
    -- FIX(shrike-tilt-clearance) backend #906, Starter #258
    -- Depends on: the shared hull sweep bounding the pitch/bank arc.
    -- A rejected local tilt must not suppress clear movement away from a wall.
    local d={X=0,Y=0,Z=.5,tilt={from=s.body.RelativeRotation,to=tilt}}
    local obstructed=sweep(pawn,pawn,row.hull.boxes,d)
    if not matches(s,pc,current(pc)) then release();return end
    if obstructed==false then
     s.body:K2_SetRelativeRotation(tilt,false,{},true)
    else
     tilt=nil
    end
   end
   -- vehicle-nose-drawn: the drawn mesh takes the look's lean too, once the hull's own attitude was taken.
   if tilt then row.pilotPose(pawn,shown or tilt) end
  end
  -- FIX(vehicle-view-steering) T3BackEndServer#1037: the camera looks where the driver looks, not where the hull points.
  -- Depends on: vehicle_view.lua's look(); vehicle_hover.lua's wheel.
  -- vehicle-turret-look: a turret seat's camera goes round with its look.
  if (s.wheel or s.lookPitch or s.turretYaw) and view.look then
   view.look(pc,row,s.wheel and (s.wheel.look-command.heading+180)%360-180 or s.turretYaw or 0,s.lookPitch or 0)
  end
  if not s.hover and view.flight then view.flight(pc,row,command.pitch,command.bank) end
  s.yaw=command.heading
  -- A frame too short to take all of the speed above the cap is the end of the boost too, not a drive without it.
  local on=drive and (command.boost or s.boosted and math.sqrt(drove.X^2+drove.Y^2+drove.Z^2)>=limit*.99) or false
  s.sent=drive and drive.signal(s.stick,on) or s.stick
  s.boosted=s.sent>1
  if probing then s.sent,s.boosted=probe,false;word.frames=(word.frames or 0)+1
  -- FIX(vehicle-sight-pack) T3BackEndServer#1205 [MUST STAY ACTIVE]: after the host's 'on' for this ride, the roll
  -- carries the stick, the boost and the look's yaw beside the heading together (vehicle_flight.lua pack2(), within the
  -- view-roll limits); the shot goes where the camera looks.
  -- Depends on: the host unpacking only after its 'on'; an ask (a new ride or a reseat) ending the 'on' (sight()).
  -- vehicle-turret-look: a turret seat with PACK3, only after it probed PROBE3 (word.three): the boost and its look.
  elseif word and word.on and word.three and env.flight and env.flight.pack3 then
   local packed=env.flight.pack3(s.boosted,s.turretYaw or 0)
   if packed then s.sent=packed end
  -- vehicle-sight-pack-limits: with PACK2, and only after this Starter probed PROBE2 (word.two).
  elseif word and word.on and word.two and env.flight and env.flight.pack2 then
   local side=word.accepted and word.owner==row and command.lean or 0
   local stick=side~=0 and env.flight.leanStick(s.stick,side) or s.stick
   local packed=env.flight.pack2(stick,s.boosted,s.wheel and (s.wheel.look-command.heading+180)%360-180 or 0)
   if packed then s.sent,s.lean=packed,side end
  end
  -- A flyer's nose goes along as the pitch: the others see the hull that way (vehicle_pose.lua).
  -- FIX(scout-flier-gun) backend #927: with the simple drive too, as the camera tilts with it (vehicle_view.lua
  -- flight()): the host aims a flyer's gun at that camera's point. A hover sends its look's pitch, as before.
  -- Depends on: the host's vehicle_host.lua reading it as d.nosePitch only for a hull without a hover, and the simple
  -- drive reading no pitch (vehicle_pose.lua reads it only with the original's flight).
  local nose=not s.hover and type(command.pitch)=='number' and command.pitch or nil
  pc:SetControlRotation({Pitch=s.pilot and s.pilot.pitch or nose or s.lookPitch or 0,Yaw=s.yaw,Roll=s.sent})
  if a.X~=0 or a.Y~=0 or a.Z~=0 then pawn:AddMovementInput(input,1,false) end
  return nil,nil,command.boost
 end
 -- The host's count of a vehicle's energy, and the share this driver has now (nil: this vehicle has none).
 local function count(id,energy,on)
  told[id]=told[id] or {}
  if #told[id]>=8 then table.remove(told[id],1) end
  table.insert(told[id],{energy,on})
 end
 local function energy()
  local f=session and session.fuel
  return f and f.known and math.max(0,f.energy)/session.drive.numbers.energy_pool or nil
 end
 -- vehicle-nose-drawn: the query body this driver leans by the hull's own attitude; vehicle_station.lua leaves it be.
 local function body() return session and session.body end
 local function sight(id,said)
  if type(id)~='number' or (said~='ask' and said~='on' and said~='off') then return end
  if said=='ask' then
   -- vehicle-sight-probe-held-keys: an ask that replaces a probe still running ends that one.
   for old,w in pairs(sights) do
    if w.from and not w.told then starved(old,w) end
   end
   sights={[id]={ask=true}}
  elseif sights[id] then
   sights[id].on=said=='on'
   if said=='off' then sights[id].accepted=nil end
  end
 end
 function view.leanOffer(row,said,token)
  local word=sights[row.id]
  if not word then return end
  if said=='end' then
   if session and session.id==row.id then session.lean=nil end
   if word.owner==row then sights[row.id]=nil end
  elseif said=='ask' and word.ask and not word.from and not word.offer then
   word.owner,word.offer=row,token
  elseif said=='on' and word.owner==row and word.lean and word.on and word.offer==token then
   word.accepted=true
  end
 end
 function view.ownLean(row)
  if session and session.id==row.id and session.actor==row.actor then return session.lean end
 end
 -- vehicle-turret-smooth (vehicle_nozzles.lua): the ride this player drives from a turret seat, and the look the host
 -- aims that seat by: the held pitch, and the heading plus the look's yaw beside it (0 until the host takes PACK3).
 local function turretLook()
  local s=session
  if not (s and s.hover and s.hover.view and s.hover.view.turret and finite(s.yaw)) then return end
  local pitch=s.lookPitch or 0
  local yaw=s.yaw+(s.turretYaw or 0)
  if finite(pitch) and finite(yaw) then return s.id,{Pitch=pitch,Yaw=yaw} end
 end
 view.turn=turn -- vehicle-turn-adopt
 view.turretLook=turretLook
 return {tick=tick,current=current,told=count,energy=energy,body=body,sight=sight,turn=turn,
         sighted=function(id) return sights[id] and sights[id].on and (sights[id].two or sights[id].three) end,close=function()closed=true;release() end}
end
