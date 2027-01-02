-- Player actions go through the Starter's existing signed-in Direct session.
-- The host derives the player, station, power and team from the current match.
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env)
 local valid,world,pc=env.valid,env.world,env.pc
 local view=env.station(world)
 local hud,remove,guide=env.hud(env)
 -- A missing pack, failed audio load or unavailable audio device must
 -- never take down the driver, HUD or crew recovery.
 local function cosmetic(enabled,name)
  if not enabled then return function()end end
  local tag='VEHICLE_'..name:upper()..'_UNAVAILABLE|'
  local ok,service=pcall(function()return assert(loadfile(env.directory..'vehicle_'..name..'.lua'))()(env,view) end)
  if not ok then env.report(tag..tostring(service):sub(1,120));service=nil end
  return function(event,...)
   if not service then return end
   local success,why=pcall(service[event],...)
   if not success then
    pcall(service.close);service=nil
    env.report(tag..tostring(why):sub(1,120))
   else return why end
  end
 end
 local sound=cosmetic(true,'audio')
 local lights=cosmetic(env.pads,'lights')
 local anim=cosmetic(env.pads and env.sceneryMeshes,'anim')
 local debris=cosmetic(env.pads and view.eachReplica,'debris')
 local blast=cosmetic(env.pads,'blast')
 local nozzles=cosmetic(view.eachReplica,'nozzles')
 -- FIX(vehicle-shot-log) T3BackEndServer#1535: the Starter's half of the vehicle shot lines, on the test channel only.
 -- Kept on the view (this function has no room for another local); closed with the other parts.
 -- Depends on: client.lua passing testLogging on as env.test_logging.
 view.shotLog=cosmetic(env.test_logging==true and view.eachReplica,'shot_log')
 local loaded,ray,turnStep,_,sighted,holds=pcall(function() return assert(loadfile(env.directory..'vehicle_mounts.lua'))()(env) end)
 local weapons=loaded and type(ray)=='function'
 if not weapons then
  ray,turnStep=nil,nil
  env.report('VEHICLE_WEAPON_UNAVAILABLE|no_mounts')
 end
 local fx=cosmetic(weapons,'shot')
 -- vehicle-shot-from-shown-gun: set below, once the aim records exist.
 local muzzleAt
 local trigger={KeyName=FName('LeftMouseButton')}
 local clock=weapons and StaticFindObject('/Script/Engine.Default__GameplayStatics')
 local serial={}
 local keys={{'F5','grav_cycle','Grav Cycle'},{'F6','assault_tank','Beowulf'},{'F7','scout_flier','Shrike'}}
 local titles={}
 for i,k in ipairs(keys) do k.index=i;k.key={KeyName=FName(k[1])};titles[k[2]]=k[3] end
 -- FIX(vehicle-key) T3FrontEndClient#859: the player's one key for getting in and out, G by default; E, F8, Home and
 -- BackSpace are no vehicle keys any more.
 -- Depends on: vehicle_controls.lua's key() (the same name the drive leaves with); env.vehicle_key from lua/client.lua.
 local named=type(env.controlsFactory)=='table' and env.controlsFactory.key
 local useName=named and named(env.vehicle_key) or 'G'
 local use={KeyName=FName(useName)}
 -- FIX(vehicle-key) T3FrontEndClient#859: the screen names that key next to a vehicle and in the seat, so a player
 -- finds it: 'Press G to get in' and 'Press G to get out', with the key the player set.
 -- Depends on: useName above, the same name the board and leave presses read.
 local getIn,getOut=('Press %s to get in'):format(useName),('Press %s to get out'):format(useName)
 -- FIX(vehicle-seat-switch) T3BackEndServer#1450: TA's seat keys (DefaultInput.ini SwitchToSeat, F1 the driver's seat, F2
 -- the passenger's): a seated player asks the host for the other seat of the same vehicle. A key that is the player's
 -- vehicle key isn't a seat key. Depends on: the host's seat_driver/seat_passenger words (vehicle_host.lua).
 -- On the order keys' table (this function has no room for another local): keys.seats, and keys.seatArmed, the
 -- seat key was up since the last request. ipairs(keys) still gives the three order keys only.
 keys.seats,keys.seatArmed={},false
 -- FIX(vehicle-seat-keys) T3BackEndServer#1463
 -- Depends on: client_entry supplying two validated names. The same entries drive both input and the HUD.
 for word,name in pairs(env.vehicle_seat_keys or {seat_driver='F1',seat_passenger='F2'}) do
  if name~=useName then keys.seats[word]={KeyName=FName(name),name=name} end
 end
 -- FIX(vehicle-key) #859: packaged actions and axes need not appear in the player's Input.ini.
 -- Depends on: UE 5.3 InputSettings.h reflected arrays and the active profile's custom action overrides.
 -- UPlayerInput's per-player ActionMappings array is not reflected. Never change the project settings.
 local keyNote
 do
  local hints=env.vehicle_bindings or {}
  local selected=useName:lower()
  local function matches(rows,i,axis)
   local row=rows[i]
   return row.Key.KeyName:ToString():lower()==selected and
          (axis or not hints.remapped or not hints.remapped[row.ActionName:ToString():lower()])
  end
  local function bound(axis)
   local settings=StaticFindObject('/Script/Engine.Default__InputSettings')
   if not valid(settings) then return false end
   local rows
   if axis then rows=settings.AxisMappings else rows=settings.ActionMappings end
   local count=rows and rows:GetArrayNum() or 0
   if count>512 then return false end
   for i=1,count do
    local ok,found=pcall(matches,rows,i,axis)
    if ok and found then return true end
   end
   return false
  end
  local checked,note
  keyNote=function(now)
   if not checked or now<checked or now>=checked+2 then
    checked=now
    local ok,action=pcall(bound,false)
    local read,axis=pcall(bound,true)
    note=(hints.shared or ok and action or read and axis) and ('\n'..useName..' also has a game binding') or ''
   end
   return note
  end
 end
 local armed,boardArmed,exitArmed,waiting,hint,due=false,nil,false,0,nil,0
 local taps=false
 pcall(function() taps=pc.WasInputKeyJustPressed~=nil end)
 local function pressed(key)
  return pc:IsInputKeyDown(key) or (taps and pc:WasInputKeyJustPressed(key))
 end
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 -- FIX(vehicle-seat-input) #859: the seat claims only the chosen physical key.
 -- Depends on: lua/client.lua staging one action before travel. UE 5.3
 -- UUserWidget::ListenForInputAction consumes the matching key's events before
 -- lower components, leaving IsInputKeyDown available to both seat readers.
 do
  local input=env.vehicle_exit
  env.seatInput=function() end
  if input and input.action and input.key==useName then
   local action=input.action
   local warning,nextScan
   local function warn()
    if not warning then warning=true;pcall(env.report,'VEHICLE_EXIT_INPUT_UNAVAILABLE|listener') end
   end
   local function owned(w)
    return valid(w) and same(w:GetWorld(),world) and same(w:GetOwningPlayer(),pc)
   end
   -- Only remove our two event bindings. Remember a refused removal separately
   -- for each edge, including across a clean service restart. The first retry
   -- is immediate, then one more tick and a final cleanup attempt on shutdown.
   local function release(final)
    local r=input.listener
    if not r then return true end
    local limit=final==false and 3 or 4
    local budget=final==false and 2 or 4
    while valid(r.widget) and r.tries<limit and budget>0 do
     r.tries=r.tries+1
     budget=budget-1
     for event=0,1 do
      if r[event] and pcall(function() r.widget:StopListeningForInputAction(r.action,event) end) then
       r[event]=nil
      end
     end
     if not r[0] and not r[1] then break end
    end
    if valid(r.widget) and (r[0] or r[1]) then
     if r.tries>=limit then warn() end
     return false
    end
    input.listener=nil
    return true
   end
   input.release=release
   local function update(seat,closing,now)
    if input.release~=release then return end
    if not valid(pc) or not same(pc:GetWorld(),world) or not pc:IsLocalPlayerController() then
     release(closing);return
    end
    local r=input.listener
    if r and (r.tries>0 or not same(r.pc,pc) or not same(r.world,world) or not owned(r.widget)) then
     if not release(closing) then return end
     r=nil
    end
    if not seat then
     if r and pc:IsInputKeyDown(use) then
      -- A new runtime inherits the same local player's listener. Its predecessor's
      -- deferred callback must never take the new service's listener off the stack.
      if closing then
       ExecuteInGameThreadAfterFrames(1,function()
        if input.release==release and not pcall(update,false,true) then release() end
       end)
      end
     else release(closing) end
     return
    end
    if r or warning or pc:IsInputKeyDown(use) then return end -- allow a boarding press to finish
    if nextScan and now<nextScan and now>=nextScan-.2 then return end
    nextScan=now+.2
    for _,w in ipairs(FindAllOf('UI_Game_Overlays_C') or {}) do
     if owned(w) and w.bStopAction==false and not w:IsListeningForInputAction(action) then
      local listener={widget=w,pc=pc,world=world,action=action,tries=0}
      input.listener=listener
      -- No callback. The existing driver/passenger edge detection sends the exit once.
      listener[0]=true
      w:ListenForInputAction(action,0,true,nil)
      listener[1]=true
      w:ListenForInputAction(action,1,true,nil)
      assert(w:IsListeningForInputAction(action))
      return
     end
    end
   end
   env.seatInput=function(seat,closing,now)
    if not pcall(update,seat,closing,now) then release();warn() end
   end
  end
 end
 -- FIX(vehicle-driver-view) #258
 -- Depends on: The Starter role being known before replicated player flags, plus live possession and team checks.
 local function localPlayer()
  return env.player and same(pc:GetWorld(),world) and pc:IsLocalPlayerController() and not pc:HasAuthority()
     and valid(pc.PlayerState) and same(pc.PlayerState:GetWorld(),world)
     and pc.PlayerState.r_bDead==false and not pc.PlayerState.bIsSpectator
     and not pc.PlayerState.bOnlySpectator
 end
 local function admitted()
  return localPlayer() and valid(pc.Pawn) and same(pc.Pawn.Controller,pc)
     and same(pc.Pawn.PlayerState,pc.PlayerState) and same(pc.Pawn:GetWorld(),world) and not pc.Pawn:HasAuthority()
 end
 -- FIX(vehicle-own-mouse) T3BackEndServer#1157: what the game's own look does with the mouse on foot, so that a vehicle's
 -- view turns as far. Each reading is the control rotation, the mouse's analog values, the clock and this frame's length;
 -- the second one comes one frame after the first.
 -- Depends on: vehicle_controls.lua's look(); UE4SS's ExecuteInGameThreadAfterFrames (without it nothing is learnt and
 -- the vehicles keep their fixed degrees per count); vehicle_driver.lua reading env.look when a ride starts.
 local look
 do
  local controls=env.controlsFactory
  if type(controls)=='table' and type(controls.look)=='function' and type(ExecuteInGameThreadAfterFrames)=='function' then
   local mouseX,mouseY={KeyName=FName('MouseX')},{KeyName=FName('MouseY')}
   local lookClock
   look=controls.look(function()
    env.signature('/Script/Engine.Controller:GetControlRotation',{{'ReturnValue','StructProperty',0}})
    lookClock=lookClock or StaticFindObject('/Script/Engine.Default__GameplayStatics')
    local r=pc:GetControlRotation()
    local fine,delta=pcall(function() return lookClock:GetWorldDeltaSeconds(world) end)
    return {yaw=r.Yaw,pitch=r.Pitch,dx=pc:GetInputAnalogKeyState(mouseX),dy=pc:GetInputAnalogKeyState(mouseY),
            time=lookClock:GetTimeSeconds(world),delta=fine and delta or nil,pawn=pc.Pawn:GetAddress()}
   end,function(fn) ExecuteInGameThreadAfterFrames(1,fn);return true end)
   env.look=look
  end
 end
 local function lookingOnFoot()
  env.scope()
  return valid(pc) and admitted() and env.infantry(pc.Pawn) and not pc.bShowMouseCursor and not pc:IsLookInputIgnored()
 end
 local replies={
  flag='Drop the flag before requesting a vehicle',
  range='Step onto your vehicle station',
  unseated='Not seated    •    Your vehicle waits on its pad',
  power='Vehicle station offline    •    Restore base power',
  wait='Vehicle pad busy    •    Try again shortly',
  limit='Team vehicle limit or replacement cooldown',
  blocked='Deployment failed    •    Check the pad and try again',
  entry='Boarding failed    •    Try again at the station',
  prematch='Vehicle station locked    •    Opens when the match starts'
 }
 -- vehicle-board-reason: what the host's board|<id>|<word> says, in place of 'Boarding ...'.
 local boarding={reportUntil={}}
 boarding.replies={
  riding='Already in a vehicle',
  body='Boarding unavailable right now',
  flag='Drop the flag before boarding',
  gone='Vehicle no longer available',
  team='Vehicle belongs to the other team',
  taken='Seat taken',
  wrecked='Vehicle destroyed',
  settling='Vehicle still settling    •    Try again',
  moving='Vehicle moving too fast to board',
  reach='Move closer to the vehicle',
  path='Way to the vehicle is blocked',
  unknown='Boarding not confirmed    •    Try again',
  blocked='No room to board',
  seat='Boarding failed    •    Try again'
 }
 local closed,lastTick=false,0
 -- FIX(vehicle-station-stop) T3BackEndServer#991: entering the touch cylinder of a free, powered station of your team stops
 -- you on it, as TA's PawnEnteredStation does: speed and acceleration to zero, move input ignored for the hold (TA 1 s),
 -- the view free, then the menu. Only on entering (TA's Touch). It runs in the player's own game, as force-field slowing
 -- does, so the host never has to correct a player standing on the station (#1105); the host keeps the one user.
 -- Depends on: env.touching (shared vehicle_runtime.lua) giving the host's answer; station_stop_speed (source units/s,
 -- 0 any) and station_hold_ms from env.vehicle_rules, TA's when missing; release() handing movement back on every path.
 local rules=env.vehicle_rules or {}
 -- FIX(vehicle-takeover) T3FrontEndClient#1115 [MUST STAY ACTIVE]: only a recent host pose can advertise a seat.
 -- Depends on: the enabled TA host renewing hints at least every half second and authorizing every request itself.
 if rules.takeover=='on' and (env.rows.vehicles.pack or 'TA-VEH')=='TA-VEH' then
  boarding.offers={}
  function boarding.allowed(row,team,empty)
   local r=boarding.offers[row.id]
   if not r or r.team~=row.team or r.role~=row.role or lastTick<r.seen or lastTick-r.seen>1.5 then return false end
   if empty==false then return r.seat=='passenger' and r.team==team end
   return r.seat=='both' or (r.team==team and (r.seat=='team' or empty==nil and r.seat=='passenger'))
  end
 end
 local function setting(name,default)
  local v=tonumber(rules[name])
  if v and v==v and v>=0 and v<math.huge then return v end
  return default
 end
 -- FIX(vehicle-rule-scale) T3FrontEndClient#258: apply the station speed threshold in gameplay units.
 -- Depends on: the fleet rule_cm from asset_pack_contract and the shared vehicle runtime.
 local STOP_SPEED=setting('station_stop_speed',0)*(env.ruleCm or env.rows.cm_per_unit)
 local HOLD=setting('station_hold_ms',1000)/1000
 local touched,held
 -- FIX(vehicle-station-hold-once) #856 [MUST STAY ACTIVE]: the engine counts SetIgnoreMoveInput holds (clamped at 0),
 -- so the station's one hold is handed back exactly once: release() forgets it before giving it back, and never uses a
 -- reset that would also clear another holder's. It ends on time, on a new body (every seat is one), death, a time
 -- reset, and in close() (world change, the Starter stopping, a runtime error).
 -- Depends on: stop() taking a hold only when none is held; vehicle_runtime.lua calling close() on every stop and error.
 local function release()
  if not held then return end
  held=nil
  local ok,why=pcall(function() pc:SetIgnoreMoveInput(false) end)
  if not ok then env.report('VEHICLE_STATION_RELEASE_FAILED|'..tostring(why):sub(1,120)) end
 end
 local function taken(site)
  local busy=false
  env.gs.PlayerArray:ForEach(function(_,element)
   if busy then return end
   local ps=element:get()
   if not valid(ps) or same(ps,pc.PlayerState) or ps.r_TeamId~=site.team or ps.r_bDead or ps.bOnlySpectator then return end
   local other=ps:GetPawn()
   busy=valid(other) and env.infantry(other) and env.touching(other,site.team)==site
  end)
  return busy
 end
 -- #751: a player waiting for a vehicle can cross the trigger freely. Still track the edge so
 -- a denial or timeout while inside does not count as another entry.
 local function stop(now,p,site,ordering)
  local entered=site and site~=touched
  touched=site
  if held and (site~=held.site or (env.powered and not env.powered(site.team))) then release() end
  if not entered or ordering or held or (env.powered and not env.powered(site.team)) or taken(site) then return end
  local m=p.CharacterMovement
  local v=m.Velocity
  if STOP_SPEED>0 and v.X*v.X+v.Y*v.Y+v.Z*v.Z>STOP_SPEED*STOP_SPEED then return end
  m:StopMovementImmediately()
  if HOLD>0 then
   pc:SetIgnoreMoveInput(true)
   held={pawn=p,site=site,untilTime=now+HOLD}
  end
  env.report('VEHICLE_STATION_STOP|'..tostring(site.id)..'|hold_ms='..math.floor(HOLD*1000+.5))
 end
 -- FIX(vehicle-station-permission) #751: a new host renews a private permission while it owns the touch.
 -- Depends on: station_busy_ms advertised by #991. A host without this setting still uses local prompts.
 local gated,permission=rules.station_busy_ms~=nil,nil
 local order,showingPicker,request
 -- #751: the host can wait 30 s to spawn and another 30 s to seat (gameplay_settings.py).
 -- Only the first progress notice for each stage changes the deadline. Without one, retry in 4 s.
 local MAX_STAGE,RECEIPT=30,18
 -- FIX(vehicle-ride-wait-view) T3BackEndServer#1231: the seat the host gave this player (its receipt), while the ride's
 -- model is not yet bound: the view waits behind the hull, never in the body (GS01 .005: "stuck in chest mode").
 -- Depends on: vehicle_view.lua asking view.awaiting() only while no row names the seat; a row ending the wait.
 local seatWait
 function view.awaiting(controller,pawn,now)
  local w=seatWait
  if w and same(controller,pc) and same(pawn,w.pawn) and same(pc.Pawn,pawn) and same(pc.PlayerState,w.state)
     and type(now)=='number' and now<w.untilTime then return w end
 end
 -- FIX(vehicle-view-switch) T3BackEndServer#1626: the engine makes a newly possessed pawn the view target itself, in
 -- PlayerController.ClientRestart (bAutoManageActiveCameraTarget), a frame or more before this Lua can act. So a
 -- boarding drew the seat pawn's own eye point (a bare Character, with no camera: inside the seated body) until the
 -- chase camera opened, and an exit drew the body before it had settled and been put right. While a boarding is asked,
 -- a ride is on, or the view after it is being put right, that switch is held off here and every switch is ours,
 -- straight from one view to the next: the eyes to the chase camera, one chase camera to the next on a change of seat,
 -- the chase camera to the eyes once the body is ready. on is what stays on screen through the change of pawn: the body
 -- the boarding was asked from (why='board'), or our last chase camera (why='between', mine: ours to remove); none
 -- while a ride's own camera is up (why='ride'). A controller whose flag was already off is never turned on.
 -- Depends on: PlayerController.bAutoManageActiveCameraTarget (UE 5.3 PlayerController.h), written and read back;
 -- vehicle_view.lua taking, moving and giving back the hold; the engine's own fallback to the pawn
 -- (FTViewTarget.CheckViewTarget) when a kept camera is gone; tick() giving back a boarding hold no request or seat
 -- keeps.
 view.viewHold={}
 function view.viewHold.line(word)
  -- Once per reason (unreadable, unwritable, error), not once a session.
  local reason=word:match('^[^|]*')
  view.viewHold.said=view.viewHold.said or {}
  if not view.viewHold.said[reason] then view.viewHold.said[reason]=true;pcall(env.report,'VEHICLE_VIEW_HOLD|'..word) end
 end
 function view.viewHold.peek() return view.viewHold.h end
 function view.viewHold.get(controller)
  local h=view.viewHold.h
  if h and same(h.pc,controller) then return h end
 end
 -- The hold ends: the view goes to `to` when what we kept is still on screen (or nothing is), a kept camera of ours
 -- goes, and the engine's own switch comes back.
 function view.viewHold.give(controller,to)
  local h=view.viewHold.h
  if not h or (controller and not same(h.pc,controller)) then return end
  view.viewHold.h=nil
  local ok,why=pcall(function()
   local shown=valid(h.pc) and h.pc:GetViewTarget()
   if valid(to) and valid(h.pc) and (not valid(shown) or (h.on and same(shown,h.on))) and not same(shown,to) then
    env.signature('/Script/Engine.PlayerController:SetViewTargetWithBlend',{{'NewViewTarget','ObjectProperty',0},
     {'BlendTime','FloatProperty',8},{'BlendFunc','ByteProperty',12},{'BlendExp','FloatProperty',16},
     {'bLockOutgoing','BoolProperty',20}})
    h.pc:SetViewTargetWithBlend(to,0,0,0,false)
   end
  end)
  if h.mine and valid(h.on) then pcall(function() h.on:K2_DestroyActor() end) end
  if h.was and valid(h.pc) then
   pcall(function() if h.pc.bAutoManageActiveCameraTarget==false then h.pc.bAutoManageActiveCameraTarget=true end end)
  end
  if not ok then view.viewHold.line('error|'..tostring(why):gsub('[%c|]',' '):sub(1,120)) end
 end
 -- vehicle-view-switch: a boarding keeps the body it was asked from on screen; an earlier ride's camera still up
 -- (an exit being put right) stays, for the next ride to take over.
 function view.viewHold.board(body,now)
  local h=view.viewHold.get(pc)
  if not (h and h.why~='board') then view.viewHold.take(pc,'board',body,false,now) end
 end
 -- Held for why, keeping on on screen; a kept camera of ours that is no longer on goes. nil when the flag can't be
 -- read or written: then the engine switches as before.
 function view.viewHold.take(controller,why,on,mine,now)
  local h=view.viewHold.h
  if h and not same(h.pc,controller) then view.viewHold.give(h.pc);h=nil end
  if not h then
   local read,was=pcall(function() return controller.bAutoManageActiveCameraTarget end)
   if not read or type(was)~='boolean' then return view.viewHold.line('unreadable') end
   if was then
    local wrote=pcall(function() controller.bAutoManageActiveCameraTarget=false end)
    local off,now_off=pcall(function() return controller.bAutoManageActiveCameraTarget end)
    if not (wrote and off and now_off==false) then
     pcall(function() controller.bAutoManageActiveCameraTarget=true end)
     return view.viewHold.line('unwritable')
    end
   end
   h={pc=controller,was=was}
   view.viewHold.h=h
  end
  if h.mine and valid(h.on) and not same(h.on,on) then pcall(function() h.on:K2_DestroyActor() end) end
  h.why,h.on,h.mine,h.since=why,on,mine==true,now
  -- FIX(vehicle-view-default-shape) T3BackEndServer#1642: a hold keeps a view target without a camera of its own on
  -- screen; the view lifts the camera manager's 16:9 default while it is held.
  -- Depends on: vehicle_view.lua's keep() (view.defaultShape).
  if view.defaultShape then pcall(view.defaultShape,controller) end -- vehicle-view-default-shape
  return h
 end
 local function missingOwner()
   if not valid(pc) or not localPlayer() or not valid(order.pawn) then return false end
   local p=order.pawn
   local controller,state=p.Controller,p.PlayerState
   return (not valid(pc.Pawn) or same(pc.Pawn,p)) and same(p:GetWorld(),world) and not p:HasAuthority()
      and (not valid(controller) or same(controller,pc)) and (not valid(state) or same(state,order.state))
 end
 local function orderReply(controller,text)
  if closed or type(text)~='string' or #text>40 or not same(controller,pc) then return end
  -- FIX(vehicle-passenger-receipt) T3BackEndServer#1231: the host's receipt for a passenger seat, taken for the vehicle
  -- this player asked to board only; the fleet then draws that hull's model from the seat's exact attachment, and the
  -- view waits behind the hull until it binds (GS01 .005: the passenger had nothing to bind to).
  -- Depends on: vehicle_host.lua notifyPilot() sending <role>|passenger|<id>|<team> to a seated passenger;
  -- vehicle_fleet.lua passenger().
  local prole,pid,pteam=text:match('^([a-z_]+)|passenger|([1-9]%d*)|([12])$')
  if prole then
   if request and request.id and prole==request.role and #pid<=8 and tonumber(pid)==request.id
      and tonumber(pteam)==request.team and lastTick<request.untilTime and admitted()
      and same(request.state,pc.PlayerState) and pc.PlayerState.r_TeamId==request.team
      and not same(request.pawn,pc.Pawn) and not env.infantry(pc.Pawn) and env.fleet and env.fleet.passenger
      and env.fleet.passenger(pc,pc.Pawn,request.id,request.team,prole,request.untilTime,request.id) then
    seatWait={pawn=pc.Pawn,state=pc.PlayerState,id=request.id,role=prole,team=request.team,
              untilTime=request.untilTime,hull=pc.Pawn:GetAttachParentActor()}
    request=nil
   end
   return
  end
  -- Keep the order identity across the change of pawn. Only a recent
  -- local request followed by real possession can accept this notice.
  local role,id,team=text:match('^([a-z_]+)|driver|([1-9]%d*)|([12])$')
  if role then
   -- vehicle-board-receipt: a board request takes the host's receipt for its own vehicle id only.
   -- Deployment time is not extra time for the fleet to bind a possessed model.
   local deadline=request and math.min(request.untilTime,lastTick+RECEIPT)
   if request and role==request.role and #id<=8 and tonumber(team)==request.team
      and (not request.id or tonumber(id)==request.id)
      and lastTick<request.untilTime and admitted() and same(request.state,pc.PlayerState)
      and pc.PlayerState.r_TeamId==request.team and not same(request.pawn,pc.Pawn)
      and not env.infantry(pc.Pawn) and env.fleet and env.fleet.pilot
      and env.fleet.pilot(pc,pc.Pawn,tonumber(id),request.team,role,deadline,request.id) then
    -- vehicle-ride-wait-view: the seat the host gave, until its model binds.
    seatWait={pawn=pc.Pawn,state=pc.PlayerState,id=tonumber(id),role=role,team=request.team,
              untilTime=deadline}
    request=nil
   end
   return
  end
  -- A progress message can arrive between replication of the pawn and its owning fields.
  -- Only replay it after a short gap ends on this exact body. It cannot bind a driver.
  if order and request==order and lastTick<waiting and not admitted() and missingOwner()
     and (text==order.role..'|deploy' or text==order.role..'|ready') then
   if order.deferred~=order.role..'|ready' then order.deferred=text end
   return
  end
  if not order or request~=order or lastTick>=waiting or not same(order.pawn,pc.Pawn) or not admitted()
     or not same(order.state,pc.PlayerState) or order.team~=pc.PlayerState.r_TeamId then return end
  local role,code=text:match('^([a-z_]+)|([a-z]+)$')
  if role~=order.role then return end
  if code=='deploy' and not order.ready then
   if order.confirmed then return end
   order.confirmed=true
   order.untilTime=lastTick+2*MAX_STAGE+RECEIPT
   sound('station',code)
   hint='Deploying '..titles[role].."    •    You'll be moved into it when it's ready"
   waiting=order.untilTime
  elseif code=='ready' and not order.ready then
   order.ready=true
   local seatBy=lastTick+MAX_STAGE+RECEIPT
   order.untilTime=order.confirmed and math.min(order.untilTime,seatBy) or seatBy
   hint=titles[role]..' on pad    •    Boarding shortly'
   waiting=order.untilTime
  elseif replies[code] then
   request=nil
   sound('station',code)
   -- A late answer (not seated, after the vehicle appeared) is shown for 2 s too.
   hint,waiting,order=replies[code],math.max(order.at+2,lastTick+2),nil
  else return end
  due=0
 end
 -- FIX(vehicle-prematch-order) backend #907, Starter #667: an order or boarding request before play is live
 -- is refused here and never sent. Retail respawns every pawn as play starts; an order held across that
 -- crashed the client (exit 3, Blueshift TA, test .011). The host refuses as well ('prematch').
 -- Depends on: env.matchLive (shared vehicle_runtime.lua) and tick() dropping order/request when not live.
 local locked='Vehicle station    •    Opens when the match starts'
 local nearObserved -- vehicle-board-observed, below the poses it reads
 local function onFoot(now,p,live)
  local station=env.touching(p,pc.PlayerState.r_TeamId)
  if order then
   if not same(order.pawn,p) or not same(order.state,pc.PlayerState)
       or order.team~=pc.PlayerState.r_TeamId or now<order.at then
    order,waiting,hint=nil,0,nil
   elseif now>=waiting then
    order=nil
   else
    order.at=now
   end
  end
  local ok,why=pcall(stop,now,p,live and station or nil,order)
  if not ok then release();env.report('VEHICLE_STATION_STOP_FAILED|'..tostring(why):sub(1,120)) end
  local allowed=station
  if gated then
   if not live or not permission or permission.site~=station or now<permission.at or now>=permission.at+1
      or not same(permission.pawn,p) or not same(permission.state,pc.PlayerState)
      or (env.powered and not env.powered(station.team)) then
    permission,allowed=nil,nil
   end
  end
  local car=view.nearPassenger and view.nearPassenger(pc,boarding.allowed)
  -- FIX(vehicle-board-observed) T3BackEndServer#1231: else one known only from the host's poses.
  -- Depends on: nearObserved() below.
  if not car and nearObserved then
   local ok,found=pcall(nearObserved,p,pc.PlayerState.r_TeamId)
   if ok then car=found end
  end
  local ride=pressed(use)
  local selection,count=nil,ride and 1 or 0
  for _,k in ipairs(keys) do
   if pressed(k.key) then selection=k;count=count+1 end
  end
  if count==0 then
   armed,boardArmed=allowed,car
  else
   if count==1 and now>=waiting and not live and (station or car) then
    request,order=nil,nil
    hint,waiting,due=replies.prematch,now+2,0
   elseif count==1 and now>=waiting then
    if ride and car and car==boardArmed then
     -- FIX(vehicle-board-receipt) T3BackEndServer#1231: a board waits for the host's driver receipt as an order does,
     -- for this vehicle's id only, within the host's 15 s to bind (GS01 .005: the receipt was dropped, no request).
     -- Depends on: orderReply() matching request.id; vehicle_fleet.lua pilot() taking it as asked.
     request={pawn=p,state=pc.PlayerState,team=pc.PlayerState.r_TeamId,role=car.role,id=car.id,untilTime=now+15}
     view.viewHold.board(p,now) -- vehicle-view-switch
     env.report('VEHICLE_ACTION|board|'..car.id)
     waiting,hint=now+1,'Boarding '..titles[car.role]
    elseif selection and allowed and armed==allowed then
     permission=nil
     order={pawn=p,state=pc.PlayerState,team=pc.PlayerState.r_TeamId,role=selection[2],
           station=station,focus=selection.index,at=now,untilTime=now+RECEIPT}
     request=order
     view.viewHold.board(p,now) -- vehicle-view-switch
     release()
     due=0
     env.report('VEHICLE_ACTION|'..selection[2]..'|0')
     waiting,hint=now+4,'Requesting '..selection[3]
    end
   end
   armed,boardArmed=false,nil
  end
  -- vehicle-station-stop: after the pick the player may go anywhere; the order's line and its answer go with them.
  if now<waiting and hint and not station and not car then return hint end
  if not station and not car then return end
  if now<waiting then
   if order and station==order.station then return hint,{focus=order.focus,message=hint} end
   -- Denials and passenger requests keep the concise HUD without an active bay.
   return hint
  end
  if not live then return locked end
  local prompt=station and 'Vehicle station\nF5  Grav Cycle     F6  Beowulf     F7  Shrike'
  -- FIX(vehicle-picker-fallback) #258
  -- Depends on: retaining the text prompt and the passenger action when both are in range.
  local boardHint=car and (getIn..': '..titles[car.role])
  if boardHint then boardHint=boardHint..keyNote(now) end
  if not station then return boardHint end
  if not allowed then return boardHint or 'Waiting for vehicle station' end
  if boardHint then prompt=prompt..'     '..boardHint end
  return prompt,{message=boardHint or 'Vehicle station'}
 end
 local bound,boundRow,boundState,nextConfirm=nil,nil,nil,0
 local confirmedPilot,restoringAt
 -- FIX(vehicle-seat-confirm) #856 [MUST STAY ACTIVE]: the seat confirmation follows only the seat: the same ride id,
 -- the same vehicle pawn, this player's own body and state. Menus, the mouse cursor and ignored input never stop it
 -- (they still stop every input and action of the player's own). A moment without the seat's row (a movement-mode
 -- correction, a fleet rescan) keeps the binding for up to SEAT_GAP s; when the row is back the ride is confirmed on
 -- its usual 5 s, or at once if it was due or the row is a new one (which also re-arms fire, as before).
 -- Depends on: view.driverRow/passengerRow naming the seat only while this player sits in it (vehicle_driver.lua
 -- current(), vehicle_station.lua); the host's 15 s binding deadline and its own checks of pawn, ride and grant.
 local SEAT_GAP=1
 local boundLost
 -- FIX(vehicle-exit-confirm-wait) T3BackEndServer#1107: an exit request holds back the ride's next confirmation
 -- until EXIT_WAIT s after the latest exit, so the host reads the exit first (it keeps only the newest action per
 -- player and reads them every 0.1 s). The hold never lasts more than EXIT_WAIT s past the time the confirmation
 -- fell due, however many exits are pressed, so a ride the host still counts goes on being confirmed every 5 s plus
 -- at most EXIT_WAIT s (the host ends a ride after 15 s without one).
 -- Depends on: the host's 15 s binding deadline and 0.1 s action poll (vehicle_host.lua); exits and confirmations
 -- going out in the order they are reported (vehicle_actions.py).
 local EXIT_WAIT=1
 local lastExit,heldSince
 -- FIX(vehicle-exit-retry) #862: end the Starter's retry window even if a later ride has the same id.
 -- Depends on: vehicle_actions.py consuming this boundary before dispatching retries.
 local function endExit()
  if not lastExit then return end
  lastExit=nil
  pcall(env.report,'VEHICLE_EXIT_ENDED')
 end
 -- FIX(vehicle-exit-notice) #862: check only on a HUD refresh after an exit press.
 -- Depends on: the Starter replacing the notice beside this run's events file after the last retry.
 local function exitNotice(id)
  local folder=type(env.events_path)=='string' and env.events_path:match('^(.*[/\\])[^/\\]*$')
  local file=folder and io.open(folder..'vehicle-exit-notice.txt','rb')
  if not file then return false end
  local said=file:read(32) or ''
  file:close()
  return tonumber(said:match('^unanswered (%d+)\r?\n$'))==id
 end
 local history,reading,expires={},nil,0
 local armedFire,nextFire,exiting=false,0,false
 -- FIX(grav-cycle-gun) backend #926: the Grav Cycle's driver holds fire, as in TA: 'fire' on the press and every RENEW
 -- while it is held, 'stop' on the release or whenever the seat can no longer fire. The host fires on its own clock in
 -- between. A new press goes no sooner than GAP after the last 'fire'. Other seats keep one request every 1.4 s. An older
 -- host takes each 'fire' as one shot and turns 'stop' down.
 -- FIX(scout-flier-gun) backend #927: every seat vehicle_mounts.lua holds() names holds fire this way: the Grav Cycle's
 -- driver and the Shrike's pilot.
 -- Depends on: the host holding the trigger longer than RENEW (backend vehicle_weapon.lua HOLD, 1 s) and its relay
 -- accepting a 'fire' every 0.1 s and a 'stop' at once after one; vehicle_actions.py passing 'stop' on.
 local RENEW,GAP,holding,pulling,pulled=.5,.15,false,nil,-math.huge
 -- FIX(vehicle-fire-feedback) backend #926
 -- Depends on: the host's private T3VehicleStationV1 receipt and the exact
 -- bound crew member. Never render raw server text or another ride's reason.
 local fireMessages={
  no_mounts='Vehicle weapon unavailable',no_weapon='No weapon in this seat',
  not_ready='Weapon not ready',not_confirmed='Waiting for seat confirmation',
  cooldown='Weapon recharging',muzzle_blocked='Muzzle blocked',reloading='Reloading',
  out_of_cone='Turn toward the target',
  trace_unavailable='Weapon trace unavailable',ray_unconfirmed='Shot not confirmed',
  weapon_error='Vehicle weapon unavailable'
 }
 local refusal,untilTime,ammo
 local askSaid,askOrder={},{} -- vehicle-sight-probe-held-keys: the ride each vehicle's refused ask was logged for
 local endReasons={exit=true,destroyed=true,error=true,left=true,gone=true,binding_timeout=true,unseated=true,
  cancelled=true}
 local boostWords={['']={},['|on']={true},['|off']={false},['|still']={'still'},['|no']={'no'}}
 local function stationReply(controller,text)
  if type(text)~='string' or #text>160 or not same(controller,pc) then return end
  if gated and not closed and text:sub(1,5)=='menu|' then
   if not order and admitted() and env.matchLive() and env.infantry(pc.Pawn) then
    local p,ps=pc.Pawn,pc.PlayerState
    local site=env.touching(p,ps.r_TeamId)
    if site and text=='menu|'..site.id then permission={pawn=p,state=ps,site=site,at=lastTick};due=0 end
   end
   return
  end
  if #text>32 then return end
  -- FIX(vehicle-ride-end) T3BackEndServer#1107: log the host's ride end and retire any restart receipt.
  -- Depends on: the host sending it once per ride end, to that rider only, with a known reason.
  local ended,why=text:match('^end|([1-9]%d*)|([a-z_]+)$')
  if ended then
   if #ended<=8 and endReasons[why] then
    if boarding.offers then boarding.offers[tonumber(ended)]=nil end
    if lastExit and lastExit.id==tonumber(ended) then endExit() end
    if confirmedPilot and confirmedPilot.id==tonumber(ended) then confirmedPilot=nil end
    if not closed and view.leanOffer and boundRow and boundRow.id==tonumber(ended) then
     view.leanOffer(boundRow,'end')
    end
    if not closed then env.report('VEHICLE_RIDE_END|'..ended..'|'..why..'|seen=host') end
   end
   return
  end
  if closed then return end
  -- FIX(vehicle-full-drive) T3BackEndServer#1037
  -- Depends on: the host's boost|<vehicle>|<tenths of energy>, twice a second to the driver only. With |on or |off
  -- it has just seen boost start or end, with |still it goes on seeing it, with |no it has too little energy for one.
  local craft,tenths,turn=text:match('^boost|([1-9]%d*)|(%-?%d+)(|?%l*)$')
  if craft then
   if #craft<=8 and #tenths<=5 and boostWords[turn]~=nil and admitted() then
    view.boost(tonumber(craft),tonumber(tenths)/10,boostWords[turn][1])
   end
   return
  end
  -- FIX(vehicle-sight-probe) T3BackEndServer#1205: sight|<vehicle>|ask, on or off, for the ride this player drives only.
  -- Depends on: the host sending it to the driver only; vehicle_station.lua's view.sight().
  local seen,word=text:match('^sight|([1-9]%d*)|(%l+)$')
  if seen then
   -- FIX(vehicle-sight-probe-held-keys) T3BackEndServer#1205: when the gate below turns the host's ask away, one line
   -- per ride naming the first gate that did (VEHICLE_SIGHT_ASK|<vehicle>|<word>). A taken ask logs nothing.
   -- Depends on: the gate below, in the same order.
   -- test-logging-channel (T3BackEndServer#1512): a Starter on the test channel only.
   if env.test_logging==true and #seen<=8 and word=='ask' then
    local id=tonumber(seen)
    local why=not boundRow and 'not_bound' or boundRow.id~=id and 'other_ride' or not admitted() and 'not_admitted'
       or not view.sight and 'no_view' or view.driverRow(pc)~=boundRow and 'not_driver' or 'taken'
    local ride=boundRow or false
    if why~='taken' and askSaid[id]~=ride then
     if #askOrder>=32 then askSaid[table.remove(askOrder,1)]=nil end
     askOrder[#askOrder+1]=id;askSaid[id]=ride
     env.report('VEHICLE_SIGHT_ASK|'..id..'|'..why)
    end
   end
   if #seen<=8 and (word=='ask' or word=='on' or word=='off') and boundRow and boundRow.id==tonumber(seen)
      and admitted() and view.sight and view.driverRow(pc)==boundRow then
    view.sight(tonumber(seen),word)
   end
   return
  end
  -- FIX(vehicle-cycle-lean) #1119 [MUST STAY ACTIVE]: ride-specific opt-in, separate from the ordinary answer.
  -- Depends on: the exact bound driver and the pending request in vehicle_driver.lua.
  local cycle,reply,token=text:match('^lean|([1-9]%d*)|(%l+)|([1-9]%d*)$')
  if cycle then
   if #cycle<=8 and #token<=8 and (reply=='ask' or reply=='on') and boundRow and boundRow.id==tonumber(cycle)
      and boundRow.role=='grav_cycle' and not exiting and admitted() and same(bound,pc.Pawn)
      and same(boundState,pc.PlayerState) and view.leanOffer and view.driverRow(pc)==boundRow then
    view.leanOffer(boundRow,reply,token)
   end
   return
  end
  -- FIX(vehicle-turn-adopt) T3BackEndServer#1285: the host's heading for the ride this player drives
  -- (turn|<vehicle>|<hundredths of a degree>), handed to the drive so the vehicle and the view stay together. Only for
  -- this player's own ride as its driver; any other word, ride or seat is left alone. A Starter without this branch
  -- ignores the message.
  -- Depends on: the host sending it to that driver only; vehicle_driver.lua's turn() set on the view (view.turn).
  local turnId,hundredths=text:match('^turn|([1-9]%d*)|(%-?%d+)$')
  if turnId then
   local yaw=tonumber(hundredths)
   if #turnId<=8 and #hundredths<=6 and yaw and math.abs(yaw)<=18000 and boundRow and boundRow.id==tonumber(turnId)
      and admitted() and view.turn and view.driverRow(pc)==boundRow then
    view.turn(tonumber(turnId),yaw/100)
   end
   return
  end
  -- FIX(vehicle-board-reason) T3BackEndServer#1231: the host says why it did not board this player (board|<id>|<word>);
  -- taken for the vehicle this player just asked to board only, it replaces 'Boarding ...' with a short reason.
  -- Depends on: vehicle_host.lua refuse() sending it to that player only; a board request keeping request.id.
  local refusedId,refusedWord=text:match('^board|([1-9]%d*)|([a-z]+)$')
  if refusedId then
   local boardReplies=boarding.replies
   if request and request.id and not request.seat
      and #refusedId<=8 and tonumber(refusedId)==request.id and boardReplies[refusedWord]
      and lastTick<request.untilTime and admitted() and same(request.state,pc.PlayerState)
      and same(request.pawn,pc.Pawn) then
    request=nil
    hint,waiting,due=boardReplies[refusedWord],lastTick+2,0
    -- FIX(vehicle-board-reason-log) #1004: keep repeats off the log without delaying the hint.
    -- Depends on: a matching board request above and the same five-second window as the host.
    local mark=refusedId..'|'..refusedWord
    local boardReports=boarding.reportUntil
    for key,expires in pairs(boardReports) do
     if lastTick>=expires then boardReports[key]=nil end
    end
    if not boardReports[mark] then
     boardReports[mark]=lastTick+5
     pcall(env.report,'VEHICLE_BOARD_REASON|'..mark)
    end
   end
   return
  end
  local id,code=text:match('^fire|([1-9]%d*)|([a-z_]+)$')
  local seatId,seatWord=text:match('^seat|([1-9]%d*)|([a-z_]+)$')
  if seatId then id,code=seatId,nil end
  -- FIX(shrike-pilot-ammo) T3BackEndServer#1379: only the bound pilot sees the magazine.
  -- Depends on: T3VehicleStationV1 ammo|id|left|size|tenths from the host after each shot and every .5 s.
  local craftId,left,size,tenths=text:match('^ammo|([1-9]%d*)|(%d+)|([1-9]%d*)|(%d+)$')
  if not id and not craftId then return orderReply(controller,text) end
  if not boundRow or boundRow.id~=tonumber(id or craftId) or exiting
     or not admitted() or not same(bound,pc.Pawn) or not same(boundState,pc.PlayerState)
     or boundRow.team~=boundState.r_TeamId then return end
  local row=view.driverRow(pc) or (view.passengerRow and view.passengerRow(pc))
  if row~=boundRow then return end
  if craftId then
   if row.role~='scout_flier' or view.driverRow(pc)~=row or #craftId>8 then return end
   left,size,tenths=tonumber(left),tonumber(size),tonumber(tenths)
   if left>size or size>1000 or tenths>600 or (left==0 and tenths==0)
      or text~=('ammo|%d|%d|%d|%d'):format(row.id,left,size,tenths) then return end
   -- FIX(vehicle-weapon-layers) #674
   -- Depends on: the current pilot's validated magazine transition, never the repeating timer updates.
   if tenths>0 and not (ammo and ammo.reload) then
    local spec=env.rows.roles and env.rows.roles[row.role]
    local weapon=spec and spec.weapons and spec.weapons.driver
    if weapon and weapon.sounds and weapon.sounds.reload then
     pcall(function() sound('reload',row,bound:K2_GetActorLocation(),0,weapon,nil,lastTick) end)
    end
   end
   ammo={left=left,size=size,reload=tenths>0 and lastTick+tenths/10,expires=lastTick+1.5}
   if refusal==fireMessages.reloading then refusal=nil end
   due=0
  elseif seatId then
   -- FIX(vehicle-seat-switch) T3BackEndServer#1450: the one seat refusal the host explains (TA has no speed limit).
   -- Depends on: vehicle_host.lua switchSeat() sending seat|<id>|moving to this player only.
   local said=({moving="Slow down to take the driver's seat"})[seatWord]
   if said then refusal,untilTime,due=said,lastTick+2,0 end
  elseif fireMessages[code] then
   refusal,untilTime,due=fireMessages[code],lastTick+1.25,0
  end
 end
 -- A fatal update is terminal for this instance even if the two-second
 -- HUD notice expires while the host waits for an unobstructed exit.
 function view.destroyed(row)
  local state=history[row.id]
  return state and state.hp==0
 end
 -- The shared ClientMessage hook can run between seat polls. Check the
 -- actual attachment and controller again before accepting a hull update.
 local function health(controller,text)
  if closed or not boundRow or not same(controller,pc) or not same(bound,pc.Pawn)
     or not same(boundState,pc.PlayerState) or not admitted() or type(text)~='string' or #text>31 then return end
  local i,r,h,m=text:match('^(%d+)|(%d+)|(%d+)|(%d+)$')
  if not i then return end
  local id,rev,hp,max=tonumber(i),tonumber(r),tonumber(h),tonumber(m)
  if id<1 or id>99999999 or id~=boundRow.id or rev>99999999 or max<1 or max>100000 or hp>max
     or text~=('%d|%d|%d|%d'):format(id,rev,hp,max) then return end
  local row=view.driverRow(pc) or (view.passengerRow and view.passengerRow(pc))
  if row~=boundRow or row.team~=boundState.r_TeamId then return end
  local prev=history[id]
  if prev and (prev.hp==0 or prev.max~=max or rev<prev.rev or (rev==prev.rev and hp~=prev.hp)) then return end
  -- Identical five-second confirmations renew a live reading. Keep the
  -- revision floor across seat changes, never the previously displayed HP.
  reading={rev=rev,hp=hp,max=max}
  exiting=false
  history[id],expires=reading,lastTick+(hp==0 and 2 or 12)
  if hp==0 then due=0 end
 end
 -- The body panel names are from the pinned TA-VEH Grav Cycle mesh.
 -- Team, seat and HUD state never come from a cosmetic message.
 local panels={'Front','Back','Left','Right'}
 local function deform(c,weights)
  for i,suffix in ipairs(panels) do
   local name=FName('SKL_VEH_GravCycle_'..suffix)
   local amount=weights[i]/100
   c:SetMorphTarget(name,amount,true)
   assert(math.abs(c:GetMorphTarget(name)-amount)<.001,'vehicle_morph_not_set')
  end
 end
 view.deformCycle=deform
 local function localViewer(controller)
  return not closed and same(controller,pc) and same(pc:GetWorld(),world) and pc:IsLocalPlayerController()
     and not pc:HasAuthority() and valid(pc.PlayerState) and same(pc.PlayerState:GetWorld(),world)
 end
 -- FIX(vehicle-aim-said) T3BackEndServer#1205: as the launch record of shot 1, 11, 21 ... of the vehicle this player
 -- drives arrives, what the screen centre is (view.aimSeen()) and where the record's launch velocity draws the trail,
 -- as angles in degrees, with the host's shot number and the record's age: the host's VEHICLE_AIM for the same vehicle
 -- and number says where it aimed, so one clip shows which of the camera, the pawn, the heading or the look is off. At
 -- most 200 lines in a match.
 -- Depends on: the host's launch record 'L|id|n|seat|barrel|x|y|z|vx|vy|vz|life|age' (vehicle_weapon.lua launched())
 -- and its VEHICLE_AIM on the same numbers; view.aimSeen() (vehicle_view.lua).
 local aimCount=0
 local function sayAim(text)
  if aimCount>=200 or not view.aimSeen or text:sub(1,2)~='L|' then return end
  local f={}
  for part in text:gmatch('[^|]+') do f[#f+1]=part end
  local id,n,vx,vy,vz=tonumber(f[2]),tonumber(f[3]),tonumber(f[9]),tonumber(f[10]),tonumber(f[11])
  if #f~=13 or not (id and n and vx and vy and vz) or n%10~=1 then return end
  local ok,camYaw,camPitch,pawnYaw,sent,look=pcall(view.aimSeen,pc,id)
  if not ok or type(camYaw)~='number' then return end
  aimCount=aimCount+1
  env.report(('VEHICLE_AIM_SEEN|%d|n=%d|t=%.2f|age_ms=%s|trail=%.1f/%.1f|camera=%.1f/%.1f|pawn=%.1f|heading=%.1f'
   ..'|look=%.1f'):format(id,n,lastTick,f[13],math.deg(math.atan(vy,vx)),math.deg(math.atan(vz,math.sqrt(vx*vx+vy*vy))),
   camYaw,camPitch,pawnYaw,sent,look))
 end
 local function showShot(text,now)
  local seq=fx('shot',text,now,sound,muzzleAt)
  if type(seq)=='table' then
   serial[seq[1]]=seq[2]
   -- FIX(vehicle-part-pose) #785: play only the barrel the host launched, after shot admission and deduplication.
   -- Depends on: vehicle_shot returning a pair for an accepted launch, not for an impact or a repeat.
   local seat,barrel=text:match('^L|%d+|%d+|(%d+)|(%d+)|')
   if seat then nozzles('fire',seq[1],tonumber(seat),tonumber(barrel),now) end
  end
 end
 local function shot(controller,text)
  -- FIX(vehicle-gun-falling-shell) T3BackEndServer#1449: 104 admits the widest 14-number launch record (100).
  -- Depends on: the host sending no record past 104 (vehicle_weapon.lua announce()).
  if localViewer(controller) and type(text)=='string' and #text>0 and #text<=104 then
   showShot(text,lastTick)
   pcall(sayAim,text)
  end
 end
 local function shape(controller,text)
  if not localViewer(controller) or type(text)~='string' or #text>33 then return end
  local i,r,a,b,l,d=text:match('^([1-9]%d*)|([1-9]%d*)|(%d+)|(%d+)|(%d+)|(%d+)$')
  if not i or #i>8 or #r>8 then return end
  local id,rev=tonumber(i),tonumber(r)
  local weights={tonumber(a),tonumber(b),tonumber(l),tonumber(d)}
  for _,n in ipairs(weights) do if n>100 then return end end
  if text~=('%d|%d|%d|%d|%d|%d'):format(id,rev,table.unpack(weights)) then return end
  local row,c=view.replica(id)
  if not row or row.id~=id or row.role~='grav_cycle' or not valid(c) or row.shapeFailed
     or rev<=(row.shapeRev or 0) then return end
  local ok,why=pcall(deform,c,weights)
  if ok then row.shapeRev,row.panelWeights=rev,weights
  else
   row.shapeFailed=true
   env.report('VEHICLE_MORPH_UNAVAILABLE|'..tostring(why):sub(1,120))
  end
 end
 -- Accept only the server's instance id, never an asset path, position
 -- or input. The actor channel and the controller RPC can arrive either way.
 local pending,effects={},{}
 local padOrders={}
 local function pad(controller,text)
  if not localViewer(controller) or type(text)~='string' or #text>74 then return end
  local id,sign,serial=text:match('^([%w_:-]+)|([+-])([1-9]%d*)$')
  if id and #id<=64 and #serial<=8 then
   local prior=padOrders[id]
   local n=tonumber(serial)
   if prior and (n<prior.n or (n==prior.n and (prior.done or sign=='+'))) then return end
   padOrders[id]={n=n,done=sign=='-'}
   lights('begin',id,lastTick,n,sign=='-')
   anim('pad',id,tonumber(serial),sign=='-',lastTick)
  elseif #text<=64 and text:match('^[%w_:-]+$') then
   lights('begin',text,lastTick) -- hosts predating order cancellation
   anim('pad',text,nil,false,lastTick)
  end
 end
 -- The host's <pad>|<charge> when that order's driver boards (T3BackEndServer#889): TA folds the pad.
 local function board(controller,text)
  if not localViewer(controller) or type(text)~='string' or #text>74 then return end
  local id,serial=text:match('^([%w_:-]+)|([1-9]%d*)$')
  if id and #id<=64 and #serial<=8 then
   local n=tonumber(serial)
   if padOrders[id] and padOrders[id].n==n then padOrders[id].done=true end
   anim('board',id,n,lastTick)
  end
 end
 -- FIX(vehicle-wreck-visual-order) #258
 -- Depends on: the host allocating a fresh fleet ID for each new hull in this match.
 -- Keep recent wrecks across actor/message reordering, separate from real crew and hull state.
 local poses={}
 local wrecked,recentWrecks={},{}
 function view.leanLive(row)
  return not closed and not wrecked[row.id] and not view.destroyed(row) and env.matchLive()
 end
 local function wreck(controller,text)
  if closed and confirmedPilot and same(controller,pc) and text==tostring(confirmedPilot.id) then
   confirmedPilot=nil
  end
  if localViewer(controller) and type(text)=='string' and #text<=8 and text:match('^[1-9]%d*$') then
   local id=tonumber(text)
   if lastExit and lastExit.id==id then endExit() end
   if wrecked[id] then return end
   if #recentWrecks>=64 then wrecked[table.remove(recentWrecks,1)]=nil end
   if boarding.offers then boarding.offers[id]=nil end
   recentWrecks[#recentWrecks+1]=id
   wrecked[id]=true
   pending[id]=nil
   -- FIX(vehicle-exit-view-settle) #1107: the Starter's own record that this hull was wrecked.
   -- Depends on: the host's T3VehicleWreckV1 message reaching wreck() once per hull.
   env.report('VEHICLE_WRECK|'..id)
   local sample=debris('begin',id,lastTick)
   local origin=blast('begin',id,lastTick,poses[id],sample)
   sound('wreck',id,origin,lastTick)
  end
 end
 -- FIX(vehicle-observer-view) backend #932
 -- Depends on: authenticated local controller dispatch, pinned choices and replica priority.
 -- This table is deliberately outside the seat, damage and collision registries.
 local function pose(text)
  if #text>96 or not env.fleet or not env.fleet.observer then return end
  local seat
  if boarding.offers then
   text,seat=text:match('^(.+)|(%l+)$')
   if seat~='none' and seat~='both' and seat~='team' and seat~='passenger' then return end
  end
  local id,role,team,x,y,z,pitch,yaw,roll=text:match(
    '^([1-9]%d*)|([a-z_]+)|([12])|(%-?%d+)|(%-?%d+)|(%-?%d+)|(%-?%d+)|(%-?%d+)|(%-?%d+)$')
  if not id or #id>8 or (role~='grav_cycle' and role~='assault_tank' and role~='scout_flier') then return end
  id,team=tonumber(id),tonumber(team)
  if wrecked[id] then return end
  local dest={tonumber(x),tonumber(y),tonumber(z),tonumber(pitch),tonumber(yaw),tonumber(roll)}
  for i,v in ipairs(dest) do if math.abs(v)>(i<=3 and 2000000 or 360) then return end end
  local r=poses[id]
  if not r then
   local count=0
   for _ in pairs(poses) do count=count+1 end
   if count>=16 then return end
   r={role=role,team=team,at=dest,id=id,observer=true}
   poses[id]=r
  elseif r.role~=role then return
  elseif r.team~=team and not seat then
   -- community_game starts a spectator with no client rules. Plain TA poses still follow the current side.
   if env.player~=false or (env.rows.vehicles.pack or 'TA-VEH')~='TA-VEH' then return end
   r.team=team
  end
  if seat then
   r.team=team
   -- The replica takes over drawing as soon as it binds. Keep its seat hint separately until the next refresh.
   boarding.offers[id]={team=team,role=role,seat=seat,seen=lastTick}
  end
  r.dest,r.seen=dest,lastTick
 end
 local function clearPose(id,r)
  if r.model then pcall(r.model.release) end
  poses[id]=nil
 end
 -- FIX(vehicle-board-observed) T3BackEndServer#1231: a vehicle this Starter knows only from the host's poses (the host's
 -- own model never bound here: GS01 .003 and .004) is offered for boarding as a bound one is: the prompt, and G sends
 -- board|<id>, for the driver's seat or a passenger's. The reach is the host's: within 240 cm across and 240 cm up or
 -- down of the nearest of the role's hull boxes, placed at the drawn pose. The host decides as for every board request
 -- (team, speed, free seat, clear path); nothing new is taken from this side.
 -- Depends on: vehicle_host.lua sending the hull body's place and rotation (T3VehiclePoseV1) to all but its crew; the
 -- role's boxes from env.shapes.world_shapes in that body's frame (vehicle_spawn.lua build()); the host's 240 cm reach
 -- (vehicle_ground.lua hull()); onFoot() asking only when no bound vehicle is in reach.
 local REACH_CM,IDENTITY=240,{position_cm={0,0,0},rotation_xyzw={0,0,0,1}}
 local hullBoxes={}
 local function boxesOf(role)
  if hullBoxes[role]==nil then
   local ok,made=pcall(function()
    return assert(env.shapes.world_shapes(env.rows.roles[role],IDENTITY,env.rows.cm_per_unit))
   end)
   hullBoxes[role]=ok and type(made)=='table' and made or false
  end
  return hullBoxes[role] or nil
 end
 -- The squared distance to the nearest box within reach, or nil.
 local function reach(r,at)
  local boxes,v,shapes=boxesOf(r.role),r.at,env.shapes
  if not boxes then return end
  local q=shapes.rotator_quat({v[4],v[5],v[6]})
  local best
  for _,b in ipairs(boxes) do
   if b.kind=='box' then
    local o=shapes.rotate(q,{b.location.X,b.location.Y,b.location.Z})
    local c={v[1]+o[1],v[2]+o[2],v[3]+o[3]}
    local bq=shapes.quat_mul(q,b.rotation)
    local d={at.X-c[1],at.Y-c[2],at.Z-c[3]}
    local n={c[1],c[2],c[3]}
    for i,e in ipairs({b.extent.X,b.extent.Y,b.extent.Z}) do
     local unit={0,0,0}
     unit[i]=1
     local a=shapes.rotate(bq,unit)
     local k=math.max(-e,math.min(e,d[1]*a[1]+d[2]*a[2]+d[3]*a[3]))
     n[1],n[2],n[3]=n[1]+a[1]*k,n[2]+a[2]*k,n[3]+a[3]*k
    end
    local dx,dy,dz=at.X-n[1],at.Y-n[2],at.Z-n[3]
    if dx*dx+dy*dy<=REACH_CM^2 and math.abs(dz)<=REACH_CM then
     local g=dx*dx+dy*dy+dz*dz
     if not best or g<best then best=g end
    end
   end
  end
  return best
 end
 nearObserved=function(p,team)
  local at=p:K2_GetActorLocation()
  local best,gap
  for id,r in pairs(poses) do
   local allowed=boarding.allowed and boarding.allowed(r,team) or not boarding.allowed and tonumber(r.team)==team
   if r.model and allowed and not wrecked[id] and not view.replica(id) then
    local g=reach(r,at)
    if g and (not gap or g<gap or g==gap and id<best.id) then best,gap=r,g end
   end
  end
  return best
 end
 -- FIX(vehicle-bind-said) T3BackEndServer#1231: a vehicle drawn from poses says why the host's model didn't bind, once
 -- per vehicle and reason, checked every 5 s while it is drawn so, at most 32 lines in a match.
 -- Depends on: env.fleet.why() (vehicle_fleet.lua).
 local whySaid,whyCount={},0
 local function sayWhy(id,r,now)
  -- FIX(test-logging-channel) T3BackEndServer#1512: a Starter on the test channel only.
  -- Depends on: client.lua passing testLogging on as env.test_logging.
  if env.test_logging~=true or not env.fleet.why or whyCount>=32 or (r.whyAt and now<r.whyAt) then return end
  r.whyAt=now+5
  local ok,reason,near=pcall(env.fleet.why,{X=r.at[1],Y=r.at[2],Z=r.at[3]})
  if not ok then reason,near='error',0 end
  local key=id..'|'..tostring(reason)
  if whySaid[key] then return end
  whySaid[key]=true
  whyCount=whyCount+1
  env.report('VEHICLE_BIND_WHY|'..id..'|'..r.role..'|near='..tostring(near)..'|reason='..tostring(reason):sub(1,40))
 end
 local function observers(now)
  for id,r in pairs(poses) do
   local live=not wrecked[id] and now>=r.seen and now-r.seen<=1.5 and localViewer(pc) and env.matchLive()
   if not live or view.replica(id) then
    clearPose(id,r)
   else
    local ok,why=pcall(function()
     if not r.model then r.model=assert(env.fleet.observer(r.role,id)) end
     local alpha=math.min(1,math.max(0,now-(r.updated or now))*14)
     local v=r.at
     for i=1,6 do
      local delta=r.dest[i]-v[i]
      if i>3 then delta=(delta+180)%360-180 end
      v[i]=v[i]+alpha*delta
     end
     r.actor=r.model.observer(world,{X=v[1],Y=v[2],Z=v[3]},{Pitch=v[4],Yaw=v[5],Roll=v[6]})
     if not r.updated then
      if valid(r.actor) then r.actorName=r.actor:GetFullName() end
      env.report('VEHICLE_OBSERVER|draw|'..id..'|'..r.role)
     end
     r.updated=now
     sayWhy(id,r,now)
    end)
    if not ok then
     clearPose(id,r)
     env.report('VEHICLE_OBSERVER_ERROR|'..tostring(why):sub(1,100))
    end
   end
   if live and r.shots then
    for _,record in ipairs(r.shots) do showShot(record.text,now) end
    r.shots=nil
   end
  end
 end
 -- The host can send its first pose and shot in one update. Hold at most that update's four records
 -- on the accepted pose until the next draw. Count each kind once per shot, so a repeated launch
 -- still leaves room for its end and the next shot. A retired pose takes the records with it.
 function view.deferShot(id,n,kind,text)
  local r=poses[id]
  if not r or r.updated or view.replica(id) then return false end
  if not wrecked[id] and env.matchLive() then
   r.shots=r.shots or {}
   if #r.shots<4 then
    for _,record in ipairs(r.shots) do
     if record.n==n and record.kind==kind then return true end
    end
    r.shots[#r.shots+1]={n=n,kind=kind,text=text}
   end
  end
  return true
 end
 -- FIX(vehicle-shot-observer) #674, T3BackEndServer#1378: resolve the vehicle shown to this viewer for effects only.
 -- Depends on: observers() retiring old poses and yielding to a replica, and the observer's own local mesh.
 function view.shotSource(id)
  if closed or wrecked[id] then return end
  local row=view.replica(id)
  if row then return row,row.pawn end
  local r=poses[id]
  if not r or not r.updated or not env.matchLive() then return end
  local a=r.actor
  if valid(a) and same(a:GetWorld(),world) and a.bReplicates==false and a:GetFullName()==r.actorName then
   return r,a
  end
 end
 -- FIX(beowulf-seat-aim) #258 (backend #944)
 -- Depends on: the paired host and Starter matching aim records to the active vehicle ID.
 local aims={}
 local turretShown={} -- vehicle-turret-smooth: each turret's seats as drawn this frame (vehicle_nozzles.lua shown())
 -- FIX(vehicle-shot-from-shown-gun) #674 (backend #926): where a seat's barrel is on the hull as this player shows it,
 -- for drawing that seat's shots from it: the mount data's ray(), as the aiming guide uses it, with the seat's aim.
 -- Depends on: vehicle_mounts ray() returning the barrel's start and its 1-based number for shot numbers 0, 1, ...
 -- (barrel = shot % barrels + 1), seat 1 being the Beowulf gunner; row.hull.body following the vehicle as shown.
 -- FIX(vehicle-nose-drawn) T3BackEndServer#1204 [MUST STAY ACTIVE]: a barrel is where it is drawn: the hull's query
 -- body takes the shown vehicle's attitude (the look's lean on top of the hull's) for the ray alone and is put back;
 -- its boxes never keep it.
 -- Depends on: row.actor.RootComponent carrying the drawn attitude (the host's model, or pilotPose for a local pilot)
 -- in the frame the body uses (vehicle_station.lua mirrors one onto the other for every other row).
 local function drawn(row,...)
  local body,c=row.hull.body,valid(row.actor) and row.actor.RootComponent
  -- FIX(vehicle-local-row-refresh) T3FrontEndClient#869 [MUST STAY ACTIVE]: reject a suspect aiming pose.
  -- Depends on: fleet.lookup marking only a retained local row with rotationMiss.
  local shown=not row.rotationMiss and valid(c) and c.RelativeRotation
  if not shown then return ray(...) end
  -- FIX(vehicle-pack-seat-frame) T3FrontEndClient#258
  -- Depends on: vehicle_model.bodyRotation returning the shown orientation in the common query frame.
  if row.model and row.model.bodyRotation then shown=row.model.bodyRotation(shown) end
  local r=body.RelativeRotation
  local was={Pitch=r.Pitch,Yaw=r.Yaw,Roll=r.Roll}
  body:K2_SetRelativeRotation({Pitch=shown.Pitch,Yaw=shown.Yaw,Roll=shown.Roll},false,{},true)
  local out=table.pack(pcall(ray,...))
  body:K2_SetRelativeRotation(was,false,{},true)
  if not out[1] then error(out[2],0) end
  return table.unpack(out,2,out.n)
 end
 muzzleAt=function(row,seat,barrel)
  if closed or not ray or type(row)~='table' or (seat~=0 and seat~=1)
     or math.type(barrel)~='integer' or barrel<1 then return end
  if row.observer then
   -- The observer's mesh root already has the displayed pose. It has no collision hull to turn.
   local current,a=view.shotSource(row.id)
   if current~=row or not valid(a.RootComponent) then return end
   local _,start,_,b=ray(row.role,seat==1,a.RootComponent,barrel-1,1,turretShown[row.id] or aims[row.id],true)
   if b==barrel then return start end
   return
  end
  if type(row.hull)~='table' or not valid(row.hull.body) then return end
  -- vehicle-turret-smooth: from the turret as drawn (vehicle_nozzles.lua shown()), else the host's aim.
  local _,start,_,b=drawn(row,row.role,seat==1,row.hull.body,barrel-1,1,turretShown[row.id] or aims[row.id])
  if start and b==barrel then return {X=start.X,Y=start.Y,Z=start.Z} end
 end
 -- FIX(vehicle-turret-smooth) T3BackEndServer#944: each seat's turret limits and rates as the host takes them
 -- (vehicle_weapon.lua profileOf(): vehicle_hover.lua turns() for the role, with turretPitch() to hold the pitch on
 -- the hull), and this player's own driver seat turned by the host's law (vehicle_weapon.lua advance()) on the look
 -- this Starter sends (vehicle_driver.lua turretLook()). No limit or rate of its own.
 -- Depends on: env.hoverFactory being the host's (vehicle_runtime.lua); vehicle_mounts.lua step() as the host's;
 -- row.hull.body being the driven ride's query body, leaned by the hull's own attitude.
 local hulls={}
 local function seatTurns(role,seat)
  if hulls[role]==nil then
   local ok,made=pcall(env.hoverFactory,role,nil,env.rows and env.rows.cm_per_unit)
   hulls[role]=ok and type(made)=='table' and type(made.turns)=='function' and made or false
  end
  local h=hulls[role]
  local t=h and h.turns(seat)
  if t then return {low=t.low,high=t.high,yawRate=t.yawRate,pitchRate=t.pitchRate,clamp=h.turretPitch} end
 end
 local function turnRate(id,seat)
  local row=view.replica(id) or poses[id]
  if type(row)=='table' and type(row.role)=='string' then
   return seatTurns(row.role,seat=='driver' and 'driver' or 'gunner:1')
  end
 end
 local WHOLE=1000 -- seconds: any turn is done within it, so step() gives where the look leads
 local function ownTurret(row,passenger)
  if passenger or type(row)~='table' or type(turnStep)~='function' or not view.turretLook then return end
  local id,look=view.turretLook()
  if id~=row.id or type(look)~='table' or not valid(row.pawn) or not valid(row.hull.body) then return end
  local p=seatTurns(row.role,'driver')
  if not p then return end
  local hull=row.pawn:K2_GetActorRotation()
  local v={Pitch=look.Pitch,Yaw=look.Yaw}
  local profile=p
  if p.clamp then
   v.Pitch=p.clamp(v.Pitch,p.low,p.high,hull.Pitch,(tonumber(v.Yaw) or 0)-(tonumber(hull.Yaw) or 0))
   profile={low=-90,high=90,yawRate=p.yawRate,pitchRate=p.pitchRate}
  end
  local body=row.hull.body
  return {id=id,step=function(state,dt) return turnStep(profile,state,body,v,dt) end,
          target=function(state) return turnStep(profile,state,body,v,WHOLE) end}
 end
 local function spawned(controller,text,tag)
  if tag=='t3vehicleposev1' then
   -- FIX(vehicle-cycle-lean-view) #1119: a bank never creates a vehicle or updates a seat or pose.
   -- Depends on: a current hull or accepted observer pose, and vehicle_nozzles expiring missed releases.
   if type(text)=='string' and text:sub(1,5)=='lean|' then
    if #text>16 or not localViewer(controller) then return end
    local hull,side=text:match('^lean|([1-9]%d*)|(%-?%d)$')
    if not hull or #hull>8 or (side~='-1' and side~='0' and side~='1') then return end
    local id=tonumber(hull)
    local row=not wrecked[id] and (view.replica(id) or poses[id])
    if row and row.role=='grav_cycle' then
     row.lean,row.leanAt=tonumber(side),lastTick
    end
    return
   end
   if type(text)=='string' and text:sub(1,4)=='aim|' then
    if #text>48 or not localViewer(controller) then return end
    local id,y,p,z,r=text:match('^aim|([1-9]%d*)|(%-?%d+)|(%-?%d+)|(%-?%d+)|(%-?%d+)$')
    if not id or #id>8 then return end
    id,y,p,z,r=tonumber(id),tonumber(y),tonumber(p),tonumber(z),tonumber(r)
    if wrecked[id] or math.abs(y)>18000 or math.abs(z)>18000 then return end
    local row=view.replica(id) or poses[id]
    local role=row and env.rows and env.rows.roles and env.rows.roles[row.role]
    local seat=role and role.mounted_model and role.mounted_turns and role.mounted_turns[1].seat
    local function within(value,which,low,high)
     if seat==which then
      local limit=seatTurns(row.role,which)
      if not limit then return false end
      low,high=math.floor(limit.low*100+.5),math.floor(limit.high*100+.5)
     end
     return low<=value and value<=high
    end
    if not within(p,'driver',-2747,2747) or not within(r,'gunner:1',-4120,6317) then return end
    aims[id]={driver={yaw=y/100,pitch=p/100},gunner={yaw=z/100,pitch=r/100},expires=lastTick+1}
    return
   end
   if localViewer(controller) and type(text)=='string' then pose(text) end
   return
  end
  if not localViewer(controller) or type(text)~='string' or #text>8 or not text:match('^[1-9]%d*$') then return end
  local id=tonumber(text)
  if wrecked[id] then return end
  local count=0
  for _ in pairs(pending) do count=count+1 end
  if count<8 and not pending[id] then
   pending[id]=lastTick+1.25
   anim('spawn',id,lastTick)
  end
 end
 -- FIX(vehicle-spawn-clips) #258: only the deployment message starts the clock, never a pose or a rebind.
 -- Depends on: T3VehicleSpawnV1 using the same unique hull ID as the replica and observer records.
 local function spawnedModel(id)
  if not wrecked[id] and localViewer(pc) and env.matchLive() then return view.replica(id) or poses[id] end
 end
 local function startEffect(row)
  -- Borrow the short jet ignition asset, never the player's component.
  local function ignition(p)
   if not valid(p) or not same(p:GetWorld(),world) or not env.infantry(p) then return end
   local c=p.JetpackNiagaraStart
   if valid(c) and same(c:GetWorld(),world) and same(c:GetOwner(),p)
      and c:GetClass():GetFullName()=='Class /Script/Niagara.NiagaraComponent' then
    local asset=c:GetAsset()
    if valid(asset) and asset:GetClass():GetFullName()=='Class /Script/Niagara.NiagaraSystem' then return asset end
   end
  end
  local asset=ignition(pc.Pawn)
  if not asset then
   for _,p in ipairs(FindAllOf('ValCharacter') or {}) do
    asset=ignition(p)
    if asset then break end
   end
  end
  if not asset then return end
  local lib=StaticFindObject('/Script/Niagara.Default__NiagaraFunctionLibrary')
  if not valid(lib) then return end
  local car=row.pawn
  local effect=lib:SpawnSystemAtLocation(world,asset,car:K2_GetActorLocation(),car:K2_GetActorRotation(),
                       {X=1,Y=1,Z=1},true,true,0,true)
  if valid(effect) and same(effect:GetWorld(),world) then return effect end
 end
 local function expire(now)
  for id,fx in pairs(effects) do
   if not now or wrecked[id] or now>=fx.untilTime then
    effects[id]=nil
    pcall(function()
     if valid(fx.component) and same(fx.component:GetWorld(),world) then fx.component:Deactivate() end
    end)
   end
  end
 end
 local function deployment(now)
  if now<lastTick then pending={};expire();return end
  expire(now)
  for id,deadline in pairs(pending) do
   if now>=deadline or not localViewer(pc) then pending[id]=nil
   else
    local row=view.replica(id)
    if row and row.id==id then
     pending[id]=nil
     if not row.appeared then
      row.appeared=true
      sound('wake',row)
      local ok,c=pcall(startEffect,row)
      if ok and c then effects[id]={component=c,untilTime=now+1}
      elseif not ok then env.report('VEHICLE_SPAWN_FX_UNAVAILABLE|'..tostring(c):sub(1,120)) end
     end
    end
   end
  end
 end
 local riderState,riderId
 -- FIX(vehicle-fire-state) backend #926
 -- Depends on: the current seat, fresh hull receipt and chase camera. Keep
 -- these local status lines separate from commands and report each once per ride.
 local fireStates={}
 local function fireState(code)
  if not fireStates[code] then
   fireStates[code]=true
   pcall(env.report,'VEHICLE_FIRE_STATE|'..code)
  end
 end
 -- Do not fire through menus, a camera handoff or an unconfirmed seat.
 -- The host owns the weapon, muzzle, aim and cooldown. Send only the ride ID.
 local function focusedFire(row)
  if not valid(clock) then return nil,'input_error' end
  if clock:IsGamePaused(world)~=false then return nil,'paused' end
  if not view.chaseActive or not view.chaseActive(pc,row) then return nil,'camera' end
  if pressed(use) then return nil,'leaving' end
  return pressed(trigger)
 end
 -- Lets go of the Grav Cycle's trigger, once, if a 'fire' went since the last release.
 local function letGo()
  if pulling then
   env.report('VEHICLE_ACTION|stop|'..pulling)
   pulling=nil
  end
 end
 -- FIX(vehicle-guns-setting) backend #926: with the lobby's vehicle guns off, no seat fires: no request, no aim
 -- guide and no fire hint or warning.
 -- Depends on: env.vehicle_rules.guns from the match's client rules (none: on, as an older host has guns).
 local function gunsOff() return type(env.vehicle_rules)=='table' and env.vehicle_rules.guns=='off' end
 local function fire(row,passenger,enabled,seated,now)
  if now<lastTick then nextFire,armedFire,pulled=now,false,-math.huge;letGo();return false end
  if gunsOff() then
   letGo()
   armedFire=false
   return false
  end
  if not seated then
   letGo()
   if next(fireStates) then fireStates={} end
   armedFire=false
   return false
  end
  local reason
  holding=holds and holds(row.role,passenger) or false
  if not enabled then reason='controls'
  elseif exiting then reason='leaving'
  elseif passenger and row.role~='assault_tank' then reason='no_weapon'
  elseif not weapons then reason='no_mounts'
  elseif not reading then reason='no_hull'
  elseif reading.hp<=0 then reason='destroyed'
  else
   local success,down,blocked=pcall(focusedFire,row)
   if not success or down==nil then reason=blocked or 'input_error'
   elseif not down then
    letGo()
    armedFire=true
    fireState('armed')
    return true
   elseif not armedFire then
    fireState('release')
    return true,'Release fire to arm'
   else
    if holding then
     if pulling and pulling~=row.id then letGo() end
     if (not pulling and now>=pulled+GAP) or (pulling and now>=nextFire) then
      nextFire,pulled,pulling,due=now+RENEW,now,row.id,0
      env.report('VEHICLE_ACTION|fire|'..row.id)
      fireState('sent')
     end
    elseif now>=nextFire then
     nextFire=now+1.4
     due=0
     env.report('VEHICLE_ACTION|fire|'..row.id)
     fireState('sent')
    end
    return true
   end
  end
  armedFire=false
  letGo()
  fireState(reason)
  if reason=='no_hull' then return false,'Waiting for hull confirmation' end
  if reason=='input_error' then return false,'Weapon input unavailable' end
  if reason=='camera' then return false,'Waiting for chase camera' end
  return false,fireMessages[reason]
 end
 -- FIX(vehicle-chase-disc) backend #932, Starter #258, #748
 -- Depends on: remembering our infantry before possession, and every first-person weapon
 -- visual attaching under its GetGunMesh1P. Ownership, not asset names, so any weapon is covered.
 local infantryBody,hidden,scanAt,scanned=nil,{},0,false
 -- Our own first-person gun: the remembered infantry body's GetGunMesh1P, in this world,
 -- still controlled by us. Anything attached under it is a first-person weapon visual,
 -- whichever weapon or effect asset it is, and whoever spawned it.
 -- #860: a recovered seat borrows only the same infantry identity. Read its gun afresh.
 local resumedBody,infantryState
 local function sameInfantry(saved)
  local body=saved.body
  return valid(body) and env.infantry(body) and same(body:GetWorld(),world)
     and body:GetFullName()==saved.name and same(body.RootComponent,saved.root)
     and (not valid(body.Controller) or same(body.Controller,pc))
     and (not valid(body.PlayerState) or same(body.PlayerState,saved.state))
 end
 local function ownGunBody()
  return valid(infantryBody) and same(infantryBody:GetWorld(),world)
     and (not resumedBody or sameInfantry(resumedBody))
     and (not valid(infantryBody.PlayerState) or same(infantryBody.PlayerState,infantryState))
     and (not valid(infantryBody.Controller) or same(infantryBody.Controller,pc))
 end
 local function ourGun()
  if not ownGunBody() then return end
  local gun=infantryBody:GetGunMesh1P()
  if not ownGunBody() then return end
  if not valid(gun) then return nil,true end
  if same(gun:GetWorld(),world) then return gun end
 end
 local function under(c,gun)
  for _=1,10 do
   if not valid(c) then return false end
   c=c:GetAttachParent()
   if same(c,gun) then return true end
  end
  return false
 end
 local checked,gunWarning
 -- A bad component must not prevent its siblings from being hidden or restored.
 local function gunCall(fn,...)
  local ok,result=pcall(fn,...)
  if ok then return result end
  if not gunWarning then
   gunWarning=true
   pcall(env.report,'VEHICLE_GUN_EFFECTS_UNAVAILABLE|'..tostring(result):sub(1,120))
  end
 end
 local function attached(gun)
  local function childCount(parent) return parent:GetNumChildrenComponents() end
  local function childAt(parent,n,gun)
   local child=parent:GetChildComponent(n)
   if valid(child) and same(child:GetWorld(),world) and not same(child,gun) then return child end
  end
  local found,queue,depth={}, {gun}, {0}
  local i=1
  while queue[i] and #found<256 do
   local parent,level=queue[i],depth[i]
   i=i+1
   local count=gunCall(childCount,parent)
   if type(count)=='number' and count>0 and level<8 then
    for n=0,math.min(count,64)-1 do
     local child=gunCall(childAt,parent,n,gun)
     if child then
      found[#found+1]=child
      queue[#queue+1],depth[#depth+1]=child,level+1
     end
    end
   end
  end
  return found
 end
 -- Recheck after visibility and attachment reads. Only an unreadable gun is uncertain.
 local function gunChild(c,gun)
  if not valid(c) or not same(c:GetWorld(),world) or not under(c,gun) then return false end
  local current,missing=ourGun()
  if missing then return nil end
  -- The gun getter can transfer the attachment while we are reading it.
  return same(current,gun) and valid(c) and same(c:GetWorld(),world) and under(c,gun) and ownGunBody()
 end
 local function hideChild(c,gun)
  if not c:IsVisible() then return end
  local address=c:GetAddress()
  -- A getter can stop the service. Cleanup must still be able to restore our own gun.
  if address and gunChild(c,gun) and not closed then
   -- A native call may throw after the write. Keep cleanup only if it hid the child.
   local ok,why=pcall(function() c:SetVisibility(false,false) end)
   if ok or not c:IsVisible() then hidden[address]={c=c,gun=gun,body=infantryBody} end
   if not ok then error(why,0) end
  end
 end
 local function sameChild(r,address)
  return same(r.body,infantryBody) and valid(r.c) and r.c:GetAddress()==address
 end
 local function restoreChild(r,address)
  if not sameChild(r,address) then return true end
  if valid(pc.Pawn) and env.infantry(pc.Pawn) and not same(pc.Pawn,r.body) then return true end
  local ours=gunChild(r.c,r.gun)
  if ours then r.c:SetVisibility(true,false) end
  return ours~=nil
 end
 local function restoreGun()
  local count=0
  for address,r in pairs(hidden) do
   count=count+1
   -- One retry on the next non-chase tick. On close there is no next tick.
   local done=gunCall(restoreChild,r,address)
   if not done and scanned and closed then done=gunCall(restoreChild,r,address) end
   if done or not scanned or closed then hidden[address]=nil end
  end
  -- One line per ride: how many first-person gun visuals were hidden, for in-game checks.
  if scanned then pcall(env.report,'VEHICLE_GUN_EFFECTS_HIDDEN|'..count) end
  scanAt,scanned=0,false
 end
 local function gunEffects(row,now)
  if not row or not view.chaseActive or not view.chaseActive(pc,row) then
   if next(hidden) or scanned then restoreGun() end
   if admitted() and env.infantry(pc.Pawn) then infantryBody,infantryState,resumedBody=pc.Pawn,pc.PlayerState,nil end
   return
  end
  if now<scanAt and now>=scanAt-.2 then return end
  scanAt=now+.2
  if not checked then
   env.signature('/Script/Valhalla.ValCharacter:GetGunMesh1P',{{'ReturnValue','ObjectProperty',0}})
   env.signature('/Script/Engine.SceneComponent:GetNumChildrenComponents',{{'ReturnValue','IntProperty',0}})
   env.signature('/Script/Engine.SceneComponent:GetChildComponent',{{'ChildIndex','IntProperty',0},{'ReturnValue','ObjectProperty',8}})
   env.signature('/Script/Engine.SceneComponent:IsVisible',{{'ReturnValue','BoolProperty',0}})
   env.signature('/Script/Engine.SceneComponent:SetVisibility',{{'bNewVisibility','BoolProperty',0},{'bPropagateToChildren','BoolProperty',1}})
   checked=true
  end
  local gun=ourGun()
  if not gun then return end
  if not scanned then
   -- Immediate re-entry may keep the same hidden children. Never carry a different gun over.
   for address,r in pairs(hidden) do
    -- Drop confirmed mismatches only. A failed read leaves cleanup for the next exit.
    if gunCall(same,r.gun,gun)==false or gunCall(sameChild,r,address)==false
       or gunCall(gunChild,r.c,r.gun)==false then hidden[address]=nil end
   end
  end
  scanned=true
  for _,c in ipairs(attached(gun)) do gunCall(hideChild,c,gun) end
 end
 -- FIX(vehicle-own-hull-sight) T3BackEndServer#1138: in this Starter only, the hull this player rides lets the
 -- Visibility channel (ECC_Visibility, 3) through, from the seat's confirmation until the ride ends in any way (exit,
 -- wreck, death, another hull, a new hull, a stop of the vehicles, a new map). Each part of the hull (row.pawn) and of
 -- its model (row.actor) that blocked or overlapped the channel ignores it, and gets back exactly the response it had:
 -- only onto the same live part of the same live actor, and only while it still ignores the channel as it was left.
 -- Nothing else changes: no other hull or player, no wall, no range, no angle, no visibility.
 -- Depends on: (inferred, not read) the game's enemy marker check (the body's ValPingComponent enemy check) starting at
 -- the rider's body and tracing EnemyCheckTraceChannel=3 as ECC_Visibility. The property's type is not read; were it
 -- an ETraceTypeQuery, 3 would be another channel and this would change nothing (#1138: read the type first then).
 -- Depends on: collision responses not replicating (UPrimitiveComponent.BodyInstance), so the host and every other
 -- player keep the hull as it is; the host owning every hit, aim and seat (this Starter sends ride ids and the control
 -- rotation only); vehicle_station.lua's driverRow() and passengerRow() naming the ridden hull and its model.
 local VISIBILITY,IGNORE=3,0
 local sight,sightClass,sightBroken={parts={}},nil,false
 local function ident(o)
  local ok,address,name=pcall(function() return o:GetAddress(),o:GetFullName() end)
  if ok then return address,name end
 end
 local function still(o,address,name)
  if not valid(o) then return false end
  local a,n=ident(o)
  return a~=nil and a==address and n==name
 end
 local function element(e)
  if type(e)=='userdata' or type(e)=='table' then
   local ok,get=pcall(function() return e.get end)
   if ok and type(get)=='function' then return e:get() end
  end
  return e
 end
 -- One part back to the response it had. False when it is not the same live part of the same live actor here.
 local function giveBack(r)
  local ok,done=pcall(function()
   if not (still(r.actor,r.actorAddress,r.actorName) and still(r.part,r.address,r.name)
           and same(r.part:GetWorld(),world) and still(r.part:GetOwner(),r.actorAddress,r.actorName)) then return false end
   if r.part:GetCollisionResponseToChannel(VISIBILITY)~=IGNORE then return false end
   r.part:SetCollisionResponseToChannel(VISIBILITY,r.before)
   return true
  end)
  return ok and done==true
 end
 local function giveSightBack()
  local parts=sight.parts
  sight={parts={}}
  for _,r in ipairs(parts) do giveBack(r) end
 end
 local function seeThrough(row,now)
  local hull,model=row.pawn,row.actor
  local okAddress,address=pcall(function() return hull:GetAddress() end)
  assert(okAddress and address~=nil and valid(hull) and same(hull:GetWorld(),world),'no live hull')
  -- Another hull: the last one gets its own back, or nothing if gone.
  if sight.address~=nil and sight.address~=address then giveSightBack() end
  if sight.address==address and sight.next and now<sight.next and now>=sight.next-.2 then return end
  -- The full name only every 0.2 s: the same vehicle spawned again at the old address has a new name.
  local _,name=ident(hull)
  assert(name~=nil,'no live hull')
  if sight.name~=nil and sight.name~=name then giveSightBack() end
  sight.address,sight.name=address,name
  sight.next=now+.2
  if not sightClass then
   env.signature('/Script/Engine.Actor:K2_GetComponentsByClass',{{'ComponentClass','ClassProperty',0},{'ReturnValue','ArrayProperty',8}})
   env.signature('/Script/Engine.PrimitiveComponent:GetCollisionResponseToChannel',{{'Channel','ByteProperty',0},{'ReturnValue','ByteProperty',1}})
   env.signature('/Script/Engine.PrimitiveComponent:SetCollisionResponseToChannel',{{'Channel','ByteProperty',0},{'NewResponse','ByteProperty',1}})
   sightClass=StaticFindObject('/Script/Engine.PrimitiveComponent')
   assert(valid(sightClass),'no PrimitiveComponent class')
  end
  local actors={}
  for _,actor in ipairs({hull,model}) do
   if valid(actor) and same(actor:GetWorld(),world) then
    local a,n=ident(actor)
    if a~=nil then actors[#actors+1]={actor=actor,address=a,name=n} end
   end
  end
  -- A part of an actor that is no longer this ride's (a model the fleet replaced) gets its own back now.
  local kept={}
  for _,r in ipairs(sight.parts) do
   local ours=false
   for _,x in ipairs(actors) do if r.actorAddress==x.address and r.actorName==x.name then ours=true end end
   if ours then kept[#kept+1]=r else giveBack(r) end
  end
  sight.parts=kept
  for _,x in ipairs(actors) do
   local found=x.actor:K2_GetComponentsByClass(sightClass) or {}
   for i=1,math.min(#found,64) do
    local part=element(found[i])
    if valid(part) and still(part:GetOwner(),x.address,x.name) then
     local pa,pn=ident(part)
     local response=part:GetCollisionResponseToChannel(VISIBILITY)
     assert(response==0 or response==1 or response==2,'unknown collision response')
     if pa~=nil and response~=IGNORE then
      local r
      for _,s in ipairs(sight.parts) do if s.address==pa and s.name==pn then r=s end end
      if not r and #sight.parts<128 then
       r={part=part,address=pa,name=pn,actor=x.actor,actorAddress=x.address,actorName=x.name,before=response}
       sight.parts[#sight.parts+1]=r
      end
      if r then
       part:SetCollisionResponseToChannel(VISIBILITY,IGNORE)
       -- A fault only: a live part of this hull that did not take the setting. Once per hull.
       if part:GetCollisionResponseToChannel(VISIBILITY)~=IGNORE and not sight.unset then
        sight.unset=true
        pcall(env.report,'VEHICLE_HULL_SIGHT|unset|'..tostring(pn):sub(1,120))
       end
      end
     end
    end
   end
  end
 end
 -- riding: the confirmed row of a live, unwrecked ride, or nil. A failure gives everything back and stops for good.
 local function hullSight(riding,now)
  if not riding or sightBroken then
   if sight.address~=nil or #sight.parts>0 then giveSightBack() end
   return
  end
  local ok,why=pcall(seeThrough,riding,now)
  if not ok then
   sightBroken=true
   giveSightBack()
   pcall(env.report,'VEHICLE_HULL_SIGHT|error|'..tostring(why):sub(1,120))
  end
 end
 -- FIX(vehicle-exit-view-own-body) T3FrontEndClient#749: twice a second, on foot in first person, the flag the game
 -- gives this player's own body (Mesh.bOwnerNoSee), for the exit view's check (vehicle_view.lua checkEyes()). Never
 -- while the view module is at work, nor in a vehicle: the value is the game's own, not one after our switches.
 -- Depends on: vehicle_view.lua's view.busy(); env.infantry; TopPlayerController.IsThirdPerson.
 -- A player hosting a listen server has no value here (a remote player controller only): only the camera distance
 -- decides their exit. A read that never succeeds writes no line of its own; the exit line then ends on_foot=?.
 local foot,footAt
 local function footFlag(now)
  if footAt and now>=footAt and now<footAt+.5 then return end
  footAt=now
  if view.busy and view.busy() then return end
  if not (valid(pc) and same(pc:GetWorld(),world) and pc:IsLocalPlayerController() and not pc:HasAuthority()) then return end
  local p=pc.Pawn
  if not (valid(p) and env.infantry(p) and p.bInitialized and same(p.Controller,pc) and same(pc:GetViewTarget(),p)) then
   return
  end
  env.signature('/Script/Topaz.TopPlayerController:IsThirdPerson',{{'ReturnValue','BoolProperty',0}})
  if pc:IsThirdPerson()~=false then return end
  local v=p.Mesh.bOwnerNoSee
  if type(v)=='boolean' then foot=v end
 end
 function view.onFoot() return foot end
 -- FIX(vehicle-driver-restart) #860: keep the identity, never the old model, input or hull components.
 -- Depends on: a clean runtime stop, fleet.pilot's autonomous pawn checks and the host's 15 s seat deadline.
 local function remember(row,now)
  local read,former=pcall(function()
   if valid(infantryBody) and same(infantryState,boundState) then
    if resumedBody then return sameInfantry(resumedBody) and resumedBody end
    local saved={body=infantryBody,name=infantryBody:GetFullName(),root=infantryBody.RootComponent,state=boundState}
    if sameInfantry(saved) then return saved end
   end
  end)
  return {world=world,gs=env.gs,pc=pc,state=boundState,pawn=bound,root=bound.RootComponent,former=read and former,
          name=bound:GetFullName(),id=row.id,team=row.team,role=row.role,at=now}
 end
 local function stillDriving(r,now)
  local p=r.pawn
  return now>=r.at and now<r.at+15 and same(r.world,world) and same(r.gs,env.gs) and env.matchLive()
     and same(r.pc,pc) and admitted() and same(r.state,pc.PlayerState) and r.state.r_TeamId==r.team
     and same(p,pc.Pawn) and same(p,pc.AcknowledgedPawn) and same(p,r.state.PawnPrivate)
     and p:GetFullName()==r.name and same(p.RootComponent,r.root) and same(p.CapsuleComponent,r.root)
     and p.bReplicates==true and p:GetLocalRole()==2 and not valid(r.root:GetAttachParent())
     and same(r.root:GetOwner(),p) and p:GetClass():GetFullName()=='Class /Script/Engine.Character'
     and not env.infantry(p) and not wrecked[r.id] and not view.destroyed(r)
     and same(pc.Pawn,p) and same(pc.AcknowledgedPawn,p) and same(pc.PlayerState,r.state)
     and same(r.state.PawnPrivate,p) and same(p.Controller,pc) and same(p.PlayerState,r.state)
 end
 local function restartPilot()
  local r=confirmedPilot
  if not closed or not r then return end
  local ok,held=pcall(function()
   -- A second clean stop can interrupt the first scan. Keep the original deadline.
   if restoringAt then return stillDriving(r,restoringAt) end
   return not exiting and not boundLost and boundRow and boundRow.id==r.id and boundRow.role==r.role
      and boundRow.team==r.team and same(boundRow.pawn,r.pawn) and stillDriving(r,lastTick)
  end)
  if ok and held then return r end
  confirmedPilot=nil
 end
 local function resume(r,now)
  if stillDriving(r,now) and env.fleet.pilot(pc,r.pawn,r.id,r.team,r.role) then return r end
 end
 local function tick(now)
  if now<lastTick then serial={};padOrders={};aims={};boarding.reportUntil={} end
  if boarding.offers then
   for id,r in pairs(boarding.offers) do if now<r.seen or now-r.seen>1.5 then boarding.offers[id]=nil end end
  end
  for id,a in pairs(aims) do if wrecked[id] or now>=a.expires then aims[id]=nil end end
  local owner=valid(pc) and admitted()
  -- A short possession gap is normal. Drop the receipt on a new life,
  -- changed team, time reset, or an expired initial binding window.
  if request and (now<lastTick or now>=request.untilTime or not valid(pc)
     or not same(pc.PlayerState,request.state) or request.team~=pc.PlayerState.r_TeamId
     or pc.PlayerState.r_bDead~=false or pc.PlayerState.bIsSpectator or pc.PlayerState.bOnlySpectator
     or (valid(pc.Pawn) and env.infantry(pc.Pawn) and not same(pc.Pawn,request.pawn))) then
   request=nil
  end
  -- vehicle-view-switch: a boarding hold lasts while its request, or the seat the host gave for it, waits; then the
  -- view is the pawn's, as the engine would have made it.
  local boarding=view.viewHold.get(pc)
  if boarding and boarding.why=='board' and not request
     and not (view.awaiting(pc,pc.Pawn,now) and pc.PlayerState.r_bDead==false) then
   view.viewHold.give(pc,valid(pc.Pawn) and pc.Pawn or nil)
  end
  -- vehicle-station-stop: the hold ends on time, on a new body, a time reset or when the player is no longer admitted.
  if held and (now>=held.untilTime or now<lastTick or not owner or not same(pc.Pawn,held.pawn)) then release() end
  local ok=owner and not pc.bShowMouseCursor and (held~=nil or not pc:IsMoveInputIgnored()) and not pc:IsLookInputIgnored()
  pcall(footFlag,now)
  local restarting=env.restartPilot
  if restarting then
   env.restartPilot=nil
   local read,seat=pcall(resume,restarting,now)
   restarting=read and seat
   if restarting then confirmedPilot,restoringAt=restarting,now end
  end
  local action,pawn,id,boost=view.tick(pc,now,ok)
  if next(poses) then observers(now) end
  if next(pending) or next(effects) then deployment(now) end
  -- Keep a bound occupant seated through menus, but never grant movement
  -- from this message. Loss of replication or of the Starter expires it.
  local row=owner and view.driverRow(pc)
  local passenger=owner and not row and view.passengerRow and view.passengerRow(pc)
  row=row or passenger
  -- FIX(vehicle-ride-lines) T3BackEndServer#1651: the local ride's timed test-channel lines (vehicle_shot_log.lua),
  -- nothing on stable. Depends on: view.shotLog loaded only on the test channel.
  if env.test_logging==true then view.shotLog('ride',row,passenger~=nil and passenger~=false,now) end
  if restarting and not row and not action then
   -- A visible hull can still have a refused movement mode. Check drive readiness and
   -- leave only the same, still acknowledged seat after the station has tried to restore it.
   local read,held=pcall(function()
    local visible=view.lookup(restarting.pawn)
    if visible and (visible.id~=restarting.id or visible.team~=restarting.team
       or visible.role~=restarting.role or not same(visible.pawn,restarting.pawn)) then return false end
    return not view.driverRow(pc) and stillDriving(restarting,now)
   end)
   if read and held then env.report('VEHICLE_ACTION|exit|'..restarting.id) end
  end
  if restarting then
   local saved=restarting.former
   if saved and row and not passenger and row.id==restarting.id and row.role==restarting.role
      and row.team==restarting.team and same(row.pawn,restarting.pawn)
      and gunCall(sameInfantry,saved) and gunCall(stillDriving,restarting,now) then
    infantryBody,infantryState,resumedBody=saved.body,saved.state,saved
   end
   confirmedPilot,restoringAt=nil,nil
  end
  local seated=row and row==boundRow and same(bound,pc.Pawn) and same(boundState,pc.PlayerState)
  if seated then boundLost=nil end
  if refusal and (not seated or now<lastTick or now>=untilTime or action=='exit') then refusal=nil;due=0 end
  if bound and not seated then
   -- vehicle-seat-confirm: no row for a moment, same body and state: still bound, for SEAT_GAP s at most.
   local brief=not row and same(bound,pc.Pawn) and same(boundState,pc.PlayerState) and now>=lastTick
      and now<(boundLost or now)+SEAT_GAP
   if brief then boundLost=boundLost or now else
    if view.leanOffer and boundRow then view.leanOffer(boundRow,'end') end
    bound,boundRow,boundState,boundLost=nil,nil,nil,nil;due=0
   end
  end
  if reading and (not seated or now>=expires or now<lastTick) then reading=nil;due=0 end
  if riderState and (not owner or not same(riderState,pc.PlayerState) or now<lastTick) then
   riderState,riderId=nil,nil
  end
  env.seatInput(owner and (row or bound),false,now)
  local leaving=ok and passenger and pressed(use)
  if leaving and exitArmed and seated then
   action,pawn,id='exit',pc.Pawn,row.id
  end
  exitArmed=ok and passenger and not leaving
  -- FIX(vehicle-seat-switch) T3BackEndServer#1450: from a confirmed seat of a vehicle with two seats, a fresh press of
  -- the other seat's key asks for it. The host's receipt for the new seat binds it as a board does (orderReply(): the
  -- same vehicle id, another body); a refusal changes nothing here. Only when the host says seat changes are on
  -- (vehicle.seat_switch): an older host, or one with them off, never gets a seat word.
  -- Depends on: the Starter's parser keeping the ride; the host sending vehicle.seat_switch in every vehicle match.
  local other=passenger and 'seat_driver' or 'seat_passenger'
  local spec=row and env.rows.roles and env.rows.roles[row.role]
  local twoSeats=row and env.vehicle_rules and env.vehicle_rules.seat_switch=='on'
     and (row.role=='grav_cycle' or row.role=='assault_tank') and not (spec and spec.driver_only)
  local seatDown=keys.seats[other] and pressed(keys.seats[other])
  if ok and seated and twoSeats and not exiting and action~='exit' and not view.destroyed(row) and seatDown
     and keys.seatArmed then
   request={pawn=pc.Pawn,state=pc.PlayerState,team=row.team,role=row.role,id=row.id,untilTime=now+15,seat=row.id}
   env.report('VEHICLE_ACTION|'..other..'|'..row.id)
  end
  keys.seatArmed=ok and seated and twoSeats and not seatDown
  if ammo and (not seated or passenger or now<lastTick or now>=ammo.expires or action=='exit') then ammo=nil;due=0 end
  if not seated then exiting=false end
  if action=='exit' then exiting=true end
  gunCall(gunEffects,row,now)
  -- vehicle-own-hull-sight: a confirmed seat in a hull that is not wrecked; anything else gives the hull's sight back.
  local riding=seated and row and not wrecked[row.id] and not view.destroyed(row) and not (reading and reading.hp<=0)
  hullSight(riding and row or nil,now)
  local showFire,localWarning=fire(row,passenger,ok,seated,now)
  lastTick=now
  -- vehicle-seat-switch: a seat request lives on in the seat it was made from, until the new seat binds or it expires.
  local asking=request and request.seat and now<request.untilTime and same(request.state,pc.PlayerState)
  if row and not (asking and row.id==request.seat) then request,seatWait=nil,nil end
  if request and request.seat and (not asking or not row and env.infantry(pc.Pawn)) then request=nil end
  -- FIX(vehicle-exit-confirm-wait) T3BackEndServer#1107: an exit holds a due confirmation EXIT_WAIT s after the latest
  -- exit, at most EXIT_WAIT s past due; every press still sends its exit. A clock that went back clears the hold.
  -- Depends on: lastExit and heldSince above; nextConfirm's 5 s cadence, which an exit no longer moves.
  if lastExit and (now<lastExit.at or not bound or not owner or (row and not seated)) then endExit() end
  if heldSince and (now<heldSince or not row) then heldSince=nil end
  if row and action=='exit' then
   lastExit={id=row.id,at=now}
  elseif row and (not seated or now>=nextConfirm or now<nextConfirm-5) then -- vehicle-seat-confirm: never on ok
   local hold=lastExit and lastExit.id==row.id and now<lastExit.at+EXIT_WAIT
   if hold then heldSince=heldSince or now end
   if not hold or now>=heldSince+EXIT_WAIT then
    env.report('VEHICLE_BOUND|'..row.id)
    heldSince=nil
    -- A quick passenger attachment can race the board command's 250 ms rate limit.
    bound,boundRow,boundState,nextConfirm=pc.Pawn,row,pc.PlayerState,now+(passenger and not seated and .5 or 5)
    confirmedPilot=nil
    if not passenger then
     local read,seat=pcall(remember,row,now)
     if read then confirmedPilot=seat end
    end
   end
  end
  -- Only play a seat cue after a local binding or an actual return to
  -- infantry. A failed exit, a lost replica and periodic renewals are silent.
  if row and boundRow==row and riderId~=row.id then
   riderState,riderId=pc.PlayerState,row.id
   sound('seat','enter')
  elseif riderState and not row and env.infantry(pc.Pawn) then
   riderState,riderId=nil,nil
   sound('seat','exit')
  end
  local text,picker
  -- #751: possession can briefly go blank while waiting for the pad. Remember only an
  -- order for the same living player, never input, and never renew its deadline.
  local live=env.matchLive()
  -- A missing Controller or PlayerState on the original body uses the same gap as a
  -- missing pawn. A different owner, body or world ends the order immediately.
  local missing=false
  if live and not owner and not row and order and request==order and now<waiting
     and valid(pc) and localPlayer() and valid(order.pawn) then
   missing=missingOwner()
  end
  if missing then order.gap=order.gap or now end
  if order and order.gap and (request~=order or now>=order.gap+SEAT_GAP
     or (not missing and not (owner and same(pc.Pawn,order.pawn)))) then
   if request==order and (now>=order.gap+SEAT_GAP or not valid(pc.Pawn) or env.infantry(pc.Pawn)) then request=nil end
   order,waiting,hint,touched=nil,0,nil,nil
  elseif not missing then
   if not owner or row or not env.infantry(pc.Pawn) then
    if order and request==order and valid(pc.Pawn) and env.infantry(pc.Pawn) then request=nil end
    order,waiting,hint,touched=nil,0,nil,nil
   elseif order then
    local reply=order.deferred
    order.gap,order.deferred=nil,nil
    if reply then orderReply(pc,reply) end
   end
  end
  if not live or not owner or row then permission=nil end
  if not live and (order or request) then order,request,waiting,hint=nil,nil,0,nil end
  -- FIX(vehicle-own-mouse) T3BackEndServer#1157: learnt only while the player looks around on foot.
  -- Depends on: look above.
  if look and ok and not row and env.infantry(pc.Pawn) then look.sample(lookingOnFoot) end
  if ok and not row and env.infantry(pc.Pawn) and pc.Pawn.bInitialized==true then
   text,picker=onFoot(now,pc.Pawn,live)
  else
   armed,boardArmed=false,nil
  end
  -- FIX(vehicle-exit-said) T3FrontEndClient#856: every exit is sent, or says why not: VEHICLE_EXIT_NOT_SENT|<code>
  -- (not_ready, no_seat, other_body, other_ride), once per press, never with names or numbers.
  -- Depends on: the driver and the passenger keys handing back the body and ride they left (vehicle_driver.lua tick());
  -- coming after fire(), so a press that gets out while firing lets go of the trigger first.
  if action=='exit' then
   local why=not ok and 'not_ready' or not row and 'no_seat' or not same(pc.Pawn,pawn) and 'other_body'
             or row.id~=id and 'other_ride' or nil
   env.report(why and 'VEHICLE_EXIT_NOT_SENT|'..why or 'VEHICLE_ACTION|exit|'..id)
  end
  if ok and row then
   local v=row.pawn:GetVelocity()
   local speed=math.sqrt(v.X*v.X+v.Y*v.Y+v.Z*v.Z)*.036
   local status=('%s    •    %s    •    %.0f km/h'):format(titles[row.role],passenger and 'Passenger' or 'Driver',speed)
   if view.destroyed(row) and not reading then
    text=status..'\nWaiting for a safe exit'
   elseif reading and reading.hp==0 then
    text=status..'\nHull destroyed    •    Exiting vehicle'
   else
    if reading then status=status..('    •    Hull %d/%d'):format(reading.hp,reading.max) end
    local energy=not passenger and view.boost and view.boost()
    local pilot=not passenger and row.role=='scout_flier'
    if energy and not pilot then status=status..('    •    Boost %.0f%%'):format(energy*100) end
    status=status..'    •    '..getOut
    -- FIX(vehicle-seat-switch) T3BackEndServer#1450: the seat line names the other seat's key, so a player finds it.
    -- Depends on: twoSeats and other above, from the same tick.
    if twoSeats and keys.seats[other] then
     status=status..('    •    %s %s'):format(keys.seats[other].name,passenger and "driver's seat" or 'passenger seat')
    end
    status=status..keyNote(now)
    local warning=not weapons and not gunsOff() and (not passenger or row.role=='assault_tank') and fireMessages.no_mounts
                  or refusal or localWarning
    if pilot then
     -- Older hosts without the flight setting use simple flight (vehicle_runtime.lua flightFactory).
     local full=env.vehicle_rules and env.vehicle_rules.handling=='full' and env.vehicle_rules.scout_flier_cap_reset~=nil
     status=status..'\nBoost energy '..(energy and ('%.0f%%'):format(energy*100) or full and '--' or 'unlimited')
     if ammo and weapons and not gunsOff() then
      status=status..('    •    Ammo %d/%d'):format(ammo.left,ammo.size)
      if ammo.reload then
       status=status..'    •    Reloading'
       local left=math.ceil((ammo.reload-now)*10-1e-8)
       if left>0 then status=status..(' %.1f s'):format(left/10) end
       if warning==fireMessages.reloading then warning=localWarning end
      end
     end
    end
    -- FIX(vehicle-fire-feedback) backend #926
    -- Depends on: the local trigger deadline and ready seat. Never mask host refusals.
    if showFire and not holding and not warning and now<nextFire and now>=due then
     local tenths=math.min(14,math.ceil((nextFire-now)*10))
     warning=('Next trigger in %.1f s'):format(tenths/10)
    end
    text=warning and (status..'\n'..warning) or status
   end
  end
  if now>=due or (not picker and showingPicker) then
   if text and seated and lastExit and lastExit.id==row.id and riding and action~='exit' then
    local read,noticed=pcall(exitNotice,row.id)
    if read and noticed then text=text..'\nExit not confirmed. '..getOut..' again' end
   end
   hud(text,picker,now)
   showingPicker=picker~=nil
   due=now+(picker and .05 or .10)
  end
  -- vehicle-turret-smooth: the turrets as drawn this frame; without the drawing, the host's aims as they come.
  local read,mine=pcall(function() return row and not view.destroyed(row) and ownTurret(row,passenger) or nil end)
  turretShown=nozzles('shown',now,aims,turnRate,read and mine or nil) or aims
  if guide then
   -- FIX(vehicle-sight) #863, T3BackEndServer#1205: a seat whose gun aims at the screen's centre gets no mark of ours: the
   -- game's own crosshair there is the one reticle, and the shots go to it (the host aims there).
   -- Depends on: vehicle_mounts.lua sighted() naming the seats the host's vehicle_weapon.lua aims by sight().
   local own=row and sighted and sighted(row.role,passenger)
   guide(showFire and not own and row or nil,not not passenger,ray and function(...) return drawn(row,...) end,
         row and serial[row.id] or 0,now,row and (turretShown[row.id] or aims[row.id])) -- vehicle-turret-smooth
  end
  local driving=ok and row~=nil and not passenger and action~='exit' and not view.destroyed(row)
  -- A driver awaiting the answer, disarmed or leaving sees neutral, never another driver's picture.
  local bank=row and not passenger and row.role=='grav_cycle'
     and (driving and not wrecked[row.id] and view.ownLean and view.ownLean(row) or 0)
  sound('tick',now,driving and boost and row,wrecked)
  fx('tick',now)
  lights('tick',now)
  anim('tick',now,spawnedModel)
  debris('tick',now)
  blast('tick',now)
  nozzles('tick',now,turretShown,poses,row,bank)
  return driving
 end
 -- The map boundary sampler runs on its own timer. Resolve possession
 -- again so neither a stale passenger proxy nor a spectator borrows a hull.
 -- FIX(vehicle-close-each-step) #1107 [MUST STAY ACTIVE]: every step of the clean-up runs on its own, the exit view
 -- and the gun first, so one that fails leaves the others done. A failed step makes close() say so (false), which
 -- keeps the runtime from starting the vehicles again on a partial clean-up.
 -- Depends on: vehicle_runtime's close() treating false as not cleaned up (closed stays false, no service.failed).
 local closeFaults={}
 local function close()
  closed,order,request,pending,seatWait=true,nil,nil,{},nil
  endExit()
  release()
  local failed={}
  local function step(name,f,...)
   local ok,why=pcall(f,...)
   if ok then return end
   failed[#failed+1]=name
   if not closeFaults[name] then
    closeFaults[name]=true
    pcall(env.report,'VEHICLE_CLOSE_ERROR|'..name..'|'..tostring(why):sub(1,120))
   end
  end
  step('input',env.seatInput,false,true)
  step('view',view.close)
  -- vehicle-view-switch: a boarding hold ends with the vehicles; a ride's or an exit's is vehicle_view.lua's.
  step('hold',function()
   local h=view.viewHold.h
   if h and h.why=='board' then view.viewHold.give(h.pc,valid(h.pc.Pawn) and h.pc.Pawn or nil) end
  end)
  step('gun',restoreGun)
  step('sight',giveSightBack)
  step('poses',function() for id,r in pairs(poses) do clearPose(id,r) end end)
  for _,part in ipairs{{'sound',sound},{'lights',lights},{'anim',anim},{'debris',debris},{'blast',blast},{'nozzles',nozzles},{'fx',fx},{'shot_log',view.shotLog}} do
   step(part[1],part[2],'close')
  end
  step('expire',expire)
  step('hud',remove)
  if #failed>0 then return false,table.concat(failed,',') end
  return true
 end
 local function hull(controller,p)
  if closed or not same(controller,pc) or not same(p,pc.Pawn) or not admitted() then return end
  local row=view.driverRow(pc) or view.passengerRow(pc)
  if row then return row.pawn end
 end
 return {restartPilot=restartPilot,tick=tick,hull=hull,health=health,shape=shape,spawned=spawned,wreck=wreck,pad=pad,board=board,stationReply=stationReply,shot=shot,
         close=close}
end
