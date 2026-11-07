-- Local Heavy Bolt VFX compatibility for reloads and stowed projectile trails.
return function(env)
 local valid,scope,signature,report=env.valid,env.scope,env.signature,env.report
 local gun='BlueprintGeneratedClass /Game/Topaz/Abilities/Weapons/HeavyBoltLauncher/GA_Topaz_HeavyBoltLauncher.GA_Topaz_HeavyBoltLauncher_C'
 local projectile='BlueprintGeneratedClass /Game/Topaz/Abilities/Weapons/HeavyBoltLauncher/BP_Projectile_Topaz_HeavyBoltLauncher.BP_Projectile_Topaz_HeavyBoltLauncher_C'
 local one='NiagaraSystem /Game/VFX/Weapons/BoltLauncher/Heavy/Projectile/NS_BoltLauncher_Heavy_Projectile_1P.NS_BoltLauncher_Heavy_Projectile_1P'
 local three='NiagaraSystem /Game/VFX/Weapons/BoltLauncher/Heavy/Projectile/NS_BoltLauncher_Heavy_Projectile_3P.NS_BoltLauncher_Heavy_Projectile_3P'
 local visualPath='/Game/Topaz/Abilities/Weapons/HeavyBoltLauncher/AV_Topaz_HeavyBoltLauncher.AV_Topaz_HeavyBoltLauncher'
 local reloadOrb='NiagaraSystem /Game/VFX/Weapons/BoltLauncher/Heavy/Reload/NS_BoltLauncher_Heavy_Bolt_Reload.NS_BoltLauncher_Heavy_Bolt_Reload'
 local configuredReload
 local checked=false;local changed={}
 local function same(a,b)return valid(a)and valid(b)and a:GetAddress()==b:GetAddress()end

 local function suppress_camera_reload()
  if valid(configuredReload) then return end
  local visual=StaticFindObject(visualPath)
  if not valid(visual)or visual:GetFullName()~='ValDeviceAudioVisual '..visualPath then return end
  local target
  visual.ReloadActions:ForEach(function(_,param)
   local action=param:get()
   if valid(action.ParticleSystem)and action.ParticleSystem:GetFullName()==reloadOrb and action.SocketName:ToString()=='EnergyBullet_Socket' then
    assert(not target,'heavy_bolt_duplicate_camera_reload_action')
    target=action
   end
  end)
  if not target then return end
  -- This first-person orb can outlive its weapon attachment on stow and render
  -- at the camera. Leave the other reload actions and weapon logic to the game.
  target.ParticleSystem=nil
  assert(not valid(target.ParticleSystem),'heavy_bolt_camera_reload_readback_failed')
  configuredReload=visual
  report('HEAVY_BOLT_CAMERA_RELOAD_SUPPRESSED|socket=EnergyBullet_Socket')
 end

 return function(pc,pawn,asc,selected)
  scope()
  if not valid(pc)or not pc:IsLocalPlayerController()or pc:HasAuthority()or not same(pc.Pawn,pawn)or not same(pawn.Controller,pc)or not same(pawn.AbilitySystemComponent,asc)or not same(asc:GetOwner(),pawn)then return end
  local hasBolt,equipped=false,false
  asc.ActivatableAbilities.Items:ForEach(function(_,p)
   local spec=p:get()
   if spec.InputID==5 and valid(spec.Ability)and spec.Ability:GetClass():GetFullName()==gun then hasBolt=true;equipped=equipped or spec.Handle.Handle==selected end
  end)
  if not hasBolt then return end
  suppress_camera_reload()
  if equipped then return end
  local all=FindAllOf('BP_Projectile_Topaz_HeavyBoltLauncher_C')or{};assert(#all<=128,'heavy_bolt_projectile_bound')
  local active={}
  for _,p in ipairs(all)do
   if valid(p)and p.bStopped==false and p:GetClass():GetFullName()==projectile and same(p:GetWorld(),pawn:GetWorld())and same(p.Instigator,pawn)then
    local id,name=p:GetAddress(),p:GetFullName();active[id]=name
    local trail=p.NS_Projectile_Trail
    if changed[id]~=name and valid(trail)and same(trail:GetOwner(),p)and same(trail:GetWorld(),p:GetWorld())and valid(trail.Asset)and trail.Asset:GetFullName()==one then
     local av=p:GetAudioVisual()
     if valid(av)and valid(av.ProjectileTrail1P)and av.ProjectileTrail1P:GetFullName()==one and valid(av.ProjectileTrail3P)and av.ProjectileTrail3P:GetFullName()==three then
      if not checked then
       signature('/Script/Niagara.NiagaraComponent:SetAsset',{{'InAsset','ObjectProperty',0},{'bResetExistingOverrideParameters','BoolProperty',8}})
       checked=true
      end
      -- Camera-relative parameters from the 1P system must not survive into
      -- the world-space system. Never restart an already stopped/impact FX,
      -- or repeatedly restart a live system if native code revisits its asset.
      trail:SetAsset(av.ProjectileTrail3P,true)
      assert(valid(trail.Asset)and trail.Asset:GetFullName()==three,'heavy_bolt_stowed_trail_readback_failed')
      changed[id]=name
      report('HEAVY_BOLT_STOWED_TRAIL|owner=original_3P_trail|resetOverrides=true|oncePerFlight=true|localAuthority='..tostring(p:HasAuthority())..'|predicted='..tostring(p.bIsClientProjectile)..'|physicsChanged=false')
     end
    end
   end
  end
  for id,name in pairs(changed)do if active[id]~=name then changed[id]=nil end end
 end
end
