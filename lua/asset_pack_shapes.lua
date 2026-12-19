-- Asset pack collision (docs/ASSET_PACKS.md, T3BackEndServer#857). Shared byte for byte by the host
-- (host/lua/asset_pack_shapes.lua) and the client (T3FrontEndClient lua/asset_pack_shapes.lua);
-- shared-contracts.json pins this copy.
--
-- FIX(asset-pack-generator-collision) #857
-- Depends on: asset_pack_contract.runtime_rows writing each role's source_scale, pivot and shapes, and the
-- Map Tool writing each pack-backed placement's source_transform in objectives.lua.
--
-- A role row (asset_pack_contract.runtime_rows) holds the source game's collision in source units, mesh
-- space: each shape's centre, rotation (pitch, yaw, roll in degrees) and size, the class's own draw scale
-- (source_scale) and where its mesh sits on the actor (pivot, actor space, source units). A placement's
-- source_transform is the source actor's own position (cm), rotation (quaternion) and draw scale. The host
-- and every client turn the same rows into the same world shapes here, so movement prediction agrees.
local MAX_SHAPES=64
local LIMIT=2000000
local KINDS={box=true,sphere=true,capsule=true}
local DEGREES=math.pi/180

local function finite(value,limit)
 return type(value)=='number' and value==value and value>-(limit or LIMIT) and value<(limit or LIMIT)
end

local function vector(value,limit)
 return type(value)=='table' and #value==3 and finite(value[1],limit) and finite(value[2],limit)
        and finite(value[3],limit)
end

-- Unreal's own FRotator to FQuat (pitch, yaw, roll in degrees).
local function rotator_quat(r)
 local half=DEGREES*.5
 local sp,cp=math.sin(r[1]*half),math.cos(r[1]*half)
 local sy,cy=math.sin(r[2]*half),math.cos(r[2]*half)
 local sr,cr=math.sin(r[3]*half),math.cos(r[3]*half)
 return {X=cr*sp*sy-sr*cp*cy,Y=-cr*sp*cy-sr*cp*sy,Z=cr*cp*sy-sr*sp*cy,W=cr*cp*cy+sr*sp*sy}
end

-- a*b: rotate by b, then by a (Unreal's FQuat operator*).
local function quat_mul(a,b)
 return {X=a.W*b.X+a.X*b.W+a.Y*b.Z-a.Z*b.Y,Y=a.W*b.Y-a.X*b.Z+a.Y*b.W+a.Z*b.X,
         Z=a.W*b.Z+a.X*b.Y-a.Y*b.X+a.Z*b.W,W=a.W*b.W-a.X*b.X-a.Y*b.Y-a.Z*b.Z}
end

local function rotate(q,v)
 local tx=2*(q.Y*v[3]-q.Z*v[2])
 local ty=2*(q.Z*v[1]-q.X*v[3])
 local tz=2*(q.X*v[2]-q.Y*v[1])
 return {v[1]+q.W*tx+(q.Y*tz-q.Z*ty),v[2]+q.W*ty+(q.Z*tx-q.X*tz),v[3]+q.W*tz+(q.X*ty-q.Y*tx)}
end

-- The source actor's transform from a placement, or nil and the reason.
local function source_transform(value)
 if type(value)~='table' then return nil,'source_transform' end
 local p,q,s=value.position_cm,value.rotation_xyzw,value.scale
 if not vector(p) or type(q)~='table' or #q~=4 then return nil,'source_transform' end
 for i=1,4 do if not finite(q[i],2) then return nil,'source_transform' end end
 local length=math.sqrt(q[1]^2+q[2]^2+q[3]^2+q[4]^2)
 if math.abs(length-1)>1e-3 then return nil,'source_transform_rotation' end
 local scale=1
 if s~=nil then
  -- Shapes keep their source proportions; a non-uniform source draw scale would shear them.
  if not vector(s,1000) or s[1]<=0 or math.abs(s[1]-s[2])>1e-6 or math.abs(s[2]-s[3])>1e-6 then
   return nil,'source_transform_scale'
  end
  scale=s[1]
 end
 return {position=p,rotation={X=q[1]/length,Y=q[2]/length,Z=q[3]/length,W=q[4]/length},scale=scale}
end

-- World shapes (cm, Unreal axes) for one role at one placement, or nil and the reason. Each shape is
-- {kind, location={X,Y,Z}, rotation={X,Y,Z,W}} and extent={X,Y,Z} (box), radius (sphere, capsule) and
-- half_height (capsule; Unreal's half height includes the caps, as UE3's sphyl length plus radius).
local function world_shapes(role,placement,cm_per_unit)
 if type(role)~='table' or not finite(cm_per_unit) or cm_per_unit<=0 then return nil,'role' end
 if not finite(role.source_scale) or role.source_scale<=0 or not vector(role.pivot) then return nil,'role' end
 if type(role.shapes)~='table' or #role.shapes<1 or #role.shapes>MAX_SHAPES then return nil,'shapes' end
 local frame,reason=source_transform(placement)
 if not frame then return nil,reason end
 local size=frame.scale*cm_per_unit         -- source units in actor space -> world cm
 local mesh=role.source_scale*size          -- source units in mesh space -> world cm
 local result={}
 for index,shape in ipairs(role.shapes) do
  if type(shape)~='table' or not KINDS[shape.kind] or not vector(shape.centre) or not vector(shape.rotation,361) then
   return nil,'shape_'..index
  end
  local actor_space={role.pivot[1]*size+shape.centre[1]*mesh,role.pivot[2]*size+shape.centre[2]*mesh,
                     role.pivot[3]*size+shape.centre[3]*mesh}
  local offset=rotate(frame.rotation,actor_space)
  local row={kind=shape.kind,
             location={X=frame.position[1]+offset[1],Y=frame.position[2]+offset[2],Z=frame.position[3]+offset[3]},
             rotation=quat_mul(frame.rotation,rotator_quat(shape.rotation))}
  if shape.kind=='box' then
   local e=shape.half_extent
   if not vector(e) or e[1]<=0 or e[2]<=0 or e[3]<=0 then return nil,'shape_'..index end
   row.extent={X=e[1]*mesh,Y=e[2]*mesh,Z=e[3]*mesh}
  else
   if not finite(shape.radius) or shape.radius<=0 then return nil,'shape_'..index end
   row.radius=shape.radius*mesh
   if shape.kind=='capsule' then
    if not finite(shape.half_height) or shape.half_height<shape.radius then return nil,'shape_'..index end
    row.half_height=shape.half_height*mesh
   end
  end
  result[#result+1]=row
 end
 return result,nil
end

-- A base-kit placement's role (objective_layouts.lua) and the pack role it stands for (ASSET_PACKS.md).
local LAYOUT_ROLES={generator='generator',radar='sensor',turret='base_turret'}

-- The world shapes for one base-kit placement, or nil and why it stays retail. rows is the map's
-- asset_pack_gameplay (asset_pack_contract.runtime_rows); a role the packs leave out stays fully retail.
--
-- FIX(asset-pack-anchor-drift) #857
-- Depends on: the Map Tool writing anchor_position_cm and source_transform for the same TA actor, and
-- network.lua passing the layout's anchor_position_cm here.
-- anchor is the retail actor's authored anchor (anchor_position_cm). The shapes hang on the retail actor,
-- which takes the damage and the interact point, so a pack placement whose anchor sits more than
-- ANCHOR_TOLERANCE_CM from its source_transform is refused (anchor_drift): collision and damage would part.
local ANCHOR_TOLERANCE_CM=1  -- cm; Blueshift TA generators drift 0 (float rounding <0.01), 1 TA unit = 1.92 cm
local function anchor_drift(anchor,placement)
 if not vector(anchor) or type(placement)~='table' or not vector(placement.position_cm) then return nil end
 local p=placement.position_cm
 return math.sqrt((anchor[1]-p[1])^2+(anchor[2]-p[2])^2+(anchor[3]-p[3])^2)
end

local function placement_shapes(rows,layout_role,placement,anchor)
 if type(rows)~='table' or type(rows.roles)~='table' then return nil,'no_asset_packs' end
 local role=LAYOUT_ROLES[layout_role]
 local row=role and rows.roles[role]
 if not row then return nil,'retail_role' end
 local shapes,why=world_shapes(row,placement,rows.cm_per_unit)
 if not shapes then return nil,why end
 local drift=anchor_drift(anchor,placement)
 if drift==nil or drift>ANCHOR_TOLERANCE_CM then return nil,'anchor_drift' end
 return shapes,nil
end

-- FIX(asset-pack-needs-placements) #857
-- Depends on: network.lua and the client passing every base-kit placement's layout role.
-- How many of a map's placements the packs back, or nil and why. roles lists each placement's layout role
-- (generator, radar, turret). A map that names packs but places nothing they carry is refused
-- (no_pack_placements): host and client both refuse it, so it never reaches a match half configured.
local function pack_placements(rows,roles)
 if type(rows)~='table' or type(rows.roles)~='table' then return nil,'no_asset_packs' end
 if type(roles)~='table' then return nil,'no_pack_placements' end
 local count=0
 for _,layout_role in ipairs(roles) do
  local role=LAYOUT_ROLES[layout_role]
  if role and rows.roles[role] then count=count+1 end
 end
 if count==0 then return nil,'no_pack_placements' end
 return count,nil
end

-- Put the pack's shapes on a spawned retail actor (host) or its replicated copy (client).
-- ue = {valid, report, load_class(path)}. The new shape components take the object type, per-channel
-- responses and collision mode of the retail component that blocks the Pawn (the mesh), so pawns,
-- projectiles and traces meet them as they met the retail mesh, and hits still land on the retail actor,
-- which keeps damage, health, power and team. Each shape also gets a copy with the settings of the retail
-- weapon hit box (a part that ignores the Pawn and blocks weapon channels), so the host's hit validation finds
-- the shape as it found the hit box. Then the retail blocking components stop colliding, and retail volumes
-- that overlap the Pawn keep only their overlaps. An actor with no Pawn-blocking component or no weapon hit
-- box, or a failure before that point, leaves the actor fully retail and returns nil and the reason; it never
-- leaves half of each.
local CLASSES={box='/Script/Engine.BoxComponent',sphere='/Script/Engine.SphereComponent',
               capsule='/Script/Engine.CapsuleComponent'}
local CHANNELS=32
-- Engine enums: ECollisionChannel ECC_Pawn, ECollisionResponse, ECollisionEnabled.
local ECC_PAWN=2
local RESPONSE_IGNORE,RESPONSE_OVERLAP,RESPONSE_BLOCK=0,1,2
local QUERY_ONLY,QUERY_AND_PHYSICS,QUERY_AND_PROBE=1,3,5

-- FIX(asset-pack-generator-collision) #857: native arrays are read through their remote params.
-- Depends on: UE4SS returning a UFunction's array (K2_GetComponentsByClass) as a 1-based Lua table of remote
-- params read with :get(); the first Blueshift match stopped at setup without this (Dec 19).
-- An element of a native array: the remote param's object, or the value itself when it is no remote param.
local function native_element(element)
 if type(element)=='userdata' or type(element)=='table' then
  local ok,get=pcall(function() return element.get end)
  if ok and type(get)=='function' then return element:get() end
 end
 return element
end

local function apply(ue,actor,shapes)
 if not ue.valid(actor) or type(shapes)~='table' or #shapes<1 then return nil,'actor' end
 local primitive=ue.load_class('/Script/Engine.PrimitiveComponent')
 local retail={}
 -- UE4SS returns a UFunction's array as a 1-based Lua table of remote params: each element is read with
 -- element:get(), as network.lua's component enumeration does. Calling a component method on the param
 -- itself stopped the first Blueshift match ("attempt to call a nil value (method 'IsValid')", Dec 19).
 local found=actor:K2_GetComponentsByClass(primitive)
 for i=1,#found do
  local component=native_element(found[i])
  if ue.valid(component) and component:GetCollisionEnabled()~=0 then retail[#retail+1]=component end
 end
 if #retail==0 then return nil,'retail_collision' end
 -- FIX(asset-pack-pawn-blocker) #857: the shapes copy the retail component that stops players.
 -- Depends on: the retail actor's Pawn-blocking geometry being a query-enabled component that Blocks ECC_Pawn
 -- (BP_Objective_Generator_C's ActorMesh, QueryAndPhysics), listed after trigger boxes that ignore Pawn
 -- (BoxCollision, the retail weapon hit box). The second Blueshift match (Dec 19) copied BoxCollision, the first
 -- colliding component: QueryOnly, Pawn ignored, so players and shots went through the TA boxes.
 local template=nil
 for _,component in ipairs(retail) do
  local mode=component:GetCollisionEnabled()
  if (mode==QUERY_ONLY or mode==QUERY_AND_PHYSICS or mode==QUERY_AND_PROBE)
     and component:GetCollisionResponseToChannel(ECC_PAWN)==RESPONSE_BLOCK then
   if template==nil or (mode==QUERY_AND_PHYSICS and template:GetCollisionEnabled()~=QUERY_AND_PHYSICS) then
    template=component
   end
  end
 end
 if not template then return nil,'retail_pawn_blocker' end
 -- FIX(asset-pack-weapon-receiver) #857: each shape also gets a copy of the retail weapon hit box.
 -- Depends on: the retail actor's weapon hit box being a query-enabled component that ignores ECC_Pawn and Blocks
 -- weapon channels (BP_Objective_Generator_C's BoxCollision: QueryOnly, object 16), and the host's hit validation
 -- accepting a predicted hit only when its own trace finds such a component. In the third Blueshift match (Dec 19)
 -- every Sparrow hit on the TA boxes (object 0, copied from the mesh) was rejected: "traced against nothing",
 -- BadTraceChannel. Projectiles (Spinfusor, mortar) still did damage through their own explosion.
 local receiver=nil
 for _,component in ipairs(retail) do
  local mode=component:GetCollisionEnabled()
  if receiver==nil and component~=template and (mode==QUERY_ONLY or mode==QUERY_AND_PHYSICS or mode==QUERY_AND_PROBE)
     and component:GetCollisionResponseToChannel(ECC_PAWN)==RESPONSE_IGNORE then
   for channel=0,CHANNELS-1 do
    if component:GetCollisionResponseToChannel(channel)==RESPONSE_BLOCK then receiver=component;break end
   end
  end
 end
 -- Without a weapon hit box the host would reject every hitscan hit on the shapes: stay fully retail.
 if not receiver then return nil,'retail_weapon_receiver' end
 local function profile(source)
  local responses={}
  for channel=0,CHANNELS-1 do responses[channel]=source:GetCollisionResponseToChannel(channel) end
  return {object=source:GetCollisionObjectType(),enabled=source:GetCollisionEnabled(),responses=responses}
 end
 -- The movement copy blocks players as the mesh did; the weapon copy takes hits as the hit box did.
 local profiles={profile(template),profile(receiver)}
 local object,enabled=profiles[1].object,profiles[1].enabled
 local made={}
 local function undo(reason)
  for _,component in ipairs(made) do if ue.valid(component) then component:K2_DestroyComponent(actor) end end
  return nil,reason
 end
 for index,shape in ipairs(shapes) do
  local class=ue.load_class(CLASSES[shape.kind])
  if not ue.valid(class) then return undo('class_'..shape.kind) end
  for _,settings in ipairs(profiles) do
   local component=actor:AddComponentByClass(class,true,{Rotation={X=0,Y=0,Z=0,W=1},
                                             Translation={X=0,Y=0,Z=0},Scale3D={X=1,Y=1,Z=1}},false)
   if not ue.valid(component) then return undo('component_'..index) end
   made[#made+1]=component
   -- The shapes stay where the source actor stood: retail floor settling never moves them.
   component:SetAbsolute(true,true,true)
   component:K2_SetWorldTransform({Rotation=shape.rotation,Translation=shape.location,Scale3D={X=1,Y=1,Z=1}},
                                  false,{},true)
   if shape.kind=='box' then component:SetBoxExtent(shape.extent,true)
   elseif shape.kind=='sphere' then component:SetSphereRadius(shape.radius,true)
   else component:SetCapsuleSize(shape.radius,shape.half_height,true) end
   component:SetCollisionObjectType(settings.object)
   for channel=0,CHANNELS-1 do component:SetCollisionResponseToChannel(channel,settings.responses[channel]) end
   component:SetCollisionEnabled(settings.enabled)
  end
 end
 -- Retail blocking geometry stops colliding (the mesh and the retail weapon hit box: TA boxes only, DeadManWalking,
 -- Dec 19). A volume that overlaps the Pawn (GenerDefenderVolume) keeps its overlaps for gameplay, but loses
 -- every Block, so nothing retail stops a player or a shot before the TA boxes do.
 local off,kept=0,0
 for _,component in ipairs(retail) do
  if component~=template and component:GetCollisionResponseToChannel(ECC_PAWN)==RESPONSE_OVERLAP then
   for channel=0,CHANNELS-1 do
    if component:GetCollisionResponseToChannel(channel)==RESPONSE_BLOCK then
     component:SetCollisionResponseToChannel(channel,RESPONSE_IGNORE)
    end
   end
   kept=kept+1
  else
   component:SetCollisionEnabled(0)
   off=off+1
  end
 end
 ue.report('ASSET_PACK_COLLISION|shapes='..#made..'|retail_components='..#retail..'|retail_off='..off..
           '|volumes_kept='..kept..'|object='..tostring(object)..'|mode='..tostring(enabled)..
           '|weapon_shapes='..#shapes..'|weapon_object='..tostring(profiles[2].object))
 return made,nil
end

return {world_shapes=world_shapes,placement_shapes=placement_shapes,apply=apply,LAYOUT_ROLES=LAYOUT_ROLES,rotator_quat=rotator_quat,quat_mul=quat_mul,rotate=rotate,
        source_transform=source_transform,anchor_drift=anchor_drift,pack_placements=pack_placements,ANCHOR_TOLERANCE_CM=ANCHOR_TOLERANCE_CM,
        MAX_SHAPES=MAX_SHAPES,native_element=native_element}
