-- TA station and pad art (#258, T3BackEndServer#879). The local actor already
-- owns all movement and weapon collision. Only add a visual component here.
local folders={vehicle_station='VehicleStation',vehicle_pad='VehiclePad'}
return function(env,actor,placement)
 local rows,valid=env.rows,env.valid
 local role=placement.role
 local folder=folders[role]
 local spec=folder and rows.vehicles and rows.vehicles.scenery and rows.vehicles.scenery[role]
 local function same(a,b) return valid(a) and valid(b) and a:GetAddress()==b:GetAddress() end
 -- FIX(vehicle-pad-fleet) #258, #785
 -- Depends on: the shared fleet projection validating both pack roots and contiguous paint slots.
 local pad=spec and spec.pack=='T2-BASE' and rows.vehicles.pack=='T2-VEH'
 local root=pad and '/Game/Community/AssetPacks/T2/BASE/' or '/Game/Community/AssetPacks/TA/BASE/'
 local function load(package,kind)
  assert(package:match('^'..root..folder..'/[%w_]+$'),'foreign_scenery_asset')
  local path=package..'.'..package:match('([^/]+)$')
  local obj=StaticFindObject(path)
  if not valid(obj) then obj=env.load(path) end
  assert(valid(obj) and obj:GetFullName()==kind..' '..path,'missing_scenery_asset='..path)
  return obj
 end
 local component
 local ok,why=pcall(function()
  assert(spec,'no_vehicle_scenery')
  assert(valid(actor) and actor.bReplicates==false and actor:GetClass():GetFullName()=='Class /Script/Engine.Actor',
         'local_pack_actor_required')
  local frame=assert(env.shapes.source_transform(placement.source_transform))
  local pivot=rows.roles[role].pivot
  -- world_shapes applies placement scale to both offsets and mesh, but the
  -- class draw scale only to the mesh. The pivot is already in actor space.
  local unit=frame.scale*rows.cm_per_unit
  local scale=frame.scale*spec.scale
  local delta=env.shapes.rotate(frame.rotation,{pivot[1]*unit,pivot[2]*unit,pivot[3]*unit})
  local pos=frame.position
  local transform={Rotation=frame.rotation,Scale3D={X=scale,Y=scale,Z=scale},
   Translation={X=pos[1]+delta[1],Y=pos[2]+delta[2],Z=pos[3]+delta[3]}}
  local class=StaticFindObject('/Script/Engine.SkeletalMeshComponent')
  assert(valid(class) and class:GetFullName()=='Class /Script/Engine.SkeletalMeshComponent','scenery_class')
  local mesh=load(spec.mesh,'SkeletalMesh')
  assert(#spec.paints==2 or (pad and #spec.paints>0 and #spec.paints<=256),'scenery_material_count')
  local materials={}
  for i,name in ipairs(spec.paints) do materials[i]=load(name,'MaterialInstanceConstant') end
  component=actor:AddComponentByClass(class,true,transform,false)
  assert(valid(component),'scenery_component')
  component:SetVisibility(false,false)
  component:SetCollisionEnabled(0)
  component:SetAbsolute(true,true,true)
  -- FIX(asset-pack-skeletal-ref-pose) #633
  -- Depends on: client.lua keeping its delayed pose check for vehicle-only scenery.
  -- The same pose guard as ordinary pack models (#633). client.lua checks
  -- every bone before revealing this component, while it ticks hidden.
  -- Retail has no SetForceRefPose; bind with a pose reset as client.lua does. Pose readback remains mandatory.
  component.VisibilityBasedAnimTickOption=0
  pcall(function() component.bForceRefpose=true end)
  component:SetSkinnedAssetAndUpdate(mesh,true)
  assert(same(mesh,component:GetSkeletalMeshAsset()),'scenery_mesh')
  for i,mat in ipairs(materials) do
   component:SetMaterial(i-1,mat)
   assert(same(mat,component:GetMaterial(i-1)),'scenery_material')
  end
  component:K2_SetWorldTransform(transform,false,{},true)
  assert(component:GetCollisionEnabled()==0,'scenery_collision')
 end)
 local identity='|id='..tostring(placement.id)..'|role='..role
 if not ok then
  if valid(component) then component:K2_DestroyComponent(actor) end
  local reason=tostring(why):sub(1,160)
  env.report('VEHICLE_SCENERY_ERROR'..identity..'|reason='..reason)
  return nil,reason
 end
 env.report('VEHICLE_SCENERY'..identity)
 return component
end
