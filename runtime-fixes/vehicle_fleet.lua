-- TA-VEH fleet (#879 backend, #258 Starter). Only for opted-in paired matches.
-- A role or team is never sufficient to select a pilot's vehicle.
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env,choices,factory)
 local valid,scope=env.valid,env.scope
 -- Both sides use the same verified gameplay descriptor. The short name
 -- identifies a replica only. Pack admission checks the complete digest.
 -- FIX(vehicle-pack-seat-frame) T3FrontEndClient#258
 -- Depends on: the admitted vehicle pack id and digest on this map. Keep the original replica name on older maps.
 local packId=(env.rows.vehicles and env.rows.vehicles.pack) or 'TA-VEH'
 assert(packId:match('^[A-Z0-9]+%-VEH$'),'invalid_vehicle_pack')
 local prefix
 for _,pack in ipairs(env.rows.packs or {}) do
  if pack.id==packId then
   local hash=pack.sha256
   assert(not prefix and type(hash)=='string' and #hash==64 and hash:match('^[0-9a-f]+$'),
          'invalid_vehicle_pack_identity')
   local chosen=env.rows.vehicles and env.rows.vehicles.sha256
   assert(not chosen or chosen==hash,'vehicle_pack_changed')
   prefix=packId:gsub('%-','_')..'_'..hash:sub(1,8)..'_'
  end
 end
 assert(prefix,'missing_vehicle_pack_identity')
 local byRole,serial={},0
 for _,c in ipairs(choices) do
  assert((c.spec.pack or 'TA-VEH')==packId,'foreign_vehicle_choice')
  assert(not byRole[c.spec.role],'duplicate vehicle role')
  byRole[c.spec.role]=c
 end
 local function make(choice,id)
  local function report(s)
   env.report('VEHICLE_PEER|'..id..'|'..s)
  end
  return factory({valid=valid,scope=scope,host=env.host,choice=choice,id=id,prefix=prefix,
                  load=env.load,report=report,pc=env.pc,player=env.player})
 end
 if env.host then
  return {publisher=function(role)
   scope()
   local choice=assert(byRole[role],'unknown vehicle role')
   assert(serial<99999999,'vehicle ID exhausted')
   serial=serial+1
   return make(choice,serial)
  end}
 end

 local pattern='^'..prefix:lower()..'([a-z_]+)_t([12])_i([1-9]%d*)$'
 local world,records,visible,byPawn,warnings=nil,{},{},{},{}
 local lost=setmetatable({},{__mode='k'})  -- vehicle-row-lost-said: rows already reported
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function prepare(w)
  scope()
  assert(valid(w) and (not world or same(w,world)),'vehicle world changed')
  world=w
 end
 -- A seat receipt can only describe our existing autonomous pawn. It
 -- never possesses a vehicle or admits a passenger or another client.
 local receipt,localRow,highWater=nil,nil,0
 local registered,scan=nil,0
 local function owns(r)
  local pc,p,ps=env.pc,r.pawn,r.state
  return env.player==true and valid(pc) and valid(ps) and same(pc.PlayerState,ps)
      and ps.r_TeamId==r.team and ps.r_bDead==false and not ps.bIsSpectator and not ps.bOnlySpectator
      and same(pc:GetWorld(),world) and same(ps:GetWorld(),world) and pc:IsLocalPlayerController()
      and not pc:HasAuthority() and same(pc.Pawn,p) and same(pc.AcknowledgedPawn,p)
      and same(ps.PawnPrivate,p) and same(p.Controller,pc) and same(p.PlayerState,ps)
      and same(p:GetWorld(),world) and p.bReplicates==true and not p:HasAuthority()
      and p:GetClass():GetFullName()=='Class /Script/Engine.Character' and p:GetLocalRole()==2
      and same(p.RootComponent,p.CapsuleComponent) and not valid(p.RootComponent:GetAttachParent())
 end
 -- FIX(vehicle-board-receipt) T3BackEndServer#1231: a receipt names a newer ride than the last, or the very vehicle this
 -- player asked to board (asked): getting back on a parked one keeps its id, and the host's receipt for it was refused
 -- as old (GS01 .005: VEHICLE_REENTERED|1, then binding_timeout, twice).
 -- Depends on: vehicle_client.lua passing asked only for its own board request of that id.
 local function pilot(pc,p,id,team,role,deadline,asked)
  scope()
  if not same(pc,env.pc) or not byRole[role] or (team~=1 and team~=2)
     or math.type(id)~='integer' or (id<=highWater and id~=asked) or id>99999999 then return end
  local r={pawn=p,state=pc.PlayerState,id=id,team=team,role=role,deadline=deadline}
  if not owns(r) then return end
  receipt,highWater=r,math.max(highWater,id)
  return true
 end
 -- FIX(vehicle-passenger-receipt) T3BackEndServer#1231: the host's passenger receipt (<role>|passenger|<id>|<team>)
 -- for the vehicle this player asked to board. The seat is the possessed stand-in the host attached to that hull's own
 -- capsule at 'Passenger'; that attachment, never a distance, names the hull, and the local model is drawn on it as for
 -- a driver (GS01 .005: the host's model never arrived, so a passenger had nothing to bind to).
 -- Depends on: vehicle_seat.lua attaching the stand-in to the hull's capsule; vehicle_client.lua passing asked only for
 -- its own board request of that id; vehicle_model.lua localPilot(pawn,team,'passenger') rechecking the same seat.
 local function rides(r)
  local pc,p,ps,hull=env.pc,r.proxy,r.state,r.pawn
  return r.seat=='passenger' and env.player==true and valid(pc) and valid(ps) and valid(p) and valid(hull)
      and same(pc.PlayerState,ps) and ps.r_TeamId==r.team and ps.r_bDead==false
      and not ps.bIsSpectator and not ps.bOnlySpectator
      and same(pc:GetWorld(),world) and pc:IsLocalPlayerController() and not pc:HasAuthority()
      and same(pc.Pawn,p) and same(pc.AcknowledgedPawn,p) and same(ps.PawnPrivate,p)
      and same(p.Controller,pc) and same(p.PlayerState,ps) and same(p:GetWorld(),world)
      and p.bReplicates==true and not p:HasAuthority()
      and p:GetClass():GetFullName()=='Class /Script/Engine.Character'
      and same(p.RootComponent,p.CapsuleComponent) and same(p.RootComponent:GetOwner(),p)
      and same(p:GetAttachParentActor(),hull)
      and same(p.RootComponent:GetAttachParent(),hull.RootComponent)
      and p.RootComponent:GetAttachSocketName():ToString():lower()=='passenger'
      and same(hull:GetWorld(),world) and hull.bReplicates==true and not hull:HasAuthority()
      and hull:GetClass():GetFullName()=='Class /Script/Engine.Character' and hull:GetLocalRole()==1
      and same(hull.RootComponent,hull.CapsuleComponent) and not valid(hull.RootComponent:GetAttachParent())
 end
 local function holds(r)
  -- Possession and attachment can change while their handles are being read.
  local ok,held=pcall(r.seat and rides or owns,r)
  return ok and held
 end
 local function passenger(pc,p,id,team,role,deadline,asked)
  scope()
  if not same(pc,env.pc) or (role~='grav_cycle' and role~='assault_tank') or not byRole[role]
     or (team~=1 and team~=2) or math.type(id)~='integer' or id~=asked or id>99999999 then return end
  if env.rows.roles and env.rows.roles[role] and env.rows.roles[role].driver_only then return end
  local hull=valid(p) and p:GetAttachParentActor()
  local r={pawn=hull,proxy=p,state=pc.PlayerState,id=id,team=team,role=role,deadline=deadline,seat='passenger'}
  if not holds(r) then return end
  receipt=r
  return true
 end
 -- Another model on the hull's capsule (the host's, arriving late) wins: never draw a second one over it.
 local function bare(hull)
  local children=hull.RootComponent.AttachChildren
  local n=children and children:GetArrayNum() or 0
  if n<0 or n>64 then return false end
  for i=1,n do
   local a=valid(children[i]) and children[i]:GetOwner()
   if valid(a) and not (localRow and same(a,localRow.actor))
      and a:GetClass():GetFullName()=='Class /Script/Engine.SkeletalMeshActor' then return false end
  end
  return true
 end
 local function discard()
  if localRow then
   -- A dropped row may now point at somebody else's actor. Leave it alone and retire just our reference.
   local released,why=registered.model.release()
   assert(released or why=='foreign_visual','local_vehicle_cleanup')
   localRow,registered=nil,nil
  end
 end
 -- FIX(vehicle-bind-said) T3BackEndServer#1231: an actor that is no vehicle model, or one that is refused, gives the
 -- reason second (why() below); the row is returned as before.
 -- Depends on: refresh() taking only the first value.
 local function inspect(a)
  if not (valid(a) and a.bReplicates==true and not a:HasAuthority() and same(a:GetWorld(),world)) then
   return nil,'not_replica'
  end
  if not (a:GetClass():GetFullName()=='Class /Script/Engine.SkeletalMeshActor'
      and valid(a.RootComponent) and same(a.RootComponent,a.SkeletalMeshComponent)) then return nil,'not_model' end
  local role,t,n=a.RootComponent:GetAttachSocketName():ToString():lower():match(pattern)
  local choice=byRole[role]
  if not choice or #n>8 then return nil,'socket' end
  local id,p=tonumber(n),a:GetOwner()
  if not valid(p) then return nil,'no_owner' end
  if p.bReplicates~=true then return nil,'owner_not_replica' end
  if not same(a:GetAttachParentActor(),p) then return nil,'not_on_owner' end
  if not same(a.RootComponent:GetAttachParent(),p.RootComponent) then return nil,'not_on_capsule' end
  local row=records[id]
  if row and same(row.actor,a) and same(row.pawn,p) and row.role==role and row.team==tonumber(t) then
   return row
  end
  local model=make(choice,id)
  if model.accepts(world,a,p) then
   return {model=model,pawn=p,actor=a,role=role,team=tonumber(t),id=id}
  end
  return nil,'model_refused'
 end
 -- FIX(vehicle-bind-said) T3BackEndServer#1231: why the host's model of a vehicle this player sees only from the host's
 -- poses didn't bind (GS01 .003 and .004 never bound one, without a line). The replicated SkeletalMeshActors within
 -- 5 m of the drawn pose are counted, and the nearest one says why it isn't a row: none_near (nothing arrived there),
 -- the reason inspect() gives, binds (it would bind) or error.
 -- Depends on: inspect() returning the reason second; the caller passing the drawn pose's place.
 local function why(pos)
  scope()
  local near,best,reason=0,nil,'none_near'
  for _,a in ipairs(FindAllOf('SkeletalMeshActor') or {}) do
   if valid(a) and not a:HasAuthority() and a.bReplicates==true and same(a:GetWorld(),world) then
    local at=a:K2_GetActorLocation()
    local d=(at.X-pos.X)^2+(at.Y-pos.Y)^2+(at.Z-pos.Z)^2
    if d<=500^2 then
     near=near+1
     if not best or d<best then
      local ok,row,w=pcall(inspect,a)
      best,reason=d,(not ok and 'error') or (row and 'binds') or w or 'unknown'
     end
    end
   end
  end
  return reason,near
 end
 -- Possession and actor enumeration can land in different frames (#890).
 -- A child is just a candidate. Never infer ownership from proximity or role.
 local lastPilot,lastReason
 local function attached(visit)
  local p=valid(env.pc) and env.pc.Pawn
  if not (valid(p) and same(p:GetWorld(),world) and not p:HasAuthority()
      and p:GetClass():GetFullName()=='Class /Script/Engine.Character'
      and valid(p.RootComponent)) then return end
  local children=p.RootComponent.AttachChildren
  local n=children and children:GetArrayNum() or 0
  if n<0 or n>64 then return p,'child_count' end
  local reason='no_visual'
  for i=1,n do
   local child=children[i]
   if valid(child) and same(child:GetAttachParent(),p.RootComponent) then
    local a=child:GetOwner()
    if valid(a) and not (localRow and same(a,localRow.actor)) and same(a.RootComponent,child)
       and a:GetClass():GetFullName()=='Class /Script/Engine.SkeletalMeshActor' then
     visit(a)
     if not same(a:GetOwner(),p) then reason='owner_pending'
     elseif not child:GetAttachSocketName():ToString():lower():match(pattern) then reason='marker_pending'
     else reason='model_pending' end
    end
   end
  end
  return p,reason
 end
 local function collect(now)
  scope()
  assert(valid(world),'missing vehicle world')
  local found,ids,pawns,failed={},{},{},{}
  visible,byPawn={},{}
  for id,row in pairs(records) do
   if not valid(row.actor) then
    row.model.release()
    records[id]=nil
   end
  end
  -- Count complete attachments before changing anything. A duplicate can
  -- quarantine its own identity but must never hide a different craft.
  local seen={}
  local function visit(a)
   if not valid(a) or seen[a:GetAddress()] then return end
   seen[a:GetAddress()]=true
   local r=inspect(a)
   if r then
    local k=r.pawn:GetAddress()
    ids[r.id]=(ids[r.id] or 0)+1
    pawns[k]=(pawns[k] or 0)+1
    found[#found+1]=r
   end
  end
  for _,a in ipairs(FindAllOf('SkeletalMeshActor') or {}) do visit(a) end
  local ok,pilot,reason=pcall(attached,visit)
  if not ok then pilot=nil;reason='probe_error' end
  for _,r in ipairs(found) do
   local k=r.pawn:GetAddress()
   -- FIX(vehicle-takeover) T3BackEndServer#1033 [MUST STAY ACTIVE]: a new marker cannot substitute another pawn or role.
   -- Depends on: inspect validating the full attachment and collect quarantining duplicate ids and pawns.
   local old=records[r.id]
    local changed=old and (env.player==false or (env.vehicle_rules or {}).takeover=='on')
       and packId=='TA-VEH' and old.team~=r.team
      and old.role==r.role and same(old.actor,r.actor) and same(old.pawn,r.pawn)
   if ids[r.id]==1 and pawns[k]==1 and (not old or old==r or changed) then
    local ok,c=pcall(function()
     r.model.prepare(world)
     return r.model.find(r.pawn,r.actor)
    end)
    if ok and valid(c) and r.model.team()==r.team then
     records[r.id],visible[r.id],byPawn[k]=r,r,r
    else
     failed[r.id]=true
     if not warnings[r.id] then
      env.report('VEHICLE_PEER_ERROR|'..r.id..'|'..tostring(c):sub(1,160))
     end
    end
   end
  end
  -- Prefer a real attachment, including one arriving after possession.
  -- Never add a second visual over an incomplete or ambiguous one.
  local r=receipt
  if r then
   -- The acknowledged pawn and assets may settle on later frames. A
   -- transient failure must not spend the only receipt. Retry only for
   -- this exact live seat, within its original order's binding window.
   local retry=not localRow and r.deadline and now and now<r.deadline and valid(env.pc)
      and same(env.pc.Pawn,r.seat and r.proxy or r.pawn) and same(env.pc.PlayerState,r.state)
      and r.state.r_TeamId==r.team and r.state.r_bDead==false
      and not r.state.bIsSpectator and not r.state.bOnlySpectator
   if not valid(r.pawn) or (r==localRow and not valid(r.actor)) or (not retry and not holds(r))
      or records[r.id] or ids[r.id] or pawns[r.pawn:GetAddress()]
      or (not localRow and r.deadline and (not now or now>=r.deadline)) then
    receipt,r=nil,nil
   end
  end
  local free=r and r.seat and valid(r.pawn) and bare(r.pawn)
  if localRow and (localRow~=r or (r.seat and not free) or (not r.seat and reason~='no_visual')
     or not valid(localRow.actor)) then discard() end
  if r and (free or (not r.seat and same(pilot,r.pawn) and reason=='no_visual')) then
   if not localRow and holds(r) and (not r.retryAt or now>=r.retryAt) then
    r.model=make(byRole[r.role],r.id)
    local actor,why=r.model.localPilot(r.pawn,r.team,r.seat)
    if valid(actor) then
     r.actor,r.pilotPose,localRow=actor,r.model.pilotPose,r
      registered={id=r.id,role=r.role,team=r.team,seat=r.seat,pawn=r.pawn,state=r.state,proxy=r.proxy,
                  model=r.model,root=actor.RootComponent}
    else
     if not r.retryAt then env.report('VEHICLE_PEER_ERROR|'..r.id..'|'..tostring(why):sub(1,160)) end
     if r.deadline and now then r.retryAt=now+.5 else receipt=nil end
    end
   end
   if localRow then visible[registered.id],byPawn[registered.pawn:GetAddress()]=r,r end
  end
  if pilot and (byPawn[pilot:GetAddress()] or (r and r.seat and localRow==r)) then reason=nil end
  local key=pilot and pilot:GetAddress()
  if reason and (lastPilot~=key or lastReason~=reason) then
   env.report('VEHICLE_BIND_WAIT|'..reason)
  end
  lastPilot,lastReason=key,reason
  warnings=failed
  return visible
 end
 local function lookup(p)
  scope()
  local key=valid(p) and p:GetAddress()
  local r=key and byPawn[key]
  if not r then return end
  -- An attachment can change between scans. Let only a fresh, unambiguous
  -- scan readmit that pawn. Never return the stale row or stop the fleet.
  local why='stale_row'
  if same(r.pawn,p) and same(p:GetWorld(),world) and valid(r.actor)
      and p.bReplicates==true and ((r~=localRow and r.actor.bReplicates==true)
        or (r==localRow and r==receipt and r.id==registered.id and r.role==registered.role
            and r.seat==registered.seat and r.team==registered.team and r.pawn==registered.pawn
            and r.proxy==registered.proxy and r.state==registered.state and r.model==registered.model
            and r.actor.bReplicates==false
            and same(r.actor.RootComponent,registered.root) and holds(r))) then
   local ok,c,miss=pcall(r.model.find,p,r.actor)
   -- FIX(vehicle-local-row-refresh) T3FrontEndClient#869 [MUST STAY ACTIVE]: several lookups can share one scan.
   -- Depends on: vehicle_model.find distinguishing a bad rotation after all seat, link and asset checks,
   -- and refresh checking this same registered seat again even if nobody else asks for it.
   if ok and r==localRow then
    if miss=='rotation_readback' and (not r.rotationMiss or r.rotationMiss==scan) then
     r.rotationMiss=scan
     c=registered.root
    elseif same(c,registered.root) then
     r.rotationMiss=nil
    end
   end
   if ok and same(c,r.actor.RootComponent) and r.model.team()==r.team then return r,c end
   why=not ok and tostring(c) or miss or not valid(c) and 'no_visual' or 'other_visual_or_team'
  end
  byPawn[key]=nil
  if r==localRow then
   visible[registered.id]=nil
   if receipt==r then receipt=nil end
  end
  -- FIX(vehicle-row-lost-said) T3BackEndServer#1204: a row that drops out says why, once per row; it went silently
  -- before, and the ride ended 15 s later with nothing in the log but the host's binding_timeout.
  -- Depends on: env.report; lost[] keyed weakly by the row.
  if not lost[r] then
   lost[r]=true
   env.report('VEHICLE_ROW_LOST|'..tostring(r.id)..'|'..(r==localRow and 'local' or 'replica')..'|'..why:sub(1,140))
  end
 end
 local function refresh(now)
  scan=scan+1
  local rows=collect(now)
  if localRow and rows[registered.id]==localRow then lookup(registered.pawn) end
  return rows
 end
 local function observer(role,id)
  if byRole[role] then return make(byRole[role],id) end
 end
 -- A replica stays visible when empty. Field permissions belong only to our acknowledged driver seat.
 local function driven(r)
  return valid(env.pc) and valid(r.pawn) and byPawn[r.pawn:GetAddress()]==r
     and owns({pawn=r.pawn,state=env.pc.PlayerState,team=r.team})
 end
 return {prepare=prepare,refresh=refresh,lookup=lookup,driven=driven,pilot=pilot,passenger=passenger,observer=observer,why=why,
         close=function() receipt=nil;discard();visible,byPawn={},{} end}
end
