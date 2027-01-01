-- Start a player's shot at the shooter as this game shows them, then ease it onto the real flight path.
return function(env)
 local valid,scope,signature,report=env.valid,env.scope,env.signature,env.report
 local world=env.world
 local active,shown,skipped=true,0,0
 local blends,count,pumping={},0,false
 local function same(a,b)return valid(a) and valid(b) and a:GetAddress()==b:GetAddress()end
 local function vec(v)
  assert(v~=nil,'projectile_visual_vector_required')
  local x,y,z=v.X,v.Y,v.Z
  assert(type(x)=='number' and type(y)=='number' and type(z)=='number'
   and math.abs(x)<1e8 and math.abs(y)<1e8 and math.abs(z)<1e8,'projectile_visual_vector_bounds')
  return {X=x,Y=y,Z=z}
 end
 local function add(a,b,k)k=k or 1;return {X=a.X+b.X*k,Y=a.Y+b.Y*k,Z=a.Z+b.Z*k}end
 local function sub(a,b)return {X=a.X-b.X,Y=a.Y-b.Y,Z=a.Z-b.Z}end
 local function dot(a,b)return a.X*b.X+a.Y*b.Y+a.Z*b.Z end
 local function len(a)return math.sqrt(dot(a,a))end
 local function near(a,b)return math.abs(a.X-b.X)<.001 and math.abs(a.Y-b.Y)<.001 and math.abs(a.Z-b.Z)<.001 end
 local function forward(r)
  local p,y=math.rad(r.Pitch),math.rad(r.Yaw)
  return {X=math.cos(p)*math.cos(y),Y=math.cos(p)*math.sin(y),Z=math.sin(p)}
 end
 signature('/Script/Engine.GameplayStatics:GetTimeSeconds',{{'WorldContextObject','ObjectProperty',0},{'ReturnValue','DoubleProperty',8}})
 signature('/Script/Engine.Actor:K2_GetComponentsByClass',{{'ComponentClass','ClassProperty',0},{'ReturnValue','ArrayProperty',8}})
 signature('/Script/Engine.PrimitiveComponent:GetCollisionEnabled',{{'ReturnValue','ByteProperty',0}})
 signature('/Script/Engine.SceneComponent:K2_GetComponentLocation',{{'ReturnValue','StructProperty',0}})
 signature('/Script/Engine.SceneComponent:GetAttachParent',{{'ReturnValue','ObjectProperty',0}})
 for _,method in ipairs({'K2_SetWorldLocation','K2_SetRelativeLocation'}) do
  signature('/Script/Engine.SceneComponent:'..method,{{'NewLocation','StructProperty',0},
   {'bSweep','BoolProperty',24},{'SweepHitResult','StructProperty',32},{'bTeleport','BoolProperty',264}})
 end
 signature('/Script/Engine.Controller:GetControlRotation',{{'ReturnValue','StructProperty',0}})
 signature('/Script/Engine.Pawn:GetBaseAimRotation',{{'ReturnValue','StructProperty',0}})
 local statics=StaticFindObject('/Script/Engine.Default__GameplayStatics')
 local sys=StaticFindObject('/Script/Engine.Default__KismetSystemLibrary')
 local projectileClass=StaticFindObject('/Script/Valhalla.ValProjectile')
 local characterClass=StaticFindObject('/Script/Engine.Character')
 local primitiveClass=StaticFindObject('/Script/Engine.PrimitiveComponent')
 assert(valid(statics) and valid(sys) and valid(projectileClass) and valid(characterClass) and valid(primitiveClass),
  'projectile_visual_native_classes_required')
 local NO_COLOUR={R=0,G=0,B=0,A=0}
 -- FIX(projectile-launch-eye) T3BackEndServer#740: Pawn:GetPawnViewLocation is plain C++ in the retail build, not a
 -- function Lua can find, so asking for it switched the whole module off at load in every match. Another player's
 -- eye comes from Actor:GetActorEyesViewPoint (reflected; the pawn's override returns its view location), else from
 -- the body's place plus Pawn.BaseEyeHeight, which is what APawn::GetPawnViewLocation returns. A missing or changed
 -- source only moves the eye to the other one; the own shot needs no eye.
 -- Depends on: Actor:GetActorEyesViewPoint being a checked retail name (retail_native_names.json), UE4SS filling the
 -- out-parameter tables of a reflected call, and Pawn.BaseEyeHeight with K2_GetActorLocation for the second source.
 local eyesReadable=pcall(signature,'/Script/Engine.Actor:GetActorEyesViewPoint',
  {{'OutLocation','StructProperty',0},{'OutRotation','StructProperty',24}})
 local eyeFrom={view=0,height=0}
 local function eye_of(pawn)
  if eyesReadable then
   local ok,at=pcall(function()
    local loc,rot={},{}
    pawn:GetActorEyesViewPoint(loc,rot)
    return vec(loc)
   end)
   if ok then eyeFrom.view=eyeFrom.view+1;return at end
  end
  local at,h=vec(pawn:K2_GetActorLocation()),pawn.BaseEyeHeight
  assert(type(h)=='number' and math.abs(h)<1000,'projectile_visual_eye_height')
  eyeFrom.height=eyeFrom.height+1
  return {X=at.X,Y=at.Y,Z=at.Z+h}
 end
 -- FIX(projectile-launch-held) T3BackEndServer#740, #1248: the shot, its root, its shooter and its moved parts are
 -- kept from one frame to the next and used only while each is still that object: valid and with the same full name.
 -- A destroyed object's slot can come back as another object that valid() accepts; such a shot counts as gone and
 -- its parts are never touched again.
 -- Depends on: full object names being unique, and every kept object going through keep and every later use
 -- through held.
 local function name_of(o)
  local ok,n=pcall(function() return o:GetFullName() end)
  return ok and type(n)=='string' and n or nil
 end
 local function keep(o)
  local n=valid(o) and name_of(o)
  if n then return {o=o,name=n} end
 end
 local function held(k)
  if type(k)=='table' and valid(k.o) and name_of(k.o)==k.name then return k.o end
 end
 -- Other players' shots: up to 8 m from the real path at launch, shrinking to 0 by 0.25 s.
 local OTHER_GAP,OTHER_BLEND=800,.25
 -- The socket the weapons' own muzzle effects attach to (Heavy Bolt and Shock Lance effect actions).
 local MUZZLE=FName('MuzzleSocket')
 -- The muzzle path uses only declared native calls; any layout that does not match leaves others at the eye.
 local gunReadable=pcall(signature,'/Script/Valhalla.ValCharacter:GetGunMesh3P',{{'ReturnValue','ObjectProperty',0}})
  and pcall(signature,'/Script/Engine.SceneComponent:DoesSocketExist',
   {{'InSocketName','NameProperty',0},{'ReturnValue','BoolProperty',8}})
  and pcall(signature,'/Script/Engine.SceneComponent:GetSocketLocation',
   {{'InSocketName','NameProperty',0},{'ReturnValue','StructProperty',8}})
 -- Where other players' shots started this match: written after the first 32 and again at map end.
 local starts,startsLogged={muzzle=0,eye=0,no_mesh=0,no_socket=0,far=0,error=0,undeclared=0},false
 local function report_starts()
  -- FIX(test-logging-channel) T3BackEndServer#1512: a Starter on the test channel only.
  -- Depends on: client.lua passing testLogging on as env.test_logging.
  if env.test_logging~=true then return end
  report(string.format('PROJECTILE_LAUNCH_VISUAL_MUZZLE|muzzle=%d|eye=%d|reasons=no_mesh:%d,no_socket:%d,far:%d,error:%d,undeclared:%d|eyeFrom=view:%d,height:%d',
   starts.muzzle,starts.eye,starts.no_mesh,starts.no_socket,starts.far,starts.error,starts.undeclared,eyeFrom.view,eyeFrom.height))
 end
 -- Another player's shot starts at the muzzle of their third-person gun as shown here. Without a readable
 -- muzzle, or with a pose that is not on the shooter (a mesh not yet posed), it starts at their eye.
 local function start_point(pawn)
  local eye=eye_of(pawn)
  local reason='undeclared'
  if gunReadable then
   local ok,point,why=pcall(function()
    local gun=pawn:GetGunMesh3P()
    if not valid(gun) or not same(gun:GetOwner(),pawn) then return nil,'no_mesh' end
    if gun:DoesSocketExist(MUZZLE)~=true then return nil,'no_socket' end
    local at=vec(gun:GetSocketLocation(MUZZLE))
    if len(sub(at,eye))>300 then return nil,'far' end
    return at
   end)
   if ok and point then return point,'muzzle' end
   reason=ok and why or 'error'
  end
  return eye,'eye',reason
 end
 local function count_start(from,reason)
  starts[from]=starts[from]+1
  if reason then starts[reason]=starts[reason]+1 end
  if not startsLogged and starts.muzzle+starts.eye>=32 then startsLogged=true;report_starts() end
 end
 local function now()return statics:GetTimeSeconds(world)end

 -- FIX(projectile-launch-visual) Tribes3-Modded/T3BackEndServer#740 #1174: a shot leaves the shooter as this
 -- game shows them. Only non-colliding parts below the projectile root move; the root, its collision,
 -- its flight and its hits stay where the game puts them, and nothing is sent.
 -- Depends on: the first game frame after projectile creation, the predicted own shot (the replicated own copy
 -- stays hidden), the shooter as Instigator, the third-person gun's MuzzleSocket for others' shots (else
 -- their eye), and native code leaving the moved parts' relative offsets alone.
 -- Parts are looked up at the shot's start and on its first two frames (the trail can be added a frame
 -- late), then kept for the rest of the blend.
 local function consider(row,c)
  if not valid(c) or same(c,row.root) then return end
  local address=c:GetAddress()
  local pending=row.seen[address]
  if pending==true then return end
  row.seen[address]=true
  if not same(c:GetOwner(),row.p) then return end
  local parent=c:GetAttachParent()
  local attached=same(parent,row.root)
  if not attached and (row.who~='own' or valid(parent)) then return end
  if c:GetCollisionEnabled()~=0 then return end
  local k=keep(c)
  if not k or (pending and (not held(pending) or k.name~=pending.name)) then return end
  -- #549: the own trail can be listed before attachment. Retry only that same component
  -- within the existing three lookups. Never move it before it attaches directly to the root.
  if not attached then row.seen[address]=k;return end
  local home=vec(c.RelativeLocation)
  row.parts[#row.parts+1]={k=k,home=home,last=home}
 end
 local function parts(row)
  if row.lookups>=3 then return end
  row.lookups=row.lookups+1
  local list=row.p:K2_GetComponentsByClass(primitiveClass)
  if type(list)~='table' or #list>32 then return end
  for _,item in ipairs(list) do
   local c=item.get and item:get() or item
   consider(row,c)
  end
 end
 local function owned(row,part)
  local c=held(part.k)
  if c and same(c:GetOwner(),row.p) and same(c:GetAttachParent(),row.root) and c:GetCollisionEnabled()==0 then return c end
 end
 local function place(row,offset)
  for _,part in ipairs(row.parts) do
   local c=owned(row,part)
   if c then
    local rel=vec(c.RelativeLocation)
    -- A native move of the part is its new home; the offset is added on top of it.
    if not near(rel,part.last) then part.home=rel;row.native=row.native+1 end
    c:K2_SetRelativeLocation(part.home,false,{},true)
    if offset then c:K2_SetWorldLocation(add(vec(c:K2_GetComponentLocation()),offset),false,{},true) end
    part.last=vec(c.RelativeLocation)
   end
  end
 end
 local function finish(id,reason)
  local row=blends[id]
  if not row then return end
  blends[id]=nil;count=count-1
  pcall(function()
   row.p,row.root=held(row.pk),held(row.rootk)
   if row.p and row.root then place(row,nil) end
  end)
  if row.logged then
   report(string.format('PROJECTILE_LAUNCH_VISUAL_DONE|who=%s|reason=%s|ms=%d|parts=%d|nativeMoved=%d',
    row.who,reason,math.floor((row.lastT or 0)*1000+.5),#row.parts,row.native))
  end
 end
 local function ping_seconds()
  local ok,ms=pcall(function()
   local pc=env.controller();local ps=pc.PlayerState
   local value=ps.CompressedPing
   assert(type(value)=='number' and value>=0)
   return value*4
  end)
  return ok and ms/1000 or .25
 end
 -- The shooter's own blend time grows with the gap it closes, so no speed or ping makes the ease a jump;
 -- other players' shots are held to OTHER_BLEND (below).
 -- It always ends before the first surface on the path, so the shot is on its real path where it lands.
 local function plan(row,t)
  local v=vec(row.p:GetVelocity())
  local speed=len(v)
  local movement=row.p.ProjectileMovement
  local launch=valid(movement) and movement.InitialSpeed
  if type(launch)~='number' or launch<=0 then launch=speed end
  local a,vs=row.aim,row.vs
  local along=dot(vs,a)
  local lateral=add(vs,a,-along)
  local pa=dot(v,a)
  local lat2=dot(lateral,lateral)
  local l=lat2>1 and math.max(0,math.min(1,dot(add(v,a,-pa),lateral)/lat2)) or 0
  local f=along>1 and math.max(0,math.min(1,(pa-launch)/along)) or 0
  -- The part of the shooter's velocity this shot did not take over.
  row.inherited=add({X=lateral.X*l,Y=lateral.Y*l,Z=lateral.Z*l},a,f*math.max(along,0))
  local missing=len(sub(vs,row.inherited))
  local wanted=.12+len(row.gap)/4000+missing/50000
  local capped=false
  if speed>1 then
   local from=vec(row.root:K2_GetComponentLocation())
   local reach=speed*wanted+100
   local hit={}
   local ok,blocked=pcall(function()
    -- FIX(projectile-launch-visual) #957: the ignore list has no empty slot when the shooter is already gone.
    -- Depends on: the trace taking the ignore list as an array that ends at its first empty slot.
    local ignore={row.p}
    if valid(row.pawn) then ignore[2]=row.pawn end
    return sys:LineTraceSingleForObjects(row.p,from,add(from,v,reach/speed),{0,1,2},true,ignore,0,hit,true,
     NO_COLOUR,NO_COLOUR,0)
   end)
   if ok and blocked==true then
    local time=type(hit.Time)=='number' and hit.Time>=0 and hit.Time<=1 and hit.Time or .5
    local arrive=t+time*reach/speed
    if arrive*.8<wanted then wanted=math.max(t,arrive*.8);capped=true end
   end
  end
  -- Another player's shot is a target's warning: it is shown at most OTHER_GAP from its real path at launch
  -- (plus the shooter's own motion since the shot that it did not take over), about half that at the
  -- midpoint, and exactly on its real path by OTHER_BLEND. The shooter's own shots keep the full blend.
  local othersCapped=false
  if row.who=='other' and wanted>OTHER_BLEND then wanted=OTHER_BLEND;othersCapped=true end
  row.T=wanted
  if shown<16 then
   shown=shown+1;row.logged=true
   report(string.format('PROJECTILE_LAUNCH_VISUAL|who=%s|from=%s|class=%s|missingCms=%d|gapCm=%d|blendMs=%d|hitCapped=%s|othersCapped=%s|parts=%d',
    row.who,row.from,row.class,math.floor(missing+.5),math.floor(len(row.gap)+.5),math.floor(wanted*1000+.5),tostring(capped),tostring(othersCapped),#row.parts))
  end
 end
 local function step(id,row)
  row.p,row.root,row.pawn=held(row.pk),held(row.rootk),held(row.pawnk)
  if not row.p or not row.root or not same(row.p:GetWorld(),world) or not same(row.p.RootComponent,row.root) then
   return 'gone'
  end
  if row.p.bStopped==true then return 'stopped' end
  local t=now()-row.t0
  if t<0 then return 'clock' end
  parts(row)
  if not row.T then plan(row,t) end
  -- FIX(launch-visual-no-parts) T3FrontEndClient#1188: after its last part lookup a shot with no part to move moves
  -- nothing for the rest of its blend; it ends there instead of reading the shooter and the shot every frame.
  -- Depends on: parts() looking up at most three times, so no part is added after that.
  if row.lookups>=3 and #row.parts==0 then return 'no_parts' end
  if t>=row.T then return 'blended' end
  row.lastT=t
  -- The shooter's own motion that the shot did not inherit, measured on the shooter as shown here.
  if not row.frozen then
   local pawn=row.pawn
   if valid(pawn) and same(pawn:GetWorld(),world) then
    local s=vec(pawn:K2_GetActorLocation())
    local jump=len(sub(s,row.sLast))
    local dt=math.max(t-(row.tLast or 0),1/240)
    -- Teleport guard only (respawn, map reset): an ordinary step at any speed passes.
    if jump>2000+3*len(vec(pawn:GetVelocity()))*dt then row.frozen=true
    else row.drift=add(sub(s,row.s0),row.inherited,-t);row.sLast=s end
   else row.frozen=true end
  end
  row.tLast=t
  local x=t/row.T
  local w=1-x*x*(3-2*x)
  place(row,{X=(row.gap.X+row.drift.X)*w,Y=(row.gap.Y+row.drift.Y)*w,Z=(row.gap.Z+row.drift.Z)*w})
 end
 local pump
 pump=function()
  pumping=false
  if not active then return end
  for id,row in pairs(blends) do
   local ok,why=pcall(step,id,row)
   if not ok then
    finish(id,'error')
    if skipped<8 then skipped=skipped+1;report('PROJECTILE_LAUNCH_VISUAL_SKIPPED|'..tostring(why):sub(1,200)) end
   elseif why then finish(id,why) end
  end
  if next(blends) and not pumping then pumping=true;ExecuteInGameThreadAfterFrames(1,pump) end
 end
 local function begin(p)
  if not active or count>=64 or not valid(p) or not p:IsA(projectileClass) or not same(p:GetWorld(),world) then return end
  if p.bHidden==true then return end
  local pawn=p.Instigator
  if not valid(pawn) or not pawn:IsA(characterClass) or not same(pawn:GetWorld(),world) then return end
  local pc=env.controller()
  local own=valid(pc) and same(pc.Pawn,pawn)
  -- Our own shot: only the predicted copy is shown. Others' shots: only the replicated copy exists here.
  if own~=(p:HasAuthority()==true) then return end
  local root=p.RootComponent
  if not valid(root) then return end
  scope()
  local at=vec(root:K2_GetComponentLocation())
  local vs=vec(pawn:GetVelocity())
  local gap={X=0,Y=0,Z=0}
  local aim,from='own_gun'
  if own then
   -- The predicted shot starts at our own camera and the game already draws its trail from the gun.
   aim=forward(pc:GetControlRotation())
  else
   aim=forward(pawn:GetBaseAimRotation())
   local point,reason
   point,from,reason=start_point(pawn)
   count_start(from,reason)
   gap=sub(point,at)
   -- A shot that comes into view mid-flight, far from its shooter, is left where it is.
   local limit=(len(vec(p:GetVelocity()))+len(vs))*(ping_seconds()+.25)+500
   if len(gap)>limit then return end
   -- A larger slide inside OTHER_BLEND would look worse than none, so such a shot stays native.
   if len(gap)>OTHER_GAP then
    if skipped<8 then
     skipped=skipped+1
     report(string.format('PROJECTILE_LAUNCH_VISUAL_SKIPPED|reason=gap_over_limit|gapCm=%d|limitCm=%d',
      math.floor(len(gap)+.5),OTHER_GAP))
    end
    return
   end
  end
  local s0=vec(pawn:K2_GetActorLocation())
  local class=p:GetClass():GetFullName():match('([%w_]+)$') or 'unknown'
  local pk,rootk,pawnk=keep(p),keep(root),keep(pawn)
  if not pk or not rootk or not pawnk then return end
  local row={p=p,root=root,pawn=pawn,pk=pk,rootk=rootk,pawnk=pawnk,who=own and 'own' or 'other',from=from,class=class,t0=now(),s0=s0,sLast=s0,vs=vs,aim=aim,
   gap=gap,drift={X=0,Y=0,Z=0},inherited={X=0,Y=0,Z=0},parts={},seen={},native=0,lookups=0}
  local id=p:GetAddress()
  if blends[id] then finish(id,'reused') end
  blends[id]=row;count=count+1
  parts(row)
  -- The first frame already shows another player's shot at that player.
  if not own then place(row,gap) end
  if not pumping then pumping=true;ExecuteInGameThreadAfterFrames(1,pump) end
 end
 -- A shot that fails is left native and named (up to 8 lines); only FAILS_OFF failures in a world switch the module off.
 local failed,FAILS_OFF=0,16
 local function launch(projectile)
  if not active then return end
  local ok,why=pcall(begin,projectile)
  if not ok then
   failed=failed+1
   if failed<FAILS_OFF then
    if skipped<8 then skipped=skipped+1;report('PROJECTILE_LAUNCH_VISUAL_SKIPPED|reason=begin|'..tostring(why):sub(1,200)) end
    return
   end
   active=false
   for id in pairs(blends) do finish(id,'unavailable') end
   report('PROJECTILE_LAUNCH_VISUAL_UNAVAILABLE|failures='..failed..'|'..tostring(why):sub(1,250))
  end
 end
 report('PROJECTILE_LAUNCH_VISUAL_READY|parts=non_colliding|root=unchanged|eye='..(eyesReadable and 'view' or 'height'))
 return {launch=launch,retire=function()
  active=false
  for id in pairs(blends) do finish(id,'retired') end
  if starts.muzzle+starts.eye>0 then pcall(report_starts) end
  return true
 end}
end
