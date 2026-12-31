-- Vehicle shots as the host announces them (T3VehicleShotV1), drawn from the gun as this player shows the vehicle.
-- Cosmetic only: the host decides every shot, hit and damage. A local, nonreplicating pad owns temporary
-- pack layers, decals and lights. Older or incomplete packs retain the resident fallback.
-- FIX(vehicle-shot-from-shown-gun) #674 (backend #926): every vehicle shot starts at the muzzle of the vehicle as this
-- player sees it, at any speed and ping, and then eases onto the host's path, on it before the shot lands.
--   Records: 'L|vehicle|shot|seat|barrel|start|velocity cm/s|life ms|age ms' as a shot leaves (life 0: an instant ray,
--   its end in the next record); the eight-number end record 'vehicle|shot|start|end'; 'X|vehicle|shot' for a shot
--   the host took out of the air for room. Records are matched by vehicle and shot, in any order; one already drawn
--   is not drawn again. An end record without its launch (an older host) is drawn as an instant ray from the barrel
--   nearest its start.
--   The muzzle is the seat's barrel on the hull as shown (the mount data, as the aiming guide); the host's point now is
--   its start plus its velocity for the shot's age and half the ping. The drawn shot starts exactly at the muzzle and
--   the gap closes by a smoothstep over a time that grows with the gap, as projectile_launch_visual.lua's own shot does,
--   and ends before the shot's end. The reach allowed is the record's own flight (speed x life), or the host's instant
--   ray for an instant shot. A flying shot with no end record by its life ended in the open (the host sends none
--   then): its light goes out there, and it is kept 2 s longer for a hit record that arrives late.
--   Lights by event kind (muzzle, flight, impact); none names a vehicle.
-- FIX(vehicle-gun-falling-shell) T3BackEndServer#1449: a launch record may end in a 13th number, the shot's fall
-- (cm/s^2, downward: the Beowulf's shell, TA's PHYS_Falling), and a 14th, its top speed (cm/s). The host's point is
-- then on fallen()'s path, the one the host flies: a parabola until the top speed, then that speed with the heading
-- turning toward straight down. The reach allows it, and the landing time is the point of the path nearest the end.
-- A record without them is a straight shot, as before.
-- Depends on: the host's vehicle_weapon.lua launched() appending the fall (and the limit) only when the fall is above
-- 0, and flying the shot by the same fallen() (vehicle-gun-falling-shell there). The widest legal 14-number record
-- is 100 characters, so a record may have 104 (88 held only the 12-number one).
-- Depends on: the host's vehicle_weapon.lua sending these records (vehicle-shot-launch-record), with no end record for
-- a shot that expires and at most 4 records per vehicle per host look; vehicle_client.lua
-- passing a muzzle(row,seat,barrel) built on vehicle_mounts ray() and the aim records, and matching either a bound
-- vehicle or the remote observer mesh by id.
return function(env,view)
 local valid,world=env.valid,env.world
 local colors={{R=.12,G=.72,B=1,A=1},{R=1,G=.24,B=.05,A=1}}
 -- Engine point lights illuminate the nearby surface, including when no pack layers are available.
 local LOOK={muzzle={intensity=580,radius=565,seconds=.06},
             flight={intensity=425,floor=185,radius=565},
             impact={intensity=580,radius=565,seconds=.1}}
 -- The host's instant ray reaches 40000 cm (vehicle_weapon.lua fire()); a record starting more than 100 m from the
 -- vehicle as shown is not drawn; at most LIGHTS lights and SHOTS shots at once (the oldest flight makes room);
 -- a drawn shot is remembered KEEP seconds (the longest shot life the lobby allows is 60 s).
 local REACH,NEAR,LIGHTS,SHOTS,KEEP=40002,10000,32,256,65
 local lights,shots,done,owners={},{},{},{}
 local shotCount,last,frame,purge,closed=0,0,0,0,false
 for _,row in ipairs(env.actors or {}) do
  if row.role=='vehicle_pad' and env.pads then owners[row.team]=env.pads[row.id] end
 end
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(o) return valid(o) and same(o:GetWorld(),world) end
 local function localOwner(o) return here(o) and o.bReplicates==false end
 local function add(a,b,k) k=k or 1;return {X=a.X+b.X*k,Y=a.Y+b.Y*k,Z=a.Z+b.Z*k} end
 local function sub(a,b) return {X=a.X-b.X,Y=a.Y-b.Y,Z=a.Z-b.Z} end
 local function len(a) return math.sqrt(a.X^2+a.Y^2+a.Z^2) end

 -- Lights ----------------------------------------------------------------------------------------------------------
 local function release(entry)
  if not entry then return end
  for i=#lights,1,-1 do if lights[i]==entry then table.remove(lights,i) end end
  pcall(function()
   local l=entry.light
   if valid(l) and localOwner(entry.owner) and same(l:GetOwner(),entry.owner) then
    l:SetIntensity(0)
    l:K2_DestroyComponent(entry.owner)
   end
  end)
 end
 local function alive(entry)
  return entry and localOwner(entry.owner) and here(entry.light) and same(entry.light:GetOwner(),entry.owner)
 end
 local function oldestFlight()
  for _,entry in ipairs(lights) do if entry.kind=='flight' then return entry end end
  return lights[1]
 end
 local function lamp(kind,team,p,now)
  local owner=owners[team]
  if not localOwner(owner) then return end
  if #lights>=LIGHTS then
   local old=oldestFlight()
   if old and old.shot then old.shot.glow=nil end
   release(old)
  end
  local cls=StaticFindObject('/Script/Engine.PointLightComponent')
  if not valid(cls) or cls:GetFullName()~='Class /Script/Engine.PointLightComponent' then return end
  local tr={Translation=p,Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}}
  local l=owner:AddComponentByClass(cls,true,tr,false)
  if not valid(l) or not same(l:GetOwner(),owner) then return end
  local look=LOOK[kind]
  l:SetMobility(2)
  l:SetCastShadows(false)
  l:SetAttenuationRadius(look.radius)
  l:SetLightColor(colors[team],false)
  l:K2_SetWorldLocation(p,false,{},true)
  l:SetIntensity(look.intensity)
  local entry={kind=kind,light=l,owner=owner,start=now,at=p}
  lights[#lights+1]=entry
  return entry
 end
 -- Optional retail third-person trail, only when already resident. Never change the held weapon, or stream assets
 -- in a gameplay callback. Pooling is off, auto-destroy on.
 local trailPath='/Game/VFX/Weapons/BoltLauncher/Heavy/Projectile/NS_BoltLauncher_Heavy_Projectile_3P.NS_BoltLauncher_Heavy_Projectile_3P'
 local function trail(p,d)
  local asset=StaticFindObject(trailPath)
  if not valid(asset) or asset:GetFullName()~='NiagaraSystem '..trailPath then return end
  local lib=StaticFindObject('/Script/Niagara.Default__NiagaraFunctionLibrary')
  if not valid(lib) then return end
  local rotation={Pitch=math.deg(math.atan(d.Z,math.sqrt(d.X*d.X+d.Y*d.Y))),Yaw=math.deg(math.atan(d.Y,d.X)),Roll=0}
  local c=lib:SpawnSystemAtLocation(world,asset,p,rotation,{X=1,Y=1,Z=1},true,true,0,true)
  if here(c) then return c end
 end
 -- FIX(vehicle-shot-trail-ends) T3FrontEndClient#874: a shot's trail goes the moment the shot ends, as a retail
 -- projectile's does with its actor. Deactivate() only stopped new particles: the bolt already drawn stayed where the
 -- shot ended, so shots seemed to hang in the air around what they hit (GS01 .003). Where DeactivateImmediate can't be
 -- called, the trail is hidden first.
 -- Depends on: NiagaraComponent.DeactivateImmediate, or SetVisibility and Deactivate; the trail being ours alone (spawned
 -- here, auto-destroy, no pooling).
 local player,marks=nil,{}
 local function stopTrail(shot)
  if shot.playing then
   shot.playing=false
   shot.sound('endFlight',shot.row,shot.at or shot.from,shot.seat,shot.weapon,shot.key,shot.time)
   for _,part in ipairs(shot.parts) do player.stop(part) end
   shot.parts,shot.strips={},{}
  end
  local c=shot.trail
  shot.trail=nil
  if not here(c) then return end
  if pcall(function() c:DeactivateImmediate() end) then return end
  pcall(function() c:SetVisibility(false,true) end)
  pcall(function() c:Deactivate() end)
 end

 -- FIX(vehicle-weapon-layers) #674
 -- Depends on: asset_packs projecting only installed weapons. The existing shot parser owns the timing,
 -- gun, seat, trajectory, effects lifetime and contact decision for every viewer.
 local function effects()
  if not player then
   player=assert(loadfile(env.directory..'vehicle_anim.lua'))()({
    effectsOnly=true,world=world,valid=valid,load=env.load,report=env.report})
  end
  return player
 end
 local function converted(shot,effect,pos,q,now)
  if not effect or #effect.layers==0 or not localOwner(owners[shot.team]) then return end
  return effects().play(effect,owners[shot.team],pos,q,shot.scale,now)
 end
 local function orientation(d)
  return {Yaw=math.deg(math.atan(d.Y,d.X)),Pitch=math.deg(math.atan(d.Z,math.sqrt(d.X*d.X+d.Y*d.Y))),Roll=0}
 end
 -- FIX(pack-socket-place) #1016: the flash sits on the seat's GunSocket, where the shot leaves: the pack's row {bone,
 -- location, rotation} placed on the shown mesh by vehicle_anim's place(), as the pad's cue is. A flash that can't be
 -- placed says why, once per role. The bone's world scale carries source units to cm (no extra offset or scale).
 -- Depends on: asset_packs._weapon_art projecting gun_sockets rows; vehicle_nozzles' shotMesh().
 local told={}
 local function gun(shot)
  local w=shot.weapon
  local socket=w.sockets[#w.sockets==1 and 1 or shot.barrel]
  if not socket or not view.shotMesh or view.shotSource(shot.id)~=shot.row then return end
  local c,why=view.shotMesh(shot.row)
  local t
  if c then
   local ok,placed,reason=pcall(effects().place,c,socket)
   if ok then t,why=placed,reason else why='place_error' end
  end
  if not t then
   local key=tostring(shot.row.role)..'|'..tostring(why)
   if why and not told[key] then
    told[key]=true
    -- The mesh the bone was looked for on: a retail mesh here means the pack model was not shown yet.
    local named,mesh=pcall(function() return c:GetSkeletalMeshAsset():GetFullName() end)
    mesh=named and type(mesh)=='string' and '|mesh='..mesh:gsub('[\r\n|]',' '):sub(1,160) or ''
    pcall(env.report,'VEHICLE_MUZZLE_UNAVAILABLE|role='..tostring(shot.row.role)..'|reason='..tostring(why)..mesh)
   end
   return
  end
  if view.shotSource(shot.id)~=shot.row then return end
  return t
 end
 local function followGun(shot)
  local w=shot.weapon
  if not w.muzzle then return end
  local t=gun(shot)
  if not t then return end
  local effect={layers=w.muzzle.layers,units_per_metre=w.muzzle.units_per_metre,
                start_parameter=w.muzzle.start_parameter,duration_s=w.muzzle.duration_s}
  local flash=converted(shot,effect,t.Translation,t.Rotation,shot.t0)
  if flash then
   flash.follow=function() return assert(gun(shot)) end
   shot.muzzleFx=flash
  end
 end
 local function segment(shot,strip,at,now)
  local d=sub(at,strip.at)
  local size=len(d)
  if size==0 then return false end
  local spec=strip.spec
  local effect={layers={spec.layer},duration_s=spec.lifetime_s,start_parameter=strip.row.start_parameter,
                units_per_metre=strip.row.units_per_metre,segment=d,distance=strip.distance}
  local part=converted(shot,effect,strip.at,shot.rotation,now)
  strip.at,strip.distance=at,strip.distance+size
  if not part then return false end
  shot.parts[#shot.parts+1]=part
  return true
 end
 local function startFlight(shot,now,d)
  shot.rotation=orientation(d)
  local shown=false
  for _,event in ipairs({'flight','tracer'}) do
   local row=shot.weapon[event]
   if row then
    local r=converted(shot,row,shot.from,shot.rotation,now)
    if r then
     r.follow=function() return {Translation=shot.at,Rotation=shot.rotation} end
     shot.parts[#shot.parts+1]=r
     shown=true
    end
    for _,spec in ipairs(row.strips) do
     local strip={row=row,spec=spec,at=shot.from,distance=0,time=now}
     if spec.kind=='beam' then
      if shot.e and segment(shot,strip,shot.e,now) then shown=true end
     else
      shot.strips[#shot.strips+1]=strip
      shown=true
     end
    end
   end
  end
  return shown
 end
 local function move(shot,at,now)
  shot.at,shot.time=at,now
  shot.sound('flight',shot.row,at,shot.seat,shot.weapon,shot.key,now)
  for i=#shot.parts,1,-1 do
   if shot.parts[i].finish<=now then table.remove(shot.parts,i) end
  end
  for _,strip in ipairs(shot.strips) do
   if now-strip.time>=1/strip.spec.rate then
    strip.time=now
    segment(shot,strip,at,now)
   end
  end
 end
 local function markOwned(m)
  return localOwner(m.owner) and here(m.c) and same(m.c:GetOwner(),m.owner)
   and m.c:GetAddress()==m.address and m.c:GetFullName()==m.name
 end
 local function erase(i)
  local m=table.remove(marks,i)
  pcall(function() if markOwned(m) then m.c:K2_DestroyComponent(m.owner) end end)
 end
 local function decorate(shot,now)
  -- V1 gives a contact point but no surface normal. Project along the incident ray.
  local delta=sub(shot.e,shot.s)
  local q=orientation(delta)
  local w,owner=shot.weapon,owners[shot.team]
  converted(shot,w.explosion or w.impact,shot.e,q,now)
  local decal=w.decal
  if not decal or len(delta)==0 or not localOwner(owner) then return end
  local path=decal.material
  local mat=StaticFindObject(path)
  if not valid(mat) then mat=env.load(path) end
  local cls=StaticFindObject('/Script/Engine.DecalComponent')
  if not valid(mat) or mat:GetFullName()~='Material '..path or not valid(cls) or not localOwner(owner) then return end
  if #marks>=32 then erase(1) end
  local c=owner:AddComponentByClass(cls,true,
   {Translation=shot.e,Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}},false)
  if not here(c) or not same(c:GetOwner(),owner) then return end
  local m={c=c,address=c:GetAddress(),name=c:GetFullName(),owner=owner,finish=now+decal.seconds}
  marks[#marks+1]=m
  local ok=pcall(function()
   c:SetMobility(2)
   c.DecalSize={X=decal.size[1],Y=decal.size[2],Z=decal.size[3]}
   c:K2_SetWorldLocationAndRotation(shot.e,q,false,{},true)
   c:SetDecalMaterial(mat)
   c:SetFadeOut(0,decal.seconds,false)
  end)
  if not ok then erase(#marks) end
 end
 local function clearArt()
  if player then player.close();player=nil end
  for i=#marks,1,-1 do erase(i) end
 end

 -- Shots -----------------------------------------------------------------------------------------------------------
 local function forget(shot)
  if shots[shot.key]~=shot then return end
  shots[shot.key]=nil
  shotCount=shotCount-1
  done[shot.key]=shot.t0+KEEP
  release(shot.glow);shot.glow=nil
  stopTrail(shot)
 end
 local function clear()
  for _,shot in pairs(shots) do stopTrail(shot) end
  clearArt()
  for i=#lights,1,-1 do release(lights[i]) end
  lights,shots,done,shotCount,frame,purge={},{},{},0,0,0
 end
 local function integers(text,first,count)
  local v,i={},0
  for part in text:gmatch('[^|]+') do
   i=i+1
   if i>=first then
    local n=tonumber(part)
    if #v>=count or not n or math.type(n)~='integer' or part~=tostring(n) then return end
    v[#v+1]=n
   end
  end
  if #v==count then return v end
 end
 local function ids(v) return v[1]>=1 and v[1]<=99999999 and v[2]>=1 and v[2]<=99999999 end
 local function point(v,i) return math.abs(v[i])<=2000000 and math.abs(v[i+1])<=2000000 and math.abs(v[i+2])<=2000000 end
 local function parse(text)
  if type(text)~='string' or #text>104 then return end
  local kind=text:sub(1,2)
  if kind=='L|' then
   local v=integers(text,2,14) or integers(text,2,13) or integers(text,2,12)
   if not v or 'L|'..table.concat(v,'|')~=text or not ids(v) or (v[3]~=0 and v[3]~=1) or v[4]<1 or v[4]>8
      or not point(v,5) or math.abs(v[8])>999999 or math.abs(v[9])>999999 or math.abs(v[10])>999999
      or v[11]<0 or v[11]>60000 or v[12]<0 or v[12]>10000 or (v[13] and (v[13]<1 or v[13]>100000))
      or (v[14] and (v[14]<1 or v[14]>999999)) then return end
   return 'launch',v
  elseif kind=='X|' then
   local v=integers(text,2,2)
   if v and 'X|'..table.concat(v,'|')==text and ids(v) then return 'out',v end
   return
  end
  local v=integers(text,1,8)
  if v and table.concat(v,'|')==text and ids(v) and point(v,3) and point(v,6) then return 'end',v end
 end
 local function oneWay()
  local ok,s=pcall(function()
   local value=env.pc.PlayerState.CompressedPing
   assert(type(value)=='number' and value>=0)
   return value*4/1000
  end)
  return (ok and math.min(s,2) or .1)/2
 end
 -- vehicle-gun-falling-shell: where a falling shot is k s after it left s at v (|v| at most L), as the host's
 -- vehicle_weapon.lua fallen(): a parabola while its speed is under L; then the speed stays L and the heading turns
 -- toward straight down, u (the tangent of half the angle from straight down) = u0*exp(-g*tau/L).
 local function fallen(s,v,g,L,k)
  local h=math.sqrt(v.X^2+v.Y^2)
  local tc=math.huge
  if L then tc=math.max(0,(v.Z+math.sqrt(math.max(0,L*L-h*h)))/g) end
  if k<=tc then return {X=s.X+v.X*k,Y=s.Y+v.Y*k,Z=s.Z+v.Z*k-g*k*k/2} end
  local a,tau=g/L,k-tc
  local u0=(h/L)/(1+math.sqrt(math.max(0,L*L-h*h))/L)
  local u=u0*math.exp(-a*tau)
  local out=2*L/a*(math.atan(u0)-math.atan(u))
  local dx,dy=0,0
  if h>0 then dx,dy=v.X/h,v.Y/h end
  return {X=s.X+v.X*tc+dx*out,Y=s.Y+v.Y*tc+dy*out,
          Z=s.Z+v.Z*tc-g*tc*tc/2-L*tau+L/a*math.log((1+u0*u0)/(1+u*u))}
 end
 local function pathAt(shot,k)
  if shot.fall>0 then return fallen(shot.s,shot.v,shot.fall,shot.limit,k) end
  return add(shot.s,shot.v,k)
 end
 -- The host's point of a flying shot at time t, never past its life.
 local function path(shot,t)
  if shot.life<=0 then return shot.s end
  return pathAt(shot,math.min(shot.life,shot.a0+math.max(0,t-shot.t0)))
 end
 local function drawn(shot,t)
  if shot.ray then
   local u=math.min(1,math.max(0,t-shot.t0)/shot.flight)
   return add(shot.from,sub(shot.e,shot.from),u)
  end
  local dt=t-shot.t0
  local w=0
  if dt<shot.T then local x=math.max(0,dt)/shot.T;w=1-x*x*(3-2*x) end
  return add(path(shot,t),shot.gap,w)
 end
 local function muzzleOf(shot)
  if not shot.muzzle then return end
  local ok,m=pcall(shot.muzzle,shot.row,shot.seat,shot.barrel)
  if ok and type(m)=='table' and type(m.X)=='number' then return m end
 end
 local function admit(key,now)
  if shots[key] or (done[key] and done[key]>now) then return false end
  if shotCount>=SHOTS then
   local oldest
   for _,s in pairs(shots) do if not oldest or s.t0<oldest.t0 then oldest=s end end
   forget(oldest)
  end
  return true
 end
 local function begin(shot,now,sound)
  shots[shot.key]=shot
  shotCount=shotCount+1
  shot.flash=lamp('muzzle',shot.team,shot.from,now)
  if shot.flash then shot.flash.shot=shot end
  shot.sound=sound
  local role=env.rows.roles and env.rows.roles[shot.row.role]
  local art=role and role.weapons
  if art and shot.seat~=nil then
   shot.weapon=art[shot.seat==1 and 'gunner' or 'driver']
   if shot.weapon then
    shot.scale=role.source_scale*env.rows.cm_per_unit
    pcall(followGun,shot)
    sound('shot',shot.row,shot.from,shot.seat,shot.weapon,shot.key,now)
    return
   end
  end
  sound('shot',shot.row,shot.from,shot.seat)
 end
 -- The flight light, and the resident trail, from the muzzle along the drawn path.
 local function fly(shot,now,direction)
  shot.glow=lamp('flight',shot.team,shot.from,now)
  if shot.glow then shot.glow.shot=shot end
  if shot.weapon then
   shot.playing,shot.parts,shot.strips=true,{},{}
   shot.at,shot.time=shot.from,now
   shot.sound('flight',shot.row,shot.at,shot.seat,shot.weapon,shot.key,now)
   local ok,shown=pcall(startFlight,shot,now,direction)
   if ok and shown then return end
  end
  if shot.glow then
   local ok,component=pcall(trail,shot.from,direction)
   if ok then shot.trail=component end
  end
 end
 -- FIX(vehicle-weapon-cues) #674
 -- Depends on: tick admitting an impact once only for a confirmed end before expiry.
 local function impact(shot,now)
  if shot.weapon then
   if shot.playing then shot.sound('flight',shot.row,shot.e,shot.seat,shot.weapon,shot.key,now) end
   shot.at,shot.time=shot.e,now
   pcall(decorate,shot,now)
  end
  shot.sound('impact',shot.row,shot.e,shot.seat,shot.weapon,shot.key,now)
  local entry=lamp('impact',shot.team,shot.e,now)
  if entry then entry.until_=now+LOOK.impact.seconds end
 end
 -- FIX(vehicle-shot-observer) #674, T3BackEndServer#1378: apply the same distance check to either displayed source.
 -- Depends on: view.shotSource returning the bound pawn first, otherwise the local observer actor.
 local function vehicleRow(id,start)
  local row,source=view.shotSource(id)
  if not row or row.id~=id or not here(source) or not colors[row.team] then return end
  local origin=source:K2_GetActorLocation()
  if (origin.X-start.X)^2+(origin.Y-start.Y)^2+(origin.Z-start.Z)^2>NEAR^2 then return end
  return row
 end
 local function launch(v,now,sound,muzzle)
  local key=v[1]..'|'..v[2]
  local s={X=v[5],Y=v[6],Z=v[7]}
  local row=vehicleRow(v[1],s)
  if not row or not admit(key,now) then return end
  local shot={key=key,id=v[1],n=v[2],row=row,team=row.team,seat=v[3],barrel=v[4],s=s,
              v={X=v[8],Y=v[9],Z=v[10]},life=v[11]/1000,a0=v[12]/1000+oneWay(),t0=now,muzzle=muzzle,fall=v[13] or 0,limit=v[14]}
  shot.from=muzzleOf(shot) or s
  if shot.life>0 then
   local speed=len(shot.v)
   -- No faster than its limit, nor than its launch speed plus its fall.
   shot.reach=math.min(shot.limit or math.huge,speed+shot.fall*shot.life)*shot.life+3
   shot.gap=sub(shot.from,path(shot,now))
   -- As the shooter's own shot in projectile_launch_visual.lua: longer for a larger gap, done before the shot ends.
   shot.T=math.max(.05,math.min(.12+len(shot.gap)/4000,.8*(shot.life-shot.a0)))
   begin(shot,now,sound)
   fly(shot,now,speed>0 and shot.v or {X=1,Y=0,Z=0})
  else
   shot.reach=REACH
   begin(shot,now,sound)
  end
  return {v[1],v[2]}
 end
 -- The shot's end: an instant ray flies now; a flying shot lands where the host ended it.
 local function ending(shot,e,now)
  if shot.ended then return end
  shot.e=e
  shot.ended=true
  if len(sub(e,shot.s))>shot.reach then forget(shot);return end
  if shot.life<=0 then
   shot.ray=true
   local d=sub(e,shot.from)
   local distance=len(d)
   shot.flight=math.max(.09,math.min(.32,distance/80000))
   shot.hit=len(sub(e,shot.s))<REACH-4
   shot.t0=now
   fly(shot,now,distance>0 and d or {X=1,Y=0,Z=0})
   shot.land=now+shot.flight
   return
  end
  -- Ended in the open at its life: no impact. Taken out for room: none either.
  local expired=len(sub(e,pathAt(shot,shot.life)))<=2+shot.life
  shot.hit=not expired
  local speed=len(shot.v)
  local k=speed>0 and len(sub(e,shot.s))/speed or 0
  -- vehicle-gun-falling-shell: a falling shot's time is that of its path's point nearest the end (a coarse look along
  -- its life, then narrowed down).
  if shot.fall>0 then
   local function gap(j) return len(sub(e,pathAt(shot,j))) end
   local step=shot.life/40
   local best,bestGap=0,gap(0)
   for i=1,40 do local g=gap(i*step);if g<bestGap then best,bestGap=i*step,g end end
   local lo,hi=math.max(0,best-step),math.min(shot.life,best+step)
   for _=1,30 do
    local m1,m2=lo+(hi-lo)/3,hi-(hi-lo)/3
    if gap(m1)<gap(m2) then hi=m2 else lo=m1 end
   end
   k=(lo+hi)/2
  end
  local left=k-shot.a0
  shot.T=math.min(shot.T,math.max(.05,.8*left))
  shot.land=shot.t0+math.max(left,shot.T)
 end
 local function shot(text,now,sound,muzzle)
  if closed or now<last then return end
  local kind,v=parse(text)
  if not kind then return end
  local key=v[1]..'|'..v[2]
  local s=shots[key]
  if not s and done[key] and done[key]>now then return end
  if not s and view.deferShot(v[1],v[2],kind,text) then return end
  if kind=='launch' then return launch(v,now,sound,muzzle) end
  if kind=='out' then
   -- X is final. The host's per-update limit can drop the preceding launch or the following end.
   -- Remember the key even without a launch so the end cannot become an old-format shot.
   if s then s.time=now end
   if s and s.muzzleFx and player then player.stop(s.muzzleFx) end
   if s then forget(s)
   elseif view.shotSource(v[1]) then done[key]=now+KEEP end
   return
  end
  local e={X=v[6],Y=v[7],Z=v[8]}
  if s then ending(s,e,now);return end
  -- No launch record (an older host): an instant ray from the barrel nearest its start.
  local start={X=v[3],Y=v[4],Z=v[5]}
  if len(sub(e,start))>REACH then return end
  local row=vehicleRow(v[1],start)
  if not row or not admit(key,now) then return end
  local one={key=key,id=v[1],n=v[2],row=row,team=row.team,s=start,v={X=0,Y=0,Z=0},life=0,a0=0,t0=now,
             muzzle=muzzle,reach=REACH}
  local best
  for seat=0,1 do
   for barrel=1,2 do
    one.seat,one.barrel=seat,barrel
    local m=muzzleOf(one)
    if m and (not best or len(sub(m,start))<len(sub(best.at,start))) then best={at=m,seat=seat,barrel=barrel} end
   end
  end
  one.seat,one.barrel=best and best.seat or nil,best and best.barrel or nil
  one.from=best and best.at or start
  begin(one,now,sound)
  ending(one,e,now)
  return v
 end
 local function tick(now)
  if closed then return end
  if now<last then clear() end
  last=now
  if now>=purge then
   purge=now+1
   for key,untilTime in pairs(done) do if untilTime<=now then done[key]=nil end end
  end
  if now<frame then return end
  frame=now+1/60
  for _,s in pairs(shots) do
   s.time=now
   if s.land and now>=s.land then
    if s.hit then impact(s,now) end
    forget(s)
   elseif not s.ended and s.life>0 and now-s.t0>s.life-s.a0+2 then
    forget(s)
   elseif not s.ended and s.life>0 and now-s.t0>=s.life-s.a0 then
    -- vehicle-shot-from-shown-gun: the host sends no end record for a shot that ends in the open at its life, so
    -- the light goes out there; the shot is kept a little longer for a hit record that arrives late.
    if s.glow then release(s.glow);s.glow=nil end
    stopTrail(s)
   elseif not s.ended and s.life==0 and now-s.t0>2 then
    forget(s)
   elseif s.playing and not s.glow and not s.trail then
    pcall(move,s,drawn(s,now),now)
   elseif s.glow or s.trail then
    -- vehicle-shot-trail-ends: the trail follows the shot also when its light was taken for room.
    local at=drawn(s,now)
    if s.playing then pcall(move,s,at,now) end
    if s.glow and not alive(s.glow) then release(s.glow);s.glow=nil end
    if s.glow then
     local u=s.ray and math.min(1,(now-s.t0)/s.flight) or math.min(1,(now-s.t0)/math.max(s.T,.09))
     s.glow.light:K2_SetWorldLocation(at,false,{},true)
     s.glow.light:SetIntensity(LOOK.flight.floor+(LOOK.flight.intensity-LOOK.flight.floor)*(1-u)^4)
    end
    if here(s.trail) then s.trail:K2_SetWorldLocation(at,false,{},true) end
   end
  end
  if player then player.tick(now) end
  for i=#marks,1,-1 do
   local ok,live=pcall(markOwned,marks[i])
   if not ok or not live or now>=marks[i].finish then erase(i) end
  end
  for i=#lights,1,-1 do
   local entry=lights[i]
   local look=LOOK[entry.kind]
   local age=now-entry.start
   if not alive(entry) or age<0 or (look.seconds and age>=look.seconds) then
    if entry.shot and entry.shot.glow==entry then entry.shot.glow=nil end
    release(entry)
   elseif entry.kind=='muzzle' then
    -- The flash stays on the gun as the vehicle moves.
    local at=entry.shot and muzzleOf(entry.shot)
    if at then entry.light:K2_SetWorldLocation(at,false,{},true) end
    entry.light:SetIntensity(look.intensity*(1-age/look.seconds))
   elseif entry.kind=='impact' then
    entry.light:SetIntensity(look.intensity*(1-age/look.seconds))
   end
  end
 end
 return {shot=shot,tick=tick,close=function() closed=true;clear() end}
end
