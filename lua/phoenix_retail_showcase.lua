-- Native local-world armor previews. The input supplies existing retail skeletal
-- meshes, dye instances and their textures from an authorized local catalog.
local Showcase = {}
local Classes = {"Light", "Medium", "Heavy"}
local ModelHeight = {220, 230, 250}
local ModelWidth = {.24, .25, .29}
local Axes = {
    { X=535, Y=32, Z=165 }, { X=535, Y=145, Z=137 }, { X=535, Y=245, Z=84 },
}
local function facing(from, target)
    local x, y, z = target.X-from.X, target.Y-from.Y, target.Z-from.Z
    return {Pitch=math.deg(math.atan(z, math.sqrt(x*x+y*y))), Yaw=math.deg(math.atan(y,x)), Roll=0}
end

local function valid(object)
    return object and object.IsValid and object:IsValid()
end

local function asset(path)
    if not path or not path:match("^/Game/[%w_/]+%.[%w_]+$") then return end
    local object = StaticFindObject(path)
    if not valid(object) then object = LoadAsset(path) end
    if valid(object) then return object end
end

local function spawn(world, class, position, rotation)
    local typeObject = StaticFindObject("/Script/Engine." .. class)
    assert(valid(typeObject), "Missing engine class " .. class)
    local actor = world:SpawnActor(typeObject, position, rotation)
    assert(valid(actor), "Could not spawn " .. class)
    return actor
end

