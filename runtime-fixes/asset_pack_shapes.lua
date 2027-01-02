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
local KINDS={box=true,sphere=true,capsule=true,cylinder=true,convex=true}
local MAX_CONVEX_VERTICES=256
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

-- FIX(asset-pack-convex-runtime) #1030: whether 4 or more points enclose a volume, so the engine can build their hull:
-- the same test as asset_pack_contract.hull_solid (farthest from the first point, from that line, from that plane;
-- the tetrahedron's volume above a millionth of the set's size cubed).
-- Depends on: asset_pack_contract.hull_solid staying the same test, so host, Starter and the contract agree.
local function hull_solid(points)
 if type(points)~='table' or #points<4 or #points>MAX_CONVEX_VERTICES then return false end
 for _,point in ipairs(points) do if not vector(point) then return false end end
 local function sub(a,b) return {a[1]-b[1],a[2]-b[2],a[3]-b[3]} end
 local function cross(a,b) return {a[2]*b[3]-a[3]*b[2],a[3]*b[1]-a[1]*b[3],a[1]*b[2]-a[2]*b[1]} end
 local function dot(a,b) return a[1]*b[1]+a[2]*b[2]+a[3]*b[3] end
 local function farthest(score)
  local best,value=nil,-1
  for _,point in ipairs(points) do local s=score(point);if s>value then best,value=point,s end end
  return best
 end
 local first=points[1]
 local far=farthest(function(point) local d=sub(point,first);return dot(d,d) end)
 local size=math.sqrt(dot(sub(far,first),sub(far,first)))
 if size<=0 then return false end
 local axis=sub(far,first)
 local third=farthest(function(point) local c=cross(axis,sub(point,first));return dot(c,c) end)
 local normal=cross(axis,sub(third,first))
 local fourth=farthest(function(point) return math.abs(dot(normal,sub(point,first))) end)
 return math.abs(dot(normal,sub(fourth,first)))/6>1e-6*size^3
end

local function rotate(q,v)
 local tx=2*(q.Y*v[3]-q.Z*v[2])
 local ty=2*(q.Z*v[1]-q.X*v[3])
 local tz=2*(q.X*v[2]-q.Y*v[1])
 return {v[1]+q.W*tx+(q.Y*tz-q.Z*ty),v[2]+q.W*ty+(q.Z*tx-q.X*tz),v[3]+q.W*tz+(q.X*ty-q.Y*tx)}
end

