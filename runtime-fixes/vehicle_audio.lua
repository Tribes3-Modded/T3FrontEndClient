-- Cosmetics only. The current map's resolver supplies approved SoundPack
-- choices. Never change a shared wave's loop flag or the movement state.
return function(env,view)
 local valid,world,pc=env.valid,env.world,env.pc
 local game=StaticFindObject('/Script/Engine.Default__GameplayStatics')
 local present,base=pcall(StaticFindObject,'/Script/Engine.SoundBase')
 if not present or not valid(game) or not valid(base) then return end
 local attenuation=StaticFindObject('/Script/Engine.SoundAttenuation')
 local speeds={grav_cycle=3400,assault_tank=2100,scout_flier=5200}
 local zero,rotation={X=0,Y=0,Z=0},{Pitch=0,Yaw=0,Roll=0}
 local tracks,shots,cache,retail,said={},{},{},{},{}
 local due,last,closed=0,0,false
 -- FIX(vehicle-sound-held) T3BackEndServer#1248 (likely cause of the re-boarding crash, not proven): an engine object
 -- kept from one frame to a later one is used only while it is still that object: valid and with the same full name.
 -- A collected object's slot can come back as another object that IsValid() accepts. Every sound this module plays,
 -- and its attenuation, is held for the match by a silent AudioComponent's Sound and AttenuationSettings (UPROPERTYs)
 -- on our own local actor. A Lua variable holds nothing, so before this an exit (the loops stopped) let a collection
 -- free a cached sound, and the next ride passed it to the engine; the audio thread then added it in
 -- FAudioDevice::AddNewActiveSoundInternal (Sound->CurrentPlayCount, AudioDevice.cpp 5207).
 -- Depends on: AudioComponent Sound/AttenuationSettings being BlueprintReadWrite UPROPERTYs; a component without a
 -- sound not playing (AudioComponent.cpp 667); the holder actor living until close(); full names being unique.
 local function named(o)
  local ok,n=pcall(function() return o:GetFullName() end)
  return ok and type(n)=='string' and n or nil
 end
 local function keep(o)
  local n=valid(o) and named(o)
  if n then return {o=o,name=n} end
 end
 local function held(k)
  if type(k)=='table' and valid(k.o) and named(k.o)==k.name then return k.o end
 end
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 local function stop(k)
  local c=held(k)
  if c then pcall(function() c:Stop() end) end
 end
 local function silence(t)
  stop(t.idle);stop(t.fast);stop(t.boost)
  t.idle,t.fast,t.boost,t.held=nil,nil,nil,false
 end
 local blasts={}
 local actorClass=StaticFindObject('/Script/Engine.Actor')
 local componentClass=StaticFindObject('/Script/Engine.AudioComponent')
 local holder
 -- FIX(vehicle-sound-holder-quiet) T3FrontEndClient#896: a holder never auto-activates, and an event's holder is reused
 -- when its sound is held again, so the holder actor keeps one component per event. A reused component whose
 -- attenuation would have to be cleared is replaced instead (an object property is never written nil).
 -- Depends on: AudioComponent bAutoActivate being a BlueprintReadWrite UPROPERTY; adopt() passing the event's old holder.
 local function hold(sound,att,old)
  if not held(holder) then
   assert(valid(actorClass) and valid(componentClass),'sound_holder_class')
   holder=keep(world:SpawnActor(actorClass,zero,rotation))
  end
  local a=assert(held(holder),'sound_holder')
  local c=held(old)
  if c and not same(c:GetOwner(),a) then c=nil end
  if c and not att and valid(c.AttenuationSettings) then
   pcall(function() c:K2_DestroyComponent(c) end)
   c=nil
  end
  if not c then
   c=a:AddComponentByClass(componentClass,true,{Translation=zero,Rotation={X=0,Y=0,Z=0,W=1},
       Scale3D={X=1,Y=1,Z=1}},false)
   assert(valid(c) and same(c:GetOwner(),a),'sound_holder')
   c.bAutoActivate=false
   assert(c.bAutoActivate==false,'sound_holder_quiet')
  end
  c.Sound=sound
  if att then c.AttenuationSettings=att end
  assert(same(c.Sound,sound) and (not att or same(c.AttenuationSettings,att)),'sound_holder')
  return keep(c)
 end
 -- What a play may use now: the held sound and attenuation, only while the holder still holds exactly them.
 local function current(hit)
  local c=held(hit.holder)
  local sound=c and held(hit.sound)
  local att=c and hit.att and held(hit.att)
  if not (sound and same(c.Sound,sound)) or (hit.att and not (att and same(c.AttenuationSettings,att))) then return end
  return {sound=sound,att=att,volume=hit.volume,pitch=hit.pitch,start=hit.start,event=hit.event,from=hit.from}
 end
 local function adopt(store,event,choice,from,old)
  old=old or store[event] and store[event].holder
  local ok,h=pcall(hold,choice.sound,choice.att,old)
  if not (ok and h) then
   env.report('VEHICLE_SOUND|'..event..'|unheld')
   return
  end
  local hit={holder=h,sound=keep(choice.sound),att=choice.att and keep(choice.att),volume=choice.volume,
             pitch=choice.pitch,start=choice.start,event=event,from=from}
  store[event]=hit
  return current(hit)
 end
 -- FIX(vehicle-sound-named) T3BackEndServer#1248: each sound's first start after a seat change is reported
 -- (VEHICLE_SOUND|<event>|pack or resident) before it runs, so a crash in the audio code names the last one.
 -- Depends on: ui('enter'/'exit') resetting the record at each seat change; every play going through starting().
 local function starting(s)
  if s.event and not said[s.event] then
   said[s.event]=true
   env.report('VEHICLE_SOUND|'..s.event..'|'..tostring(s.from))
  end
 end
 local function load(path,cls)
  if path and valid(cls) then
   local ok,obj=pcall(env.load,path)
   if ok and valid(obj) and obj:IsA(cls) and obj:GetFullName():match('^[^ ]+ (.+)$')==path then return obj end
  end
 end
 -- On a map without a sound pack the player may already have short
 -- retail cues resident. Never load extra game assets or start a loop.
 local cues={
  ['ui.vehicle.request']='UI/HUD/Visor/Waves/VendingMachine_Interact',
  ['ui.vehicle.denied']='Abilities/Sentry_Turret/MUI_DENY_SMALL_Angry_Beep_Squeezer',
  ['ui.vehicle.enter']='Abilities/Team_Portal/Waves/PortalAbility_Activate_UI',
  ['ui.vehicle.exit']='UI/HUD/Visor/Waves/VendingMachine_Interact',
  shot='Weapons/Guns/LightSpinfusor/Waves/AUD_WEP_Light_Spinfusor_Fire',
  wake='Abilities/Buffstation/BuffStation_Place'
 }
 local function resident(event)
  local name=cues[event] or (event:match('^vehicle%.[a-z_]+%.wake$') and cues.wake)
             or (event:match('^vehicle%.[a-z_]+%.fire$') and cues.shot)
  if not name then return end
  local path='/Game/Audio/SFX/'..name..'.'..name:match('([^/]+)$')
  local wave=StaticFindObject(path)
  if valid(wave) and wave:IsA(base) and wave:GetFullName()=='SoundWave '..path
     and wave.bLooping==false and wave.Duration>0 and wave.Duration<=4 then
   return {sound=wave,volume=.45,pitch=event=='ui.vehicle.exit' and .85 or 1,start=0}
  end
 end
 local function resolve(event,source)
  local key=source and (event..'|'..source) or event
  local hit=cache[key]
  if hit==false then return false end
  local s=hit and current(hit)
  if s then return s end
  local old=hit and hit.holder
  cache[key]=false
  for _,spec in ipairs(env.resolveSound and env.resolveSound(event,nil,source) or {}) do
   local wave=load(spec.asset,base)
   if wave then
    return adopt(cache,key,{sound=wave,volume=spec.volume or 1,pitch=spec.pitch or 1,start=spec.start_time or 0,
                 att=load(spec.attenuation,attenuation)},'pack',old) or false
   end
  end
  return false
 end
 local function cue(event)
  local choice=resolve(event)
  if choice then return choice end
  local s=retail[event] and current(retail[event])
  if s then return s end
  local ok,found=pcall(resident,event)
  if ok and found then return adopt(retail,event,found,'resident') end
 end
 local function hear(pos)
  local camera=pc.PlayerCameraManager
  if not valid(camera) then return 0 end
  local at=camera:GetCameraLocation()
  local d=math.sqrt((pos.X-at.X)^2+(pos.Y-at.Y)^2+(pos.Z-at.Z)^2)
  return math.min(1,math.max(0,(14000-d)/12500))^2
 end
 local function remember(c)
  local k=keep(c)
  if k then
   if #shots>=16 then stop(table.remove(shots,1)) end
   shots[#shots+1]=k
  end
 end
 local function sustained(c)
  -- Never abandon an auto-destroy component that cannot end by itself. A spawn may re-enter shutdown.
  local k=keep(c)
  if k and not closed then return k end
  if valid(c) then pcall(function() c:Stop() end) end
 end
 local function effect(event,pos,volume,row,once,choice,loop)
  local gain=hear(pos)
  if gain<=0 then return end
  local s=choice or cue(event)
  if not s or closed then return end
  if not loop and row and s.sound:GetFullName():match('^SoundWave ') and s.sound.bLooping then return end
  if once and (not s.sound:GetFullName():match('^SoundWave ') or s.sound.bLooping~=false) then return end
  local level=volume*s.volume*(s.att and 1 or gain)
  starting(s)
  if row then
   -- The reported muzzle is a world position. KeepWorldPosition (1)
   -- follows the firing hull from there, even on a passing Shrike.
   -- FIX(vehicle-shot-observer) #674, T3BackEndServer#1378: follow the remote vehicle's displayed muzzle.
   -- Depends on: checking view.shotSource again after cue lookup in case the displayed actor changed.
   local current,source=view.shotSource(row.id)
   if closed or current~=row or not valid(source) then return end
   local root=source.RootComponent
   if valid(root) then
    local c=game:SpawnSoundAttached(s.sound,root,FName('None'),pos,rotation,1,
             true,level,s.pitch,s.start,s.att,nil,true)
    if loop then return sustained(c) end
    remember(c)
   end
  else
   remember(game:SpawnSoundAtLocation(world,s.sound,pos,rotation,level,s.pitch,s.start,s.att,nil,true))
  end
 end
 local function ui(name)
  if closed then return end
  if name=='enter' or name=='exit' then said={} end
  local s=cue('ui.vehicle.'..name)
  if s then starting(s);remember(game:SpawnSound2D(world,s.sound,s.volume,s.pitch,s.start,nil,false,true)) end
 end
 local function station(code)
  ui(code=='deploy' and 'request' or 'denied')
 end
 local function wake(row)
  if not closed then effect('vehicle.'..row.role..'.wake',row.pawn:K2_GetActorLocation(),.65) end
 end
 -- FIX(vehicle-weapon-audio) #674: hold one firing voice per gun and move a separate voice with each projectile.
 -- Depends on: the verified pack resolver matching source cue ids, the shot player ending each admitted flight,
 -- and the host's accepted launch cadence. A missing stop record cannot leave a voice running forever.
 local guns,flights,flightVoices={},{},0
 local function prefix(row,seat)
  return 'vehicle.'..row.role..(seat==1 and '.gunner.' or '.')
 end
 local function weaponCue(row,seat,w,name)
  local id=w and w.sounds and w.sounds[name]
  if id then return resolve(prefix(row,seat)..name,id) end
 end
 local function wave(s,loop)
  return s and valid(s.sound) and (named(s.sound) or ''):match('^SoundWave ') and s.sound.bLooping==loop
 end
 local function one(row,seat,w,name,at,attached)
  local s=weaponCue(row,seat,w,name)
  if not wave(s,false) then return false end
  effect(s.event,at,1,attached and row,nil,s)
  return true
 end
 local function reload(row,at,seat,w)
  if not closed then one(row,seat,w,'reload',at,true) end
 end
 local function finishGun(key,tail)
  local g=guns[key]
  if not g then return end
  guns[key]=nil
  stop(g.voice)
  if tail then
   local current,a=view.shotSource(g.row.id)
   if current==g.row and same(a,held(g.source)) then
    one(g.row,g.seat,g.weapon,'tail',g.at,true)
   end
  end
 end
 local function gun(row,at,seat,w,now,s)
  local key=row.id..':'..seat
  local old=guns[key]
  local current,a=view.shotSource(row.id)
  if current~=row or not valid(a) or not valid(a.RootComponent) or hear(at)<=0 then finishGun(key);return end
  local c=old and held(old.voice)
  if not (c and old.row==row and same(a,held(old.source)) and c:IsPlaying() and now<=old.untilTime) then
   finishGun(key)
   local src=keep(a)
   if not src then return end
   local voice=effect(s.event,at,.8,row,nil,s,true)
   if not voice then return end
   old={voice=voice,row=row,source=src,seat=seat,weapon=w}
   guns[key]=old
  end
  -- There is no public trigger-up message. Allow one missed launch interval before playing the release tail.
  old.at,old.untilTime=at,now+2*w.refire_s
 end
 local function quiet(f)
  if f.voice then
   local voice=f.voice
   f.voice=nil
   flightVoices=flightVoices-1
   stop(voice)
  end
 end
 local function endFlight(row,at,seat,w,key)
  local f=flights[key]
  if not f then return end
  flights[key]=nil
  quiet(f)
 end
 local function passBy(f,row,seat,w,at)
  local a=f.at
  f.at=at
  if not a or f.passed or not w.sounds.flyby or not valid(pc.PlayerCameraManager) then return end
  -- Use the closest point on the swept segment. A fast projectile can pass the listener between frames.
  local eye=pc.PlayerCameraManager:GetCameraLocation()
  local x,y,z=at.X-a.X,at.Y-a.Y,at.Z-a.Z
  local d=x*x+y*y+z*z
  if d<=0 then return end
  local t=((eye.X-a.X)*x+(eye.Y-a.Y)*y+(eye.Z-a.Z)*z)/d
  if t<=0 or t>1 then return end
  f.passed=true
  one(row,seat,w,'flyby',{X=a.X+x*t,Y=a.Y+y*t,Z=a.Z+z*t})
 end
 local function flight(row,at,seat,w,key,now)
  if closed or not (w and w.sounds and (w.sounds.flight or w.sounds.flyby)) then return end
  local f=flights[key]
  if not f then f={start=now};flights[key]=f end
  f.seen=now
  passBy(f,row,seat,w,at)
  local gain=hear(at)
  if gain<=0 then quiet(f);return end
  local s=weaponCue(row,seat,w,'flight')
  if closed or flights[key]~=f or not wave(s,true) then quiet(f);return end
  local level=s.volume*(s.att and 1 or gain)
  if w.fade_in_s and w.fade_in_s>0 then level=level*math.min(1,(now-f.start)/w.fade_in_s) end
  local c=held(f.voice)
  if c and c:IsPlaying() then
   c:K2_SetWorldLocation(at,false,{},true)
   c:SetVolumeMultiplier(level)
  elseif now>=(f.retry or 0) and level>0 then
   quiet(f)
   if flightVoices>=16 then return end
   f.retry=now+1
   starting(s)
   local voice=sustained(game:SpawnSoundAtLocation(world,s.sound,at,rotation,level,s.pitch,s.start,s.att,nil,true))
   if voice then
    if flights[key]~=f then stop(voice);return end
    f.voice=voice
    flightVoices=flightVoices+1
   end
  end
 end
 local function updateWeapons(now,wrecked)
  for key,g in pairs(guns) do
   local current,a=view.shotSource(g.row.id)
   if wrecked[g.row.id] or current~=g.row or not same(a,held(g.source)) then finishGun(key)
   elseif now>=g.untilTime then finishGun(key,true) end
  end
  for key,f in pairs(flights) do
   if now-f.seen>1 then endFlight(nil,nil,nil,nil,key) end
  end
 end
 -- FIX(vehicle-shot-from-shown-gun) #674: a shot is heard at the gun as shown (vehicle_shot.lua gives the muzzle).
 -- The gunner seat (1) plays the pack's vehicle.<role>.gunner.fire when the map's sound pack binds it, else the
 -- vehicle's vehicle.<role>.fire, as every other seat.
 -- Depends on: vehicle_shot.lua passing the muzzle point and the host's seat number.
 local function shot(row,at,seat,w,key,now)
  if closed then return end
  local s=weaponCue(row,seat,w,'fire')
  if closed then return end
  if wave(s,true) and w.refire_s and w.refire_s>0 then
   gun(row,at,seat,w,now,s)
   return
  elseif wave(s,false) then
   effect(s.event,at,.8,row,nil,s)
   return
  end
  local event='vehicle.'..row.role..'.fire'
  if seat==1 and resolve('vehicle.'..row.role..'.gunner.fire') then event='vehicle.'..row.role..'.gunner.fire' end
  effect(event,at,.8,row)
 end
 -- FIX(vehicle-weapon-cues) #674
 -- Depends on: the end of a displayed hit passing its world point and the original seat.
 local function impact(row,at,seat,w)
  if closed or seat==nil then return end
  if one(row,seat,w,'impact',at) or one(row,seat,w,'explosion',at) then return end
  effect('vehicle.'..row.role..(seat==1 and '.gunner.impact' or '.impact'),at,1,nil,true)
 end
 -- FIX(vehicle-wreck-blast) #968: play one dry carrier report from the same point as the blast.
 -- Depends on: full-kit WAVs, a local pad, and MediaAssets with mixer output. The
 -- component holds MediaPlayer strongly. SetMediaPlayer alone is a weak reference.
 local function owned(v)
  local c,a=held(v.component),held(v.owner)
  if c and a and c.bReplicates==false and a.bReplicates==false
     and same(c:GetOwner(),a) and same(a:GetWorld(),world) then return c,a end
 end
 local function release(v)
  local c,a=owned(v)
  if not c then return end
  local p=held(v.player)
  if p and same(c.MediaPlayer,p) then pcall(function() p:Close() end) end
  pcall(function() c:Deactivate() end)
  c:K2_DestroyComponent(a)
 end
 local function retire(i)
  local v=table.remove(blasts,i)
  pcall(release,v)
 end
 local function clear()
  for key in pairs(guns) do finishGun(key) end
  for key in pairs(flights) do endFlight(nil,nil,nil,nil,key) end
  for _,v in ipairs(blasts) do pcall(release,v) end
  blasts={}
  for _,t in pairs(tracks) do silence(t) end
  for _,c in ipairs(shots) do stop(c) end
  tracks,shots={},{}
 end
 local function mediaClass(name)
  local path='/Script/MediaAssets.'..name
  local cls=StaticFindObject(path)
  assert(valid(cls) and named(cls)=='Class '..path,'media_class')
  return cls
 end
 local function prepare(v,id)
  local settings=StaticFindObject('/Script/WmfMediaFactory.Default__WmfMediaSettings')
  assert(valid(settings) and settings.NativeAudioOut==false,'media_mixer')
  local cls,playerClass=mediaClass('MediaSoundComponent'),mediaClass('MediaPlayer')
  local a=assert(held(v.owner))
  local tr={Translation=v.pos,Rotation={X=0,Y=0,Z=0,W=1},Scale3D={X=1,Y=1,Z=1}}
  local c=a:AddComponentByClass(cls,true,tr,true)
  v.component=keep(c)
  assert(owned(v),'media_owner')
  c.bAutoActivate=false
  c.Channels=0 -- EMediaSoundChannels::Mono
  c.bAllowSpatialization=true
  c.bOverrideAttenuation=true
  local att=c.AttenuationOverrides
  att.bSpatialize=true
  att.bAttenuate=true
  att.AttenuationShapeExtents={X=1500,Y=0,Z=0}
  att.FalloffDistance=12500
  local ok,s=pcall(resident,'shot')
  if ok and s and valid(s.sound.SoundClassObject) then c.SoundClass=s.sound.SoundClassObject end
  local p=StaticConstructObject(playerClass,c)
  v.player=assert(keep(p))
  p.PlayOnOpen=false
  p:SetDesiredPlayerName(FName('WmfMedia'))
  p:SetLooping(false)
  c.MediaPlayer=p
  assert(same(c.MediaPlayer,p) and p.PlayOnOpen==false,'media_binding')
  c:SetMediaPlayer(p)
  a:FinishAddComponent(c,true,tr)
  c:SetAbsolute(true,true,true)
  c:K2_SetWorldTransform(tr,false,{},true)
  c:Activate(true)
  c:SetVolumeMultiplier(.9)
  assert(p:OpenFile(env.directory..'vehicle_blast_'..(1+id%3)..'.wav'),'media_file')
 end
 local function advance(v,now)
  local c,p=owned(v),held(v.player)
  if not (c and p and same(c.MediaPlayer,p)) then return false end
  if v.started then return now-v.started<3 end
  if now-v.at>.45 or p:HasError() then return false end
  -- A file can be ready before its audio track or the local synth.
  if not p:IsReady() or p:GetNumTracks(0)<1 or p:GetSelectedTrack(0)<0 or not c:IsPlaying() then return true end
  starting({event=v.event,from='carrier'})
  if not p:Play() then return false end
  v.started=now
  return true
 end
 local function updateBlasts(now)
  if #blasts==0 then return end
  local live=env.matchLive()
  for i=#blasts,1,-1 do
   local v=blasts[i]
   local ok,active
   if live then ok,active=pcall(advance,v,now) end
   if not live or not ok or not active then
    retire(i)
    -- The media path opens paused. Once playback starts never add a pack cue.
    if live and not v.started then pcall(effect,v.event,v.pos,1) end
   end
  end
 end
 local function wreck(id,origin,now)
  if closed then return end
  local t=tracks[id]
  if t then
   if t.wreck then return end
   t.wreck=true
   silence(t)
  end
  if origin==false then return end -- already shown, even beyond the receipt window
  if not origin then
   if t then effect(t.prefix..'explode',t.pos,1) end
   return
  end
  if hear(origin.pos)<=0 or not env.matchLive() then return end
  local v={owner=keep(origin.owner),pos=origin.pos,at=now,event='vehicle.'..origin.role..'.explode'}
  if #blasts>=4 then retire(1) end
  if pcall(prepare,v,id) then
   blasts[#blasts+1]=v
  else
   pcall(release,v)
   effect(v.event,v.pos,1)
  end
 end
 local function attach(root,s,volume,pitch)
  return game:SpawnSoundAttached(s.sound,root,FName('None'),zero,rotation,0,
      true,volume,pitch,s.start,s.att,nil,true)
 end
 local function engine(t,key,root,s,gain,mix,pitch,now)
  local k=t[key]
  if not s or mix<=.01 then
   if k then stop(k);t[key]=nil end
   return
  end
  local volume=.35*mix*s.volume*(s.att and 1 or gain)
  local c=held(k)
  if c and c:IsPlaying() then
   c:SetVolumeMultiplier(volume)
   c:SetPitchMultiplier(s.pitch*pitch)
  elseif now>=(t[key..'Retry'] or 0) then
   stop(k)
   t[key..'Retry']=now+1
   starting(s)
   t[key]=keep(attach(root,s,volume,s.pitch*pitch))
  end
 end
 local function sample(row,now,boost)
  local id,pawn=row.id,row.pawn
  local addr=pawn:GetAddress()
  local t=tracks[id]
  if t and t.address~=addr then silence(t);t=nil end
  if not t then
   t={address=addr,prefix='vehicle.'..row.role..'.'}
   tracks[id]=t
  end
  t.at=now
  if t.wreck then return end
  local pos=pawn:K2_GetActorLocation()
  t.pos={X=pos.X,Y=pos.Y,Z=pos.Z}
  local gain=hear(pos)
  local root=pawn.RootComponent
  if gain<=0 or not valid(root) then silence(t);return end
  local v=pawn:GetVelocity()
  local speed=math.min(1.5,math.sqrt(v.X^2+v.Y^2+v.Z^2)/speeds[row.role])
  local mix=math.min(1,math.max(0,(speed-.3)/.5))
  local idle,fast=resolve(t.prefix..'engine'),resolve(t.prefix..'engine.fast')
  engine(t,'idle',root,idle,gain,fast and 1-mix or 1,.95+speed*.18,now)
  engine(t,'fast',root,fast,gain,idle and mix or 1,.85+speed*.2,now)
  if boost and not t.held and now>=(t.cooldown or 0) then
   local s=resolve(t.prefix..'boost')
   if s then
    stop(t.boost)
    starting(s)
    t.boost=keep(attach(root,s,.55*s.volume*(s.att and 1 or gain),s.pitch))
    t.cooldown=now+1
   end
  elseif not boost and t.held then stop(t.boost);t.boost=nil end
  t.held=boost
 end
 -- FIX(vehicle-wreck-visual-order) #258
 -- Depends on: vehicle_client retaining recent wreck IDs even before an audio track exists.
 local function tick(now,boosting,wrecked)
  if closed then return end
  if now<last then clear();due=0 end
  last=now
  updateBlasts(now)
  updateWeapons(now,wrecked)
  if now<due then return end
  due=now+.1
  for i=#shots,1,-1 do if not held(shots[i]) then table.remove(shots,i) end end
  if not env.resolveSound then return end
  view.eachReplica(function(row)
   if not wrecked[row.id] then sample(row,now,boosting==row) end
  end)
  for id,t in pairs(tracks) do
   if t.at~=now then
    -- Destruction can beat the cosmetic message across actor channels.
    -- Retain coordinates only, never keep playing a missing engine.
    silence(t)
    if now-t.at>=1 then tracks[id]=nil end
   end
  end
 end
 return {tick=tick,station=station,seat=ui,shot=shot,impact=impact,wake=wake,wreck=wreck,
  flight=flight,endFlight=endFlight,reload=reload,close=function()
  closed=true;clear()
  local a=held(holder)
  holder=nil
  if a then pcall(function() a:K2_DestroyActor() end) end
 end}
end