local function add_suit(world, suit, position, rotation, assets)
    local dye = asset(suit.dye)
    assert(dye, "Missing dye for " .. suit.name)
    assert(#suit.parts == 5 and suit.pack, "Incomplete armor recipe for " .. suit.name)
    local actors = {}
    local function add_piece(entry)
        local mesh, normal, curve = asset(entry.mesh), asset(entry.normal), asset(entry.curve)
        assert(mesh and normal and curve, "Missing armor component " .. entry.mesh)
        local actor = spawn(world, "SkeletalMeshActor", position, rotation)
        actors[#actors+1] = actor
        actor:SetActorEnableCollision(false)
        local component = actor.SkeletalMeshComponent
        assert(valid(component), "Missing the armor skeletal mesh component")
        component:SetSkeletalMeshAsset(mesh)
        local material = component:CreateDynamicMaterialInstance(0, dye, FName("None"))
        assert(valid(material), "Could not create armor material")
        for index = 0, 9 do
            material:SetTextureParameterValue(FName("T" .. index), index < 5 and normal or curve)
        end
        for slot = 1, component:GetNumMaterials() - 1 do component:SetMaterial(slot, material) end
        return actor, component
    end
    local ok, reason = pcall(function()
        local _, body = add_piece(suit.parts[1])
        local idle = asset(assets.idle)
        if idle then body:PlayAnimation(idle, true) end
        for index = 2, #suit.parts do
            local _, piece = add_piece(suit.parts[index])
            piece:SetLeaderPoseComponent(body, true, false)
        end
        local pack = add_piece(suit.pack)
        local socket = FName("backpack_BN")
        assert(body:DoesSocketExist(socket), "The armor body has no backpack attachment point")
        assert(pack:K2_AttachToComponent(body, socket, 2, 2, 2, false), "Could not attach the jetpack")
    end)
    if not ok then
        for _, actor in ipairs(actors) do actor:K2_DestroyActor() end
        error(reason)
    end
    return actors
end

local function floor_at(world, position)
    local trace = StaticFindObject("/Script/Engine.Default__KismetSystemLibrary")
    local from = {X=position.X,Y=position.Y,Z=position.Z+260}
    local below = {X=position.X,Y=position.Y,Z=position.Z-200}
    local hit = {}
    local color = {R=0,G=0,B=0,A=0}
    if valid(trace) and trace:LineTraceSingle(world, from, below, 0, true, {}, 0, hit, true, color, color, 0) then
        local result = hit.OutHit or hit
        if result.ImpactPoint then
            return {X=position.X,Y=position.Y,Z=result.ImpactPoint.Z}
        end
    end
    return position
end

local function light_lineup(world, center, lights, report)
    for _, spec in ipairs(lights) do
        local actor
        local ok, reason = pcall(function()
            actor = spawn(world, "PointLight", {X=center.X+spec.forward, Y=center.Y+spec.right,
                Z=center.Z+spec.height}, {Pitch=0,Yaw=0,Roll=0})
            local light = actor.LightComponent
            assert(valid(light), "Missing light component")
            light:SetMobility(2)
            light:SetCastShadows(false)
            light:SetAttenuationRadius(520)
            light:SetLightColor(spec.color, false)
            light:SetIntensity(spec.power)
        end)
        if not ok then
            if valid(actor) then pcall(function() actor:K2_DestroyActor() end) end
            report("SHOWCASE_LIGHT_SKIPPED|" .. tostring(reason))
        end
    end
end

function Showcase.start(world, controller, catalog, report, scene)
    local eye = scene and scene.eye or {X=0,Y=0,Z=145}
    local positions = scene and scene.positions or Axes
    if scene and scene.findFloor then
        local grounded = {}
        for index, position in ipairs(positions) do
            grounded[index] = floor_at(world, position)
        end
        -- Use the lineup's floor as the camera datum. A railing under a
        -- separate camera trace can put the suits below the visible frame.
        eye = {X=eye.X,Y=eye.Y,Z=eye.Z+grounded[1].Z-positions[1].Z}
        positions = grounded
        report(string.format("SHOWCASE_FLOOR|eye=%.1f|%.1f|%.1f|%.1f",
            eye.Z, positions[1].Z, positions[2].Z, positions[3].Z))
    end
    local rotation = scene and facing(eye, scene.target) or {Pitch=-8,Yaw=0,Roll=0}
    if scene and scene.tilt then rotation.Pitch = rotation.Pitch + scene.tilt end
    local camera = spawn(world, "CameraActor", eye, rotation)
    local cameraComponent = camera.CameraComponent
    if valid(cameraComponent) then cameraComponent:SetFieldOfView(65) end
    controller:SetViewTargetWithBlend(camera, 0, 0, 0, false)

    if scene and scene.lights then
        light_lineup(world, positions[2], scene.lights, report)
    elseif not scene then
        local lamp = spawn(world, "DirectionalLight", {X=0,Y=0,Z=350}, {Pitch=-38,Yaw=28,Roll=0})
        if valid(lamp.LightComponent) then lamp.LightComponent:SetIntensity(3) end
    end

    local state = {}
    local function set_suit(index, suit)
        local key = Classes[index]
        local shown = state[key]
        local position = positions[index]
        local rotation = facing(position, eye)
        rotation.Pitch, rotation.Yaw = 0, shown.yaw or (rotation.Yaw - 90)
        local ok, actors = pcall(add_suit, world, suit, position, rotation, catalog)
        if not ok then
            report("ARMOR_RENDER_SETUP_ERROR|" .. key .. "|" .. tostring(actors))
            return
        end
        for _, actor in ipairs(shown.actors or {}) do
            if valid(actor) then actor:K2_DestroyActor() end
        end
        shown.actors, shown.name, shown.position, shown.yaw = actors, suit.name, position, rotation.Yaw
        report("ARMOR_RENDER_ASSETS_READY|" .. key .. "|" .. suit.name .. "|" .. #actors)
    end

    for index, key in ipairs(Classes) do
        state[key] = {}
        set_suit(index, catalog.defaults[key])
    end

    local function update_suits(armoryDirectory, labels)
        if not armoryDirectory then return end
        for index, key in ipairs(Classes) do
            local shown = state[key]
            local file = io.open(armoryDirectory .. "/" .. key .. ".json", "rb")
            if file then
                local contents = file:read(1024)
                file:close()
                local selection = contents and contents:match('"key"%s*:%s*"([%w_%-]+)"')
                local suit = selection and catalog.suits and catalog.suits[key][selection]
                if selection ~= shown.selection then
                    shown.selection = selection
                    if suit and suit.name ~= shown.name then set_suit(index, suit) end
                end
            end
            if valid(labels) and shown.name and shown.caption ~= shown.name then
                local label = labels:GetChildAt(index - 1)
                if valid(label) then
                    label:SetText(FText(key:upper() .. " ARMOR\n" .. shown.name))
                    if scene and scene.captions and valid(label.Slot) then
                        local anchor = {X=scene.captions[index],Y=.92}
                        label.Slot:SetAnchors({Minimum=anchor,Maximum=anchor})
                    end
                    shown.caption = shown.name
                end
            end
        end
    end

    if not scene or not scene.rotate then return update_suits end

    local mouseButton = {KeyName=FName("LeftMouseButton")}
    local held, drag, lastX = false, nil, nil

    local function pick_suit(layout, mouse)
        local closest, bestDistance
        for index, key in ipairs(Classes) do
            local position = state[key].position
            if position then
                local feet, head = {}, {}
                local above = {X=position.X,Y=position.Y,Z=position.Z+ModelHeight[index]}
                if layout:ProjectWorldLocationToWidgetPosition(controller, position, feet, true)
                    and layout:ProjectWorldLocationToWidgetPosition(controller, above, head, true) then
                    feet, head = feet.ScreenPosition or feet, head.ScreenPosition or head
                    local distance = math.abs(mouse.X - (head.X + feet.X) / 2)
                    if mouse.Y >= head.Y and mouse.Y <= feet.Y
                        and distance <= (feet.Y - head.Y) * ModelWidth[index]
                        and (not bestDistance or distance < bestDistance) then
                        closest, bestDistance = state[key], distance
                    end
                end
            end
        end
        return closest
    end

    -- FIX(menu-focus-recovery) #593: a new controller in the same world inherits the existing lineup.
    -- Depends on: update_menu_input releasing the old drag and passing the replacement controller.
    local function rotate_suit(layout, viewportWidth, enabled, replacement)
        if replacement then
            controller = replacement
            if valid(camera) then controller:SetViewTargetWithBlend(camera, 0, 0, 0, false) end
        end
        local down = enabled and controller:IsInputKeyDown(mouseButton)
        if not down then
            if drag and drag.yaw ~= drag.startYaw then
                report(string.format("ARMOR_ROTATED|%s|%.1f", drag.name, drag.yaw))
            end
            held, drag = false, nil
            return
        end
        local mouse = layout:GetMousePositionOnViewport(controller)
        if not held then
            drag = pick_suit(layout, mouse)
            if drag then drag.startYaw = drag.yaw end
        elseif drag and mouse.X ~= lastX then
            drag.yaw = (drag.yaw - (mouse.X - lastX) * 720 / viewportWidth + 180) % 360 - 180
            local turn = {Pitch=0,Yaw=drag.yaw,Roll=0}
            -- The pack follows the body through its socket attachment.
            for index = 1, #drag.actors - 1 do
                drag.actors[index]:K2_SetActorRotation(turn, true)
            end
        end
        held, lastX = true, mouse.X
        return drag ~= nil
    end

    return update_suits, rotate_suit
end

return Showcase
