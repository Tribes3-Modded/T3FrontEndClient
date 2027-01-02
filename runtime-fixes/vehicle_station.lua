-- TA-VEH station (#879 backend, #258 Starter). Only for opted-in paired matches.
-- The station authorizes purchases and seat changes and supplies the final transform.
return function(env)
 return function(world,clear)
  local valid,scope=env.valid,env.scope
  local active,closed={},false
  local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
  local function paired(w)
   local sys=scope()
   return not closed and same(w,world) and env.worldMatches(w)
      and sys:IsStandalone(w)==false and sys:IsServer(w)==env.host
  end
  assert(paired(world),'station world required')
  -- FIX(vehicle-force-field-pass) backend #995: fieldIgnores reaches the sweep (force fields the vehicle may pass).
  -- Depends on: the vehicle runtime's env.fieldIgnores (host network.lua, client client.lua).
  local ctx={world=world,sys=scope(),scope=scope,valid=valid,paired=paired,replica=not env.host,
    shapes=env.shapes,rows=env.rows,signature=env.signature,report=env.report,fieldIgnores=env.fieldIgnores,
    -- FIX(vehicle-deleted-replica) #1107 [MUST STAY ACTIVE]: the engine's word on a deleted hull reaches the spawn
    -- service. Depends on: env.destroyed from network.lua (host) and client.lua (Starter).
    destroyed=env.destroyed,
    load_class=function(name)return StaticFindObject('/Script/Engine.'..name)end}
  if env.host then
   -- No fallback to a simulated clear pad. The caller must verify occupancy
   -- against the actual deployed pad, players and other craft.
   assert(type(clear)=='function','missing station clearance check')
   ctx.model_for=env.fleet.publisher
   ctx.pad_clear=clear
  end
  local service=env.spawnFactory(ctx)
  local function movement(pawn,role)
   local m=pawn.CharacterMovement
   pawn.bUseControllerRotationYaw=true
   m.DefaultLandMovementMode=5
   env.motion.limits(m)
  end
  if env.host then
   -- FIX(vehicle-seat-switch) T3BackEndServer#1450: the seat's two moves between its seats and whether a hull has a
   -- passenger seat, for vehicle_host.lua. Depends on: vehicle_seat.lua returning them after unboard.
   local enter,leave,abandon,evacuate,boardPassenger,passenger,unboard,toPassenger,toDriver,hasPassengerSeat,riderRecheck=
    env.seatFactory(env,world,paired,active)
   local pose=env.poseFactory(env,world,paired,active,ctx)
   -- FIX(vehicle-takeover) T3BackEndServer#1033 [MUST STAY ACTIVE]: carry the host's claim through clearance.
   -- Depends on: vehicle_seat rechecking the spawn record and current controller before possession.
   local function board(pc,pawn,id,claim)
    local car=valid(pawn) and active[pawn:GetAddress()]
    if not car or car.id~=id or not same(car.pawn,pawn) or car.driver then return nil,'seat unavailable' end
    -- A player may have stepped onto the pad during the boarding delay.
    if not clear(pawn,car.hull.boxes) then return nil,'boarding blocked' end
    return enter(pc,pawn,id,claim)
   end
   local function spawn(role,team,pad)
    local pawn,row=service.spawn(role,team,pad)
    if not pawn then return nil,row end
    local ok,why=pcall(movement,pawn,role)
    if not ok then
     assert(service.release(pawn))
     return nil,tostring(why)
    end
    row.id=row.model.id
    active[pawn:GetAddress()]={pawn=pawn,name=pawn:GetFullName(),team=team,id=row.id,role=role,hull=row}
    return pawn,row
   end
   local function release(pawn)
    if not paired(world) or not valid(pawn) then return nil,'invalid station vehicle' end
    local key=pawn:GetAddress()
    if active[key] and (active[key].driver or active[key].passenger) then return nil,'restore crew before release' end
    local ok,why=service.release(pawn)
    if ok then active[key]=nil end
    return ok,why
   end
   local function lost(pc,pawn,id)
    if valid(pawn) or not paired(world) then return false end
    for key,r in pairs(active) do
     if r.id==id and rawequal(r.pawn,pawn) then
      if r.passenger or not evacuate(pc,r) or not service.forget(key,pawn) then return false end
      active[key]=nil
      return true
     end
    end
    return false
   end
   local function occupied(pawn,ticket)
    local row=valid(pawn) and active[pawn:GetAddress()]
    if not row or not same(row.pawn,pawn) or not row.driver then return false end
    if not ticket then return true end
    -- A field exception needs this driver's actual station seat, rather than a reservation or a stale ticket.
    return row.id==ticket.id and row.team==ticket.team and row.hull==ticket.record and row.hull.team==ticket.team
       and row.hull.model.team()==ticket.team and same(row.driver.pc,ticket.pc) and same(row.driver.ps,ticket.ps)
       and same(row.driver.original,ticket.original) and row.driver.body.riding==true
   end
   -- FIX(vehicle-empty-coast) #1035: an empty hull that vehicle_host.lua still moves keeps its visual attitude.
   -- Depends on: vehicle_pose.lua reading drift only while nobody drives.
   local function drifting(pawn,on)
    local row=valid(pawn) and active[pawn:GetAddress()]
    if row and same(row.pawn,pawn) then row.drift=on and {} or nil end
   end
   -- vehicle-rider-pose: a rider at today's place after a passing failure is read again (vehicle_seat.lua).
   local function tick(now,...)
    if riderRecheck then pcall(riderRecheck,now) end
    return pose.tick(now,...)
   end
   return {spawn=spawn,enter=board,drifting=drifting,leave=leave,release=release,tick=tick,
       boardPassenger=boardPassenger,passenger=passenger,unboard=unboard,
       toPassenger=toPassenger,toDriver=toDriver,hasPassengerSeat=hasPassengerSeat,
       occupied=occupied,abandon=abandon,lost=lost,close=function()
    for key,r in pairs(active) do
     if valid(r.pawn) or r.driver or r.passenger then return nil,'release station vehicles before closing' end
     active[key]=nil
    end
    pose.close()
    closed=true
    return true
   end}
  end

  env.fleet.prepare(world)
  local driver,camera,removeGround,nextScan,riderNow -- riderNow: vehicle-rider-pose, the scan's time
  local function drop(id)
   local row=active[id]
   assert(service.unbind_replica(row.pawn))
   active[id]=nil
  end
  local function refresh(now)
   assert(paired(world),'station world changed')
   local visible=env.fleet.refresh(now)
   local driven=driver and driver.body and driver.body()
   for id,r in pairs(active) do
    if visible[id]~=r then drop(id) end
   end
   for id,r in pairs(visible) do
    if not active[id] then
     r.hull=assert(service.bind_replica(r.pawn,r.role))
     r.hull.team=r.team
     active[id]=r
     local ok,why=pcall(movement,r.pawn,r.role)
     if not ok then drop(id);error(why) end
    end
    -- FIX(vehicle-seat-heading) T3BackEndServer#1279 [MUST STAY ACTIVE]: the heading the host gives a hull while no
    -- controller here holds it, for the moment this player is seated in it (vehicle_driver.lua start() takes it once).
    -- Once this player's controller holds the hull it is no longer written: the view this Starter had on foot could
    -- have turned the hull by then. A rotation that can't be read leaves no heading.
    -- Depends on: APawn.Controller naming only this player's own controller on a Starter; this scan running at least
    -- once between the hull standing empty and this player being seated in it.
    if not valid(r.pawn.Controller) then
     local read,rot=pcall(function() return r.pawn:K2_GetActorRotation() end)
     local yaw=read and type(rot)=='table' and rot.Yaw
     r.heading=type(yaw)=='number' and yaw==yaw and math.abs(yaw)<math.huge and yaw or nil
    end
    -- Mirror the host's visual slope on the local query boxes. Do not
    -- change replicated pawn transforms or take control of another player.
    -- FIX(vehicle-nose-drawn) T3BackEndServer#1204 [MUST STAY ACTIVE]: never the boxes this player drives: the drawn
    -- attitude carries the look's lean, which would put them in the ground; the driver leans them by the hull's own.
    -- Depends on: vehicle_driver.lua's body() naming the query body of the ride it drives.
    -- FIX(vehicle-local-row-refresh) T3FrontEndClient#869 [MUST STAY ACTIVE]: keep the last valid query pose.
    -- Depends on: fleet.lookup clearing rotationMiss only after checking the local model again.
    if not same(r.hull.body,driven) then
     if not r.rotationMiss then
      -- FIX(vehicle-pack-seat-frame) T3FrontEndClient#258
      -- Depends on: vehicle_model undoing the mesh's local quarter turn before copying attitude onto boxes.
      local rot=r.actor.RootComponent.RelativeRotation
      if r.model and r.model.bodyRotation then rot=r.model.bodyRotation(rot) end
      r.hull.body:K2_SetRelativeRotation({Pitch=rot.Pitch,Yaw=rot.Yaw,Roll=rot.Roll},false,{},true)
     end
    end
   end
  end
  -- FIX(vehicle-rider-seat-hidden) T3BackEndServer#1288, #1121 [MUST STAY ACTIVE]: a rider at a seat the pack
  -- doesn't draw (TA's bSeatVisible false, or no row saying true) is not drawn on this Starter. The host only seats the
  -- body; here the rider's own parts, named one by one (its third-person body, its gun and its jetpack, the parts
  -- spectator_client.lua hides), are set invisible, locally. Nothing else is: whatever else is attached to the body stays drawn, and a
  -- carried flag is always drawn. The actor is never hidden: a hidden actor with its collision off is relevant to
  -- nobody (AActor::IsNetRelevantFor), and its other components (the ValPingComponent enemy check #1138 relies on) are
  -- left alone. Only a part that was visible is hidden, and only what was hidden here is shown again.
  -- Depends on: vehicle_seat.lua reserve() seating the body on the hull's capsule at Driver or Passenger; the shared
  -- rows' visible flag per seat (vehicle_model.lua seatPlace()); view.tick() running look() with each scan, whether
  -- refresh() fails or not; ValCharacter GetMesh3P, GetGunMesh3P and GetJetpackMesh returning parts the body owns.
  -- FIX(vehicle-rider-seat-shown) T3BackEndServer#1288 [MUST STAY ACTIVE]: what this Starter hid is shown again as soon
  -- as the body is not parked at a hidden seat of a hull it knows: an exit, a wreck, a death, a disconnect, a new body,
  -- another controller, the ride or hull gone, a round or match end, the vehicles stopping, or an error here. Showing
  -- wins: a body, hull or seat that can't be read is shown. The player's own body is shown the moment it is theirs again.
  -- Depends on: view.tick() calling look() every scan and own() every frame; close() calling showAll().
  local looks,meshClass,flagClass,lookFault={},nil,nil,false
  local PARTS={'GetMesh3P','GetGunMesh3P','GetJetpackMesh'}
  local function ownedMesh(c,body,restoring)
   if not valid(meshClass) then meshClass=StaticFindObject('/Script/Engine.MeshComponent') end
   if not (valid(meshClass) and valid(body) and valid(c) and c:IsA(meshClass)
      and same(body:GetWorld(),world) and same(c:GetWorld(),world)) then return false end
   local owner=c:GetOwner()
   if restoring and owner==nil then error('missing mesh owner') end
   return same(owner,body)
  end
  -- Getters can change while a rider is hidden. A saved address alone is not ownership.
  local function currentPart(c,body)
   for _,name in ipairs(PARTS) do
    local ok,part=pcall(function() return body[name](body) end)
    if ok and same(part,c) then return ownedMesh(c,body),name end
   end
   return false
  end
  -- The rider's own parts, by name. A getter that can't be read leaves its part drawn.
  local function parts(body)
   if not valid(meshClass) then meshClass=StaticFindObject('/Script/Engine.MeshComponent') end
   assert(valid(meshClass),'mesh_class_required')
   if flagClass==nil then flagClass=StaticFindObject('/Script/Topaz.TopPickup_Flag') or false end
   local found={}
   for _,name in ipairs(PARTS) do
    local ok,c=pcall(function() return body[name](body) end)
    if ok and valid(c) then found[#found+1]=c end
   end
   local kept={}
   for _,c in ipairs(found) do
    local o=c:GetOwner()
    -- Only the body's own; never a flag's, whatever reaches this list.
    if c:IsA(meshClass) and same(o,body) and not (flagClass and valid(flagClass) and o:IsA(flagClass)) then
     kept[#kept+1]=c
    end
   end
   return kept
  end
  -- Remember a bound attachment even if enumeration misses its rider. This can only
  -- suppress pose-only recovery, never authorize a write. A real detach ends that ride.
  local listed={}
  local function remember(body,root,hull)
   listed[body:GetAddress()]={body=body,name=body:GetFullName(),root=root,
                              hull=hull,hullName=hull:GetFullName(),parent=hull.RootComponent}
  end
  local function attached(l)
   return valid(l.body) and valid(l.hull) and same(l.body:GetWorld(),world) and same(l.hull:GetWorld(),world)
      and l.body:GetFullName()==l.name and l.hull:GetFullName()==l.hullName
      and same(l.body.RootComponent,l.root) and same(l.hull.RootComponent,l.parent)
      and same(l.root:GetAttachParent(),l.parent)
  end
  local function pruneListed()
   for key,l in pairs(listed) do
    local ok,still=pcall(attached,l)
    if ok and still then l.misses=nil
    elseif not ok and (l.misses or 0)<5 then l.misses=(l.misses or 0)+1
    else listed[key]=nil end
   end
  end
  -- The parked bodies at a seat the rows don't draw, by address. A hull that can't be read hides nobody.
  local function hiddenSeats(proofs)
   local want={}
   for _,r in pairs(active) do
    pcall(function()
     local car=r.pawn
     assert(valid(car) and same(car:GetWorld(),world),'hull_gone')
     local root=car.RootComponent
     local children=root.AttachChildren
     local n=children and children:GetArrayNum() or 0
     assert(n>=0 and n<=16,'crew_count')
     for i=1,n do
      local c=children[i]
      if valid(c) and same(c:GetAttachParent(),root) then
       local seat=c:GetAttachSocketName():ToString():lower()
       local body=c:GetOwner()
       if (seat=='driver' or seat=='passenger') and valid(body) and not body:HasAuthority()
          and same(body.RootComponent,c) and same(body:GetAttachParentActor(),car) and env.infantry(body) then
        remember(body,c,car)
        if not valid(body.Controller) and not valid(body.PlayerState)
           and r.model.seatPlace(seat=='passenger').visible==false then
         local key,id,role=body:GetAddress(),r.id,r.role
         want[key]=body
         proofs[key]=function()
          return valid(body) and valid(car) and not body:HasAuthority() and not car:HasAuthority()
             and same(car:GetWorld(),world) and same(body:GetWorld(),world)
             and same(body.RootComponent,c) and same(c:GetOwner(),body)
             and same(car.RootComponent,root) and same(root:GetOwner(),car)
             and c:GetAttachSocketName():ToString():lower()==seat
             and same(body:GetAttachParentActor(),car) and same(c:GetAttachParent(),root)
             and not valid(body.Controller) and not valid(body.PlayerState)
             and active[id]==r and r.role==role and same(r.pawn,car)
         end
        end
       end
      end
     end
    end)
   end
   return want
  end
  local restoreRetries=5
  -- Beyond the normal retry window, a recovered part also needs an intact,
  -- living infantry body back on foot or in a newly confirmed visible seat.
  local function restore(key,closing,visible)
   local l=looks[key]
   if not l then return end
   -- Only a failed read may be temporary. A changed owner, getter or identity retires
   -- that part for good. Always allow the remaining verified parts to be shown.
   for a,part in pairs(l.had) do
    local writing,waiting=false,false
    local ok=pcall(function()
     local c,body=part.mesh,l.body
     if valid(c) and valid(body) and body:GetAddress()==key and body:GetFullName()==l.name
        and c:GetAddress()==a and c:GetFullName()==part.name
        and ownedMesh(c,body,true) then
      local named=body[part.getter](body)
      if named==nil then error('missing rider part') end
      if not same(named,c) then return end
      if (part.misses or 0)>restoreRetries and not (visible and visible()) then
       local root=body.RootComponent
       if not (valid(body.PlayerState) and body.PlayerState.r_bDead==false
          and same(root,body.CapsuleComponent) and same(root:GetOwner(),body)
          and not valid(root:GetAttachParent())) then waiting=true;return end
      end
      if not ownedMesh(c,body,true) or c:GetAddress()~=a or c:GetFullName()~=part.name
         or body:GetFullName()~=l.name or looks[key]~=l then return end
      writing=true
      c:SetVisibility(true,false)
     end
    end)
    local limit=closing and restoreRetries or 30
    if (not ok or waiting) and not writing and (part.misses or 0)<limit then part.misses=(part.misses or 0)+1
    else l.had[a]=nil end
   end
   if not next(l.had) then looks[key]=nil end
  end
  local function showAll(closing)
   for key in pairs(looks) do restore(key,closing) end
  end
  -- FIX(vehicle-rider-attachment) T3BackEndServer#1374: a pose-only model has no owner.
  -- Depends on: the host attaching the infantry capsule at Driver/Passenger with the pack's
  -- seatPlace offset. Match only a unique offset on that socket, never a nearby vehicle.
  local homes,seats={},nil
  local function offset(c)
   local p=c.RelativeLocation
   if p and math.abs(p.X)<1e7 and math.abs(p.Y)<1e7 and math.abs(p.Z)<1e7 then return {p.X,p.Y,p.Z} end
  end
  local function gap2(a,b)
   return (a[1]-b[1])^2+(a[2]-b[2])^2+(a[3]-b[3])^2
  end
  local function seatRows()
   if seats then return seats end
   local result={driver={},passenger={}}
   for _,choice in ipairs(env.rows.vehicles.choices) do
    -- The descriptor is pure. Do not spawn an observer, load assets or allocate a fleet id.
    local model=assert(env.fleet.observer(choice.spec.role))
    for _,seat in pairs(choice.seats) do
     local name=seat.bone:lower()
     if result[name] then
      local place=model.seatPlace(name=='passenger')
      assert(place.name==seat.name and place.bone==seat.bone,'wrong_seat')
      result[name][#result[name]+1]={place=place,role=choice.spec.role}
      -- vehicle-rider-pose: the same seat with the body sitting on its rider place. Where that capsule goes depends on
      -- the body's class (its base mesh offset) and whether it passes the checks: worked out once per class, the
      -- way the host works it out for the body it seats (vehicle_seat.lua seatOffset()).
      if place.rider then
       local byClass,said,failed,swept={},{},{},nil
       result[name][#result[name]+1]={place=place,role=choice.spec.role,rider=true,capsule=function(body)
        local class=body:GetClass():GetFullName()
        if byClass[class]~=nil then return byClass[class] or nil end
        -- Only a capsule or another scale (the pack's, fixed for the match) is kept for the class. Any other failure
        -- can be how this body is now (its 3P mesh, its skeleton or a part not ready yet), while the host works the
        -- place out again at every boarding: that body is read again, at most once a second (a read walks its
        -- skeleton), so a rider the host seats on the rider place is matched and posed here once the body is
        -- ready. A bone still missing or moved after 10 s on the same body stays for that body. Each reason is said
        -- once per seat; an entry goes with its body, and when the body leaves the seat: this is asked for a body on
        -- the seat at every scan, so an entry not asked for in a second is forgotten, and a body that boards again
        -- is read again (T3BackEndServer#1635 review).
        local now=riderNow or 0
        if not swept or now<swept or now-swept>=1 then
         swept=now
         for key,f in pairs(failed) do
          if not (valid(f.body) and f.body:GetFullName()==f.name) or now<f.seen or now-f.seen>1 then failed[key]=nil end
         end
        end
        local key,bodyName=body:GetAddress(),body:GetFullName()
        local f=failed[key]
        if f and (f.name~=bodyName or now<f.first or now<f.seen or now-f.seen>1) then f=nil end -- left the seat
        if f then f.seen=now end
        if f and (f.kept or now-f.at<1) then return nil end
        local capsule,why=model.riderCapsule(name=='passenger',body)
        if capsule or why=='scale' then
         byClass[class],failed[key]=capsule or false,nil
        else
         f=f or {body=body,name=bodyName,first=now}
         f.at,f.seen=now,now
         f.kept=(why=='bone_missing' or why=='bone_moved') and now-f.first>=10
         failed[key]=f
        end
        local line=tostring(why)
        if not capsule and why~='no_rider' and env.report and not said[line] then
         said[line]=true
         env.report('VEHICLE_RIDER_POSE|fallback|'..seat.name..'|'..tostring(why))
        end
        return capsule or nil
       end}
      end
     end
    end
   end
   seats=result
   return seats
  end
  local function resolve(socket,p,role,body)
   if not p or gap2(p,{0,0,0})<=1 then return end
   local found
   for _,row in ipairs(seatRows()[socket] or {}) do
    local at=row.place.location
    if row.rider then
     local capsule=valid(body) and row.capsule(body)
     at=capsule and capsule.location
    end
    if at and (not role or row.role==role) and gap2(p,at)<=1 then
     if found then return nil,true end
     found=row
    end
   end
   return found
  end
  -- If two vehicles use this offset, the other occupied seat can identify the role.
  -- A parked infantry capsule on this same hull is required, never a nearby model or proxy.
  local function seatFor(root,hull,role)
   local socket=root:GetAttachSocketName():ToString():lower()
   local p=offset(root)
   local row,ambiguous=resolve(socket,p,role,root:GetOwner())
   if not ambiguous or role then return row end
   local parent=hull.RootComponent
   local children=parent.AttachChildren
   local n=children and children:GetArrayNum() or 0
   if n<2 or n>16 then return end
   local opposite=socket=='driver' and 'passenger' or 'driver'
   for i=1,n do
    local other=children[i]
    if valid(other) and not same(other,root) and same(other:GetAttachParent(),parent)
       and other:GetAttachSocketName():ToString():lower()==opposite then
     local crew=other:GetOwner()
     if valid(crew) and same(crew.RootComponent,other) and same(crew.CapsuleComponent,other)
        and same(crew:GetWorld(),world) and crew.bReplicates==true and not crew:HasAuthority()
        and env.infantry(crew) and same(crew:GetAttachParentActor(),hull)
        and not valid(crew.Controller) and not valid(crew.PlayerState) then
      if row then return end
      local witness=resolve(opposite,offset(other),nil,crew)
      if not witness then return end
      row=resolve(socket,p,witness.role,root:GetOwner())
      if not row then return end
     end
    end
   end
   return row
  end
  -- A late observer may first see this rider aboard. ACharacter keeps the smoothing
  -- target for its own Mesh. Never use it for a separate third-person component.
  local offsetChecked,offsetAttempts=nil,0
  local function savedOffset(body,mesh)
   if not same(body.Mesh,mesh) then return end
   if not offsetChecked and offsetAttempts<3 then
    offsetAttempts=offsetAttempts+1
    offsetChecked=pcall(env.signature,'/Script/Engine.Character:GetBaseTranslationOffset',{{'ReturnValue','StructProperty',0}})
   end
   if not offsetChecked then return end
   local v=body:GetBaseTranslationOffset()
   if v and v.X^2+v.Y^2+v.Z^2<=250^2 then return {v.X,v.Y,v.Z} end
  end
  local function parkedReplica(body,hull)
   return valid(body) and valid(hull) and env.matchLive() and body.bReplicates==true
      and hull.bReplicates==true and not body:HasAuthority() and not hull:HasAuthority()
  end
  local function stillSeated(body,root,hull,row,role)
   if not valid(body) or not valid(root) or not valid(hull) then return false end
   local parent=hull.RootComponent
   return same(root,body.RootComponent) and same(root,body.CapsuleComponent) and same(root:GetOwner(),body)
      and same(hull:GetWorld(),world) and same(parent,hull.CapsuleComponent) and same(parent:GetOwner(),hull)
      and same(body:GetAttachParentActor(),hull) and same(root:GetAttachParent(),parent)
      and seatFor(root,hull,role)==row
      and not valid(body.Controller) and not valid(body.PlayerState)
  end
  local function meshHome(body,root,key,parked,nextHomes,hull,role,known)
   local mesh=body:GetMesh3P()
   if not (ownedMesh(mesh,body) and same(mesh:GetAttachParent(),root) and mesh:GetCollisionEnabled()==0) then return end
   local meshName=mesh:GetFullName()
   if type(meshName)~='string' or meshName=='' then return end
   local p=offset(mesh)
   if not p then return end
   if not parked then
    if gap2(p,{0,0,0})<=250^2 then
     nextHomes[key]={body=body,name=body:GetFullName(),mesh=mesh,meshName=meshName,root=root,p=p}
    end
    return
   end
   local old=homes[key]
   local primary=same(body.Mesh,mesh)
   local name=body:GetFullName()
   if type(name)~='string' or name=='' then return end
   local v
   if old then
    if not (same(old.body,body) and old.name==name and same(old.root,root)
        and same(old.mesh,mesh) and old.meshName==meshName) then return end
    old.gaps=0
    nextHomes[key]=old
    v=old.p
   else
    v=savedOffset(body,mesh)
   end
   -- Leave small animation and network smoothing offsets alone. A getter can run
   -- after a detach, a possession change or a replacement of the render component.
   if not v or gap2(p,v)<=100^2 or not valid(body) or not valid(mesh) then return end
   -- RelativeLocation can itself trigger an attachment or ownership change.
   local now=offset(mesh)
   if not now or gap2(now,p)~=0 or not valid(body) or not valid(mesh) then return end
   if not (parkedReplica(body,hull) and same(body:GetMesh3P(),mesh) and (old or same(body.Mesh,mesh))
      and body:GetAddress()==key and body:GetFullName()==name and mesh:GetFullName()==meshName
      and mesh:GetCollisionEnabled()==0) then return end
   if known and not same(known.pawn,hull) then return end
   -- The last getter may return the old mesh after a transfer. Read ownership
   -- after confirming the seat, then verify both attachments and direct state.
   if not (valid(mesh) and same(body:GetMesh3P(),mesh)
      and stillSeated(body,root,hull,parked,role) and ownedMesh(mesh,body)
      and mesh:GetFullName()==meshName and same(mesh:GetAttachParent(),root)
      and same(root:GetAttachParent(),hull.RootComponent) and same(body.RootComponent,root)
      and seatFor(root,hull,role)==parked) then return end
   if (primary or not old) and not same(body.Mesh,mesh) then return end
   if not valid(mesh) or not valid(body) or not valid(hull) or not valid(root)
      or valid(body.Controller) or valid(body.PlayerState) then return end
   if known and (known.role~=role or active[known.id]~=known) then return end
   if closed then return end
   mesh:K2_SetRelativeLocation({X=v[1],Y=v[2],Z=v[3]},false,{},true)
  end
  -- FIX(vehicle-rider-pose) T3BackEndServer#1452 #1121: a rider the host seated on a seat's rider place (its capsule
  -- offset is the one riderCapsule() gives this body's class) sits in the pack's clip: single node, held still at the
  -- clip's flat frame (at.flat; the lean is vehicle-rider-lean's). The clip is the most specific pack set
  -- for the body's armor (BP_TopazCharacter_<Light|Medium|Heavy>_C: 0, 1, 2) and the hull's team, then the first
  -- clip whose when holds, else the one without when. Only state changes play: a new rider, another clip, a rider gone.
  -- Anything that ends the seat (leaving, a wreck, death, a new body or mesh, the player's own body back, an error,
  -- close) puts back the mode the mesh had (its anim blueprint). A rider the host left at today's place matches no
  -- rider row and keeps today's pose.
  -- Depends on: vehicle_model.lua seatPlace().rider and riderCapsule(); vehicle_seat.lua seatOffset() on the host;
  -- UE 5.3's SetAnimationMode needing both its parameters through UE4SS (vehicle-anim-mode-arguments).
  local seated,wantPose={},{}
  local view -- vehicle-rider-lean: the station's view, for the Starter's view.riderLean (set below)
  local ARMOR={Light=0,Medium=1,Heavy=2}
  local function holds(when,hull,k)
   if when.input~='forward_speed' then return false end -- throttle, steering and boost are the pilot's alone
   local ok,v=pcall(function()
    local vel,yaw=hull:GetVelocity(),math.rad(hull:K2_GetActorRotation().Yaw)
    return vel.X*math.cos(yaw)+vel.Y*math.sin(yaw)
   end)
   if not ok or type(v)~='number' then return false end
   v=v/k -- source units a second, as the pack's thresholds
   if when.gt~=nil then return v>when.gt end
   if when.lt~=nil then return v<when.lt end
   if when.eq~=nil then return v==when.eq end
   return false
  end
  local function clipFor(rider,body,hull,team)
   local armor=ARMOR[body:GetClass():GetFullName():match('%.BP_TopazCharacter_(%a+)_C$') or '']
   if armor==nil then return nil end
   local best,score
   for _,set in ipairs(rider.sets) do
    -- A hull whose team this Starter can't tell takes any team's set; a known team prefers its own.
    if (set.armor==nil or set.armor==armor) and (set.team==nil or team==nil or set.team==team) then
     local n=(set.armor~=nil and 2 or 0)+(set.team~=nil and set.team==team and 1 or 0)
     if not score or n>score then best,score=set,n end
    end
   end
   if not best then return nil end
   local fallback
   for _,clip in ipairs(best.clips) do
    if clip.when then
     if holds(clip.when,hull,rider.scale) then return clip end
    elseif not fallback then fallback=clip end
   end
   return fallback
  end
  -- FIX(vehicle-rider-lean) T3BackEndServer#1654 #1452 T3FrontEndClient#1119: a posed rider tilts with the vehicle as
  -- drawn here, as TA's rider hangs on the seat socket: on every vehicle and seat, for this player's own ride and
  -- everyone else's. The shown part's tilt (view.riderLean: its tilt from level on the hull, in the world and its
  -- own pitch and roll, the Grav Cycle's lean copy included, read once a frame per hull for all its riders) turns the rider's own third-person mesh about
  -- the part's origin, locally; its heading never changes. The host, the capsule, the hit boxes, shots and the camera
  -- stay as they are. A rider is written again only when the tilt or the part changed. The owner is checked in full
  -- at each scan and at the first lean; every other write checks that the mesh still hangs on the body's capsule and
  -- the capsule on the hull. The mesh's place under the lean is kept and put back when the part is lost or
  -- level, and by unpose(): leaving the seat, a new body or mesh, the own body back, an error or close. Only what this
  -- wrote and is still there is put back. It writes only while the body owns the mesh, the mesh hangs on the body's
  -- capsule, the capsule on the hull and the hull is the fleet's for that id. A place something else wrote since becomes
  -- the place under the lean, once, with one line.
  -- Depends on: vehicle_nozzles.lua view.riderLean (the Starter only; the host seats no posed rider); unpose()
  -- calling unlean(); view.tick() calling leanSync() every frame; the rider's capsule at world scale 1.
  local leanFault,leanMoved
  -- FIX(vehicle-rider-tilt-lines) T3BackEndServer#1654: a Starter on the test channel (T3BackEndServer#1512) says where a
  -- rider's tilt stops, on every vehicle and seat: that leanSync() runs with riders seated, no ride id, no part shown,
  -- no reading, level, which owner check failed, off the seat; the first tilt read and written, and the place read
  -- back on the next frame (same=0: something wrote the mesh after us). Once per ride id and reason, at most
  -- TILT_LINES a match, no names.
  -- Depends on: client.lua passing testLogging on as env.test_logging; leanSync() and leanTo() the only writers.
  local TILT_LINES,tiltLines,tiltSaid=64,0,{}
  local function tiltOn() return env.test_logging==true and tiltLines<TILT_LINES end
  local function tiltNote(key,line)
   if not tiltOn() or tiltSaid[key] then return end
   tiltSaid[key]=true
   tiltLines=tiltLines+1
   pcall(env.report,'VEHICLE_RIDER_TILT|'..line)
  end
  local function num(n) return type(n)=='number' and ('%.2f'):format(n) or '?' end
  local function xyzOf(v) return type(v)=='table' and (num(v.X)..','..num(v.Y)..','..num(v.Z)) or '?' end
  local function vec(v) return {X=v.X,Y=v.Y,Z=v.Z} end
  local function rot(r) return {Pitch=r.Pitch,Yaw=r.Yaw,Roll=r.Roll} end
  local function near(a,b) return math.abs(a.X-b.X)<=.01 and math.abs(a.Y-b.Y)<=.01 and math.abs(a.Z-b.Z)<=.01 end
  local function turnOf(r) return env.shapes.rotator_quat({r.Pitch,r.Yaw,r.Roll}) end
  local function sameTurn(r,q)
   local p=turnOf(r)
   return math.abs(p.X*q.X+p.Y*q.Y+p.Z*q.Z+p.W*q.W)>=1-1e-9
  end
  local function inverse(q) return {X=-q.X,Y=-q.Y,Z=-q.Z,W=q.W} end
  local function leanOwner(s)
   local body,mesh,hull=s.body,s.mesh,s.hull
   local root=valid(body) and body.RootComponent
   local known=s.id and active[s.id]
   return valid(mesh) and valid(hull) and valid(root) and known and same(known.pawn,hull)
      and mesh:GetFullName()==s.meshName and ownedMesh(mesh,body) and same(body:GetMesh3P(),mesh)
      and same(mesh:GetAttachParent(),root) and same(root:GetAttachParent(),hull.RootComponent)
      and same(body:GetAttachParentActor(),hull) and not valid(body.Controller) and not valid(body.PlayerState)
  end
  -- vehicle-rider-tilt-lines: the first of leanOwner()'s checks that fails, in its order.
  local function ownerWhy(s)
   local body,mesh,hull=s.body,s.mesh,s.hull
   if not valid(mesh) then return 'mesh' end
   if not valid(hull) then return 'hull' end
   local root=valid(body) and body.RootComponent
   if not valid(root) then return 'body' end
   local known=s.id and active[s.id]
   if not known then return 'ride' end
   if not same(known.pawn,hull) then return 'other_hull' end
   if mesh:GetFullName()~=s.meshName then return 'mesh_name' end
   if not ownedMesh(mesh,body) then return 'mesh_owner' end
   if not same(body:GetMesh3P(),mesh) then return 'mesh_3p' end
   if not same(mesh:GetAttachParent(),root) then return 'mesh_parent' end
   if not same(root:GetAttachParent(),hull.RootComponent) then return 'capsule_parent' end
   if not same(body:GetAttachParentActor(),hull) then return 'body_parent' end
   if valid(body.Controller) then return 'controller' end
   if valid(body.PlayerState) then return 'player_state' end
   return 'none'
  end
  -- vehicle-rider-lean: still seated where the lean was written, between the full checks.
  local function leanSeated(s)
   local root=valid(s.body) and s.body.RootComponent
   return valid(s.mesh) and valid(s.hull) and valid(root) and same(s.mesh:GetAttachParent(),root)
      and same(root:GetAttachParent(),s.hull.RootComponent)
  end
  local function unlean(s)
   local l=s.lean
   s.lean=nil
   if not l then return end
   local mesh=s.mesh
   if not (valid(mesh) and mesh:GetFullName()==s.meshName and ownedMesh(mesh,s.body)) then return end
   if near(mesh.RelativeLocation,l.wrote.location) then mesh:K2_SetRelativeLocation(l.rest.location,false,{},true) end
   if sameTurn(mesh.RelativeRotation,l.wrote.turn) then
    mesh:K2_SetRelativeRotation(l.rest.rotation,false,{},true)
   end
  end
  local function leanTo(s,f,full)
   if full or not s.lean then
    if not leanOwner(s) then -- the next scan sees where the rider went
     if tiltOn() then local why=ownerWhy(s);tiltNote('owner|'..why..'|'..tostring(s.id),'refused|owner_'..why..'|id='..tostring(s.id)) end
     return unlean(s)
    end
   elseif not leanSeated(s) then
    tiltNote('seated|'..tostring(s.id),'refused|not_seated|id='..tostring(s.id))
    return unlean(s)
   end
   local mesh,l=s.mesh,s.lean
   local rest
   if l then
    rest=l.rest
    local at,turn=mesh.RelativeLocation,mesh.RelativeRotation
    local moved=not near(at,l.wrote.location) or not sameTurn(turn,l.wrote.turn)
    if not near(at,l.wrote.location) then rest.location=vec(at) end
    if not sameTurn(turn,l.wrote.turn) then rest.rotation=rot(turn) end
    if moved and not leanMoved then
     leanMoved=true
     env.report('VEHICLE_RIDER_LEAN|moved')
    end
   else
    rest={location=vec(mesh.RelativeLocation),rotation=rot(mesh.RelativeRotation)}
   end
   local sh,root=env.shapes,s.body.RootComponent
   local at,qb=root:K2_GetComponentLocation(),turnOf(root:K2_GetComponentRotation())
   local back=inverse(qb)
   -- The lean and its pivot in the capsule's own space; the mesh's place under the lean turned about it.
   local turn=sh.quat_mul(sh.quat_mul(back,f.turn),qb)
   local pivot=sh.rotate(back,{f.pivot[1]-at.X,f.pivot[2]-at.Y,f.pivot[3]-at.Z})
   local r=rest.location
   local d=sh.rotate(turn,{r.X-pivot[1],r.Y-pivot[2],r.Z-pivot[3]})
   local scale=vec(mesh.RelativeScale3D)
   local place={X=pivot[1]+d[1],Y=pivot[2]+d[2],Z=pivot[3]+d[3]}
   local q=sh.quat_mul(turn,turnOf(rest.rotation))
   -- What this writes is known before the write: a setter that fails after taking effect is still put back.
   s.lean={rest=rest,part=f.part,pitch=f.pitch,roll=f.roll,wrote={location=place,turn=q}}
   mesh:K2_SetRelativeTransform({Rotation=q,Translation=place,Scale3D=scale},false,{},true)
   s.lean.wrote={location=vec(mesh.RelativeLocation),turn=turnOf(mesh.RelativeRotation)}
   -- vehicle-rider-tilt-lines: the place written, and read back on the next frame.
   if tiltOn() and not tiltSaid['back|'..tostring(s.id)] then
    tiltNote('wrote|'..tostring(s.id),('wrote|id=%s|pitch=%s|roll=%s|place=%s|rest=%s'):format(tostring(s.id),num(f.pitch),
     num(f.roll),xyzOf(s.lean.wrote.location),xyzOf(rest.location)))
    s.lean.back=true
   end
  end
  -- vehicle-rider-lean: per hull id, the handle of the part shown for it, looked up again at each scan and as soon as
  -- that part is no longer the one drawn (the Grav Cycle's copy shown or retired).
  local leanParts,TILT={},.01
  local function still(l,f) return l.part==f.part and math.abs(l.pitch-f.pitch)<TILT and math.abs(l.roll-f.roll)<TILT end
  local function leanSync(scanned)
   if not next(seated) then leanParts={};return end
   if tiltOn() and not tiltSaid.sync then
    local n=0
    for _ in pairs(seated) do n=n+1 end
    tiltNote('sync','sync|riders='..n)
   end
   local frames={}
   for key,s in pairs(seated) do
    local ok,why=pcall(function()
     -- vehicle-rider-tilt-lines: the place written on the frame before, as it reads now.
     local back=s.lean and s.lean.back and s.lean
     if back then
      back.back=nil
      local m=s.mesh
      if valid(m) then
       local kept=near(m.RelativeLocation,back.wrote.location) and sameTurn(m.RelativeRotation,back.wrote.turn)
       tiltNote('back|'..tostring(s.id),('back|id=%s|same=%d|place=%s|wrote=%s'):format(tostring(s.id),kept and 1 or 0,
        xyzOf(m.RelativeLocation),xyzOf(back.wrote.location)))
      end
     end
     if not s.id then tiltNote('no_id','refused|no_id');return unlean(s) end
     local f=frames[s.id]
     if f==nil then
      local h=leanParts[s.id]
      if scanned or not (h and h.shown()) then
       h=view and view.riderLean and view.riderLean(s.id) or nil
       leanParts[s.id]=h
      end
      f=h and h.read() or false
      if f then f.part=h.part end
      frames[s.id]=f
      if not h then tiltNote('part|'..s.id,'refused|no_part|id='..tostring(s.id))
      elseif not f then tiltNote('read|'..s.id,'refused|no_read|id='..tostring(s.id)) end
     end
     -- Level: the place at rest, exactly.
     if not f or (math.abs(f.pitch)<TILT and math.abs(f.roll)<TILT) then
      if f then tiltNote('level|'..s.id,'refused|level|id='..tostring(s.id)) end
      return unlean(s)
     end
     tiltNote('tilt|'..s.id,('read|id=%s|pitch=%s|roll=%s'):format(tostring(s.id),num(f.pitch),num(f.roll)))
     local l=s.lean
     if l and still(l,f) and (not scanned or (leanOwner(s)
        and near(s.mesh.RelativeLocation,l.wrote.location) and sameTurn(s.mesh.RelativeRotation,l.wrote.turn))) then
      return
     end
     leanTo(s,f,scanned)
    end)
    if not ok and seated[key]==s then
     pcall(unlean,s)
     if not leanFault then
      leanFault=true
      env.report('VEHICLE_RIDER_LEAN|error|'..tostring(why):gsub('[%c|]',' '):sub(1,120))
     end
    end
   end
  end
  local function unpose(key)
   local s=seated[key]
   seated[key]=nil
   if not s then return end
   pcall(unlean,s) -- vehicle-rider-lean
   pcall(function()
    if valid(s.mesh) and s.mesh:GetFullName()==s.meshName then
     s.mesh:Stop()
     s.mesh:SetAnimationMode(s.mode,true)
    end
   end)
  end
  local function poseSync()
   for key,s in pairs(seated) do
    local w=wantPose[key]
    if not (w and same(w.body,s.body) and valid(s.mesh) and same(w.body:GetMesh3P(),s.mesh)) then unpose(key) end
   end
   for key,w in pairs(wantPose) do
    if closed then return end
    local ok,why=pcall(function()
     local clip=clipFor(w.rider,w.body,w.hull,w.team)
     local s=seated[key]
     if s and clip and s.asset==clip.asset and s.at==clip.at then
      -- FIX(vehicle-rider-lean-id) T3BackEndServer#1654: the seat's ride id and hull come from every scan, also while
      -- the clip stays the same. A rider posed before the ride was bound (the clip loads first, the id comes with
      -- the binding: .002, 0.6 s apart) kept no id, and leanSync() put that rider back level on every frame, silently:
      -- on the Shrike, whose rider keeps one clip, always.
      -- Depends on: riderScan() naming the ride id and hull in wantPose at each scan; leanOwner() checking both.
      s.hull,s.id=w.hull,w.id
      return
     end
     if not clip then unpose(key);return end
     local mesh=w.body:GetMesh3P()
     assert(valid(mesh) and same(mesh,w.body.Mesh),'rider mesh')
     local full=clip.asset..'.'..assert(clip.asset:match('([^/]+)$'),'rider clip')
     local asset=StaticFindObject(full)
     if not valid(asset) then asset=env.load(full) end
     assert(valid(asset) and asset:GetFullName()=='AnimSequence '..full,'rider clip')
     local mode=s and s.mode or mesh:GetAnimationMode()
     seated[key]={body=w.body,mesh=mesh,meshName=mesh:GetFullName(),mode=mode,asset=clip.asset,at=clip.at,
                  hull=w.hull,id=w.id,lean=s and s.lean} -- vehicle-rider-lean: the lean stays with the mesh
     mesh:SetAnimationMode(1,true) -- EAnimationMode 1 = AnimationSingleNode
     mesh:SetAnimation(asset)
     mesh:Stop()
     mesh:SetPosition(clip.at,false)
    end)
    if not ok then
     unpose(key)
     if not lookFault then
      lookFault=true
      env.report('VEHICLE_RIDER_POSE|error|'..tostring(why):gsub('[%c|]',' '):sub(1,120))
     end
    end
   end
  end
  local function riderScan(want,proofs,visible)
   wantPose={}
   local nextHomes={}
   if not (ctx.replica and env.rows and env.rows.vehicles
       and env.fleet.observer and env.matchLive and env.matchLive()) then homes,listed={},{};return end
   local bound={}
   for _,row in pairs(active) do
    if valid(row.pawn) then bound[row.pawn:GetAddress()]=row end
   end
   local function inspect(body)
    if not (valid(body) and body.bReplicates==true and not body:HasAuthority()
       and same(body:GetWorld(),world) and env.infantry(body)) then return end
    local root,key=body.RootComponent,body:GetAddress()
    if not (valid(root) and same(root,body.CapsuleComponent) and same(root:GetOwner(),body)) then return end
    local parent=root:GetAttachParent()
    if not valid(parent) then
     if valid(body.PlayerState) and body.PlayerState.r_bDead==false then meshHome(body,root,key,false,nextHomes) end
     return
    end
    if valid(body.Controller) or valid(body.PlayerState) then return end
    local hull=body:GetAttachParentActor()
    if not (valid(hull) and hull.bReplicates==true and not hull:HasAuthority()
       and same(hull:GetWorld(),world) and hull:GetClass():GetFullName()=='Class /Script/Engine.Character'
       and same(parent,hull.CapsuleComponent) and same(parent,hull.RootComponent) and same(parent:GetOwner(),hull)) then return end
    -- If a previously bound hull drops (including a wreck), preserve the normal reveal
    -- while the old attachment catches up. Do not reclassify it as a pose-only ride.
    local known=bound[hull:GetAddress()]
    if known then remember(body,root,hull)
    elseif listed[key] and same(listed[key].hull,hull) then return end
    if known and not same(known.pawn,hull) then return end
    local role=known and known.role
    local row=seatFor(root,hull,role)
    if not row then return end
    if row.place.visible==false then
     if not known then
      want[key]=body
      proofs[key]=function() return parkedReplica(body,hull) and stillSeated(body,root,hull,row) end
     end
    elseif row.place.visible==true then
     if looks[key] then
      visible[key]=function()
       return parkedReplica(body,hull) and stillSeated(body,root,hull,row,role)
          and (not known or (active[known.id]==known and known.role==role and same(known.pawn,hull)))
      end
     end
     meshHome(body,root,key,row,nextHomes,hull,role,known)
     if row.rider and row.place.rider then
      wantPose[key]={body=body,hull=hull,rider=row.place.rider,team=known and known.team,id=known and known.id}
     end
    end
   end
   local ok,bodies=pcall(FindAllOf,'ValCharacter')
   if ok and bodies then for _,body in ipairs(bodies) do pcall(inspect,body) end end
   -- Enumeration can miss a rider just as the capsule attaches. Carry the same
   -- verified identity for five scans, without treating absence as permission to move it.
   local function carry(old)
    return valid(old.body) and valid(old.mesh) and old.name==old.body:GetFullName()
       and same(old.body.RootComponent,old.root) and same(old.body:GetMesh3P(),old.mesh)
       and old.meshName==old.mesh:GetFullName() and ownedMesh(old.mesh,old.body)
   end
   for key,old in pairs(homes) do
    if not nextHomes[key] and (old.gaps or 0)<5 then
     local ok,samePart=pcall(carry,old)
     if ok and samePart then old.gaps=(old.gaps or 0)+1;nextHomes[key]=old end
    end
   end
   homes=nextHomes
  end
  local function look()
   local ok,why=pcall(function()
    env.signature('/Script/Engine.SceneComponent:IsVisible',{{'ReturnValue','BoolProperty',0}})
    env.signature('/Script/Engine.SceneComponent:SetVisibility',{{'bNewVisibility','BoolProperty',0},{'bPropagateToChildren','BoolProperty',1}})
    pcall(env.signature,'/Script/Valhalla.ValCharacter:GetMesh3P',{{'ReturnValue','ObjectProperty',0}})
    pcall(env.signature,'/Script/Valhalla.ValCharacter:GetGunMesh3P',{{'ReturnValue','ObjectProperty',0}})
    pruneListed()
    local proofs,visible={},{}
    local want=hiddenSeats(proofs)
    if not pcall(riderScan,want,proofs,visible) then homes,wantPose={},{} end
    poseSync() -- vehicle-rider-pose
    for key,l in pairs(looks) do
     if not (valid(l.body) and want[key]==l.body) then restore(key,false,visible[key]) end
    end
    for key,body in pairs(want) do
     if closed then return end
     local l=looks[key] or {body=body,name=body:GetFullName(),had={}}
     looks[key]=l
     local done=pcall(function()
      for _,c in ipairs(parts(body)) do
       local a,name=c:GetAddress(),c:GetFullName()
       if l.had[a] then l.had[a].misses=nil end
       if c:IsVisible() then
        if closed or looks[key]~=l then return end
        if not proofs[key]() then error('seat changed') end
        local root=body.RootComponent
        local parent=root:GetAttachParent()
        local old=l.had[a]
        local stable=type(name)=='string' and name~='' and name==c:GetFullName()
           and type(l.name)=='string' and l.name~='' and l.name==body:GetFullName() and same(l.body,body)
        local verified,getter=currentPart(c,body)
        -- A nested scan or shutdown can already have restored this rider.
        if closed or looks[key]~=l then return end
        if not same(root,body.RootComponent) or not same(parent,root:GetAttachParent())
           or valid(body.Controller) or valid(body.PlayerState) then error('rider left seat') end
        if stable and verified and (not old or (same(old.mesh,c) and old.name==name and old.getter==getter)) then
         l.had[a]={mesh=c,name=name,getter=getter}
         c:SetVisibility(false,false)
        end
       end
      end
     end)
     if not done then restore(key) end
    end
   end)
   if not ok then
    showAll()
    if not lookFault then
     lookFault=true
     env.report('VEHICLE_RIDER_LOOK|error|'..tostring(why):gsub('[%c|]',' '):sub(1,120))
    end
   end
  end
  -- The player's own body is theirs again: shown now, not at the next scan.
  local function own(pc)
   pcall(function()
    local p=valid(pc) and pc.Pawn
    local key=valid(p) and p:GetAddress()
    if key and looks[key] then restore(key) end
    if key then unpose(key) end -- vehicle-rider-pose
   end)
  end
  local function lookup(p)
   assert(paired(world),'station world changed')
   local row,c=env.fleet.lookup(p)
   if row and active[row.id]==row then return row,c end
  end
  local stopping=false
  local function close()
   if closed or stopping then return end
   stopping=true
   -- No later scan runs after close. Spend only the remaining read retries.
   for _=1,1+restoreRetries do
    if not next(looks) then break end
    showAll(true) -- vehicle-rider-seat-shown: the vehicles stop or the map ends
   end
   for key in pairs(seated) do unpose(key) end -- vehicle-rider-pose
   if driver then driver.close() end
   if camera then camera.close() end
   if removeGround then removeGround();removeGround=nil end
   for id in pairs(active) do drop(id) end
   -- FIX(vehicle-pad-and-binding) backend #890, Starter #258
   -- Depends on: removing only the pilot visual after unbinding its hull.
   if env.fleet.close then env.fleet.close() end
   closed=true
  end
  view={refresh=refresh,lookup=lookup,close=close}
  function view.replica(id)
   local r=not closed and active[id]
   if r then return lookup(r.pawn) end
  end
  function view.eachReplica(fn)
   for id in pairs(active) do
    local row=view.replica(id)
    if row then fn(row) end
   end
  end
  function view.driverRow(pc)
   if driver then return driver.current(pc) end
  end
  -- A passenger owns only a motionless Character. Resolve its exact
  -- attachment to our current fleet, never a nearby pawn of the same role.
  local function viewer(pc)
   if not (env.player and paired(world) and valid(pc) and same(pc:GetWorld(),world)
       and pc:IsLocalPlayerController() and not pc:HasAuthority()) then return end
   local p,ps=pc.Pawn,pc.PlayerState
   if valid(p) and valid(ps) and same(p:GetWorld(),world) and not p:HasAuthority()
      and same(p.Controller,pc) and same(p.PlayerState,ps) and ps.r_bDead==false
      and not ps.bIsSpectator and not ps.bOnlySpectator then return p,ps.r_TeamId end
  end
  local function secondSeat(r,team)
   local role=env.rows.roles and env.rows.roles[r.role]
   return not (role and role.driver_only) and r.team==team and (r.role=='grav_cycle' or r.role=='assault_tank')
      and valid(r.pawn) and valid(r.actor) and valid(r.hull.body)
  end
  local function passengerFor(p,team,pc)
   if not p or p.bReplicates~=true or not valid(p.RootComponent)
      or not same(p.RootComponent,p.CapsuleComponent) or not valid(p.CharacterMovement)
      or p:GetClass():GetFullName()~='Class /Script/Engine.Character' then return end
   local parent=p.RootComponent:GetAttachParent()
   if not valid(parent) or p.RootComponent:GetAttachSocketName():ToString():lower()~='passenger' then return end
   local known,ack=pcall(function()return pc.AcknowledgedPawn end)
   if known and ack~=nil and not same(ack,p) then return end
   for _,r in pairs(active) do
    if secondSeat(r,team) and same(parent,r.actor.RootComponent) and same(p:GetAttachParentActor(),r.actor)
       and lookup(r.pawn)==r then
     local ok,anchor=pcall(r.model.passengerAnchor,r.pawn)
     if ok and same(parent,anchor) then return r end
    end
    -- FIX(vehicle-passenger-hull-seat) T3BackEndServer#1231: the host now seats the stand-in on the hull's own capsule,
    -- which reaches every Starter; its model did not reach GS01 (.005). The exact hull, never a nearby one.
    -- Depends on: vehicle_seat.lua boardPassenger() attaching to the hull's RootComponent at 'Passenger'.
    if secondSeat(r,team) and same(parent,r.pawn.RootComponent) and same(p:GetAttachParentActor(),r.pawn)
       and lookup(r.pawn)==r then return r end
   end
  end
  function view.passengerRow(pc)
   local p,team=viewer(pc)
   if p and valid(p.CharacterMovement) and p.CharacterMovement.MovementMode==0 then
    return passengerFor(p,team,pc)
   end
  end
  -- PawnClientRestart applies the local land default before the first
  -- fleet scan can run. UE sends ReplicatedMovementMode to simulated
  -- proxies only. Mirror the host's initial mode once for the acknowledged
  -- autonomous seat. Never fight an authoritative correction after binding.
  local initialized,reported
  local function initializeSeat(pc)
   if not env.player or not valid(pc) or not valid(pc.Pawn) or same(pc.Pawn,initialized) then return end
   initialized=nil -- the next ride can reuse this same parked pawn
   local p,team=viewer(pc)
   if not p or not same(pc.AcknowledgedPawn,p) or not same(pc.PlayerState.PawnPrivate,p)
      or not same(pc.PlayerState:GetWorld(),world) or p.bReplicates~=true
      or p:GetClass():GetFullName()~='Class /Script/Engine.Character'
      or not same(p.CapsuleComponent,p.RootComponent) then return end
   local m=p.CharacterMovement
   if not valid(m) then return end
   local r=lookup(p)
   local mode=r and 5 or 0
   if not r then r=passengerFor(p,team,pc) end
   if not r or r.team~=team then return end
   local prior=m.MovementMode
   if prior==mode then initialized=p;return end
   if prior~=1 and prior~=3 then return end -- ordinary walk or fall after restart
   if p:GetLocalRole()~=2 or not same(p.RootComponent:GetOwner(),p) or not same(m:GetOwner(),p) then return end
   initialized=p
   env.signature('/Script/Engine.CharacterMovementComponent:SetMovementMode',
      {{'NewMovementMode','ByteProperty',0},{'NewCustomMode','ByteProperty',1}})
   m:SetMovementMode(mode,0)
   assert(m.MovementMode==mode,'seat movement refused')
   env.report('VEHICLE_RESTART|id='..r.id..'|from='..prior..'|to='..mode)
  end
  -- The server disables collision on the seated infantry bodies and the
  -- passenger proxy. bActorEnableCollision is local, so a client turning
  -- its own hull can hit those capsules. Ignore them for that sweep only.
  function ctx.turnCrew(car)
   local pilot,team=viewer(env.pc)
   if not same(pilot,car) then return end
   local r=lookup(car)
   if not r or r.team~=team then return end
   local crew={}
   -- vehicle-passenger-hull-seat: the stand-in may sit on the hull's capsule instead of the model.
   -- FIX(vehicle-rider-seat) T3BackEndServer#1288, #1121: the riders' bodies sit on the hull's capsule too, at the
   -- driver's and the passenger's seat; an older host's sit on its model. Either way they are this ride's crew.
   -- Depends on: vehicle_seat.lua reserve() naming the attachment by the seat bone (Driver, Passenger).
   for _,holder in ipairs({r.actor,car}) do
    local root=holder.RootComponent
    local children=root.AttachChildren
    local n=children and children:GetArrayNum() or 0
    if n<0 or n>16 then return end
    for i=1,n do
     local c=children[i]
     if valid(c) and same(c:GetAttachParent(),root) then
      local seat=c:GetAttachSocketName():ToString():lower()
      if seat=='driver' or (seat=='passenger' and secondSeat(r,team)) then
       local body=c:GetOwner()
       if valid(body) and not body:HasAuthority() and body.bReplicates==true
          and same(body:GetWorld(),world) and same(body.RootComponent,c)
          and same(body:GetAttachParentActor(),holder) then
        local parked=env.infantry(body) and not valid(body.Controller)
           and not valid(body.PlayerState)
        local proxy=seat=='passenger' and body:GetClass():GetFullName()=='Class /Script/Engine.Character'
        if (parked or proxy) and same(body.CapsuleComponent,c) then crew[#crew+1]=body end
       end
      end
     end
    end
   end
   if #crew<=3 then return crew end
  end
  local function freeSeat(r)
   -- vehicle-passenger-hull-seat: a stand-in on the model or on the hull's capsule takes the seat.
   for _,holder in ipairs({r.actor,r.pawn}) do
    local children=holder.RootComponent.AttachChildren
    local count=children and children:GetArrayNum() or 0
    if count<0 or count>16 then return false end
    for i=1,count do
     local c=children[i]
     if valid(c) and c:GetAttachSocketName():ToString():lower()=='passenger' then return false end
    end
   end
   return true
  end
  -- Rank reachable hulls by surface gap, then pivot distance and id.
  -- Only the host can authorize a seat and trace the boarding path.
  local measureSeat
  function view.nearPassenger(pc,offer)
   local p,team=viewer(pc)
   if not p or not env.infantry(p) or not p.bInitialized then return end
   local pos,best,distance,gap=p:K2_GetActorLocation()
   for _,r in pairs(active) do
    -- Empty craft offer the pilot seat, including the single-seat Shrike.
    -- The host checks the parked instance, team, hull distance and clear path.
    local ready=valid(r.pawn) and valid(r.actor) and valid(r.hull.body)
    local empty=ready and not valid(r.pawn.PlayerState) and not valid(r.pawn.Controller)
    local allowed=ready and (offer and offer(r,team,empty) or not offer and r.team==team)
    if allowed and (empty or (secondSeat(r,team) and valid(r.pawn.PlayerState) and r.pawn.PlayerState.r_TeamId==team
       and not same(r.pawn.PlayerState,pc.PlayerState))) then
     local at=r.pawn:K2_GetActorLocation()
     local d=(at.X-pos.X)^2+(at.Y-pos.Y)^2+(at.Z-pos.Z)^2
     if not measureSeat then measureSeat=env.groundFactory(ctx,true) end
     local measured,delta=pcall(measureSeat,r.pawn,r.hull.boxes,at,pos)
     if measured and delta and (not best or delta<gap or (delta==gap and
         (d<distance or (d==distance and r.id<best.id)))) then
      local v=r.pawn:GetVelocity()
      if v.X^2+v.Y^2+v.Z^2<=400^2 and lookup(r.pawn)==r then
       -- FIX(vehicle-passengers-stay) T3BackEndServer#1035: with no driver, the driver's seat is free whoever rides along.
       -- Depends on: the host seating whoever boards an empty hull as its driver.
       local ok,free=true,empty
       if not empty then ok,free=pcall(freeSeat,r) end
       if ok and free then best,distance,gap=r,d,delta end
      end
     end
    end
   end
   return best
  end
  function view.tick(pc,now,enabled)
   if stopping and not closed then return end
   local scanned -- vehicle-rider-lean
   assert(paired(world) and type(now)=='number' and now>=0 and now<math.huge,'invalid station tick')
   if not nextScan or now>=nextScan or now<nextScan-.1 then
    -- vehicle-rider-seat-shown: the look runs whether refresh() fails or not; refresh's error is raised as before.
    scanned=true -- vehicle-rider-lean
    riderNow=now -- vehicle-rider-pose
    local fresh,fault=pcall(refresh,now)
    look() -- vehicle-rider-seat-hidden, vehicle-rider-seat-shown
    if not fresh then error(fault,0) end
    -- Unavailable reflection leaves the original read-only binding checks
    -- and the host recovery deadline intact.
    local ok,why=pcall(initializeSeat,pc)
    if not ok and not reported then
     reported=true
     env.report('VEHICLE_RESTART_UNAVAILABLE|'..tostring(why):sub(1,120))
    end
    nextScan=now+.1
   end
   own(pc) -- vehicle-rider-seat-shown
   leanSync(scanned) -- vehicle-rider-lean
   if not driver then
    -- FIX(vehicle-ride-wait-view) T3BackEndServer#1231: or a seat the host gave whose model is not bound yet.
    -- Depends on: view.awaiting (vehicle_client.lua; nil on the host and in other clients).
    if not (valid(pc) and same(pc:GetWorld(),world) and pc:IsLocalPlayerController()
            and not pc:HasAuthority() and (lookup(pc.Pawn) or view.passengerRow(pc)
              or (view.awaiting and view.awaiting(pc,pc.Pawn,now)))) then return end
    -- FIX(vehicle-held-prediction) #1044: the driver asks the same ground for the bodies along its move and where
    -- each could go, as the host's crowd does. Depends on: vehicle_ground.lua returning crowd and evict seventh and eighth.
    local floor,remove,sweep,_,_,probe,crowd,evict=env.groundFactory(ctx)
    removeGround=remove
    driver=env.driverFactory(env,world,view,floor,sweep,crowd,evict)
    camera=env.viewFactory(env,world,view,probe)
   end
   camera.tick(pc,now)
   local action,pawn,boost=driver.tick(pc,now,enabled==true)
   if action=='exit' then
    local row=lookup(pawn)
    if row then return action,pawn,row.id end
    -- FIX(vehicle-exit-lost-row) T3FrontEndClient#860: say why this press sent no exit.
    -- Depends on: driver.tick returning the pawn before the station checks its fleet row again.
    env.report('VEHICLE_EXIT_NOT_SENT|no_seat')
   end
   return nil,nil,nil,boost
  end
  -- FIX(vehicle-full-drive) T3BackEndServer#1037
  -- Depends on: vehicle_driver.lua's told() and energy(); a word before the first ride is kept for it.
  local early
  function view.boost(id,energy,on)
   if id then early={id,energy,on} end
   if not driver then return end
   if early then driver.told(early[1],early[2],early[3]);early=nil end
   return driver.energy()
  end
  -- FIX(vehicle-sight-probe) T3BackEndServer#1205: the host's sight word for this driver's ride, handed to the drive.
  -- Depends on: vehicle_driver.lua's sight(); vehicle_client.lua checking the ride is this driver's.
  function view.sight(id,word)
   if driver and driver.sight then driver.sight(id,word) end
  end
  return view
 end
end
