-- Cosmetic host receipts. One pulse per accepted shot, across both crew
-- members. Only a local, nonreplicating pad owns the temporary components.
return function(env,view)
 local valid,world=env.valid,env.world
 local active,seen,owners={},{},{}
 local colors={{R=.12,G=.72,B=1,A=1},{R=1,G=.24,B=.05,A=1}}
 local last,frame,closed=0,0,false
 for _,row in ipairs(env.actors or {}) do
  if row.role=='vehicle_pad' and env.pads then owners[row.team]=env.pads[row.id] end
 end
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function here(o) return valid(o) and same(o:GetWorld(),world) end
 local function localOwner(o) return here(o) and o.bReplicates==false end
 local function stop(i)
  local s=table.remove(active,i)
  if not s then return end
  pcall(function()
   if here(s.trail) then s.trail:Deactivate() end
  end)
  pcall(function()
   local l=s.light
   if valid(l) and localOwner(s.owner) and same(l:GetOwner(),s.owner) then
    l:SetIntensity(0)
    l:K2_DestroyComponent(s.owner)
   end
  end)
 end
 local function clear()
  for i=#active,1,-1 do stop(i) end
  frame,seen=0,{}
 end
 local function parse(text)
  if type(text)~='string' or #text>88 then return end
  local v={}
  for part in text:gmatch('[^|]+') do
   local n=tonumber(part)
   if #v>=8 or not n or math.type(n)~='integer' or part~=tostring(n) then return end
   if #v>=2 and math.abs(n)>2000000 then return end
   v[#v+1]=n
  end
  if #v~=8 or table.concat(v,'|')~=text or v[1]<1 or v[1]>99999999
      or v[2]<1 or v[2]>99999999 then return end
  return v
 end
 -- Optional retail third-person trail. Never change the held weapon, or
 -- stream assets in a gameplay callback. Pooling is off, auto-destroy on.
 local trailPath='/Game/VFX/Weapons/BoltLauncher/Heavy/Projectile/NS_BoltLauncher_Heavy_Projectile_3P.NS_BoltLauncher_Heavy_Projectile_3P'
 local function trail(p,x,y,z)
  local asset=StaticFindObject(trailPath)
  if not valid(asset) or asset:GetFullName()~='NiagaraSystem '..trailPath then return end
  local lib=StaticFindObject('/Script/Niagara.Default__NiagaraFunctionLibrary')
  if not valid(lib) then return end
  local rotation={Pitch=math.deg(math.atan(z,math.sqrt(x*x+y*y))),Yaw=math.deg(math.atan(y,x)),Roll=0}
  local c=lib:SpawnSystemAtLocation(world,asset,p,rotation,{X=1,Y=1,Z=1},true,true,0,true)
  if here(c) then return c end
 end
 local function shot(text,now,sound)
  if closed or now<last or #active>=20 then return end
  local v=parse(text)
  if not v or v[2]<=(seen[v[1]] or 0) then return end
  local row=view.replica(v[1])
  if not row or row.id~=v[1] or not here(row.pawn) or not colors[row.team] then return end
  local origin=row.pawn:K2_GetActorLocation()
  local p={X=v[3],Y=v[4],Z=v[5]}
  local dx,dy,dz=v[6]-p.X,v[7]-p.Y,v[8]-p.Z
  local distance=math.sqrt(dx^2+dy^2+dz^2)
  -- Allow up to one second of replication drift, never a remote effect
  -- arbitrarily detached from a vehicle. Endpoints are integer centimetres.
  if distance>40002 or (origin.X-p.X)^2+(origin.Y-p.Y)^2+(origin.Z-p.Z)^2>10000^2 then return end
  seen[row.id]=v[2]
  sound('shot',row,p)
  local owner=owners[row.team]
  if not localOwner(owner) then return v end
  local cls=StaticFindObject('/Script/Engine.PointLightComponent')
  if not valid(cls) or cls:GetFullName()~='Class /Script/Engine.PointLightComponent' then return v end
  local tr={Translation=p,Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}}
  local lamp=owner:AddComponentByClass(cls,true,tr,false)
  if not valid(lamp) or not same(lamp:GetOwner(),owner) then return v end
  local t={owner=owner,light=lamp,start=now,p=p,x=dx,y=dy,z=dz,
           flight=math.max(.09,math.min(.32,distance/80000)),hit=distance<39998}
  active[#active+1]=t
  lamp:SetMobility(2)
  lamp:SetCastShadows(false)
  lamp:SetAttenuationRadius(565)
  lamp:SetLightColor(colors[row.team],false)
  lamp:K2_SetWorldLocation(p,false,{},true)
  lamp:SetIntensity(425)
  local ok,component=pcall(trail,p,dx,dy,dz)
  if ok then t.trail=component end
  return v
 end
 local function tick(now)
  if closed then return end
  if now<last then clear() end
  last=now
  if #active==0 or now<frame then return end
  frame=now+1/60
  for i=#active,1,-1 do
   local t=active[i]
   local age,l=now-t.start,t.light
   local impact=age-t.flight
   if age<0 or impact>=(t.hit and .1 or 0) or not localOwner(t.owner)
       or not here(l) or not same(l:GetOwner(),t.owner) then stop(i)
   else
    local u=math.min(1,age/t.flight)
    local at={X=t.p.X+t.x*u,Y=t.p.Y+t.y*u,Z=t.p.Z+t.z*u}
    l:K2_SetWorldLocation(at,false,{},true)
    if here(t.trail) then t.trail:K2_SetWorldLocation(at,false,{},true) end
    l:SetIntensity(impact>=0 and 580*(1-impact/.1) or 185+240*(1-u)^4)
   end
  end
 end
 return {shot=shot,tick=tick,close=function() closed=true;clear() end}
end