-- FIX(vehicle-rider-lean) T3BackEndServer#1654: a drawn vehicle part's tilt from level on its hull. part is the part's
-- world rotation P, offset the model's fixed turn on the hull's capsule O (as it is hung there), hull the capsule's
-- world rotation H. P = H*T*O, so the tilt is T = H^-1*P*O^-1 in the capsule's own frame and H*T*H^-1 = P*O^-1*H^-1 in
-- the world. Never P's Euler yaw taken out: once pitch and roll combine, it is not H plus O. Returns the world turn
-- and T's own pitch, yaw and roll in degrees (T has no singularity short of 90 degrees of pitch).
-- Depends on: rotator_quat and quat_mul above (Unreal's conventions); vehicle_model.lua offset() being what
-- spawnVisual() hangs the model with.
local function tilt_of(part,offset,hull)
 local function inverse(q) return {X=-q.X,Y=-q.Y,Z=-q.Z,W=q.W} end
 local h=rotator_quat({hull.Pitch,hull.Yaw,hull.Roll})
 local own=quat_mul(quat_mul(inverse(h),rotator_quat({part.Pitch,part.Yaw,part.Roll})),
                    inverse(rotator_quat({offset.Pitch,offset.Yaw,offset.Roll})))
 local x,y,z,w=own.X,own.Y,own.Z,own.W
 return quat_mul(quat_mul(h,own),inverse(h)),
        {pitch=math.deg(math.asin(math.max(-1,math.min(1,2*(z*x-w*y))))),
         yaw=math.deg(math.atan(2*(w*z+x*y),1-2*(y*y+z*z))),roll=math.deg(math.atan(-2*(w*x+y*z),1-2*(x*x+y*y)))}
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
-- half_height (capsule; Unreal's half height includes the caps, as UE3's sphyl length plus radius; cylinder: centre
-- to each flat end, as UE3's CylinderComponent CollisionHeight). asset_pack_contract builds a cylinder only for
-- the roles it names (CYLINDER_ROLES).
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
  if type(shape)~='table' or not KINDS[shape.kind] then return nil,'shape_'..index end
  -- asset-pack-convex-runtime: a hull's vertices are already in mesh space; the component stands at the placement
  -- and its points are in the component's own space, in cm, with the pivot applied.
  if shape.kind=='convex' then
   if not hull_solid(shape.vertices) then return nil,'shape_'..index end
   local points,low,high={},{X=math.huge,Y=math.huge,Z=math.huge},{X=-math.huge,Y=-math.huge,Z=-math.huge}
   for i,v in ipairs(shape.vertices) do
    local point={X=role.pivot[1]*size+v[1]*mesh,Y=role.pivot[2]*size+v[2]*mesh,Z=role.pivot[3]*size+v[3]*mesh}
    points[i]=point
    for _,axis in ipairs({'X','Y','Z'}) do
     low[axis]=math.min(low[axis],point[axis]);high[axis]=math.max(high[axis],point[axis])
    end
   end
   -- The points' bounding box in the same component space ({centre, extent}): data for code that can only handle
   -- boxes to decide on (Vehicles, #1030); it is never built as collision here. Not named extent, so no box-only
   -- caller takes a hull for a box unawares.
   local bounds={centre={},extent={}}
   for _,axis in ipairs({'X','Y','Z'}) do
    bounds.centre[axis]=(low[axis]+high[axis])/2;bounds.extent[axis]=(high[axis]-low[axis])/2
   end
   result[#result+1]={kind='convex',points=points,bounds=bounds,rotation=frame.rotation,
                      location={X=frame.position[1],Y=frame.position[2],Z=frame.position[3]}}
   goto next_shape
  end
  if not vector(shape.centre) or not vector(shape.rotation,361) then return nil,'shape_'..index end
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
   -- FIX(vehicle-board-seat-line) T3BackEndServer#1266: a vehicle box keeps its bone (the seat it belongs to), when
   -- the row names one.
   -- Depends on: asset_pack_contract.py _shape() keeping a vehicle box's bone.
   if type(shape.bone)=='string' and #shape.bone>0 and #shape.bone<=64 then row.bone=shape.bone end
  else
   if not finite(shape.radius) or shape.radius<=0 then return nil,'shape_'..index end
   row.radius=shape.radius*mesh
   if shape.kind=='capsule' then
    if not finite(shape.half_height) or shape.half_height<shape.radius then return nil,'shape_'..index end
    row.half_height=shape.half_height*mesh
   elseif shape.kind=='cylinder' then
    if not finite(shape.half_height) or shape.half_height<=0 then return nil,'shape_'..index end
    row.half_height=shape.half_height*mesh
   end
  end
  result[#result+1]=row
  ::next_shape::
 end
 if role.players==false then result.players=false end  -- asset-pack-shots-only-role: add_copies reads it
 if role.receiver=='template' then result.receiver='template' end  -- asset-pack-own-receiver: apply reads it
 return result,nil
end

-- A base-kit placement's role (objective_layouts.lua) and the pack role it stands for (ASSET_PACKS.md).
local LAYOUT_ROLES={generator='generator',radar='sensor',turret='base_turret'}

-- The world shapes for one base-kit placement, or nil and why it stays retail. rows is the map's
-- asset_pack_gameplay (asset_pack_contract.runtime_rows); a role the packs leave out stays fully retail.
--
-- FIX(asset-pack-anchor-drift) #857
-- Depends on: network.lua spawning a pack-backed actor at its source_transform and passing the actor's own position
-- here (a turret's height is its capsule's: the pre-spawn sets it), and the Starter deciding per actor (host_pose).
-- at is where the retail actor really stands. The shapes hang on it, and it takes the damage and the interact point,
-- so a pack placement whose actor stands more than ANCHOR_TOLERANCE_CM from its source_transform is refused
-- (anchor_drift): collision and damage would part. (Before #875 this read the authored anchor, which may now be the
-- T3 prop's corrected place, and never the actor's pose after the floor snap.)
local ANCHOR_TOLERANCE_CM=1  -- cm; Blueshift TA generators drift 0 (float rounding <0.01), 1 TA unit = 1.92 cm
local function anchor_drift(anchor,placement)
 if not vector(anchor) or type(placement)~='table' or not vector(placement.position_cm) then return nil end
 local p=placement.position_cm
 return math.sqrt((anchor[1]-p[1])^2+(anchor[2]-p[2])^2+(anchor[3]-p[3])^2)
end

-- FIX(asset-pack-two-poses) #875
-- Depends on: the layout keeping the T3 prop's corrected pose in anchor_position_cm (the retail pose) and the source
-- game's own in source_transform (the pack pose), and the host standing a pack-backed actor at its source and a
-- fallen-back one at its retail pose (network.lua, asset-pack-host-fallback-pose).
-- Where the host stood this placement's retail actor, from the actor's replicated place at: 'pack' (at its source:
-- the host built the pack, so this side builds it too), 'retail' (at its retail pose: the host fell back) or
-- 'unknown' (neither: treated as retail, so no pack model is ever drawn at a moved actor). When the two poses lie
-- within POSE_SPLIT_CM of each other (TA: the anchor is the source) the place can't tell, and it stays 'pack', as
-- before #875. horizontal compares across only: a turret's height is its capsule's, set by the pre-spawn.
-- Both 3 cm (Map Tool review, #875): the host stands a pack-backed actor within 1 cm of its source and replicated
-- places round to whole cm per axis (at most 0.9 cm), so 3 cm holds every pack-backed actor, while a T2 support raise
-- (22-50 cm, height only) still reads as the retail pose after a fallback.
local POSE_SPLIT_CM=3        -- the two poses closer than this can't be told apart by place
local SOURCE_MATCH_CM=3      -- an actor this close to its source stands at its source
local function host_pose(placement,anchor,at,horizontal)
 if not vector(anchor) or not vector(at) or type(placement)~='table' or not vector(placement.position_cm) then
  return nil,'pose'
 end
 local s=placement.position_cm
 local function d(a,b) return math.sqrt((a[1]-b[1])^2+(a[2]-b[2])^2+(horizontal and 0 or (a[3]-b[3])^2)) end
 if d(s,anchor)<=POSE_SPLIT_CM then return 'pack',nil end
 local source,retail=d(at,s),d(at,anchor)
 if source<=SOURCE_MATCH_CM then return 'pack',nil end
 if retail<source then return 'retail',nil end
 return 'unknown',nil
end

-- FIX(asset-pack-model-variants) #1124: a placement may name one of its role's model variants (T2's SolarPanel
-- on generator). The variant's own shapes replace the role's; scale and pivot stay the role's. No variant is the
-- role's own row, as before. A variant the pack doesn't carry, or one that can't be built, is never answered with the
-- role's shapes: the caller refuses or skips the placement. A vehicle station or pad takes no variant.
-- Depends on: asset_pack_contract.role_gameplay writing rows.roles[role].variants[id] = {shapes, players};
-- network.lua passing each layout entry's variant to placement_shapes.
local function variant_id(value)
 return type(value)=='string' and #value<=32 and value:match('^[a-z][a-z0-9_]*$')~=nil and value~='default'
end
local function variant_row(row,variant)
 if variant==nil then return row end
 if type(row)~='table' or not variant_id(variant) or type(row.variants)~='table' then return nil end
 local own=row.variants[variant]
 if type(own)~='table' then return nil end
 local result={}
 for key,value in pairs(row) do if key~='variants' and key~='players' then result[key]=value end end
 result.shapes=own.shapes
 result.players=own.players
 return result
end

local function placement_shapes(rows,layout_role,placement,at,variant)
 if type(rows)~='table' or type(rows.roles)~='table' then return nil,'no_asset_packs' end
 local role=LAYOUT_ROLES[layout_role]
 local row=role and rows.roles[role]
 if not row then return nil,'retail_role' end
 row=variant_row(row,variant)
 if not row then return nil,'variant_missing' end
 local shapes,why=world_shapes(row,placement,rows.cm_per_unit)
 if not shapes then return nil,why end
 local drift=anchor_drift(at,placement)
 if drift==nil or drift>ANCHOR_TOLERANCE_CM then return nil,'anchor_drift' end
 return shapes,nil
end

-- FIX(asset-pack-needs-placements) #857
-- Depends on: network.lua and the client passing every base-kit placement's layout role.
-- How many of a map's placements the packs back, or nil and why. roles lists each placement's layout role
-- (generator, radar, turret). A map that names packs but places nothing they carry is refused
-- (no_pack_placements): host and client both refuse it, so it never reaches a match half configured.
local function pack_placements(rows,roles,actors)
 if type(rows)~='table' or type(rows.roles)~='table' then return nil,'no_asset_packs' end
 if type(roles)~='table' then return nil,'no_pack_placements' end
 local count=0
 for _,layout_role in ipairs(roles) do
  local role=LAYOUT_ROLES[layout_role]
  if role and rows.roles[role] then count=count+1 end
 end
 -- Plain pack actors (vehicle station and pad, #865) count too: pack_actors has already checked each one.
 if type(actors)=='table' then count=count+#actors end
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
               capsule='/Script/Engine.CapsuleComponent',cylinder='/Script/Engine.StaticMeshComponent',
               convex='/Script/ProceduralMeshComponent.ProceduralMeshComponent'}
-- FIX(asset-pack-turret-cylinder) #872: UE5 has no cylinder primitive, so a cylinder is the engine's own cylinder
-- mesh, scaled to the shape and never drawn: its one simple convex element is the collision.
-- Depends on: retail TRIBES 3 shipping /Engine/BasicShapes/Cylinder with one convex element, centred, 100 cm across
-- and 100 cm tall (P1 match, Dec 20, host and client), and the default trace flag (simple collision for queries).
local CYLINDER_MESH='/Engine/BasicShapes/Cylinder.Cylinder'
local CYLINDER_HALF_CM=50
local CHANNELS=32
-- Engine enums: ECollisionChannel ECC_Pawn, ECollisionResponse, ECollisionEnabled.
local ECC_PAWN=2
-- The channel TRIBES 3's explosions query (host network.lua turretExplosionCapsuleFactory, BASE_TURRET_EXPLOSION_CAPSULE).
local ECC_EXPLOSION=15
local RESPONSE_IGNORE,RESPONSE_OVERLAP,RESPONSE_BLOCK=0,1,2
local STATIONARY=1  -- EComponentMobility::Stationary
local QUERY_ONLY,QUERY_AND_PHYSICS,QUERY_AND_PROBE=1,3,5
-- ECollisionChannel object types: a part of type WorldStatic is never found by the blast (asset-pack-findable-receiver).
local ECC_WORLD_STATIC,ECC_WORLD_DYNAMIC=0,1
-- A retail part that takes splash in place of the root is a primitive shape (sphere, box or capsule), as every
-- measured receiver was; never a part with no shape, such as the turret's OutlineComponent.
local SHAPE_CLASS='/Script/Engine.ShapeComponent'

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

-- FIX(asset-pack-root-identity) #945: two UE4SS objects are the same native object when their address and full name
-- match. Depends on: UE4SS giving each call that returns a UObject its own Lua wrapper, so == between the root from
-- K2_GetRootComponent and the same component from K2_GetComponentsByClass is false (every turret logged floor_kept=0
-- on the test server, host and client, Dec 21); network.lua's same() compares the same way.
local function same_object(a,b)
 local ok,match=pcall(function()
  return a:GetAddress()==b:GetAddress() and a:GetFullName()==b:GetFullName()
 end)
 return ok and match==true
end

-- Two components per shape on actor: the first profile's (movement) and the second's (weapon). Each stays where
-- the source actor stood (absolute). Any failure destroys what it added and returns nil and the reason.
local function add_copies(ue,actor,shapes,profiles)
 local made={}
 -- FIX(asset-pack-shots-only-role) #872: a role that blocks shots but not players in TA (the vehicle pad) gets only
 -- the weapon copy (the last profile), so players walk over it as in TA and stand on the map's own pad base.
 -- Depends on: world_shapes copying the row's players=false onto its result; profiles ending with the weapon copy.
 if shapes.players==false then profiles={profiles[#profiles]} end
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
   local scale={X=1,Y=1,Z=1}
   if shape.kind=='cylinder' then
    local cylinder=ue.load_class(CYLINDER_MESH)
    if not ue.valid(cylinder) then return undo('cylinder_mesh') end
    -- Collision only: hidden before it is given its mesh, so it is never drawn for a frame.
    component:SetVisibility(false,false)
    component:SetHiddenInGame(true,false)
    component:SetCastShadow(false)
    if component:SetStaticMesh(cylinder)==false then return undo('cylinder_mesh_'..index) end
    scale={X=shape.radius/CYLINDER_HALF_CM,Y=shape.radius/CYLINDER_HALF_CM,Z=shape.half_height/CYLINDER_HALF_CM}
   end
   if shape.kind=='convex' then
    -- asset-pack-convex-runtime: collision only, hidden before it has any collision; no mesh section, so nothing is
    -- drawn. Simple collision answers queries (ComplexAsSimple off), and the hull is cooked now, not a frame later.
    -- FIX(asset-pack-convex-built) #1030: the hull is read back from the component's body (one convex element); a
    -- call that throws, a point list that doesn't reach the engine, or a cook that builds nothing undoes every copy,
    -- so the actor stays fully retail rather than having nothing to block players or shots (review, Dec 25).
    -- Depends on: ProceduralMeshComponent keeping its body in ProcMeshBodySetup, with AggGeom.ConvexElems one per
    -- AddCollisionConvexMesh; the native check on #1030 reading the same count.
    local ok,elements=pcall(function()
     component:SetVisibility(false,false)
     component:SetHiddenInGame(true,false)
     component:SetCastShadow(false)
     component.bUseComplexAsSimpleCollision=false
     component.bUseAsyncCooking=false
     component:ClearCollisionConvexMeshes()
     component:AddCollisionConvexMesh(shape.points)
     return component.ProcMeshBodySetup.AggGeom.ConvexElems:GetArrayNum()
    end)
    if not ok or elements~=1 then return undo('convex_'..index) end
   end
   component:K2_SetWorldTransform({Rotation=shape.rotation,Translation=shape.location,Scale3D=scale},
                                  false,{},true)
   if shape.kind=='box' then component:SetBoxExtent(shape.extent,true)
   elseif shape.kind=='sphere' then component:SetSphereRadius(shape.radius,true)
   elseif shape.kind=='capsule' then component:SetCapsuleSize(shape.radius,shape.half_height,true) end
   -- FIX(asset-pack-fixed-base) #1105: a placed copy never moves, so it is never a moving base. A player standing on
   -- a movable part had every move and correction sent relative to it, and neither side can name a part added
   -- at run time: the Starter refused the host's corrections and the host dropped the player's moves (GS01,
   -- Dec 24, on the vehicle station). Collision, shots and damage are untouched.
   -- Depends on: the engine sending positions relative to a base only while it is Movable (Stationary is not);
   -- nothing moving a copy after this (SetAbsolute above, placed where the source actor stood).
   component:SetMobility(STATIONARY)
   component:SetCollisionObjectType(settings.object)
   for channel=0,CHANNELS-1 do component:SetCollisionResponseToChannel(channel,settings.responses[channel]) end
   component:SetCollisionEnabled(settings.enabled)
  end
 end
 return made,nil
end

-- FIX(asset-pack-explosion-receiver) #945: each pack actor answers explosions with exactly one part.
-- Depends on: the radar probe (local dev kit, Katabatic, Dec 21): splash damaged the retail radar only while some
-- part Blocked ECC_EXPLOSION (none: no damage in 40 s), and one added BoxComponent (QueryOnly, object WorldStatic,
-- Block on ECC_EXPLOSION only) took every disc (7 of 7) with both retail parts ignoring it; while the TA-BASE radar,
-- whose 8 overlapping copies all Block ECC_EXPLOSION, took none (test .003 and .004). Why the copies do not count is
-- not settled (#945), so the receiver is exactly the part the probe measured. asset-pack-root-explosion: a kept root
-- capsule that Blocks ECC_EXPLOSION is the receiver instead (the turret); asset-pack-retail-root-receiver: so is the
-- actor's own retail root part when the blast can find it, then a findable retail part that Blocks ECC_EXPLOSION (the
-- radar's SphereCollision), and the box is only for an actor without one (asset-pack-findable-receiver). Plain
-- actors take no damage yet (#947).
-- One QueryOnly box around every shape (an axis-aligned box over each shape's bounding sphere) that Blocks only the
-- explosion channel, or nil and the reason.
local function explosion_box(ue,actor,shapes)
 local low,high={X=math.huge,Y=math.huge,Z=math.huge},{X=-math.huge,Y=-math.huge,Z=-math.huge}
 for _,shape in ipairs(shapes) do
  local reach
  if shape.kind=='box' then reach=math.sqrt(shape.extent.X^2+shape.extent.Y^2+shape.extent.Z^2)
  elseif shape.kind=='sphere' then reach=shape.radius
  elseif shape.kind=='convex' then
   -- The hull's points are around its component's origin, which stands at shape.location.
   reach=0
   for _,point in ipairs(shape.points) do reach=math.max(reach,math.sqrt(point.X^2+point.Y^2+point.Z^2)) end
  else reach=math.sqrt(shape.radius^2+shape.half_height^2) end
  for _,axis in ipairs({'X','Y','Z'}) do
   low[axis]=math.min(low[axis],shape.location[axis]-reach)
   high[axis]=math.max(high[axis],shape.location[axis]+reach)
  end
 end
 local class=ue.load_class(CLASSES.box)
 if not ue.valid(class) then return nil,'class_explosion_box' end
 local box=actor:AddComponentByClass(class,true,{Rotation={X=0,Y=0,Z=0,W=1},Translation={X=0,Y=0,Z=0},
                                     Scale3D={X=1,Y=1,Z=1}},false)
 if not ue.valid(box) then return nil,'component_explosion_box' end
 box:SetAbsolute(true,true,true)
 box:K2_SetWorldTransform({Rotation={X=0,Y=0,Z=0,W=1},Translation={X=(low.X+high.X)/2,Y=(low.Y+high.Y)/2,
                           Z=(low.Z+high.Z)/2},Scale3D={X=1,Y=1,Z=1}},false,{},true)
 box:SetBoxExtent({X=(high.X-low.X)/2,Y=(high.Y-low.Y)/2,Z=(high.Z-low.Z)/2},true)
 -- asset-pack-findable-receiver: WorldDynamic, so the blast finds it.
 box:SetCollisionObjectType(ECC_WORLD_DYNAMIC)
 for channel=0,CHANNELS-1 do
  box:SetCollisionResponseToChannel(channel,channel==ECC_EXPLOSION and RESPONSE_BLOCK or RESPONSE_IGNORE)
 end
 box:SetCollisionEnabled(QUERY_ONLY)
 return box,nil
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
 -- accepting a predicted hit only when its own trace finds such a component; and the movement copy keeping the mesh's
-- Block on channel 1 (WorldDynamic: the disc's physical projectile) and channel 23 (the fusion mortar). In the third Blueshift match (Dec 19)
 -- every Sparrow hit on the TA boxes (object 0, copied from the mesh) was rejected: "traced against nothing",
 -- BadTraceChannel. Projectiles (Spinfusor, mortar) still did damage through their own explosion.
 local function hit_box(component)
  if component==template or component:GetCollisionResponseToChannel(ECC_PAWN)~=RESPONSE_IGNORE then return false end
  for channel=0,CHANNELS-1 do
   if component:GetCollisionResponseToChannel(channel)==RESPONSE_BLOCK then return true end
  end
  return false
 end
 local receiver=nil
 for _,component in ipairs(retail) do
  local mode=component:GetCollisionEnabled()
  if receiver==nil and (mode==QUERY_ONLY or mode==QUERY_AND_PHYSICS or mode==QUERY_AND_PROBE) and hit_box(component) then
   receiver=component
  end
 end
 -- FIX(asset-pack-turret-receiver) #903: a hit box the game has not switched on yet is still the weapon hit box.
 -- Depends on: the retail base turret's hit box being CharacterMesh0 (object 16, profile CharacterMesh, Pawn
 -- ignored, the generator BoxCollision's responses): QueryOnly 15 s into the P1 match (Dec 20), but its collision
 -- still off when the host places the turret right after its pre-spawn (Blueshift on the test server, Dec 21; Arx
 -- Novena on the test server, Dec 15). A component with collision off and object WorldStatic (0) is the
 -- NoCollision preset, never a hit box. The weapon copy is QueryOnly, as the retail hit box is once switched on.
 local waiting=false
 if receiver==nil then
  for i=1,#found do
   local component=native_element(found[i])
   if ue.valid(component) and component:GetCollisionEnabled()==0 and component:GetCollisionObjectType()~=0
      and hit_box(component) then
    receiver=component;waiting=true;break
   end
  end
 end
 -- FIX(asset-pack-own-receiver) #877: a role whose retail actor has no weapon hit box (the radar sensor) takes shots
 -- on its movement copy, as its retail mesh does: one copy per shape. A hit box, when there is one, still wins.
 -- Depends on: asset_pack_contract.OWN_RECEIVER_ROLES (measured radar, Dec 21) and world_shapes copying the row's
 -- receiver='template' onto its result; the off pass below switching off every retail part that blocks the Pawn
 -- (the radar's hidden 192 cm SphereCollision with its ActorMesh).
 local own=false
 if receiver==nil and shapes.receiver=='template' then receiver,own=template,true end
 -- Without a weapon hit box the host would reject every hitscan hit on the shapes: stay fully retail.
 if not receiver then return nil,'retail_weapon_receiver' end
 local function profile(source)
  local responses={}
  for channel=0,CHANNELS-1 do responses[channel]=source:GetCollisionResponseToChannel(channel) end
  return {object=source:GetCollisionObjectType(),enabled=source:GetCollisionEnabled(),responses=responses}
 end
 -- The movement copy blocks players as the mesh did; the weapon copy takes hits as the hit box did.
 local profiles={profile(template),profile(receiver)}
 if waiting then profiles[2].enabled=QUERY_ONLY end
 if own then profiles={profiles[1]} end
 local object,enabled=profiles[1].object,profiles[1].enabled
 local root=nil
 pcall(function() root=actor:K2_GetRootComponent() end)
 local capsuleClass=ue.load_class(CLASSES.capsule)
 local function movement_root(component)
  local found=false
  if root~=nil and ue.valid(capsuleClass) then
   pcall(function() found=same_object(component,root) and component:IsA(capsuleClass) end)
  end
  return found
 end
 -- FIX(asset-pack-retail-root-receiver) #945: the actor's own retail root part answers explosions when it has one.
 -- Depends on: asset-pack-explosion-receiver and asset-pack-root-identity; and every splash that worked having a
 -- retail part of the actor still colliding: the retail radar (probe V0, V1 and V4, its mesh and sphere on), the
 -- generator (its GenerDefenderVolume kept: test .004 and .005) and the turret (its root capsule); while the radar
 -- with every retail part off took none, whether its 8 copies (.003, .004) or one added box (.005) Blocked
 -- ECC_EXPLOSION (DeadManWalking, .005: "sensor and vehicle station do not"). The root stays QueryOnly and Blocks
 -- only ECC_EXPLOSION, so no player, shot or trace meets it: only the TA shapes block.
 -- FIX(asset-pack-findable-receiver) #945: the receiver is a part the blast can find: never one of type WorldStatic.
 -- Depends on: asset-pack-retail-root-receiver; and every splash result so far (#945): an actor took splash only
 -- while one of its enabled parts had an object type other than WorldStatic and some part Blocked ECC_EXPLOSION. The
 -- retail radar (probe V0, V1, V4: its WorldDynamic SphereCollision on), the generator (root BoxCollision, object 16,
 -- QueryOnly, ECC_EXPLOSION only: test .006) and the turret (root capsule, Pawn) did; V3 (nothing Blocked) did not;
 -- and the TA-BASE radar did not whenever its only colliding parts were WorldStatic: 8 copies (.003, .004), one box
 -- (.005) and its root ActorMesh (.006, DeadManWalking: "still can not damage it"). The blast query
 -- (ValAbilityFunctionLibrary:FindActorsInExplosion) takes UE's radial-damage parameters, whose stock search finds
 -- only non-WorldStatic objects. So the radar answers with its SphereCollision (WorldDynamic, radius 192), which
 -- took splash alone in probe V1 (9 of 9 discs): the retail size, not the TA sensor's.
 local function findable(component)
  return component:GetCollisionObjectType()~=ECC_WORLD_STATIC
 end
 local shapeClass=ue.load_class(SHAPE_CLASS)
 local function shape_part(component)
  local found=false
  if ue.valid(shapeClass) then pcall(function() found=component:IsA(shapeClass) end) end
  return found
 end
 local rootExplosion,rootPart,retailPart=false,nil,nil
 for _,component in ipairs(retail) do
  if movement_root(component) then
   if component:GetCollisionResponseToChannel(ECC_EXPLOSION)==RESPONSE_BLOCK then rootExplosion=true end
  elseif rootPart==nil and root~=nil and same_object(component,root) and findable(component) then
   rootPart=component
  end
 end
 if not rootExplosion and rootPart==nil then
  for _,component in ipairs(retail) do
   -- Neither the movement template nor the weapon hit box: those always stop colliding as before.
   if not movement_root(component) and component~=template and component~=receiver and findable(component)
      and shape_part(component) and component:GetCollisionEnabled()~=0 and component:GetCollisionResponseToChannel(ECC_EXPLOSION)==RESPONSE_BLOCK then
    retailPart=component;break
   end
  end
 end
 local explosionReceiver=rootExplosion and 'root' or (rootPart~=nil and 'retail_root')
                         or (retailPart~=nil and 'retail_part' or 'box')
 local receiverPart=rootPart or retailPart
 local made,failure=add_copies(ue,actor,shapes,profiles)
 if not made then return nil,failure end
 -- asset-pack-explosion-receiver: no copy answers explosions; the root capsule, the retail root or one box does.
 local box=nil
 if explosionReceiver=='box' then
  box,failure=explosion_box(ue,actor,shapes)
  if not box then
   for _,component in ipairs(made) do if ue.valid(component) then component:K2_DestroyComponent(actor) end end
   return nil,failure
  end
 end
 for _,component in ipairs(made) do component:SetCollisionResponseToChannel(ECC_EXPLOSION,RESPONSE_IGNORE) end
 -- Retail blocking geometry stops colliding (the mesh and the retail weapon hit box: TA boxes only, DeadManWalking,
 -- Dec 19). A volume that overlaps the Pawn (GenerDefenderVolume) keeps its overlaps for gameplay, but loses
 -- every Block, so nothing retail stops a player or a shot before the TA boxes do.
 -- FIX(asset-pack-movement-root) #872: a Character's root capsule keeps only its floor.
 -- Depends on: retail BP_Topaz_BaseTurret being a Character whose CharacterMovement moves its root CollisionCylinder
 -- (capsule radius 135, half height 135, QueryAndPhysics, object Pawn, blocks the Pawn: P1 match, Dec 20), and the
 -- host grounding turrets on that capsule (character_contact in network.lua). Turned off, the turret's movement
 -- would sweep through the floor. It keeps its WorldStatic response and ignores every other channel, so no player,
 -- shot or trace meets the retail 2.7 m capsule: only the TA shapes block. It also keeps a Block on the explosion
-- channel when it has one (asset-pack-root-explosion), so splash reaches the turret as in retail.
 local off,kept,floor=0,0,0
 for _,component in ipairs(retail) do
  if movement_root(component) then
   -- FIX(asset-pack-root-explosion) #945: the root capsule keeps the explosion block the host gave it.
   -- Depends on: asset-pack-root-identity; the host making the non-mesh turret's root capsule Block ECC_EXPLOSION
   -- before the pack shapes go on (BASE_TURRET_EXPLOSION_CAPSULE, then ASSET_PACK_COLLISION, test server Dec 21),
   -- because that capsule is where the turret takes splash damage (bUseMeshHitDetection false); and the host
   -- placing pack shapes only after its turret service is ready, so its capsule recheck never runs again.
   for channel=1,CHANNELS-1 do
    if channel~=ECC_EXPLOSION or component:GetCollisionResponseToChannel(channel)~=RESPONSE_BLOCK then
     component:SetCollisionResponseToChannel(channel,RESPONSE_IGNORE)
    end
   end
   floor=floor+1
  elseif component==receiverPart then
   -- asset-pack-retail-root-receiver, asset-pack-findable-receiver: collision stays on, for the explosion channel alone.
   for channel=0,CHANNELS-1 do
    component:SetCollisionResponseToChannel(channel,channel==ECC_EXPLOSION and RESPONSE_BLOCK or RESPONSE_IGNORE)
   end
   component:SetCollisionEnabled(QUERY_ONLY)
  elseif component~=template and component:GetCollisionResponseToChannel(ECC_PAWN)==RESPONSE_OVERLAP then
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
 -- The waiting hit box takes no hit once the game switches it on: only the TA shapes do (asset-pack-turret-receiver).
 if waiting then
  for channel=0,CHANNELS-1 do
   if receiver:GetCollisionResponseToChannel(channel)==RESPONSE_BLOCK then
    receiver:SetCollisionResponseToChannel(channel,RESPONSE_IGNORE)
   end
  end
 end
 ue.report('ASSET_PACK_COLLISION|shapes='..#made..'|retail_components='..#retail..'|retail_off='..off..
           '|volumes_kept='..kept..'|floor_kept='..floor..'|object='..tostring(object)..'|mode='..tostring(enabled)..
           '|weapon_shapes='..#shapes..'|weapon_object='..tostring(profiles[#profiles].object)..
           '|weapon_waiting='..(waiting and 1 or 0)..'|explosion_receiver='..explosionReceiver)
 return made,nil
end

-- FIX(deployed-sentry-pack) #880: a live player-deployed turret has no base-layout slot. Build its
-- collision once on each side. Never hide the original model when collision preparation fails (#903).
-- Depends on: the same sentry row on both sides, character root ownership, apply's retail fallback and
-- the turret's replicated yaw being *aim*, not a stable spawn angle. Use the same unturned rest frame
-- for late observers, then drive the checked model from live aim just like the pre-placed turret.
local SENTRY='BlueprintGeneratedClass /Game/AI/BotPawns/BP_Turret_Deployable.BP_Turret_Deployable_C'
local function deployed_sentries(ue,rows,world,state,show)
 local role=rows and rows.roles and rows.roles.sentry_turret
 if not role or not ue.valid(world) then return end
 local now=os.clock()
 if state.next and now<state.next and now>=state.next-.25 then return end
 state.next=now+.25
 local seen=state.seen or {}
 state.seen=seen
 for key,actor in pairs(seen) do
  if not ue.valid(actor) then seen[key]=nil end
 end
 local function team_of(actor)
  local team=actor:GetTeamId()
  if team~=1 and team~=2 and ue.valid(actor.PlayerState) then team=actor.PlayerState.r_TeamId end
  if team==1 or team==2 then return team end
 end
 local function current(actor,root,team)
  return ue.valid(actor) and (not team or (actor:GetHealth()>0 and team_of(actor)==team))
     and same_object(actor:GetWorld(),world) and actor:GetClass():GetFullName()==SENTRY
     and ue.valid(root) and same_object(actor:K2_GetRootComponent(),root) and same_object(root:GetOwner(),actor)
     and (not ue.host or actor:HasAuthority())
 end
 local function build(actor)
  if not ue.valid(actor) then return end
  local key=tostring(actor:GetAddress())..'|'..actor:GetFullName()
  if seen[key] then return end
  local root=actor:K2_GetRootComponent()
  if not current(actor,root) or actor:GetHealth()<=0 then return end
  local team=team_of(actor)
  if not team then return end
  local at=actor:K2_GetActorLocation()
  local placement={position_cm={at.X,at.Y,at.Z},rotation_xyzw={0,0,0,1}}
  local id='sentry_'..tostring(actor:GetAddress())
  local shapes,why=world_shapes(role,placement,rows.cm_per_unit)
  if not current(actor,root,team) or key~=tostring(actor:GetAddress())..'|'..actor:GetFullName() then return end
  seen[key]=actor
  local components
  if shapes then components,why=apply(ue,actor,shapes) end
  if not components then
   ue.report('ASSET_PACK_COLLISION_FALLBACK|id='..id..'|kind=sentry_turret|reason='..tostring(why))
   return
  end
  ue.report('ASSET_PACK_PLACEMENT|id='..id..'|kind=sentry_turret|shapes='..#components)
  if show and current(actor,root,team) then show(actor,id,placement,team) end
 end
 local ok,list=pcall(FindAllOf,'BP_Turret_Deployable_C')
 if ok then
  for _,actor in ipairs(list or {}) do
   local built,why=pcall(build,actor)
   if not built and not state.warned then
    state.warned=true
    ue.report('ASSET_PACK_SENTRY_SKIPPED|reason='..tostring(why):gsub('[\r\n|]',' '):sub(1,120))
   end
  end
 end
end

-- FIX(asset-pack-plain-actors) #865
-- Depends on: the generator's measured collision (BP_Objective_Generator_C, second Blueshift match, Dec 19): ActorMesh
-- QueryAndPhysics, object 0, the movement copy; BoxCollision QueryOnly, object 16, the weapon copy the host's hit
-- validation finds (asset-pack-weapon-receiver); and the Map Tool writing each pack actor's source_transform.
-- TA's vehicle station and pad have no retail actor (retail TRIBES 3 has none, #369), so each gets a plain actor
-- that carries only the pack's shapes, each shape with a movement copy and a weapon copy set to the generator's
-- measured values (DeadManWalking, Dec 19: decision 1a). Nothing on it takes damage, power or team yet; purchase
-- and spawn come later (#372). Host and client each build their own: the actor is never replicated.
local ACTOR_ROLES={vehicle_station='vehicle_pad',vehicle_pad='vehicle_station'}  -- each role and the one it links
-- FIX(asset-pack-neutral-team) #1112: unlinked plain actors. Repair and inventory stations (team 1, 2 or the
-- neutral 255) and neutral turrets and sensors (255 only; team ones stay retail placements) carry only the pack's
-- shapes: no damage or health, and nothing binds an objective bar to them. An inventory station's team and power
-- rule is the host's station touch (station_touch.lua, #1320).
-- FIX(team-station-gate) #1320: inventory_station takes team 1, 2 or 255 here, as in asset_pack_contract.
-- Depends on: the host's station_touch.lua serving a team station only to its own team while it has power.
-- Depends on: asset_pack_contract.PLAIN_ACTOR_ROLES, NEUTRAL_ONLY_ACTOR_ROLES and NEUTRAL_TEAM naming the same.
local NEUTRAL_TEAM=255
local PLAIN_ROLES={inventory_station='any',repair_station='any',base_turret='neutral',sensor='neutral'}
local MAX_ACTORS=64
local function team_allowed(role,team)
 if math.type(team)~='integer' then return false end
 if ACTOR_ROLES[role] then return team==1 or team==2 end
 local rule=PLAIN_ROLES[role]
 if rule=='neutral' then return team==NEUTRAL_TEAM end
 return rule=='any' and (team==1 or team==2 or team==NEUTRAL_TEAM)
end
-- FIX(asset-pack-dressing-pad) #1125, Tribes3MapTool#592: a vehicle pad that no station names, marked dressing by
-- the Map Tool (TA's Whiteout pad: a solid platform that never spawns). It is placed like a plain actor: the pack's pad
-- shapes and collision, no team, no spawn, never a station pair. The mark must be exact (vehicle_pad, team 255,
-- dressing=true, no linked); any other use of dressing refuses the map, and an unmarked lone pad stays refused, so a
-- pad that lost its station in a conversion is never taken for dressing.
-- Depends on: the vehicle code reaching a pad only through its station's link (vehicle_pad.lua, the station
-- tickets); asset_pack_contract.dressing_pad naming the same rule.
local function dressing_pad(actor)
 return actor.dressing==true and actor.role=='vehicle_pad' and actor.team==NEUTRAL_TEAM and actor.linked==nil
        and actor.variant==nil
end
local function actor_allowed(actor)
 if actor.dressing~=nil then return dressing_pad(actor) end
 return team_allowed(actor.role,actor.team)
end
local function measured(object,enabled,base)
 local responses={}
 for channel=0,CHANNELS-1 do responses[channel]=tonumber(base:sub(channel+1,channel+1)) end
 return {object=object,enabled=enabled,responses=responses}
end
local MEASURED={measured(0,QUERY_AND_PHYSICS,'22222222022222222022202200222222'),   -- ActorMesh
                measured(16,QUERY_ONLY,'00002000022222120002201200222222')}       -- BoxCollision

-- A map's pack actors (editor_layout pack_actors), checked against its rows: the count of actors to place, or nil and
-- why, then the number of vehicle station and pad pairs, then the actors to skip ({id=reason}). Each is {id, role,
-- team, source_transform, linked, dressing}: a station and its pad name each other and share a team. A plain actor
-- (PLAIN_ROLES) and a dressing pad name no link.
-- FIX(asset-pack-plain-actor-skip) #1117: a plain actor whose team, role row or shapes are bad is skipped, not the
-- match: it is a decoration with no gameplay yet (#1103). Host and Starter run this on the same rows, so they skip
-- the same actors and build collision for the same set. A bad station or pad, or a malformed table, still refuses
-- the map: vehicles need them.
-- Depends on: callers placing only kept_actors and reporting each skip; PLAIN_ROLES naming only gameplay-free roles.
local function pack_actors(rows,actors)
 if actors==nil then return 0,nil,0,{} end
 if type(rows)~='table' or type(rows.roles)~='table' then return nil,'actors_without_asset_packs' end
 if type(actors)~='table' or #actors<1 or #actors>MAX_ACTORS then return nil,'actors' end
 for key in pairs(actors) do
  if math.type(key)~='integer' or key<1 or key>#actors then return nil,'actors' end
 end
 local byId,skipped,count={},{},0
 for index,actor in ipairs(actors) do
  if type(actor)~='table' or type(actor.id)~='string' or not actor.id:match('^[%w_:-]+$') or #actor.id>64
     or byId[actor.id] or not (ACTOR_ROLES[actor.role] or PLAIN_ROLES[actor.role]) then
   return nil,'actor_'..index
  end
  byId[actor.id]=actor
  if actor.dressing~=nil then
   if not dressing_pad(actor) then return nil,'actor_'..index end
   if not rows.roles[actor.role] then skipped[actor.id]='role_missing' end
  elseif PLAIN_ROLES[actor.role] then
   if actor.linked~=nil then skipped[actor.id]='linked'
   elseif not team_allowed(actor.role,actor.team) then skipped[actor.id]='team'
   elseif not rows.roles[actor.role] then skipped[actor.id]='role_missing'
   elseif not variant_row(rows.roles[actor.role],actor.variant) then skipped[actor.id]='variant' end
  else
   if actor.variant~=nil or not team_allowed(actor.role,actor.team) then return nil,'actor_'..index end
   if not rows.roles[actor.role] then return nil,'actor_role_missing='..actor.role end
  end
 end
 local pairs_found=0
 for index,actor in ipairs(actors) do
  if skipped[actor.id] then
   -- already skipped
  elseif PLAIN_ROLES[actor.role] or actor.dressing then
   local shapes,why=world_shapes(variant_row(rows.roles[actor.role],actor.variant),actor.source_transform,rows.cm_per_unit)
   if shapes then count=count+1 else skipped[actor.id]='shapes_'..tostring(why) end
  else
   local other=byId[actor.linked]
   if not other or other.linked~=actor.id or other.role~=ACTOR_ROLES[actor.role] or other.team~=actor.team then
    return nil,'actor_link_'..index
   end
   if actor.role=='vehicle_station' then pairs_found=pairs_found+1 end
   local shapes,why=world_shapes(rows.roles[actor.role],actor.source_transform,rows.cm_per_unit)
   if not shapes then return nil,'actor_'..index..'_'..tostring(why) end
   count=count+1
  end
 end
 return count,nil,pairs_found,skipped
end

-- The actors pack_actors kept, in the map's order: what host and Starter place.
local function kept_actors(actors,skipped)
 local kept={}
 for _,actor in ipairs(type(actors)=='table' and actors or {}) do
  if not (skipped or {})[actor.id] then kept[#kept+1]=actor end
 end
 return kept
end

-- Spawn one pack actor and give it its shapes. ue = {valid, report, load_class(path), spawn(transform)}, spawn
-- returning a finished, unreplicated plain actor. Returns the actor and its components, or nil and why; on
-- failure nothing is left in the world.
local function place_actor(ue,rows,actor)
 local role=type(rows)=='table' and type(rows.roles)=='table' and type(actor)=='table' and rows.roles[actor.role]
 if not role or not actor_allowed(actor) then return nil,'actor_role' end
 if actor.variant~=nil and not PLAIN_ROLES[actor.role] then return nil,'actor_variant' end
 role=variant_row(role,actor.variant)
 if not role then return nil,'actor_variant' end
 local shapes,why=world_shapes(role,actor.source_transform,rows.cm_per_unit)
 if not shapes then return nil,why end
 local frame=source_transform(actor.source_transform)
 local p=frame.position
 local spawned=ue.spawn({Rotation=frame.rotation,Translation={X=p[1],Y=p[2],Z=p[3]},Scale3D={X=1,Y=1,Z=1}})
 if not ue.valid(spawned) then return nil,'actor_spawn' end
 local made,failure=add_copies(ue,spawned,shapes,MEASURED)
 if not made then
  spawned:K2_DestroyActor()
  return nil,failure
 end
 ue.report('ASSET_PACK_ACTOR|id='..actor.id..'|role='..actor.role..(actor.variant and '|variant='..actor.variant or '')..
           '|team='..actor.team..'|shapes='..#made..
           '|object='..MEASURED[1].object..'|weapon_object='..MEASURED[2].object)
 return spawned,made
end

-- FIX(asset-pack-starting-parts) #1189: a placement whose role has a swap group names the part it starts with,
-- parts = {barrel = "barrel_elf"} (#1070). The host checks that choice here against the role's parts in the runtime
-- rows and keeps it for the turret's turn speed (#1187). A bad or missing choice skips only that part: the group is
-- logged as ASSET_PACK_PART_SKIPPED|id=...|group=...|reason=... and left unchosen, so the base draws without that
-- part and turns at the role's own speeds. The actor, the placement and the match are never skipped for it.
-- Depends on: asset_pack_contract.role_parts writing rows.roles[role].parts keyed by part id with swap_group;
-- the Map Tool writing a placement's parts as a flat table of swap group -> part id.
local function swap_groups(row)
 local groups={}
 if type(row)~='table' or type(row.parts)~='table' then return groups end
 for id,part in pairs(row.parts) do
  if type(id)=='string' and type(part)=='table' and type(part.swap_group)=='string' then
   groups[part.swap_group]=groups[part.swap_group] or {}
   groups[part.swap_group][id]=true
  end
 end
 return groups
end

-- The checked starting parts of one placement: {group=part id} for each group chosen well (nil when none), and the
-- skipped groups in name order, {{group=...,reason=...}}. Reasons: missing (no parts, or the group left out),
-- bad_parts (parts is no flat table of names), unknown_group (the role has no such swap group), not_in_group (the
-- part is not one of that group). A role without swap groups, or a placement the packs don't back, gives nil, {}.
local function starting_parts(rows,role,placement)
 local row=type(rows)=='table' and type(rows.roles)=='table' and role and rows.roles[role] or nil
 local groups=swap_groups(row)
 local names={}
 for group in pairs(groups) do names[#names+1]=group end
 table.sort(names)
 if #names==0 then return nil,{} end
 local choice=type(placement)=='table' and placement.parts or nil
 local chosen,skipped,kept={},{},0
 local flat=type(choice)=='table'
 if flat then
  for group,part in pairs(choice) do
   if type(group)~='string' or type(part)~='string' then flat=false end
  end
 end
 for _,group in ipairs(names) do
  local part=flat and choice[group] or nil
  if choice==nil then skipped[#skipped+1]={group=group,reason='missing'}
  elseif not flat then skipped[#skipped+1]={group=group,reason='bad_parts'}
  elseif part==nil then skipped[#skipped+1]={group=group,reason='missing'}
  elseif not groups[group][part] then skipped[#skipped+1]={group=group,reason='not_in_group'}
  else chosen[group]=part;kept=kept+1 end
 end
 if flat then
  local unknown={}
  for group in pairs(choice) do
   if type(group)=='string' and not groups[group] then unknown[#unknown+1]=group end
  end
  table.sort(unknown)
  -- A group name from the map goes into a log line, so only a plain name is repeated.
  for _,group in ipairs(unknown) do
   local name=group:match('^[a-z][a-z0-9_]*$') and #group<=32 and group or '?'
   skipped[#skipped+1]={group=name,reason='unknown_group'}
  end
 end
 if kept==0 then return nil,skipped end
 return chosen,skipped
end

-- Every placement of a map that can carry starting parts, checked: the base-kit layout entries (a turret entry's
-- role is base_turret) and the pack actors. Returns {id={group=part id}} for the choices kept, and the log lines'
-- skips in placement order, {{id=...,group=...,reason=...}}.
local function placement_parts(rows,entries,actors)
 local kept,skipped={},{}
 local function check(id,role,placement)
  if type(id)~='string' then return end
  local chosen,misses=starting_parts(rows,role,placement)
  if chosen then kept[id]=chosen end
  for _,miss in ipairs(misses) do skipped[#skipped+1]={id=id,group=miss.group,reason=miss.reason} end
 end
 for _,entry in ipairs(type(entries)=='table' and entries or {}) do
  if type(entry)=='table' then check(entry.id,LAYOUT_ROLES[entry.role],entry) end
 end
 for _,actor in ipairs(type(actors)=='table' and actors or {}) do
  if type(actor)=='table' then check(actor.id,actor.role,actor) end
 end
 return kept,skipped
end

return {world_shapes=world_shapes,hull_solid=hull_solid,placement_shapes=placement_shapes,deployed_sentries=deployed_sentries,apply=apply,LAYOUT_ROLES=LAYOUT_ROLES,rotator_quat=rotator_quat,quat_mul=quat_mul,rotate=rotate,tilt_of=tilt_of,
        source_transform=source_transform,anchor_drift=anchor_drift,pack_placements=pack_placements,ANCHOR_TOLERANCE_CM=ANCHOR_TOLERANCE_CM,
        host_pose=host_pose,POSE_SPLIT_CM=POSE_SPLIT_CM,SOURCE_MATCH_CM=SOURCE_MATCH_CM,
        MAX_SHAPES=MAX_SHAPES,native_element=native_element,
        pack_actors=pack_actors,place_actor=place_actor,ACTOR_ROLES=ACTOR_ROLES,PLAIN_ROLES=PLAIN_ROLES,
        NEUTRAL_TEAM=NEUTRAL_TEAM,MAX_ACTORS=MAX_ACTORS,MEASURED=MEASURED,kept_actors=kept_actors,dressing_pad=dressing_pad,
        variant_row=variant_row,starting_parts=starting_parts,placement_parts=placement_parts}
