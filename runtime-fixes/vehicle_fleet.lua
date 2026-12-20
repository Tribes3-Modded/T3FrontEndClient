-- TA-VEH fleet (#879 backend, #258 Starter). Only for opted-in paired matches.
-- A role or team is never sufficient to select a pilot's vehicle.
-- FIX(vehicle-pad-and-binding) backend #890, Starter #258
-- Depends on: exact post-capsule hull clearance, unique replicated ownership and matching +Y mesh axes.
return function(env,choices,factory)
 local valid,scope=env.valid,env.scope
 -- Both sides use the same verified gameplay descriptor. The short name
 -- identifies a replica only. Pack admission checks the complete digest.
 local prefix
 for _,pack in ipairs(env.rows.packs or {}) do
  if pack.id=='TA-VEH' then
   local hash=pack.sha256
   assert(not prefix and type(hash)=='string' and #hash==64 and hash:match('^[0-9a-f]+$'),
          'invalid_vehicle_pack_identity')
   prefix='TA_VEH_'..hash:sub(1,8)..'_'
  end
 end
 assert(prefix,'missing_vehicle_pack_identity')
 local byRole,serial={},0
 for _,c in ipairs(choices) do
  assert(not byRole[c.spec.role],'duplicate vehicle role')
  byRole[c.spec.role]=c
 end
 local function make(choice,id)
  local function report(s)
   env.report('VEHICLE_PEER|'..id..'|'..s)
  end
  return factory({valid=valid,scope=scope,host=env.host,choice=choice,id=id,prefix=prefix,
                  load=env.load,report=report})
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
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function prepare(w)
  scope()
  assert(valid(w) and (not world or same(w,world)),'vehicle world changed')
  world=w
 end
 local function inspect(a)
  if not (valid(a) and a.bReplicates==true and not a:HasAuthority() and same(a:GetWorld(),world)
      and a:GetClass():GetFullName()=='Class /Script/Engine.SkeletalMeshActor'
      and valid(a.RootComponent) and same(a.RootComponent,a.SkeletalMeshComponent)) then return end
  local role,t,n=a.RootComponent:GetAttachSocketName():ToString():lower():match(pattern)
  local choice=byRole[role]
  if not choice or #n>8 then return end
  local id,p=tonumber(n),a:GetOwner()
  if not (valid(p) and p.bReplicates==true and same(a:GetAttachParentActor(),p)
          and same(a.RootComponent:GetAttachParent(),p.RootComponent)) then return end
  local row=records[id]
  if row and same(row.actor,a) and same(row.pawn,p) and row.role==role and row.team==tonumber(t) then
   return row
  end
  local model=make(choice,id)
  if model.accepts(world,a,p) then
   return {model=model,pawn=p,actor=a,role=role,team=tonumber(t),id=id}
  end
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
    if valid(a) and same(a.RootComponent,child)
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
 local function refresh()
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
   if ids[r.id]==1 and pawns[k]==1 and (not records[r.id] or records[r.id]==r) then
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
  if pilot and byPawn[pilot:GetAddress()] then reason=nil end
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
  if same(r.pawn,p) and same(p:GetWorld(),world) and valid(r.actor)
      and p.bReplicates==true and r.actor.bReplicates==true then
   local ok,c=pcall(r.model.find,p,r.actor)
   if ok and same(c,r.actor.RootComponent) and r.model.team()==r.team then return r,c end
  end
  byPawn[key]=nil
 end
 return {prepare=prepare,refresh=refresh,lookup=lookup}
end
