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
 local nozzles=cosmetic(view.eachReplica,'nozzles')
 local loaded,ray=pcall(function() return assert(loadfile(env.directory..'vehicle_mounts.lua'))()(env) end)
 local weapons=loaded and type(ray)=='function'
 if not weapons then
  ray=nil
  env.report('VEHICLE_WEAPON_UNAVAILABLE|no_mounts')
 end
 local fx=cosmetic(weapons,'shot')
 local trigger={KeyName=FName('LeftMouseButton')}
 local clock=weapons and StaticFindObject('/Script/Engine.Default__GameplayStatics')
 local serial={}
 local keys={{'F5','grav_cycle','Grav Cycle'},{'F6','assault_tank','Beowulf'},{'F7','scout_flier','Shrike'}}
 local titles={}
 for i,k in ipairs(keys) do k.index=i;k.key={KeyName=FName(k[1])};titles[k[2]]=k[3] end
 local use={KeyName=FName('E')}
 local board,home,back={KeyName=FName('F8')},{KeyName=FName('Home')},{KeyName=FName('BackSpace')}
 local armed,boardArmed,exitArmed,waiting,hint,due=false,nil,false,0,nil,0
 local taps=false
 pcall(function() taps=pc.WasInputKeyJustPressed~=nil end)
 local function pressed(key)
  return pc:IsInputKeyDown(key) or (taps and pc:WasInputKeyJustPressed(key))
 end
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 -- FIX(vehicle-driver-view) #258
 -- Depends on: The Starter role being known before replicated player flags, plus live possession and team checks.
 local function admitted()
  return env.player and same(pc:GetWorld(),world) and pc:IsLocalPlayerController() and not pc:HasAuthority()
     and valid(pc.PlayerState) and same(pc.PlayerState:GetWorld(),world)
     and pc.PlayerState.r_bDead==false and not pc.PlayerState.bIsSpectator
     and not pc.PlayerState.bOnlySpectator and valid(pc.Pawn) and same(pc.Pawn.Controller,pc)
     and same(pc.Pawn.PlayerState,pc.PlayerState) and same(pc.Pawn:GetWorld(),world) and not pc.Pawn:HasAuthority()
 end
 local replies={
  flag='Drop the flag before requesting a vehicle',
  range='Stay at your vehicle terminal',
  power='Vehicle station offline    •    Restore base power',
  wait='Vehicle pad busy    •    Try again shortly',
  limit='Team vehicle limit or replacement cooldown',
  blocked='Deployment failed    •    Check the pad and try again',
  entry='Boarding failed    •    Try again at the terminal',
  prematch='Vehicle station locked    •    Opens when the match starts'
 }
 local closed,lastTick=false,0
 local order,showingPicker,request
 local function orderReply(controller,text)
  if closed or type(text)~='string' or #text>32 or not same(controller,pc) then return end
  -- Keep the order identity across the change of pawn. Only a recent
  -- local request followed by real possession can accept this notice.
  local role,id,team=text:match('^([a-z_]+)|driver|([1-9]%d*)|([12])$')
  if role then
   if request and role==request.role and #id<=8 and tonumber(team)==request.team
      and lastTick<request.untilTime and admitted() and same(request.state,pc.PlayerState)
      and pc.PlayerState.r_TeamId==request.team and not same(request.pawn,pc.Pawn)
      and not env.infantry(pc.Pawn) and env.fleet and env.fleet.pilot
      and env.fleet.pilot(pc,pc.Pawn,tonumber(id),request.team,role,request.untilTime) then request=nil end
   return
  end
  if not order or not same(order.pawn,pc.Pawn) or not admitted()
     or not same(order.state,pc.PlayerState) or order.team~=pc.PlayerState.r_TeamId then return end
  local role,code=text:match('^([a-z_]+)|([a-z]+)$')
  if role~=order.role then return end
  if code=='deploy' and not order.ready then
   if not order.confirmed then order.confirmed=true;sound('station',code) end
   hint='Deploying '..titles[role]..'    •    Stay at the terminal'
  elseif code=='ready' then
   order.ready=true
   hint=titles[role]..' on pad    •    Boarding shortly'
  elseif replies[code] then
   request=nil
   sound('station',code)
   hint,waiting,order=replies[code],order.at+2,nil
  else return end
  due=0
 end
 -- FIX(vehicle-prematch-order) backend #907, Starter #667: an order or boarding request before play is live
 -- is refused here and never sent. Retail respawns every pawn as play starts; an order held across that
 -- crashed the client (exit 3, Blueshift TA, test .011). The host refuses as well ('prematch').
 -- Depends on: env.matchLive (shared vehicle_runtime.lua) and tick() dropping order/request when not live.
 local locked='Vehicle station    •    Opens when the match starts'
 local function onFoot(now,p,live)
  local station=env.nearby(p,pc.PlayerState.r_TeamId)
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
  local car=view.nearPassenger and view.nearPassenger(pc)
  local ride=pressed(use) or pressed(board)
  local selection,count=nil,ride and 1 or 0
  for _,k in ipairs(keys) do
   if pressed(k.key) then selection=k;count=count+1 end
  end
  if count==0 then
   armed,boardArmed=station,car
  else
   if count==1 and now>=waiting and not live and (station or car) then
    request,order=nil,nil
    hint,waiting,due=replies.prematch,now+2,0
   elseif count==1 and now>=waiting then
    if ride and car and car==boardArmed then
     request=nil
     env.report('VEHICLE_ACTION|board|'..car.id)
     waiting,hint=now+1,'Boarding '..titles[car.role]
    elseif selection and station and armed==station then
     order={pawn=p,state=pc.PlayerState,team=pc.PlayerState.r_TeamId,role=selection[2],
           station=station,focus=selection.index,at=now,untilTime=now+18}
     request=order
     due=0
     env.report('VEHICLE_ACTION|'..selection[2]..'|0')
     waiting,hint=now+4,'Requesting '..selection[3]..'    •    Stay at the terminal'
    end
   end
   armed,boardArmed=false,nil
  end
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
  local boardHint=car and titles[car.role]
  if not station then return boardHint end
  if boardHint then prompt=prompt..'     '..boardHint end
  return prompt,{message=boardHint or 'Vehicle station'}
 end
 local bound,boundRow,boundState,nextConfirm=nil,nil,nil,0
 local history,reading,expires={},nil,0
 local armedFire,nextFire,exiting=false,0,false
 -- FIX(vehicle-fire-feedback) backend #926
 -- Depends on: the host's private T3VehicleStationV1 receipt and the exact
 -- bound crew member. Never render raw server text or another ride's reason.
 local fireMessages={
  no_mounts='Vehicle weapon unavailable',no_weapon='No weapon in this seat',
  not_ready='Weapon not ready',not_confirmed='Waiting for seat confirmation',
  cooldown='Weapon recharging',muzzle_blocked='Muzzle blocked',
  trace_unavailable='Weapon trace unavailable',ray_unconfirmed='Shot not confirmed',
  weapon_error='Vehicle weapon unavailable'
 }
 local refusal,untilTime
 local function stationReply(controller,text)
  if closed or type(text)~='string' or #text>32 or not same(controller,pc) then return end
  local id,code=text:match('^fire|([1-9]%d*)|([a-z_]+)$')
  if not id then return orderReply(controller,text) end
  if not fireMessages[code] or not boundRow or boundRow.id~=tonumber(id) or exiting
     or not admitted() or not same(bound,pc.Pawn) or not same(boundState,pc.PlayerState)
     or boundRow.team~=boundState.r_TeamId then return end
  local row=view.driverRow(pc) or (view.passengerRow and view.passengerRow(pc))
  if row~=boundRow then return end
  refusal,untilTime,due=fireMessages[code],lastTick+1.25,0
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
 local function localViewer(controller)
  return not closed and same(controller,pc) and same(pc:GetWorld(),world) and pc:IsLocalPlayerController()
     and not pc:HasAuthority() and valid(pc.PlayerState) and same(pc.PlayerState:GetWorld(),world)
 end
 local function shot(controller,text)
  if localViewer(controller) and type(text)=='string' and #text>0 and #text<=88 then
   local seq=fx('shot',text,lastTick,sound)
   if type(seq)=='table' then serial[seq[1]]=seq[2] end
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
  if ok then row.shapeRev=rev
  else
   row.shapeFailed=true
   env.report('VEHICLE_MORPH_UNAVAILABLE|'..tostring(why):sub(1,120))
  end
 end
 -- Accept only the server's instance id, never an asset path, position
 -- or input. The actor channel and the controller RPC can arrive either way.
 local pending,effects={},{}
 local function pad(controller,text)
  if not localViewer(controller) or type(text)~='string' or #text>74 then return end
  local id,sign,serial=text:match('^([%w_:-]+)|([+-])([1-9]%d*)$')
  if id and #id<=64 and #serial<=8 then
   lights('begin',id,lastTick,tonumber(serial),sign=='-')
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
  if id and #id<=64 and #serial<=8 then anim('board',id,tonumber(serial),lastTick) end
 end
 local function wreck(controller,text)
  if localViewer(controller) and type(text)=='string' and #text<=8 and text:match('^[1-9]%d*$') then
   local id=tonumber(text)
   sound('wreck',id)
   debris('begin',id,lastTick)
  end
 end
 local function spawned(controller,text)
  if not localViewer(controller) or type(text)~='string' or #text>8 or not text:match('^[1-9]%d*$') then return end
  local id=tonumber(text)
  local count=0
  for _ in pairs(pending) do count=count+1 end
  if count<8 and not pending[id] then pending[id]=lastTick+1.25 end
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
   if not now or now>=fx.untilTime then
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
 -- Do not fire through menus, a camera handoff or an unconfirmed seat.
 -- The host owns the weapon, muzzle, aim and cooldown. Send only the ride ID.
 local function focusedFire(row)
  if not valid(clock) or clock:IsGamePaused(world)~=false then return end
  if view.chaseActive and view.chaseActive(pc,row) and not pressed(use) and not pressed(home) and not pressed(back) then
   return pressed(trigger)
  end
 end
 local function fire(row,passenger,enabled,now)
  if now<lastTick then nextFire,armedFire=now,false;return false end
  if weapons and enabled and not exiting and reading and reading.hp>0
     and (not passenger or row.role=='assault_tank') then
   local success,down=pcall(focusedFire,row)
   if success and down~=nil then
    if not down then armedFire=true
    elseif armedFire and now>=nextFire then
     nextFire=now+1.4
     env.report('VEHICLE_ACTION|fire|'..row.id)
    end
    return true
   end
  end
  armedFire=false
  return false
 end
 local function tick(now)
  if now<lastTick then serial={} end
  local owner=valid(pc) and admitted()
  -- A short possession gap is normal. Drop the receipt on a new life,
  -- changed team, time reset, or an expired initial binding window.
  if request and (now<lastTick or now>=request.untilTime or not valid(pc)
     or not same(pc.PlayerState,request.state) or request.team~=pc.PlayerState.r_TeamId
     or pc.PlayerState.r_bDead~=false or pc.PlayerState.bIsSpectator or pc.PlayerState.bOnlySpectator
     or (valid(pc.Pawn) and env.infantry(pc.Pawn) and not same(pc.Pawn,request.pawn))) then
   request=nil
  end
  local ok=owner and not pc.bShowMouseCursor and not pc:IsMoveInputIgnored() and not pc:IsLookInputIgnored()
  local action,pawn,id,boost=view.tick(pc,now,ok)
  if next(pending) or next(effects) then deployment(now) end
  -- Keep a bound occupant seated through menus, but never grant movement
  -- from this message. Loss of replication or of the Starter expires it.
  local row=owner and view.driverRow(pc)
  local passenger=owner and not row and view.passengerRow and view.passengerRow(pc)
  row=row or passenger
  local seated=row and row==boundRow and same(bound,pc.Pawn) and same(boundState,pc.PlayerState)
  if refusal and (not seated or now<lastTick or now>=untilTime or action=='exit') then refusal=nil;due=0 end
  if bound and not seated then bound,boundRow,boundState=nil,nil,nil;due=0 end
  if reading and (not seated or now>=expires or now<lastTick) then reading=nil;due=0 end
  if riderState and (not owner or not same(riderState,pc.PlayerState) or now<lastTick) then
   riderState,riderId=nil,nil
  end
  local leaving=ok and passenger and (pressed(use) or pressed(home) or pressed(back))
  if leaving and exitArmed and seated then
   action,pawn,id='exit',pc.Pawn,row.id
  end
  exitArmed=ok and passenger and not leaving
  if not seated then exiting=false end
  if action=='exit' then exiting=true end
  local showFire=fire(row,passenger,ok and seated,now)
  lastTick=now
  if row then request=nil end
  if row and action=='exit' then
   nextConfirm=now+5
  elseif row and (ok or seated) and (not seated or now>=nextConfirm or now<nextConfirm-5) then
   env.report('VEHICLE_BOUND|'..row.id)
   -- A quick passenger attachment can race the board command's 250 ms rate limit.
   bound,boundRow,boundState,nextConfirm=pc.Pawn,row,pc.PlayerState,now+(passenger and not seated and .5 or 5)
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
  if not owner or row or not env.infantry(pc.Pawn) then order,waiting,hint=nil,0,nil end
  local live=env.matchLive()
  if not live and (order or request) then order,request,waiting,hint=nil,nil,0,nil end
  if ok and not row and env.infantry(pc.Pawn) and pc.Pawn.bInitialized==true then
   text,picker=onFoot(now,pc.Pawn,live)
  else
   armed,boardArmed=false,nil
  end
  if ok and row then
   local p=pc.Pawn
   if action=='exit' and same(p,pawn) and row.id==id then
    env.report('VEHICLE_ACTION|exit|'..id)
   end
   local v=row.pawn:GetVelocity()
   local speed=math.sqrt(v.X*v.X+v.Y*v.Y+v.Z*v.Z)*.036
   local status=('%s    •    %s    •    %.0f km/h'):format(titles[row.role],passenger and 'Passenger' or 'Driver',speed)
   if view.destroyed(row) and not reading then
    text=status..'\nWaiting for a safe exit'
   elseif reading and reading.hp==0 then
    text=status..'\nHull destroyed    •    Exiting vehicle'
   else
    if reading then status=status..('    •    Hull %d/%d'):format(reading.hp,reading.max) end
    local warning=not weapons and (not passenger or row.role=='assault_tank') and fireMessages.no_mounts or refusal
    text=warning and (status..'\n'..warning) or status
   end
  end
  if now>=due or (not picker and showingPicker) then
   hud(text,picker,now)
   showingPicker=picker~=nil
   due=now+(picker and .05 or .10)
  end
  if guide then
   guide(showFire and row or nil,not not passenger,ray,row and serial[row.id] or 0,now)
  end
  local driving=ok and row~=nil and not passenger and action~='exit' and not view.destroyed(row)
  sound('tick',now,driving and boost and row)
  fx('tick',now)
  lights('tick',now)
  anim('tick',now)
  debris('tick',now)
  nozzles('tick',now)
  return driving
 end
 -- The map boundary sampler runs on its own timer. Resolve possession
 -- again so neither a stale passenger proxy nor a spectator borrows a hull.
 local function hull(controller,p)
  if closed or not same(controller,pc) or not same(p,pc.Pawn) or not admitted() then return end
  local row=view.driverRow(pc) or view.passengerRow(pc)
  if row then return row.pawn end
 end
 return {tick=tick,hull=hull,health=health,shape=shape,spawned=spawned,wreck=wreck,pad=pad,board=board,stationReply=stationReply,shot=shot,
         close=function() closed=true;order=nil;request=nil;pending={};sound('close');lights('close');anim('close');debris('close');nozzles('close');fx('close');expire();remove();view.close() end}
end
